"""Generate a sealed, independent Docker Compose project for one customer."""

import argparse
import copy
import os
import re
import secrets
import shutil
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def provision(tenant, port, parent=None):
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", tenant) or not 1024 <= port <= 65535 or port == 9210:
        raise ValueError(
            "租户标识使用 2 至 31 位小写字母、数字、短横线，字母开头。端口范围 1024 至 65535，排除 9210"
        )
    dest = (parent or ROOT / "private" / "tenants") / tenant
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name in ("cluster", "cloud"):
        (dest / name).mkdir(mode=0o700)
    instance = tenant + "-" + secrets.token_hex(6)
    source = yaml.safe_load((ROOT / "compose.yaml").read_text())
    config = dict(name="atlas-" + instance, services={}, volumes=source["volumes"])
    for name, raw in source["services"].items():
        service = copy.deepcopy(raw)
        if name == "postgres":
            shutil.copytree(ROOT / "deploy/postgres", dest / "deploy/postgres")
            config["services"][name] = service
            continue
        service["image"] = "atlas-ops:0.1.0"
        service.pop("build", None)
        env = service.setdefault("environment", {})
        for k, v in list(env.items()):
            if isinstance(v, str) and "${" in v:
                env[k] = ""
        env["ATLAS_TENANT"] = instance
        if name == "gateway":
            service["ports"] = [f"127.0.0.1:{port}:9210"]
            env["ATLAS_HOST"] = tenant + ".localhost"
        if name == "iam":
            env.update(
                PUBLIC_URL=f"http://{tenant}.localhost:{port}",
                ATLAS_ADMIN="${TENANT_PASSWORD:?missing tenant password}",
            )
            env["LDAP_PORT"] = "636"
        if name == "cluster":
            env["ATLAS_CLUSTERS"] = "{}"
        if name in ("cloud", "worker"):
            env.update(ATLAS_ALLOW_CONNECTIONS="1", ATLAS_LIVE="0")
        if name == "worker":
            env.update(
                ATLAS_STATE_REQUIRED="1", ATLAS_STATE_PREFIX="tenants/" + instance, AWS_PROFILE="default"
            )
        if "volumes" in service:
            service["volumes"] = [v.replace("./private/", "./") for v in service["volumes"]]
        config["services"][name] = service
    (dest / "compose.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    with (dest / ".env").open("x") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write("TENANT_PASSWORD=" + secrets.token_urlsafe(28) + "\n")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("tenant")
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    print(provision(args.tenant, args.port))
