"""Project/environment IPv4 accounting, including reservations and registered assets."""

import ipaddress
import json
import time

from .common import check, require
from .firewall import PRIVATE

Net = ipaddress.IPv4Network


def scope(pool):
    return dict(
        project=pool["project"],
        environment=pool["environment"],
        category="network",
        resource=pool["name"],
        connection="local",
    )


def blocks(spec):
    f = spec.get("foundation") or {}
    if spec["product"] == "gcp.network":
        values = [s["cidr"] for s in f.get("subnets", [])] + [f.get("services_cidr")]
    else:
        values = [spec["params"].get("cidr_block") or spec["params"].get("ip_cidr_range")]
    for value in values:
        if value:
            try:
                yield Net(value.strip())
            except ValueError:
                continue


def registered(c, project, environment, exclude=""):
    parent = (
        c.execute(
            "SELECT external,spec FROM assets WHERE id=? AND product IN ('aws.network','ali.network') AND external!=''",
            (exclude,),
        ).fetchone()
        if exclude
        else None
    )
    owner = json.loads(parent["spec"]) if parent else None
    for r in c.execute(
        """SELECT spec FROM assets WHERE project=? AND environment=? AND id!=?
        AND product IN ('aws.network','ali.network','gcp.network','aws.network_subnet','ali.network_subnet','gcp.network_subnet')""",
        (project, environment, exclude),
    ):
        spec = json.loads(r["spec"])
        # An independently registered subnet of this same VPC is part of its range.
        if (
            owner
            and spec["product"] == owner["product"] + "_subnet"
            and spec["region"] == owner["region"]
            and spec.get("connection", "") == owner.get("connection", "")
            and spec["params"].get("vpc_id") == parent["external"]
        ):
            continue
        yield from blocks(spec)


def leases(c, project, environment):
    return c.execute(
        """SELECT l.*,p.project,p.environment,p.name FROM ip_leases l JOIN ip_pools p ON p.id=l.pool
            WHERE p.project=? AND p.environment=? AND (l.asset IS NOT NULL OR l.expires>?)""",
        (project, environment, time.time()),
    ).fetchall()


def free_ranges(pool, used):
    spans = sorted(ipaddress.collapse_addresses(x for x in used if x.overlaps(pool)))
    start = pool.network_address
    for n in spans:
        if n.network_address > start:
            yield from ipaddress.summarize_address_range(start, n.network_address - 1)
        if n.broadcast_address >= pool.broadcast_address:
            return
        start = n.broadcast_address + 1
    if start <= pool.broadcast_address:
        yield from ipaddress.summarize_address_range(start, pool.broadcast_address)


def first_fit(pools, used, prefix):
    for pool in pools:
        for block in free_ranges(pool, used):
            if block.prefixlen <= prefix:
                return Net((block.network_address, prefix))


def matching_key(c, s):
    row = c.execute(
        "SELECT id FROM assets WHERE project=? AND environment=? AND product=? AND name=? AND region=?",
        (s.project, s.environment, s.product, s.name, s.region),
    ).fetchone()
    return row["id"] if row else ""


def inspect(c, s, key=""):
    key = key or matching_key(c, s)
    existing = list(registered(c, s.project, s.environment, key))
    existing.extend(
        Net(r["cidr"])
        for r in leases(c, s.project, s.environment)
        if r["id"] != s.foundation.reservation
    )
    requested = list(blocks(s.model_dump()))
    result = []
    for n in requested:
        conflict = any(n.overlaps(b) for b in existing)
        suggestion = first_fit(PRIVATE, existing + requested, n.prefixlen) if conflict else None
        if suggestion:
            existing.append(suggestion)
        result.append(
            dict(
                cidr=str(n),
                addresses=n.num_addresses,
                conflict=conflict,
                suggestion=str(suggestion or ""),
            )
        )
    return result


def enforce_ranges(c, s, op, key="", user=None, bind=False):
    if op not in ("plan", "apply") or s.scope()["category"] != "network":
        return
    selection = s.foundation.reservation if s.foundation else ""
    ranges = list(blocks(s.model_dump()))
    chosen = None
    for r in leases(c, s.project, s.environment):
        n = Net(r["cidr"])
        if r["id"] == selection:
            if r["asset"]:
                check(r["asset"] == key, "该预留已绑定网络", 409)
            else:
                check(user and op == "plan", "预留未绑定", 409)
                require(user, "ipam", **scope(r))
            if not r["asset"]:
                check(
                    not any(n.overlaps(x) for x in registered(c, s.project, s.environment, key)),
                    "预留范围已出现登记冲突",
                    409,
                )
            check(
                ranges
                and (
                    all(x.subnet_of(n) for x in ranges) if s.product == "gcp.network" else ranges == [n]
                ),
                "网络范围与预留不匹配",
                409,
            )
            chosen = r
        elif s.product.endswith(".network_subnet") and r["asset"]:
            # A bound network may subsequently receive standalone children.
            if not any(x.overlaps(n) for x in ranges):
                continue
            parent = c.execute(
                "SELECT product,external,spec FROM assets WHERE id=?", (r["asset"],)
            ).fetchone()
            spec = json.loads(parent["spec"])
            ref = s.params.get("vpc_id") or s.params.get("network")
            valid = {parent["external"]}
            if parent["product"] == "gcp.network":
                valid.add(spec["name"])
            check(
                parent["product"] + "_subnet" == s.product
                and spec.get("connection", "") == s.connection
                and (s.product == "gcp.network_subnet" or s.region == spec["region"])
                and ref
                and ref in valid
                and all(x.subnet_of(n) for x in ranges),
                "网段已由其他网络占用",
                409,
            )
        else:
            check(
                not any(x.overlaps(n) for x in ranges), "网段已预留，请选择对应预留或改用其他地址", 409
            )
    check(not selection or chosen, "预留不可用、已过期或不属于此项目环境", 409)
    if s.foundation and s.foundation.strict_ipam:
        check(
            not any(x["conflict"] for x in inspect(c, s, key)),
            "IPAM 检测到同项目环境内网段重叠，请核对方案",
            409,
        )
    if chosen and bind:
        check(not chosen["asset"] and key, "预留已使用", 409)
        c.execute("UPDATE ip_leases SET asset=?,expires=NULL WHERE id=?", (key, selection))
