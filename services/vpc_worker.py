"""Outbound VPC agent. Run on an independent host with its own SSH trust store."""

import ipaddress
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .collectors import Sample
from .firewall import PRIVATE
from .middleware import APPS, App, bootstrap


def deploy(task, config, client=None):
    try:
        ip = ipaddress.IPv4Address(task["address"])
        if (
            task["agent"] != config["id"]
            or task["vpc"] != config["vpc"]
            or not re.fullmatch("[a-f0-9]{32}", task["asset"])
            or not any(ip in n for n in PRIVATE)
            or not any(ip in n for n in config["allowed"])
            or not re.fullmatch("[a-z_][a-z0-9_-]{0,31}", config["user"])
            or not 1 <= len(task["apps"]) <= 5
        ):
            return "rejected"
        if task.get("probe"):
            if any(name not in APPS for name in task["apps"]):
                return "rejected"
            script = "".join(
                "timeout 12 docker inspect -f '{{if not .State.Running}}stopped{{else if .State.Health}}{{.State.Health.Status}}{{else}}unknown{{end}}' atlas-"
                + name.lower()
                + " || echo unknown\n"
                for name in task["apps"]
            )
            if task.get("samples"):
                script += "cat /etc/atlas/snapshot.json 2>/dev/null || echo '{}'\n"
        else:
            script = install_script(task, config)
    except Exception:
        return "rejected"
    return execute(task, config, client, ip, script)


def install_script(task, config):
    apps = [App.model_validate(a) for a in task["apps"]]
    if any(a.port == 22 for a in apps):
        raise ValueError("reserved port")
    return bootstrap(
        apps,
        task["exposed"],
        verify_existing=True,
        mirror=config.get("mirror", ""),
        owner=task["asset"] if task.get("standalone") else "",
        previous=task.get("previous", ""),
    )


def execute(task, config, client, ip, script):
    cmd = [
        "ssh",
        "-F",
        "/dev/null",
        "-T",
        "-oBatchMode=yes",
        "-oIdentitiesOnly=yes",
        "-oConnectTimeout=8",
        "-oStrictHostKeyChecking=yes",
        "-oGlobalKnownHostsFile=/dev/null",
        "-oUserKnownHostsFile=" + config["hosts"],
        "-oHostKeyAlias=atlas-" + task["asset"],
        "-i",
        config["key"],
        config["user"] + "@" + str(ip),
        "sudo -n /bin/bash -s",
    ]
    if task.get("probe"):
        try:
            proc = subprocess.run(
                cmd,
                input=script,
                text=True,
                timeout=85,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin"},
            )
            states = proc.stdout.splitlines()
            samples = {}
            if task.get("samples") and len(states) == len(task["apps"]) + 1:
                raw = json.loads(states.pop())
                for name, (metrics, logs) in task["samples"].items():
                    if name in raw:
                        sample = Sample.model_validate(raw[name])
                        if not logs:
                            sample.lines = []
                        if not metrics:
                            sample.cpu = sample.memory = None
                        samples[name] = sample.model_dump()
            if (
                proc.returncode
                or len(states) != len(task["apps"])
                or any(
                    v not in ("healthy", "starting", "unhealthy", "stopped", "unknown") for v in states
                )
            ):
                return "failed"
            result = dict(zip(task["apps"], states, strict=True))
            return (result, samples) if task.get("samples") else result
        except subprocess.TimeoutExpired:
            return "timeout"
        except (OSError, TypeError, ValueError, KeyError):
            return "failed"
    deadline = time.monotonic() + 240
    while True:
        try:
            ready = subprocess.run(
                cmd[:-1] + ["true"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                env={"PATH": "/usr/bin:/bin"},
            )
            if ready.returncode:
                if time.monotonic() >= deadline:
                    return "unreachable"
                time.sleep(10)
                continue
            if task.get("reserved"):
                try:
                    response = client.post(
                        "start", json={k: task[k] for k in ("asset", "lease", "address")}
                    )
                    if response.raise_for_status().json().get("started") is not True:
                        return "rejected"
                except (httpx.HTTPError, ValueError):
                    return "rejected"
            result = subprocess.run(
                cmd,
                input=script,
                text=True,
                timeout=1200,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin"},
            )
        except subprocess.TimeoutExpired:
            return "timeout"
        except OSError:
            return "failed"
        if result.returncode == 0:
            return "healthy"
        # Never replay the install after loss of a live SSH connection.
        return "unreachable" if result.returncode == 255 else "failed"


def run():
    url = os.environ["ATLAS_GATEWAY"].rstrip("/")
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("请配置 HTTPS 网关")
    config = dict(
        mirror=os.getenv("ATLAS_IMAGE_MIRROR", "").rstrip("/"),
        id=os.environ["ATLAS_AGENT_ID"],
        vpc=os.environ["ATLAS_AGENT_VPC"],
        user=os.environ["ATLAS_SSH_USER"],
        allowed=[ipaddress.IPv4Network(n.strip()) for n in os.environ["ATLAS_AGENT_CIDRS"].split(",")],
        key=os.environ["ATLAS_SSH_KEY"],
        hosts=os.environ["ATLAS_KNOWN_HOSTS"],
    )
    for key in ("hosts", "key"):
        if not Path(config[key]).is_file():
            raise ValueError("缺少 SSH 文件")
    token = Path(os.environ["ATLAS_AGENT_TOKEN_FILE"]).read_text().strip()
    with (
        httpx.Client(
            base_url=url + "/api/cloud/agent/",
            headers={"X-Atlas": "1", "X-Worker-Token": token},
            timeout=15,
            trust_env=False,
        ) as client,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        future = None
        task = None
        while True:
            try:
                if future and future.done():
                    value = future.result()
                    data = (
                        dict(result=value[0], samples=value[1])
                        if isinstance(value, tuple)
                        else dict(result=value)
                    )
                    response = client.post(
                        "health" if task.get("probe") else "report",
                        json=dict(asset=task["asset"], lease=task["lease"], **data),
                    )
                    if response.status_code != 409:
                        response.raise_for_status()
                    print("Reported", task["asset"], response.status_code, flush=True)
                    future = None
                payload = (
                    client.post(
                        "claim",
                        json=dict(
                            protocol=2,
                            health=True,
                            samples=True,
                            busy=future is not None,
                            **({k: task[k] for k in ("asset", "lease")} if future else {}),
                        ),
                    )
                    .raise_for_status()
                    .json()
                )
                if payload and not future:
                    task = payload
                    future = pool.submit(deploy, task, config, client)
            except httpx.HTTPError:
                print("Gateway unavailable or token rejected", flush=True)
            time.sleep(10)


if __name__ == "__main__":
    run()
