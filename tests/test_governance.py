from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud, worker
from services.common import db, identity
from services.iam import Grant


def test_connection_and_budget(monkeypatch):
    user = dict(admin=True, name="admin", rules=[])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    client = TestClient(cloud.app)
    s = example("aws.network").model_dump()
    ids = []
    for name in ("quota-a", "quota-b"):
        result = client.post(
            "/connections",
            json=dict(
                name=name,
                cloud="aws",
                project=s["project"],
                environment=s["environment"],
                region=s["region"],
                access="SYNTHETIC",
                secret="synthetic-value",
            ),
        )
        key = result.json()["id"]
        ids.append(key)
        with db("cloud") as c:
            c.execute("UPDATE connections SET status='enabled' WHERE id=?", (key,))
    a, b = ids
    url = f"/connections/{a}/limits"

    def configure(**body):
        r = client.put(url, json=body)
        assert r.is_success, r.text
        return r.json()

    configure(caps={"network": 0})
    s.update(connection=a, name="quota-one")
    assert client.post("/assets", json=s).status_code == 409
    configure(budget=100)
    assert client.post("/assets", json=s).status_code == 409
    configure(budget=100, rates={"network": 75})
    s.update(external="vpc-syntheticquota")
    result = client.post("/assets", json=s)
    assert result.is_success, result.text
    key = result.json()["id"]
    monkeypatch.setattr(worker, "tf", lambda *args: (_ for _ in ()).throw(RuntimeError("fixture")))
    assert worker.once()
    assert client.get(url).json()["used"] == 75
    assert (
        client.post("/assets", json=dict(s, name="quota-two", external="vpc-syntheticother")).status_code
        == 409
    )
    assert client.get(f"/connections/{b}/limits").json()["used"] == 0
    reports = {r["id"]: r for r in client.get("/costs").json()}
    assert reports[a]["used"] == 75 and reports[b]["used"] == 0
    assert not {"secret", "inventory", "access"} & reports[a].keys()
    configure(currency="CNY")
    report = next(r for r in client.get("/costs").json() if r["id"] == a)
    assert report["currency"] == "CNY" and report["missing"] == ["network"]
    user.update(
        admin=False,
        name="viewer",
        rules=[
            Grant(
                subject="viewer", role="ops", connection=b, actions=["view", "plan", "import"]
            ).model_dump()
        ],
    )
    assert client.get("/costs").status_code == 403
    assert client.get(url).status_code == 403
    assert client.get("/assets/" + key).status_code == 403
    assert client.post("/review", json=s).status_code == 403
    assert client.post("/review", json=dict(s, connection=b)).is_success
    assert [v["id"] for v in client.get("/connections").json()["items"]] == [b]
    user["rules"][0]["connection"] = "*"
    assert client.get("/assets/" + key).is_success
    monkeypatch.setattr(cloud, "LIVE", True)
    assert client.post("/review", json=dict(s, connection="")).status_code == 403
