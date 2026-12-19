"""Standalone Linux sensor. Python standard library only, outbound HTTPS."""

import json
import os
import platform
import re
import shutil
import socket
import stat
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

SECRET = re.compile(
    r"(?i)passw|token|secret|authorization|cookie|bearer|api[-_]?key|://[^ ]+@|private key"
)


def counters():
    values = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    return sum(values), values[3] + values[4]


def sample():
    total, idle = counters()
    time.sleep(1)
    after, free = counters()
    cpu = 100 * (1 - (free - idle) / max(1, after - total))
    ram = {r.split(":")[0]: int(r.split()[1]) for r in Path("/proc/meminfo").read_text().splitlines()}
    disk = shutil.disk_usage("/")
    return dict(
        at=int(time.time()),
        hostname=socket.gethostname()[:128],
        system=platform.platform()[:160],
        cores=os.cpu_count() or 1,
        ram_mb=ram["MemTotal"] // 1024,
        root_gb=disk.total / 2**30,
        uptime=int(float(Path("/proc/uptime").read_text().split()[0])),
        cpu=round(max(0, min(100, cpu)), 1),
        memory=round(100 * (1 - ram["MemAvailable"] / ram["MemTotal"]), 1),
        disk=round(100 * disk.used / disk.total, 1),
    )


def tail(path, cursor):
    with open(path, "rb") as f:
        meta = os.fstat(f.fileno())
        if not stat.S_ISREG(meta.st_mode):
            raise ValueError("file required")
        offset = (
            cursor[1]
            if cursor and cursor[0] == meta.st_ino and cursor[1] <= meta.st_size
            else meta.st_size
        )
        f.seek(max(offset, meta.st_size - 65536))
        data = f.read(65536)
        end = data.rfind(b"\n") + 1
        lines = data[:end].decode("utf8", "replace").splitlines()[-40:]
        return [line[:512] for line in lines if not SECRET.search(line)], (
            meta.st_ino,
            f.tell() - len(data) + end,
        )


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def run():
    base = os.environ["ATLAS_GATEWAY"].rstrip("/")
    uri = urlsplit(base)
    if uri.scheme != "https" or not uri.hostname or uri.username or uri.query or uri.fragment:
        raise ValueError("HTTPS gateway required")
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    source = os.getenv("ATLAS_LOG_FILE")
    cursor = None
    collect = False
    while True:
        try:
            frame = sample()
            next_cursor = None
            if collect and source:
                try:
                    frame["lines"], next_cursor = tail(source, cursor)
                except (ValueError, OSError):
                    frame["log_error"] = True
            elif collect:
                frame["log_error"] = True
            token = Path(os.environ["ATLAS_TOKEN_FILE"]).read_text().strip()
            req = urllib.request.Request(
                base + "/api/operations/report",
                json.dumps(frame).encode(),
                headers={"X-Atlas": "1", "Content-Type": "application/json", "X-Machine-Token": token},
            )
            with client.open(req, timeout=15) as response:
                collect = json.load(response)["logs"] is True
                cursor = next_cursor if collect else None
        except (OSError, ValueError, KeyError) as exc:
            print("Report failed", type(exc).__name__, getattr(exc, "code", ""), flush=True)
        time.sleep(59)


if __name__ == "__main__":
    run()
