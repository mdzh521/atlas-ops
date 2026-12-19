"""Machine inventory, outbound telemetry, rule-based triage and scoped log search."""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, Header
from pydantic import Field

from . import archive, history, notifications, tickets
from .catalog import Spec
from .common import Model, allowed, audit, check, db, identity, require, service

app = service("operations")
app.include_router(notifications.router)


class Policy(Model):
    owner: str = Field(default="", max_length=64)
    cpu: int = Field(default=90, ge=1, le=100)
    memory: int = Field(default=90, ge=1, le=100)
    disk: int = Field(default=85, ge=1, le=100)
    logs: bool = False


class Enroll(Policy):
    name: str = Field(default="", pattern="^[a-zA-Z0-9._-]{0,64}$")
    project: str = Field(default="", pattern="^[a-zA-Z0-9_-]{0,64}$")
    environment: str = Field(default="", pattern="^[a-zA-Z0-9_-]{0,32}$")
    asset: str = Field(default="", pattern="^([a-f0-9]{32})?$")


class Change(Policy):
    maintenance_minutes: int = Field(default=0, ge=0, le=1440)
    revision: int


Percent = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]


class Frame(Model):
    at: int
    hostname: str = Field(min_length=1, max_length=128)
    system: str = Field(max_length=160)
    cores: int = Field(ge=1, le=65536)
    ram_mb: int = Field(gt=0)
    root_gb: float = Field(gt=0, allow_inf_nan=False)
    cpu: Percent
    memory: Percent
    disk: Percent
    uptime: int = Field(ge=0)
    log_error: bool = False
    lines: list[Annotated[str, Field(max_length=512)]] = Field(default_factory=list, max_length=40)


def scope(m):
    return dict(
        project=m["project"],
        environment=m["environment"],
        category="server",
        connection=m["connection"],
        cloud=m["cloud"],
        resource=m["name"],
    )


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def get(c, key, u, op="view"):
    m = c.execute("SELECT * FROM machines WHERE id=?", (key,)).fetchone()
    check(m, "机器不存在", 404)
    require(u, "view", **scope(m))
    require(u, op, **scope(m))
    return m


def policy(b):
    return b.model_dump_json(include={"cpu", "memory", "disk", "logs"})


@app.post("/machines")
def enroll(b: Enroll, u=Depends(identity)):
    check(u["admin"], "仅管理员可接入机器", 403)
    name, project, env, cloud, connection = b.name, b.project, b.environment, "local", "local"
    if b.asset:
        with db("cloud") as c:
            row = c.execute("SELECT * FROM assets WHERE id=?", (b.asset,)).fetchone()
            check(
                row
                and row["state"] == "managed"
                and (row["product"] or "").endswith(".server")
                and row["facts"] != "{}",
                "请选择已纳管的服务器",
                409,
            )
            s = Spec.model_validate_json(row["spec"])
            name, project, env, cloud, connection = (
                s.name,
                s.project,
                s.environment,
                s.scope()["cloud"],
                s.scope()["connection"],
            )
    check(name and project and env, "需填写名称、项目和环境")
    key = uuid.uuid4().hex
    token = secrets.token_urlsafe(40)
    with db("operations") as c:
        check(
            c.execute(
                "INSERT INTO machines VALUES(?,?,?,?,?,?,?,?,?,1,0,?,0,1) ON CONFLICT DO NOTHING",
                (key, name, project, env, cloud, connection, b.asset, b.owner, digest(token), policy(b)),
            ).rowcount,
            "机器已登记，可轮换接入令牌",
            409,
        )
    audit(u["name"], "machine.enroll", key)
    return dict(id=key, token=token)


@app.post("/machines/{key}/access/{action}")
def access(key: str, action: Literal["rotate", "disable"], u=Depends(identity)):
    check(u["admin"], "仅管理员可管理令牌", 403)
    token = secrets.token_urlsafe(40) if action == "rotate" else ""
    with db("operations") as c:
        c.lock()
        machine = get(c, key, u)
        c.execute(
            "UPDATE machines SET digest=?,enabled=?,seen=0,revision=revision+1 WHERE id=?",
            (digest(token) if token else None, int(bool(token)), key),
        )
        for row in c.execute(
            "SELECT * FROM incidents WHERE machine=? AND ended IS NULL", (key,)
        ).fetchall():
            close_incident(c, machine, row, time.time(), "closed")
    audit(u["name"], "machine." + action, key)
    return dict(id=key, token=token)


@app.put("/machines/{key}")
def change(key: str, b: Change, u=Depends(identity)):
    with db("operations") as c:
        c.lock()
        m = get(c, key, u, "operate")
        check(u["admin"] or b.logs == json.loads(m["policy"])["logs"], "仅管理员可改变日志收集策略", 403)
        check(
            c.execute(
                "UPDATE machines SET policy=?,owner=?,maintenance=?,revision=revision+1 WHERE id=? AND revision=?",
                (
                    policy(b),
                    b.owner,
                    time.time() + 60 * b.maintenance_minutes if b.maintenance_minutes else 0,
                    key,
                    b.revision,
                ),
            ).rowcount,
            "配置已变更，请刷新",
            409,
        )
        evaluate(c, c.execute("SELECT * FROM machines WHERE id=?", (key,)).fetchone(), time.time())
    audit(u["name"], "machine.policy", dict(machine=key, settings=b.model_dump()))
    return {}


RULES = {
    "offline": ("心跳中断", "先核对目标机电源、采集服务和出站 HTTPS，再确认令牌是否轮换。"),
    "disk": ("根分区空间不足", "检查日志增长、镜像和数据文件。核对备份后再扩容或清理。"),
    "memory": ("内存压力持续偏高", "排查内存占用增长的进程，关联容器限额和 OOM 记录。"),
    "cpu": ("CPU 持续繁忙", "核对近期发布、批处理和进程负载，评估扩容或限流。"),
    "log_error": ("日志源不可读", "核对日志文件路径、轮转策略和采集账号的只读权限。"),
}


def close_incident(c, m, row, now, phase):
    c.execute("UPDATE incidents SET ended=? WHERE id=?", (now, row["id"]))
    tickets.record(c, row["id"], now, phase)
    notifications.enqueue(c, m, row, phase, now, RULES[row["kind"]][0])


def evaluate(c, m, now):
    if not m["enabled"] or not m["seen"] or m["maintenance"] > now:
        return
    key = m["id"]
    active = {}
    settings = json.loads(m["policy"])
    if now - m["seen"] > 180:
        active["offline"] = "超过 180 秒未收到数据"
    else:
        frames = [
            json.loads(r[0])
            for r in c.execute(
                "SELECT body FROM samples WHERE machine=? AND at>? ORDER BY at DESC LIMIT 3",
                (key, now - 300),
            )
        ]
        if not frames:
            return
        for k in ("cpu", "memory", "disk"):
            count = 1 if k == "disk" else 3
            if len(frames) >= count and all(f[k] >= settings[k] for f in frames[:count]):
                active[k] = f"最近 {count} 次达到 {settings[k]}%，最新 {frames[0][k]}%"
        if frames[0]["log_error"] and settings["logs"]:
            active["log_error"] = "采集端报告读取异常"
    for k, reason in active.items():
        incident = dict(id=uuid.uuid4().hex, kind=k, started=now)
        if c.execute(
            "INSERT INTO incidents VALUES(?,?,?,?,?,'','',NULL) ON CONFLICT DO NOTHING",
            (incident["id"], key, k, now, reason),
        ).rowcount:
            tickets.record(c, incident["id"], now, "opened", note=reason)
            notifications.enqueue(c, m, incident, "opened", now, RULES[k][0])
        c.execute(
            "UPDATE incidents SET evidence=? WHERE machine=? AND kind=? AND ended IS NULL",
            (reason, key, k),
        )
    if "offline" not in active:
        for row in c.execute(
            "SELECT * FROM incidents WHERE machine=? AND ended IS NULL", (key,)
        ).fetchall():
            if row["kind"] not in active:
                close_incident(c, m, row, now, "resolved")


def sweep():
    # Release the writer lock between batches so ingestion can make progress.
    last = ""
    with db("operations") as c:
        while True:
            with c.transaction():
                c.lock()
                batch = c.execute(
                    "SELECT * FROM machines WHERE id>? AND enabled=1 AND seen>0 ORDER BY id LIMIT 50",
                    (last,),
                ).fetchall()
                if not batch:
                    break
                now = time.time()
                for m in batch:
                    evaluate(c, m, now)
                    tickets.escalate(c, m, now)
                last = batch[-1]["id"]
        for table, col, days in (
            ("entries", "at", history.LOG_DAYS),
            ("samples", "at", history.METRIC_DAYS),
            ("incidents", "ended", 90),
        ):
            cutoff = time.time() - days * 86400
            while True:
                with c.transaction():
                    n = c.execute(
                        f"DELETE FROM {table} WHERE ctid IN (SELECT ctid FROM {table} WHERE {col}<? LIMIT 1000)",
                        (cutoff,),
                    ).rowcount
                if n < 1000:
                    break

    history.prune(time.time())


@asynccontextmanager
async def lifetime(app):
    app.state.last_sweep = time.monotonic()

    async def run():
        while True:
            try:
                await asyncio.to_thread(sweep)
                await asyncio.to_thread(notifications.cleanup)
                app.state.last_sweep = time.monotonic()
            except Exception:
                logging.exception("machine evaluation failed")
            await asyncio.sleep(60)

    task = asyncio.create_task(run())
    delivery = asyncio.create_task(notifications.run())
    sender = asyncio.create_task(archive.run())
    try:
        yield
    finally:
        task.cancel()
        delivery.cancel()
        sender.cancel()
        await asyncio.gather(task, delivery, sender, return_exceptions=True)


app.router.lifespan_context = lifetime

SECRET = re.compile(
    r"(?i)passw|token|secret|authorization|cookie|bearer|api[-_]?key|://[^ ]+@|private key"
)


@app.post("/report")
def report(b: Frame, x_machine_token: str = Header(default="")):
    now = time.time()
    check(abs(b.at - now) <= 120, "请校准主机时间", 409)
    with db("operations") as c:
        c.lock()
        m = c.execute(
            "SELECT * FROM machines WHERE digest=? AND enabled=1", (digest(x_machine_token),)
        ).fetchone()
        check(m, "令牌已失效", 401)
        key = m["id"]
        last = c.execute("SELECT MAX(at) FROM samples WHERE machine=?", (key,)).fetchone()[0]
        check(not last or b.at > last, "重复或过期数据", 409)
        check(not m["seen"] or now - m["seen"] >= 15, "上报过于频繁", 429)
        c.execute("INSERT INTO samples VALUES(?,?,?)", (key, b.at, b.model_dump_json(exclude={"lines"})))
        logs = json.loads(m["policy"])["logs"]
        if logs:
            c.executemany(
                "INSERT INTO entries VALUES(?,?,?,?)",
                [(key, b.at, i, line) for i, line in enumerate(b.lines) if not SECRET.search(line)],
            )
        archive.enqueue(c, "machine", key, "机器", b.at)
        c.execute("UPDATE machines SET seen=? WHERE id=?", (now, key))
        evaluate(c, dict(m, seen=now), now)
    return dict(logs=logs)


def public(m, u, now):
    data = {
        k: m[k]
        for k in (
            "id",
            "name",
            "project",
            "environment",
            "cloud",
            "connection",
            "asset",
            "owner",
            "seen",
            "maintenance",
            "revision",
            "enabled",
        )
    }
    data.update(
        settings=json.loads(m["policy"]),
        canEdit=allowed(u, "operate", **scope(m)),
        canLogs=allowed(u, "logs", **scope(m)),
        state="disabled"
        if not m["enabled"]
        else "pending"
        if not m["seen"]
        else "offline"
        if now - m["seen"] > 180
        else "online",
    )
    return data


@app.get("/machines")
def machines(u=Depends(identity)):
    with db("operations") as c:
        now = time.time()
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        items = {}
        for m in c.execute(
            """SELECT m.*,(SELECT body FROM samples s WHERE s.machine=m.id ORDER BY at DESC LIMIT 1) AS frame FROM machines m ORDER BY m.name"""
        ):
            if allowed(u, "view", **scope(m)):
                items[m["id"]] = dict(
                    **public(m, u, now),
                    frame=json.loads(m["frame"]) if m["frame"] else None,
                    incidents=[],
                )
        for i in c.execute("SELECT * FROM incidents WHERE ended IS NULL ORDER BY started DESC"):
            if i["machine"] in items:
                items[i["machine"]]["incidents"].append(describe(i))
        return list(items.values())


def describe(r):
    title, advice = RULES[r["kind"]]
    return dict(**r, title=title, advice=advice)


tickets.register(app, scope, get, describe)


@app.get("/machines/{key}")
def detail(key: str, u=Depends(identity)):
    with db("operations") as c:
        m = get(c, key, u)
        samples = [
            json.loads(r[0])
            for r in c.execute(
                "SELECT body FROM samples WHERE machine=? AND at>? ORDER BY at",
                (key, time.time() - 86400),
            )
        ]
        incidents = [
            describe(r)
            for r in c.execute(
                "SELECT * FROM incidents WHERE machine=? ORDER BY ended IS NULL DESC,started DESC LIMIT 100",
                (key,),
            )
        ]
        return dict(**public(m, u, time.time()), samples=samples, incidents=incidents)


class Ack(Model):
    note: str = Field(min_length=1, max_length=300)


@app.post("/machines/{key}/ack/{incident}")
def ack(key: str, incident: str, b: Ack, u=Depends(identity)):
    check(b.note.strip(), "请填写处理记录")
    with db("operations") as c:
        c.lock()
        get(c, key, u, "operate")
        check(
            c.execute(
                "UPDATE incidents SET ack=?,note=? WHERE machine=? AND id=? AND ended IS NULL AND ack=''",
                (u["name"], b.note.strip(), key, incident),
            ).rowcount,
            "事件已更新，请刷新",
            409,
        )
        tickets.record(c, incident, time.time(), "ack", u["name"], b.note.strip())
    audit(u["name"], "machine.ack", dict(machine=key, id=incident))
    return {}


@app.get("/archive-status")
def archive_status(u=Depends(identity)):
    return archive.status(u["admin"])


@app.get("/trends/{source}/{key}")
def trends(
    source: Literal["machine", "middleware"],
    key: str,
    days: Literal["7", "30", "90"] = "7",
    u=Depends(identity),
):
    host = source == "machine"
    with db("operations" if host else "cloud") as c:
        if host:
            get(c, key, u)
        else:
            history.authorize(c, key, u)
        if days != "90":
            return history.trends(c, key, host, int(days), time.time())
    return archive.trends(source, key, time.time())


class Search(Model):
    level: Literal["", "error", "warn", "info", "debug", "other"] = ""
    source: Literal["machine", "middleware"]
    key: str = Field(pattern="^[a-f0-9]{32}$")
    text: str = Field(default="", max_length=100)
    component: str = Field(default="", max_length=60)
    minutes: Literal[15, 60, 360, 1440, 4320, 10080, 43200] = 60
    before: int | None = Field(default=None, ge=0, le=2**63 - 1)


@app.post("/logs")
def logs(b: Search, u=Depends(identity)):
    cutoff = time.time() - b.minutes * 60
    until = min(time.time() + 121, b.before if b.before is not None else time.time() + 121)
    with db("operations" if b.source == "machine" else "cloud") as c:
        if b.source == "machine":
            get(c, b.key, u, "logs")
        else:
            history.authorize(c, b.key, u, True)
        if b.minutes != 43200:
            result, cursor = history.log_page(c, b, cutoff, until)
    if b.minutes == 43200:
        result, cursor = archive.logs(b, cutoff, until)
    audit(u["name"], "operations.logs", dict(source=b.source, key=b.key, count=len(result)))
    return dict(rows=result, before=cursor)
