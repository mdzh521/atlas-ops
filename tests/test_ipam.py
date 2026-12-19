from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud, worker
from services.common import db, identity
from services.foundation import Foundation
from services.iam import Grant
from services.ipam import Net, free_ranges


@pytest.fixture
def lab(monkeypatch):
    user = dict(name="admin", admin=True, rules=[])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    c = TestClient(cloud.app)
    project = uuid4().hex
    pool = dict(name="core", project=project, environment="dev", cidr="10.0.0.0/15")
    url = "/pools/" + c.post("/pools", json=pool).json()["id"]
    return c, url, pool, user


def test_free_ranges():
    assert list(free_ranges(Net("10.0.0.0/16"), [Net("10.0.0.0/8")])) == []
    assert list(free_ranges(Net("10.0.0.0/22"), [Net("10.0.1.0/24"), Net("10.0.1.0/25")])) == [
        Net("10.0.0.0/24"),
        Net("10.0.2.0/23"),
    ]


def test_pool_lifecycle(lab):
    c, url, pool, _ = lab
    assert c.post("/pools", json=dict(pool, name="other", cidr="10.1.0.0/24")).status_code == 409
    assert c.post("/pools", json=dict(pool, environment="prod")).status_code == 200
    assert c.post("/pools", json=dict(pool, name="public", cidr="8.0.0.0/8")).status_code == 422

    def hold(cidr=""):
        return c.post(url + "/reserve", json=dict(label="db", cidr=cidr))

    assert hold("10.2.0.0/16").status_code == 422
    rid = hold("10.0.0.0/24").json()["id"]
    assert c.post(url + "/leases/" + rid + "/extend", json=dict(hours=5)).is_success
    assert c.post(url + "/leases/" + rid + "/extend", json=dict(hours=8760)).status_code == 422
    assert hold("10.0.0.0/16").status_code == 409
    assert c.delete(url).status_code == 409
    other = hold().json()
    assert other["cidr"] == "10.1.0.0/16"
    assert c.delete(url + "/leases/" + other["id"]).status_code == 200
    with db("cloud") as conn:
        conn.execute("UPDATE ip_leases SET expires=0 WHERE id=?", (rid,))
    assert c.delete(url).status_code == 200


def test_concurrent(lab):
    c, url, pool, _ = lab

    def allocate(i):
        return c.post(url + "/reserve", json={"label": str(i)})

    with ThreadPoolExecutor(max_workers=4) as threads:
        results = list(threads.map(allocate, range(4)))
    assert sorted(r.status_code for r in results) == [200, 200, 409, 409]
    assert {r.json()["cidr"] for r in results if r.is_success} == {"10.0.0.0/16", "10.1.0.0/16"}


def test_roles(lab):
    c, url, pool, user = lab

    def grant(action, deny=False):
        return Grant(
            role="operator",
            subject="user",
            actions=[action],
            project=pool["project"],
            environment="dev",
            category="network",
            resource="core",
            deny=deny,
        ).model_dump()

    user.update(admin=False, name="user", rules=[grant("ipam_view")])
    assert len(c.get("/pools").json()) == 1
    assert c.post(url + "/reserve", json=dict(label="lab")).status_code == 403
    user.update(rules=[grant("ipam"), grant("ipam", True)])
    assert c.get("/pools").json() == []
    assert c.delete(url).status_code == 403


@pytest.mark.parametrize("provider", ["aws", "ali", "gcp"])
def test_bind(lab, provider):
    c, url, pool, user = lab
    rid = c.post(url + "/reserve", json=dict(label="prod")).json()["id"]
    s = example(provider + ".network")
    s.project = pool["project"]
    s.foundation = Foundation(
        strict_ipam=True,
        subnets=[
            dict(
                name="app",
                zone={"aws": "ap-southeast-1a", "ali": "ap-southeast-1-a", "gcp": ""}[provider],
                cidr="10.0.2.0/24",
            )
        ],
    )
    assert c.post("/assets", json=s.model_dump()).status_code == 409
    s.foundation.reservation = rid
    s.environment = "other"
    assert c.post("/assets", json=s.model_dump()).status_code == 409
    s.environment = "dev"
    if provider == "gcp":
        s.foundation.services_cidr = "10.2.0.0/20"
        assert c.post("/assets", json=s.model_dump()).status_code == 409
        s.foundation.services_cidr = ""
    assert c.post("/review", json=s.model_dump()).is_success
    key = c.post("/assets", json=s.model_dump()).json()["id"]
    assert worker.once()
    assert c.get("/assets/" + key).json()["state"] == "preview"
    assert c.post("/assets/" + key + "/plan", json={"foundation": None}).status_code == 409
    assert c.delete(url + "/leases/" + rid).status_code == 409
    s.name = "other-name"
    assert c.post("/assets", json=s.model_dump()).status_code == 409
    row = next(p for p in c.get("/pools").json() if p["project"] == s.project)
    assert row["free"] == 65536 and row["leases"][0]["asset"] == key
    assert row["leases"][0]["expires"] is None
    assert c.get(url + "/usage").json()[0]["id"] == key
    assert c.post(url + "/leases/" + rid + "/extend", json=dict(hours=2)).status_code == 409
    user.update(
        admin=False,
        rules=[
            Grant(role="reader", subject="admin", actions=["ipam_view"], project=s.project).model_dump()
        ],
    )
    assert c.get("/pools").json()[0]["leases"][0]["asset"] is None
    assert c.get(url + "/usage").json() == []


def test_expired_lease_and_unprivileged_claim(lab):
    c, url, pool, user = lab
    s = example("aws.network")
    s.project = pool["project"]
    rid = c.post(url + "/reserve", json=dict(label="ops")).json()["id"]
    s.foundation = Foundation(
        reservation=rid, subnets=[dict(name="app", zone="ap-southeast-1a", cidr="10.0.0.0/24")]
    )
    user.update(
        admin=False,
        rules=[
            Grant(
                role="planner",
                subject="admin",
                actions=["plan", "firewall", "ipam_view"],
                project=s.project,
            ).model_dump()
        ],
    )
    assert c.post("/assets", json=s.model_dump()).status_code == 403
    user.update(admin=True)
    with db("cloud") as conn:
        conn.execute("UPDATE ip_leases SET expires=1 WHERE id=?", (rid,))
    assert c.post("/review", json=s.model_dump()).status_code == 409
    assert c.post("/assets", json=s.model_dump()).status_code == 409
    assert c.post(url + "/reserve", json=dict(label="reuse")).json()["cidr"] == "10.0.0.0/16"


def test_parent_and_subnet(lab):
    c, url, pool, _ = lab
    s = example("aws.network")
    s.project = pool["project"]
    rid = c.post(url + "/reserve", json=dict(label="ops")).json()["id"]
    s.foundation = Foundation(
        reservation=rid,
        strict_ipam=True,
        subnets=[dict(name="app", zone="ap-southeast-1a", cidr="10.0.0.0/24")],
    )
    key = c.post("/assets", json=s.model_dump()).json()["id"]
    assert worker.once()
    with db("cloud") as conn:
        conn.execute("UPDATE assets SET external='vpc-example' WHERE id=?", (key,))
    child = example("aws.network_subnet")
    child.project = s.project
    child.params.update(cidr_block="10.0.22.0/24", vpc_id="vpc-other")
    assert c.post("/assets", json=child.model_dump()).status_code == 409
    child.params.update(vpc_id="vpc-example")
    assert c.post("/assets", json=child.model_dump()).status_code == 200
    assert worker.once()
    assert c.post("/review", json=s.model_dump()).is_success
    assert len(c.get(url + "/usage").json()) == 2
