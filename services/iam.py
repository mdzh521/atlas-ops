import hashlib
import json
import os
import secrets
import time

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import Field

from . import federation, licensing
from .common import ROOT, Model, audit, check, db, principal, service

app = service("iam")
secure = os.getenv("PUBLIC_URL", "").startswith("https://")
actions = [
    "view",
    "discover",
    "ipam_view",
    "ipam",
    "firewall",
    "deploy",
    "plan",
    "apply",
    "import",
    "refresh",
    "monitor",
    "operate",
    "logs",
    "scale",
    "restart",
    "rollout",
    "edit",
]


def hash_password(p, salt=None):
    salt = salt or secrets.token_hex(16)
    return (
        salt
        + ":"
        + hashlib.scrypt(p.encode(), salt=salt.encode(), n=2**15, r=8, p=1, maxmem=67108864).hex()
    )


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


with db("iam") as c:
    c.lock()
    if not c.execute("SELECT 1 FROM users WHERE name='admin'").fetchone():
        password = os.getenv("ATLAS_ADMIN") or secrets.token_urlsafe(20)
        if not os.getenv("ATLAS_ADMIN"):
            (ROOT / "initial-password").write_text(password)
        check(len(password) >= 12, "初始密码至少 12 位")
        c.execute("INSERT INTO users VALUES('admin',?,'[]',0)", (hash_password(password),))
        del password


def policies(c):
    return [dict(id=r[0], **json.loads(r[1])) for r in c.execute("SELECT * FROM grants ORDER BY id")]


@app.get("/me")
def me(request: Request):
    with db("iam") as c:
        row = c.execute(
            "SELECT * FROM users JOIN sessions USING(name) WHERE id=? AND expires>? AND disabled=0",
            (digest(request.cookies.get("sid", "")), time.time()),
        ).fetchone()
        check(row, "会话已失效", 401)
        result = principal(c, row["name"])
        check(result, "会话失效", 401)
        return {**result, "tenant": os.getenv("ATLAS_TENANT", "")}


def admin(u=Depends(me)):
    check(u["admin"], "需要管理员权限", 403)
    return u


def session(resp, name):
    token = secrets.token_urlsafe(36)
    with db("iam") as c:
        c.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
        c.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), name, time.time() + 28800))
    resp.set_cookie("sid", token, httponly=True, secure=secure, samesite="lax", max_age=28800)
    audit(name, "login", {})
    return {"name": name}


class Login(Model):
    name: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=512)
    provider: str = "local"


@app.get("/providers")
def providers():
    return (
        ["local"]
        + (["ldap"] if os.getenv("LDAP_HOST") else [])
        + [k for k in ("oidc", "aad") if os.getenv(k.upper() + "_ISSUER")]
    )


@app.post("/login")
def login(body: Login, response: Response):
    check(body.provider in providers() and body.provider in ("local", "ldap"), "未配置此身份源")
    name = "ldap:" + body.name if body.provider == "ldap" else body.name
    with db("iam") as c:
        c.execute("DELETE FROM failures WHERE ts<?", (time.time() - 300,))
        check(
            c.execute("SELECT count(*) FROM failures WHERE name=?", (name,)).fetchone()[0] < 8,
            "登录失败次数过多，请稍后重试",
            429,
        )
        r = c.execute("SELECT password FROM users WHERE name=? AND disabled=0", (name,)).fetchone()
        c.execute("INSERT INTO failures VALUES(?,?)", (name, time.time()))
    ok = False
    if r and body.provider == "ldap":
        try:
            ok = federation.ldap_login(body.name, body.password)
        except Exception:
            ok = False
    elif r and r[0]:
        ok = secrets.compare_digest(hash_password(body.password, r[0].split(":")[0]), r[0])
    if not ok:
        audit(name, "login.failed", {})
        raise HTTPException(401, "账号或密码错误，或账号尚未授权")
    with db("iam") as c:
        c.execute("DELETE FROM failures WHERE name=?", (name,))
    return session(response, name)


@app.get("/sso/{provider}")
def sso(provider: str):
    check(provider in providers() and provider in ("oidc", "aad"), "身份源未配置")
    state = secrets.token_urlsafe(32)
    try:
        url, nonce, verifier = federation.start(provider, state)
    except Exception:
        raise HTTPException(502, "身份源发现失败")
    with db("iam") as c:
        c.execute("DELETE FROM flows WHERE expires<?", (time.time(),))
        c.execute(
            "INSERT INTO flows VALUES(?,?,?,?,?)", (state, provider, nonce, verifier, time.time() + 300)
        )
    resp = RedirectResponse(url)
    resp.set_cookie("flow", state, max_age=300, secure=secure, httponly=True, samesite="lax")
    return resp


@app.get("/callback")
def callback(request: Request, state: str, code: str):
    check(request.cookies.get("flow") == state, "登录校验失败", 401)
    with db("iam") as c:
        c.lock()
        r = c.execute("SELECT * FROM flows WHERE id=? AND expires>?", (state, time.time())).fetchone()
        check(r, "登录请求已过期", 401)
        c.execute("DELETE FROM flows WHERE id=?", (state,))
    try:
        name = federation.finish(r["provider"], code, r["nonce"], r["verifier"])
    except Exception:
        raise HTTPException(401, "SSO 校验失败")
    with db("iam") as c:
        if not c.execute("SELECT 1 FROM users WHERE name=? AND disabled=0", (name,)).fetchone():
            audit(name, "sso.pending", {})
            raise HTTPException(403, "请联系管理员根据审计记录授权")
    resp = RedirectResponse("/")
    resp.delete_cookie("flow")
    session(resp, name)
    return resp


@app.post("/logout")
def logout(request: Request, response: Response):
    with db("iam") as c:
        c.execute("DELETE FROM sessions WHERE id=?", (digest(request.cookies.get("sid", "")),))
    response.delete_cookie("sid")
    return {}


@app.get("/license")
def current_license(u=Depends(admin)):
    with db("iam") as c:
        return licensing.status(c)


@app.put("/license")
def install_license(b: licensing.Install, u=Depends(admin)):
    with db("iam") as c:
        c.lock()
        result = licensing.install(c, b)
    audit(
        u["name"],
        "license.install",
        dict(serial=result["serial"], seats=result["seats"], expires=result["expires"]),
    )
    return result


class Account(Model):
    name: str = Field(pattern=r"^(?:(?:aad|oidc|ldap):)?[A-Za-z0-9._@+=/-]{1,240}$")
    teams: list[str] = []
    disabled: bool = False
    password: str = Field(default="", max_length=512)


@app.put("/users")
def account(b: Account, u=Depends(admin)):
    check(
        not b.name.startswith("@") and all(t and not t.startswith("@") for t in b.teams), "名称格式无效"
    )
    check(b.name != "admin" or not b.disabled, "管理员不能禁用")
    external = ":" in b.name
    with db("iam") as c:
        c.lock()
        old = c.execute("SELECT password,disabled FROM users WHERE name=?", (b.name,)).fetchone()
        if not b.disabled and (not old or old["disabled"]):
            licensing.reserve(c)
        check(
            (external and not b.password)
            or (not external and (len(b.password) >= 12 or (old and not b.password))),
            "本地密码至少 12 位，外部账号请留空",
        )
        pwd = hash_password(b.password) if b.password else (old[0] if old else None)
        c.execute(
            "INSERT INTO users VALUES(?,?,?,?) ON CONFLICT (name) DO UPDATE SET password=excluded.password,teams=excluded.teams,disabled=excluded.disabled",
            (b.name, pwd, json.dumps(b.teams), int(b.disabled)),
        )
        c.execute("DELETE FROM sessions WHERE name=?", (b.name,))
    if b.name == "admin" and b.password:
        (ROOT / "initial-password").unlink(missing_ok=True)
    audit(u["name"], "user.save", b.model_dump(exclude={"password"}))
    return {}


class Grant(Model):
    subject: str = Field(min_length=1)
    role: str = Field(min_length=1)
    actions: list[str] = Field(min_length=1)
    deny: bool = False
    project: str = "*"
    environment: str = "*"
    cloud: str = "*"
    category: str = "*"
    cluster: str = "*"
    namespace: str = "*"
    resource: str = "*"
    connection: str = Field(default="*", pattern=r"^(?:\*|local|[0-9a-f]{32})$")


@app.post("/grants")
def grant(b: Grant, u=Depends(admin)):
    check(set(b.actions) <= set(actions + ["*"]), "操作无效")
    with db("iam") as c:
        i = c.execute(
            "INSERT INTO grants(policy) VALUES(?) RETURNING id", (b.model_dump_json(),)
        ).fetchone()[0]
    audit(u["name"], "grant.add", dict(id=i, **b.model_dump()))
    return {"id": i}


@app.delete("/grants/{i}")
def revoke(i: int, u=Depends(admin)):
    with db("iam") as c:
        c.execute("DELETE FROM grants WHERE id=?", (i,))
    audit(u["name"], "grant.revoke", i)
    return {}


@app.get("/access")
def access(u=Depends(admin)):
    with db("iam") as c:
        users = [
            dict(name=r[0], teams=json.loads(r[1]), disabled=bool(r[2]))
            for r in c.execute("SELECT name,teams,disabled FROM users")
        ]
        return dict(users=users, rules=policies(c), actions=actions)


@app.get("/audit")
def events(u=Depends(admin)):
    with db("audit") as c:
        return [dict(r) for r in c.execute("SELECT * FROM events ORDER BY ordinal DESC LIMIT 500")]
