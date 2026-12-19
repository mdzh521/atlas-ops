"""Isolated local OpenTelemetry test for docker-desktop only."""

import json
import os
import subprocess
import time
import uuid

import httpx

from services import cluster as c
from services import observability as o


def main():
    from scripts.testdb import temporary_database

    os.environ["ATLAS_DATABASE_URL"] = temporary_database()
    o.NS = "atlas-verify-" + uuid.uuid4().hex[:10]
    print(o.NS, flush=True)
    c.CLUSTERS = {
        "local": {
            "context": "docker-desktop",
            "project": "local",
            "environment": "test",
            "cloud": "local",
        }
    }

    def run(*args, **kw):
        return c.kube("local", "_", *args, **kw)

    if run("get", "namespace", o.NS, "--ignore-not-found", "-o", "name").strip():
        raise RuntimeError("Namespace exists")
    try:
        o.install(c.kube, "local")
        o.install(c.kube, "local")
        for _ in range(36):
            d = json.loads(run("-n", o.NS, "get", "deployment", o.NAME, "-o", "json"))
            if d["status"].get("availableReplicas"):
                break
            time.sleep(3)
        else:
            print(run("-n", o.NS, "get", "pods"))
            print(run("-n", o.NS, "get", "events")[-1200:])
            raise RuntimeError("pod unavailable")
        payload = {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [{"key": "service.name", "value": {"stringValue": "checkout"}}]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": "ff000000000000000000000000000001",
                                    "spanId": "ff00000000000001",
                                    "name": "GET /cart",
                                    "kind": 2,
                                    "startTimeUnixNano": "1700000000000000000",
                                    "endTimeUnixNano": "1700000000025000000",
                                    "status": {"code": 2},
                                }
                            ]
                        }
                    ],
                }
            ]
        }
        proc = subprocess.Popen(
            [
                "kubectl",
                "--context",
                "docker-desktop",
                "-n",
                o.NS,
                "port-forward",
                "service/" + o.NAME,
                "24318:4318",
            ],
            stdout=subprocess.PIPE,
        )
        try:
            assert b"Forwarding" in proc.stdout.readline()
            print(
                httpx.post(
                    "http://127.0.0.1:24318/v1/traces", json=payload, trust_env=False
                ).raise_for_status()
            )
        finally:
            proc.terminate()
            proc.wait()
        for _ in range(15):
            time.sleep(2)
            r = c.observe("local", {"admin": True, "name": "test-apm", "rules": []})
            if r["services"]:
                break
        assert r["nodes"]
        node = json.loads(run("get", "--raw", "/api/v1/nodes/docker-desktop/proxy/stats/summary"))[
            "node"
        ]
        print(
            "Independent kubelet check", node["cpu"]["usageNanoCores"], node["memory"]["workingSetBytes"]
        )
        print(r)
        assert r["services"] == [dict(service="checkout", calls=1, errors=1, ms=25)]
    finally:
        subprocess.run(
            [
                "kubectl",
                "--context",
                "docker-desktop",
                "delete",
                "namespace",
                o.NS,
                "--ignore-not-found",
                "--wait=false",
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
