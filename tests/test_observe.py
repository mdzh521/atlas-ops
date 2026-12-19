import json
import os
import subprocess
import time
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud, cluster, collectors, observability
from services.catalog import render
from services.common import db, identity


def test_collector_script(tmp_path, monkeypatch):
    s = example("aws.server")
    s.apps[0].metrics = True
    s.apps[1].collect_logs = True
    cmd = tmp_path / "docker"
    cmd.write_text(
        "#!/bin/sh\ncase $1 in\nstats) echo '5.2% 24.3%' ;;\nlogs) echo 'hello'; echo 'password=never' ;;\nesac\n"
    )
    cmd.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + ":" + os.environ["PATH"])
    script = "\n".join(collectors.install(s.apps))
    subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    program = script.split("'ATLAS_PY'\n")[1].split("\nATLAS_PY")[0]
    subprocess.run(["python3", "-I", "-"], input=program, text=True, cwd=tmp_path, check=True)
    samples = json.loads((tmp_path / "snapshot.json").read_text())
    assert samples["PostgreSQL"]["lines"] == ["hello"] and "cpu" not in samples["PostgreSQL"]
    assert samples["Valkey"]["cpu"] == 5.2 and "lines" not in samples["Valkey"]
    assert len(samples) == 2
    for app in s.apps:
        app.metrics = app.collect_logs = True
    bootstrap = render(s, "test-project")["resource"]["aws_instance"]["managed"]["user_data"]
    assert "atlas-collect.timer" in bootstrap and len(bootstrap.encode()) < 16384


def test_apm_aggregate():
    raw = """atlas_duration_milliseconds_count{service_name="api",status_code="STATUS_CODE_ERROR"} 1
atlas_duration_milliseconds_sum{service_name="api",status_code="STATUS_CODE_ERROR"} 25
atlas_duration_milliseconds_count{service_name="api",status_code="STATUS_CODE_OK"} 3
atlas_duration_milliseconds_sum{service_name="api",status_code="STATUS_CODE_OK"} 75
atlas_calls_total{service_name="api"} 0"""
    assert observability.aggregate(raw) == [dict(service="api", calls=4, errors=1, ms=25)]
    assert observability.aggregate("") == []


def test_apm_authorization_and_ownership(monkeypatch):
    user = dict(name="ops", admin=False, rules=[])
    monkeypatch.setitem(cluster.app.dependency_overrides, identity, lambda: user)
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    monkeypatch.setattr(
        cluster,
        "CLUSTERS",
        {"lab": dict(context="local", cloud="aws", project="team", environment="dev")},
    )
    client = TestClient(cluster.app)
    assert client.post("/observe/lab", json={}).status_code == 403
    assert client.get("/observe/lab").status_code == 403
    s = example("aws.k8s")
    s.apm = True
    user["rules"] = [dict(actions=["*"], deny=False)]
    assert TestClient(cloud.app).post("/preview", json=s.model_dump()).status_code == 403
    user["admin"] = True
    monkeypatch.setattr(cluster, "kube", lambda *a, **kw: '{"metadata":{"labels":{}}}')
    assert client.post("/observe/lab", json={}).status_code == 409
    s = example("aws.server")
    s.apm = True
    with pytest.raises(HTTPException):
        render(s, "test-project")


def test_apm_auto_deploy():
    from services import iam

    assert iam.app
    key = uuid.uuid4().hex
    s = example("aws.k8s")
    s.apm = True
    with db("cloud") as c:
        c.execute("INSERT INTO assets(id,spec,state) VALUES(?,?,'managed')", (key, s.model_dump_json()))
        c.execute("INSERT INTO addons VALUES(?,'admin','waiting',?)", (key, time.time()))
    created = []

    def kube(ctx, ns, *args, **kw):
        if args[0] == "create":
            created.append(json.loads(kw["data"]))
        return ""

    cfg = dict(asset=key, cloud="aws", project="team", environment="dev")
    observability.reconcile(kube, dict(a=cfg, b=cfg))
    assert not created
    for _ in range(2):
        observability.reconcile(kube, dict(a=cfg))
    assert [d["kind"] for d in created] == ["Namespace", "Deployment", "Service"]
    assert not created[1]["spec"]["template"]["spec"]["automountServiceAccountToken"]
    assert "nodePort" not in str(created[2])
    with db("cloud") as c:
        c.execute("DELETE FROM addons WHERE asset=?", (key,))
        c.execute("DELETE FROM assets WHERE id=?", (key,))
