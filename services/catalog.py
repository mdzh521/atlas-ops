import ipaddress
import re

from pydantic import Field

from .common import Model, check
from .firewall import Firewall, Machine, attach, customize, rule_list
from .foundation import Foundation, build
from .middleware import App, bootstrap

PROVIDERS = {
    "aws": ("aws", "hashicorp/aws", "6.60.0"),
    "ali": ("alicloud", "aliyun/alicloud", "1.274.0"),
    "gcp": ("google", "hashicorp/google", "7.46.2"),
}
PRODUCTS = {}


def product(cloud, kind, title, type_, **fields):
    schema = {}
    for name, definition in fields.items():
        label, *opts = definition if isinstance(definition, tuple) else (definition,)
        default = opts[0] if opts else ""
        spec = {"label": label, "default": default, "type": "text"}
        if isinstance(default, list):
            spec.update(type="choice", choices=default, default=default[0])
        elif isinstance(default, bool):
            spec.update(type="bool")
        elif isinstance(default, int):
            spec.update(type="int", min=opts[1], max=opts[2])
        elif default in ("list", "cidr", "optional", "cidrs"):
            spec.update(type=default, default="")
        schema[name] = spec
    PRODUCTS[cloud + "." + kind] = dict(
        title=title, type=type_, fields=schema, cloud=cloud, category=kind.split("_")[0]
    )


cidr = ("IPv4 CIDR", "cidr")
zone = "可用区"
subnets = ("子网 ID（逗号分隔）", "list")
sg = ("安全组 ID（逗号分隔）", "list")
disk = ("系统盘 GB", 40, 20, 2048)
key = ("密钥对名称", "optional")
ver = ("Kubernetes 版本（可选）", "optional")
size = ("数据盘 GB", 50, 20, 32768)
ha = ("多可用区", False)
product(
    "aws",
    "network",
    "VPC",
    "aws_vpc",
    cidr_block=cidr,
    enable_dns_support=("DNS 解析", True),
    enable_dns_hostnames=("DNS 主机名", True),
    instance_tenancy=("租用模式", ["default", "dedicated"]),
)
product(
    "ali",
    "network",
    "专有网络 VPC",
    "alicloud_vpc",
    cidr_block=cidr,
    description=("描述", "optional"),
    enable_ipv6=("IPv6", False),
)
product(
    "gcp",
    "network",
    "VPC Network",
    "google_compute_network",
    auto_create_subnetworks=("自动划分子网", False),
    routing_mode=("路由模式", ["REGIONAL", "GLOBAL"]),
    mtu=("MTU", 1460, 1300, 8896),
)
product(
    "aws",
    "network_subnet",
    "Subnet",
    "aws_subnet",
    vpc_id="VPC ID",
    cidr_block=cidr,
    availability_zone=zone,
    map_public_ip_on_launch=("自动分配公网 IP", False),
)
product(
    "ali",
    "network_subnet",
    "交换机 vSwitch",
    "alicloud_vswitch",
    vpc_id="VPC ID",
    cidr_block=cidr,
    zone_id=zone,
    description=("描述", "optional"),
)
product(
    "gcp",
    "network_subnet",
    "Subnetwork",
    "google_compute_subnetwork",
    network="网络名称 / URL",
    ip_cidr_range=cidr,
    private_ip_google_access=("私网访问 Google API", True),
)
product(
    "aws",
    "server",
    "EC2",
    "aws_instance",
    ami="AMI ID",
    instance_type=("实例规格", "t3.medium"),
    subnet_id="子网 ID",
    vpc_security_group_ids=sg,
    key_name=key,
    associate_public_ip_address=("分配公网 IP", False),
    disk=disk,
    volume=("磁盘类型", ["gp3", "gp2"]),
    monitoring=("详细监控", False),
)
product(
    "ali",
    "server",
    "ECS",
    "alicloud_instance",
    image_id="镜像 ID",
    instance_type=("实例规格", "ecs.g7.large"),
    vswitch_id="交换机 ID",
    security_groups=sg,
    key_name=key,
    system_disk_size=disk,
    system_disk_category=("系统盘类型", ["cloud_essd", "cloud_efficiency", "cloud_ssd"]),
    internet_max_bandwidth_out=("公网带宽 Mbps", 0, 0, 200),
)
product(
    "gcp",
    "server",
    "Compute Engine",
    "google_compute_instance",
    zone=zone,
    machine_type=("机器类型", "e2-medium"),
    image=("镜像", "debian-cloud/debian-12"),
    subnetwork="子网名称 / URL",
    disk=disk,
    volume=("磁盘类型", ["pd-balanced", "pd-standard", "pd-ssd"]),
    public=("分配公网 IP", False),
    can_ip_forward=("允许 IP 转发", False),
)
product(
    "aws",
    "k8s",
    "EKS 控制面",
    "aws_eks_cluster",
    role_arn="集群角色 ARN",
    version=ver,
    subnet_ids=subnets,
    security_group_ids=sg,
    endpoint_public_access=("开放公网 API", False),
    endpoint_private_access=("私网 API", True),
)
product(
    "ali",
    "k8s",
    "ACK 控制面",
    "alicloud_cs_managed_kubernetes",
    vswitch_ids=("交换机 ID（逗号分隔）", "list"),
    version=ver,
    cluster_spec=("集群规格", ["ack.pro.small", "ack.standard"]),
    pod_cidr=("Pod 网段", "cidr"),
    service_cidr=("Service 网段", "cidr"),
    slb_internet_enabled=("开放公网 API", False),
    new_nat_gateway=("创建 NAT 网关", False),
    proxy_mode=("代理模式", ["ipvs", "iptables"]),
)
product(
    "gcp",
    "k8s",
    "GKE Standard",
    "google_container_cluster",
    location="区域或可用区",
    network="网络名称 / URL",
    subnetwork="子网名称 / URL",
    min_master_version=ver,
    initial_node_count=("每区节点数", 1, 1, 100),
    machine_type=("节点规格", "e2-standard-2"),
    disk_size_gb=disk,
    channel=("发布渠道", ["REGULAR", "STABLE", "RAPID"]),
)
product(
    "aws",
    "k8s_pool",
    "EKS 托管节点组",
    "aws_eks_node_group",
    cluster_name="集群名称",
    node_role_arn="节点角色 ARN",
    subnet_ids=subnets,
    instance_types=("实例规格（逗号分隔）", "list"),
    capacity_type=("付费方式", ["ON_DEMAND", "SPOT"]),
    min_size=("最小节点", 1, 0, 500),
    desired_size=("期望节点", 2, 0, 500),
    max_size=("最大节点", 5, 1, 500),
)
product(
    "ali",
    "k8s_pool",
    "ACK 节点池",
    "alicloud_cs_kubernetes_node_pool",
    cluster_id="集群 ID",
    vswitch_ids=("交换机 ID", "list"),
    instance_types=("实例规格", "list"),
    desired_size=("期望节点", 2, 0, 500),
    system_disk_size=("磁盘 GB", 120, 40, 2048),
    system_disk_category=("磁盘类型", ["cloud_essd", "cloud_ssd"]),
    key_name=key,
)
product(
    "aws",
    "lb",
    "ALB / NLB",
    "aws_lb",
    load_balancer_type=("类型", ["application", "network"]),
    subnets=subnets,
    security_groups=sg,
    internal=("内网", True),
    enable_deletion_protection=("删除保护", True),
    ip_address_type=("IP 类型", ["ipv4", "dualstack"]),
)
product(
    "ali",
    "lb",
    "CLB",
    "alicloud_slb_load_balancer",
    address_type=("网络", ["intranet", "internet"]),
    vswitch_id=("交换机 ID（内网必填）", "optional"),
    load_balancer_spec=("规格", ["slb.s1.small", "slb.s2.small", "slb.s2.medium", "slb.s3.small"]),
    master_zone_id=("主可用区", "optional"),
    slave_zone_id=("备可用区", "optional"),
)
product(
    "gcp",
    "lb",
    "内部直通网络负载均衡转发规则",
    "google_compute_forwarding_rule",
    network="网络名称 / URL",
    subnetwork="子网名称 / URL",
    backend_service="区域后端服务 URL",
    ip_protocol=("协议", ["TCP", "UDP"]),
    ports=("端口列表（最多 5 个）", "list"),
    allow_global_access=("跨区域访问", False),
)
product(
    "aws",
    "database",
    "RDS",
    "aws_db_instance",
    engine=("引擎", ["postgres", "mysql", "mariadb"]),
    engine_version="引擎版本",
    instance_class=("实例规格", "db.t4g.medium"),
    allocated_storage=size,
    username=("主账号", "dbowner"),
    db_subnet_group_name="数据库子网组",
    vpc_security_group_ids=sg,
    multi_az=ha,
    backup_retention_period=("备份天数", 7, 1, 35),
    storage_type=("磁盘类型", ["gp3", "gp2"]),
)
product(
    "ali",
    "database",
    "云数据库 RDS",
    "alicloud_db_instance",
    engine=("引擎", ["MySQL", "PostgreSQL", "MariaDB"]),
    engine_version="引擎版本",
    instance_type="实例规格",
    instance_storage=size,
    vswitch_id="交换机 ID",
    zone_id=zone,
    security_ips=("白名单 CIDR", "cidrs"),
    db_instance_storage_type=("存储类型", ["cloud_essd", "cloud_ssd", "local_ssd"]),
)
product(
    "gcp",
    "database",
    "Cloud SQL",
    "google_sql_database_instance",
    database_version=("数据库版本", "POSTGRES_16"),
    tier=("规格", "db-custom-2-7680"),
    disk_size=size,
    disk_type=("磁盘类型", ["PD_SSD", "PD_HDD"]),
    availability_type=("可用性", ["ZONAL", "REGIONAL"]),
    private_network="已配置私有服务访问的 VPC URL",
    disk_autoresize=("自动扩容", True),
)


port = ("监听端口", 80, 1, 65535)
product(
    "aws",
    "lb_target",
    "目标组",
    "aws_lb_target_group",
    vpc_id="VPC ID",
    target_type=("目标类型", ["instance", "ip"]),
    protocol=("协议", ["HTTP", "HTTPS", "TCP", "TLS", "UDP"]),
    port=("后端端口", 8080, 1, 65535),
    deregistration_delay=("注销延迟（秒）", 300, 0, 3600),
)
product(
    "aws",
    "lb_listener",
    "ALB / NLB 监听器",
    "aws_lb_listener",
    load_balancer_arn="负载均衡 ARN",
    protocol=("协议", ["HTTP", "HTTPS", "TCP", "TLS", "UDP"]),
    port=port,
    target="目标组 ARN",
    certificate_arn=("证书 ARN（HTTPS / TLS）", "optional"),
)
product(
    "ali",
    "lb_listener",
    "CLB 监听器",
    "alicloud_slb_listener",
    load_balancer_id="CLB ID",
    protocol=("协议", ["http", "https", "tcp", "udp"]),
    frontend_port=port,
    backend_port=("后端端口", 8080, 1, 65535),
    bandwidth=("带宽 Mbps，-1 为不限", -1, -1, 5000),
    scheduler=("调度算法", ["wrr", "wlc", "rr"]),
    server_group_id=("虚拟服务器组 ID", "optional"),
    server_certificate_id=("HTTPS 证书 ID", "optional"),
)
product(
    "gcp",
    "lb_backend",
    "区域后端服务",
    "google_compute_region_backend_service",
    network="VPC 名称 / URL",
    protocol=("协议", ["TCP", "UDP"]),
    health_checks=("健康检查 URL", "list"),
    groups=("实例组 URL（逗号分隔）", "list"),
    connection_draining_timeout_sec=("连接排空超时（秒）", 30, 0, 3600),
    session_affinity=("会话保持", ["NONE", "CLIENT_IP", "CLIENT_IP_PROTO"]),
)


class Spec(Model):
    apm: bool = False
    product: str
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,60}[a-z0-9]$")
    project: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    environment: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    region: str = Field(pattern=r"^[a-z0-9-]{2,50}$")
    params: dict
    connection: str = Field(default="", pattern="^[a-f0-9]{0,32}$")
    agent: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    agent_pool: bool = False
    agent_vpc: str = Field(default="", pattern=r"^(?:[a-z][a-z0-9-]{1,62})?$")
    foundation: Foundation | None = None
    security: Firewall | None = None
    machine: Machine | None = None
    apps: list[App] = Field(default_factory=list, max_length=5)
    external: str = Field(default="", pattern=r"^(?:[a-zA-Z0-9][a-zA-Z0-9./_:@+-]{0,512})?$")

    def product_info(self):
        check(self.product in PRODUCTS, "未知产品")
        return PRODUCTS[self.product]

    def scope(self):
        p = self.product_info()
        return dict(
            project=self.project,
            environment=self.environment,
            cloud=p["cloud"],
            category=p["category"],
            resource=self.name,
            connection=self.connection or "local",
        )


def normalize(fields, params):
    check(params.keys() <= fields.keys(), "存在不支持的参数")
    result = {}
    for k, s in fields.items():
        v = params.get(k, s["default"])
        t = s["type"]
        msg = s["label"] + " 无效"
        if t == "bool":
            check(type(v) is bool, msg)
        elif t == "int":
            check(type(v) is int and s["min"] <= v <= s["max"], msg)
        else:
            check(
                isinstance(v, str)
                and len(v) <= 1024
                and "$" not in v
                and "%" not in v
                and v.isprintable(),
                msg,
            )
            v = v.strip()
            if not v and t == "optional":
                continue
            check(v, msg)
            if t == "choice":
                check(v in s["choices"], msg)
            if t in ("list", "cidrs"):
                v = [item.strip() for item in v.split(",")]
                check(all(v), msg)
            if t in ("cidr", "cidrs"):
                try:
                    for ip in v if isinstance(v, list) else [v]:
                        ipaddress.IPv4Network(ip)
                except ValueError:
                    check(False, msg)
        result[k] = v
    return result


def render(spec, gcp_project):
    p = spec.product_info()
    cloud = p["cloud"]
    provider, source, version = PROVIDERS[cloud]
    conf = {"region": spec.region}
    if cloud == "gcp":
        conf["project"] = gcp_project
    check(not spec.apm or (spec.product.endswith(".k8s") and not spec.external), "仅新建集群可附带 APM")
    check(not spec.apps or (p["category"] == "server" and not spec.external), "仅新建服务器可安装中间件")
    check(
        not (spec.security or spec.machine) or (p["category"] == "server" and not spec.external),
        "联建配置仅支持新建服务器",
    )
    check(all(a.port != 22 for a in spec.apps), "主机 22 端口保留给 SSH")
    fields = p["fields"].copy()
    if spec.security:
        for key in ("security_groups", "vpc_security_group_ids"):
            fields.pop(key, None)
    rule_list(spec)
    script = bootstrap(spec.apps, set(spec.security.sources) if spec.security else set())
    a = normalize(fields, spec.params)
    name = spec.name
    kind = p["type"]
    if kind == "aws_lb_listener":
        check((a["protocol"] in ("HTTPS", "TLS")) == bool(a.get("certificate_arn")), "证书与协议不匹配")
        a["default_action"] = [{"type": "forward", "target_group_arn": a.pop("target")}]
    elif kind == "alicloud_slb_listener":
        check((a["protocol"] == "https") == bool(a.get("server_certificate_id")), "证书与协议不匹配")
        check(a["bandwidth"] != 0, "带宽不能为 0")
        a["description"] = name
    elif kind in ("aws_vpc", "aws_subnet", "aws_instance"):
        a["tags"] = {"Name": name}
    elif kind == "aws_db_instance":
        a.update(
            identifier=name,
            manage_master_user_password=True,
            publicly_accessible=False,
            storage_encrypted=True,
            deletion_protection=True,
        )
    elif kind == "aws_eks_node_group":
        scale = {k: a.pop(k) for k in ("min_size", "max_size", "desired_size")}
        check(scale["min_size"] <= scale["desired_size"] <= scale["max_size"], "节点范围错误")
        a.update(node_group_name=name, scaling_config=[scale])
    elif kind.startswith("alicloud_"):
        key = {
            "alicloud_vpc": "vpc_name",
            "alicloud_vswitch": "vswitch_name",
            "alicloud_db_instance": "instance_name",
            "alicloud_instance": "instance_name",
            "alicloud_slb_load_balancer": "load_balancer_name",
            "alicloud_cs_kubernetes_node_pool": "node_pool_name",
        }.get(kind, "name")
        a[key] = name
    else:
        a["name"] = name
    if kind == "aws_instance":
        a["root_block_device"] = [
            dict(volume_size=a.pop("disk"), volume_type=a.pop("volume"), encrypted=True)
        ]
    if kind == "aws_vpc":
        check(a["enable_dns_support"] or not a["enable_dns_hostnames"], "DNS 主机名需要 DNS 解析")
    if kind == "aws_lb":
        check(
            len(name) <= 32 and (len(a["subnets"]) >= 2 or a["load_balancer_type"] == "network"),
            "检查 LB 名称长度和跨区子网",
        )
    if kind == "alicloud_slb_load_balancer":
        check(a["address_type"] != "intranet" or a.get("vswitch_id"), "内网需要交换机")
    if kind == "aws_eks_cluster":
        vpc = {
            k: a.pop(k)
            for k in [
                "subnet_ids",
                "security_group_ids",
                "endpoint_public_access",
                "endpoint_private_access",
            ]
        }
        check(
            len(set(vpc["subnet_ids"])) >= 2
            and (vpc["endpoint_public_access"] or vpc["endpoint_private_access"]),
            "EKS 需要两个子网及可用端点",
        )
        a["vpc_config"] = [vpc]
    if kind == "google_compute_instance":
        a["boot_disk"] = [
            {"initialize_params": [dict(image=a.pop("image"), size=a.pop("disk"), type=a.pop("volume"))]}
        ]
        nic = dict(subnetwork=a.pop("subnetwork"))
        if a.pop("public"):
            nic["access_config"] = [{}]
        a["network_interface"] = [nic]
    if kind == "google_container_cluster":
        a["node_config"] = [dict(machine_type=a.pop("machine_type"), disk_size_gb=a.pop("disk_size_gb"))]
        a["release_channel"] = [dict(channel=a.pop("channel"))]
        a["ip_allocation_policy"] = [{}]
    if kind == "google_compute_region_backend_service":
        a["load_balancing_scheme"] = "INTERNAL"
        a["backend"] = [{"group": g, "balancing_mode": "CONNECTION"} for g in a.pop("groups")]
    if kind == "google_compute_forwarding_rule":
        check(
            len(a["ports"]) <= 5
            and all(re.fullmatch("[0-9]{1,5}", v) and 1 <= int(v) <= 65535 for v in a["ports"]),
            "端口错误",
        )
        a["load_balancing_scheme"] = "INTERNAL"
    if kind == "google_sql_database_instance":
        settings = {
            k: a.pop(k)
            for k in ["tier", "disk_size", "disk_type", "availability_type", "disk_autoresize"]
        }
        settings["ip_configuration"] = [
            dict(ipv4_enabled=False, private_network=a.pop("private_network"))
        ]
        backup = {"enabled": True}
        if a["database_version"].startswith("MYSQL"):
            backup["binary_log_enabled"] = True
        settings["backup_configuration"] = [backup]
        a["settings"] = [settings]
        a["region"] = spec.region
    check(not spec.agent_pool or spec.agent, "自动调度需要指定 Worker 所属网络")
    check(bool(spec.agent) == bool(spec.agent_vpc), "Worker 与 VPC 必须同时指定")
    if script and not spec.agent:
        a["metadata_startup_script" if cloud == "gcp" else "user_data"] = script
    a["lifecycle"] = {"prevent_destroy": True}
    config = {
        "terraform": {"required_providers": {provider: dict(source=source, version=version)}},
        "provider": {provider: conf},
        "resource": {kind: {"managed": a}},
    }
    if spec.foundation:
        check(spec.product == cloud + ".network" and not spec.external, "网络基座仅适用于新建 VPC")
        build(config, spec, a)
    if spec.machine:
        customize(config, spec, a)
    if spec.security:
        attach(config, spec, a)
    if spec.agent:
        check(
            spec.connection and spec.apps and not spec.external and p["category"] == "server",
            "VPC Worker 仅支持已绑定连接的新主机中间件部署",
        )
        if spec.security:
            check(
                any(
                    r.protocol == "tcp" and r.port <= 22 <= (r.end or r.port)
                    for r in spec.security.custom
                ),
                "VPC Worker 部署需在专属组添加 Worker 来源的 TCP 22 规则",
            )
        if cloud == "aws":
            data = {"aws_subnet": {"selected": {"id": a["subnet_id"]}}}
            condition = 'data.aws_subnet.selected.vpc_id == "' + spec.agent_vpc + '"'
        elif cloud == "ali":
            data = {"alicloud_vswitches": {"selected": {"ids": [a["vswitch_id"]]}}}
            condition = (
                'data.alicloud_vswitches.selected.vswitches[0].vpc_id == "' + spec.agent_vpc + '"'
            )
        else:
            subnet = a["network_interface"][0]["subnetwork"]
            check(re.fullmatch("[a-z][a-z0-9-]{0,62}", subnet), "VPC Worker 请使用本项目的 GCP 子网短名")
            data = {"google_compute_subnetwork": {"selected": {"name": subnet, "region": spec.region}}}
            condition = (
                'endswith(data.google_compute_subnetwork.selected.network, "/global/networks/'
                + spec.agent_vpc
                + '")'
            )
        config.setdefault("data", {}).update(data)
        a["lifecycle"]["precondition"] = [
            dict(condition="${" + condition + "}", error_message="所选子网不属于该 Worker 的 VPC")
        ]
    return config
