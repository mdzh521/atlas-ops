"""Run the six processes on loopback with one signal handler."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

os.chdir(Path(__file__).resolve().parents[1])
children = []


def stop(*args):
    raise SystemExit


signal.signal(signal.SIGTERM, stop)
base = int(os.getenv("ATLAS_PORT", "9210"))
endpoints = {
    s.upper(): "http://127.0.0.1:" + str(base + i)
    for i, s in enumerate(("gateway", "iam", "cloud", "cluster", "operations"))
}
try:
    for i, name in enumerate(("gateway", "iam", "cloud", "cluster", "operations", "worker")):
        args = (
            ["services.worker"]
            if name == "worker"
            else [
                "uvicorn",
                "services." + name + ":app",
                "--host",
                "127.0.0.1",
                "--port",
                str(base + i),
                "--no-access-log",
                "--no-proxy-headers",
            ]
        )
        env = {**os.environ, **endpoints}
        if name == "worker":
            env.setdefault("ATLAS_STATE_REQUIRED", "1")
        for key in list(env):
            if key.startswith(
                ("AWS_", "ALICLOUD_", "ALIBABA_CLOUD_", "GOOGLE_", "TF_")
            ) and name not in ("worker", "cluster"):
                env.pop(key)
            elif key.startswith(("LDAP_", "OIDC_", "AAD_", "ATLAS_ADMIN")) and name != "iam":
                env.pop(key)
            elif key.startswith("ATLAS_ALERT_") and name != "operations":
                env.pop(key)
            elif key == "ATLAS_CREDENTIAL_KEY" and name not in ("worker", "cloud"):
                env.pop(key)
            elif key in ("ATLAS_CLUSTERS", "KUBECONFIG") and name != "cluster":
                env.pop(key)
        children.append(subprocess.Popen([sys.executable, "-m", *args], env=env))
    print("Atlas Ops", endpoints["GATEWAY"], flush=True)
    while all(p.poll() is None for p in children):
        time.sleep(0.5)
    raise SystemExit("服务异常退出")
except KeyboardInterrupt:
    pass
finally:
    for p in children:
        if p.poll() is None:
            p.terminate()
    for p in children:
        try:
            p.wait(timeout=6)
        except subprocess.TimeoutExpired:
            p.kill()
