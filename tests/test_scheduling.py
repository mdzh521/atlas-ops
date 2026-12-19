import json
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud, iam
from services.common import db, identity
from services.middleware import App, bootstrap


@pytest.fixture
def host(monkeypatch):
    assert iam.app
    user = dict(name="admin", admin=True, rules=[])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    api = TestClient(cloud.app)
    key = uuid.uuid4().hex
    conn = api.post(
        "/connections",
        json=dict(
            name="lab" + key[:8],
            project="team",
            environment="dev",
            cloud="aws",
            region="ap-southeast-1",
            access="SYNTHETIC",
            secret="synthetic-value",
        ),
    ).json()["id"]
    s = example("aws.server")
    s.apps = []
    s.connection = conn
    s.name = "lab" + key[:8]
    s.external = "i-" + key
    with db("cloud") as c:
        c.execute("UPDATE connections SET status='enabled' WHERE id=?", (conn,))
        c.execute(
            "INSERT INTO assets(id,spec,name,product,region,project,environment,external,state,facts) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                s.model_dump_json(),
                s.name,
                s.product,
                s.region,
                s.project,
                s.environment,
                s.external,
                "managed",
                json.dumps(dict(private_ip="10.0.2.4", id=s.external, vpc_id="vpc-main")),
            ),
        )
    nodes = []
    for vpc in ("vpc-main", "vpc-main", "vpc-other"):
        r = api.post(
            "/agents", json=dict(connection=conn, name="node" + str(len(nodes)), vpc=vpc)
        ).json()
        nodes.append((r["id"], {"X-Worker-Token": r["token"]}))
    path = f"/assets/{key}/middleware/"
    app = dict(name="Nginx", version="1.27-alpine", port=8080, memory=512, cpus=1, option=1)

    def propose():
        return api.post(
            path + "propose", json=dict(agent=nodes[0][0], agent_pool=True, apps=[app])
        ).json()["id"]

    def approve(uid):
        return api.post(path + "approve/" + uid, json={})

    def claim(i, protocol=2):
        return api.post("/agent/claim", json=dict(protocol=protocol), headers=nodes[i][1]).json()

    def start(i, t):
        return api.post(
            "/agent/start", json={k: t[k] for k in ("asset", "address", "lease")}, headers=nodes[i][1]
        )

    def report(i, t, result):
        return api.post(
            "/agent/report",
            json=dict(asset=t["asset"], lease=t["lease"], result=result),
            headers=nodes[i][1],
        )

    for i in range(3):
        assert not claim(i)
    from types import SimpleNamespace

    return SimpleNamespace(**locals())


def test_reservation_loss(host):
    h = host
    first = h.propose()
    second = h.propose()
    assert h.approve(first).status_code == 409
    assert h.approve(second).is_success
    assert not h.claim(2)
    assert not h.claim(0, 1)
    a = h.claim(0)
    assert a["reserved"] and not h.claim(1)
    assert h.report(0, a, "healthy").status_code == 409
    with db("cloud") as c:
        c.execute("UPDATE deployments SET updated=updated-90 WHERE asset=?", (h.key,))
    b = h.claim(1)
    assert b["lease"] != a["lease"]
    assert h.start(0, a).status_code == 409
    assert h.start(1, b).is_success
    assert h.start(1, b).status_code == 409
    with db("cloud") as c:
        c.execute("UPDATE deployments SET updated=updated-90 WHERE asset=?", (h.key,))
    assert not h.claim(0)
    assert h.report(1, b, "healthy").is_success
    assert h.api.get("/assets/" + h.key).json()["spec"]["apps"] == []
    h.app["version"] = "1.28-alpine"
    assert h.approve(h.propose()).is_success
    update = h.claim(0)
    assert update["previous"] == "1.27-alpine"


def test_concurrent_claim(host):
    h = host
    assert h.approve(h.propose()).is_success
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = list(pool.map(h.claim, [0, 1]))
    assert sum(bool(t) for t in tasks) == 1
    i = 0 if tasks[0] else 1
    assert h.report(i, tasks[i], "unreachable").is_success
    assert not h.claim(i)
    other = h.claim(1 - i)
    assert h.start(1 - i, other).is_success
    assert h.report(1 - i, other, "failed").is_success
    assert not h.claim(i)


def test_approval_and_pause(host):
    h = host
    uid = h.propose()
    with db("cloud") as c:
        c.execute("UPDATE connections SET dual=1 WHERE id=?", (h.conn,))
    assert h.approve(uid).status_code == 403
    with db("cloud") as c:
        c.execute("UPDATE connections SET dual=0 WHERE id=?", (h.conn,))
    assert h.approve(uid).is_success
    task = h.claim(0)
    with db("cloud") as c:
        c.execute("UPDATE connections SET status='paused' WHERE id=?", (h.conn,))
    assert h.start(0, task).status_code == 409


@pytest.mark.parametrize("failure", [False, True])
def test_nginx_recovery(tmp_path, failure):
    root = tmp_path / "guest"
    root.mkdir()
    (root / "asset").write_text("a" * 32)
    for name, body in {
        "systemctl": "exit 0",
        "flock": "exit 0",
        "sleep": "exit 0",
        "docker": r"""
echo "$@" >> runs
case "$1" in
  inspect)
    if [ "$2" = "-f" ]; then
      case "$3" in
        *asset*) cat asset ;;
        *version*) cat version ;;
        *Health*) echo healthy ;;
      esac
    fi
    ;;
  run)
    if [ "$FAIL" = yes ]; then exit 1; fi
    echo 1.28-alpine > version ;;
esac
""",
    }.items():
        f = tmp_path / name
        f.write_text("#!/bin/sh\n" + body)
        f.chmod(0o700)
    (root / "version").write_text("1.27-alpine")
    app = App(name="Nginx", version="1.28-alpine", port=80, option=2, memory=512, cpus=1)
    script = bootstrap(
        [app],
        owner="a" * 32,
        previous="1.27-alpine",
        verify_existing=True,
        mirror="registry.local:5000/ops",
    ).replace("/etc/atlas", str(root))
    p = subprocess.run(
        ["bash"],
        input=script,
        text=True,
        env=dict(PATH=str(tmp_path) + ":/usr/bin:/bin:/usr/sbin", FAIL="yes" if failure else "no"),
    )
    log = (root / "runs").read_text()
    assert "pull registry.local:5000/ops/nginx:1.28-alpine" in log
    assert bool(p.returncode) == failure
    assert ("start atlas-nginx" in log) == failure


def test_health_leases_and_timeout(host):
    h = host
    path = "/monitor/" + h.key + "/health"

    def status():
        return next(x for x in h.api.get("/monitor").json() if x["id"] == h.key)["probes"]["health"]

    def take(i):
        return h.api.post(
            "/agent/claim", headers=h.nodes[i][1], json=dict(protocol=2, health=True)
        ).json()

    assert h.api.post(path, json={}).status_code == 409
    assert h.approve(h.propose()).is_success
    task = h.claim(0)
    assert h.start(0, task).is_success
    assert h.report(0, task, "healthy").is_success
    assert h.api.post(path, json=dict(minutes=15)).is_success
    assert h.api.post(path, json={}).status_code == 409
    assert not take(2) and not take(1) and not h.claim(0)
    probe = take(0)
    assert probe["apps"] == ["Nginx"] and probe["probe"]
    assert h.api.post("/assets/" + h.key + "/refresh", json={}).status_code == 409

    def report(i, result):
        return h.api.post(
            "/agent/health",
            headers=h.nodes[i][1],
            json=dict(asset=h.key, lease=probe["lease"], result=result),
        )

    assert report(1, {"Nginx": "healthy"}).status_code == 409
    assert report(0, {"Valkey": "healthy"}).status_code == 409
    assert report(0, {"Nginx": "unhealthy"}).is_success
    assert report(0, {"Nginx": "healthy"}).status_code == 409
    assert status()["last"] == "alert" and status()["due"]
    assert status()["recheck"] and status()["due"] - status()["checked"] == 120
    from services import monitor

    with db("cloud") as c:
        c.execute("UPDATE probes SET due=0 WHERE asset=?", (h.key,))
        monitor.tick(c)
    assert status()["state"] == "queued" and status()["last"] == "alert"
    probe = take(0)
    with db("cloud") as c:
        c.execute("UPDATE probes SET updated=0 WHERE asset=?", (h.key,))
    assert report(0, {"Nginx": "healthy"}).status_code == 409
    assert status()["state"] == "failed"
    assert status()["due"] - status()["checked"] == 900
    assert h.api.post(path, json=dict(minutes=15)).is_success
    for delay in (120, 900):
        probe = take(0)
        assert report(0, {"Nginx": "unhealthy"}).is_success
        assert status()["due"] - status()["checked"] == delay
        if delay == 120:
            with db("cloud") as c:
                c.execute("UPDATE probes SET due=0 WHERE asset=?", (h.key,))
                monitor.tick(c)
    assert h.api.post(path, json=dict(stop=True)).is_success
    assert not status()["due"]
    assert h.api.post(path, json={}).is_success
    probe = take(0)
    assert report(0, {"Nginx": "unhealthy"}).is_success
    assert not status()["due"] and not status().get("recheck")


def test_monitor_permissions(host, monkeypatch):
    h = host
    path = "/monitor/" + h.key + "/drift"
    h.user.update(admin=False, rules=[])
    assert not h.api.get("/monitor").json()
    h.user["rules"].append(dict(actions=["view"], deny=False))
    assert h.api.post(path, json={}).status_code == 403
    h.user["rules"][0]["actions"].append("monitor")
    assert h.api.post(path, json=dict(minutes=1)).status_code == 422
    assert h.api.post(path, json={}).is_success
    from services import monitor, worker

    monkeypatch.setattr(monitor, "principal", lambda *_: None)
    assert not worker.monitor_once()
    record = next(x for x in h.api.get("/monitor").json() if x["id"] == h.key)
    assert record["probes"]["drift"]["state"] == "failed"


def test_probe_ssh(monkeypatch):
    import ipaddress

    from services import vpc_worker

    config = dict(
        id="demo",
        vpc="lab",
        allowed=[ipaddress.ip_network("10.0.0.0/16")],
        user="atlas",
        hosts="hosts",
        key="key",
    )
    task = dict(
        agent="demo", vpc="lab", address="10.0.2.3", asset="a" * 32, apps=["Nginx", "Valkey"], probe=True
    )

    def inspect(cmd, **kw):
        assert "docker inspect" in kw["input"] and "docker run" not in kw["input"]
        assert "-oStrictHostKeyChecking=yes" in cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="healthy\nstopped\n")

    monkeypatch.setattr(subprocess, "run", inspect)
    assert vpc_worker.deploy(task, config) == {"Nginx": "healthy", "Valkey": "stopped"}
    assert vpc_worker.deploy(dict(task, apps=["unknown"]), config) == "rejected"
    assert vpc_worker.deploy(dict(task, address="10.1.1.1"), config) == "rejected"


def test_drift_cleanup(tmp_path, monkeypatch):
    from services import worker

    saved = tmp_path / "saved.plan"
    saved.write_bytes(b"retain")

    def fake(path, *args):
        if args[0] == "plan":
            assert "-refresh-only" in args
            (path / "drift.plan").write_bytes(b"sensitive")
        else:
            raise RuntimeError("failure")

    monkeypatch.setattr(worker, "tf", fake)
    with pytest.raises(RuntimeError):
        worker.drift(tmp_path)
    assert not (tmp_path / "drift.plan").exists() and saved.read_bytes() == b"retain"


def test_telemetry_acl(host):
    h = host
    h.app.update(metrics=True, collect_logs=True)
    assert h.approve(h.propose()).is_success
    task = h.claim(0)
    assert h.start(0, task).is_success and h.report(0, task, "healthy").is_success
    probe = h.api.post(
        "/agent/claim", headers=h.nodes[0][1], json=dict(protocol=2, health=True, samples=True)
    ).json()
    assert probe["samples"] == {"Nginx": [True, True]}
    import time

    body = dict(
        asset=h.key,
        lease=probe["lease"],
        result={"Nginx": "healthy"},
        samples=dict(Nginx=dict(cpu=10, memory=23, lines=["limited"], at=int(time.time()))),
    )
    assert h.api.post("/agent/health", headers=h.nodes[1][1], json=body).status_code == 409
    assert h.api.post("/agent/health", headers=h.nodes[0][1], json=body).is_success
    path = "/telemetry/" + h.key
    assert "limited" in h.api.get(path).text
    h.user.update(admin=False, rules=[dict(actions=["view"], deny=False)])
    result = h.api.get(path)
    assert "limited" not in result.text and result.json()["samples"]["Nginx"]["history"][0]["cpu"] == 10
    h.user.update(rules=[])
    assert h.api.get(path).status_code == 403


def test_change_control(host):
    import time

    h = host
    key = h.key
    base = "/assets/" + key
    plan = "a" * 64
    now = time.time()
    with db("cloud") as c:
        c.execute("UPDATE connections SET dual=1 WHERE id=?", (h.conn,))
        c.execute("UPDATE assets SET state='planned',plan=?,updated=? WHERE id=?", (plan, now, key))
        c.execute(
            "INSERT INTO jobs VALUES(?,?,?,'plan','planned',?,?,?,1)",
            (uuid.uuid4().hex, key, "admin", now, now, '{"changes":[]}'),
        )
    api = h.api
    body = dict(asset=key, plan=plan, reason="申请增加容量")
    order = api.post("/changes", json=body).json()["id"]
    assert api.post("/changes", json=body).status_code == 409
    approval = dict(plan=plan, comment="核对完成", order=order)
    assert api.post(base + "/apply", json=approval).status_code == 403
    h.user.update(
        name="reviewer",
        admin=False,
        rules=[dict(deny=False, actions=["view", "apply"], project="other")],
    )
    assert not any(x["id"] == order for x in api.get("/changes").json())
    assert api.post(base + "/apply", json=approval).status_code == 403
    h.user.update(admin=True)
    assert api.post(base + "/apply", json=dict(plan=plan)).status_code == 409
    assert api.post("/changes/" + order, json=dict(action="reject", comment="信息不足")).is_success
    assert api.post(base + "/apply", json=approval).status_code == 409
    with db("cloud") as c:
        c.execute(
            "UPDATE assets SET state='planned',plan=?,updated=? WHERE id=?", (plan, time.time(), key)
        )
    h.user["name"] = "admin"
    approval["order"] = api.post("/changes", json=body).json()["id"]
    h.user["name"] = "reviewer"
    res = api.post(base + "/apply", json=approval)
    assert res.is_success, res.text
    assert api.post(base + "/apply", json=approval).status_code == 409
    assert (
        next(x for x in api.get("/changes").json() if x["id"] == approval["order"])["job"]
        == res.json()["job"]
    )
    with db("cloud") as c:
        c.execute("UPDATE jobs SET state='failed' WHERE id=?", (res.json()["job"],))


def test_serial_checks(host, monkeypatch):
    from services import monitor, worker

    h = host
    key = uuid.uuid4().hex
    with db("cloud") as c:
        c.execute(
            """INSERT INTO assets(id,spec,name,product,region,project,environment,external,state,facts)
        SELECT ?,jsonb_set(spec::jsonb,'{name}',to_jsonb(?::text))::text,?,product,region,project,environment,?,'managed',facts FROM assets WHERE id=?""",
            (key, "srv" + key[:8], "srv" + key[:8], "i-" + key, h.key),
        )
    body = dict(name="巡检", assets=[h.key, key])
    api = h.api

    def start():
        return api.post("/runs", json=body).json()["id"]

    def states(run):
        return [s["state"] for s in next(x for x in api.get("/runs").json() if x["id"] == run)["steps"]]

    r = start()
    assert states(r) == ["checking", "waiting"]
    assert api.post("/runs", json=body).status_code == 409
    assert api.post("/monitor/" + key + "/drift", json={}).status_code == 409
    assert api.post("/runs/" + r + "/stop").is_success
    assert states(r) == ["skipped", "skipped"]
    monkeypatch.setattr(monitor, "principal", lambda *_: h.user)
    monkeypatch.setattr(worker, "run", lambda *_: ["changed"])
    r = start()
    assert worker.monitor_once()
    assert states(r) == ["alert", "skipped"]
    monkeypatch.setattr(worker, "run", lambda *_: [])
    r = start()
    assert worker.monitor_once()
    assert states(r) == ["ok", "checking"]
    assert worker.monitor_once()
    assert states(r) == ["ok", "ok"]
    assert api.get("/runs?limit=1").json()[0]["id"] == r
    assert api.get("/runs", params={"before": r, "limit": 1}).json()[0]["id"] != r
    third = uuid.uuid4().hex
    with db("cloud") as c:
        c.execute(
            """INSERT INTO assets(id,spec,name,product,region,project,environment,external,state,facts)
        SELECT ?,jsonb_set(spec::jsonb,'{name}',to_jsonb(?::text))::text,?,product,region,project,environment,?,'managed',facts FROM assets WHERE id=?""",
            (third, "srv" + third[:8], "srv" + third[:8], "i-" + third, h.key),
        )
    body["assets"].append(third)
    for edges in [{"0": 0}, {"2": 0}, {"0": 3}]:
        assert api.post("/runs", json={**body, "routes": edges}).status_code == 422
    body["routes"] = {"0": 2}
    template = api.post("/run-templates", json=body).json()["id"]
    assert api.get("/run-templates").json()[0]["routes"] == body["routes"]
    h.user["name"] = "other-user"
    assert api.get("/run-templates").json() == []
    assert api.delete("/run-templates/" + template).status_code == 404
    h.user["name"] = "admin"
    assert api.delete("/run-templates/" + template).is_success
    before = api.get("/messages").json()
    r = start()
    results = iter([["changed"], []])
    monkeypatch.setattr(worker, "run", lambda *_: next(results))
    assert worker.monitor_once() and states(r) == ["alert", "skipped", "checking"]
    assert worker.monitor_once() and states(r) == ["alert", "skipped", "ok"]
    assert next(x for x in api.get("/runs").json() if x["id"] == r)["state"] == "alert"
    assert api.post("/messages", json={"through": before["through"]}).is_success
    after = api.get("/messages").json()
    assert any(row["target"] == r and row["unread"] for row in after["rows"])
    assert api.get("/messages?summary=true").json()["count"] == after["count"]
    h.user.update(admin=False, rules=[])
    assert not api.get("/messages").json()["rows"]
    h.user.update(admin=False, rules=[])
    assert not api.get("/runs").json()
    assert api.post("/runs", json=body).status_code == 403


def test_monthly_bill(host):
    api = host.api
    body = dict(
        connection=host.conn,
        source="月份,费用,币种,名称\n202612,5.201,USD,计算\n2026-12,-1.2,USD,计算\n",
        service="名称",
        period="月份",
        unit="币种",
        amount="费用",
        month="2026-12",
        currency="USD",
    )

    def post(**kw):
        return api.post("/billing", json={**body, **kw})

    assert post(source=body["source"].replace("202612", "2026-12-32")).status_code == 422
    assert post(currency="CNY").status_code == 422
    assert post(month="2026-11").status_code == 422
    assert post(source=body["source"].replace("5.201", "NaN")).status_code == 422
    preview = post().json()
    assert preview["total"] == "4.001"
    assert post(confirm=preview["digest"]).is_success
    assert post(confirm=preview["digest"]).status_code == 409
    assert next(b for b in api.get("/billing").json() if b["connection"] == host.conn)["services"] == {
        "计算": "4.001"
    }
    host.user.update(admin=False, rules=[])
    assert api.get("/billing").status_code == 403 and post().status_code == 403


def test_run_schedule_dispatch(host, monkeypatch):
    import time

    from services import run_schedules

    h = host
    api = h.api
    url = "/run-schedules"
    flow = dict(name="daily", assets=[h.key])

    def create(**kw):
        return api.post(url, json=dict(flow=flow, minutes=15, **kw))

    assert create(first=10).status_code == 422
    first = int(time.time()) + 600
    saved = create(first=first).json()
    assert saved["due"] == first and create().status_code == 409
    path = url + "/" + saved["id"]

    def read():
        return next(r for r in api.get(url).json() if r["id"] == saved["id"])

    def change(action, revision):
        return api.post(path, json=dict(action=action, revision=revision))

    def tick():
        with db("cloud") as c:
            c.lock()
            c.execute("UPDATE run_schedules SET due=? WHERE id=?", (time.time() - 2705, saved["id"]))
            run_schedules.tick(c)
            run_schedules.tick(c)

    assert change("pause", 1).is_success
    tick()
    assert not read()["last"]
    assert change("resume", 1).status_code == 409
    assert change("resume", 2).is_success
    tick()
    row = read()
    assert row["outcome"] == "submitted" and row["due"] > time.time()
    run = row["last_run"]
    tick()
    assert read()["outcome"] == "skipped"
    messages = api.get("/messages").json()["rows"]
    assert any(
        r["kind"] == "schedule" and r["state"] == "skipped" and r["target"] == saved["id"]
        for r in messages
    )
    assert api.put(path, json=dict(minutes=60, revision=1)).status_code == 409
    assert len([r for r in api.get("/runs").json() if r["schedule"] == saved["id"]]) == 1
    assert api.post("/runs/" + run + "/stop").is_success
    h.user.update(admin=False, name="another", rules=[dict(deny=False, actions=["view", "monitor"])])
    assert not api.get(url).json()
    assert change("remove", 5).status_code == 404
    h.user.update(admin=True, name="admin")
    monkeypatch.setattr(run_schedules, "principal", lambda *_: None)
    tick()
    assert read()["outcome"] == "blocked" and not read()["enabled"]
    assert any(
        r["state"] == "blocked" and r["target"] == saved["id"]
        for r in api.get("/messages").json()["rows"]
    )
    assert change("remove", read()["revision"]).is_success


def test_mixed_run_preserves_schedule(host, monkeypatch):
    import time

    from services import monitor, worker

    h = host
    api = h.api
    assert h.approve(h.propose()).is_success
    task = h.claim(0)
    assert h.start(0, task).is_success
    assert h.report(0, task, "healthy").is_success
    body = dict(name="compound", assets=[h.key, h.key], kinds=["drift", "health"], routes={"0": 1})
    assert api.post("/runs", json={**body, "kinds": ["drift"]}).status_code == 422
    assert api.post("/runs", json={**body, "kinds": ["health", "health"]}).status_code == 422
    original = time.time() + 1000
    with db("cloud") as c:
        c.execute(
            """INSERT INTO probes VALUES(?,'health','previous-owner',60,?,'ok',?,'{}',NULL,NULL) ON CONFLICT (asset,kind) DO UPDATE SET actor=excluded.actor,minutes=excluded.minutes,due=excluded.due,state=excluded.state,updated=excluded.updated,result=excluded.result,agent=excluded.agent,lease=excluded.lease""",
            (h.key, original, time.time()),
        )

    def status(run):
        return next(x for x in api.get("/runs").json() if x["id"] == run)

    def claim():
        return api.post("/agent/claim", headers=h.nodes[0][1], json=dict(protocol=2, health=True)).json()

    monkeypatch.setattr(worker, "run", lambda *_: ["changed"])
    run = api.post("/runs", json=body).json()["id"]
    assert not claim()
    assert worker.monitor_once()
    assert [x["state"] for x in status(run)["steps"]] == ["alert", "checking"]
    assert api.post("/monitor/" + h.key + "/health", json=dict(stop=True)).status_code == 409
    probe = claim()
    assert probe["probe"] and probe["apps"] == ["Nginx"]
    assert api.post(
        "/agent/health",
        headers=h.nodes[0][1],
        json=dict(asset=h.key, lease=probe["lease"], result={"Nginx": "healthy"}),
    ).is_success
    assert [x["state"] for x in status(run)["steps"]] == ["alert", "ok"]
    assert status(run)["state"] == "alert"
    with db("cloud") as c:
        saved = c.execute(
            "SELECT actor,minutes,due FROM probes WHERE asset=? AND kind='health'", (h.key,)
        ).fetchone()
        assert tuple(saved) == ("previous-owner", 60, original)
    health = dict(name="health", assets=[h.key], kinds=["health"])
    queued = api.post("/runs", json=health).json()["id"]
    assert api.post("/runs/" + queued + "/stop").is_success
    assert not claim() and status(queued)["state"] == "stopped"
    run = api.post("/runs", json=health).json()["id"]
    assert claim()
    with db("cloud") as c:
        c.execute("UPDATE probes SET updated=0 WHERE asset=? AND kind='health'", (h.key,))
        monitor.expire(c)
    assert status(run)["state"] == "failed"
    with db("cloud") as c:
        c.execute("UPDATE probes SET minutes=0,due=NULL WHERE asset=?", (h.key,))
