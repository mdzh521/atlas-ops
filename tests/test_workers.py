import ipaddress
import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scripts.validate import example
from services import agents, cloud, state, vpc_worker
from services.catalog import render
from services.common import db, identity


@pytest.mark.parametrize("provider", ["aws", "ali", "gcp"])
def test_scoped_render(provider):
    s = example(provider + ".server")
    s.agent = "a" * 32
    s.connection = "b" * 32
    s.agent_vpc = "vpc-alpha"
    if provider == "gcp":
        s.params["subnetwork"] = "apps"
    cfg = render(s, "sample")
    vm = cfg["resource"][s.product_info()["type"]]["managed"]
    assert "vpc-alpha" in vm["lifecycle"]["precondition"][0]["condition"]
    assert "metadata_startup_script" not in vm and "user_data" not in vm
    s.apps = []
    with pytest.raises(HTTPException):
        render(s, "sample")


def test_claim_report(monkeypatch):
    from services import iam

    assert iam.app
    admin = dict(name="admin", admin=True, rules=[])
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: admin)
    api = TestClient(cloud.app)
    name = "edge" + uuid.uuid4().hex[:6]
    conn = api.post(
        "/connections",
        json=dict(
            name=name,
            project="team",
            cloud="aws",
            region="ap-southeast-1",
            environment="dev",
            access="SYNTHETIC",
            secret="synthetic-value",
        ),
    ).json()["id"]
    with db("cloud") as c:
        c.execute("UPDATE connections SET status='enabled' WHERE id=?", (conn,))

    def register(vpc):
        result = api.post("/agents", json=dict(name=vpc, vpc=vpc, connection=conn)).json()
        return result["id"], {"X-Worker-Token": result["token"]}

    agent, headers = register("vpc-a")
    _, other = register("vpc-b")
    assert headers["X-Worker-Token"] not in api.get("/agents").text
    s = example("aws.server")
    s.agent = agent
    s.agent_vpc = "vpc-a"
    s.connection = conn
    s.name = name
    key = uuid.uuid4().hex
    with db("cloud") as c:
        c.execute(
            "INSERT INTO assets(id,spec,name,product,region,project,environment,external,state,facts) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                s.model_dump_json(),
                name,
                s.product,
                s.region,
                s.project,
                s.environment,
                "i-test",
                "managed",
                json.dumps(dict(private_ip="10.0.1.8", id="i-test")),
            ),
        )
        agents.enqueue(c, key, s, "admin")

    def claim(h):
        return api.post("/agent/claim", headers=h, json={})

    assert claim({}).status_code == 401
    assert claim(other).json() == {}
    task = claim(headers).json()
    assert task["address"] == "10.0.1.8" and task["asset"] == key
    assert claim(headers).json() == {}
    result = dict(asset=key, lease=task["lease"], result="failed")

    def report(h):
        return api.post("/agent/report", headers=h, json=result)

    assert report(other).status_code == 409
    assert report(headers).is_success
    assert report(headers).status_code == 409
    assert api.post("/assets/" + key + "/middleware/retry", json={}).is_success
    token = api.post("/agents/" + agent + "/rotate", json={}).json()["token"]
    assert claim(headers).status_code == 401
    headers = {"X-Worker-Token": token}
    fresh = claim(headers).json()
    assert report(headers).status_code == 409
    result.update(lease=fresh["lease"], result="healthy")
    assert report(headers).is_success
    assert api.get("/assets/" + key).json()["deployment"]["state"] == "healthy"
    assert api.delete("/agents/" + agent).is_success
    assert claim(headers).status_code == 401


def test_private_agent(monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append((args, kw))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(vpc_worker.subprocess, "run", run)
    cfg = dict(
        id="worker",
        user="ops",
        allowed=[ipaddress.IPv4Network("10.1.0.0/16")],
        hosts="/tmp/trust",
        key="/tmp/key",
        vpc="vpc-a",
    )
    task = dict(
        asset="a" * 32,
        agent="worker",
        vpc="vpc-a",
        address="10.1.2.3",
        apps=[dict(name="Nginx", port=80, version="1.28-alpine", option=2, memory=512, cpus=1)],
        exposed=[],
    )
    assert vpc_worker.deploy(dict(task, vpc="vpc-b"), cfg) == "rejected"
    assert vpc_worker.deploy(dict(task, address="10.2.2.3"), cfg) == "rejected"
    assert not calls
    assert vpc_worker.deploy(task, cfg) == "healthy"
    args, kw = calls[-1]
    assert "ops@10.1.2.3" in args and "-oStrictHostKeyChecking=yes" in args
    assert "nginx:1.28-alpine" in kw["input"] and "127.0.0.1:80:80" in kw["input"]


def test_s3_guards(tmp_path, monkeypatch):
    key = uuid.uuid4().hex
    credentials = tmp_path / "creds"
    credentials.write_text("[atlas-state]")
    monkeypatch.setenv("ATLAS_STATE_REQUIRED", "1")
    with pytest.raises(HTTPException):
        state.settings(key)
    monkeypatch.setenv("ATLAS_STATE_BUCKET", "test-bucket")
    monkeypatch.setenv("ATLAS_STATE_REGION", "us-east-1")
    monkeypatch.setenv("ATLAS_STATE_FILE", str(credentials))
    monkeypatch.setattr(
        state, "client", lambda _: SimpleNamespace(get_bucket_versioning=lambda **kw: {})
    )
    with pytest.raises(HTTPException):
        state.preflight(state.settings(key))
    monkeypatch.setattr(state, "preflight", lambda _: None)
    monkeypatch.setattr(state, "exists", lambda *_: False)
    cfg = {"terraform": {}}
    row = dict(id=key, facts="{}")
    state.prepare(tmp_path, row, cfg)
    backend = cfg["terraform"]["backend"]["s3"]
    assert backend["encrypt"] and backend["use_lockfile"] and backend["profile"] == "atlas-state"
    with pytest.raises(HTTPException):
        state.prepare(tmp_path, dict(row, facts='{"id":"old"}'), cfg)
    monkeypatch.setenv("ATLAS_STATE_PREFIX", "wrong")
    with pytest.raises(HTTPException):
        state.prepare(tmp_path, row, cfg)
