"""Read one VPC. Keep only display fields and supported import parameters."""

import re

import boto3
from botocore.config import Config

from .common import check
from .scanners import scan_config


def validate(row, product, vpc):
    pattern = (
        re.escape("projects/" + row["gcp"] + "/global/networks/") + "[a-z][a-z0-9-]{0,62}"
        if row["cloud"] == "gcp"
        else "vpc-[a-z0-9]{1,64}"
    )
    check(product.endswith(".network") and re.fullmatch(pattern, vpc), "请选择本连接的 VPC")


def graph(vpc, params, subs, routes, nats, endpoints, groups):
    return dict(
        vpc=vpc,
        params=params,
        subnets=sorted(subs, key=lambda s: s["external"]),
        routes=routes,
        nats=nats,
        endpoints=endpoints,
        groups=sorted(groups),
    )


def ec2_client(region, env):
    return boto3.client(
        "ec2",
        region_name=region,
        aws_access_key_id=env["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=env["AWS_SECRET_ACCESS_KEY"],
        aws_session_token=env.get("AWS_SESSION_TOKEN"),
        config=Config(
            ignore_configured_endpoint_urls=True,
            connect_timeout=5,
            read_timeout=20,
            retries={"total_max_attempts": 3},
        ),
    )


def aws(client, vpc):
    def read(method, field, **params):
        rows = []
        for _ in range(100):
            page = getattr(client, "describe_" + method)(**params)
            rows.extend(x for x in page[field] if x["VpcId"] == vpc)
            if not page.get("NextToken"):
                return rows
            params["NextToken"] = page["NextToken"]
        raise ValueError("incomplete")

    def dns(key):
        return client.describe_vpc_attribute(VpcId=vpc, Attribute="enable" + key)["Enable" + key][
            "Value"
        ]

    (network,) = read("vpcs", "Vpcs", VpcIds=[vpc])
    params = dict(
        cidr_block=network["CidrBlock"],
        instance_tenancy=network["InstanceTenancy"],
        enable_dns_support=dns("DnsSupport"),
        enable_dns_hostnames=dns("DnsHostnames"),
    )
    filters = [{"Name": "vpc-id", "Values": [vpc]}]
    main = ""
    explicit = {}
    routes = {}
    for table in read("route_tables", "RouteTables", Filters=filters):
        tid = table["RouteTableId"]
        for link in table["Associations"]:
            if link.get("Main"):
                main = tid
            elif link.get("SubnetId"):
                explicit[link["SubnetId"]] = tid
        routes[tid] = []
        for route in table["Routes"]:
            dest = next((v for k, v in route.items() if k.startswith("Destination")), "—")
            target = next(
                (
                    route[k]
                    for k in (
                        "GatewayId",
                        "NatGatewayId",
                        "TransitGatewayId",
                        "VpcPeeringConnectionId",
                        "EgressOnlyInternetGatewayId",
                        "NetworkInterfaceId",
                        "InstanceId",
                        "LocalGatewayId",
                        "CarrierGatewayId",
                        "CoreNetworkArn",
                    )
                    if route.get(k)
                ),
                "—",
            )
            routes[tid].append([dest, target, route.get("State", "")])
    subs = []
    for sub in read("subnets", "Subnets", Filters=filters):
        sid = sub["SubnetId"]
        subs.append(
            dict(
                external=sid,
                table=explicit.get(sid, main),
                implicit=sid not in explicit and bool(main),
                params=dict(
                    vpc_id=vpc,
                    cidr_block=sub.get("CidrBlock", ""),
                    availability_zone=sub["AvailabilityZone"],
                    map_public_ip_on_launch=sub["MapPublicIpOnLaunch"],
                ),
            )
        )
    nats = [
        [x["NatGatewayId"], x.get("SubnetId", "区域级"), x["State"]]
        for x in read("nat_gateways", "NatGateways", Filter=filters)
    ]
    endpoints = [
        [
            x["VpcEndpointId"],
            x["ServiceName"],
            x["VpcEndpointType"],
            x["State"],
            x.get("RouteTableIds", []) + x.get("SubnetIds", []),
        ]
        for x in read("vpc_endpoints", "VpcEndpoints", Filters=filters)
    ]
    groups = [x["GroupId"] for x in read("security_groups", "SecurityGroups", Filters=filters)]
    return graph(vpc, params, subs, routes, nats, endpoints, groups)


def ali_config(row, vpc):
    validate(row, "ali.network", vpc)
    cfg = scan_config(row, "ali.network")
    data = {
        "alicloud_" + k: {"topo": {"vpc_id": vpc}}
        for k in ["vswitches", "route_tables", "security_groups", "nat_gateways"]
    }
    data["alicloud_vpcs"] = {"topo": {"ids": [vpc], "enable_details": True}}
    data["alicloud_route_entries"] = {
        "topo": {
            "for_each": "${toset(data.alicloud_route_tables.topo.ids)}",
            "route_table_id": "${each.value}",
        }
    }
    out = {}
    for k, field, keys in [
        ("vpcs", "vpcs", "id cidr_block description ipv6_cidr_block route_table_id"),
        ("vswitches", "vswitches", "id vpc_id cidr_block zone_id description route_table_id"),
        ("nat_gateways", "gateways", "id vpc_id vswitch_id status"),
        ("route_tables", "tables", "id vpc_id vswitch_ids"),
        ("security_groups", "groups", "id vpc_id"),
    ]:
        out[field] = (
            "${[for x in data.alicloud_"
            + k
            + ".topo."
            + field
            + " : {"
            + ",".join(f"{key}=x.{key}" for key in keys.split())
            + "}]}"
        )
    out["routes"] = (
        "${{for id,t in data.alicloud_route_entries.topo : id => [for e in t.entries : [e.cidr_block,e.instance_id,e.next_hop_type,e.status]]}}"
    )
    cfg.update(data=data, output={"topology": {"value": out}})
    return cfg


def ali(vpc, data):
    (net,) = [x for x in data["vpcs"] if x["id"] == vpc]
    params = dict(
        cidr_block=net["cidr_block"],
        description=net["description"] or "",
        enable_ipv6=bool(net["ipv6_cidr_block"]),
    )

    def scoped(key):
        return [x for x in data[key] if x["vpc_id"] == vpc]

    tables = scoped("tables")
    mapping = {sid: t["id"] for t in tables for sid in t["vswitch_ids"] or []}
    routes = {
        t["id"]: [[cidr, hop or kind, status] for cidr, hop, kind, status in data["routes"][t["id"]]]
        for t in tables
    }
    subs = [
        dict(
            external=s["id"],
            table=s["route_table_id"] or mapping.get(s["id"]) or net["route_table_id"],
            params=dict(
                vpc_id=vpc,
                zone_id=s["zone_id"],
                description=s["description"] or "",
                cidr_block=s["cidr_block"],
            ),
        )
        for s in scoped("vswitches")
    ]
    return graph(
        vpc,
        params,
        subs,
        routes,
        [[g["id"], g["vswitch_id"], g["status"]] for g in scoped("gateways")],
        [],
        [g["id"] for g in scoped("groups")],
    )


def google(row, vpc, fetch):
    validate(row, "gcp.network", vpc)
    base = "https://compute.googleapis.com/compute/v1/"
    proj = "projects/" + row["gcp"]
    regional = proj + "/regions/" + row["region"]
    net = fetch(base + vpc, {})
    if not net["selfLink"].endswith("/" + vpc):
        raise ValueError("wrong network")
    params = dict(
        auto_create_subnetworks=net.get("autoCreateSubnetworks", False),
        routing_mode=net.get("routingConfig", {}).get("routingMode", "REGIONAL"),
        mtu=net.get("mtu", 1460),
    )

    def scoped(path):
        query = {}
        for _ in range(100):
            page = fetch(base + path, query)
            for item in page.get("items", []):
                if item["network"].endswith("/" + vpc):
                    yield item
            if not page.get("nextPageToken"):
                return
            query = {"pageToken": page["nextPageToken"]}
        raise ValueError("incomplete")

    subs = [
        dict(
            external=regional + "/subnetworks/" + s["name"],
            table="VPC",
            params=dict(
                network=vpc,
                ip_cidr_range=s["ipCidrRange"],
                private_ip_google_access=s.get("privateIpGoogleAccess", False),
            ),
        )
        for s in scoped(regional + "/subnetworks")
    ]
    routes = []
    for r in scoped(proj + "/global/routes"):
        hop = next((v for k, v in r.items() if k.startswith("nextHop") and isinstance(v, str)), "—")
        routes.append(
            [
                r["destRange"],
                hop,
                "优先级 " + str(r.get("priority", 1000)) + " " + ",".join(r.get("tags", [])),
            ]
        )
    nats = []
    for router in scoped(regional + "/routers"):
        for n in router.get("nats", []):
            scope = n.get("sourceSubnetworkIpRangesToNat", "")
            sources = ", ".join(s["name"].split("/")[-1] for s in n.get("subnetworks", []))
            nats.append([router["name"] + "/" + n["name"], sources or scope, n.get("type", "PUBLIC")])
    return graph(
        vpc,
        params,
        subs,
        {"VPC": routes},
        nats,
        [],
        [x["name"] for x in scoped(proj + "/global/firewalls")],
    )
