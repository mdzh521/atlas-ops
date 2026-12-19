"""Persistent interval schedules. Only the central worker dispatches due runs."""

import json
import time
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, ValidationError

from . import runbooks
from .common import Model, allowed, audit, check, db, identity, principal
from .store import asset

router = APIRouter()


class Timing(Model):
    minutes: Literal[15, 60, 360, 1440]
    first: int = Field(default=0, ge=0, le=253402300799)

    def next_due(self):
        now = time.time()
        check(not self.first or now < self.first <= now + 366 * 86400, "下次执行时间需在未来 366 天内")
        return self.first or now + self.minutes * 60


class Schedule(Timing):
    flow: runbooks.Run


class Reschedule(Timing):
    revision: int = Field(ge=1)


class Change(Model):
    action: Literal["pause", "resume", "remove"]
    revision: int = Field(ge=1)


def visible(c, flow, u):
    return all(allowed(u, "view", **asset(c, k)[1].scope()) for k in flow.assets)


@router.get("/run-schedules")
def listing(u=Depends(identity)):
    result = []
    with db("cloud") as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        for r in c.execute(
            """SELECT s.*, r.state execution FROM run_schedules s
          LEFT JOIN runs r ON r.id=s.last_run WHERE s.actor=? OR ? ORDER BY s.enabled DESC,s.due""",
            (u["name"], u["admin"]),
        ):
            item = dict(r)
            flow = runbooks.Run.model_validate_json(item.pop("body"))
            if visible(c, flow, u):
                result.append(
                    dict(
                        **item,
                        flow=flow,
                        mine=r["actor"] == u["name"],
                        names=[asset(c, k)[1].name for k in flow.assets],
                    )
                )
    return result


@router.post("/run-schedules")
def add(b: Schedule, u=Depends(identity)):
    key = uuid.uuid4().hex
    with db("cloud") as c:
        c.lock()
        runbooks.validate(c, b.flow, u, ready=False)
        due = b.next_due()
        check(
            c.execute("SELECT count(*) FROM run_schedules WHERE actor=?", (u["name"],)).fetchone()[0]
            < 100,
            "每人最多 100 个计划",
            409,
        )
        flow = b.flow.model_copy(
            update={"name": b.flow.name.strip(), "kinds": [kind for _, kind in b.flow.targets()]}
        )
        body = json.dumps(flow.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        check(
            c.execute(
                """INSERT INTO run_schedules VALUES(?,?,?,?,?,1,NULL,'waiting',NULL,1) ON CONFLICT DO NOTHING""",
                (key, u["name"], body, b.minutes, due),
            ).rowcount,
            "已存在同名同内容计划，请先检查已有计划",
            409,
        )
    audit(u["name"], "schedule.create", dict(id=key, minutes=b.minutes, first=due))
    return dict(id=key, due=due)


@router.put("/run-schedules/{key}")
def reschedule(key: str, b: Reschedule, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        r = c.execute("SELECT * FROM run_schedules WHERE id=? AND actor=?", (key, u["name"])).fetchone()
        check(r, "计划不存在", 404)
        check(r["enabled"] and r["revision"] == b.revision, "计划已更新或暂停，请刷新", 409)
        runbooks.validate(c, runbooks.Run.model_validate_json(r["body"]), u, ready=False)
        due = b.next_due()
        c.execute(
            "UPDATE run_schedules SET minutes=?,due=?,revision=revision+1 WHERE id=?",
            (b.minutes, due, key),
        )
    audit(u["name"], "schedule.update", dict(id=key, minutes=b.minutes, next=due))
    return dict(due=due)


@router.post("/run-schedules/{key}")
def change(key: str, b: Change, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        r = c.execute("SELECT * FROM run_schedules WHERE id=?", (key,)).fetchone()
        check(r and (r["actor"] == u["name"] or u["admin"]), "计划不存在", 404)
        check(r["revision"] == b.revision, "计划已更新，请刷新", 409)
        if b.action == "remove":
            c.execute("DELETE FROM run_schedules WHERE id=?", (key,))
        elif b.action == "pause":
            c.execute("UPDATE run_schedules SET enabled=0,revision=revision+1 WHERE id=?", (key,))
        else:
            check(r["actor"] == u["name"], "仅创建人可恢复计划", 403)
            check(not r["enabled"], "计划已启用", 409)
            runbooks.validate(c, runbooks.Run.model_validate_json(r["body"]), u, ready=False)
            c.execute(
                "UPDATE run_schedules SET enabled=1,due=?,revision=revision+1 WHERE id=?",
                (time.time() + r["minutes"] * 60, key),
            )
    audit(u["name"], "schedule." + b.action, dict(id=key))
    return {}


def tick(c):
    now = time.time()
    due = c.execute(
        "SELECT * FROM run_schedules WHERE enabled=1 AND due<=? ORDER BY due LIMIT 10", (now,)
    ).fetchall()
    for r in due:
        period = r["minutes"] * 60
        deadline = r["due"] + (int((now - r["due"]) // period) + 1) * period
        run = None
        outcome = "submitted"
        c.execute("SAVEPOINT dispatch")
        try:
            with db("iam") as iam:
                u = principal(iam, r["actor"])
            check(u, "计划执行人不可用", 403)
            flow = runbooks.Run.model_validate_json(r["body"])
            run = runbooks.enqueue(c, flow, u, r["id"])
        except (HTTPException, ValidationError) as exc:
            c.execute("ROLLBACK TO dispatch")
            if isinstance(exc, HTTPException) and exc.status_code == 409:
                outcome = "skipped"
            else:
                outcome = "blocked"
        finally:
            c.execute("RELEASE dispatch")
        c.execute(
            """UPDATE run_schedules SET due=?,enabled=?,last=?,outcome=?,last_run=?,
          revision=revision+1 WHERE id=?""",
            (deadline, int(outcome != "blocked"), now, outcome, run, r["id"]),
        )
