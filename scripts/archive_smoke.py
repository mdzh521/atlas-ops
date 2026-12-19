"""Inside the disposable operations container after deploy_smoke.py create."""

import json
import sys
import time
from pathlib import Path

import httpx

from services import archive
from services.common import ROOT, db

phase = sys.argv[1]
assert phase in ("offline", "online")
with httpx.Client(
    base_url="http://gateway:9210/api/", headers={"X-Atlas": "1"}, trust_env=False
) as client:

    def get(path, data=None):
        r = client.get(path) if data is None else client.post(path, json=data)
        r.raise_for_status()
        return r.json()

    get("iam/login", dict(name="admin", password=(Path(ROOT) / "initial-password").read_text().strip()))
    assert not get("cloud/catalog")["live"]
    machines = get("operations/machines")
    assert len(machines) == 1 and machines[0]["name"] == "linux-smoke"
    key = machines[0]["id"]
    query = dict(source="machine", key=key)
    assert get("operations/logs", query)["rows"][0]["text"] == "atlas probe ok"
    status = "operations/archive-status"
    trend = f"operations/trends/machine/{key}?days=90"
    if phase == "offline":
        assert client.get(trend).status_code == 503
        with db("operations") as c:
            stamp = c.execute("SELECT at FROM samples WHERE machine=?", (key,)).fetchone()[0]
            archive.enqueue(c, "machine", key, "机器", stamp)
            asset = c.execute("SELECT id FROM assets LIMIT 1").fetchone()[0]
            for age in (1, 2):
                at = stamp - age * 86400
                c.execute(
                    "INSERT INTO telemetry VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                    (asset, "redis", at, 15, 20, '["warn 健康检查"]'),
                )
                archive.enqueue(c, "middleware", asset, "redis", at)
        assert get(status)["pending"] == 3
    else:
        for _ in range(95):
            stats = get(status)
            if stats["available"] and not stats["pending"]:
                break
            time.sleep(1)
        assert stats["available"] and not stats["pending"], stats
        assert sum(r["samples"] for r in get(trend)["groups"]["机器"]) == 1
        assert [r["text"] for r in get("operations/logs", dict(**query, minutes=43200))["rows"]] == [
            "atlas probe ok"
        ]
        with db("operations") as c:
            asset = c.execute("SELECT id FROM assets LIMIT 1").fetchone()[0]
        stamp = int(time.time())
        history = [
            dict(
                source="middleware",
                target=asset,
                component="redis",
                stamp=stamp - age * 86400,
                version=1,
                cpu=15,
                memory=20,
                disk=None,
                logs=[["warn", "warn 历史查询"]],
            )
            for age in (45, 12)
        ]
        for _ in range(2):
            archive.request(
                "INSERT INTO archive_samples FORMAT JSONEachRow", "\n".join(map(json.dumps, history))
            )
        rows = get(f"operations/trends/middleware/{asset}?days=90")["groups"]["redis"]
        assert len(rows) >= 4 and rows[0]["cpu"] == 15 and rows[0]["samples"] == 1
        log = dict(
            source="middleware", key=asset, minutes=43200, component="redis", text="健康", level="warn"
        )
        assert len(get("operations/logs", log)["rows"]) == 1
        assert len(get("operations/logs", dict(log, text="历史"))["rows"]) == 1
        assert not get("operations/logs", dict(log, text="' OR 1=1"))["rows"]
    print("PASS", phase, get(status))
