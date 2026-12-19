"""Optional static routes, peering requests and subnet ACLs for a new VPC."""

import ipaddress
import re
from typing import Literal

from pydantic import Field

from .common import Model, check


class Route(Model):
    subnet: str = ""
    destination: str
    target: Literal["peer", "transit", "instance", "ip"]
    next_hop: str
    priority: int = Field(default=1000, ge=0, le=65535)


class Rule(Model):
    number: int = Field(ge=1, le=32766)
    direction: Literal["in", "out"]
    action: Literal["allow", "deny"]
    protocol: Literal["tcp", "udp", "all"]
    cidr: str
    start: int = Field(default=0, ge=0, le=65535)
    end: int = Field(default=0, ge=0, le=65535)


def block(value):
    try:
        n = ipaddress.IPv4Network(value)
    except ValueError:
        check(False, "路由和 ACL 需要对齐的 IPv4 CIDR")
    check(str(n) == value, "请使用标准 IPv4 CIDR 格式")
    return n


def build_routes(s, cloud, add, ref, vpc, tables, subs):
    f = s.foundation
    names = {x.name for x in f.subnets}
    local = (
        [block(x.cidr) for x in f.subnets] if cloud == "gcp" else [block(s.params["cidr_block"].strip())]
    )
    if f.services_cidr:
        local.append(block(f.services_cidr))
    seen = set()
    peers = {}
    for i, r in enumerate(f.routes):
        dest = block(r.destination)
        check(
            dest.prefixlen and not any(dest.overlaps(b) for b in local),
            "自定义路由不能覆盖默认路由或本地网段",
        )
        check((r.subnet, dest) not in seen, "同一路由表目的网段重复")
        seen.add((r.subnet, dest))
        check(
            (cloud == "gcp" and not r.subnet) or (cloud != "gcp" and r.subnet in names),
            "请选择有效的路由作用范围",
        )
        key = "custom_" + str(i)
        if cloud == "aws":
            check(r.target in ("peer", "transit"), "AWS 支持对等连接或中转网关")
            if r.target == "peer":
                check(re.fullmatch("vpc-(?:[0-9a-f]{8}|[0-9a-f]{17})", r.next_hop), "对端 VPC ID 无效")
                if r.next_hop not in peers:
                    peers[r.next_hop] = ref(
                        add(
                            "aws_vpc_peering_connection",
                            r.next_hop,
                            vpc_id=vpc,
                            peer_vpc_id=r.next_hop,
                            auto_accept=False,
                        )
                    )
                target = {"vpc_peering_connection_id": peers[r.next_hop]}
            else:
                check(re.fullmatch("tgw-[0-9a-f]{17}", r.next_hop), "中转网关 ID 无效")
                target = {"transit_gateway_id": r.next_hop}
            add(
                "aws_route",
                key,
                route_table_id=tables[r.subnet],
                destination_cidr_block=str(dest),
                **target,
            )
        elif cloud == "ali":
            check(
                r.target == "instance" and re.fullmatch("i-[a-z0-9]{8,32}", r.next_hop),
                "请填写 ECS 实例 ID",
            )
            add(
                "alicloud_route_entry",
                key,
                route_table_id=tables[r.subnet],
                destination_cidrblock=str(dest),
                nexthop_type="Instance",
                nexthop_id=r.next_hop,
            )
        else:
            try:
                ip = ipaddress.IPv4Address(r.next_hop)
            except ValueError:
                check(False, "下一跳 IP 无效")
            check(
                r.target == "ip"
                and any(
                    ip in b and b.network_address + 1 < ip < b.broadcast_address - 1
                    for b in local[: len(f.subnets)]
                ),
                "下一跳应为子网内可用的 IPv4 地址",
            )
            add(
                "google_compute_route",
                key,
                name=s.name + "-route-" + str(i),
                network=vpc,
                dest_range=str(dest),
                next_hop_ip=str(ip),
                priority=r.priority,
            )
    if not (f.acl_subnets or f.acl_rules):
        return
    check(cloud == "aws" and f.acl_subnets and f.acl_rules, "AWS 网络 ACL 需要子网和规则")
    check(
        len(set(f.acl_subnets)) == len(f.acl_subnets) and set(f.acl_subnets) <= names,
        "ACL 子网重复或不存在",
    )
    acl = ref(
        add(
            "aws_network_acl",
            "policy",
            vpc_id=vpc,
            subnet_ids=[subs[k] for k in f.acl_subnets],
            tags={"Name": s.name + "-acl"},
        )
    )
    numbers = set()
    for r in f.acl_rules:
        check((r.direction, r.number) not in numbers, "同方向规则号重复")
        numbers.add((r.direction, r.number))
        check(
            (r.start == r.end == 0) if r.protocol == "all" else 1 <= r.start <= r.end,
            "ACL 端口范围无效，全部协议使用 0 到 0",
        )
        add(
            "aws_network_acl_rule",
            r.direction + str(r.number),
            network_acl_id=acl,
            rule_number=r.number,
            egress=r.direction == "out",
            rule_action=r.action,
            protocol="-1" if r.protocol == "all" else r.protocol,
            cidr_block=str(block(r.cidr)),
            from_port=r.start,
            to_port=r.end,
        )
