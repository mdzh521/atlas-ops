"""Host-local collector for selected Atlas containers. No listening port or cloud credentials."""

from typing import Annotated

from pydantic import Field

from .common import Model


class Sample(Model):
    at: int = Field(gt=0)
    cpu: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    memory: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    lines: list[Annotated[str, Field(max_length=240)]] = Field(default_factory=list, max_length=12)


def selection(apps):
    return {a.name: [a.metrics, a.collect_logs] for a in apps if a.metrics or a.collect_logs}


def install(apps):
    selected = selection(apps)
    if not selected:
        return []
    source = r"""import json,os,re,subprocess,time
def run(*args):
    try:
        p=subprocess.run(["docker",*args],capture_output=True,timeout=7)
        if p.returncode==0:
            return (p.stdout+p.stderr).decode("utf8","replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""
samples={}
for name,(metrics,logs) in SELECTED.items():
    target="atlas-"+name.lower()
    item={"at":int(time.time())}
    if metrics:
        stats=run("stats","--no-stream","--format","{{.CPUPerc}} {{.MemPerc}}",target).replace("%","").split()
        if len(stats)==2 and all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?",x) for x in stats):
            item.update(cpu=float(stats[0]),memory=float(stats[1]))
    if logs:
        lines=run("logs","--timestamps","--tail","12",target).splitlines()
        item["lines"]=[line[:240] for line in lines[-12:] if not re.search(r"(?i)passw|token|secret|authorization|cookie|bearer|api[-_]?key|://[^ ]+@",line)]
    samples[name]=item
with open("snapshot.tmp","w") as f:
    json.dump(samples,f)
os.replace("snapshot.tmp","snapshot.json")
"""
    return [
        "command -v python3 >/dev/null || (apt-get update && apt-get install -y python3)",
        "cat > /etc/atlas/collect.py <<'ATLAS_PY'",
        "SELECTED=" + repr(selected),
        source,
        "ATLAS_PY",
        """cat > /etc/systemd/system/atlas-collect.service <<'UNIT'
[Unit]
After=docker.service
[Service]
Type=oneshot
WorkingDirectory=/etc/atlas
ExecStart=/usr/bin/python3 -I /etc/atlas/collect.py
UMask=0077
NoNewPrivileges=true
UNIT
cat > /etc/systemd/system/atlas-collect.timer <<'UNIT'
[Timer]
OnBootSec=1min
OnUnitActiveSec=60s
AccuracySec=5s
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now atlas-collect.timer
systemctl start atlas-collect.service""",
    ]
