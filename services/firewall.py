"""Compile per-instance inbound access and middleware host listeners from the same policy."""

import hashlib
import ipaddress
import re
from typing import Literal

from pydantic import Field

from .common import Model, check

PRIVATE = [ipaddress.IPv4Network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
PROFILES = {
    "Valkey": "缓存客户端 · 仅限应用私网",
    "PostgreSQL": "SQL 客户端 · 仅限应用私网",
    "MariaDB": "SQL 客户端 · 仅限应用私网",
    "RabbitMQ": "AMQP 客户端 · 不开放管理端",
    "Nginx": "HTTP 入口 · 内网或经确认的公网",
}
RULE_TYPES = {
    "aws_vpc_security_group_ingress_rule",
    "alicloud_security_group_rule",
    "google_compute_firewall",
}


class Rule(Model):
    protocol: Literal["tcp", "udp"] = "tcp"
    port: int = Field(ge=1, le=65535)
    end: int | None = Field(default=None, ge=1, le=65535)
    source: str = Field(max_length=30)
    description: str = Field(default="custom", pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$")


class Firewall(Model):
    name: str = Field(default="", pattern=r"^(?:[a-z][a-z0-9-]{0,38}[a-z0-9])?$")
    sources: dict[str, list[str]] = Field(default_factory=dict, max_length=5)
    custom: list[Rule] = Field(default_factory=list, max_length=32)
    public_web: bool = False


class Machine(Model):
    private_ip: str = ""
    protected: bool = False
    tags: dict[str, str] = Field(default_factory=dict, max_length=20)
    data_disk_gb: int = Field(default=0, ge=0, le=16384)
    disk_class: Literal["standard", "ssd"] = "ssd"


def rule_list(spec):
    fw = spec.security
    if not fw:
        return []
    apps = {a.name: a for a in spec.apps}
    rules = []

    def add(protocol, port, end, source, label, service):
        try:
            net = ipaddress.IPv4Network(source)
        except ValueError:
            check(False, f"{label} 的来源必须为有效 IPv4 网段")
        private = any(net.subnet_of(n) for n in PRIVATE)
        web = service == "Nginx" and port in (80, 443, 8080, 8443)
        check(not net.is_multicast and not net.is_loopback and not net.is_link_local, "无效来源")
        if service and not web:
            check(private, f"{label} 只允许内网来源")
        if not private:
            if web:
                check(fw.public_web, "请明确确认公网 Web 访问")
            else:
                check(
                    net.prefixlen == 32 and net.network_address.is_global,
                    "自定义规则请使用内网或单一公网 IP /32",
                )
        check(port <= end, "端口范围错误")
        for existing in rules:
            if protocol == existing["protocol"] and max(existing["port"], port) <= min(
                existing["end"], end
            ):
                check(
                    not net.overlaps(ipaddress.IPv4Network(existing["source"])),
                    "规则端口和来源重复或重叠",
                )
        rules.append(
            dict(
                protocol=protocol,
                port=port,
                end=end,
                source=str(net),
                description=label,
                service=service,
            )
        )

    for name, sources in fw.sources.items():
        check(
            name in apps and name in PROFILES and 1 <= len(sources) <= 10,
            "模板必须对应已选组件并指定来源",
        )
        port = apps[name].port
        check(port != 22, "SSH 端口不能用于中间件")
        for src in sources:
            add("tcp", port, port, src, name, name)
    for r in fw.custom:
        end = r.end or r.port
        check(
            r.protocol != "tcp" or not any(r.port <= a.port <= end for a in spec.apps),
            "中间件端口请使用对应模板授权",
        )
        add(r.protocol, r.port, end, r.source, r.description, "")
    check(len(rules) <= 40, "最多允许 40 条入站规则")
    check(spec.product != "gcp.server" or rules, "GCP 创建防火墙至少需要一条规则")
    return rules


def suffix(spec):
    identity = [spec.project, spec.environment, spec.region, spec.name, spec.connection]
    return hashlib.sha256("|".join(identity).encode()).hexdigest()[:10]


def group_name(spec):
    return spec.security.name or "atlas-" + spec.name[:21].rstrip("-") + "-" + suffix(spec)


def attach(config, spec, vm):
    rules = rule_list(spec)
    resources = config["resource"]
    cloud = spec.product_info()["cloud"]
    group = group_name(spec)
    protected = {"prevent_destroy": True}
    if cloud == "aws":
        config["data"] = {"aws_subnet": {"selected": {"id": vm["subnet_id"]}}}
        resources["aws_security_group"] = {
            "host": dict(
                name=group,
                description="Atlas managed instance access",
                vpc_id="${data.aws_subnet.selected.vpc_id}",
                tags={"Name": group},
                lifecycle=protected,
            )
        }
        ref = "${aws_security_group.host.id}"
        resources["aws_vpc_security_group_egress_rule"] = {
            "outbound": dict(security_group_id=ref, ip_protocol="-1", cidr_ipv4="0.0.0.0/0")
        }
        vm["vpc_security_group_ids"] = [ref]
        vm["depends_on"] = ["aws_vpc_security_group_egress_rule.outbound"]
    elif cloud == "ali":
        config["data"] = {"alicloud_vswitches": {"selected": {"ids": [vm["vswitch_id"]]}}}
        resources["alicloud_security_group"] = {
            "host": dict(
                security_group_name=group,
                vpc_id="${data.alicloud_vswitches.selected.vswitches[0].vpc_id}",
                inner_access_policy="Drop",
                lifecycle=protected,
            )
        }
        ref = "${alicloud_security_group.host.id}"
        vm["security_groups"] = [ref]
    else:
        subnet = vm["network_interface"][0]["subnetwork"]
        config["data"] = {
            "google_compute_subnetwork": {
                "selected": dict(name=subnet.split("/")[-1], region=spec.region)
            }
        }
        tag = "atlas-" + suffix(spec)
        vm["tags"] = [tag]
    for rule in rules:
        proto, lo, hi, src, desc = (
            rule[k] for k in ("protocol", "port", "end", "source", "description")
        )
        code = hashlib.sha256(f"{proto}|{lo}|{hi}|{src}".encode()).hexdigest()[:12]
        key = "in_" + code
        if cloud == "aws":
            typ = "aws_vpc_security_group_ingress_rule"
            body = dict(
                security_group_id=ref,
                ip_protocol=proto,
                from_port=lo,
                to_port=hi,
                cidr_ipv4=src,
                description=desc,
            )
        elif cloud == "ali":
            typ = "alicloud_security_group_rule"
            body = dict(
                security_group_id=ref,
                type="ingress",
                ip_protocol=proto,
                nic_type="intranet",
                policy="accept",
                port_range=f"{lo}/{hi}",
                cidr_ip=src,
                description=desc,
            )
        else:
            typ = "google_compute_firewall"
            body = dict(
                name=group + "-" + code,
                network="${data.google_compute_subnetwork.selected.network}",
                direction="INGRESS",
                target_tags=[tag],
                source_ranges=[src],
                allow=[dict(protocol=proto, ports=[str(lo) if lo == hi else f"{lo}-{hi}"])],
                description=desc,
            )
        resources.setdefault(typ, {})[key] = body
        vm.setdefault("depends_on", []).append(typ + "." + key)


def customize(config, spec, vm):
    cloud = spec.product_info()["cloud"]
    opts = spec.machine
    for k, v in opts.tags.items():
        check(
            re.fullmatch("[a-z][a-z0-9_-]{0,62}", k) and re.fullmatch("[a-z0-9_-]{0,63}", v),
            "标签仅支持小写字母、数字、下划线、短横线，键以字母开头",
        )
    labels = vm.setdefault("labels" if cloud == "gcp" else "tags", {})
    labels.update(opts.tags)
    if opts.private_ip:
        try:
            ip = ipaddress.IPv4Address(opts.private_ip)
        except ValueError:
            check(False, "私网 IP 格式错误")
        check(any(ip in n for n in PRIVATE), "请填写内网 IPv4 地址")
        if cloud == "gcp":
            vm["network_interface"][0]["network_ip"] = str(ip)
        else:
            vm["private_ip"] = str(ip)
    size = opts.data_disk_gb
    check(size == 0 or size >= 20, "数据盘至少 20 GiB，填 0 可关闭")
    if cloud == "aws":
        vm.update(
            disable_api_termination=opts.protected,
            metadata_options=[dict(http_tokens="required", http_endpoint="enabled")],
        )
        if size:
            vm["ebs_block_device"] = [
                dict(
                    device_name="/dev/sdf",
                    volume_size=size,
                    volume_type="gp3" if opts.disk_class == "ssd" else "gp2",
                    encrypted=True,
                    delete_on_termination=False,
                )
            ]
    elif cloud == "ali":
        vm.update(deletion_protection=opts.protected, http_tokens="required", http_endpoint="enabled")
        if size:
            vm["data_disks"] = [
                dict(
                    size=size,
                    category="cloud_essd" if opts.disk_class == "ssd" else "cloud_efficiency",
                    encrypted=True,
                    delete_with_instance=False,
                )
            ]
    else:
        check(vm["zone"].startswith(spec.region + "-"), "可用区和区域不一致")
        vm["deletion_protection"] = opts.protected
        if size:
            config["resource"]["google_compute_disk"] = {
                "data": dict(
                    name="atlas-data-" + suffix(spec),
                    zone=vm["zone"],
                    size=size,
                    type="pd-ssd" if opts.disk_class == "ssd" else "pd-balanced",
                    lifecycle={"prevent_destroy": True},
                )
            }
            vm["attached_disk"] = [
                dict(source="${google_compute_disk.data.id}", device_name="atlas-data")
            ]
