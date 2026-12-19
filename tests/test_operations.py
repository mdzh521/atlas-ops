import json
import time
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud, sensor
from services import operations as ops
from services.common import db, identity


@pytest.fixture()
def rig(monkeypatch):
    now = [int(time.time())]
    monkeypatch.setattr(ops, "time", SimpleNamespace(time=lambda: now[0]))
    u = dict(admin=True, name="alice", rules=[])
    for app in (ops.app, cloud.app):
        monkeypatch.setitem(app.dependency_overrides, identity, lambda: u)
    c = TestClient(ops.app)
    project = "ops-" + uuid.uuid4().hex[:8]
    reg = c.post(
        "/machines", json=dict(project=project, name="edge", environment="prod", logs=True)
    ).json()
    path = "/machines/" + reg["id"]

    def send(token=reg["token"], **kwargs):
        frame = dict(
            at=now[0],
            hostname="a",
            system="linux",
            cores=2,
            ram_mb=4096,
            root_gb=80,
            cpu=98,
            memory=90,
            disk=15,
            uptime=10,
        )
        return c.post("/report", json={**frame, **kwargs}, headers={"X-Machine-Token": token})

    return c, u, project, path, now, send


def test_machine_lifecycle(rig):
    c, u, project, path, now, send = rig
    assert send("wrong").status_code == 401
    assert send(cpu=101).status_code == 422
    assert send(disk=91).json()["logs"]
    assert send().status_code == 409
    now[0] += 3
    assert send().status_code == 429
    for _ in range(2):
        now[0] += 60
        assert send(disk=95).is_success
    rows = c.get(path).json()["incidents"]
    assert {i["kind"] for i in rows} == {"cpu", "memory", "disk"}
    ack = path + "/ack/" + rows[0]["id"]
    assert c.post(ack, json={"note": "investigate"}).is_success
    assert c.post(ack, json={"note": "overwrite"}).status_code == 409
    now[0] += 182
    ops.sweep()
    assert c.get(path).json()["state"] == "offline"
    assert send(cpu=20, memory=40).is_success
    assert all(i["ended"] for i in c.get(path).json()["incidents"])
    policy = dict(revision=1, maintenance_minutes=5, logs=True)
    assert c.put(path, json=policy).is_success
    assert c.put(path, json=policy).status_code == 409
    now[0] += 240
    ops.sweep()
    assert all(i["ended"] for i in c.get(path).json()["incidents"])
    now[0] += 65
    ops.sweep()
    assert c.get(path).json()["incidents"][0]["kind"] == "offline"
    token = c.post(path + "/access/rotate").json()["token"]
    assert send().status_code == 401
    assert send(token).is_success
    c.post(path + "/access/disable").raise_for_status()
    assert send(token).status_code == 401
    now[0] += 86401
    ops.sweep()
    assert not c.get(path).json()["samples"]


def test_machine_scope_and_logs(rig):
    c, u, project, path, now, send = rig
    key = path.split("/")[-1]
    for n in range(6):
        now[0] += 60
        send(
            lines=[f"Error {n}.{i}" for i in range(39)] + ["Authorization: restricted"]
        ).raise_for_status()
    query = dict(source="machine", key=key)
    u.update(admin=False, rules=[dict(actions=["view", "operate", "logs"], deny=False, project="other")])
    assert c.get(path).status_code == 403
    assert c.post("/logs", json=query).status_code == 403
    assert project not in TestClient(cloud.app).get("/dashboard").json()["projects"]
    u["rules"][0]["project"] = project
    assert project in TestClient(cloud.app).get("/dashboard").json()["projects"]
    first = c.post("/logs", json=query).json()
    assert c.post("/logs", json=dict(**query, level="warn")).json()["rows"] == []
    second = c.post("/logs", json=dict(**query, level="error", before=first["before"])).json()
    assert len({x["text"] for x in first["rows"] + second["rows"]}) == 234
    assert len(c.post("/logs", json=dict(**query, text="error 1.")).json()["rows"]) == 39
    u["rules"].append(dict(actions=["logs", "operate"], deny=True, resource="edge"))
    assert not c.get(path).json()["canLogs"]
    assert c.post("/logs", json=query).status_code == 403
    assert c.put(path, json=dict(revision=1, logs=True)).status_code == 403
    assert c.post(path + "/access/rotate").status_code == 403


def test_link_and_middleware(rig):
    c, u, project, path, now, send = rig
    s = example("aws.server")
    s.project = project
    key = uuid.uuid4().hex
    with db("cloud") as conn:
        conn.execute(
            "INSERT INTO assets(id,spec,state,product,facts,updated) VALUES(?,?,'managed',?,?,?)",
            (key, s.model_dump_json(), s.product, json.dumps({"id": "i-demo"}), now[0]),
        )
        conn.execute(
            "INSERT INTO telemetry VALUES(?,?,?,?,?,?)",
            (key, "Nginx", now[0], 2, 3, json.dumps(["ready", "ready"])),
        )
    m = c.post("/machines", json=dict(asset=key, project="other")).json()
    assert c.get("/machines/" + m["id"]).json()["project"] == project
    assert c.post("/machines", json=dict(asset=key)).status_code == 409
    q = dict(source="middleware", key=key, component="Nginx")
    assert len(c.post("/logs", json=q).json()["rows"]) == 1
    u.update(admin=False, rules=[dict(actions=["logs"], deny=False, project=project)])
    assert c.post("/logs", json=q).status_code == 403


def test_sensor_incremental_read(tmp_path):
    p = tmp_path / "test.log"
    p.write_text("old\n")
    lines, cursor = sensor.tail(p, None)
    assert not lines
    with p.open("a") as f:
        f.write("new\npassword=test\npart")
    lines, cursor = sensor.tail(p, cursor)
    assert lines == ["new"]
    with p.open("a") as f:
        f.write("ial\n")
    assert sensor.tail(p, cursor)[0] == ["partial"]


def test_alert_delivery_and_order(rig, monkeypatch):
    import asyncio
    import hmac

    import httpx

    from services import notifications as n

    c, u, project, path, now, send = rig
    monkeypatch.setattr(n, "URL", "https://alerts.invalid/" + project)
    monkeypatch.setattr(n, "KEY", b"K" * 32)
    monkeypatch.setattr(n, "time", SimpleNamespace(time=lambda: now[0]))
    send(disk=98, lines=["private-line"]).raise_for_status()
    now[0] += 20
    send(disk=97).raise_for_status()
    now[0] += 20
    send(disk=50, cpu=10, memory=20).raise_for_status()
    requests = []

    def handle(request):
        assert b"private-line" not in request.content
        data = json.loads(request.content)
        assert request.headers["Idempotency-Key"] == data["id"]
        signed = request.headers["X-Atlas-Timestamp"].encode() + b"." + request.content
        assert hmac.digest(n.KEY, signed, "sha256").hex() == request.headers["X-Atlas-Signature"]
        requests.append(data)
        return httpx.Response(503 if len(requests) == 1 else 204)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            assert await n.deliver(client)
            assert not await n.deliver(client)
            now[0] += 16
            assert await n.deliver(client)
            assert await n.deliver(client)
            assert not await n.deliver(client)

    asyncio.run(scenario())
    assert [r["phase"] for r in requests] == ["opened", "opened", "resolved"]
    assert requests[0] == requests[1]
    assert requests[0]["incident"] == requests[-1]["incident"]
    result = c.get("/deliveries")
    assert n.URL not in result.text and n.KEY.decode() not in result.text
    assert result.json()["counts"]["sent"] >= 2
    u["admin"] = False
    assert c.get("/deliveries").status_code == 403


def test_notification_crash_and_failure(rig, monkeypatch):
    from services import notifications as n

    c, u, project, path, now, send = rig
    monkeypatch.setattr(n, "KEY", b"L" * 32)
    monkeypatch.setattr(n, "URL", "http://alerts.invalid/" + project)
    assert n.configured() == "invalid"
    url = "https://alerts.invalid/" + project
    monkeypatch.setattr(n, "URL", url)
    send(disk=99).raise_for_status()
    abandoned = n.claim(now[0])
    assert not n.claim(now[0] + 20)
    monkeypatch.setattr(n, "URL", url + "/other")
    assert not n.claim(now[0] + 31)
    monkeypatch.setattr(n, "URL", url)
    for _ in range(4):
        row = n.claim(now[0] + 5000)
        assert row["id"] == abandoned["id"]
        n.finish(row, False, "HTTP 503")
    assert not n.claim(now[0] + 6000)
    assert c.get("/deliveries").json()["counts"]["failed"] >= 1
    c.post(path + "/access/disable").raise_for_status()
    assert n.claim(now[0] + 1)["phase"] == "closed"


def test_ticket_flow(rig):
    c, u, project, path, now, send = rig
    assert send(disk=97).is_success
    u.update(admin=False, rules=[dict(actions=["view", "operate"], deny=False, project=project)])

    def listing():
        return c.get("/tickets").json()["rows"]

    t = listing()[0]
    key = t["id"]
    url = "/tickets/" + key
    assert t["state"] == "new"
    seen = c.get("/notices").json()
    assert seen["count"] == 1
    now[0] += 901
    ops.sweep()
    ops.sweep()
    assert next(r["state"] for r in listing() if r["id"] == key) == "urgent"
    events = c.get(url).json()
    assert [r["action"] for r in events] == ["opened", "escalate"]
    assert c.post("/notices", json={"through": seen["through"]}).is_success
    assert c.get("/notices").json()["count"] >= 1
    data = dict(note="test", version=events[-1]["seq"], action="close")
    assert c.post(url, json=data).status_code == 409
    data.update(action="comment")
    u["rules"][0]["actions"] = ["view"]
    assert c.post(url, json=data).status_code == 403
    u["rules"][0]["project"] = "other"
    assert not listing() and c.get(url).status_code == 403
    u["rules"] = [dict(actions=["view", "operate"], deny=False, project=project)]
    assert c.post(url, json=data).is_success
    assert c.post(url, json=data).status_code == 409
    assert c.post(path + "/ack/" + key, json={"note": "working"}).is_success
    assert send(cpu=2, memory=20, disk=10).is_success
    ticket = next(r for r in listing() if r["id"] == key)
    assert ticket["state"] == "review"
    data.update(action="close", version=ticket["version"])
    assert c.post(url, json=data).is_success
    assert c.post(url, json=data).status_code == 409
    assert listing()[0]["state"] == "closed"
    assert c.get(url).json()[-1]["actor"] == "alice"


def test_history_windows_and_access(rig):
    client, user, project, path, now, send = rig
    key = path.split("/")[-1]
    query = dict(source="machine", key=key, minutes=10080)
    now[0] -= 3 * 86400
    send(cpu=20, lines=["warning history"]).raise_for_status()
    now[0] += 60
    send(cpu=60).raise_for_status()
    now[0] += 3 * 86400 - 60
    endpoint = "/trends/machine/" + key
    # Straddling a bucket boundary must keep both peaks; move the window to combine them.
    assert len(client.get(endpoint).json()["groups"]["机器"]) == 2
    now[0] += 1800
    r = client.get(endpoint).json()
    data = r["groups"]["机器"]
    assert r["step"] == 3600 and len(data) == 1
    assert data[0]["cpu"] == 40 and data[0]["cpu_peak"] == 60
    assert client.get(endpoint + "?days=31").status_code == 422
    assert client.post("/logs", json=query).json()["rows"][0]["level"] == "warn"
    assert not client.post("/logs", json={**query, "minutes": 1440}).json()["rows"]
    user.update(admin=False, rules=[dict(actions=["view"], deny=False, project=project)])
    assert client.post("/logs", json=query).status_code == 403
    assert client.get(endpoint).status_code == 200
    user["rules"] = []
    assert client.get(endpoint).status_code == 403


def test_component_history_and_retention(rig):
    client, user, project, _, now, _send = rig
    key = uuid.uuid4().hex
    spec = example("aws.server")
    spec.project = project
    with db("cloud") as conn:
        conn.execute("INSERT INTO assets(id,spec) VALUES(?,?)", (key, spec.model_dump_json()))
        for age in (2, 10, 31):
            conn.execute(
                "INSERT INTO telemetry VALUES(?,?,?,?,?,?)",
                (key, "app", now[0] - age * 86400, 143, None, '["abc"]'),
            )
    ops.history.prune(now[0])
    with db("cloud") as conn:
        assert [
            r[0] for r in conn.execute("SELECT lines FROM telemetry WHERE asset=? ORDER BY at", (key,))
        ] == ["[]", '["abc"]']
    path = "/trends/middleware/" + key
    r = client.get(path + "?days=30").json()
    assert r["step"] == 21600
    assert len(r["groups"]["app"]) == 2
    assert r["groups"]["app"][0]["memory"] is None
    assert r["groups"]["app"][0]["cpu_peak"] == 143
    assert "abc" not in json.dumps(r)
    assert len(client.get(path).json()["groups"]["app"]) == 1
    user.update(admin=False, rules=[])
    assert client.get(path).status_code == 403


def test_archive_outbox_and_access(rig, monkeypatch):
    from services import archive

    c, u, _, path, now, send = rig
    key = path.split("/")[-1]
    url = f"/trends/machine/{key}?days=90"
    assert c.get(url).status_code == 503
    monkeypatch.setattr(archive, "ENABLED", True)
    send(hostname="privatehost", lines=["info ready", "Authorization: restricted"]).raise_for_status()
    with db("operations") as conn:
        archive.enqueue(conn, "machine", key, "机器", now[0])

    def offline(*args):
        raise OSError("offline")

    monkeypatch.setattr(archive, "request", offline)
    with pytest.raises(OSError):
        archive.batch()
    assert c.get("/archive-status").json()["pending"] == 1
    search = dict(source="machine", key=key, minutes=43200)
    assert c.post("/logs", json=search).status_code == 503
    assert c.post("/logs", json={**search, "minutes": 60}).json()["rows"][0]["text"] == "info ready"
    calls = []
    monkeypatch.setattr(archive, "request", lambda *args: calls.append(args))
    u.update(admin=False, rules=[])
    assert "pending" not in c.get("/archive-status").json()
    assert c.get(url).status_code == 403
    assert c.post("/logs", json=search).status_code == 403
    assert not calls
    assert archive.batch() == 1 and archive.batch() == 0
    body = calls[0][1]
    assert json.loads(body)["logs"] == [["info", "info ready"]]
    assert "privatehost" not in body and "restricted" not in body
