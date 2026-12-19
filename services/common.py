import json
import os
import shutil
import time
from pathlib import Path

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from . import database
from .probe import worker_ready

os.umask(0o077)
ROOT = Path(os.getenv("ATLAS_DATA", "var")).resolve()
ROOT.mkdir(exist_ok=True, parents=True)


def bind_volume(root, tenant):
    marker = root / ".tenant"
    if not tenant and not marker.exists():
        return
    if tenant and not marker.exists():
        if any(root.glob("*.db")) and not marker.exists():
            raise RuntimeError("不能将已有数据库绑定到新租户")
        tmp = root / (".tenant-" + os.urandom(12).hex())
        tmp.write_text(tenant)
        try:
            os.link(tmp, marker)
        except FileExistsError:
            pass
        finally:
            tmp.unlink()
    if not tenant or marker.read_text() != tenant:
        raise RuntimeError("租户与数据卷不匹配")


bind_volume(ROOT, os.getenv("ATLAS_TENANT", ""))


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def db(service):
    return database.connect(ROOT, service)


def service(name):
    app = FastAPI(title="Atlas · " + name, docs_url=None, redoc_url=None)
    if name != "gateway":

        @app.middleware("http")
        async def internal(req, call_next):
            if req.method != "GET" and ("origin" in req.headers or "sec-fetch-site" in req.headers):
                return JSONResponse({"detail": "请通过网关访问"}, 403)
            return await call_next(req)

    @app.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        return JSONResponse(
            {"detail": "参数错误 " + ", ".join(".".join(map(str, e["loc"])) for e in exc.errors())}, 422
        )

    @app.get("/health")
    def health():
        return {"service": name}

    @app.exception_handler(psycopg.OperationalError)
    async def storage_error(req, exc):
        # Writes may have already committed, so never advise an automatic retry.
        return JSONResponse({"detail": "数据服务暂不可用，请先核对操作结果"}, status_code=503)

    if name != "gateway":

        @app.get("/ready")
        def readiness(worker: bool = False):
            table = {
                "iam": "users",
                "cloud": "assets",
                "operations": "machines",
                "cluster": "imports",
            }.get(name)
            if table:
                try:
                    if shutil.disk_usage(ROOT).free < 64 * 1024 * 1024:
                        raise OSError("storage")
                    with db(name) as c:
                        c.execute("SET LOCAL lock_timeout = '500ms'")
                        c.lock()
                        c.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone()
                except (psycopg.Error, OSError, RuntimeError):
                    raise HTTPException(503, "存储未就绪")
            if name == "cloud" and worker:
                check(worker_ready(ROOT), "执行服务未就绪", 503)
            if name == "operations" and hasattr(app.state, "last_sweep"):
                check(time.monotonic() - app.state.last_sweep < 180, "巡检未就绪", 503)
            return {"service": name, "ready": True}

    return app


def check(ok, message, status=422):
    if not ok:
        raise HTTPException(status, message)


def identity(request: Request):
    try:
        r = httpx.get(
            os.getenv("IAM", "http://127.0.0.1:9211") + "/me",
            cookies={"sid": request.cookies.get("sid", "")},
            trust_env=False,
        )
    except httpx.HTTPError:
        raise HTTPException(503, "身份服务不可用")
    check(r.status_code == 200, "请重新登录", 401)
    return r.json()


DIMS = ["project", "environment", "cloud", "category", "cluster", "namespace", "resource", "connection"]


def allowed(user, action, **scope):
    if user["admin"]:
        return True
    scope.setdefault("connection", "local")
    matched = False
    for rule in user["rules"]:
        if action not in rule["actions"] and "*" not in rule["actions"]:
            continue
        if all(rule.get(k, "*") == "*" or rule.get(k) == scope.get(k) for k in DIMS):
            if rule["deny"]:
                return False
            matched = True
    return matched


def require(user, action, **scope):
    check(allowed(user, action, **scope), "无此范围的操作权限", 403)


def audit(user, event, target):
    with db("audit") as c:
        c.execute(
            "INSERT INTO events VALUES(?,?,?,?)",
            (time.time(), user, event, json.dumps(target, ensure_ascii=False)),
        )


def principal(c, name):
    row = c.execute("SELECT teams FROM users WHERE name=? AND disabled=0", (name,)).fetchone()
    if not row:
        return None
    subjects = [name] + ["@" + t for t in json.loads(row["teams"])]
    rules = [dict(id=r[0], **json.loads(r[1])) for r in c.execute("SELECT * FROM grants ORDER BY id")]
    return dict(name=name, admin=name == "admin", rules=[r for r in rules if r["subject"] in subjects])
