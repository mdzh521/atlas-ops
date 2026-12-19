"""Independent read-only probes, serialized against asset changes."""

import ipaddress
import json
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException

from . import agents, archive, history, host_apps, run_schedules, runbooks
from .collectors import Sample, selection
from .common import Model, allowed, audit, check, db, identity, principal, require
from .connections import connection_for
from .firewall import PRIVATE
from .store import LIVE, asset

router = APIRouter()


def auto_schedule(c, key):
    row, s = asset(c, key)
    s = host_apps.resolve(c, row, s)
    if not selection(s.apps):
        return
    actor = c.execute("SELECT actor FROM deployments WHERE asset=?", (key,)).fetchone()[0]
    with db("iam") as iam:
        u = principal(iam, actor)
    if u and all(allowed(u, op, **s.scope()) for op in ("monitor", "view")):
        c.execute(
            "INSERT INTO probes VALUES(?,'health',?,15,NULL,'queued',?,'{}',NULL,NULL) ON CONFLICT DO NOTHING",
            (key, actor, time.time()),
        )


@router.get("/telemetry/{key}")
def telemetry(key: str, u=Depends(identity)):
    with db("cloud") as c:
        row, s = asset(c, key)
        require(u, "view", **s.scope())
        logs = allowed(u, "logs", **s.scope())
        samples = {}
        for r in c.execute(
            "SELECT * FROM telemetry WHERE asset=? AND at>? ORDER BY at", (key, time.time() - 86400)
        ):
            group = samples.setdefault(r["component"], dict(history=[], lines=[]))
            group["history"].append(dict(at=r["at"], cpu=r["cpu"], memory=r["memory"]))
            if logs:
                group["lines"] = list(dict.fromkeys(group["lines"] + json.loads(r["lines"])))[-100:]
        return dict(name=s.name, logs=logs, samples=samples)


class Schedule(Model):
    minutes: Literal[0, 15, 60, 360, 1440] = 0
    stop: bool = False


def finish(c, key, kind, state, result):
    now = time.time()
    c.execute(
        "INSERT INTO probe_history(asset,kind,at,state,result) VALUES(?,?,?,?,?)",
        (key, kind, now, state, json.dumps(result)),
    )
    c.execute(
        "DELETE FROM probe_history WHERE id IN (SELECT id FROM probe_history WHERE asset=? AND kind=? ORDER BY id DESC OFFSET 500)",
        (key, kind),
    )
    payload = dict(last=state, checked=now, result=result)
    if runbooks.checking(c, key, kind):
        # Keep an existing periodic check's original due time and execution identity.
        c.execute(
            "UPDATE probes SET state=?,updated=?,result=?,lease=NULL WHERE asset=? AND kind=?",
            (state, now, json.dumps(payload), key, kind),
        )
        runbooks.finished(c, key, kind, state, result)
        return
    # Only a confirmed unhealthy periodic check gets one accelerated read-only follow-up.
    recheck = False
    if kind == "health" and state == "alert":
        previous = c.execute(
            "SELECT minutes,result FROM probes WHERE asset=? AND kind=?", (key, kind)
        ).fetchone()
        if previous and previous["minutes"] and not json.loads(previous["result"]).get("recheck"):
            payload["recheck"] = True
            recheck = True
    c.execute(
        """UPDATE probes SET state=?,updated=?,result=?,lease=NULL,
    due=CASE WHEN minutes>0 THEN ?+CASE WHEN ? THEN 120 ELSE minutes*60 END END WHERE asset=? AND kind=?""",
        (state, now, json.dumps(payload), now, recheck, key, kind),
    )


def expire(c):
    for r in c.execute(
        "SELECT asset FROM probes WHERE kind='health' AND state IN ('queued','running') AND updated<?",
        (time.time() - 180,),
    ).fetchall():
        finish(c, r[0], "health", "failed", ["节点未领取或未按时回报"])


def idle(c, key):
    expire(c)
    check(
        not c.execute("SELECT 1 FROM probes WHERE asset=? AND state='running'", (key,)).fetchone(),
        "巡检运行中",
        409,
    )


def eligible(c, row, s):
    d = agents.status(c, row["id"])
    kinds = []
    if (
        row["state"] == "managed"
        and row["facts"] != "{}"
        and (s.connection or LIVE)
        and (not d or d["state"] not in ("queued", "reserved", "running"))
    ):
        kinds.append("drift")
        if d and d["state"] == "healthy":
            kinds.append("health")
    return kinds, d


def task_issues(state, deployment):
    issues = []
    if state == "failed":
        issues.append("云任务失败")
    if deployment in ("expired", "failed"):
        issues.append("部署超时" if deployment == "expired" else "部署失败")
    return issues


@router.get("/monitor/{key}/{kind}/history")
def probe_history(key: str, kind: Literal["drift", "health"], u=Depends(identity)):
    with db("cloud") as c:
        _, s = asset(c, key)
        require(u, "view", **s.scope())
        return [
            dict(at=r["at"], state=r["state"], result=json.loads(r["result"]))
            for r in c.execute(
                "SELECT * FROM probe_history WHERE asset=? AND kind=? AND at>? ORDER BY id DESC",
                (key, kind, time.time() - 30 * 86400),
            )
        ]


@router.get("/monitor")
def overview(u=Depends(identity)):
    items = []
    with db("cloud") as c:
        c.lock()
        expire(c)
        sampled = {
            r[0]
            for r in c.execute(
                "SELECT DISTINCT asset FROM telemetry WHERE at>?",
                (time.time() - history.METRIC_DAYS * history.DAY,),
            )
        }
        if archive.ENABLED:
            sampled.update(
                r[0]
                for r in c.execute(
                    "SELECT asset FROM archive_targets WHERE latest>?", (time.time() - 90 * history.DAY,)
                )
            )
        for (key,) in c.execute("SELECT id FROM assets ORDER BY updated DESC"):
            row, s = asset(c, key)
            if not allowed(u, "view", **s.scope()):
                continue
            kinds, d = eligible(c, row, s)
            probes = {
                p["kind"]: dict(
                    state=p["state"],
                    minutes=p["minutes"],
                    updated=p["updated"],
                    due=p["due"],
                    **json.loads(p["result"]),
                )
                for p in c.execute("SELECT * FROM probes WHERE asset=?", (key,))
            }
            issues = task_issues(row["state"], d["state"] if d else None)
            reserved = [k for k in ("drift", "health") if runbooks.active(c, key, k)]
            available = (
                [
                    k
                    for k in kinds
                    if k not in reserved and probes.get(k, {}).get("state") not in ("running", "queued")
                ]
                if allowed(u, "monitor", **s.scope()) and (s.connection or u["admin"])
                else []
            )
            if kinds or probes or issues or key in sampled:
                items.append(
                    dict(
                        id=key,
                        name=s.name,
                        product=s.product,
                        region=s.region,
                        project=s.project,
                        environment=s.environment,
                        sampled=key in sampled,
                        canLogs=allowed(u, "logs", **s.scope()),
                        writable=allowed(u, "monitor", **s.scope()) and bool(s.connection or u["admin"]),
                        kinds=kinds,
                        canRun="drift" in available,
                        runKinds=available,
                        reserved=reserved,
                        probes=probes,
                        issues=issues,
                    )
                )
    return items


@router.post("/monitor/{key}/{kind}")
def schedule(key: str, kind: Literal["health", "drift"], b: Schedule, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        row, s = asset(c, key)
        require(u, "view", **s.scope())
        require(u, "monitor", **s.scope())
        check(s.connection or u["admin"], "默认身份仅限管理员", 403)
        expire(c)
        check(not runbooks.active(c, key, kind), "资源正在执行编排，请从运维编排停止", 409)
        if b.stop:
            c.execute(
                """UPDATE probes SET minutes=0,due=NULL,state=CASE WHEN state='queued' THEN 'paused' ELSE state END WHERE asset=? AND kind=?""",
                (key, kind),
            )
        else:
            check(kind in eligible(c, row, s)[0], "当前资源不支持该巡检", 409)
            check(
                not c.execute(
                    "SELECT 1 FROM probes WHERE asset=? AND kind=? AND state IN ('queued','running')",
                    (key, kind),
                ).fetchone(),
                "巡检已提交",
                409,
            )
            c.execute(
                """INSERT INTO probes VALUES(?,?,?,?,NULL,'queued',?,'{}',NULL,NULL)
                ON CONFLICT(asset,kind) DO UPDATE SET actor=excluded.actor,minutes=excluded.minutes,
                due=NULL,state='queued',updated=excluded.updated,agent=NULL,lease=NULL,result=(probes.result::jsonb - 'recheck')::text""",
                (key, kind, u["name"], b.minutes, time.time()),
            )
    audit(u["name"], "monitor." + kind, dict(asset=key, minutes=b.minutes, stop=b.stop))
    return {}


def tick(c):
    expire(c)
    c.execute("DELETE FROM probe_history WHERE at<?", (time.time() - 30 * 86400,))
    c.execute(
        "UPDATE probes SET state='queued',due=NULL,updated=? WHERE due<=? AND state NOT IN ('queued','running')",
        (time.time(), time.time()),
    )

    run_schedules.tick(c)


def claim(c, agent=None, samples=False):
    kind = "health" if agent else "drift"
    rows = c.execute(
        """SELECT p.* FROM probes p LEFT JOIN deployments d ON d.asset=p.asset
    WHERE p.kind=? AND p.state='queued' AND (?::text IS NULL OR d.agent=?) ORDER BY p.updated""",
        (kind, agent, agent),
    ).fetchall()
    for p in rows:
        key = p["asset"]
        flow = runbooks.checking(c, key, kind)
        if flow:
            p = dict(p)
            p["actor"] = flow["actor"]
        row, s = asset(c, key)
        try:
            if c.execute("SELECT 1 FROM probes WHERE asset=? AND state='running'", (key,)).fetchone():
                continue
            check(kind in eligible(c, row, s)[0], "资源不可用")
            with db("iam") as iam:
                u = principal(iam, p["actor"])
            check(u and (s.connection or u["admin"]), "身份不可用")
            for op in ("view", "monitor"):
                require(u, op, **s.scope())
            connection_for(s)
            lease = secrets.token_urlsafe(32)
            if agent:
                s = host_apps.resolve(c, row, s)
                facts = json.loads(row["facts"])
                ip = ipaddress.IPv4Address(facts.get("private_ip", ""))
                check(
                    s.apps
                    and facts.get("id")
                    and facts["id"] == row["external"]
                    and any(ip in n for n in PRIVATE)
                    and (host_apps.network(c, row, s) or s.agent_vpc) == s.agent_vpc
                    and c.execute(
                        "SELECT 1 FROM agents WHERE id=? AND connection=? AND vpc=? AND enabled=1",
                        (agent, s.connection, s.agent_vpc),
                    ).fetchone(),
                    "目标不一致",
                )
                task = dict(
                    probe=True,
                    asset=key,
                    agent=agent,
                    address=str(ip),
                    vpc=s.agent_vpc,
                    lease=lease,
                    apps=[a.name for a in s.apps],
                    samples=selection(s.apps) if samples else {},
                )
        except (HTTPException, ValueError):
            finish(c, key, kind, "failed", ["请核对资源状态、权限和连接"])
            continue
        c.execute(
            "UPDATE probes SET state='running',agent=?,lease=?,updated=? WHERE asset=? AND kind=?",
            (agent, agents.digest(lease), time.time(), key, kind),
        )
        if agent:
            c.execute("UPDATE node_status SET busy=1 WHERE agent=?", (agent,))
            return task
        return p, row, s
    return {}


class Receipt(Model):
    samples: dict[str, Sample] = {}
    asset: str
    lease: str
    result: (
        dict[str, Literal["healthy", "starting", "unhealthy", "stopped", "unknown"]]
        | Literal["failed", "timeout", "unreachable", "rejected"]
    )


@router.post("/agent/health")
def receipt(b: Receipt, x_worker_token: str = Header(default="")):
    with db("cloud") as c:
        c.lock()
        agent = agents.authenticate(c, x_worker_token)
        check(
            c.execute(
                """SELECT 1 FROM probes WHERE asset=? AND kind='health' AND state='running' AND agent=? AND lease=? AND updated>?""",
                (b.asset, agent, agents.digest(b.lease), time.time() - 180),
            ).fetchone(),
            "租约已失效",
            409,
        )
        state = "failed"
        result = [b.result]
        if isinstance(b.result, dict):
            row, s = asset(c, b.asset)
            apps = host_apps.resolve(c, row, s).apps
            names = [a.name for a in apps]
            selected = selection(apps)
            for name, sample in b.samples.items():
                check(name in selected, "采集组件未启用", 409)
                metrics, logs = selected[name]
                if not time.time() - 86400 < sample.at <= time.time() + 120:
                    continue

                c.execute(
                    "INSERT INTO telemetry VALUES(?,?,?,?,?,?) ON CONFLICT (asset,component,at) DO UPDATE SET cpu=excluded.cpu,memory=excluded.memory,lines=excluded.lines",
                    (
                        b.asset,
                        name,
                        sample.at,
                        sample.cpu if metrics else None,
                        sample.memory if metrics else None,
                        json.dumps(sample.lines if logs else []),
                    ),
                )
                archive.enqueue(c, "middleware", b.asset, name, sample.at)
            check(set(names) == set(b.result), "组件不匹配", 409)
            state = "ok" if all(v == "healthy" for v in b.result.values()) else "alert"
            result = [f"{name} · {b.result[name]}" for name in names]
        finish(c, b.asset, "health", state, result)
    audit(agent, "monitor.health." + state, b.asset)
    return {}
