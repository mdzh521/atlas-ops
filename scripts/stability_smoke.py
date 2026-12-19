"""Use only in the IAM container of a disposable deployment after deploy_smoke check."""

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

url, mode = sys.argv[1:]
with httpx.Client(base_url=url, headers={"X-Atlas": "1"}, trust_env=False, timeout=15) as client:
    assert client.get("/health").status_code == 200
    if mode in {"up", "down"}:
        expected = 200 if mode == "up" else 503
        for _ in range(25):
            if client.get("/ready").status_code == expected:
                break
            time.sleep(1)
        else:
            raise AssertionError("unexpected readiness")
        print("PASS health=200 ready=", expected)
    elif mode == "burst":
        password = (Path(os.environ["ATLAS_DATA"]) / "initial-password").read_text().strip()
        client.post("/api/iam/login", json=dict(name="admin", password=password)).raise_for_status()
        assert client.get("/api/cloud/connections").json()["items"] == []
        assert not client.get("/api/cloud/catalog").json()["live"]
        machines = client.get("/api/operations/machines").json()
        assert len(machines) == 1 and machines[0]["name"] == "linux-smoke" and not machines[0]["enabled"]
        count = 48

        def enroll(i):
            r = client.post(
                "/api/operations/machines",
                json=dict(project="load", name=f"host-{i}", environment="test", logs=True),
            )
            r.raise_for_status()
            return r.json()

        def send(m):
            frame = dict(
                at=int(time.time()),
                hostname=m["id"],
                system="test",
                cores=4,
                ram_mb=4096,
                root_gb=40,
                uptime=120,
                cpu=70,
                memory=55,
                disk=94,
                lines=[f"log {i}" for i in range(40)],
            )
            t = time.monotonic()
            r = client.post(
                "/api/operations/report", headers={"X-Machine-Token": m["token"]}, json=frame
            )
            r.raise_for_status()
            return time.monotonic() - t

        def verify(m):
            r = client.post("/api/operations/logs", json=dict(source="machine", key=m["id"]))
            assert len(r.json()["rows"]) == 40

        with ThreadPoolExecutor(max_workers=12) as pool:
            keys = list(pool.map(enroll, range(count)))
            delays = sorted(pool.map(send, keys))
            list(pool.map(verify, keys))
        data = client.get("/api/operations/machines").json()
        assert len(data) == count + 1 and sum(len(m["incidents"]) for m in data) == count
        assert client.get("/ready").status_code == 200
        print(
            "PASS reports",
            count,
            "log lines",
            count * 40,
            "incidents",
            count,
            "p95_ms",
            round(delays[45] * 1000),
        )
    else:
        raise ValueError(mode)
