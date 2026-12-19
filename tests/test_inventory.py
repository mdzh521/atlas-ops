import json

import pytest
from fastapi.testclient import TestClient

from services import cloud, inventory
from services.common import db, identity
from services.iam import Grant
from services.scanners import SOURCES, SUPPORTED, google_ids, scan_config


@pytest.mark.parametrize("product", sorted(SOURCES))
def test_scan_is_data_only(product):
    cfg = scan_config({"region": "ap-southeast-1", "cloud": product.split(".")[0]}, product)
    assert set(cfg) == {"terraform", "provider", "data", "output"}
    assert len(cfg["data"]) == 1
    assert len(SUPPORTED) == 18


@pytest.mark.parametrize(
    "kind,item,expected",
    [
        ("network", {"name": "net"}, "projects/test/global/networks/net"),
        ("network_subnet", {"name": "sn"}, "projects/test/regions/east/subnetworks/sn"),
        (
            "lb",
            {"name": "lb", "loadBalancingScheme": "INTERNAL", "backendService": "backend"},
            "projects/test/regions/east/forwardingRules/lb",
        ),
        ("database", {"name": "db", "region": "east"}, "projects/test/instances/db"),
        (
            "k8s",
            {"name": "cluster", "location": "east-a"},
            "projects/test/locations/east-a/clusters/cluster",
        ),
        ("server", {"name": "host"}, "projects/test/zones/east-a/instances/host"),
    ],
)
def test_google_scan(kind, item, expected):
    def fetch(url, params):
        if not params:
            return {"nextPageToken": "two"}
        assert params == {"pageToken": "two"}
        if kind == "server":
            return {
                "items": {"zones/east-a": {"instances": [item]}, "zones/west-a": {"instances": [item]}}
            }
        if kind == "k8s":
            return {"clusters": [item, dict(item, location="west")]}
        return {"items": [item]}

    assert google_ids({"region": "east", "gcp": "test"}, "gcp." + kind, fetch) == [expected]


def test_snapshot_access(monkeypatch):
    u = dict(name="admin", admin=True, rules=[])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: u)
    client = TestClient(cloud.app)
    acct = client.post(
        "/connections",
        json=dict(
            name="discovery-tests",
            project="team",
            environment="dev",
            cloud="ali",
            region="ap-southeast-1",
            access="SYNTHETIC",
            secret="synthetic-value",
        ),
    ).json()["id"]
    with db("cloud") as c:
        c.execute("UPDATE connections SET status='enabled',checked=1 WHERE id=?", (acct,))
    path = "/scans/" + acct + "/ali.server"
    assert client.post("/scans/" + acct + "/aws.server").status_code == 422
    key = client.post(path).json()["id"]
    assert client.post(path).status_code == 409

    def fake(*args):
        return json.dumps(
            {"planned_values": {"outputs": {"found_ali_server": {"value": ["i-a", "i-b", "i-a"]}}}}
        )

    assert inventory.once(fake)
    url = "/scans/" + key
    assert len(client.get(url).json()["items"]) == 2
    u["name"] = "other"
    assert client.get(url).status_code == 404
    u.update(
        name="admin",
        admin=False,
        rules=[Grant(subject="admin", role="observer", actions=["view", "import"]).model_dump()],
    )
    assert client.get(url).status_code == 403
    assert client.post(path).status_code == 403
    u["rules"][0]["actions"] = ["discover"]
    assert not client.get(url).json()["canImport"]
    with db("cloud") as c:
        c.execute("UPDATE connections SET checked=2 WHERE id=?", (acct,))
    assert client.get(url).status_code == 409
    assert not client.get("/scans").json()
