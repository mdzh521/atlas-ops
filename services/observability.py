"""Managed OTLP entry point. One collector and a private metrics endpoint per cluster."""

import json
import re
import time

from fastapi import HTTPException

from .common import audit, check, db

NS = "atlas-observe"
NAME = "atlas-otel"
IMAGE = "otel/opentelemetry-collector-contrib:0.139.0@sha256:faf125d656fa47cea568b2f3b4494efd2525083bc75c1e96038bc23f05cd68fd"
CONFIG = """receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317
      http:
        endpoint: 0.0.0.0:4318
processors:
  memory_limiter:
    check_interval: 1s
    limit_mib: 320
    spike_limit_mib: 64
connectors:
  spanmetrics:
    namespace: atlas
    metrics_flush_interval: 5s
    metrics_expiration: 30m
    aggregation_cardinality_limit: 2000
    histogram:
      unit: ms
      explicit:
        buckets: [5ms, 20ms, 100ms, 500ms, 1s, 5s]
exporters:
  prometheus:
    endpoint: 0.0.0.0:8889
    metric_expiration: 30m
service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter]
      exporters: [spanmetrics]
    metrics:
      receivers: [spanmetrics]
      exporters: [prometheus]
"""


def manifests():
    labels = {"app.kubernetes.io/name": NAME, "app.kubernetes.io/managed-by": "atlas-ops"}
    meta = dict(name=NAME, namespace=NS, labels=labels)
    container = dict(
        name="collector",
        image=IMAGE,
        args=["--config=env:ATLAS_CONFIG"],
        env=[dict(name="ATLAS_CONFIG", value=CONFIG)],
        readinessProbe=dict(httpGet=dict(path="/metrics", port=8889), periodSeconds=10),
        resources=dict(requests=dict(cpu="100m", memory="128Mi"), limits=dict(cpu="1", memory="512Mi")),
        securityContext=dict(
            allowPrivilegeEscalation=False, readOnlyRootFilesystem=True, capabilities=dict(drop=["ALL"])
        ),
    )
    pod = dict(
        automountServiceAccountToken=False,
        containers=[container],
        securityContext=dict(
            runAsNonRoot=True, runAsUser=10001, seccompProfile=dict(type="RuntimeDefault")
        ),
    )
    return [
        dict(apiVersion="v1", kind="Namespace", metadata=dict(name=NS, labels=labels)),
        dict(
            apiVersion="apps/v1",
            kind="Deployment",
            metadata=meta,
            spec=dict(
                replicas=1,
                selector=dict(matchLabels=labels),
                template=dict(metadata=dict(labels=labels), spec=pod),
            ),
        ),
        dict(
            apiVersion="v1",
            kind="Service",
            metadata=meta,
            spec=dict(
                selector=labels,
                ports=[
                    dict(name=n, port=p) for n, p in [("grpc", 4317), ("otlp", 4318), ("http", 8889)]
                ],
            ),
        ),
    ]


def install(kube, context):
    for doc in manifests():
        meta = doc["metadata"]
        ns = meta.get("namespace", "_")
        existing = kube(
            context, ns, "get", doc["kind"], meta["name"], "--ignore-not-found", "-o", "json"
        )
        if existing.strip():
            labels = json.loads(existing)["metadata"].get("labels", {})
            check(
                all(labels.get(k) == v for k, v in meta["labels"].items()),
                "发现同名非托管对象，停止安装",
                409,
            )
            if ns == "_":
                continue
            kube(
                context,
                ns,
                "apply",
                "--server-side",
                "--field-manager=atlas-observe",
                "-f",
                "-",
                data=json.dumps(doc),
            )
        else:
            kube(context, ns, "create", "--field-manager=atlas-observe", "-f", "-", data=json.dumps(doc))


def aggregate(raw):
    summary = {}
    for line in raw.splitlines():
        m = re.match(
            r"^atlas_(duration_milliseconds_sum|duration_milliseconds_count)\{(.*)\}\s+([0-9.eE+-]+)",
            line,
        )
        if not m:
            continue
        labels = dict(re.findall(r'(\w+)="([^"]*)"', m[2]))
        name = labels.get("service_name", "unknown")
        row = summary.setdefault(name, dict(service=name, calls=0, errors=0, total=0, count=0))
        value = float(m[3])
        if m[1].endswith("_count"):
            row["calls"] += int(value)
            if labels.get("status_code") == "STATUS_CODE_ERROR":
                row["errors"] += int(value)
            row["count"] += int(value)
        else:
            row["total"] += value
    return [
        dict(
            service=r["service"],
            calls=r["calls"],
            errors=r["errors"],
            ms=round(r["total"] / r["count"], 2) if r["count"] else None,
        )
        for r in summary.values()
    ]


def units(value, memory=False):
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([a-zA-Z]*)", str(value))
    if not match:
        return None
    scale = {
        "": 1,
        "n": 1e-9,
        "u": 1e-6,
        "m": 1e-3,
        "Ki": 1024,
        "Mi": 1024**2,
        "Gi": 1024**3,
        "Ti": 1024**4,
        "K": 1e3,
        "M": 1e6,
        "G": 1e9,
    }.get(match[2])
    if scale is not None:
        return float(match[1]) * scale / (1048576 if memory else 0.001)


def pod_usage(pods, summary):
    rows = []
    for item in pods:
        try:
            if summary:
                ref = item["podRef"]
                cpu = item["cpu"]["usageNanoCores"] / 1e6
                memory = item["memory"]["workingSetBytes"] / 1048576
            else:
                ref = item["metadata"]
                cpu = sum(units(c["usage"]["cpu"]) for c in item["containers"])
                memory = sum(units(c["usage"]["memory"], True) for c in item["containers"])
            rows.append(
                dict(
                    name=ref["name"],
                    namespace=ref["namespace"],
                    cpu=round(cpu, 2),
                    memory=round(memory, 2),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def snapshot(kube, context):
    result = dict(nodes=None, services=None)
    try:
        nodes = json.loads(kube(context, "_", "get", "--raw", "/apis/metrics.k8s.io/v1beta1/nodes"))
        result["nodes"] = [
            dict(
                name=n["metadata"]["name"],
                cpu=n["usage"]["cpu"],
                memory=n["usage"]["memory"],
                timestamp=n["timestamp"],
            )
            for n in nodes["items"]
        ]
        if not result["nodes"]:
            raise ValueError()
        result["source"] = "metrics"
        try:
            pods = json.loads(kube(context, "_", "get", "--raw", "/apis/metrics.k8s.io/v1beta1/pods"))
            result["pods"] = pod_usage(pods["items"], False)
        except (HTTPException, KeyError, ValueError, TypeError):
            pass
    except (HTTPException, KeyError, ValueError):
        try:
            nodes = json.loads(kube(context, "_", "get", "nodes", "-o", "json"))
            result["nodes"] = [
                dict(
                    name=n["metadata"]["name"],
                    cpu=n["status"]["allocatable"]["cpu"],
                    memory=n["status"]["allocatable"]["memory"],
                    timestamp=next(
                        (c["status"] for c in n["status"].get("conditions", []) if c["type"] == "Ready"),
                        "Unknown",
                    ),
                )
                for n in nodes["items"]
            ]
            result["capacity"] = True
            # Bound extra requests to one for single-node clusters without Metrics API.
            if len(result["nodes"]) == 1:
                name = result["nodes"][0]["name"]
                if re.fullmatch(r"[a-z0-9][a-z0-9.-]*", name):
                    raw_summary = json.loads(
                        kube(context, "_", "get", "--raw", f"/api/v1/nodes/{name}/proxy/stats/summary")
                    )
                    summary = raw_summary["node"]
                    cpu = summary["cpu"]
                    memory = summary["memory"]
                    if (
                        summary.get("nodeName") == name
                        and isinstance(cpu.get("usageNanoCores"), int)
                        and isinstance(memory.get("workingSetBytes"), int)
                    ):
                        result["nodes"] = [
                            dict(
                                name=name,
                                cpu=str(cpu["usageNanoCores"]) + "n",
                                memory=str(memory["workingSetBytes"] // 1024) + "Ki",
                                timestamp=cpu["time"],
                            )
                        ]
                        result.update(capacity=False, source="kubelet")
                        if "pods" in raw_summary:
                            result["pods"] = pod_usage(raw_summary["pods"], True)
                        net = summary.get("network") or {}
                        fs = summary.get("fs") or {}
                        result["nodes"][0].update(
                            rx=net.get("rxBytes"),
                            tx=net.get("txBytes"),
                            used=fs.get("usedBytes"),
                            size=fs.get("capacityBytes"),
                        )
        except (HTTPException, KeyError, ValueError, TypeError, AttributeError):
            pass
    try:
        raw = kube(
            context,
            "_",
            "get",
            "--raw",
            f"/api/v1/namespaces/{NS}/services/http:{NAME}:http/proxy/metrics",
        )
        rows = aggregate(raw)
        result["probe"] = next((r for r in rows if r["service"] == "atlas-diagnostic-probe"), None)
        result["services"] = [r for r in rows if r["service"] != "atlas-diagnostic-probe"]
        result["unrecognized"] = bool(raw.strip()) and not rows
    except HTTPException:
        pass
    if "pods" in result:
        result["podCount"] = len(result["pods"])
        result["pods"] = sorted(result["pods"], key=lambda p: -p["cpu"])[:1000]
    return result


def mark(key, state):
    if key:
        with db("cloud") as c:
            c.execute("UPDATE addons SET state=?,updated=? WHERE asset=?", (state, time.time(), key))


def reconcile(kube, contexts):
    from .common import principal
    from .store import asset

    for context, cfg in contexts.items():
        key = cfg.get("asset")
        if not key or sum(value.get("asset") == key for value in contexts.values()) != 1:
            continue
        with db("cloud") as c:
            c.lock()
            job = c.execute("SELECT * FROM addons WHERE asset=? AND state='waiting'", (key,)).fetchone()
            if not job:
                c.execute(
                    "UPDATE addons SET state='failed',updated=? WHERE asset=? AND state='installing' AND updated<?",
                    (time.time(), key, time.time() - 300),
                )
                continue
            row, s = asset(c, key)
            if row["state"] != "managed" or not s.apm:
                continue
            with db("iam") as iam:
                user = principal(iam, job["actor"])
            if (
                not user
                or not user["admin"]
                or not all(cfg.get(k) == s.scope()[k] for k in ("project", "environment", "cloud"))
            ):
                c.execute("UPDATE addons SET state='blocked' WHERE asset=?", (key,))
                continue
            c.execute("UPDATE addons SET state='installing',updated=? WHERE asset=?", (time.time(), key))
        state = "failed"
        try:
            install(kube, context)
            state = "submitted"
        except (HTTPException, ValueError, OSError):
            pass
        finally:
            mark(key, state)
            audit(job["actor"], "cluster.apm." + state, dict(context=context, asset=key))
