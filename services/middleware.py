"""Render only catalog images and typed arguments, never user supplied shell."""

import re
import shlex

from pydantic import Field

from .collectors import install
from .common import Model, check

# image, versions, port, persistent path, option name, min/default/max
APPS = {
    "Valkey": ("valkey/valkey", ["8.1", "8.0", "7.2"], 6379, "/data", "最大内存 MB", 32, 256, 32768),
    "PostgreSQL": (
        "postgres",
        ["17", "16", "15"],
        5432,
        "/var/lib/postgresql/data",
        "最大连接数",
        10,
        100,
        2000,
    ),
    "RabbitMQ": (
        "rabbitmq",
        ["4.1-management", "4.0-management", "3.13-management"],
        5672,
        "/var/lib/rabbitmq",
        "最大频道数",
        16,
        2047,
        65535,
    ),
    "MariaDB": ("mariadb", ["11.4", "10.11"], 3306, "/var/lib/mysql", "最大连接数", 10, 150, 3000),
    "Nginx": ("nginx", ["1.28-alpine", "1.27-alpine", "1.26-alpine"], 80, "", "工作进程数", 1, 2, 64),
}
PROBES = {
    "valkey": """VALKEYCLI_AUTH="$(cut -d ' ' -f2 /etc/valkey.conf)" valkey-cli ping | grep -q PONG""",
    "postgresql": "pg_isready -U postgres",
    "mariadb": "healthcheck.sh --connect --innodb_initialized",
    "rabbitmq": "rabbitmq-diagnostics -q ping",
    "nginx": "wget -q -O /dev/null http://127.0.0.1/",
}


class App(Model):
    metrics: bool = False
    collect_logs: bool = False
    name: str
    version: str
    port: int = Field(ge=1, le=65535)
    memory: int = Field(ge=128, le=131072)
    option: int
    cpus: float = Field(ge=0.1, le=64)


def bootstrap(apps, exposed=(), *, verify_existing=False, mirror="", owner="", previous=""):
    check(
        not mirror
        or re.fullmatch(r"[a-z0-9][a-z0-9.-]*(?::[0-9]{1,5})?(?:/[a-z0-9][a-z0-9._-]*)*", mirror),
        "镜像仓库地址无效",
    )
    if not apps:
        return None
    check(
        len(set(a.name for a in apps)) == len(set(a.port for a in apps)) == len(apps), "中间件或端口重复"
    )
    script = [
        "#!/bin/bash",
        "set -eu",
        "umask 077",
        "export DEBIAN_FRONTEND=noninteractive",
        "if ! command -v docker >/dev/null; then apt-get update && apt-get install -y docker.io; fi",
        "if ! command -v openssl >/dev/null; then apt-get update && apt-get install -y openssl; fi",
        "systemctl enable --now docker",
        "install -d -m 700 /etc/atlas",
        "cd /etc/atlas",
        *([] if verify_existing else ["test ! -f initialized || exit 0"]),
    ]
    if owner:
        check(re.fullmatch("[a-f0-9]{32}", owner) and not exposed, "存量主机部署只允许本机监听")
        script += [
            "exec 9>/etc/atlas/install.lock",
            "flock -n 9",
            'if test -f asset; then test "$(cat asset)" = ' + owner,
            'else test -z "$(ls -A | grep -v ^install[.]lock$)" && echo '
            + owner
            + " > asset || exit 1; fi",
        ]
    if previous:
        check(
            owner and len(apps) == 1 and apps[0].name == "Nginx" and previous in APPS["Nginx"][1],
            "不支持该组件切换版本",
        )
    for a in apps:
        check(a.name in APPS, "未知中间件")
        image, versions, port, path, _, low, _, high = APPS[a.name]
        check(a.version in versions and low <= a.option <= high, "中间件版本或参数无效")
        key = a.name.lower()
        n = a.option
        args = [
            "docker",
            "run",
            "-d",
            "--restart=unless-stopped",
            "--name",
            "atlas-" + key,
            "--hostname",
            "atlas-" + key,
            "--memory",
            str(a.memory) + "m",
            "--cpus",
            str(a.cpus),
            "-p",
            f"{'0.0.0.0' if a.name in exposed else '127.0.0.1'}:{a.port}:{port}",
        ]
        if owner:
            args.extend(["--label", "atlas.asset=" + owner, "--label", "atlas.version=" + a.version])
            script.extend(
                [
                    f"if docker inspect atlas-{key} >/dev/null 2>&1; then",
                    '  test "$(docker inspect -f \'{{index .Config.Labels "atlas.asset"}}\' atlas-'
                    + key
                    + ')" = '
                    + owner,
                    "fi",
                ]
            )
            if path:
                script.append(
                    f"if docker volume inspect atlas-{key} >/dev/null 2>&1; then docker inspect atlas-{key} >/dev/null; fi"
                )
        if path:
            args += ["-v", f"atlas-{key}:{path}"]
        image_tag = (mirror + "/" if mirror else "") + image + ":" + a.version
        cmd = []
        env = {
            "postgresql": "POSTGRES_PASSWORD",
            "mariadb": "MARIADB_ROOT_PASSWORD",
            "rabbitmq": "RABBITMQ_DEFAULT_PASS",
        }.get(key)
        if env:
            script.append(f'test -s {key}.env || echo "{env}=$(openssl rand -hex 24)" > {key}.env')
            args += ["--env-file", key + ".env"]
        if key == "rabbitmq":
            args += [
                "-e",
                "RABBITMQ_DEFAULT_USER=atlas",
                "-e",
                f"RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=-rabbit channel_max {n}",
            ]
        if key == "postgresql":
            cmd = ["-c", f"max_connections={n}"]
        if key == "mariadb":
            cmd = [f"--max-connections={n}"]
        if key == "valkey":
            check(n < a.memory, "Valkey 最大内存需低于容器内存")
            script += [
                'test -s valkey.conf || echo "requirepass $(openssl rand -hex 24)" > valkey.conf',
                "chmod 644 valkey.conf",
            ]
            args += ["-v", "/etc/atlas/valkey.conf:/etc/valkey.conf:ro"]
            cmd = ["valkey-server", "/etc/valkey.conf", "--appendonly", "yes", "--maxmemory", f"{n}mb"]
        if key == "nginx":
            script += [
                f"echo 'worker_processes {n}; events {{}} http {{ server {{ listen 80; root /usr/share/nginx/html; }} }}' > nginx.conf"
            ]
            args += ["-v", "/etc/atlas/nginx.conf:/etc/nginx/nginx.conf:ro"]
        args += [
            "--health-cmd",
            PROBES[key],
            "--health-interval",
            "10s",
            "--health-timeout",
            "5s",
            "--health-start-period",
            "30s",
            "--health-retries",
            "10",
        ]
        run = shlex.join(args + [image_tag] + cmd)
        if previous:
            script.extend(
                [
                    "current=$(docker inspect -f '{{index .Config.Labels \"atlas.version\"}}' atlas-nginx)",
                    'if test "$current" != ' + a.version + "; then",
                    'test "$current" = ' + previous,
                    "docker pull " + shlex.quote(image_tag),
                    "old=atlas-nginx-backup-$(date +%s)-$$",
                    "rollback() {",
                    '  if docker inspect "$old" >/dev/null 2>&1; then',
                    "    if docker inspect atlas-nginx >/dev/null 2>&1; then",
                    '      docker update --restart=no atlas-nginx && docker stop atlas-nginx && docker rename atlas-nginx "$old-failed" || return 1',
                    "    fi",
                    '    docker rename "$old" atlas-nginx',
                    "  fi",
                    "  docker update --restart=unless-stopped atlas-nginx && docker start atlas-nginx",
                    "}",
                    "trap rollback EXIT",
                    "docker update --restart=no atlas-nginx",
                    "docker stop atlas-nginx",
                    'docker rename atlas-nginx "$old"',
                    run,
                    "fi",
                ]
            )
        else:
            script.append(f"docker inspect atlas-{key} >/dev/null 2>&1 || " + run)
        if owner:
            script.append(
                'test "$(docker inspect -f \'{{index .Config.Labels "atlas.version"}}\' atlas-'
                + key
                + ')" = '
                + a.version
            )
    for a in apps:
        script.extend(
            [
                "tries=0",
                f"""until test "$(docker inspect -f '{{{{.State.Health.Status}}}}' atlas-{a.name.lower()})" = healthy; do""",
                "  tries=$((tries+1))",
                '  test "$tries" -lt 36 || exit 1',
                "  sleep 5",
                "done",
            ]
        )
    if previous:
        script.append("trap - EXIT")
    script.extend(install(apps))
    script.append("touch /etc/atlas/initialized")
    return "\n".join(script) + "\n"
