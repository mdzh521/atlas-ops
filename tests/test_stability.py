import fcntl
import json
import subprocess
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from services import common, operations, probe, worker


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.setattr(worker, "ROOT", tmp_path)
    from scripts.testdb import temporary_database

    monkeypatch.setenv("ATLAS_DATABASE_URL", temporary_database())
    monkeypatch.setattr(common.database, "_pool", None)
    yield tmp_path
    if common.database._pool:
        common.database._pool.close()


def test_storage_readiness(isolated, monkeypatch):
    client = TestClient(common.service("cloud"))
    assert client.get("/ready").status_code == 200
    assert client.get("/ready?worker=true").status_code == 503
    with common.db("cloud") as c:
        c.lock()
        assert client.get("/ready").status_code == 503
        assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    monkeypatch.setattr(common.shutil, "disk_usage", lambda root: SimpleNamespace(free=1024))
    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200


def test_sweep_watchdog(monkeypatch):
    client = TestClient(operations.app)
    monkeypatch.setattr(operations.app.state, "last_sweep", time.monotonic() - 181, raising=False)
    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200


def test_expired_execution_and_long_terraform(isolated, monkeypatch):
    monkeypatch.setattr(worker, "heartbeat_enabled", True)
    with (isolated / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert not probe.worker_ready(isolated)
        worker.pulse()
        assert probe.worker_ready(isolated)
        deadline = isolated / "worker.deadline"
        deadline.write_text("0")
        assert not probe.worker_ready(isolated)
        assert probe.worker_ready(isolated, live=True)

        def timeout(*args, **kw):
            assert float(deadline.read_text()) > time.monotonic() + kw["timeout"]
            raise subprocess.TimeoutExpired("terraform", kw["timeout"])

        monkeypatch.setattr(worker.subprocess, "run", timeout)
        with pytest.raises(RuntimeError, match="超时"):
            worker.tf(isolated, "plan")
        assert float(deadline.read_text()) <= time.monotonic() + probe.HEARTBEAT_GRACE
    assert not probe.worker_ready(isolated)


def test_recover_interrupted_and_skip_corrupt_job(isolated):
    with common.db("cloud") as c:
        c.execute("""
        INSERT INTO assets(id,spec,state,plan) VALUES('a','{}','running','old-plan');
        INSERT INTO assets(id,spec,state,plan) VALUES('b','invalid','queued','old-plan');
        INSERT INTO jobs(id,asset,state,created,result,finished) VALUES('one','a','running',1,NULL,NULL);
        INSERT INTO jobs(id,asset,state,created,result,finished) VALUES('two','b','queued',2,NULL,NULL);
        INSERT INTO scans(id,state) VALUES('scan','running');
        INSERT INTO connections(id,status) VALUES('test','checking');
        """)
    worker.recover()
    worker.recover()
    with common.db("cloud") as c:
        job = c.execute("SELECT * FROM jobs WHERE id='one'").fetchone()
        assert job["state"] == "failed" and job["finished"] and json.loads(job["result"])["error"]
        assert c.execute("SELECT state FROM scans").fetchone()[0] == "queued"
        assert c.execute("SELECT status FROM connections").fetchone()[0] == "failed"
    assert worker.once()
    assert not worker.once()
    with common.db("cloud") as c:
        assert (
            c.execute("SELECT count(*) FROM assets WHERE state='failed' AND plan IS NULL").fetchone()[0]
            == 2
        )


def test_round_robin_and_drain():
    calls = []
    queues = [lambda i=i: calls.append(i) or True for i in range(4)]
    start = 0
    for _ in range(8):
        start, worked = worker.run_next(queues, start, lambda: False)
        assert worked
    assert calls == [0, 1, 2, 3] * 2
    assert worker.run_next(queues, start, lambda: True) == (start, False)
    assert len(calls) == 8


def test_retention_batches(isolated):
    with common.db("operations") as c:
        c.execute("""
        INSERT INTO incidents(id) VALUES('test');
        """)
        c.executemany(
            "INSERT INTO entries(machine,at,position) VALUES('machine',?,?)",
            [(0, n) for n in range(2100)] + [(int(time.time()), 0)],
        )
    operations.sweep()
    with common.db("operations") as c:
        assert c.execute("SELECT count(*) FROM entries").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM incidents").fetchone()[0] == 1


def test_standby_and_takeover(tmp_path, monkeypatch):
    from services import cloud, leadership
    from services.common import identity

    user = dict(admin=False)
    monkeypatch.setattr(cloud, "ROOT", tmp_path)
    monkeypatch.setitem(cloud.app.dependency_overrides, identity, lambda: user)
    client = TestClient(cloud.app)
    assert client.get("/worker-status").status_code == 403
    user["admin"] = True
    owner = (tmp_path / "worker.lock").open("a")
    fcntl.flock(owner, fcntl.LOCK_EX)

    def takeover(_):
        info = client.get("/worker-status").json()
        assert len(info["standby"]) == 1
        assert not info["ready"]
        owner.close()

    monkeypatch.setattr(leadership, "time", SimpleNamespace(time=time.time, sleep=takeover))
    with leadership.elected(tmp_path, lambda: False) as lock:
        assert lock and owner.closed
        (tmp_path / "worker.deadline").write_text(str(time.monotonic() + 100))
        info = client.get("/worker-status").json()
        assert info["ready"] and info["active"] and not info["standby"]
    assert not probe.worker_ready(tmp_path)
    with leadership.elected(tmp_path, lambda: True) as lock:
        assert lock is None
