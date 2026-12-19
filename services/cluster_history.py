"""Scoped, bounded snapshots. No Kubernetes manifests or credentials in summaries."""

import hashlib
import json
import re
import time

from cryptography.fernet import InvalidToken
from fastapi import HTTPException

from . import cluster_import
from .common import db

DAY = 86400
SENSITIVE = re.compile(
    r"(?i)passw|token|secret|authorization|cookie|bearer|api[-_]?key|://[^ ]+@|private key"
)


def audience(cfg, user):
    return hashlib.sha256(
        json.dumps([cfg, user["name"], user["admin"], user.get("rules", [])], sort_keys=True).encode()
    ).hexdigest()


def purge(c):
    c.execute("DELETE FROM snapshots WHERE at<?", (time.time() - DAY,))


def save(alias, key, ns, kind, data):
    now = time.time()
    args = (alias, key, ns, kind)
    logs = kind == "PodLog"
    with db("cluster") as c:
        c.lock()
        purge(c)
        body = json.dumps(data, ensure_ascii=False).encode()
        if logs:
            body = cluster_import.cipher(c).encrypt(body)
        c.execute(
            "INSERT INTO snapshots(alias,audience,namespace,kind,at,body) VALUES(?,?,?,?,?,?)",
            (*args, now, body),
        )
        c.execute(
            """DELETE FROM snapshots WHERE id IN (
            SELECT id FROM snapshots WHERE alias=? AND audience=? AND namespace=? AND kind=?
            ORDER BY id DESC OFFSET ?)""",
            (*args, 10 if logs else 200 if kind == "Metrics" else 48),
        )
        c.execute(
            """DELETE FROM snapshots WHERE id IN (
            SELECT id FROM snapshots WHERE alias=? AND audience=? AND kind=?
            ORDER BY id DESC OFFSET ?)""",
            (alias, key, kind, 30 if logs else 500),
        )
    return now


def history(alias, key, ns, kind):
    with db("cluster") as c:
        result = []
        for r in c.execute(
            """SELECT at,body FROM snapshots WHERE alias=? AND audience=? AND namespace=? AND kind=? AND at>? ORDER BY id DESC""",
            (alias, key, ns, kind, time.time() - DAY),
        ):
            body = r["body"]
            if kind == "PodLog":
                try:
                    body = cluster_import.cipher(c).decrypt(body)
                except InvalidToken:
                    raise HTTPException(503, "日志快照解密失败，请检查集群密钥")
            result.append(dict(at=r["at"], **json.loads(body)))
        return result


def resources(rows):
    return dict(
        total=len(rows),
        issues=sum(r["attention"] or r["status"] in ("Unknown", "NotReady") for r in rows),
        restarts=sum(r["restarts"] for r in rows),
        objects=[dict(name=r["name"], status=r["status"]) for r in rows[:100]],
    )


def metrics(data):
    nodes = data.get("nodes")
    services = data.get("services")
    return dict(
        nodes=len(nodes) if nodes is not None else None,
        services=len(services) if services is not None else None,
        calls=sum(r["calls"] for r in services) if services is not None else None,
        errors=sum(r["errors"] for r in services) if services is not None else None,
        capacity=bool(data.get("capacity")),
        source=data.get("source"),
        podCount=data.get("podCount"),
        probe=data.get("probe"),
        nodeSamples=(nodes or [])[:100],
        serviceSamples=(services or [])[:100],
    )
