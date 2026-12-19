"""Pull-only middleware deployments. No cloud credentials or shell input on the wire."""

import hashlib
import ipaddress
import json
import secrets
import time
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import Field

from . import connections, host_apps, scheduling
from .common import Model, allowed, audit, check, db, identity, principal, require
from .firewall import PRIVATE
from .store import asset

router = APIRouter()


class Registration(Model):
    name: str = Field(pattern="^[a-zA-Z0-9_-]{2,48}$")
    connection: str = Field(pattern="^[a-f0-9]{32}$")
    vpc: str = Field(pattern="^[a-z][a-z0-9-]{1,62}$")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@router.post("/agents")
def register(b: Registration, u=Depends(connections.admin)):
    key = uuid.uuid4().hex
    token = secrets.token_urlsafe(40)
    with db("cloud") as c:
        conn = connections.lookup(c, b.connection)
        check(conn["status"] == "enabled", "请先启用云连接", 409)
        check(conn["cloud"] == "gcp" or b.vpc.startswith("vpc-"), "请填写 VPC ID")
        c.execute(
            "INSERT INTO agents VALUES(?,?,?,?,?,0,1)", (key, b.name, b.connection, b.vpc, digest(token))
        )
    audit(u["name"], "agent.register", dict(id=key, **b.model_dump()))
    return dict(id=key, token=token)


@router.get("/agents")
def listing(u=Depends(identity)):
    items = []
    with db("cloud") as c:
        states = {r["agent"]: r for r in c.execute("SELECT * FROM node_status")}
        for r in c.execute(
            """SELECT a.*,c.project,c.environment,c.region,c.cloud,c.status FROM agents a JOIN connections c ON c.id=a.connection ORDER BY a.name"""
        ):
            if not u["admin"] and not (
                r["enabled"]
                and r["status"] == "enabled"
                and allowed(
                    u,
                    "deploy",
                    project=r["project"],
                    environment=r["environment"],
                    cloud=r["cloud"],
                    category="server",
                    connection=r["connection"],
                )
            ):
                continue
            items.append(
                dict(
                    **{
                        k: r[k]
                        for k in (
                            "id",
                            "name",
                            "vpc",
                            "connection",
                            "seen",
                            "enabled",
                            "region",
                            "cloud",
                        )
                    },
                    protocol=states[r["id"]]["protocol"] if r["id"] in states else 1,
                    busy=bool(r["id"] in states and states[r["id"]]["busy"]),
                    online=bool(r["enabled"] and r["seen"] > time.time() - 90),
                )
            )
    return items


@router.post("/agents/{key}/rotate")
def rotate(key: str, u=Depends(connections.admin)):
    token = secrets.token_urlsafe(40)
    with db("cloud") as c:
        check(
            c.execute(
                "UPDATE agents SET digest=?,enabled=1,seen=0 WHERE id=?", (digest(token), key)
            ).rowcount,
            "Worker 不存在",
            404,
        )
    audit(u["name"], "agent.rotate", key)
    return {"token": token}


@router.delete("/agents/{key}")
def disable(key: str, u=Depends(connections.admin)):
    with db("cloud") as c:
        check(
            c.execute("UPDATE agents SET enabled=0,digest=NULL WHERE id=?", (key,)).rowcount,
            "Worker 不存在",
            404,
        )
    audit(u["name"], "agent.disable", key)
    return {}


def route(c, s, u):
    if not s.agent:
        return
    require(u, "deploy", **s.scope())
    check(
        c.execute(
            """SELECT 1 FROM agents a WHERE a.id=? AND a.connection=? AND a.vpc=? AND
            (a.enabled=1 OR (? AND EXISTS (SELECT 1 FROM agents b WHERE b.connection=a.connection AND b.vpc=a.vpc AND b.enabled=1)))""",
            (s.agent, s.connection, s.agent_vpc, s.agent_pool),
        ).fetchone(),
        "Worker 已停用或与连接、VPC 不匹配",
        409,
    )


def enqueue(c, key, s, actor):
    added = c.execute(
        "INSERT INTO deployments VALUES(?,?,?,'queued',?,NULL,'') ON CONFLICT DO NOTHING",
        (key, s.agent, actor, time.time()),
    ).rowcount
    if added:
        scheduling.snapshot(c, key, s)


def status(c, key):
    d = c.execute("SELECT agent,state,updated,reason FROM deployments WHERE asset=?", (key,)).fetchone()
    if not d:
        return None
    out = dict(d)
    pool = c.execute("SELECT count(*),sum(tried) FROM candidates WHERE asset=?", (key,)).fetchone()
    out.update(members=pool[0], attempts=pool[1] or 0)
    if d["state"] == "reserved" and d["updated"] <= time.time() - scheduling.PREFLIGHT:
        waiting = c.execute(
            "SELECT 1 FROM candidates q JOIN agents a ON a.id=q.agent WHERE q.asset=? AND q.tried=0 AND a.enabled=1 AND q.queued>?",
            (key, time.time() - 1800),
        ).fetchone()
        out.update(state="queued" if waiting else "expired", reason="预检租约失效")
    if d["state"] in ("running", "queued") and d["updated"] < time.time() - 1800:
        out.update(state="expired", reason="超时，请先人工核对主机上的执行结果")
    return out


@router.post("/assets/{key}/middleware/retry")
def retry(key: str, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        row, s = asset(c, key)
        require(u, "apply", **s.scope())
        s = host_apps.resolve(c, row, s)
        route(c, s, u)
        conn = connections.connection_for(s)
        req = host_apps.request(c, key)
        if conn and conn["dual"] and req:
            check(u["name"] != req["actor"], "需要另一位授权人重试", 403)
        scheduling.recover(c)
        d = status(c, key)
        check(
            d and d["state"] in ("failed", "expired") and row["state"] not in ("queued", "running"),
            "任务不可重试",
            409,
        )
        c.execute(
            "UPDATE deployments SET actor=?,state='queued',updated=?,lease=NULL,reason='' WHERE asset=?",
            (u["name"], time.time(), key),
        )
        scheduling.snapshot(c, key, s)
    audit(u["name"], "middleware.retry", key)
    return {}


def authenticate(c, token):
    row = c.execute("SELECT * FROM agents WHERE enabled=1 AND digest=?", (digest(token),)).fetchone()
    check(row, "Worker 凭据无效", 401)
    c.execute("UPDATE agents SET seen=? WHERE id=?", (time.time(), row["id"]))
    return row["id"]


class Poll(Model):
    health: bool = False
    samples: bool = False
    busy: bool = False
    protocol: Literal[1, 2] = 1
    asset: str = ""
    lease: str = ""


@router.post("/agent/claim")
def claim(b: Poll, x_worker_token: str = Header(default="")):
    with db("cloud") as c:
        c.lock()
        agent = authenticate(c, x_worker_token)
        c.execute(
            "INSERT INTO node_status VALUES(?,?,?) ON CONFLICT (agent) DO UPDATE SET protocol=excluded.protocol,busy=excluded.busy",
            (agent, b.protocol, int(b.busy)),
        )
        scheduling.recover(c)
        if b.busy:
            if b.asset and b.lease:
                c.execute(
                    "UPDATE deployments SET updated=? WHERE state='reserved' AND agent=? AND asset=? AND lease=?",
                    (time.time(), agent, b.asset, digest(b.lease)),
                )
            return {}
        d = scheduling.next_job(c, agent, b.protocol)
        if not d:
            if b.health and b.protocol == 2:
                from .monitor import claim as probe

                return probe(c, agent, b.samples)
            return {}
        key = d["asset"]
        row, s = asset(c, key)
        try:
            s = host_apps.resolve(c, row, s)
            with db("iam") as iam:
                u = principal(iam, d["actor"])
            check(
                u and s.connection and (s.agent == agent if not s.agent_pool else d["member"] == agent),
                "任务授权已失效",
            )
            route(c, s, u)
            require(u, "apply", **s.scope())
            if s.security:
                require(u, "firewall", **s.scope())
            connections.connection_for(s)
            facts = json.loads(row["facts"])
            ip = ipaddress.IPv4Address(facts.get("private_ip", ""))
            check(
                any(ip in n for n in PRIVATE) and facts.get("id") and facts["id"] == row["external"],
                "目标主机身份或私网地址不可用",
            )
        except (HTTPException, ValueError):
            c.execute(
                "UPDATE deployments SET state='failed',reason='请检查授权、连接与目标主机私网地址',updated=? WHERE asset=?",
                (time.time(), key),
            )
            return {}
        lease = secrets.token_urlsafe(32)
        reserved = b.protocol == 2
        c.execute("UPDATE node_status SET busy=1 WHERE agent=?", (agent,))
        if d["member"]:
            c.execute("UPDATE candidates SET tried=1 WHERE asset=? AND agent=?", (key, agent))
        c.execute(
            "UPDATE deployments SET state=?,agent=?,updated=?,lease=?,reason='' WHERE asset=?",
            ("reserved" if reserved else "running", agent, time.time(), digest(lease), key),
        )
        active = host_apps.installed(c, key)
        payload = dict(
            previous=active["body"]["apps"][0]["version"] if active else "",
            asset=key,
            reserved=reserved,
            standalone=bool(host_apps.request(c, key)),
            lease=lease,
            agent=agent,
            vpc=s.agent_vpc,
            address=str(ip),
            apps=[a.model_dump() for a in s.apps],
            exposed=list(s.security.sources) if s.security else [],
        )
    audit(agent, "middleware.claim", key)
    return payload


class Start(Model):
    asset: str
    lease: str
    address: str


@router.post("/agent/start")
def start(b: Start, x_worker_token: str = Header(default="")):
    with db("cloud") as c:
        c.lock()
        agent = authenticate(c, x_worker_token)
        d = c.execute(
            """SELECT * FROM deployments WHERE asset=? AND state='reserved' AND agent=? AND lease=? AND updated>?""",
            (b.asset, agent, digest(b.lease), time.time() - scheduling.PREFLIGHT),
        ).fetchone()
        check(d, "预检租约失效", 409)
        row, s = asset(c, b.asset)
        s = host_apps.resolve(c, row, s)
        with db("iam") as iam:
            u = principal(iam, d["actor"])
        check(u, "账号不可用", 403)
        require(u, "apply", **s.scope())
        if s.security:
            require(u, "firewall", **s.scope())
        route(c, s, u)
        connections.connection_for(s)
        facts = json.loads(row["facts"])
        check(
            facts.get("private_ip") == b.address and facts.get("id") == row["external"],
            "目标主机已变化",
            409,
        )
        c.execute(
            "UPDATE deployments SET state='running',updated=? WHERE asset=?", (time.time(), b.asset)
        )
    audit(agent, "middleware.start", b.asset)
    return {"started": True}


class Report(Model):
    asset: str
    lease: str
    result: Literal["healthy", "unreachable", "failed", "timeout", "rejected"]


@router.post("/agent/report")
def report(b: Report, x_worker_token: str = Header(default="")):
    with db("cloud") as c:
        c.lock()
        agent = authenticate(c, x_worker_token)
        if (
            b.result != "healthy"
            and c.execute(
                """
            SELECT 1 FROM deployments WHERE asset=? AND agent=? AND state='reserved' AND lease=? AND updated>?""",
                (b.asset, agent, digest(b.lease), time.time() - scheduling.PREFLIGHT),
            ).fetchone()
        ):
            scheduling.release(c, b.asset, b.result)
            audit(agent, "middleware.preflight." + b.result, b.asset)
            return {}
        check(
            c.execute(
                """UPDATE deployments SET state=?,reason=?,updated=?,lease=NULL WHERE asset=? AND agent=? AND state='running' AND lease=? AND updated>?""",
                (
                    "healthy" if b.result == "healthy" else "failed",
                    b.result,
                    time.time(),
                    b.asset,
                    agent,
                    digest(b.lease),
                    time.time() - 1800,
                ),
            ).rowcount,
            "租约已失效",
            409,
        )
        if b.result == "healthy":
            host_apps.record(c, b.asset)
            from .monitor import auto_schedule

            auto_schedule(c, b.asset)
    audit(agent, "middleware." + b.result, b.asset)
    return {}
