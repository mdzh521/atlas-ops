"""Explicitly enabled, project-bound cloud accounts. No credentials in asset or job records."""

import json
import os
import re
import tempfile
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from .catalog import PRODUCTS
from .common import ROOT, Model, allowed, audit, check, db, identity
from .discovery import discovery
from .limits import Limits, portfolio, report

router = APIRouter()
ENABLED = os.getenv("ATLAS_ALLOW_CONNECTIONS", "1") == "1"
runtime = ContextVar("cloud_credentials", default=None)


def cipher():
    key = os.getenv("ATLAS_CREDENTIAL_KEY")
    if not key:
        path = ROOT / "connection.key"
        if not path.exists():
            with db("cloud") as c:
                check(
                    not c.execute("SELECT 1 FROM connections LIMIT 1").fetchone(),
                    "凭据密钥缺失，请恢复备份",
                    503,
                )
            try:
                with path.open("xb") as f:
                    f.write(Fernet.generate_key())
            except FileExistsError:
                pass
        key = path.read_bytes()
    return Fernet(key)


class Credentials(Model):
    access: str = Field(default="", max_length=256)
    secret: str = Field(default="", max_length=20000)
    token: str = Field(default="", max_length=16000)


class Connection(Credentials):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,50}$")
    cloud: Literal["aws", "ali", "gcp"]
    project: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    environment: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    region: str = Field(pattern=r"^[a-z0-9-]{2,50}$")
    gcp: str = Field(default="", pattern=r"^[a-z0-9-]{0,63}$")
    dual: bool = False


def credentials(b):
    if b.cloud == "gcp":
        try:
            obj = json.loads(b.secret)
        except ValueError:
            raise HTTPException(422, "服务账号 JSON 无效")
        check(
            b.gcp and isinstance(obj, dict) and obj.get("type") == "service_account",
            "需要 GCP 项目和服务账号密钥",
        )
        fields = ["client_email", "private_key", "private_key_id", "project_id", "client_id"]
        check(all(isinstance(obj.get(k), str) and obj[k] for k in fields), "服务账号字段不完整")
        check(
            obj["client_email"].endswith(".gserviceaccount.com")
            and obj["private_key"].startswith("-----BEGIN PRIVATE KEY-----"),
            "仅接受服务账号私钥",
        )
        clean = {k: obj[k] for k in fields}
        clean.update(
            type="service_account",
            token_uri="https://oauth2.googleapis.com/token",
            auth_uri="https://accounts.google.com/o/oauth2/auth",
        )
        return {"GOOGLE_CREDENTIALS": json.dumps(clean)}
    check(
        re.fullmatch("[a-zA-Z0-9]{8,128}", b.access)
        and len(b.secret) >= 12
        and b.secret.isprintable()
        and (not b.token or b.token.isprintable()),
        "访问密钥格式不正确",
    )
    keys = (
        ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
        if b.cloud == "aws"
        else ("ALICLOUD_ACCESS_KEY", "ALICLOUD_SECRET_KEY", "ALICLOUD_SECURITY_TOKEN")
    )
    return {k: v for k, v in zip(keys, [b.access, b.secret, b.token]) if v}


def admin(u=Depends(identity)):
    check(u["admin"], "仅管理员可以管理云连接", 403)
    return u


def lookup(c, key):
    r = c.execute("SELECT * FROM connections WHERE id=?", (key,)).fetchone()
    check(r, "云账号不存在", 404)
    return r


def connection_for(s):
    if not s.connection:
        return None
    check(ENABLED, "平台已禁用云连接", 403)
    with db("cloud") as c:
        r = lookup(c, s.connection)
    check(r["status"] == "enabled", "云账号尚未启用或已暂停", 409)
    check(
        (r["cloud"], r["project"], r["environment"], r["region"])
        == (s.product_info()["cloud"], s.project, s.environment, s.region),
        "云账号与项目、环境或区域不匹配",
        403,
    )
    return r


def describe(r, admin=True):
    result = {
        k: r[k]
        for k in (
            "id",
            "name",
            "project",
            "cloud",
            "environment",
            "region",
            "gcp",
            "dual",
            "status",
            "account",
            "checked",
        )
    }
    if admin:
        result.update(message=r["message"], inventory=json.loads(r["inventory"]))
    return result


@router.get("/connections")
def listing(u=Depends(identity)):
    with db("cloud") as c:
        rows = c.execute("SELECT * FROM connections ORDER BY name").fetchall()
    return {
        "available": ENABLED,
        "items": [
            describe(r, u["admin"])
            for r in rows
            if u["admin"]
            or (
                ENABLED
                and r["status"] == "enabled"
                and any(
                    allowed(
                        u,
                        action,
                        resource=resource,
                        connection=r["id"],
                        cloud=r["cloud"],
                        project=r["project"],
                        environment=r["environment"],
                        category=p["category"],
                    )
                    for p in PRODUCTS.values()
                    if p["cloud"] == r["cloud"]
                    for resource in {
                        None,
                        *(rule.get("resource") for rule in u["rules"] if rule.get("resource") != "*"),
                    }
                    for action in ["plan", "import", "apply", "view", "refresh", "discover"]
                )
            )
        ],
    }


@router.get("/costs")
def costs(u=Depends(admin)):
    with db("cloud") as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return portfolio(c)


@router.get("/connections/{key}/limits")
def limits(key: str, u=Depends(admin)):
    with db("cloud") as c:
        lookup(c, key)
        return report(c, key)


@router.put("/connections/{key}/limits")
def update_limits(key: str, b: Limits, u=Depends(admin)):
    b.validate_values()
    with db("cloud") as c:
        c.lock()
        lookup(c, key)
        c.execute(
            "INSERT INTO limits_by_account VALUES (?,?) ON CONFLICT (id) DO UPDATE SET config=excluded.config",
            (key, b.model_dump_json()),
        )
        result = report(c, key)
    audit(u["name"], "connection.limits", dict(id=key, **b.model_dump()))
    return result


@router.post("/connections")
def register(b: Connection, u=Depends(admin)):
    check(ENABLED, "平台已禁用云连接", 403)
    key = uuid.uuid4().hex
    sealed = cipher().encrypt(json.dumps(credentials(b)).encode())
    with db("cloud") as c:
        res = c.execute(
            "INSERT INTO connections VALUES(?,?,?,?,?,?,?,?,?,NULL,'{}',NULL,'',?) ON CONFLICT DO NOTHING",
            (
                key,
                b.name,
                b.cloud,
                b.project,
                b.environment,
                b.region,
                b.gcp,
                sealed,
                "pending",
                int(b.dual),
            ),
        )
        check(res.rowcount == 1, "连接名称重复", 409)
    audit(u["name"], "connection.register", dict(id=key, name=b.name, cloud=b.cloud, project=b.project))
    return {"id": key}


@router.put("/connections/{key}/credentials")
def rotate(key: str, b: Credentials, u=Depends(admin)):
    check(ENABLED, "平台已禁用云连接", 403)
    with db("cloud") as c:
        c.lock()
        row = lookup(c, key)
        check(row["status"] in ("paused", "failed"), "请先暂停连接", 409)
        check(
            not c.execute(
                "SELECT 1 FROM assets WHERE (spec::json->>'connection')=? AND state in ('queued','running')",
                (key,),
            ).fetchone(),
            "请等待关联任务结束",
            409,
        )
        info = {k: row[k] for k in ("cloud", "project", "environment", "region", "gcp", "name", "dual")}
        sealed = cipher().encrypt(json.dumps(credentials(Connection(**info, **b.model_dump()))).encode())
        c.execute(
            "UPDATE connections SET secret=?,status='pending',checked=NULL,message='',inventory='{}' WHERE id=?",
            (sealed, key),
        )
        c.execute(
            "UPDATE assets SET state='failed', plan=NULL WHERE state='planned' AND (spec::json->>'connection')=?",
            (key,),
        )
    audit(u["name"], "connection.rotate", dict(id=key))
    return {"status": "pending"}


@router.post("/connections/{key}/{action}")
def switch(key: str, action: str, u=Depends(admin)):
    with db("cloud") as c:
        c.lock()
        row = lookup(c, key)
        if action == "enable":
            check(
                ENABLED and row["status"] == "verified" and time.time() - row["checked"] < 3600,
                "请先完成最近一小时内的身份验证",
                409,
            )
            status = "enabled"
        elif action == "verify":
            check(
                ENABLED and row["status"] not in ("checking", "pending", "enabled"),
                "请先暂停连接，或等待验证结束",
                409,
            )
            status = "pending"
        elif action == "pause":
            status = "paused"
        elif action == "remove":
            check(row["status"] not in ("enabled", "checking", "pending"), "请先暂停连接", 409)
            check(
                not c.execute(
                    "SELECT 1 FROM assets WHERE (spec::json->>'connection')=?", (key,)
                ).fetchone(),
                "存在关联资源，不能移除",
                409,
            )
            c.execute("DELETE FROM limits_by_account WHERE id=?", (key,))
            c.execute("DELETE FROM connections WHERE id=?", (key,))
            status = "removed"
        else:
            raise HTTPException(404, "不支持该操作")
        if status != "removed":
            c.execute("UPDATE connections SET status=? WHERE id=?", (status, key))
    audit(u["name"], "connection." + action, dict(id=key))
    return {"status": status}


def env_for(row):
    return json.loads(cipher().decrypt(row["secret"]))


def verify_once(tf):
    if not ENABLED:
        return False
    with db("cloud") as c:
        c.lock()
        r = c.execute(
            "SELECT * FROM connections WHERE status='pending' ORDER BY ordinal LIMIT 1"
        ).fetchone()
        if not r:
            return False
        c.execute("UPDATE connections SET status='checking' WHERE id=?", (r["id"],))
    account = r["account"]
    inventory = {}
    token = runtime.set(None)
    try:
        runtime.set(env_for(r))
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            path = Path(tmp)
            (path / "main.tf.json").write_text(json.dumps(discovery(r)))
            tf(path, "init", "-input=false", "-no-color")
            tf(path, "plan", "-input=false", "-no-color", "-out=verify.plan")
            outputs = json.loads(tf(path, "show", "-json", "verify.plan"))["planned_values"]["outputs"]
            actual = outputs["account"]["value"]
            if not actual or (account and actual != account):
                raise RuntimeError("身份不匹配")
            account = actual
            inventory = {
                k: v["value"][:500] for k, v in outputs.items() if k in ("zones", "subnets", "groups")
            }
        status, message = "verified", "身份与区域网络读取成功"
    except Exception as exc:
        status = "failed"
        message = "验证失败，请检查凭据、区域、读取权限及 Provider 下载连接"
        if isinstance(exc, RuntimeError) and str(exc) == "身份不匹配":
            message = "身份不匹配，必须使用原云账号的凭据"
    finally:
        runtime.reset(token)
    with db("cloud") as c:
        c.execute(
            "UPDATE connections SET status=?,account=?,inventory=?,checked=?,message=? WHERE id=? AND status='checking'",
            (status, account, json.dumps(inventory), time.time(), message, r["id"]),
        )
    audit("worker", "connection." + status, dict(id=r["id"]))
    return True
