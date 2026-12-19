import json
import time
import uuid

from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud
from services.common import db, identity


def test_project_dashboard_scope(monkeypatch):
    user = dict(name="admin", admin=True, rules=[])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    api = TestClient(cloud.app)
    prefix = uuid.uuid4().hex[:8]
    names = ["show" + prefix, "hidden" + prefix]
    keys = [uuid.uuid4().hex for _ in range(3)]
    now = time.time()
    with db("cloud") as c:
        for i, key in enumerate(keys):
            s = example("aws.server")
            s.project = names[i % 2]
            s.environment = "prod" if i == 2 else "dev"
            c.execute(
                "INSERT INTO assets(id,spec,state,updated) VALUES(?,?,'failed',?)",
                (key, s.model_dump_json(), now),
            )
            for seconds in (90, 91000, 700000):
                c.execute(
                    "INSERT INTO jobs(id,asset,state,created) VALUES(?,?,'failed',?)",
                    (uuid.uuid4().hex, key, now - seconds),
                )
            for component in ("Nginx", "Valkey"):
                c.execute(
                    "INSERT INTO telemetry VALUES(?,?,?,?,?,?)",
                    (
                        key,
                        component,
                        int(now) - (component == "Valkey"),
                        10,
                        40,
                        json.dumps(["private-data"]),
                    ),
                )
    path = "/project-groups"
    body = dict(name="研发" + prefix, projects=names)
    gid = api.post(path, json=body).json()["id"]
    assert api.post(path, json=body).status_code == 409
    assert api.post(path, json=dict(name="test", projects=["*"])).status_code == 422
    url = path + "/" + gid
    assert api.put(url, json=dict(**body, revision=1)).is_success
    assert api.put(url, json=dict(**body, revision=1)).status_code == 409
    user.update(
        name="dev",
        admin=False,
        rules=[
            dict(actions=["view"], deny=False, project=names[0]),
            dict(actions=["view"], deny=True, environment="prod"),
        ],
    )
    r = api.get("/dashboard")
    assert "private-data" not in r.text and names[1] not in r.text
    data = r.json()
    assert data["projects"] == [names[0]]
    assert data["groups"][0]["projects"] == [names[0]]
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["id"] == keys[0] and item["jobs"] == [[0, 1, 1]] and item["issues"] == ["云任务失败"]
    assert item["week"] == [[0, 1, 1], [1, 1, 1]]
    assert sorted(c["at"] for c in item["components"]) == [int(now) - 1, int(now)]
    assert len(item["components"]) == 2
    assert api.post(path, json=body).status_code == 403
    assert api.put(url, json=body).status_code == 403
    assert api.delete(url + "?revision=2").status_code == 403
    user.update(rules=[])
    assert not api.get("/dashboard").json()["groups"]
    user.update(admin=True, name="admin")
    assert api.delete(url + "?revision=1").status_code == 409
    assert api.delete(url + "?revision=2").is_success
    with db("cloud") as c:
        for key in keys:
            assert c.execute("DELETE FROM assets WHERE id=?", (key,)).rowcount == 1
            c.execute("DELETE FROM jobs WHERE asset=?", (key,))
            c.execute("DELETE FROM telemetry WHERE asset=?", (key,))


def test_dashboard_timeout_snapshot_and_week_boundaries(monkeypatch):
    from types import SimpleNamespace

    from services import projects

    api = TestClient(cloud.app)
    user = dict(name="admin", admin=True, rules=[])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    now = int(time.time())
    monkeypatch.setattr(projects, "time", SimpleNamespace(time=lambda: now))
    key = uuid.uuid4().hex
    s = example("aws.server")
    with db("cloud") as c:
        c.execute(
            "INSERT INTO assets(id,spec,state,updated) VALUES(?,?,'managed',?)",
            (key, s.model_dump_json(), now),
        )
        c.execute(
            "INSERT INTO probes VALUES(?,'health','admin',0,NULL,'running',?,'{}',NULL,NULL)",
            (key, now - 181),
        )
        for age in (0, 3599, 3600, 86400, 604799, 604800):
            c.execute(
                "INSERT INTO jobs(id,asset,state,created) VALUES(?,?,'preview',?)",
                (uuid.uuid4().hex, key, now - age),
            )
    try:
        item = next(i for i in api.get("/dashboard").json()["items"] if i["id"] == key)
        assert item["jobs"] == [[0, 2, 0], [1, 1, 0]]
        assert item["week"] == [[0, 3, 0], [1, 1, 0], [6, 1, 0]]
        assert item["issues"] == ["组件健康失败"]
        with db("cloud") as c:
            assert c.execute("SELECT state FROM probes WHERE asset=?", (key,)).fetchone()[0] == "running"
        probe = next(i for i in api.get("/monitor").json() if i["id"] == key)
        assert probe["probes"]["health"]["last"] == "failed"
    finally:
        with db("cloud") as c:
            c.execute("DELETE FROM jobs WHERE asset=?", (key,))
            c.execute("DELETE FROM probes WHERE asset=?", (key,))
            c.execute("DELETE FROM assets WHERE id=?", (key,))


def test_personal_view_ownership_and_revision(monkeypatch):
    owner = uuid.uuid4().hex
    user = dict(name=owner, admin=False, rules=[])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    api = TestClient(cloud.app)
    path = "/dashboard/views"
    b = dict(name="运营", filters=dict(project="shop", cloud="aws", period="7d"), pinned=True)
    first = api.post(path, json=b).json()["id"]
    assert api.post(path, json=b).status_code == 409
    assert api.post(path, json=dict(b, filters={"token": "bad"})).status_code == 422
    assert api.post(path, json=dict(b, filters={"period": "1y"})).status_code == 422
    assert api.post(path, json=dict(b, name="  ")).status_code == 422
    target = path + "/" + first
    user.update(name="admin", admin=True)
    assert not any(v["id"] == first for v in api.get("/dashboard").json()["views"])
    assert api.put(target, json=dict(b, revision=1)).status_code == 409
    assert api.delete(target + "?revision=1").status_code == 409
    user.update(name=owner, admin=False)
    second = api.post(path, json=dict(b, name="业务")).json()["id"]
    dash = api.get("/dashboard").json()
    assert not dash["items"] and not dash["projects"]
    assert [(x["id"], x["pinned"]) for x in dash["views"]] == [(second, True), (first, False)]
    assert api.put(target, json=dict(b, revision=1)).status_code == 409
    assert api.put(target, json=dict(b, revision=2)).is_success
    assert api.delete(target + "?revision=3").is_success
    assert api.delete(path + "/" + second + "?revision=2").is_success
    assert not api.get("/dashboard").json()["views"]
