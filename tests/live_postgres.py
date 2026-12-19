"""Opt-in local Docker test. Cloud registration uses the isolated scheduling fixture."""

import json
import subprocess
import sys
import time

from fastapi.testclient import TestClient

from services import collectors, common, operations
from services.middleware import App
from tests.test_scheduling import host as host


def test_real_pg(host, tmp_path, monkeypatch):
    h = host
    h.app.update(name="PostgreSQL", version="16", port=5432, option=100, metrics=True, collect_logs=True)
    assert h.approve(h.propose()).is_success
    task = h.claim(0)
    assert h.start(0, task).is_success and h.report(0, task, "healthy").is_success
    probe = h.api.post(
        "/agent/claim", headers=h.nodes[0][1], json=dict(protocol=2, health=True, samples=True)
    ).json()
    assert probe["samples"] == {"PostgreSQL": [True, True]}
    pg = subprocess.check_output(
        [
            "docker",
            "run",
            "--pull=never",
            "--rm",
            "-d",
            "--network",
            "none",
            "--name",
            "atlas-postgresql",
            "--memory",
            "512m",
            "-e",
            "POSTGRES_HOST_AUTH_METHOD=trust",
            "postgres:16",
            "-c",
            "log_statement=all",
        ],
        text=True,
    ).strip()
    try:
        for _ in range(30):
            if not subprocess.run(
                ["docker", "exec", pg, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"],
                capture_output=True,
            ).returncode:
                break
            time.sleep(1)
        else:
            raise Exception("no postgres")
        subprocess.run(
            ["docker", "exec", pg, "psql", "-U", "postgres", "-c", "SELECT 'atlas_live_marker'"],
            check=True,
        )
        program = (
            "\n".join(collectors.install([App(**h.app)])).split("'ATLAS_PY'\n")[1].split("\nATLAS_PY")[0]
        )
        subprocess.run([sys.executable, "-I", "-"], input=program, text=True, cwd=tmp_path, check=True)
        samples = json.loads((tmp_path / "snapshot.json").read_text())
        body = dict(asset=h.key, lease=probe["lease"], result={"PostgreSQL": "healthy"}, samples=samples)
        h.api.post("/agent/health", headers=h.nodes[0][1], json=body).raise_for_status()
        r = h.api.get("/telemetry/" + h.key).json()["samples"]["PostgreSQL"]
        print("Atlas telemetry", r["history"])
        assert r["history"][0]["memory"] > 0 and r["history"][0]["cpu"] is not None
        assert "atlas_live_marker" in str(r["lines"])
        monkeypatch.setitem(operations.app.dependency_overrides, common.identity, lambda: h.user)
        rows = (
            TestClient(operations.app)
            .post("/logs", json=dict(key=h.key, source="middleware", text="atlas_live_marker"))
            .json()["rows"]
        )
        assert rows and rows[0]["component"] == "PostgreSQL"
        print("Atlas log check", rows[0])
    finally:
        subprocess.run(["docker", "stop", "-t", "5", pg], check=True)
