"""One VPC and its explicitly selected network dependencies, in one state."""

import ipaddress
import json
import re
from typing import Literal

from pydantic import Field

from .common import Model, check
from .firewall import PRIVATE
from .routing import Route, Rule, build_routes


class Subnet(Model):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,23}[a-z0-9]$")
    cidr: str
    zone: str = Field(default="", pattern=r"^[a-z0-9-]{0,50}$")
    role: Literal["public", "private", "isolated", "egress"] = "private"
    public_ip: bool = False


class Foundation(Model):
    reservation: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    strict_ipam: bool = False
    routes: list[Route] = Field(default_factory=list, max_length=50)
    acl_subnets: list[str] = Field(default_factory=list, max_length=24)
    acl_rules: list[Rule] = Field(default_factory=list, max_length=20)
    subnets: list[Subnet] = Field(min_length=1, max_length=24)
    nat: Literal["none", "shared", "zonal"] = "none"
    ports: list[int] = Field(default_factory=list, max_length=16)
    endpoints: list[
        Literal[
            "s3",
            "dynamodb",
            "ssm",
            "ssmmessages",
            "ec2messages",
            "ecr.api",
            "ecr.dkr",
            "logs",
            "secretsmanager",
            "sts",
            "kms",
            "oss",
            "google",
        ]
    ] = Field(default_factory=list)
    bucket: str = Field(default="", pattern=r"^(?:[a-z0-9][a-z0-9-]{1,61}[a-z0-9])?$")
    restrict_default: bool = False
    flow_bucket: str = Field(default="", pattern=r"^(?:[a-z0-9][a-z0-9-]{1,61}[a-z0-9])?$")
    services_cidr: str = ""
    bandwidth: int = Field(default=10, ge=1, le=200)


def network(value):
    try:
        n = ipaddress.IPv4Network(value)
    except ValueError:
        check(False, "请填写对齐的 IPv4 网段")
    check(any(n.subnet_of(block) for block in PRIVATE), "网络基座仅允许 RFC1918 私网")
    return n


def validate(s, vm):
    f = s.foundation
    c = s.product_info()["cloud"]
    check(len(s.name) <= 32, "基座名称最多 32 位")
    check(
        len(set(f.ports)) == len(f.ports) and all(1 <= p <= 65535 for p in f.ports),
        "共享组端口无效或重复",
    )
    check(c == "aws" or not (f.restrict_default or f.flow_bucket), "默认安全组及流日志选项仅适用于 AWS")
    check(c == "gcp" or not f.services_cidr, "私有服务网段仅适用于 GCP")
    eps = set(f.endpoints)
    check(len(eps) == len(f.endpoints), "端点重复")
    check(
        (c == "aws" and not eps.intersection({"google", "oss"}))
        or (c == "ali" and eps <= {"oss"})
        or (c == "gcp" and eps <= {"google"}),
        "端点与云平台不匹配",
    )
    check(not f.bucket or "oss" in eps or "s3" in eps, "限制桶名需启用对象存储端点")
    if c == "gcp":
        check(not vm["auto_create_subnetworks"], "网络基座需要自定义子网模式")
    else:
        parent = network(vm["cidr_block"])
        check(16 <= parent.prefixlen <= 28, "VPC 前缀长度限 16 到 28")
    ranges = []
    names = set()
    for sub in f.subnets:
        check(sub.name not in names, "子网名不能重复")
        names.add(sub.name)
        n = network(sub.cidr)
        check(
            16 <= n.prefixlen <= 28 and (c == "gcp" or n.subnet_of(parent)),
            "子网必须位于 VPC 内，前缀长度限 16 到 28",
        )
        check(not any(n.overlaps(b) for b in ranges), "子网地址重叠")
        ranges.append(n)
        check(
            sub.role
            in {
                "aws": {"public", "private", "isolated"},
                "ali": {"egress", "private", "isolated"},
                "gcp": {"private"},
            }[c],
            "子网用途不适用于当前云",
        )
        check(not sub.public_ip or sub.role == "public", "仅 AWS 公有子网可以自动分配公网 IP")
        if c != "gcp":
            check(
                re.fullmatch(re.escape(s.region) + ("-" if c == "ali" else "") + "[a-z]", sub.zone),
                "可用区与区域不匹配",
            )
        else:
            check(not sub.zone, "GCP 子网按区域创建")
    if f.services_cidr:
        service_range = network(f.services_cidr)
        check(
            16 <= service_range.prefixlen <= 24 and not any(service_range.overlaps(b) for b in ranges),
            "私有服务地址段需为 /16 至 /24，且与全部子网分离",
        )
    priv = [x for x in f.subnets if x.role == "private"]
    exits = [x for x in f.subnets if x.role in ("public", "egress")]
    check(c == "aws" or f.nat != "zonal", "仅 AWS 支持按可用区创建 NAT")
    if f.nat != "none":
        check(priv and (c == "gcp" or exits), "NAT 需要业务私网及对应的出口子网")
        if f.nat == "zonal":
            check({x.zone for x in priv} <= {x.zone for x in exits}, "每个私网可用区都需要公有子网")
    if c == "ali":
        check(
            len(exits) == int(f.nat != "none"),
            "阿里云共享 NAT 需要一个出口交换机，无 NAT 时无需出口交换机",
        )
        check("oss" not in eps or f.bucket, "OSS 端点需填写授权桶名")
    if c == "aws" and eps - {"s3", "dynamodb"}:
        check(
            priv and vm["enable_dns_support"] and vm["enable_dns_hostnames"],
            "接口端点需要私有子网、DNS 解析和 DNS 主机名",
        )
    return priv, exits


def build(cfg, s, vm):
    f = s.foundation
    priv, exits = validate(s, vm)
    c = s.product_info()["cloud"]

    def add(kind, key, **body):
        key = "net_" + key
        body["lifecycle"] = {"prevent_destroy": True}
        cfg["resource"].setdefault(kind, {})[key] = body
        return kind + "." + key

    def ref(addr, field="id"):
        return "${" + addr + "." + field + "}"

    def tags(key):
        return {"Name": s.name + "-" + key}

    vpc = ref(s.product_info()["type"] + ".managed")
    ports = sorted(f.ports)
    if c == "gcp":
        if f.services_cidr:
            service_range = network(f.services_cidr)
            alloc = add(
                "google_compute_global_address",
                "services",
                name=s.name + "-services",
                purpose="VPC_PEERING",
                address_type="INTERNAL",
                network=vpc,
                address=str(service_range.network_address),
                prefix_length=service_range.prefixlen,
            )
            add(
                "google_service_networking_connection",
                "services",
                network=vpc,
                service="servicenetworking.googleapis.com",
                reserved_peering_ranges=[ref(alloc, "name")],
            )
        for x in priv:
            add(
                "google_compute_subnetwork",
                x.name,
                name=s.name + "-" + x.name,
                network=vpc,
                region=s.region,
                ip_cidr_range=x.cidr,
                private_ip_google_access="google" in f.endpoints or f.nat != "none",
            )
        add(
            "google_compute_firewall",
            "shared",
            name=s.name + "-baseline",
            network=vpc,
            direction="INGRESS",
            priority=65534,
            source_ranges=["0.0.0.0/0"],
            deny=[dict(protocol="all")],
        )
        if ports:
            add(
                "google_compute_firewall",
                "internal",
                name=s.name + "-internal",
                network=vpc,
                direction="INGRESS",
                priority=2000,
                source_ranges=[x.cidr for x in priv],
                allow=[dict(protocol="tcp", ports=list(map(str, ports)))],
            )
        if f.nat != "none":
            router = add(
                "google_compute_router", "router", name=s.name + "-router", region=s.region, network=vpc
            )
            add(
                "google_compute_router_nat",
                "nat",
                name=s.name + "-nat",
                region=s.region,
                router=ref(router, "name"),
                nat_ip_allocate_option="AUTO_ONLY",
                source_subnetwork_ip_ranges_to_nat="LIST_OF_SUBNETWORKS",
                subnetwork=[
                    dict(
                        name=ref("google_compute_subnetwork.net_" + x.name),
                        source_ip_ranges_to_nat=["PRIMARY_IP_RANGE"],
                    )
                    for x in priv
                ],
            )
        build_routes(s, c, add, ref, vpc, {}, {})
        return
    cidr = vm["cidr_block"]
    tables = {}
    subs = {}
    if c == "aws":
        if f.restrict_default:
            add(
                "aws_default_security_group",
                "locked",
                vpc_id=vpc,
                ingress=[],
                egress=[],
                tags=tags("locked-default"),
            )
        if f.flow_bucket:
            partition = (
                "aws-cn"
                if s.region.startswith("cn-")
                else "aws-us-gov"
                if s.region.startswith("us-gov-")
                else "aws"
            )
            add(
                "aws_flow_log",
                "traffic",
                vpc_id=vpc,
                traffic_type="ALL",
                log_destination_type="s3",
                log_destination="arn:" + partition + ":s3:::" + f.flow_bucket + "/atlas/" + s.name + "/",
                tags=tags("traffic"),
            )
        group = add(
            "aws_security_group",
            "shared",
            name=s.name + "-shared",
            vpc_id=vpc,
            description="Shared baseline",
            tags=tags("shared"),
        )
        add(
            "aws_vpc_security_group_egress_rule",
            "out",
            security_group_id=ref(group),
            ip_protocol="-1",
            cidr_ipv4="0.0.0.0/0",
        )
        for port in ports:
            add(
                "aws_vpc_security_group_ingress_rule",
                "tcp_" + str(port),
                security_group_id=ref(group),
                ip_protocol="tcp",
                from_port=port,
                to_port=port,
                cidr_ipv4=cidr,
            )
        if exits:
            igw = add("aws_internet_gateway", "igw", vpc_id=vpc, tags=tags("igw"))
        for x in f.subnets:
            subs[x.name] = ref(
                add(
                    "aws_subnet",
                    x.name,
                    vpc_id=vpc,
                    cidr_block=x.cidr,
                    availability_zone=x.zone,
                    map_public_ip_on_launch=x.public_ip,
                    tags=tags(x.name),
                )
            )
            tables[x.name] = ref(add("aws_route_table", x.name, vpc_id=vpc, tags=tags("rt-" + x.name)))
            add(
                "aws_route_table_association",
                x.name,
                subnet_id=subs[x.name],
                route_table_id=tables[x.name],
            )
            if x.role == "public":
                add(
                    "aws_route",
                    x.name,
                    route_table_id=tables[x.name],
                    destination_cidr_block="0.0.0.0/0",
                    gateway_id=ref(igw),
                )
        build_routes(s, c, add, ref, vpc, tables, subs)
        nats = {}
        if f.nat != "none":
            for x in priv:
                zone = x.zone if f.nat == "zonal" else "shared"
                if zone not in nats:
                    out = next(o for o in exits if zone == "shared" or o.zone == zone)
                    ip = add("aws_eip", zone, domain="vpc", tags=tags("ip-" + zone))
                    nats[zone] = ref(
                        add(
                            "aws_nat_gateway",
                            zone,
                            allocation_id=ref(ip),
                            subnet_id=subs[out.name],
                            tags=tags("nat-" + zone),
                            depends_on=[igw, "aws_route.net_" + out.name],
                        )
                    )
                add(
                    "aws_route",
                    x.name,
                    route_table_id=tables[x.name],
                    destination_cidr_block="0.0.0.0/0",
                    nat_gateway_id=nats[zone],
                )
        interface = set(f.endpoints) - {"s3", "dynamodb"}
        if interface:
            sg = add(
                "aws_security_group",
                "endpoint",
                name=s.name + "-endpoints",
                vpc_id=vpc,
                tags=tags("endpoints"),
            )
            add(
                "aws_vpc_security_group_ingress_rule",
                "https",
                security_group_id=ref(sg),
                ip_protocol="tcp",
                from_port=443,
                to_port=443,
                cidr_ipv4=cidr,
            )
        for ep in f.endpoints:
            opts = {}
            if ep in interface:
                zones = {}
                for x in priv:
                    zones.setdefault(x.zone, subs[x.name])
                opts.update(
                    vpc_endpoint_type="Interface",
                    subnet_ids=list(zones.values()),
                    security_group_ids=[ref(sg)],
                    private_dns_enabled=True,
                )
            else:
                opts.update(vpc_endpoint_type="Gateway", route_table_ids=list(tables.values()))
                if ep == "s3" and f.bucket:
                    arn = (
                        (
                            "arn:aws-cn"
                            if s.region.startswith("cn-")
                            else "arn:aws-us-gov"
                            if s.region.startswith("us-gov-")
                            else "arn:aws"
                        )
                        + ":s3:::"
                        + f.bucket
                    )
                    opts["policy"] = json.dumps(
                        dict(
                            Version="2012-10-17",
                            Statement=[
                                dict(
                                    Effect="Allow",
                                    Principal="*",
                                    Action="s3:*",
                                    Resource=[arn, arn + "/*"],
                                )
                            ],
                        )
                    )
            add(
                "aws_vpc_endpoint",
                ep.replace(".", "_"),
                vpc_id=vpc,
                service_name="com.amazonaws." + s.region + "." + ep,
                tags=tags(ep),
                **opts,
            )
        return
    group = add(
        "alicloud_security_group",
        "shared",
        security_group_name=s.name + "-shared",
        vpc_id=vpc,
        inner_access_policy="Drop",
    )
    for port in ports:
        add(
            "alicloud_security_group_rule",
            "tcp_" + str(port),
            security_group_id=ref(group),
            type="ingress",
            ip_protocol="tcp",
            nic_type="intranet",
            policy="accept",
            port_range=f"{port}/{port}",
            cidr_ip=cidr,
        )
    for x in f.subnets:
        subs[x.name] = ref(
            add(
                "alicloud_vswitch",
                x.name,
                vpc_id=vpc,
                zone_id=x.zone,
                cidr_block=x.cidr,
                vswitch_name=s.name + "-" + x.name,
            )
        )
        if x.role == "egress":
            continue
        tables[x.name] = ref(
            add("alicloud_route_table", x.name, vpc_id=vpc, route_table_name=s.name + "-" + x.name)
        )
        add(
            "alicloud_route_table_attachment",
            x.name,
            route_table_id=tables[x.name],
            vswitch_id=subs[x.name],
        )
    build_routes(s, c, add, ref, vpc, tables, subs)
    if f.nat != "none":
        nat = add(
            "alicloud_nat_gateway",
            "nat",
            nat_gateway_name=s.name + "-nat",
            vpc_id=vpc,
            vswitch_id=subs[exits[0].name],
            nat_type="Enhanced",
            payment_type="PayAsYouGo",
            internet_charge_type="PayByLcu",
        )
        ip = add(
            "alicloud_eip_address",
            "ip",
            bandwidth=str(f.bandwidth),
            internet_charge_type="PayByTraffic",
            payment_type="PayAsYouGo",
        )
        bind = add(
            "alicloud_eip_association",
            "bind",
            allocation_id=ref(ip),
            instance_id=ref(nat),
            instance_type="Nat",
        )
        for x in priv:
            add(
                "alicloud_route_entry",
                x.name,
                route_table_id=tables[x.name],
                destination_cidrblock="0.0.0.0/0",
                nexthop_type="NatGateway",
                nexthop_id=ref(nat),
            )
            add(
                "alicloud_snat_entry",
                x.name,
                snat_table_id=ref(nat, "snat_table_ids"),
                source_vswitch_id=subs[x.name],
                snat_ip=ref(ip, "ip_address"),
                depends_on=[bind],
            )
    if "oss" in f.endpoints:
        arn = "acs:oss:*:*:" + f.bucket
        policy = json.dumps(
            dict(
                Version="1",
                Statement=[
                    dict(Effect="Allow", Action="oss:*", Resource=[arn, arn + "/*"], Principal=["*"])
                ],
            )
        )
        add(
            "alicloud_vpc_gateway_endpoint",
            "oss",
            gateway_endpoint_name=s.name + "-oss",
            vpc_id=vpc,
            service_name="com.aliyun." + s.region + ".oss",
            route_tables=list(tables.values()),
            policy_document=policy,
        )
