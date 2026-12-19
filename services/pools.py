"""Read and maintain cross-cloud IPv4 pools."""

import time
import uuid

from fastapi import APIRouter, Depends
from pydantic import Field

from .common import Model, allowed, audit, check, db, identity, require
from .foundation import network
from .ipam import Net, first_fit, free_ranges, leases, registered, scope

router = APIRouter()


class Pool(Model):
    project: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    environment: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    cidr: str


class Request(Model):
    label: str = Field(min_length=1, max_length=80)
    prefix: int = Field(default=16, ge=16, le=26)
    cidr: str = ""
    hours: int = Field(default=24, ge=1, le=8760)


def writable(c, key, u):
    p = c.execute("SELECT * FROM ip_pools WHERE id=?", (key,)).fetchone()
    check(p, "地址池不存在", 404)
    require(u, "ipam", **scope(p))
    return p


def occupied(c, p):
    args = p["project"], p["environment"]
    return list(registered(c, *args)) + [Net(r["cidr"]) for r in leases(c, *args)]


@router.get("/pools")
def listing(u=Depends(identity)):
    with db("cloud") as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        items = []
        cache = {}
        for p in c.execute("SELECT * FROM ip_pools ORDER BY project,environment,name"):
            edit = allowed(u, "ipam", **scope(p))
            if not edit and not allowed(u, "ipam_view", **scope(p)):
                continue
            args = p["project"], p["environment"]
            if args not in cache:
                rows = leases(c, *args)
                cache[args] = rows, list(registered(c, *args)) + [Net(r["cidr"]) for r in rows]
            rows, used = cache[args]
            pool = Net(p["cidr"])
            free = list(free_ranges(pool, used))
            entries = []
            for r in rows:
                if r["pool"] != p["id"]:
                    continue
                entry = {k: r[k] for k in ("id", "label", "actor", "cidr", "expires")}
                entry.update(bound=bool(r["asset"]), asset=None)
                if r["asset"]:
                    from .store import asset

                    _, s = asset(c, r["asset"])
                    if allowed(u, "view", **s.scope()):
                        entry["asset"] = r["asset"]
                entries.append(entry)
            items.append(
                dict(
                    **p,
                    edit=edit,
                    total=pool.num_addresses,
                    free=sum(x.num_addresses for x in free),
                    largest=str(max(free, key=lambda x: x.num_addresses)) if free else "",
                    leases=entries,
                )
            )
        return items


@router.post("/pools")
def create(b: Pool, u=Depends(identity)):
    require(u, "ipam", **scope(b.model_dump()))
    n = network(b.cidr)
    check(n.prefixlen <= 26, "地址池至少需要 /26 的空间")
    key = uuid.uuid4().hex
    with db("cloud") as c:
        c.lock()
        for p in c.execute(
            "SELECT name,cidr FROM ip_pools WHERE project=? AND environment=?",
            (b.project, b.environment),
        ):
            check(
                p["name"] != b.name and not Net(p["cidr"]).overlaps(n),
                "同一项目环境的地址池重名或网段重叠",
                409,
            )
        c.execute(
            "INSERT INTO ip_pools VALUES(?,?,?,?,?)", (key, b.project, b.environment, b.name, str(n))
        )
    audit(u["name"], "ipam.create", dict(pool=key, **b.model_dump()))
    return {"id": key}


@router.post("/pools/{key}/reserve")
def reserve(key: str, b: Request, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        p = writable(c, key, u)
        pool = Net(p["cidr"])
        used = occupied(c, p)
        check(b.label.strip() and b.label.isprintable(), "请填写预留用途")
        if b.cidr:
            n = network(b.cidr)
            check(16 <= n.prefixlen <= 26 and n.subnet_of(pool), "指定网段必须在池内且前缀为 /16 到 /26")
            check(not any(n.overlaps(x) for x in used), "指定网段已占用", 409)
        else:
            n = first_fit([pool], used, b.prefix)
            check(n, "没有符合前缀的连续空闲网段", 409)
        rid = uuid.uuid4().hex
        now = time.time()
        c.execute("DELETE FROM ip_leases WHERE expires<=? AND asset IS NULL", (now,))
        c.execute(
            "INSERT INTO ip_leases VALUES(?,?,?,?,?,?,NULL)",
            (rid, key, str(n), b.label, u["name"], now + b.hours * 3600),
        )
    audit(u["name"], "ipam.reserve", dict(pool=key, id=rid, cidr=str(n), hours=b.hours))
    return {"id": rid, "cidr": str(n)}


@router.delete("/pools/{key}/leases/{rid}")
def release(key: str, rid: str, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        writable(c, key, u)
        check(
            c.execute(
                "DELETE FROM ip_leases WHERE pool=? AND id=? AND asset IS NULL AND expires>?",
                (key, rid, time.time()),
            ).rowcount,
            "预留已绑定或已失效",
            409,
        )
    audit(u["name"], "ipam.release", dict(pool=key, id=rid))
    return {}


@router.delete("/pools/{key}")
def delete(key: str, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        p = writable(c, key, u)
        check(
            not any(Net(p["cidr"]).overlaps(x) for x in occupied(c, p)),
            "仍有预留或登记的网段，无法删除",
            409,
        )
        c.execute("DELETE FROM ip_leases WHERE pool=?", (key,))
        c.execute("DELETE FROM ip_pools WHERE id=?", (key,))
    audit(u["name"], "ipam.delete", dict(pool=key))
    return {}


class Extension(Model):
    hours: int = Field(ge=1, le=8760)


@router.post("/pools/{key}/leases/{rid}/extend")
def extend(key: str, rid: str, b: Extension, u=Depends(identity)):
    with db("cloud") as c:
        c.lock()
        writable(c, key, u)
        now = time.time()
        row = c.execute(
            "SELECT expires FROM ip_leases WHERE id=? AND pool=? AND asset IS NULL AND expires>?",
            (rid, key, now),
        ).fetchone()
        check(row, "预留已绑定或已失效", 409)
        expires = row["expires"] + 3600 * b.hours
        check(expires - now <= 8760 * 3600, "续期后剩余时间不能超过 8760 小时")
        c.execute("UPDATE ip_leases SET expires=? WHERE id=?", (expires, rid))
    audit(u["name"], "ipam.extend", dict(pool=key, id=rid, expires=expires))
    return {"expires": expires}


@router.get("/pools/{key}/usage")
def usage(key: str, u=Depends(identity)):
    from .catalog import Spec
    from .ipam import blocks

    with db("cloud") as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        p = c.execute("SELECT * FROM ip_pools WHERE id=?", (key,)).fetchone()
        check(p, "地址池不存在", 404)
        if not allowed(u, "ipam", **scope(p)):
            require(u, "ipam_view", **scope(p))
        pool = Net(p["cidr"])
        rows = []
        for r in c.execute(
            """SELECT id,spec,state FROM assets WHERE project=? AND environment=?
        AND product IN ('aws.network','ali.network','gcp.network','aws.network_subnet','ali.network_subnet','gcp.network_subnet')
        ORDER BY updated DESC""",
            (p["project"], p["environment"]),
        ):
            s = Spec.model_validate_json(r["spec"])
            if not allowed(u, "view", **s.scope()):
                continue
            addresses = [str(n) for n in blocks(s.model_dump()) if pool.overlaps(n)]
            if addresses:
                rows.append(
                    dict(
                        id=r["id"],
                        name=s.name,
                        product=s.product,
                        region=s.region,
                        state=r["state"],
                        addresses=addresses,
                    )
                )
        return rows
