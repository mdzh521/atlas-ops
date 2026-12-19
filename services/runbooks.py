"""Serial cloud and private-worker checks using the existing authorized probe queue."""

import json
import time
import uuid
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import Field

from .common import Model, allowed, audit, check, db, identity, require
from .store import asset

router = APIRouter()


class Run(Model):
    name: str = Field(min_length=1, max_length=64)
    assets: list[str] = Field(min_length=1, max_length=30)
    routes: dict[int, int] = Field(default_factory=dict)

    kinds: list[Literal["drift", "health"]] = Field(default_factory=list, max_length=30)

    def targets(self):
        return list(zip(self.assets, self.kinds or ["drift"] * len(self.assets), strict=True))

    def validate_graph(self):
        check(not self.kinds or len(self.kinds) == len(self.assets), "检查类型与步骤数量不一致")
        check(
            self.name.strip() and len(set(self.targets())) == len(self.assets),
            "请填写名称且同一资源的同类检查不能重复",
        )
        check(
            all(0 <= src < dest < len(self.assets) for src, dest in self.routes.items()),
            "异常分支只能指向后续步骤",
        )


@router.get("/run-templates")
def templates(u=Depends(identity)):
    result = []
    with db("cloud") as c:
        for r in c.execute(
            "SELECT * FROM run_templates WHERE actor=? ORDER BY created DESC", (u["name"],)
        ):
            data = json.loads(r["body"])
            if all(allowed(u, "view", **asset(c, k)[1].scope()) for k in data["assets"]):
                result.append(dict(id=r["id"], **data))
    return result


@router.post("/run-templates")
def save_template(b: Run, u=Depends(identity)):
    b.validate_graph()
    key = uuid.uuid4().hex
    with db("cloud") as c:
        c.lock()
        check(
            c.execute("SELECT count(*) FROM run_templates WHERE actor=?", (u["name"],)).fetchone()[0]
            < 100,
            "个人模板已达 100 个",
            409,
        )
        for k in b.assets:
            _, s = asset(c, k)
            for op in ("view", "monitor"):
                require(u, op, **s.scope())
        c.execute(
            "INSERT INTO run_templates VALUES(?,?,?,?)",
            (key, u["name"], b.model_dump_json(), time.time()),
        )
    return dict(id=key)


@router.delete("/run-templates/{key}")
def delete_template(key: str, u=Depends(identity)):
    with db("cloud") as c:
        check(
            c.execute("DELETE FROM run_templates WHERE id=? AND actor=?", (key, u["name"])).rowcount,
            "模板不存在",
            404,
        )
    return {}


def active(c, key, kind):
    return c.execute(
        """SELECT run FROM run_steps WHERE asset=? AND kind=? AND state IN ('waiting','checking')""",
        (key, kind),
    ).fetchone()


def checking(c, key, kind):
    return c.execute(
        """SELECT r.id,r.actor,r.state,s.pos FROM runs r JOIN run_steps s ON r.id=s.run
      WHERE s.asset=? AND s.kind=? AND s.state='checking'""",
        (key, kind),
    ).fetchone()


def accessible(c, key, u):
    return all(
        allowed(u, "view", **asset(c, r[0])[1].scope())
        for r in c.execute("SELECT asset FROM run_steps WHERE run=?", (key,))
    )


@router.get("/runs")
def listing(before: str = "", limit: int = 100, u=Depends(identity)):
    check(1 <= limit <= 200, "每次最多读取 200 条执行记录")
    result = []
    with db("cloud") as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cursor = 2**63 - 1
        if before:
            entry = c.execute("SELECT ordinal FROM runs WHERE id=?", (before,)).fetchone()
            check(entry and accessible(c, before, u), "历史记录不可用", 404)
            cursor = entry[0]
        for run in c.execute(
            "SELECT r.*,src.schedule FROM runs r LEFT JOIN run_sources src ON r.id=src.run WHERE r.ordinal<? ORDER BY r.ordinal DESC",
            (cursor,),
        ):
            if not accessible(c, run["id"], u):
                continue
            steps = [
                dict(**s, name=asset(c, s["asset"])[1].name)
                for s in c.execute(
                    "SELECT s.*,r.dest FROM run_steps s LEFT JOIN run_routes r USING(run,pos) WHERE run=? ORDER BY pos",
                    (run["id"],),
                )
            ]
            result.append(dict(**run, steps=steps, canStop=u["admin"] or u["name"] == run["actor"]))
            if len(result) >= limit:
                break
    return result


def validate(c, b, u, ready=True):
    from .monitor import eligible

    b.validate_graph()
    for k, kind in b.targets():
        row, s = asset(c, k)
        for op in ("view", "monitor"):
            require(u, op, **s.scope())
        check(s.connection or u["admin"], "默认身份仅限管理员", 403)
        check(kind in eligible(c, row, s)[0], "目标不支持该检查或当前状态不可用", 409)
        if ready:
            check(not active(c, k, kind) and not busy(c, k, kind), "已有编排或巡检任务正在执行", 409)


def busy(c, k, kind):
    return c.execute(
        "SELECT 1 FROM probes WHERE asset=? AND kind=? AND state IN ('queued','running')", (k, kind)
    ).fetchone()


def enqueue(c, b, u, schedule=None):
    validate(c, b, u)
    key = uuid.uuid4().hex
    c.execute(
        "INSERT INTO runs VALUES(?,?,?,?,'running')", (key, b.name.strip(), u["name"], time.time())
    )
    if schedule:
        c.execute("INSERT INTO run_sources VALUES(?,?)", (key, schedule))
    c.executemany(
        "INSERT INTO run_steps(run,pos,asset,state,result,kind) VALUES(?,?,?,'waiting','',?)",
        [(key, pos, k, kind) for pos, (k, kind) in enumerate(b.targets())],
    )
    c.executemany(
        "INSERT INTO run_routes VALUES(?,?,?)", [(key, src, dest) for src, dest in b.routes.items()]
    )
    advance(c, key, u["name"])
    return key


@router.post("/runs")
def submit(b: Run, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        key = enqueue(c, b, u)
    audit(u["name"], "run.start", dict(id=key, assets=b.assets))
    return dict(id=key)


def advance(c, key, actor):
    step = c.execute(
        "SELECT asset,kind,pos FROM run_steps WHERE run=? AND state='waiting' ORDER BY pos LIMIT 1",
        (key,),
    ).fetchone()
    if not step:
        c.execute(
            "UPDATE runs SET state=CASE WHEN EXISTS(SELECT 1 FROM run_steps WHERE run=? AND state='alert') THEN 'alert' ELSE 'ok' END WHERE id=?",
            (key, key),
        )
        return
    asset_id, kind, pos = step
    c.execute("UPDATE run_steps SET state='checking' WHERE run=? AND pos=?", (key, pos))
    if busy(c, asset_id, kind):
        finished(c, asset_id, kind, "failed", ["单项巡检正在执行，未覆盖现有任务"])
        return
    # A workflow borrows a free probe slot. Preserve its owner and deadline.
    c.execute(
        """INSERT INTO probes VALUES(?,?,?,0,NULL,'queued',?,'{}',NULL,NULL)
    ON CONFLICT(asset,kind) DO UPDATE SET actor=CASE WHEN probes.minutes>0 THEN probes.actor ELSE excluded.actor END,
    state='queued',updated=excluded.updated,lease=NULL,agent=NULL""",
        (asset_id, kind, actor, time.time()),
    )


def finished(c, k, kind, state, result):
    row = checking(c, k, kind)
    if not row:
        return
    key = row["id"]
    c.execute(
        "UPDATE run_steps SET state=?,result=? WHERE run=? AND pos=?",
        (state, json.dumps(result, ensure_ascii=False), key, row["pos"]),
    )
    if row["state"] != "stopping" and state == "alert":
        route = c.execute(
            "SELECT dest FROM run_routes WHERE run=? AND pos=?", (key, row["pos"])
        ).fetchone()
        if route:
            c.execute(
                "UPDATE run_steps SET state='skipped' WHERE run=? AND state='waiting' AND pos<?",
                (key, route[0]),
            )
            advance(c, key, row["actor"])
            return
    if row["state"] == "stopping" or state != "ok":
        c.execute("UPDATE run_steps SET state='skipped' WHERE run=? AND state='waiting'", (key,))
        c.execute(
            "UPDATE runs SET state=? WHERE id=?",
            ("stopped" if row["state"] == "stopping" else state, key),
        )
    else:
        advance(c, key, row["actor"])


@router.post("/runs/{key}/stop")
def stop(key: str, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        row = c.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()
        check(row and accessible(c, key, u), "编排不存在", 404)
        check(u["admin"] or row["actor"] == u["name"], "无权停止", 403)
        check(row["state"] == "running", "状态已更新", 409)
        k, kind = c.execute(
            "SELECT asset,kind FROM run_steps WHERE run=? AND state='checking'", (key,)
        ).fetchone()
        c.execute("UPDATE runs SET state='stopping' WHERE id=?", (key,))
        if c.execute(
            """UPDATE probes SET state=CASE WHEN minutes>0 THEN coalesce((result::json->>'last'),'paused') ELSE 'paused' END
           WHERE asset=? AND kind=? AND state='queued'""",
            (k, kind),
        ).rowcount:
            finished(c, k, kind, "skipped", [])
    audit(u["name"], "run.stop", dict(id=key))
    return {}
