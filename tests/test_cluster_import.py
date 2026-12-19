import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from services import cluster
from services import cluster_import as registry
from services.common import db, identity


@pytest.fixture
def enrollment(monkeypatch):
    user = dict(name="operator", admin=True, rules=[])
    monkeypatch.setitem(cluster.app.dependency_overrides, identity, lambda: user)
    monkeypatch.setattr(
        cluster,
        "CLUSTERS",
        {"static": dict(context="example", cloud="aws", project="p", environment="prod")},
    )
    doc = {
        "apiVersion": "v1",
        "kind": "Config",
        "current-context": "second",
        "users": [
            {"name": "one", "user": {"token": "unused-secret"}},
            {"name": "two", "user": {"token": "selected-secret"}},
        ],
        "clusters": [{"name": "docker", "cluster": {"server": "https://127.0.0.1:6443"}}],
        "contexts": [
            {"name": "first", "context": {"cluster": "docker", "user": "one"}},
            {"name": "second", "context": {"cluster": "docker", "user": "two", "namespace": "apps"}},
        ],
    }
    b = dict(
        alias="test-" + uuid.uuid4().hex[:8],
        context="second",
        project="demo",
        environment="dev",
        cloud="local",
        namespace="apps",
        desktop=True,
    )
    return TestClient(cluster.app), doc, b, user


def test_enroll_scoped_and_detach(enrollment, monkeypatch):
    api, doc, b, user = enrollment
    paths = []

    def run(cmd, **kw):
        path = Path(cmd[cmd.index("--kubeconfig") + 1])
        paths.append(path)
        raw = path.read_text()
        assert "unused-secret" not in raw and "selected-secret" in raw
        assert registry.DESKTOP in raw
        assert path.stat().st_mode & 0o077 == 0
        assert "--namespace" in cmd
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                dict(gitVersion="v1.test")
                if cmd[-1] == "/version"
                else dict(kind="DeploymentList", items=[])
            ),
        )

    monkeypatch.setattr(registry.subprocess, "run", run)
    raw = yaml.safe_dump(doc)
    inspect = api.post("/imports/inspect", json=dict(config=raw))
    assert inspect.json()["current"] == "second" and "secret" not in inspect.text
    assert not paths
    b.update(config=raw)
    alias = b["alias"]
    assert api.post("/imports", json=dict(b, alias="static")).status_code == 409
    assert api.post("/imports", json=b).is_success
    assert api.post("/imports", json=b).status_code == 409
    with db("cluster") as c:
        blob = c.execute("SELECT secret FROM imports WHERE alias=?", (alias,)).fetchone()[0]
        assert b"selected-secret" not in blob
    contexts = api.get("/contexts")
    assert "secret" not in contexts.text and contexts.json()["clusters"][alias]["imported"]
    path = f"/{alias}/apps/Deployment"
    assert api.get(path).json() == []
    assert all(not p.exists() for p in paths)
    user["admin"] = False
    assert api.get(path).status_code == 403 and alias not in api.get("/contexts").json()["clusters"]
    assert api.delete("/imports/" + alias).status_code == 403
    user["admin"] = True
    assert api.delete("/imports/" + alias).is_success
    assert api.get(path).status_code == 404
    assert api.post("/imports", json=dict(b, project="other")).status_code == 409


@pytest.mark.parametrize(
    "extra",
    [
        {"exec": {"command": "not-allowed"}},
        {"tokenFile": "/file"},
        {"client-key": "file"},
        {"auth-provider": {"name": "external"}},
        {"as": "other"},
    ],
)
def test_reject_indirect_credentials(enrollment, extra):
    api, doc, b, _ = enrollment
    doc["users"][1]["user"].update(extra)
    r = api.post("/imports", json=dict(b, config=json.dumps(doc)))
    assert r.status_code == 422 and "selected-secret" not in r.text


def test_reject_unsupported_transport(enrollment):
    api, doc, b, _ = enrollment
    for extra in (
        {"proxy-url": "http://proxy"},
        {"server": "http://host"},
        {"insecure-skip-tls-verify": True},
        {"certificate-authority": "/file"},
    ):
        doc["clusters"][0]["cluster"] = {"server": "https://host", **extra}
        assert (
            api.post("/imports", json=dict(b, desktop=False, config=json.dumps(doc))).status_code == 422
        )
    assert (
        api.post("/imports/inspect", json={"config": "kind: Config\nkind: invalid"}).status_code == 422
    )


def test_failed_recheck_never_saves(enrollment, monkeypatch):
    api, doc, b, user = enrollment
    raw = json.dumps(doc)
    user["admin"] = False
    for route in ("/imports", "/imports/inspect", "/imports/test"):
        assert api.post(route, json=dict(config=raw)).status_code == 403
    user["admin"] = True
    monkeypatch.setattr(
        registry.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stderr="x509 selected-secret"),
    )
    r = api.post("/imports", json=dict(b, config=raw))
    assert r.status_code == 502 and "selected-secret" not in r.text
    assert b["alias"] not in registry.records()
