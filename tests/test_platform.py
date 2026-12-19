import json
import os
import subprocess
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scripts.validate import example
from services import cloud, cluster, federation, iam, worker
from services.catalog import PRODUCTS, render
from services.common import ROOT, allowed, identity
from services.middleware import bootstrap

ADMIN = {"name": "admin", "admin": True, "rules": []}


@pytest.mark.parametrize("key", PRODUCTS)
def test_single_product(key):
    s = example(key)
    conf = render(s, "test-project")
    assert list(conf["resource"]) == [PRODUCTS[key]["type"]]
    block = conf["resource"][PRODUCTS[key]["type"]]["managed"]
    assert block["lifecycle"] == {"prevent_destroy": True}
    if s.apps:
        script = bootstrap(s.apps)
        assert script in block.values() and script.count("docker run") == 5
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    s.apps = []
    s.external = "resource-id"
    assert render(s, "test-project")["resource"]


def test_constraints():
    for key, val in [("ami", "$" + "{file(123)}"), ("provider", "other"), ("disk", -1)]:
        b = example("aws.server")
        b.params[key] = val
        with pytest.raises(HTTPException):
            render(b, "test")
    b = example("ali.server")
    b.apps[0].version = "unknown"
    with pytest.raises(HTTPException):
        render(b, "test")
    b = example("gcp.server")
    b.apps[0].port = b.apps[1].port
    with pytest.raises(HTTPException):
        render(b, "test")
    with pytest.raises(RuntimeError):
        worker.changes({"resource_changes": [{"change": {"actions": ["delete", "create"]}}]})


def login(client):
    assert (
        client.post("/login", json=dict(name="admin", password=os.environ["ATLAS_ADMIN"])).status_code
        == 200
    )


def test_iam():
    admin = TestClient(iam.app)
    assert admin.get("/access").status_code == 401
    login(admin)
    data = dict(name="tester", teams=["ops"], password="test-password-1")
    assert admin.put("/users", json=data).is_success
    user = TestClient(iam.app)
    assert user.post("/login", json={k: data[k] for k in ("name", "password")}).is_success
    assert user.get("/access").status_code == 403
    assert not allowed(user.get("/me").json(), "view", project="a")
    grant = dict(
        subject="@ops",
        role="operator",
        actions=["view", "scale"],
        project="team",
        category="cluster",
        cluster="dev",
        namespace="api",
    )
    assert admin.post("/grants", json=grant).is_success
    assert admin.post(
        "/grants",
        json=dict(grant, subject="tester", actions=["scale"], resource="Deployment/pay", deny=True),
    ).is_success
    u = user.get("/me").json()
    scope = dict(
        project="team", category="cluster", cluster="dev", namespace="api", resource="Deployment/pay"
    )
    assert allowed(u, "view", **scope)
    assert not allowed(u, "scale", **scope)
    assert allowed(u, "scale", **dict(scope, resource="Deployment/other"))
    for key in ["project", "namespace", "cluster", "category"]:
        assert not allowed(u, "view", **dict(scope, **{key: "other"}))
    assert admin.put("/users", json=dict(data, disabled=True, password="")).is_success
    assert user.get("/me").status_code == 401
    assert data["password"] not in admin.get("/audit").text


def test_external(monkeypatch):
    admin = TestClient(iam.app)
    login(admin)
    for account in ["ldap:alex", "aad:sample"]:
        assert admin.put("/users", json={"name": account}).is_success
    monkeypatch.setenv("LDAP_HOST", "ldap.example.test")
    monkeypatch.setattr(federation, "ldap_login", lambda user, pw: user == "alex" and pw == "valid")
    client = TestClient(iam.app)
    assert client.post(
        "/login", json={"name": "alex", "provider": "ldap", "password": "valid"}
    ).is_success
    assert client.get("/me").json()["name"] == "ldap:alex"
    monkeypatch.setenv("AAD_ISSUER", "https://tenant.invalid")
    monkeypatch.setattr(
        federation, "start", lambda p, state: ("https://tenant.invalid/" + state, "n", "v")
    )
    monkeypatch.setattr(federation, "finish", lambda p, c, n, v: "aad:sample")
    state = client.get("/sso/aad", follow_redirects=False).headers["location"].split("/")[-1]
    assert client.get("/callback?code=one&state=invalid").status_code == 401
    assert client.get("/callback?code=one&state=" + state, follow_redirects=False).status_code == 307
    assert client.get("/me").json()["name"] == "aad:sample"
    assert client.get("/callback?code=one&state=" + state).status_code == 401


@pytest.fixture
def fake_cloud(monkeypatch):
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: ADMIN)
    calls = []

    def tf(path, *args):
        calls.append(args)
        if args[0] == "plan":
            (path / "saved.plan").write_text("test")
        if args[0] == "show":
            if args[-1] == "saved.plan":
                return json.dumps(
                    {
                        "resource_changes": [
                            {
                                "address": "aws_vpc.managed",
                                "change": {
                                    "actions": ["create"],
                                    "before": None,
                                    "after": {"name": "example"},
                                },
                            }
                        ]
                    }
                )
            return json.dumps(
                {
                    "values": {
                        "root_module": {
                            "resources": [
                                {"values": {"id": "id-" + path.name, "password": "hidden-test"}}
                            ]
                        }
                    }
                }
            )
        return ""

    monkeypatch.setattr(worker, "tf", tf)
    monkeypatch.setattr(worker, "LIVE", True)
    monkeypatch.setattr(cloud, "LIVE", True)
    return TestClient(cloud.app), calls


def test_apply(fake_cloud):
    c, calls = fake_cloud
    spec = example("aws.network").model_dump()
    key = c.post("/assets", json=spec).json()["id"]
    path = "/assets/" + key
    assert c.post(path + "/plan", json={}).status_code == 409
    assert worker.once()
    r = c.get(path).json()
    assert r["state"] == "planned" and r["plan"]
    assert c.post(path + "/apply", json={"plan": "wrong"}).status_code == 409
    assert c.post(path + "/apply", json={"plan": r["plan"]}).is_success
    assert worker.once()
    assert c.get(path).json()["state"] == "managed"
    assert "hidden-test" not in c.get(path).text
    assert c.post(path + "/refresh", json={}).is_success and worker.once()
    assert any("-refresh-only" in args for args in calls)
    assert c.post(path + "/plan", json={}).is_success and worker.once()
    last = c.get(path).json()
    assert last["state"] == "failed"
    spec["name"] = "expired-plan"
    path = "/assets/" + c.post("/assets", json=spec).json()["id"]
    key = path.split("/")[-1]
    assert worker.once()
    last = c.get(path).json()
    assert last["state"] == "planned"
    if last["state"] == "planned":
        saved = ROOT / "states" / key / "saved.plan"
        os.utime(saved, (time.time() - 5000,) * 2)
        assert c.post(path + "/apply", json={"plan": last["plan"]}).is_success and worker.once()
        assert c.get(path).json()["state"] == "failed"


def test_import(fake_cloud):
    c, calls = fake_cloud
    spec = example("ali.network").model_dump()
    spec["external"] = "vpc-id"
    key = c.post("/assets", json=spec).json()["id"]
    assert c.post("/assets", json=dict(spec, name="another")).status_code == 409
    assert worker.once()
    path = "/assets/" + key
    assert c.get(path).json()["state"] == "managed"
    assert any(x[0] == "import" for x in calls) and all(x[0] != "apply" for x in calls)
    assert c.post(path + "/import", json={}).status_code == 422
    assert c.post(path + "/plan", json={}).is_success and worker.once()
    assert c.get(path).json()["state"] == "failed"


def test_kube(monkeypatch):
    rule = iam.Grant(
        subject="user",
        role="ops",
        actions=["view", "scale", "edit", "logs"],
        category="cluster",
        namespace="test",
        cluster="local",
    ).model_dump()
    u = dict(name="user", admin=False, rules=[rule])
    monkeypatch.setitem(cluster.app.dependency_overrides, identity, lambda: u)
    monkeypatch.setitem(
        cluster.CLUSTERS, "local", dict(project="a", environment="test", cloud="aws", context="example")
    )
    calls = []

    def adapter(*args, **kw):
        calls.append((args, kw))
        return json.dumps(
            {
                "items": [
                    {
                        "metadata": {"name": "foo"},
                        "spec": {"replicas": 3},
                        "status": {"readyReplicas": 2},
                    }
                ]
            }
        )

    monkeypatch.setattr(cluster, "kube", adapter)
    c = TestClient(cluster.app)
    assert c.get("/local/prod/Deployment").status_code == 403
    assert c.get("/local/test/Secret").status_code == 422
    assert c.post("/local/test/Deployment/foo/restart", json={}).status_code == 403
    assert not calls
    assert c.get("/local/test/Deployment").json()[0]["status"] == "2 / 3"
    assert c.post("/local/test/Deployment/foo/scale", json={"replicas": 3}).is_success
    assert calls[-1][0][-1] == "--replicas=3"
    assert c.get("/local/test/Pod/foo/logs?container=api").is_success
    assert c.get("/local/test/Pod/foo/logs?container=--help").status_code == 422
    obj = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"namespace": "prod", "name": "foo"},
    }
    endpoint = "/local/test/Deployment/foo/edit"
    assert c.post(endpoint, json={"manifest": json.dumps(obj)}).status_code == 422
    obj["metadata"]["namespace"] = "test"
    assert c.post(endpoint, json={"manifest": json.dumps(obj)}).is_success
    assert "--dry-run=server" in calls[-1][0]


def test_recheck_before_execution(fake_cloud, monkeypatch):
    c, calls = fake_cloud
    spec = example("gcp.network").model_dump()
    spec["name"] = "queued-test"
    monkeypatch.setattr(cloud, "LIVE", False)
    key = c.post("/assets", json=spec).json()["id"]
    assert worker.once()
    assert "执行模式已变更" in c.get("/assets/" + key).text
    monkeypatch.setattr(cloud, "LIVE", True)
    spec = example("aws.network").model_dump()
    spec["name"] = "revoked"
    key = c.post("/assets", json=spec).json()["id"]
    monkeypatch.setattr(worker, "principal", lambda c, name: None)
    assert worker.once()
    assert "权限已撤销" in c.get("/assets/" + key).text
    assert not calls


def test_guest_script(tmp_path):
    commands = tmp_path / "bin"
    commands.mkdir()
    install = tmp_path / "guest"
    for name, body in {
        "systemctl": "exit 0",
        "docker": """
if [ "$1" = inspect ]; then
    if [ "$2" = -f ]; then echo healthy; exit 0; fi
    exit 1
fi
echo "$@" >> runs
""",
    }.items():
        file = commands / name
        file.write_text("#!/bin/sh\n" + body)
        file.chmod(0o700)
    script = bootstrap(example("ali.server").apps).replace("/etc/atlas", str(install))
    assert len(script.encode()) < 16384 and "/etc/atlas" not in script
    for _ in range(2):
        subprocess.run(
            ["bash"],
            input=script,
            text=True,
            check=True,
            env={"PATH": str(commands) + ":/usr/bin:/bin:/usr/sbin"},
        )
    assert (install / "initialized").exists()
    assert len((install / "runs").read_text().splitlines()) == 5
    assert (install / "postgresql.env").stat().st_mode & 0o077 == 0


def test_signed_oidc_claims(monkeypatch):
    from types import SimpleNamespace

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    issuer = "https://login.example.test"
    discovery = {"issuer": issuer, "token_endpoint": issuer + "/token", "jwks_uri": issuer + "/keys"}
    monkeypatch.setattr(federation, "metadata", lambda p: (discovery, "atlas", "secret", "callback"))
    claims = {
        "sub": "123",
        "iss": issuer,
        "aud": "atlas",
        "nonce": "single-use",
        "exp": int(time.time()) + 60,
        "iat": int(time.time()),
    }

    def token(*args, **kwargs):
        signed = jwt.encode(claims, key, algorithm="RS256")
        return SimpleNamespace(
            raise_for_status=lambda: SimpleNamespace(json=lambda: {"id_token": signed})
        )

    monkeypatch.setattr(federation.httpx, "post", token)
    monkeypatch.setattr(
        jwt,
        "PyJWKClient",
        lambda *args, **kwargs: SimpleNamespace(
            get_signing_key_from_jwt=lambda token: SimpleNamespace(key=key.public_key())
        ),
    )
    assert federation.finish("oidc", "code", "single-use", "pkce") == "oidc:123"
    with pytest.raises(ValueError):
        federation.finish("oidc", "code", "wrong", "pkce")
    claims["aud"] = "other"
    with pytest.raises(jwt.InvalidAudienceError):
        federation.finish("oidc", "code", "single-use", "pkce")


@pytest.mark.parametrize(
    "kind,spec,status,warning",
    [
        ("Deployment", {"replicas": 0}, {}, False),
        ("StatefulSet", {"replicas": 3}, {"readyReplicas": 2}, True),
        ("DaemonSet", {}, {"desiredNumberScheduled": 2, "numberReady": 2}, False),
        ("Pod", {}, {"phase": "Running"}, True),
        ("Pod", {}, {"phase": "Running", "conditions": [{"type": "Ready", "status": "True"}]}, False),
        ("Pod", {}, {"phase": "Succeeded"}, False),
        ("Pod", {}, {"phase": "Failed"}, True),
    ],
)
def test_panorama_attention(kind, spec, status, warning):
    assert (
        cluster.compact(dict(kind=kind, spec=spec, status=status, metadata={"name": "demo"}))[
            "attention"
        ]
        is warning
    )
