"""Single-host standby workers. Only the file lock grants permission to claim work."""

import fcntl
import json
import os
import socket
import time
import uuid
from contextlib import contextmanager

from .probe import worker_ready

STALE = 20


def publish(path, record):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record))
    tmp.replace(path)


@contextmanager
def elected(root, stopping):
    members = root / "worker-members"
    members.mkdir(exist_ok=True)
    token = uuid.uuid4().hex
    heartbeat = members / (token + ".json")
    member = dict(id=token, host=socket.gethostname(), pid=os.getpid())
    with (root / "worker.lock").open("a") as lock:
        try:
            last = None
            while not stopping():
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    now = time.time()
                    if last is None or now - last >= 5 or now < last:
                        publish(heartbeat, dict(**member, at=now))
                        last = now
                    time.sleep(1)
                    continue
                heartbeat.unlink(missing_ok=True)
                (root / "worker.deadline").unlink(missing_ok=True)
                publish(root / "worker.owner", dict(**member, at=time.time()))
                try:
                    yield lock
                finally:
                    (root / "worker.deadline").unlink(missing_ok=True)
                    (root / "worker.owner").unlink(missing_ok=True)
                return
            yield None
        finally:
            heartbeat.unlink(missing_ok=True)


def read(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def status(root):
    owner = read(root / "worker.owner")
    ready = worker_ready(root)
    now = time.time()
    standby = []
    for path in (root / "worker-members").glob("*.json"):
        entry = read(path)
        if entry and entry["id"] != owner.get("id") and 0 <= now - entry["at"] < STALE:
            standby.append(entry)
    return dict(ready=ready, active=owner if worker_ready(root, live=True) else None, standby=standby)
