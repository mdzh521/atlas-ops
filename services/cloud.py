import uuid

import psycopg
from fastapi import Depends, HTTPException

from . import (
    agents,
    billing,
    changes,
    host_apps,
    leadership,
    messages,
    monitor,
    projects,
    run_schedules,
    runbooks,
)
from .catalog import PRODUCTS, Spec, render
from .common import ROOT, Model, allowed, audit, check, db, identity, require, service
from .connections import connection_for, router
from .firewall import PROFILES, Firewall, Machine, group_name, rule_list
from .foundation import Foundation
from .inventory import router as inventory_router
from .ipam import enforce_ranges, inspect, matching_key
from .limits import enforce, policy
from .middleware import APPS, App
from .pools import router as pools_router
from .scanners import SUPPORTED
from .state import location
from .store import GCP, LIVE, asset, enqueue, linked_subnets, locked_routes, public

app = service("cloud")


@app.get("/worker-status")
def worker_status(u=Depends(identity)):
    check(u["admin"], "仅管理员可查看中心执行节点", 403)
    return leadership.status(ROOT)


app.include_router(billing.router)
app.include_router(changes.router)
app.include_router(messages.router)
app.include_router(runbooks.router)
app.include_router(run_schedules.router)
app.include_router(projects.router)
app.include_router(monitor.router)
app.include_router(agents.router)
app.include_router(host_apps.router)
app.include_router(router)
app.include_router(inventory_router)
app.include_router(pools_router)


def ensure_access(u, s, op):
    require(u, op, **s.scope())
    check(s.connection or not LIVE or u["admin"], "默认云身份仅供管理员执行，请选择已授权的云账号", 403)
    if s.apm and op in ("plan", "apply"):
        check(u["admin"], "集群附加组件需要管理员", 403)
    if s.agent and op in ("plan", "apply"):
        with db("cloud") as c:
            agents.route(c, s, u)
    if (s.security or s.foundation) and op in ("plan", "apply"):
        require(u, "firewall", **s.scope())


def target(s):
    connection = connection_for(s)
    return (True, connection["gcp"], connection) if connection else (LIVE, GCP, None)


@app.get("/catalog")
def catalog(u=Depends(identity)):
    return dict(
        discoverable=sorted(SUPPORTED),
        products=PRODUCTS,
        apps=APPS,
        profiles=PROFILES,
        live=LIVE,
        gcp=GCP,
    )


@app.post("/preview")
def preview(b: Spec, u=Depends(identity)):
    ensure_access(u, b, "import" if b.external else "plan")
    _, project, _ = target(b)
    return render(b, project or "preview-project")


@app.post("/review")
def review(b: Spec, u=Depends(identity)):
    ensure_access(u, b, "import" if b.external else "plan")
    live, project, connection = target(b)
    cfg = render(b, project or "preview-project")
    addresses = [k + "." + n for k, v in cfg["resource"].items() for n in v]
    warnings = []
    if b.apm:
        warnings.append(
            "集群创建后等待管理员将资产 ID 绑定到可信 kubeconfig 上下文，再自动安装 OpenTelemetry。需可调度节点。"
        )
    if any(a.metrics or a.collect_logs for a in b.apps):
        warnings.append("将安装本机采集定时器。仅使用 VPC Worker 时回传，日志可能包含敏感信息。")
    rules = rule_list(b)
    if connection:
        with db("cloud") as c:
            limits = policy(c, b.connection)
        rate = limits.rates.get(b.scope()["category"])
        if rate:
            warnings.append(
                f"内部月度估算单价 {rate / 100:.2f} {limits.currency}，按一条主资源记录计，不含云厂商实时计价。"
            )
    if not live:
        warnings.append("当前选择仅在本地预览，未连接云端。")
    ipam = []
    if b.foundation:
        with db("cloud") as c:
            if b.foundation.reservation:
                enforce_ranges(c, b, "plan", matching_key(c, b), u)
                warnings.append("提交后预留将绑定该资产，包括保存本地预览。绑定后不会自动释放。")
            ipam = inspect(c, b)
        if any(x["conflict"] for x in ipam):
            warnings.append("IPAM 检测到登记网段重叠，严格模式将阻止提交。")
        if b.foundation.acl_rules:
            warnings.append("网络 ACL 无状态，未匹配流量默认拒绝。请逐方向核对回程端口。")
        if any(r.target == "peer" for r in b.foundation.routes):
            warnings.append("仅申请同账号同区域 AWS 对等连接。对端接受和配置回程路由之前，连接不可用。")
        warnings.append(
            "整套网络按一条主资产登记。NAT、公网 IP、接口端点及流量可能分别计费。首次应用后只允许追加路由。"
        )
        if b.foundation.nat == "shared" and b.product == "aws.network":
            warnings.append("共享 NAT 使用首个公有子网，其他可用区可能产生跨区流量费。")
        if "s3" in b.foundation.endpoints and not b.foundation.bucket:
            warnings.append("S3 网关端点未限制桶名，请核对 IAM 与桶策略。")
    if b.security:
        if any(x["source"] == "0.0.0.0/0" for x in rules):
            warnings.append("Web 入口对所有 IPv4 地址开放。")
        warnings.append("规则仅控制入站，默认允许出站。请同时核对 VPC 其他防火墙策略。")
    if b.agent:
        warnings.append(
            "中间件由 VPC Worker 通过私网部署，请确保允许该节点的 SSH、预置主机密钥并具备镜像源访问能力。"
        )
    elif b.apps:
        warnings.append("需要 Ubuntu / Debian、启动代理和外网出口。请确认规格可容纳组件的 CPU 与内存。")
    if b.machine and b.machine.data_disk_gb:
        warnings.append("数据盘按容量单独计费，创建后仍需在来宾机内分区和挂载。")
    if b.external:
        warnings.append("首次纳管只读取指定对象。纳管后的变更需单独生成并应用计划。")
    return dict(
        live=live,
        account=connection["account"] if connection else "",
        resources=addresses,
        ipam=ipam,
        group=group_name(b) if b.security else "",
        rules=rules,
        warnings=warnings,
        dual=bool(connection and connection["dual"]),
    )


@app.get("/assets")
def listing(u=Depends(identity)):
    with db("cloud") as c:
        return [
            public(r)
            for r in c.execute("SELECT * FROM assets ORDER BY updated DESC")
            if allowed(u, "view", **Spec.model_validate_json(r["spec"]).scope())
        ]


@app.get("/assets/{key}")
def detail(key: str, u=Depends(identity)):
    with db("cloud") as c:
        row, s = asset(c, key)
        require(u, "view", **s.scope())
        return dict(
            **public(row),
            addon=(c.execute("SELECT state FROM addons WHERE asset=?", (key,)).fetchone() or [None])[0],
            deployment=agents.status(c, key),
            middleware_request=host_apps.request(c, key),
            installed=host_apps.installed(c, key),
            host_vpc=host_apps.network(c, row, s),
            backend=location(c, key),
            locked_routes=locked_routes(c, key),
            jobs=[
                dict(j)
                for j in c.execute(
                    "SELECT * FROM jobs WHERE asset=? ORDER BY created DESC LIMIT 100", (key,)
                )
            ],
        )


def validate(b):
    live, project, _ = target(b)
    check(not live or b.scope()["cloud"] != "gcp" or project, "请设置 ATLAS_GCP_PROJECT")
    render(b, project or "preview-project")
    return live


@app.post("/assets")
def create(b: Spec, u=Depends(identity)):
    op = "import" if b.external else "plan"
    ensure_access(u, b, op)
    live = validate(b)
    key = uuid.uuid4().hex
    try:
        with db("cloud") as c:
            c.lock()
            if b.external:
                check(
                    b.external not in linked_subnets(c, b.product, b.region), "子网已由网络基座管理", 409
                )
            if b.product == "gcp.network" and b.external:
                check(
                    not c.execute(
                        "SELECT 1 FROM assets WHERE product=? AND external=?", (b.product, b.external)
                    ).fetchone(),
                    "全局网络已登记",
                    409,
                )
            c.execute(
                "INSERT INTO assets(id,spec,name,product,region,project,environment,external) VALUES(?,?,?,?,?,?,?,?)",
                (
                    key,
                    b.model_dump_json(),
                    b.name,
                    b.product,
                    b.region,
                    b.project,
                    b.environment,
                    b.external,
                ),
            )
            enforce_ranges(c, b, op, key, u, bind=True)
            enforce(c, key, b, op)
            job = enqueue(c, key, u["name"], op, live)
    except psycopg.IntegrityError:
        raise HTTPException(409, "同名资源或相同导入 ID 已登记")
    audit(
        u["name"],
        "cloud." + op,
        dict(id=key, reservation=b.foundation.reservation if b.foundation else "", **b.scope()),
    )
    return dict(id=key, job=job)


class Command(Model):
    foundation: Foundation | None = None
    plan: str = ""
    order: str = ""
    comment: str = ""
    security: Firewall | None = None
    machine: Machine | None = None
    connection: str | None = None
    params: dict | None = None
    apps: list[App] | None = None


@app.post("/assets/{key}/{op}")
def command(key: str, op: str, b: Command, u=Depends(identity)):
    check(op in ("plan", "apply", "refresh", "import"), "操作无效")
    with db("cloud") as c:
        c.lock()
        row, s = asset(c, key)
        require(u, op, **s.scope())
        monitor.idle(c, key)
        check(row["state"] not in ("running", "queued"), "已有任务执行中", 409)
        if s.agent or host_apps.request(c, key):
            d = agents.status(c, key)
            check(
                not d or d["state"] not in ("queued", "reserved", "running"),
                "请先核对正在部署的中间件任务",
                409,
            )
        if b.connection is not None:
            check(
                op in ("plan", "import")
                and not s.connection
                and not LIVE
                and row["state"] == "preview"
                and row["facts"] == "{}"
                and b.connection,
                "仅本地预览可绑定账号",
                409,
            )
            s.connection = b.connection
        live, _, conn = target(s)
        if op == "apply":
            if conn and conn["dual"]:
                latest = c.execute(
                    "SELECT actor FROM jobs WHERE asset=? AND state='planned' ORDER BY created DESC LIMIT 1",
                    (key,),
                ).fetchone()
                check(
                    latest and latest["actor"] != u["name"], "该账号要求由另一名获授权人员批准应用", 403
                )
            check(
                live and row["state"] == "planned" and b.plan and row["plan"] == b.plan,
                "计划不可用，请重新生成",
                409,
            )
        if op == "refresh":
            check(live and row["facts"] != "{}", "尚无已纳管状态")
        if op == "import":
            check(s.external and row["facts"] == "{}", "不允许重复导入")
        if op == "plan":
            check(not s.external or row["facts"] != "{}", "请先完成纳管")
        if b.order or b.comment:
            check(op == "apply" and len(b.comment) <= 500, "审批参数无效")
        if b.model_fields_set - {"plan", "order", "comment"}:
            check(op in ("plan", "import"), "只允许修改计划参数")
            if (
                s.foundation
                and b.params is not None
                and (
                    row["facts"] != "{}"
                    or c.execute(
                        "SELECT 1 FROM jobs WHERE asset=? AND operation='apply'", (key,)
                    ).fetchone()
                )
            ):
                check(s.params == b.params, "已应用基座的 VPC 配置已锁定", 409)
            if "foundation" in b.model_fields_set:
                check(
                    (s.foundation.reservation if s.foundation else "")
                    == (b.foundation.reservation if b.foundation else ""),
                    "仅创建时可绑定预留，已有绑定不可更改",
                    409,
                )
                if s.foundation:
                    require(u, "firewall", **s.scope())
                if (
                    row["facts"] != "{}"
                    or c.execute(
                        "SELECT 1 FROM jobs WHERE asset=? AND operation='apply'", (key,)
                    ).fetchone()
                ):
                    count = locked_routes(c, key)
                    old = s.foundation
                    new = b.foundation
                    check(
                        new == old
                        or (
                            old
                            and new
                            and old.model_copy(update={"routes": new.routes}) == new
                            and new.routes[:count] == old.routes[:count]
                        ),
                        "已提交应用的网络仅允许追加路由",
                        409,
                    )
                s.foundation = b.foundation
            if "security" in b.model_fields_set:
                if s.security:
                    require(u, "firewall", **s.scope())
                if row["facts"] != "{}":
                    check(
                        bool(s.security) == bool(b.security)
                        and (not s.security or set(s.security.sources) == set(b.security.sources)),
                        "已建主机只能调整授权来源，不可切换绑定模式或监听范围",
                        409,
                    )
                s.security = b.security
            if "machine" in b.model_fields_set:
                if row["facts"] != "{}" and s.machine and s.machine.data_disk_gb:
                    check(
                        b.machine
                        and b.machine.data_disk_gb >= s.machine.data_disk_gb
                        and s.machine.disk_class == b.machine.disk_class,
                        "已建数据盘不可移除、缩容或更换类型",
                        409,
                    )
                s.machine = b.machine
            if b.params is not None:
                s.params = b.params
            if b.apps is not None:
                check(row["facts"] == "{}" or s.apps == b.apps, "初始化完成后不支持直接更改组件", 409)
                s.apps = b.apps
            c.execute("UPDATE assets SET spec=? WHERE id=?", (s.model_dump_json(), key))
        ensure_access(u, s, op)
        validate(s)
        if s.foundation and op == "apply":
            c.execute(
                "INSERT INTO route_locks VALUES (?,?) ON CONFLICT (asset) DO UPDATE SET count=excluded.count",
                (key, len(s.foundation.routes)),
            )
        enforce_ranges(c, s, op, key, u)
        enforce(c, key, s, op)
        job = enqueue(c, key, u["name"], op, live)
        if op == "apply":
            if b.order:
                require(u, "view", **s.scope())
            changes.approve(c, row, u, b, bool(conn and conn["dual"]), job)
    audit(u["name"], "cloud." + op, dict(id=key, job=job, order=b.order))
    return {"job": job}
