"""Machine incident workflow. All transitions share the incident write transaction."""

import json
import time
from typing import Literal

from fastapi import Depends
from pydantic import Field

from .common import Model, allowed, audit, check, db, identity


def record(c, key, at, action, actor="", note=""):
    c.execute(
        "INSERT INTO ticket_events(incident,at,action,actor,note) VALUES(?,?,?,?,?)",
        (key, at, action, actor, note),
    )


def escalate(c, m, now):
    if m["maintenance"] > now:
        return
    for row in c.execute(
        """SELECT id FROM incidents i WHERE machine=? AND ended IS NULL
    AND ack='' AND started<=? AND NOT EXISTS
    (SELECT 1 FROM ticket_events WHERE incident=i.id AND action='escalate')""",
        (m["id"], now - 900),
    ).fetchall():
        record(c, row["id"], now, "escalate", note="已超过 15 分钟未认领，请值班人员跟进")


class Update(Model):
    action: Literal["comment", "close"]
    note: str = Field(min_length=1, max_length=500)
    version: int = Field(ge=0)


class Seen(Model):
    through: int = Field(ge=0, le=2**63 - 1)


def visible(c, u, scope):
    return {m["id"]: m for m in c.execute("SELECT * FROM machines") if allowed(u, "view", **scope(m))}


def notice(c, u, ids):
    r = c.execute(
        """SELECT count(*),coalesce(max(seq),0) FROM ticket_events e
    JOIN incidents i ON e.incident=i.id WHERE i.machine IN (SELECT value FROM json_array_elements_text(?::json))
    AND seq>coalesce((SELECT through FROM ticket_reads WHERE username=?),0)""",
        (json.dumps(list(ids)), u["name"]),
    ).fetchone()
    seen = c.execute("SELECT through FROM ticket_reads WHERE username=?", (u["name"],)).fetchone()
    return dict(count=r[0], through=r[1], seen=seen[0] if seen else 0)


def register(app, scope, get, describe):
    @app.get("/notices")
    def notices(u=Depends(identity)):
        with db("operations") as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            return notice(c, u, visible(c, u, scope))

    @app.get("/messages")
    def messages(u=Depends(identity)):
        with db("operations") as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            machines = visible(c, u, scope)
            info = notice(c, u, machines)
            rows = [
                dict(
                    at=r["at"],
                    kind="ticket",
                    state=r["action"],
                    name=machines[r["machine"]]["name"],
                    target=r["incident"],
                    unread=r["seq"] > info["seen"],
                )
                for r in c.execute(
                    """
                SELECT e.at,e.action,e.incident,e.seq,i.machine FROM ticket_events e JOIN incidents i ON i.id=e.incident
                WHERE i.machine IN (SELECT value FROM json_array_elements_text(?::json)) ORDER BY e.seq DESC LIMIT 200""",
                    (json.dumps(list(machines)),),
                )
            ]
            return dict(**info, rows=rows)

    @app.post("/notices")
    def seen(b: Seen, u=Depends(identity)):
        with db("operations") as c:
            c.lock()
            n = notice(c, u, visible(c, u, scope))
            c.execute(
                """INSERT INTO ticket_reads VALUES(?,?) ON CONFLICT(username)
            DO UPDATE SET through=greatest(ticket_reads.through,excluded.through)""",
                (u["name"], min(n["through"], b.through)),
            )
        return {}

    @app.get("/tickets")
    def listing(u=Depends(identity)):
        with db("operations") as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            machines = visible(c, u, scope)
            ids = json.dumps(list(machines))
            rows = []
            for r in c.execute(
                """SELECT i.*,coalesce((SELECT max(seq) FROM ticket_events WHERE incident=i.id),0) version,
            EXISTS(SELECT 1 FROM ticket_events WHERE incident=i.id AND action='close') closed,
            EXISTS(SELECT 1 FROM ticket_events WHERE incident=i.id AND action='escalate') escalated
            FROM incidents i WHERE machine IN (SELECT value FROM json_array_elements_text(?::json))
            AND (i.ended IS NULL OR EXISTS(SELECT 1 FROM ticket_events WHERE incident=i.id))
            ORDER BY version DESC,started DESC""",
                (ids,),
            ):
                m = machines[r["machine"]]
                state = (
                    "closed"
                    if r["closed"]
                    else "review"
                    if r["ended"]
                    else "active"
                    if r["ack"]
                    else "urgent"
                    if r["escalated"]
                    else "new"
                )
                rows.append(
                    dict(
                        **describe(r),
                        name=m["name"],
                        project=m["project"],
                        environment=m["environment"],
                        state=state,
                        canEdit=allowed(u, "operate", **scope(m)),
                        canLogs=allowed(u, "logs", **scope(m)),
                    )
                )
            return dict(rows=rows, notice=notice(c, u, machines))

    @app.get("/tickets/{key}")
    def history(key: str, u=Depends(identity)):
        with db("operations") as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            r = c.execute("SELECT machine FROM incidents WHERE id=?", (key,)).fetchone()
            check(r, "工单不存在", 404)
            get(c, r["machine"], u)
            return [
                dict(e)
                for e in c.execute("SELECT * FROM ticket_events WHERE incident=? ORDER BY seq", (key,))
            ]

    @app.post("/tickets/{key}")
    def update(key: str, b: Update, u=Depends(identity)):
        check(b.note.strip(), "请填写处理记录")
        with db("operations") as c:
            c.lock()
            r = c.execute("SELECT * FROM incidents WHERE id=?", (key,)).fetchone()
            check(r, "工单不存在", 404)
            get(c, r["machine"], u, "operate")
            version, closed = c.execute(
                "SELECT coalesce(max(seq),0),bool_or(action='close') FROM ticket_events WHERE incident=?",
                (key,),
            ).fetchone()
            check(not closed and version == b.version, "工单状态已变化，请刷新", 409)
            check(b.action != "close" or r["ended"], "异常尚未结束，无法结单", 409)
            record(c, key, time.time(), b.action, u["name"], b.note.strip())
        audit(u["name"], "ticket." + b.action, dict(id=key))
        return {}
