"""Approved guest-only installs for existing, verified hosts. Never edit their TF specs."""

import json
import time
import uuid

from fastapi import APIRouter, Depends
from pydantic import Field

from . import connections
from .common import Model, audit, check, db, identity, require
from .middleware import APPS, App, bootstrap
from .store import asset, linked_subnets

router = APIRouter()


class Install(Model):
    agent: str = Field(pattern="^[a-f0-9]{32}$")
    agent_pool: bool = False
    apps: list[App] = Field(min_length=1, max_length=5)


def network(c, row, s):
    if not s.connection or not s.product.endswith(".server"):
        return ""
    facts = json.loads(row["facts"])
    if not facts.get("private_ip") or not facts.get("id") or row["external"] != facts["id"]:
        return ""
    if s.product == "gcp.server":
        network_id = facts.get("network", "")
        project = connections.lookup(c, s.connection)["gcp"]
        return (
            network_id.split("/")[-1]
            if project and ("/projects/" + project + "/global/networks/") in "/" + network_id
            else ""
        )
    if facts.get("vpc_id"):
        return facts["vpc_id"]
    subnet = facts.get("subnet_id") or facts.get("vswitch_id")
    if not subnet:
        return ""
    kind = s.product.split(".")[0] + ".network_subnet"
    parent = linked_subnets(c, kind, s.region).get(subnet)
    if parent and json.loads(parent["spec"]).get("connection") == s.connection:
        return json.loads(parent["facts"]).get("id", "")
    for child in c.execute(
        "SELECT facts,spec FROM assets WHERE product=? AND region=? AND external=?",
        (kind, s.region, subnet),
    ):
        if json.loads(child["spec"]).get("connection") == s.connection:
            return json.loads(child["facts"]).get("vpc_id", "")
    return ""


def installed(c, key):
    row = c.execute("SELECT * FROM host_installed WHERE asset=?", (key,)).fetchone()
    if row:
        return dict(body=json.loads(row["body"]), target=json.loads(row["target"]))


def record(c, key):
    c.execute(
        """INSERT INTO host_installed SELECT asset,body,target FROM host_requests WHERE asset=? AND approved=1 ON CONFLICT (asset) DO UPDATE SET body=excluded.body,target=excluded.target""",
        (key,),
    )


def request(c, key):
    r = c.execute("SELECT * FROM host_requests WHERE asset=?", (key,)).fetchone()
    if r:
        return {**dict(r), "body": json.loads(r["body"]), "target": json.loads(r["target"])}


def target(c, row, s):
    facts = json.loads(row["facts"])
    vpc = network(c, row, s)
    check(vpc, "请同步主机及所属子网状态，确认 VPC 后再安装", 409)
    return dict(vpc=vpc, address=facts["private_ip"], instance=facts["id"])


def resolve(c, row, s, pending=False):
    r = request(c, row["id"])
    if not r:
        return s
    check(
        (pending or r["approved"]) and target(c, row, s) == r["target"],
        "部署目标已变化，请核对主机状态",
        409,
    )
    b = Install(**r["body"])
    return s.model_copy(
        update=dict(
            agent=b.agent,
            agent_pool=b.agent_pool,
            agent_vpc=r["target"]["vpc"],
            apps=b.apps,
            security=None,
        )
    )


@router.post("/assets/{key}/middleware/propose")
def propose(key: str, b: Install, u=Depends(identity)):
    from .agents import route

    with db("cloud") as c:
        c.lock()
        row, s = asset(c, key)
        from .monitor import idle

        idle(c, key)
        for action in ("view", "plan", "deploy"):
            require(u, action, **s.scope())
        check(
            not s.apps and row["state"] == "managed" and s.connection and s.product.endswith(".server"),
            "仅支持已纳管且尚未配置组件的主机",
            409,
        )
        connections.connection_for(s)
        previous = request(c, key)
        active = installed(c, key)
        if active:
            old = Install(**active["body"])
            check(active["target"] == target(c, row, s), "当前主机与上次成功部署目标不同", 409)
            check(
                len(old.apps) == len(b.apps) == 1
                and old.apps[0].name == "Nginx"
                and old.apps[0].model_copy(update={"version": b.apps[0].version}) == b.apps[0]
                and old.apps[0].version != b.apps[0].version,
                "仅支持单独部署的 Nginx 切换版本，其他参数需保持一致",
                409,
            )
            check(
                c.execute(
                    "SELECT 1 FROM deployments WHERE asset=? AND state='healthy'", (key,)
                ).fetchone(),
                "请先核对上次执行状态",
                409,
            )
        else:
            check(not previous or not previous["approved"], "已提交安装，不能覆盖", 409)
        check(all(a.name in APPS and a.port != 22 for a in b.apps), "组件或端口不支持")
        bootstrap(b.apps)
        t = target(c, row, s)
        uid = uuid.uuid4().hex
        c.execute(
            "INSERT INTO host_requests VALUES(?,?,?,?,?,0,?) ON CONFLICT (asset) DO UPDATE SET id=excluded.id,body=excluded.body,actor=excluded.actor,created=excluded.created,approved=excluded.approved,target=excluded.target",
            (key, uid, b.model_dump_json(), u["name"], time.time(), json.dumps(t)),
        )
        route(c, resolve(c, row, s, True), u)
    audit(u["name"], "middleware.propose", dict(asset=key, id=uid))
    return {"id": uid}


@router.post("/assets/{key}/middleware/approve/{uid}")
def approve(key: str, uid: str, u=Depends(identity)):
    from .agents import enqueue, route

    with db("cloud") as c:
        c.lock()
        row, s = asset(c, key)
        from .monitor import idle

        idle(c, key)
        require(u, "view", **s.scope())
        require(u, "apply", **s.scope())
        r = request(c, key)
        check(
            r
            and not r["approved"]
            and r["id"] == uid
            and r["created"] > time.time() - 3600
            and row["state"] == "managed",
            "申请已变更、已提交或已过期",
            409,
        )
        conn = connections.connection_for(s)
        check(conn and (not conn["dual"] or u["name"] != r["actor"]), "需要另一位授权人复核", 403)
        task = resolve(c, row, s, True)
        route(c, task, u)
        c.execute("UPDATE host_requests SET approved=1 WHERE asset=?", (key,))
        c.execute("DELETE FROM deployments WHERE asset=? AND state='healthy'", (key,))
        enqueue(c, key, task, u["name"])
    audit(u["name"], "middleware.approve", dict(asset=key, id=uid))
    return {}
