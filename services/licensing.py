"""Optional, offline, deployment-bound seat licensing for IAM."""

import base64
import os
import time
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field

from .common import Model, check, db

PUBLIC = os.getenv("ATLAS_LICENSE_PUBLIC_KEY", "").strip()


class Terms(Model):
    customer: str = Field(min_length=1, max_length=120)
    instance: str = Field(pattern="^[a-f0-9]{32}$")
    seats: int = Field(ge=1, le=1000000, strict=True)
    expires: int = Field(gt=0, le=253402300799, strict=True)
    serial: int = Field(gt=0, le=2**53 - 1, strict=True)


class Install(Model):
    token: str = Field(min_length=1, max_length=4096)


with db("iam") as c:
    c.execute("INSERT INTO license VALUES(1,?,'',0) ON CONFLICT DO NOTHING", (uuid.uuid4().hex,))


def decode(value):
    return base64.b64decode(value, validate=True)


def verify(token, instance):
    body, sig = token.split(".")
    raw = decode(body)
    Ed25519PublicKey.from_public_bytes(decode(PUBLIC)).verify(decode(sig), raw)
    terms = Terms.model_validate_json(raw)
    if terms.instance != instance or not terms.customer.strip():
        raise ValueError("instance")
    return terms


def status(c):
    r = c.execute("SELECT * FROM license WHERE id=1").fetchone()
    data = dict(
        instance=r["instance"],
        used=c.execute("SELECT count(*) FROM users WHERE disabled=0").fetchone()[0],
        state="off",
        serial=r["serial"],
    )
    if not PUBLIC:
        return data
    if not r["token"]:
        return {**data, "state": "missing"}
    try:
        terms = verify(r["token"], r["instance"])
    except (ValueError, InvalidSignature):
        return {**data, "state": "invalid"}
    state = (
        "expired" if terms.expires <= time.time() else "over" if data["used"] > terms.seats else "active"
    )
    return {**data, **terms.model_dump(), "state": state}


def reserve(c):
    if not PUBLIC:
        return
    info = status(c)
    check(
        info["state"] == "active" and info["used"] < info["seats"],
        "商业授权未生效、已到期或可用席位不足",
        409,
    )


def install(c, b):
    check(PUBLIC, "未配置签发公钥", 409)
    current = status(c)
    try:
        terms = verify(b.token.strip(), current["instance"])
    except (ValueError, InvalidSignature):
        check(False, "许可证签名、内容或实例不匹配")
    check(terms.serial > current["serial"], "请使用更新的签发序号", 409)
    check(terms.expires > time.time(), "许可证已过期")
    c.execute("UPDATE license SET token=?,serial=? WHERE id=1", (b.token.strip(), terms.serial))
    return status(c)
