"""Project collections are navigation metadata. They never grant asset access."""

import json
import time
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import Field

from . import agents, monitor
from .catalog import Spec
from .common import Model, allowed, audit, check, db, identity

router = APIRouter()


class Group(Model):
    name: str = Field(min_length=1, max_length=48)
    projects: list[Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]] = Field(
        min_length=1, max_length=200
    )
    revision: int = Field(default=0, ge=0)


def save(group, user, key=None):
    check(user["admin"], "仅管理员可修改分组", 403)
    name = group.name.strip()
    check(name and name != "未分组" and name.isprintable(), "请填写有效分组名称")
    members = sorted(set(group.projects))
    creating = key is None
    key = key or uuid.uuid4().hex
    with db("cloud") as c:
        c.lock()
        check(
            not c.execute(
                "SELECT 1 FROM project_groups WHERE lower(name)=lower(?) AND id!=?", (name, key)
            ).fetchone(),
            "分组名称已存在",
            409,
        )
        if creating:
            c.execute("INSERT INTO project_groups VALUES(?,?,?,1)", (key, name, json.dumps(members)))
        else:
            check(
                c.execute(
                    "UPDATE project_groups SET name=?,members=?,revision=revision+1 WHERE id=? AND revision=?",
                    (name, json.dumps(members), key, group.revision),
                ).rowcount,
                "分组已变更，请刷新后重试",
                409,
            )
    audit(
        user["name"],
        "group.create" if creating else "group.edit",
        dict(id=key, name=name, projects=members),
    )
    return dict(id=key)


@router.post("/project-groups")
def create(b: Group, u=Depends(identity)):
    return save(b, u)


@router.put("/project-groups/{key}")
def update(key: str, b: Group, u=Depends(identity)):
    return save(b, u, key)


@router.delete("/project-groups/{key}")
def remove(key: str, revision: int, u=Depends(identity)):
    check(u["admin"], "仅管理员可修改分组", 403)
    with db("cloud") as c:
        check(
            c.execute("DELETE FROM project_groups WHERE id=? AND revision=?", (key, revision)).rowcount,
            "分组已变更，请刷新后重试",
            409,
        )
    audit(u["name"], "group.delete", key)
    return {}


class Filters(Model):
    group: str = Field(default="", pattern=r"^(?:[a-f0-9]{32}|none)?$")
    project: str = Field(default="", pattern=r"^[a-zA-Z0-9_-]{0,64}$")
    environment: str = Field(default="", pattern=r"^[a-zA-Z0-9_-]{0,32}$")
    cloud: Literal["", "aws", "ali", "gcp"] = ""
    period: Literal["", "7d"] = ""


class View(Model):
    name: str = Field(min_length=1, max_length=48)
    filters: Filters
    pinned: bool = False
    revision: int = Field(default=0, ge=0)


def save_view(b, u, key=None):
    owner = u["name"]
    name = b.name.strip()
    check(name and name.isprintable(), "请填写有效的视图名称")
    creating = key is None
    key = key or uuid.uuid4().hex
    with db("cloud") as c:
        c.lock()
        if not creating:
            check(
                c.execute(
                    "SELECT 1 FROM dashboard_views WHERE owner=? AND id=? AND revision=?",
                    (owner, key, b.revision),
                ).fetchone(),
                "视图不存在或已更新，请刷新",
                409,
            )
        check(
            not c.execute(
                "SELECT 1 FROM dashboard_views WHERE owner=? AND lower(name)=lower(?) AND id!=?",
                (owner, name, key),
            ).fetchone(),
            "已有同名视图",
            409,
        )
        if b.pinned:
            c.execute(
                "UPDATE dashboard_views SET pinned=0,revision=revision+1 WHERE owner=? AND pinned=1 AND id!=?",
                (owner, key),
            )
        if creating:
            c.execute(
                "INSERT INTO dashboard_views VALUES(?,?,?,?,?,1)",
                (key, owner, name, b.filters.model_dump_json(), int(b.pinned)),
            )
        else:
            c.execute(
                "UPDATE dashboard_views SET name=?,filters=?,pinned=?,revision=revision+1 WHERE owner=? AND id=?",
                (name, b.filters.model_dump_json(), int(b.pinned), owner, key),
            )
    return dict(id=key)


@router.post("/dashboard/views")
def new_view(b: View, u=Depends(identity)):
    return save_view(b, u)


@router.put("/dashboard/views/{key}")
def update_view(key: str, b: View, u=Depends(identity)):
    return save_view(b, u, key)


@router.delete("/dashboard/views/{key}")
def delete_view(key: str, revision: int, u=Depends(identity)):
    with db("cloud") as c:
        check(
            c.execute(
                "DELETE FROM dashboard_views WHERE owner=? AND id=? AND revision=?",
                (u["name"], key, revision),
            ).rowcount,
            "视图不存在或已更新，请刷新",
            409,
        )
    return {}


@router.get("/dashboard")
def dashboard(u=Depends(identity)):
    now = time.time()
    items = {}
    groups = []
    projects = set()
    with db("operations") as ops:
        for machine in ops.execute(
            "SELECT project,environment,cloud,connection,name AS resource FROM machines"
        ):
            if allowed(u, "view", category="server", **dict(machine)):
                projects.add(machine["project"])
    with db("cloud") as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        probes = {}
        for probe in c.execute(
            "SELECT asset,kind,state,updated,(result::json->>'last') AS last FROM probes"
        ):
            last = probe["last"]
            if (
                probe["kind"] == "health"
                and probe["state"] in ("queued", "running")
                and probe["updated"] < now - 180
            ):
                last = "failed"
            if last in ("alert", "failed"):
                probes.setdefault(probe["asset"], []).append(
                    ("漂移检测" if probe["kind"] == "drift" else "组件健康")
                    + ("失败" if last == "failed" else "异常")
                )
        for r in c.execute("""SELECT a.*,d.state AS deployment FROM assets a
                LEFT JOIN deployments d ON a.id=d.asset ORDER BY a.updated DESC"""):
            s = Spec.model_validate_json(r["spec"])
            scope = s.scope()
            if not allowed(u, "view", **scope):
                continue
            key = r["id"]
            projects.add(s.project)
            deployment = r["deployment"]
            if deployment in ("reserved", "running", "queued"):
                deployment = agents.status(c, key)["state"]
            issues = monitor.task_issues(r["state"], deployment) + probes.get(key, [])
            items[key] = dict(
                id=key,
                name=s.name,
                project=s.project,
                environment=s.environment,
                cloud=scope["cloud"],
                category=scope["category"],
                state=r["state"],
                product=s.product,
                managed=r["facts"] != "{}",
                updated=r["updated"],
                issues=issues,
                sample=None,
                components=[],
                jobs=[],
                week=[],
            )
        for row in c.execute(
            """SELECT t.asset,t.at,t.component,t.cpu,t.memory FROM telemetry t
              JOIN (SELECT asset,component,MAX(at) AS stamp FROM telemetry WHERE at>? AND at<=? GROUP BY asset,component) latest
              ON t.asset=latest.asset AND t.component=latest.component AND t.at=latest.stamp ORDER BY t.component""",
            (now - 86400, now + 120),
        ):
            if row[0] in items:
                items[row[0]]["sample"] = max(items[row[0]]["sample"] or 0, row[1])
                items[row[0]]["components"].append(
                    dict(name=row[2], cpu=row[3], memory=row[4], at=row[1])
                )
        for r in c.execute(
            """SELECT asset,floor((?-created)/3600)::integer,count(*),
                    count(*) FILTER (WHERE state='failed') FROM jobs WHERE created>? AND created<=? GROUP BY 1,2 ORDER BY 1,2""",
            (now, now - 7 * 86400, now),
        ):
            if r[0] in items:
                item = items[r[0]]
                if r[1] < 24:
                    item["jobs"].append(list(r)[1:])
                day = r[1] // 24
                if not item["week"] or item["week"][-1][0] != day:
                    item["week"].append([day, 0, 0])
                item["week"][-1][1] += r[2]
                item["week"][-1][2] += r[3]
        if u["admin"]:
            projects.update(r[0] for r in c.execute("SELECT DISTINCT project FROM connections"))
        for g in c.execute("SELECT * FROM project_groups ORDER BY name"):
            members = json.loads(g["members"])
            if u["admin"]:
                projects.update(members)
            visible = [m for m in members if m in projects]
            if visible:
                groups.append(dict(id=g["id"], name=g["name"], projects=visible, revision=g["revision"]))
        views = [
            dict(
                id=r["id"],
                name=r["name"],
                filters=json.loads(r["filters"]),
                pinned=bool(r["pinned"]),
                revision=r["revision"],
            )
            for r in c.execute(
                "SELECT * FROM dashboard_views WHERE owner=? ORDER BY pinned DESC,name", (u["name"],)
            )
        ]
    return dict(
        at=now, items=list(items.values()), projects=sorted(projects), groups=groups, views=views
    )
