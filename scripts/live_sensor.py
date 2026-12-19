"""Run only in a disposable Atlas container with loopback networking and temporary TLS."""

import hmac
import json
import os
import secrets
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx


def main():
    assert not Path("/data/iam.db").exists() and not Path("/data/.postgres").exists()
    key = secrets.token_hex(32)
    os.environ.update(
        ATLAS_ALERT_KEY=key,
        ATLAS_ALERT_URL="https://127.0.0.1:19445/hook",
        ATLAS_LIVE="0",
        ATLAS_ALLOW_CONNECTIONS="0",
    )
    received = []

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            sig = hmac.digest(
                key.encode(), self.headers["X-Atlas-Timestamp"].encode() + b"." + body, "sha256"
            ).hex()
            assert hmac.compare_digest(sig, self.headers["X-Atlas-Signature"])
            received.append(json.loads(body)["phase"])
            self.send_response(204)
            self.end_headers()

    hook = ThreadingHTTPServer(("127.0.0.1", 19445), Hook)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain("/tls/crt", "/tls/key")
    hook.socket = ctx.wrap_socket(hook.socket, server_side=True)
    threading.Thread(target=hook.serve_forever, daemon=True).start()
    procs = []

    def start(*cmd, **kw):
        p = subprocess.Popen([sys.executable, "-m", *cmd], **kw)
        procs.append(p)
        return p

    def wait(fn, limit=20):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            assert all(p.poll() is None for p in procs)
            try:
                if value := fn():
                    return value
            except httpx.ConnectError:
                pass
            time.sleep(0.5)
        raise TimeoutError(str(fn))

    try:
        for svc, port in [("iam", 9211), ("cloud", 9212), ("operations", 9214), ("gateway", 9210)]:
            args = (
                ["--ssl-keyfile", "/tls/key", "--ssl-certfile", "/tls/crt"] if svc == "gateway" else []
            )
            start(
                "uvicorn",
                "services." + svc + ":app",
                "--port",
                str(port),
                "--no-access-log",
                "--log-level",
                "warning",
                *args,
            )
        base = "https://127.0.0.1:9210"
        with httpx.Client(base_url=base + "/api/", headers={"X-Atlas": "1"}, trust_env=False) as c:

            def api(path, data=None, method=None):
                return (
                    c.request(method or ("POST" if data is not None else "GET"), path, json=data)
                    .raise_for_status()
                    .json()
                )

            wait(
                lambda: (
                    Path("/data/initial-password").exists()
                    and c.get("iam/providers").is_success
                    and c.get("operations/machines").status_code == 401
                )
            )
            api(
                "iam/login",
                dict(name="admin", password=Path("/data/initial-password").read_text().strip()),
            )
            reg = api(
                "operations/machines",
                dict(
                    project="live",
                    environment="test",
                    name="sensor",
                    disk=100,
                    cpu=100,
                    memory=100,
                    logs=True,
                ),
            )
            path = "operations/machines/" + reg["id"]
            token = Path("/tmp/token")
            token.write_text(reg["token"])
            log = Path("/tmp/app.log")
            log.write_text("old-line\n")
            start(
                "services.sensor",
                env={
                    **{k: v for k, v in os.environ.items() if k != "ATLAS_DATABASE_URL"},
                    "ATLAS_GATEWAY": base,
                    "ATLAS_TOKEN_FILE": str(token),
                    "ATLAS_LOG_FILE": str(log),
                    "SSL_CERT_FILE": "/tls/crt",
                },
            )

            def samples():
                return api(path)["samples"]

            f = wait(samples)[0]
            print("first", f, flush=True)
            assert f["disk"] >= 1 and f["disk"] < 100
            policy = dict(cpu=100, memory=100, disk=1, logs=True, revision=1)
            api(path, policy, "PUT")
            wait(lambda: received == ["opened"])
            i = api(path)["incidents"][0]
            assert i["kind"] == "disk"
            api(path + "/ack/" + i["id"], dict(note="local verification"))
            api(path, dict(policy, disk=100, revision=2), "PUT")
            wait(lambda: received == ["opened", "resolved"])
            assert api(path)["incidents"][0]["ended"]
            print(
                "verified signed webhooks", received, api("operations/deliveries")["counts"], flush=True
            )
            wait(lambda: len(samples()) >= 2, 75)
            time.sleep(2)
            with log.open("a") as out:
                out.write("atlas-live-mark\npassword=must-not-leak\n")
            print("appended log", flush=True)
            wait(lambda: len(samples()) >= 3, 75)
            rows = api("operations/logs", dict(key=reg["id"], source="machine"))["rows"]
            assert [r["text"] for r in rows] == ["atlas-live-mark"]
            print(
                "PASS samples",
                [(s["at"], s["cpu"], s["memory"], s["disk"]) for s in samples()],
                "logs",
                rows,
                flush=True,
            )
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            p.wait(timeout=10)
        hook.shutdown()


if __name__ == "__main__":
    main()
