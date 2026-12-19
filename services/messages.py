"""Scope-aware cloud event inbox; store event identifiers, no plan or log contents."""

import time

from fastapi import APIRouter, Depends
from pydantic import Field

from .common import Model, allowed, db, identity
from .runbooks import accessible
from .store import asset

router = APIRouter()


class Read(Model):
    through: int = Field(ge=0, le=2**63 - 1)


def feed(c, u, summary):
    seen = c.execute("SELECT through FROM notice_reads WHERE username=?", (u["name"],)).fetchone()
    cursor = seen[0] if seen else 0
    names = {}
    rows = []
    count = through = 0
    for event in c.execute(
        "SELECT * FROM notices WHERE at>=? AND seq>? ORDER BY seq DESC",
        (time.time() - 2592000, cursor if summary else 0),
    ):
        k = event["target"]
        cache = (event["kind"], k)
        if cache not in names:
            if event["kind"] == "schedule":
                r = c.execute(
                    "SELECT actor,(body::json->>'name') name FROM run_schedules WHERE id=?", (k,)
                ).fetchone()
                names[cache] = r["name"] if r and (r["actor"] == u["name"] or u["admin"]) else None
            elif event["kind"] == "run":
                r = c.execute("SELECT name FROM runs WHERE id=?", (k,)).fetchone()
                names[cache] = r[0] if r and accessible(c, k, u) else None
            else:
                if not c.execute("SELECT 1 FROM assets WHERE id=?", (k,)).fetchone():
                    continue
                _, spec = asset(c, k)
                names[cache] = spec.name if allowed(u, "view", **spec.scope()) else None
        if not names[cache]:
            continue
        through = max(through, event["seq"])
        unread = event["seq"] > cursor
        count += int(unread)
        if not summary and len(rows) < 200:
            rows.append(dict(**event, name=names[cache], unread=unread))
        elif not unread:
            break
    return dict(count=count, through=through, rows=rows)


@router.get("/messages")
def listing(summary: bool = False, u=Depends(identity)):
    with db("cloud") as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return feed(c, u, summary)


@router.post("/messages")
def read(b: Read, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        current = feed(c, u, True)
        c.execute(
            """INSERT INTO notice_reads VALUES(?,?) ON CONFLICT(username)
            DO UPDATE SET through=greatest(notice_reads.through,excluded.through)""",
            (u["name"], min(b.through, current["through"])),
        )
    return {}
