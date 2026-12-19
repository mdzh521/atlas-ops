import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud, connections, worker
from services.catalog import render
from services.common import db, identity
from services.firewall import Firewall, Machine, Rule

ADMIN = {"name": "admin", "admin": True, "rules": []}


def host(provider):
    s = example(provider + ".server")
    s.params.pop("security_groups", None)
    s.params.pop("vpc_security_group_ids", None)
    s.security = Firewall(
        sources={"PostgreSQL": ["10.2.0.0/16"]}, custom=[Rule(port=22, source="10.1.2.3/32")]
    )
    s.apps[1].port = 16543
    s.machine = Machine(protected=True, private_ip="10.1.2.5", data_disk_gb=40, tags={"owner": "dev"})
    return s


@pytest.mark.parametrize("provider", ["aws", "ali", "gcp"])
def test_firewall(provider):
    s = host(provider)
    cfg = render(s, "test-project")
    rs = cfg["resource"]
    vm = rs[s.product_info()["type"]]["managed"]
    script = vm.get("user_data", vm.get("metadata_startup_script"))
    assert "0.0.0.0:16543:5432" in script and "127.0.0.1:6379:6379" in script
    if provider == "aws":
        assert rs["aws_security_group"]["host"]["vpc_id"] == "$" + "{data.aws_subnet.selected.vpc_id}"
        assert vm["vpc_security_group_ids"] == ["$" + "{aws_security_group.host.id}"]
        assert {v["from_port"] for v in rs["aws_vpc_security_group_ingress_rule"].values()} == {
            22,
            16543,
        }
    elif provider == "ali":
        assert vm["security_groups"] == ["$" + "{alicloud_security_group.host.id}"]
        assert {v["port_range"] for v in rs["alicloud_security_group_rule"].values()} == {
            "22/22",
            "16543/16543",
        }
    else:
        assert all(v["target_tags"] == vm["tags"] for v in rs["google_compute_firewall"].values())
        assert {v["allow"][0]["ports"][0] for v in rs["google_compute_firewall"].values()} == {
            "22",
            "16543",
        }
        assert "google_compute_disk" in rs
    assert s.connection == ""


@pytest.mark.parametrize("source", ["0.0.0.0/0", "10.1.2.3/8", "8.8.8.8/32", "bad", "::/0"])
def test_protected_databases(source):
    s = host("aws")
    s.security.sources["PostgreSQL"] = [source]
    with pytest.raises(HTTPException):
        render(s, "test")


def test_rule_constraints():
    s = host("ali")
    s.security.sources["Nginx"] = ["0.0.0.0/0"]
    with pytest.raises(HTTPException):
        render(s, "test")
    s.security.public_web = True
    assert len(render(s, "test")["resource"]["alicloud_security_group_rule"]) == 3
    s.security.custom.append(Rule(port=16543, source="10.1.0.0/24"))
    with pytest.raises(HTTPException):
        render(s, "test")
    s.security.custom.pop()
    s.security.custom.append(Rule(port=20, end=25, source="10.1.2.0/24"))
    with pytest.raises(HTTPException):
        render(s, "test")


def test_primary_record(monkeypatch):
    resources = [
        dict(mode="data", name="selected", values={"id": "subnet-q"}),
        dict(mode="managed", address="aws_security_group.host", name="host", values={"id": "sg-test"}),
        dict(mode="managed", name="managed", values={"id": "i-123", "password": "redact"}),
    ]
    monkeypatch.setattr(
        worker, "tf", lambda *args: json.dumps({"values": {"root_module": {"resources": resources}}})
    )
    result = worker.summary(None)
    assert (
        result["id"] == "i-123" and "password" not in result and result["related"][0]["id"] == "sg-test"
    )
    resources.pop()
    with pytest.raises(RuntimeError):
        worker.summary(None)


def test_verified_target(monkeypatch):
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: ADMIN)
    c = TestClient(cloud.app)
    obj = dict(
        name="demo-connection",
        cloud="aws",
        project="team",
        environment="dev",
        region="ap-southeast-1",
        access="TESTVALUE123",
        secret="synthetic-access-key",
        dual=True,
    )
    key = c.post("/connections", json=obj).json()["id"]
    path = "/connections/" + key
    assert c.post(path + "/enable").status_code == 409

    def tf(*args):
        assert connections.runtime.get()["AWS_SECRET_ACCESS_KEY"] == obj["secret"]
        return json.dumps(
            {
                "planned_values": {
                    "outputs": {"account": {"value": "123"}, "subnets": {"value": ["subnet-a"]}}
                }
            }
        )

    assert connections.verify_once(tf)
    assert connections.runtime.get() is None
    assert c.post(path + "/enable").is_success
    assert obj["secret"] not in c.get("/connections").text
    with db("cloud") as dbconn:
        sealed = connections.lookup(dbconn, key)["secret"]
        assert obj["secret"].encode() not in sealed
    s = host("aws").model_dump()
    s["name"] = "named-account"
    assert c.post("/review", json=s).json()["live"] is False
    a = c.post("/assets", json=s).json()["id"]
    assert worker.once()
    s["connection"] = key
    assert c.post("/review", json=s).json()["live"] is True
    assert c.post("/preview", json=dict(s, environment="prod")).status_code == 403
    assert c.post("/assets/" + a + "/plan", json={"connection": key}).is_success

    def fake(p, *args):
        assert connections.runtime.get()["AWS_ACCESS_KEY_ID"] == obj["access"]
        if args[0] == "plan":
            (p / "saved.plan").write_text("demo")
        return '{"resource_changes":[]}'

    monkeypatch.setattr(worker, "tf", fake)
    assert worker.once()
    assert connections.runtime.get() is None
    plan = c.get("/assets/" + a).json()["plan"]
    assert plan
    assert c.post("/assets/" + a + "/apply", json={"plan": plan}).status_code == 403
    replacement = {"access": obj["access"], "secret": "synthetic-rotated-secret"}
    assert c.put(path + "/credentials", json=replacement).status_code == 409
    assert c.post(path + "/pause").is_success
    assert c.put(path + "/credentials", json=replacement).is_success
    assert c.get("/assets/" + a).json()["plan"] is None
    assert connections.verify_once(
        lambda *args: json.dumps({"planned_values": {"outputs": {"account": {"value": "999"}}}})
    )
    assert c.post(path + "/enable").status_code == 409
    assert c.put(path + "/credentials", json=replacement).is_success
    obj.update(replacement)
    assert connections.verify_once(tf)
    assert c.post(path + "/enable").is_success
    assert c.post(path + "/pause").is_success
    assert c.post("/assets/" + a + "/plan", json={}).status_code == 409
    assert c.post(path + "/remove").status_code == 409


def test_firewall_permission(monkeypatch):
    from services.iam import Grant

    rule = Grant(subject="tester", actions=["plan"], role="Builder", project="team").model_dump()
    user = dict(name="tester", admin=False, rules=[rule])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    c = TestClient(cloud.app)
    s = host("ali").model_dump()
    assert c.post("/review", json=s).status_code == 403
    rule["actions"].append("firewall")
    assert c.post("/review", json=s).is_success
    assert (
        c.post(
            "/connections",
            json=dict(name="account", cloud="aws", project="team", environment="qa", region="us-east-1"),
        ).status_code
        == 403
    )


def test_existing_disk_and_bootstrap_guards(monkeypatch):
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: ADMIN)
    client = TestClient(cloud.app)
    spec = host("aws")
    spec.name = "existing-host"
    key = client.post("/assets", json=spec.model_dump()).json()["id"]
    assert worker.once()
    with db("cloud") as c:
        c.execute(
            "UPDATE assets SET state='managed',facts=? WHERE id=?",
            (json.dumps({"id": "i-current"}), key),
        )
    for params in [
        {"machine": None},
        {"machine": {"data_disk_gb": 30}},
        {"machine": {"data_disk_gb": 40, "disk_class": "standard"}},
        {"apps": []},
        {"security": None},
    ]:
        assert client.post(f"/assets/{key}/plan", json=params).status_code == 409


def test_rule_deletion_scope():
    def deletion(kind, name):
        return worker.changes(
            {
                "resource_changes": [
                    dict(
                        type=kind, name=name, address=kind + "." + name, change=dict(actions=["delete"])
                    )
                ]
            }
        )

    assert deletion("google_compute_firewall", "in_example")
    for r, n in [
        ("aws_instance", "managed"),
        ("aws_security_group", "host"),
        ("google_compute_firewall", "managed"),
    ]:
        with pytest.raises(RuntimeError):
            deletion(r, n)
