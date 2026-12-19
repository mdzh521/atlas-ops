"""Separate local liveness from readiness. Do not restart on downstream failure."""

import fcntl
import os
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

HEARTBEAT_GRACE = 120


def worker_ready(root, live=False):
    try:
        with (root / "worker.lock").open() as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if live:
                    return True
                return time.monotonic() < float((root / "worker.deadline").read_text())
            return False
    except (OSError, ValueError):
        return False


def ready(target, live=False):
    if target == "worker":
        return worker_ready(Path(os.environ["ATLAS_DATA"]), live)
    endpoint = "health" if live else "ready"
    with build_opener(ProxyHandler({})).open(
        f"http://127.0.0.1:{int(target)}/{endpoint}", timeout=3
    ) as r:
        return r.status == 200


if __name__ == "__main__":
    try:
        sys.exit(0 if ready(sys.argv[1], "--live" in sys.argv[2:]) else 1)
    except OSError:
        sys.exit(1)
