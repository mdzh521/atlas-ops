"""Build and test two fresh tenant instances. Never target a pre-existing project."""

import contextlib
import socket
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .issue_license import encode, sign
from .tenant import ROOT, provision


@contextlib.contextmanager
def instance(parent, slug, public):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    path = provision(slug, port, parent)
    profile = path / "compose.yaml"
    config = yaml.safe_load(profile.read_text())
    config["services"]["iam"]["environment"]["ATLAS_LICENSE_PUBLIC_KEY"] = public
    profile.write_text(yaml.safe_dump(config))
    cmd = [
        "docker",
        "compose",
        "-p",
        "test-" + uuid.uuid4().hex,
        "--env-file",
        ".env",
        "-f",
        "compose.yaml",
    ]
    try:
        subprocess.run(
            [*cmd, "up", "--no-build", "-d", "--wait", "--wait-timeout", "150"], cwd=path, check=True
        )
        url = f"http://127.0.0.1:{port}"
        with httpx.Client(
            base_url=url,
            headers={"Host": slug + ".localhost", "X-Atlas": "1"},
            trust_env=False,
            timeout=10,
        ) as session:
            assert session.get("/", headers={"Host": "other.localhost"}).status_code == 421
            assert session.get("/ready").is_success
            password = (path / ".env").read_text().strip().split("=", 1)[1]
            response = session.post("/api/iam/login", json={"name": "admin", "password": password})
            response.raise_for_status()
            session.headers["Cookie"] = "sid=" + response.cookies["sid"]
            assert session.get("/api/iam/me").json()["tenant"].startswith(slug + "-")
            yield session
    finally:
        subprocess.run([*cmd, "down", "--volumes"], cwd=path, check=True)


def main():
    subprocess.run(["docker", "compose", "build", "gateway"], cwd=ROOT, check=True)
    (ROOT / ".check").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / ".check") as folder:
        key = Ed25519PrivateKey.generate()
        public = encode(key.public_key().public_bytes_raw())
        with instance(Path(folder), "jade", public) as a, instance(Path(folder), "indigo", public) as b:
            url = "/api/iam/license"
            info = a.get(url).json()
            assert info["state"] == "missing"
            terms = dict(
                instance=info["instance"],
                seats=2,
                serial=1,
                customer="Smoke",
                expires=int(time.time()) + 3600,
            )
            payload = {"token": sign(key, terms)}
            assert a.put(url, json=payload).json()["state"] == "active"
            assert b.put(url, json=payload).status_code == 422
            assert a.put("/api/iam/users", json={"name": "ldap:seat1"}).is_success
            assert a.put("/api/iam/users", json={"name": "ldap:seat2"}).status_code == 409
            assert a.get("/api/cloud/messages").json()["count"] == 0
            assert a.get("/api/operations/messages").json()["count"] == 0
            print("PASS: instance binding, seat enforcement and empty inboxes")
            for left, right in [(a, b), (b, a)]:
                assert (
                    left.get("/api/iam/me", headers={"Cookie": right.headers["Cookie"]}).status_code
                    == 401
                )
            path = "/api/operations/machines"
            data = dict(project="smoke", name="same-name", environment="test")
            one = a.post(path, json=data)
            one.raise_for_status()
            assert b.get(path).json() == []
            assert b.get(path + "/" + one.json()["id"]).status_code == 404
            two = b.post(path, json=data)
            two.raise_for_status()
            assert one.json()["id"] != two.json()["id"]
            assert a.get(path + "/" + two.json()["id"]).status_code == 404
            assert len(a.get(path).json()) == len(b.get(path).json()) == 1
            print("PASS: separate hosts, sessions, databases and machine IDs")


if __name__ == "__main__":
    main()
