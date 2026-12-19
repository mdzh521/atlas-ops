import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud, worker
from services.catalog import render
from services.common import db, identity
from services.foundation import Foundation
from services.iam import Grant


def base():
    s = example("aws.network")
    s.name = "protected-network"
    s.foundation = Foundation(
        nat="zonal",
        endpoints=["s3", "dynamodb", "ssm"],
        ports=[443],
        subnets=[
            dict(name=role + "-" + z, zone=s.region + z, role=role, cidr=f"10.0.{idx}.0/24")
            for idx, (role, z) in enumerate(
                [("public", "a"), ("private", "a"), ("public", "b"), ("private", "b"), ("isolated", "a")]
            )
        ],
    )
    return s


def test_zonal():
    s = base()
    resources = render(s, "test")["resource"]
    assert len(resources["aws_nat_gateway"]) == 2
    assert len(resources["aws_route_table_association"]) == 5
    assert "net_isolated-a" not in resources["aws_route"]
    for z in "ab":
        route = resources["aws_route"]["net_private-" + z]
        assert s.region + z in route["nat_gateway_id"]
    assert len(resources["aws_vpc_endpoint"]["net_s3"]["route_table_ids"]) == 5
    assert len(resources["aws_vpc_endpoint"]["net_ssm"]["subnet_ids"]) == 2
    assert all(
        obj["lifecycle"]["prevent_destroy"] for blocks in resources.values() for obj in blocks.values()
    )


@pytest.mark.parametrize(
    "change",
    [
        "overlap",
        "wrong_zone",
        "outside",
        "duplicate",
        "public_ip",
        "no_gateway",
        "endpoint",
        "dns",
        "import",
    ],
)
def test_denied(change):
    s = base()
    f = s.foundation
    sub = f.subnets[-1]
    if change == "overlap":
        sub.cidr = "10.0.1.128/25"
    if change == "outside":
        sub.cidr = "10.1.0.0/24"
    if change == "wrong_zone":
        sub.zone = "us-east-1a"
    if change == "duplicate":
        sub.name = "public-a"
    if change == "public_ip":
        sub.public_ip = True
    if change == "no_gateway":
        f.subnets.pop(0)
    if change == "endpoint":
        f.endpoints = ["oss"]
    if change == "dns":
        s.params["enable_dns_support"] = s.params["enable_dns_hostnames"] = False
    if change == "import":
        s.external = "vpc-import"
    with pytest.raises(HTTPException):
        render(s, "test")


def test_foundation_lock(monkeypatch):
    s = base()
    user = dict(
        name="admin",
        admin=False,
        rules=[Grant(subject="admin", role="dev", actions=["plan"]).model_dump()],
    )
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    c = TestClient(cloud.app)
    assert c.post("/assets", json=s.model_dump()).status_code == 403
    user["admin"] = True
    key = c.post("/assets", json=s.model_dump()).json()["id"]
    assert worker.once()
    facts = dict(
        id="vpc-managed", related=[dict(id="subnet-managed", address="aws_subnet.net_private-a")]
    )
    with db("cloud") as conn:
        conn.execute("UPDATE assets SET facts=?,state='managed' WHERE id=?", (json.dumps(facts), key))
    path = "/assets/" + key + "/plan"
    assert c.post(path, json={"foundation": None}).status_code == 409
    assert c.post(path, json={"params": {"cidr_block": "10.10.0.0/16"}}).status_code == 409
    child = example("aws.network_subnet")
    child.external = "subnet-managed"
    assert c.post("/assets", json=child.model_dump()).status_code == 409
    f = s.foundation.model_dump()
    f["routes"] = [
        dict(subnet="private-a", destination="10.20.0.0/16", target="peer", next_hop="vpc-12345678")
    ]
    assert c.post(path, json={"foundation": f}).status_code == 200
    assert worker.once()
    f["routes"][0]["destination"] = "10.21.0.0/16"
    assert c.post(path, json={"foundation": f}).status_code == 200
    assert worker.once()
    with db("cloud") as conn:
        conn.execute("INSERT INTO route_locks VALUES(?,1)", (key,))
    assert c.post(path, json={"foundation": s.foundation.model_dump()}).status_code == 409


def test_google_services():
    s = example("gcp.network")
    s.foundation = Foundation(
        subnets=[dict(name="app", cidr="10.24.0.0/24")], services_cidr="10.24.0.0/16"
    )
    with pytest.raises(HTTPException):
        render(s, "test")
    s.foundation.services_cidr = "10.40.0.0/16"
    r = render(s, "test")["resource"]
    assert "google_service_networking_connection" in r and "google_compute_router_nat" not in r


def test_ali():
    s = example("ali.network")
    s.foundation = Foundation(
        subnets=[dict(name="app", cidr="10.0.0.0/24", zone=s.region + "-a")], endpoints=["oss"]
    )
    with pytest.raises(HTTPException):
        render(s, "test")
    s.foundation.bucket = "sample-archive"
    r = render(s, "test")["resource"]
    assert "sample-archive" in r["alicloud_vpc_gateway_endpoint"]["net_oss"]["policy_document"]
    assert "alicloud_nat_gateway" not in r


def test_acl_peer():
    s = base()
    f = s.foundation.model_dump()
    f.update(
        acl_subnets=["private-a"],
        acl_rules=[
            dict(
                number=120,
                direction="out",
                protocol="udp",
                action="allow",
                cidr="10.60.0.0/16",
                start=53,
                end=53,
            )
        ],
        routes=[
            dict(
                subnet="private-" + z, destination="10.60.0.0/16", target="peer", next_hop="vpc-12345678"
            )
            for z in "ab"
        ],
    )
    s.foundation = Foundation(**f)
    r = render(s, "demo")["resource"]
    assert len(r["aws_vpc_peering_connection"]) == 1
    assert r["aws_network_acl_rule"]["net_out120"]["egress"]
    assert r["aws_route"]["net_custom_1"]["route_table_id"].endswith("net_private-b.id}")


@pytest.mark.parametrize("kind", ["scope", "local", "target", "repeat", "acl", "direction", "ports"])
def test_invalid_routes(kind):
    s = base()
    f = s.foundation.model_dump()
    route = dict(subnet="private-a", destination="10.60.0.0/16", target="peer", next_hop="vpc-12345678")
    f.update(
        routes=[route],
        acl_subnets=["private-a"],
        acl_rules=[
            dict(direction="out", action="allow", number=100, cidr="10.0.0.0/16", protocol="all")
        ],
    )
    if kind == "scope":
        route["subnet"] = "unknown"
    if kind == "local":
        route["destination"] = "10.0.0.0/24"
    if kind == "target":
        route["next_hop"] = "vpc-invalid"
    if kind == "repeat":
        f["routes"].append(route)
    if kind == "acl":
        f["acl_subnets"] = ["unknown"]
    if kind == "direction":
        f["acl_rules"] *= 2
    if kind == "ports":
        f["acl_rules"][0]["end"] = 443
    s.foundation = Foundation(**f)
    with pytest.raises(HTTPException):
        render(s, "demo")


def test_ipam_conflict(monkeypatch):
    monkeypatch.setitem(
        cloud.app.dependency_overrides, identity, lambda: dict(name="admin", admin=True, rules=[])
    )
    client = TestClient(cloud.app)
    s = base()
    s.project = "ipam-test"
    s.foundation.strict_ipam = True
    key = client.post("/assets", json=s.model_dump()).json()["id"]
    assert worker.once()
    assert not client.post("/review", json=s.model_dump()).json()["ipam"][0]["conflict"]
    s.name = "other"
    sample = client.post("/review", json=s.model_dump()).json()["ipam"][0]
    assert sample["conflict"] and sample["suggestion"] == "10.1.0.0/16"
    assert client.post("/assets", json=s.model_dump()).status_code == 409
    s.environment = "another"
    assert not client.post("/review", json=s.model_dump()).json()["ipam"][0]["conflict"]
    assert client.get("/assets/" + key).status_code == 200
