"""Plan-bound, two-person change review."""

import time
import uuid
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import Field

from .common import Model, allowed, audit, check, db, identity, require
from .store import asset

router = APIRouter()


class Request(Model):
    asset: str
    plan: str
    reason: str = Field(min_length=1, max_length=500)


class Decision(Model):
    action: Literal["reject", "withdraw"]
    comment: str = Field(min_length=1, max_length=500)


def current(row, o):
    return (
        row["state"] == "planned"
        and row["plan"] == o["plan"]
        and row["updated"] == o["planned"]
        and time.time() < row["updated"] + 3600
    )


def pending(c, row):
    return c.execute(
        "SELECT * FROM change_orders WHERE asset=? AND planned=? AND plan=? AND state='pending'",
        (row["id"], row["updated"], row["plan"]),
    ).fetchone()


def approve(c, row, u, b, dual, job):
    order = pending(c, row)
    if not (dual or order or b.order):
        return
    check(order and order["id"] == b.order and current(row, order), "请通过有效的变更单审批", 409)
    check(u["name"] != order["author"], "不能审批自己的变更", 403)
    check(b.comment.strip(), "请填写审批意见")
    c.execute(
        "UPDATE change_orders SET state='approved',reviewer=?,comment=?,reviewed=?,job=? WHERE id=?",
        (u["name"], b.comment.strip(), time.time(), job, b.order),
    )


@router.post("/changes")
def create(b: Request, u=Depends(identity)):
    check(b.reason.strip(), "请填写变更原因")
    key = uuid.uuid4().hex
    with db("cloud") as c:
        c.lock()
        row, s = asset(c, b.asset)
        for op in ("view", "plan"):
            require(u, op, **s.scope())
        check(
            row["state"] == "planned"
            and b.plan
            and b.plan == row["plan"]
            and time.time() < row["updated"] + 3600,
            "计划失效，请重新生成",
            409,
        )
        actor = c.execute(
            "SELECT actor FROM jobs WHERE asset=? AND state='planned' ORDER BY created DESC,ordinal DESC LIMIT 1",
            (b.asset,),
        ).fetchone()
        check(actor and actor[0] == u["name"], "只有本次计划生成人可申请", 403)
        check(not pending(c, row), "已有待审批变更", 409)
        c.execute(
            "INSERT INTO change_orders VALUES(?,?,?,?,?,?,?,'pending','','',NULL,'')",
            (key, b.asset, b.plan, row["updated"], u["name"], b.reason.strip(), time.time()),
        )
    audit(u["name"], "change.submit", dict(id=key, asset=b.asset))
    return dict(id=key)


@router.get("/changes")
def listing(u=Depends(identity)):
    rows = []
    with db("cloud") as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        for o in c.execute(
            "SELECT o.*,j.state execution FROM change_orders o LEFT JOIN jobs j ON o.job=j.id ORDER BY o.created DESC"
        ):
            row, s = asset(c, o["asset"])
            if not allowed(u, "view", **s.scope()):
                continue
            item = dict(o)
            if item["state"] == "pending" and not current(row, o):
                item["state"] = "expired"
            rows.append(
                dict(
                    **item,
                    name=s.name,
                    project=s.project,
                    environment=s.environment,
                    product=s.product,
                    mine=o["author"] == u["name"],
                    canApprove=allowed(u, "apply", **s.scope()) and o["author"] != u["name"],
                )
            )
    return rows


@router.post("/changes/{key}")
def decide(key: str, b: Decision, u=Depends(identity)):
    check(b.comment.strip(), "请填写原因")
    with db("cloud") as c:
        c.lock()
        o = c.execute("SELECT * FROM change_orders WHERE id=?", (key,)).fetchone()
        check(o, "变更不存在", 404)
        row, s = asset(c, o["asset"])
        require(u, "view", **s.scope())
        check(o["state"] == "pending" and current(row, o), "变更状态已更新", 409)
        if b.action == "withdraw":
            check(o["author"] == u["name"], "仅申请人可撤回", 403)
        else:
            require(u, "apply", **s.scope())
            check(o["author"] != u["name"], "不能审批自己的变更", 403)
        c.execute(
            "UPDATE change_orders SET state=?,reviewer=?,comment=?,reviewed=? WHERE id=?",
            (b.action, u["name"], b.comment.strip(), time.time(), key),
        )
        c.execute(
            "UPDATE assets SET state=CASE WHEN facts!='{}' THEN 'managed' ELSE 'cancelled' END,plan=NULL WHERE id=?",
            (o["asset"],),
        )
    audit(u["name"], "change." + b.action, dict(id=key))
    return {}
