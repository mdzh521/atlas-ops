"""kubectl adapter restricted to operator-configured contexts and API types."""

import asyncio
import json
import logging
import os
import re
import subprocess
import time
from contextlib import asynccontextmanager

import yaml
from fastapi import Depends, HTTPException
from pydantic import Field

from . import cluster_history as archive
from . import cluster_import, observability
from .common import Model, allowed, audit, check, db, identity, require, service


def clean_history():
    with db("cluster") as c:
        archive.purge(c)


@asynccontextmanager
async def lifetime(app):
    async def process():
        while True:
            try:
                await asyncio.to_thread(clean_history)
                await asyncio.to_thread(observability.reconcile, kube, CLUSTERS)
            except Exception:
                logging.exception("APM reconciliation failed")
            await asyncio.sleep(30)

    async def sample():
        while True:
            try:
                configs = {**await asyncio.to_thread(cluster_import.records), **CLUSTERS}
                for alias in configs:
                    try:
                        await asyncio.to_thread(collect, alias)
                    except Exception as exc:
                        logging.warning("Cluster sampling failed (%s)", type(exc).__name__)
            except Exception:
                logging.exception("Cluster inventory unavailable")
            await asyncio.sleep(60)

    sampler = asyncio.create_task(sample())
    task = asyncio.create_task(process())
    try:
        yield
    finally:
        task.cancel()
        sampler.cancel()
        await asyncio.gather(task, sampler, return_exceptions=True)


app = service("cluster")
app.router.lifespan_context = lifetime
CLUSTERS = json.loads(os.getenv("ATLAS_CLUSTERS", "{}"))
cluster_import.register(app, lambda: CLUSTERS)


def configuration(cluster):
    if cluster in CLUSTERS:
        return CLUSTERS[cluster]
    cfg = cluster_import.records().get(cluster)
    check(cfg, "未接入集群", 404)
    return cfg


TYPES = {
    "apps/v1": "Deployment StatefulSet DaemonSet ReplicaSet",
    "batch/v1": "CronJob Job",
    "v1": "Pod Service ConfigMap PersistentVolumeClaim Event ResourceQuota Node Namespace",
    "autoscaling/v2": "HorizontalPodAutoscaler",
    "networking.k8s.io/v1": "Ingress NetworkPolicy",
    "policy/v1": "PodDisruptionBudget",
    "discovery.k8s.io/v1": "EndpointSlice",
}
API = {kind: version for version, kinds in TYPES.items() for kind in kinds.split()}
GLOBAL = {"Node", "Namespace"}
ROLLOUT = {"Deployment", "DaemonSet", "StatefulSet"}
EDIT = set(API) - GLOBAL - {"Event", "ReplicaSet", "Pod", "EndpointSlice"}


def valid(value):
    check(re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,252}", value), "对象名无效")


def scope(cluster, ns, kind="", name="", *, cfg=None):
    if cfg is None:
        cfg = configuration(cluster)
    if kind in GLOBAL:
        check(ns == "_", "集群资源路径无效")
    else:
        valid(ns)
    return dict(
        project=cfg["project"],
        environment=cfg["environment"],
        cloud=cfg["cloud"],
        category="cluster",
        cluster=cluster,
        namespace=ns,
        resource=kind + "/" + name if name else "",
    )


def kube(cluster, ns, *args, data=None):
    if cluster not in CLUSTERS:
        return cluster_import.execute(cluster_import.config(cluster), ns, args, data)
    cmd = ["kubectl", "--context", CLUSTERS[cluster]["context"], "--request-timeout=20s"]
    if ns != "_":
        cmd += ["--namespace", ns]
    try:
        p = subprocess.run(cmd + list(args), text=True, input=data, capture_output=True, timeout=35)
    except (OSError, subprocess.TimeoutExpired):
        raise HTTPException(502, "kubectl 不可用或请求超时")
    if p.returncode:
        raise HTTPException(502, "Kubernetes 请求失败，请检查连接、集群 RBAC、对象名称及参数")
    return p.stdout


def metric_key(cfg):
    # Cluster-wide samples are only exposed by the admin-only endpoint.
    return archive.audience(cfg, dict(name="__cluster_sampler__", admin=True))


def collect(context):
    cfg = configuration(context)
    data = observability.snapshot(kube, context)
    if (data.get("nodes") is not None or data.get("services") is not None) and cfg == configuration(
        context
    ):
        archive.save(context, metric_key(cfg), "_", "Metrics", archive.metrics(data))
    return data


@app.get("/observe/{context}")
def observe(context: str, u=Depends(identity)):
    check(u["admin"], "集群级指标仅管理员可见", 403)
    scope(context, "default")
    cfg = configuration(context)
    key = metric_key(cfg)
    data = observability.snapshot(kube, context)
    history = archive.history(context, key, "_", "Metrics")
    if data.get("nodes") is not None or data.get("services") is not None:
        point = archive.metrics(data)
        at = time.time()
        if not history and cfg == configuration(context):
            at = archive.save(context, key, "_", "Metrics", point)
        history.insert(0, dict(at=at, **point))
    if len(history) < 200:
        history.extend(archive.history(context, archive.audience(cfg, u), "_", "Metrics"))
    data["history"] = sorted(history, key=lambda x: x["at"], reverse=True)[:200]
    return data


@app.post("/observe/{context}")
def observe_install(context: str, u=Depends(identity)):
    check(u["admin"], "集群附加组件需要管理员", 403)
    scope(context, "default")
    audit(u["name"], "cluster.apm.install", context)
    observability.install(kube, context)
    observability.mark(configuration(context).get("asset"), "submitted")
    return {"submitted": True}


@app.get("/contexts")
def contexts(u=Depends(identity)):
    result = {}
    imported = cluster_import.records()
    for k, cfg in {**imported, **CLUSTERS}.items():
        base = scope(k, "default", cfg=cfg)
        if u["admin"] or any(
            not r["deny"]
            and r.get("connection", "*") in ("*", "local")
            and all(
                r[d] in ("*", base[d])
                for d in ["project", "environment", "cloud", "category", "cluster"]
            )
            for r in u["rules"]
        ):
            result[k] = {i: base[i] for i in ["project", "environment", "cloud"]}
            if u["admin"] and cfg.get("asset"):
                result[k]["asset"] = cfg["asset"]
            if k not in CLUSTERS:
                result[k].update(namespace=cfg["namespace"], imported=True)
    return dict(clusters=result, kinds=list(API), editable=sorted(EDIT))


def compact(obj):
    m = obj["metadata"]
    s = obj.get("spec", {})
    st = obj.get("status", {})
    containers = s.get("containers", s.get("template", {}).get("spec", {}).get("containers", []))
    ready = st.get("readyReplicas", st.get("numberReady", 0))
    desired = s.get("replicas", st.get("desiredNumberScheduled"))
    state = (
        st.get("phase")
        or obj.get("reason")
        or s.get("type")
        or st.get("loadBalancer", {}).get("ingress")
        or "—"
    )
    attention = False
    kind = obj.get("kind")
    if kind == "Event":
        state = obj.get("type", "Unknown")
    if kind in ROLLOUT:
        if kind != "DaemonSet" and desired is None:
            desired = 1
        attention = desired is None or ready < desired
        state = f"{ready} / {desired}" if desired is not None else "等待调度状态"
    elif kind == "Pod":
        phase = st.get("phase", "Unknown")
        is_ready = any(
            v.get("type") == "Ready" and v.get("status") == "True" for v in st.get("conditions", [])
        )
        attention = phase != "Succeeded" and (phase != "Running" or not is_ready)
        state = {
            "Succeeded": "已完成",
            "Running": "运行中" if is_ready else "运行中 · 未就绪",
            "Pending": "等待中",
            "Failed": "失败",
        }.get(phase, phase)
    elif desired is not None:
        state = f"{ready} / {desired}"
    if obj.get("kind") == "Node":
        state = next(
            (
                "Ready" if c["status"] == "True" else "NotReady"
                for c in st.get("conditions", [])
                if c["type"] == "Ready"
            ),
            "Unknown",
        )
    extra = {}
    if kind == "Service":
        extra.update(
            ports=s.get("ports", []),
            clusterIPs=s.get("clusterIPs") or ([s["clusterIP"]] if s.get("clusterIP") else []),
            external=s.get("externalName"),
            externalIPs=s.get("externalIPs", []),
            ingress=[
                entry.get("ip") or entry.get("hostname")
                for entry in (st.get("loadBalancer") or {}).get("ingress", [])
            ],
            affinity=s.get("sessionAffinity", "None"),
            traffic=s.get("externalTrafficPolicy"),
        )
        state = (
            "Headless"
            if s.get("clusterIP") == "None" and s.get("type", "ClusterIP") == "ClusterIP"
            else s.get("type", "ClusterIP")
        )
    elif kind == "EndpointSlice":
        state = obj.get("addressType", "—")
        extra.update(
            ports=obj.get("ports", []),
            endpoints=[
                dict(
                    addresses=e.get("addresses", []),
                    ready=e.get("conditions", {}).get("ready"),
                    terminating=e.get("conditions", {}).get("terminating", False),
                    pod=ref.get("name")
                    if ref.get("kind") == "Pod"
                    and ref.get("namespace", m.get("namespace")) == m.get("namespace")
                    else None,
                    node=e.get("nodeName"),
                )
                for e in obj.get("endpoints", [])
                for ref in [e.get("targetRef") or {}]
            ],
        )
    elif kind == "Ingress":
        extra["routes"] = []
        for rule in s.get("rules", []):
            for path in (rule.get("http") or {}).get("paths", []):
                svc = path.get("backend", {}).get("service")
                if svc:
                    extra["routes"].append(
                        dict(
                            host=rule.get("host", "*"),
                            path=path.get("path", "/"),
                            service=svc["name"],
                            port=svc.get("port", {}),
                        )
                    )
        default = (s.get("defaultBackend") or {}).get("service")
        if default:
            extra["routes"].append(
                dict(host="默认后端", path="", service=default["name"], port=default.get("port", {}))
            )
    elif kind == "Pod":
        extra["runtime"] = [
            dict(
                name=v["name"],
                ready=v.get("ready"),
                restarts=v.get("restartCount", 0),
                state=next(iter(v.get("state", {})), "Unknown"),
                started=v.get("state", {}).get("running", {}).get("startedAt"),
            )
            for v in st.get("containerStatuses", [])
        ]
    involved = obj.get("involvedObject", obj.get("regarding", {}))
    return dict(
        **extra,
        attention=attention,
        node=s.get("nodeName", "") if kind == "Pod" else "",
        version=st.get("nodeInfo", {}).get("kubeletVersion", "") if kind == "Node" else "",
        capacity={k: v for k, v in st.get("allocatable", {}).items() if k in ("cpu", "memory", "pods")}
        if kind == "Node"
        else {},
        reason=", ".join(
            c["state"][k]["reason"]
            for c in st.get("containerStatuses", [])
            for k in ("waiting", "terminated")
            if c.get("state", {}).get(k, {}).get("reason")
        )
        if kind == "Pod"
        else "",
        eventTime=(obj.get("series") or {}).get("lastObservedTime")
        or obj.get("lastTimestamp")
        or obj.get("eventTime"),
        involved=involved.get("kind", "") + "/" + involved.get("name", ""),
        replicas=desired,
        name=m["name"],
        created=m.get("creationTimestamp"),
        labels=m.get("labels", {}),
        owners=[o["kind"] + "/" + o["name"] for o in m.get("ownerReferences", [])],
        status=str(state),
        containers=[dict(name=c["name"], image=c.get("image")) for c in containers],
        restarts=sum(c.get("restartCount", 0) for c in st.get("containerStatuses", [])),
        message=(", ".join(r.get("host", "*") for r in s.get("rules", [])) if kind == "Ingress" else "")
        or obj.get("message")
        or s.get("clusterIP")
        or s.get("schedule")
        or st.get("podIP")
        or "",
        selector=s.get("selector", {}),
    )


def get(cluster, ns, kind, name=""):
    params = [kind] + ([name] if name else [])
    return json.loads(kube(cluster, ns, "get", *params, "-o", "json"))


@app.get("/history/{cluster}")
def history(cluster: str, ns: str, kind: str, u=Depends(identity)):
    check(kind in API or kind == "PodLog", "不支持该快照")
    cfg = configuration(cluster)
    scope(cluster, ns, kind, cfg=cfg)
    rows = archive.history(cluster, archive.audience(cfg, u), ns, kind)
    if kind != "PodLog":
        for r in rows:
            for item in r["objects"]:
                require(u, "view", **scope(cluster, ns, kind, item["name"], cfg=cfg))
    if kind == "PodLog":
        for r in rows:
            sc = scope(cluster, ns, "Pod", r["pod"], cfg=cfg)
            for op in ("view", "logs"):
                require(u, op, **sc)
        audit(u["name"], "cluster.log.history", dict(cluster=cluster, namespace=ns))
    return rows


@app.get("/{cluster}/{ns}/{kind}")
def listing(cluster: str, ns: str, kind: str, u=Depends(identity)):
    check(kind in API, "类型不支持")
    key = archive.audience(configuration(cluster), u)
    rows = visible(cluster, ns, kind, u)
    archive.save(cluster, key, ns, kind, archive.resources(rows))
    return rows


def visible(cluster, ns, kind, u):
    sc = scope(cluster, ns, kind)
    if not allowed(u, "view", **sc):
        names = {
            r["resource"].split("/", 1)[1] for r in u["rules"] if r["resource"].startswith(kind + "/")
        }
        names = [name for name in names if allowed(u, "view", **{**sc, "resource": kind + "/" + name})]
        check(names, "无权查看", 403)
        for name in names:
            valid(name)
        return [compact(get(cluster, ns, kind, n)) for n in names]
    return [
        compact(o)
        for o in get(cluster, ns, kind)["items"]
        if allowed(u, "view", **{**sc, "resource": kind + "/" + o["metadata"]["name"]})
    ]


@app.get("/{cluster}/{ns}/{kind}/{name}")
def detail(cluster: str, ns: str, kind: str, name: str, u=Depends(identity)):
    check(kind in API, "类型不支持")
    valid(name)
    sc = scope(cluster, ns, kind, name)
    require(u, "view", **sc)
    obj = get(cluster, ns, kind, name)
    obj["metadata"].pop("managedFields", None)
    obj["metadata"].get("annotations", {}).pop("kubectl.kubernetes.io/last-applied-configuration", None)
    status = obj.pop("status", {})
    return dict(
        yaml=yaml.safe_dump(obj, allow_unicode=True, sort_keys=False),
        status=status,
        **({"manifest": obj} if kind == "Service" else {}),
    )


@app.get("/{cluster}/{ns}/Pod/{name}/logs")
def logs(
    cluster: str,
    ns: str,
    name: str,
    container: str,
    previous: bool = False,
    lines: int = 200,
    u=Depends(identity),
):
    valid(name)
    valid(container)
    check(1 <= lines <= 2000, "日志行数无效")
    sc = scope(cluster, ns, "Pod", name)
    require(u, "view", **sc)
    require(u, "logs", **sc)
    audit(u["name"], "cluster.logs", sc)
    return {
        "text": kube(
            cluster,
            ns,
            "logs",
            name,
            "-c",
            container,
            "--tail",
            str(lines),
            "--limit-bytes=524288",
            "--timestamps",
            *(["--previous"] if previous else []),
        )
    }


class Capture(Model):
    container: str
    previous: bool = False
    lines: int = Field(ge=1, le=2000)


@app.post("/{cluster}/{ns}/Pod/{name}/capture")
def capture(cluster: str, ns: str, name: str, b: Capture, u=Depends(identity)):
    key = archive.audience(configuration(cluster), u)
    raw = logs(cluster, ns, name, b.container, b.previous, b.lines, u)["text"]
    text = "\n".join(
        "[已隐藏敏感行]" if archive.SENSITIVE.search(line) else line for line in raw.splitlines()
    )
    at = archive.save(
        cluster, key, ns, "PodLog", dict(pod=name, container=b.container, previous=b.previous, text=text)
    )
    audit(u["name"], "cluster.log.capture", dict(cluster=cluster, namespace=ns, pod=name))
    return dict(at=at)


class Change(Model):
    manifest: str = ""
    replicas: int = Field(default=1, ge=0, le=1000)
    container: str = ""
    image: str = ""
    dry: bool = True


@app.post("/{cluster}/{ns}/{kind}/{name}/{op}")
def change(cluster: str, ns: str, kind: str, name: str, op: str, b: Change, u=Depends(identity)):
    valid(name)
    check(kind in EDIT and op in ("edit", "scale", "restart", "rollout", "undo"), "不支持该操作")
    sc = scope(cluster, ns, kind, name)
    require(u, "rollout" if op == "undo" else op, **sc)
    target = kind.lower() + "/" + name
    data = None
    if op == "edit":
        try:
            check(
                not any(isinstance(t, yaml.tokens.AliasToken) for t in yaml.scan(b.manifest)),
                "请先展开 YAML 引用",
            )
            obj = yaml.safe_load(b.manifest)
        except (yaml.YAMLError, RecursionError):
            raise HTTPException(422, "YAML 无效")
        check(
            isinstance(obj, dict) and obj.get("kind") == kind and obj.get("apiVersion") == API[kind],
            "类型或 API 版本不匹配",
        )
        meta = obj.get("metadata")
        check(
            isinstance(meta, dict) and meta.get("name") == name and meta.get("namespace") == ns,
            "名称或名称空间不匹配",
        )
        try:
            data = json.dumps(obj, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            raise HTTPException(422, "请使用 JSON 兼容的 YAML")
        args = ["apply", "--server-side", "--field-manager=atlas", "-f", "-"]
        if b.dry:
            args += ["--dry-run=server"]
    elif op == "scale":
        check(kind in ("Deployment", "StatefulSet"), "不支持伸缩")
        args = ["scale", target, "--replicas=" + str(b.replicas)]
    else:
        check(kind in ROLLOUT, "不支持滚动更新")
        if op == "rollout":
            valid(b.container)
            check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/@:-]{0,255}", b.image), "镜像无效")
            args = ["set", "image", target, b.container + "=" + b.image]
        else:
            args = ["rollout", op, target]
    audit(u["name"], "cluster." + op, dict(**sc, preview=op == "edit" and b.dry))
    return {"text": kube(cluster, ns, *args, data=data)}
