"""Single worker per data directory. Serialize claims and never replay interrupted writes."""

import hashlib
import json
import os
import signal
import subprocess
import time

import psycopg
from fastapi import HTTPException

from . import agents, inventory, leadership, monitor
from . import state as state_store
from .catalog import render
from .common import ROOT, allowed, audit, db, principal
from .connections import connection_for, env_for, runtime, verify_once
from .firewall import RULE_TYPES
from .ipam import enforce_ranges
from .probe import HEARTBEAT_GRACE
from .store import GCP, LIVE, asset, linked_subnets

TF_TIMEOUT = 4500
heartbeat_enabled = False
leader_lock = None


def pulse(extra=0):
    if heartbeat_enabled:
        tmp = ROOT / "worker.deadline.tmp"
        tmp.write_text(str(time.monotonic() + HEARTBEAT_GRACE + extra))
        tmp.replace(ROOT / "worker.deadline")


def tf(path, *args):
    cache = ROOT / "plugins"
    cache.mkdir(exist_ok=True)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("ATLAS_", "TF_CLI_ARGS", "TF_DATA_DIR", "TF_WORKSPACE", "TF_VAR_"))
    }
    if runtime.get() is not None:
        env = {
            k: v
            for k, v in env.items()
            if not k.startswith(
                ("AWS_", "GOOGLE_", "GCLOUD_", "ALICLOUD_", "ALIBABA_CLOUD_", "CLOUDSDK_", "TF_LOG")
            )
        }
        env.update(runtime.get())
        env["AWS_EC2_METADATA_DISABLED"] = "true"
    env.update(TF_PLUGIN_CACHE_DIR=str(cache), TF_IN_AUTOMATION="1")
    pulse(TF_TIMEOUT)
    try:
        p = subprocess.run(
            ["terraform", *args],
            cwd=path,
            env=env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=TF_TIMEOUT,
            pass_fds=() if leader_lock is None else (leader_lock.fileno(),),
        )
    except FileNotFoundError:
        raise RuntimeError("未安装 Terraform")
    except subprocess.TimeoutExpired:
        raise RuntimeError("Terraform 超时，请先核对云端资源和状态锁，勿直接重试")
    finally:
        pulse()
    if p.returncode:
        (path / "failure.log").write_text(p.stderr)
        raise RuntimeError(f"terraform {args[0]} 执行失败，详细诊断位于私有工作目录的 failure.log")
    return p.stdout


def summary(path):
    data = json.loads(tf(path, "show", "-json"))
    resources = data.get("values", {}).get("root_module", {}).get("resources", [])
    if not resources:
        raise RuntimeError("未找到远端资源，请检查控制台")
    primary = next((r for r in resources if r.get("name") == "managed"), None)
    if not primary and len(resources) == 1 and "address" not in resources[0]:
        primary = resources[0]
    if not primary:
        raise RuntimeError("主资源不存在，保留附属资源状态以便排查")
    attrs = primary["values"]
    facts = {
        k: attrs[k]
        for k in (
            "id",
            "arn",
            "name",
            "private_ip",
            "vpc_id",
            "subnet_id",
            "vswitch_id",
            "public_ip",
            "address",
            "endpoint",
            "status",
            "self_link",
            "connection_name",
            "cluster_id",
            "instance_name",
            "cidr_block",
            "instance_type",
        )
        if isinstance(attrs.get(k), str)
    }

    if attrs.get("network_interface"):
        nic = attrs["network_interface"][0]
        if nic.get("network"):
            facts["network"] = nic["network"]
        if nic.get("network_ip"):
            facts["private_ip"] = nic["network_ip"]
        if nic.get("access_config"):
            facts["public_ip"] = nic["access_config"][0].get("nat_ip")
    for resource in resources:
        if (
            resource.get("type") == "aws_subnet"
            and resource.get("mode") == "data"
            and resource["values"].get("id") == facts.get("subnet_id")
        ):
            facts["vpc_id"] = resource["values"].get("vpc_id", "")
    linked = [
        {"address": r.get("address"), "id": r["values"].get("id")}
        for r in resources
        if r is not primary and r.get("mode") == "managed"
    ]
    if linked:
        facts["related"] = linked
    return facts


def changes(doc):
    result = []
    for r in doc.get("resource_changes", []):
        change = r["change"]
        actions = change["actions"]
        if r.get("mode") == "data":
            continue
        if "delete" in actions and not (
            r.get("type") in RULE_TYPES and r.get("name", "").startswith("in_")
        ):
            raise RuntimeError("已阻止删除或替换资源")
        before, after = change.get("before") or {}, change.get("after") or {}
        fields = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        visible = {
            "instance_type",
            "cidr_ipv4",
            "route_table_id",
            "gateway_id",
            "vpc_peering_connection_id",
            "peer_vpc_id",
            "transit_gateway_id",
            "next_hop_ip",
            "dest_range",
            "priority",
            "rule_number",
            "rule_action",
            "egress",
            "subnet_ids",
            "network_acl_id",
            "destination_cidr_block",
            "destination_cidrblock",
            "nat_gateway_id",
            "nexthop_id",
            "route_table_ids",
            "service_name",
            "route_tables",
            "availability_zone",
            "zone_id",
            "ip_cidr_range",
            "security_groups",
            "vpc_security_group_ids",
            "security_group_id",
            "disable_api_termination",
            "deletion_protection",
            "private_ip",
            "associate_public_ip_address",
            "internet_max_bandwidth_out",
            "from_port",
            "to_port",
            "source_ranges",
            "port_range",
            "cidr_ip",
            "target_tags",
            "allow",
            "machine_type",
            "instance_class",
            "cidr_block",
            "mtu",
            "version",
            "engine_version",
            "allocated_storage",
            "disk_size",
            "instance_storage",
            "desired_size",
            "port",
            "protocol",
            "ip_protocol",
            "internal",
            "multi_az",
            "subnet_id",
            "vswitch_id",
            "vpc_id",
            "name",
            "database_version",
            "initial_node_count",
            "backup_retention_period",
        }
        details = {k: {"from": before.get(k), "to": after.get(k)} for k in fields if k in visible}
        result.append(
            {"address": r["address"], "actions": actions, "fields": fields, "details": details}
        )
    return result


def run(job, row, s):
    op = job["operation"]
    conn = connection_for(s)
    live = bool(conn) or LIVE
    if bool(job["live"]) != live:
        raise RuntimeError("执行模式已变更，请重新提交任务")
    with db("iam") as iam:
        actor = principal(iam, job["actor"])
    if not actor or not allowed(actor, op, **s.scope()):
        raise RuntimeError("账号已停用或操作权限已撤销")
    if live and not conn and not actor["admin"]:
        raise RuntimeError("默认云身份仅供管理员执行")
    if (
        (s.security or s.foundation)
        and op in ("plan", "apply")
        and not allowed(actor, "firewall", **s.scope())
    ):
        raise RuntimeError("安全组权限已撤销")
    if s.apm and op in ("plan", "apply") and not actor["admin"]:
        raise RuntimeError("集群附加组件需要管理员")
    if s.agent and op in ("plan", "apply"):
        with db("cloud") as c:
            agents.route(c, s, actor)
    if s.scope()["category"] == "network":
        with db("cloud") as c:
            enforce_ranges(c, s, op, row["id"])
    if conn:
        runtime.set(env_for(conn))
    project = conn["gcp"] if conn else GCP
    config = render(s, project or "preview-project")
    if not live:
        if op not in ("plan", "import"):
            raise RuntimeError("本地模式禁止云操作")
        return (
            "preview",
            {"mode": "仅本地渲染，未连接云端", "target": s.product_info()["type"], "operation": op},
            None,
            None,
        )
    if s.scope()["cloud"] == "gcp" and not project:
        raise RuntimeError("缺少 GCP 项目")
    path = ROOT / "states" / row["id"]
    path.mkdir(parents=True, exist_ok=True)
    remote, has_state = state_store.prepare(path, row, config)
    plan = path / "saved.plan"
    main = path / "main.tf.json"
    encoded = json.dumps(config, sort_keys=True).encode()
    if op == "apply":
        if (
            not row["plan"]
            or main.read_bytes() != encoded
            or hashlib.sha256(plan.read_bytes()).hexdigest() != row["plan"]
            or time.time() - plan.stat().st_mtime > 3600
        ):
            raise RuntimeError("计划失效")
        tf(path, "apply", "-no-color", "-input=false", plan.name)
        return "managed", {"message": "已应用保存的计划"}, summary(path), None
    if op == "monitor" and not has_state:
        raise RuntimeError("缺少状态")
    main.write_bytes(encoded)
    tf(path, "init", "-no-color", "-input=false", *(["-reconfigure"] if remote else []))
    tf(path, "validate", "-no-color")
    if op == "monitor":
        return drift(path)
    if op == "import":
        with db("cloud") as c:
            if s.external in linked_subnets(c, s.product, s.region):
                raise RuntimeError("该子网已由网络基座管理")
        addr = s.product_info()["type"] + ".managed"
        if not has_state or addr not in tf(path, "state", "list").splitlines():
            tf(path, "import", "-input=false", "-no-color", addr, s.external)
        return "managed", {"message": "资源已导入，未修改远端配置"}, summary(path), None
    if op == "refresh":
        tf(path, "apply", "-refresh-only", "-auto-approve", "-input=false", "-no-color")
        return "managed", {"message": "已同步云端状态"}, summary(path), None
    tf(path, "plan", "-no-color", "-input=false", "-out=" + plan.name)
    diff = changes(json.loads(tf(path, "show", "-json", plan.name)))
    known = {x["address"] for x in json.loads(row["facts"]).get("related", [])}

    def new_route(address):
        return (
            s.foundation
            and address not in known
            and address.startswith(
                (
                    "aws_route.net_custom_",
                    "aws_vpc_peering_connection.net_vpc-",
                    "alicloud_route_entry.net_custom_",
                    "google_compute_route.net_custom_",
                )
            )
        )

    if (s.external or row["external"]) and any(
        "create" in d["actions"]
        and not new_route(d["address"])
        and (s.foundation or d["address"].endswith(".managed"))
        for d in diff
    ):
        raise RuntimeError("原对象缺失，禁止自动重建")
    return "planned", {"changes": diff}, None, hashlib.sha256(plan.read_bytes()).hexdigest()


def drift(path):
    out = path / "drift.plan"
    try:
        tf(path, "plan", "-refresh-only", "-no-color", "-input=false", "-out=" + out.name)
        doc = json.loads(tf(path, "show", "-json", out.name))
        if doc.get("errored") or doc.get("complete") is False:
            raise RuntimeError("检测不完整")
        result = []
        for item in doc.get("resource_drift", []):
            change = item["change"]
            if item["mode"] != "managed" or change["actions"] == ["no-op"]:
                continue
            before, after = change.get("before") or {}, change.get("after") or {}
            fields = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
            result.append(" · ".join([item["address"], "/".join(change["actions"]), ", ".join(fields)]))
        return result
    finally:
        out.unlink(missing_ok=True)


def monitor_once():
    with db("cloud") as c:
        c.lock()
        monitor.tick(c)
        task = monitor.claim(c)
        if not task:
            return False
        p, row, s = task
    token = runtime.set(None)
    try:
        result = run(dict(operation="monitor", actor=p["actor"], live=True), row, s)
        state = "alert" if result else "ok"
    except Exception:
        state, result = "failed", ["检测失败，请核对云连接、状态后端和 Worker 私有日志"]
    finally:
        runtime.reset(token)
    with db("cloud") as c:
        monitor.finish(c, row["id"], "drift", state, result)
    audit(p["actor"], "monitor.drift." + state, row["id"])
    return True


def once():
    with db("cloud") as c:
        c.lock()
        job = c.execute(
            "SELECT * FROM jobs WHERE state='queued' ORDER BY created,ordinal LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if not job:
            return False
        key = job["asset"]
        c.execute("UPDATE jobs SET state='running' WHERE id=?", (job["id"],))
        c.execute("UPDATE assets SET state='running' WHERE id=?", (key,))
        try:
            row, s = asset(c, key)
        except (HTTPException, ValueError):
            c.execute(
                "UPDATE jobs SET state='failed',finished=?,result=? WHERE id=?",
                (
                    time.time(),
                    json.dumps(
                        {"error": "资产不存在或配置无法读取，请核对后重新提交"}, ensure_ascii=False
                    ),
                    job["id"],
                ),
            )
            c.execute("UPDATE assets SET state='failed',plan=NULL WHERE id=?", (key,))
            return True
    token = runtime.set(None)
    try:
        state, result, facts, plan = run(job, row, s)
    except Exception as e:
        state, result, facts, plan = (
            "failed",
            {
                "error": e.detail
                if isinstance(e, HTTPException)
                else str(e)
                if isinstance(e, RuntimeError)
                else type(e).__name__
            },
            None,
            None,
        )
    finally:
        runtime.reset(token)
    with db("cloud") as c:
        try:
            with c.transaction():
                c.execute(
                    "UPDATE assets SET state=?,updated=?,facts=coalesce(?,facts),plan=?,external=? WHERE id=?",
                    (
                        state,
                        time.time(),
                        json.dumps(facts) if facts else None,
                        plan,
                        row["external"] or (facts or {}).get("id", ""),
                        key,
                    ),
                )
                if state == "managed" and s.apm and job["operation"] == "apply":
                    c.execute(
                        "INSERT INTO addons VALUES(?,?,'waiting',?) ON CONFLICT DO NOTHING",
                        (key, job["actor"], time.time()),
                    )
                if state == "managed" and s.agent and job["operation"] == "apply":
                    agents.enqueue(c, key, s, job["actor"])
        except psycopg.IntegrityError:
            state, result = "failed", {"error": "资源 ID 已被其他记录占用，请核对状态"}
            c.execute("UPDATE assets SET state='failed',plan=NULL WHERE id=?", (key,))
        c.execute(
            "UPDATE jobs SET state=?,finished=?,result=? WHERE id=?",
            (state, time.time(), json.dumps(result, ensure_ascii=False), job["id"]),
        )
    audit(job["actor"], "worker." + state, {"job": job["id"], "asset": key})
    return True


def recover():
    with db("cloud") as c:
        c.lock()
        c.execute(
            "UPDATE jobs SET state='failed',finished=?,result=? WHERE state='running'",
            (time.time(), json.dumps({"error": "任务中断，请人工核对状态"}, ensure_ascii=False)),
        )
        c.execute("UPDATE assets SET state='failed',plan=NULL WHERE state='running'")
        c.execute("UPDATE scans SET state='queued' WHERE state='running'")
        c.execute(
            "UPDATE connections SET status='failed',message='验证中断，请重试' WHERE status='checking'"
        )
        for (key,) in c.execute(
            "SELECT asset FROM probes WHERE kind='drift' AND state='running'"
        ).fetchall():
            monitor.finish(c, key, "drift", "failed", ["执行中断"])


def run_next(queues, start, draining):
    for offset in range(len(queues)):
        if draining():
            break
        index = (start + offset) % len(queues)
        if queues[index]():
            return (index + 1) % len(queues), True
    return start, False


if __name__ == "__main__":
    # As PID 1 in a container the worker must handle SIGTERM explicitly.
    stopping = False

    def drain(signum, frame):
        global stopping
        stopping = True

    signal.signal(signal.SIGTERM, drain)
    signal.signal(signal.SIGINT, drain)
    with leadership.elected(ROOT, lambda: stopping) as leader_lock:
        if leader_lock is None or stopping:
            raise SystemExit
        recover()
        heartbeat_enabled = True
        queues = (lambda: verify_once(tf), once, lambda: inventory.once(tf), monitor_once)
        start = 0
        next_pulse = 0
        while not stopping:
            if time.monotonic() >= next_pulse:
                pulse()
                next_pulse = time.monotonic() + 10
            start, worked = run_next(queues, start, lambda: stopping)
            if not worked:
                time.sleep(1)
