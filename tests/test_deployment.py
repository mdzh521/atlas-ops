"""Offline deployment contract checks. No cluster or Docker daemon required."""

import json
import subprocess
from pathlib import Path

import yaml

CHART = "deploy/helm/atlas-ops"
MANIFEST = Path("deploy/kubernetes/atlas-ops.yaml")
NAMES = {"gateway", "iam", "cloud", "cluster", "operations", "worker"}


def render(*args):
    text = subprocess.check_output(["helm", "template", "atlas-ops", CHART, *args], text=True)
    return {d["kind"]: d for d in yaml.safe_load_all(text) if d}


def test_default_manifests():
    docs = render()
    assert docs == {d["kind"]: d for d in yaml.safe_load_all(MANIFEST.read_text()) if d}
    deployment = docs["Deployment"]["spec"]
    pod = deployment["template"]["spec"]
    assert deployment["strategy"]["type"] == "Recreate" and deployment["replicas"] == 1
    assert not pod["automountServiceAccountToken"]
    assert docs["Service"]["spec"]["selector"] == deployment["selector"]["matchLabels"]
    claim = docs["PersistentVolumeClaim"]
    assert claim["metadata"]["name"] == pod["volumes"][0]["persistentVolumeClaim"]["claimName"]
    assert claim["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert claim["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep"
    assert {c["name"] for c in pod["containers"]} == NAMES
    for c in pod["containers"]:
        assert c["image"] == "atlas-ops:0.1.0"
        assert any(v["name"] == "ATLAS_DATABASE_URL" for v in c["env"]) == (c["name"] != "gateway")
        assert "--live" in c["livenessProbe"]["exec"]["command"]
        assert "--live" not in c["readinessProbe"]["exec"]["command"]
        assert any(v["mountPath"] == "/data" for v in c["volumeMounts"]) == (c["name"] != "gateway")
        if c["name"] in ("cloud", "worker"):
            assert {v["name"]: v.get("value") for v in c["env"]}["ATLAS_LIVE"] == "0"


def test_license_scope():
    docs = render("--set-string", "identity.licensePublicKey=test-key")
    containers = docs["Deployment"]["spec"]["template"]["spec"]["containers"]
    assert [
        (c["name"], env["value"])
        for c in containers
        for env in c.get("env", [])
        if env["name"] == "ATLAS_LICENSE_PUBLIC_KEY"
    ] == [("iam", "test-key")]


def test_custom_manifests():
    docs = render("-f", "deploy/values.example.yaml", "--set", "persistence.existingClaim=existing")
    assert "PersistentVolumeClaim" not in docs and "Ingress" in docs
    pod = docs["Deployment"]["spec"]["template"]["spec"]
    assert pod["volumes"][0]["persistentVolumeClaim"]["claimName"] == "existing"
    for c in pod["containers"]:
        assert c["image"] == "registry.example.com/platform/atlas-ops:0.1.0"
        if c["name"] == "cluster":
            env = {v["name"]: v.get("value") for v in c["env"]}
            assert json.loads(env["ATLAS_CLUSTERS"])["lab"]["context"] == "my-lab"
        refs = [v["secretRef"]["name"] for v in c.get("envFrom", [])]
        assert refs == {"iam": ["atlas-identity"], "worker": ["atlas-cloud-env"]}.get(c["name"], [])


def test_compose_contract():
    cfg = json.loads(
        subprocess.check_output(
            ["docker", "compose", "--env-file", "/dev/null", "config", "--format", "json"]
        )
    )
    assert set(cfg["services"]) == NAMES | {"postgres"}
    pg = cfg["services"].pop("postgres")
    assert not pg.get("ports") and pg["image"].startswith("postgres:")
    assert len({s["image"] for s in cfg["services"].values()}) == 1
    for name, s in cfg["services"].items():
        assert ("ATLAS_DATABASE_URL" in s["environment"]) == (name != "gateway")
        assert bool(s.get("ports")) == (name == "gateway")
        assert s["healthcheck"]["test"][3] == "services.probe"


def test_connection_secret_scope():
    spec = render("--set", "cloud.encryptionSecret=atlas-fernet,cloud.allowConnections=false")[
        "Deployment"
    ]["spec"]["template"]["spec"]
    for c in spec["containers"]:
        env = {v["name"]: v for v in c["env"]}
        if c["name"] in {"worker", "cloud"}:
            assert env["ATLAS_ALLOW_CONNECTIONS"]["value"] == "0"
            assert env["ATLAS_CREDENTIAL_KEY"]["valueFrom"]["secretKeyRef"] == dict(
                name="atlas-fernet", key="ATLAS_CREDENTIAL_KEY"
            )
        else:
            assert "ATLAS_CREDENTIAL_KEY" not in env


def test_notification_secret_isolation():
    pod = render("--set", "alertSecret=alert-test")["Deployment"]["spec"]["template"]["spec"]
    for container in pod["containers"]:
        env = {item["name"]: item for item in container["env"]}
        for name in ("ATLAS_ALERT_URL", "ATLAS_ALERT_KEY"):
            if container["name"] == "operations":
                assert env[name]["valueFrom"]["secretKeyRef"] == dict(name="alert-test", key=name)
            else:
                assert name not in env


def test_archive_secret_is_scoped():
    spec = render("--set", "archiveSecret=history-auth")["Deployment"]["spec"]["template"]["spec"]
    for container in spec["containers"]:
        env = {e["name"]: e for e in container["env"]}
        assert ("ATLAS_ARCHIVE_ENABLED" in env) == (container["name"] in ("operations", "cloud"))
        for k in ("ATLAS_ARCHIVE_PASSWORD", "ATLAS_ARCHIVE_URL"):
            if container["name"] == "operations":
                assert env[k]["valueFrom"]["secretKeyRef"] == dict(name="history-auth", key=k)
            else:
                assert k not in env
