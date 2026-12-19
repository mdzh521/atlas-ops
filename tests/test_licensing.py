import time
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from scripts.issue_license import encode, sign
from services import iam, licensing
from services.common import db


def test_license(monkeypatch):
    admin = {"name": "admin", "admin": True, "rules": []}
    monkeypatch.setitem(iam.app.dependency_overrides, iam.me, lambda: admin)
    client = TestClient(iam.app)
    admin["admin"] = False
    assert client.get("/license").status_code == 403
    admin["admin"] = True
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(licensing, "PUBLIC", encode(key.public_key().public_bytes_raw()))
    status = client.get("/license").json()
    assert status["state"] == "missing"
    new = dict(name="ldap:license-user")

    def save(**options):
        return client.put("/users", json={**new, **options})

    def issue(**overrides):
        terms = dict(
            customer="测试客户",
            seats=status["used"] + 1,
            expires=int(time.time()) + 600,
            instance=status["instance"],
            serial=1,
        )
        return client.put("/license", json={"token": sign(key, {**terms, **overrides})})

    try:
        assert save().status_code == 409
        assert issue(instance=uuid.uuid4().hex).status_code == 422
        expired = issue(expires=1)
        assert expired.status_code == 422 and expired.json()["detail"] == "许可证已过期"
        assert client.put("/license", json={"token": "a.b"}).status_code == 422
        assert issue().json()["state"] == "active"
        assert issue().status_code == 409
        assert save().is_success
        assert save(teams=["support"]).is_success
        assert save(name="ldap:other").status_code == 409
        assert issue(serial=2, seats=1).json()["state"] == "over"
        assert save(disabled=True).is_success
        assert save().status_code == 409
    finally:
        with db("iam") as c:
            c.execute("DELETE FROM users WHERE name=?", (new["name"],))
            c.execute("UPDATE license SET token='',serial=0")
