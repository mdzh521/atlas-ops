import json
import os
import time
import uuid

from .catalog import Spec
from .common import check

LIVE = os.getenv("ATLAS_LIVE") == "1"
GCP = os.getenv("ATLAS_GCP_PROJECT", "")


def locked_routes(c, key):
    r = c.execute("SELECT count FROM route_locks WHERE asset=?", (key,)).fetchone()
    return r[0] if r else 0


def linked_subnets(c, product, region):
    if not product.endswith(".network_subnet"):
        return {}
    parent = product.split(".")[0] + ".network"
    prefix = {
        "aws.network": "aws_subnet.net_",
        "ali.network": "alicloud_vswitch.net_",
        "gcp.network": "google_compute_subnetwork.net_",
    }[parent]
    return {
        v["id"]: row
        for row in c.execute(
            "SELECT id,external,spec,facts FROM assets WHERE product=? AND region=? AND facts!='{}'",
            (parent, region),
        )
        for v in json.loads(row["facts"]).get("related", [])
        if v.get("id") and v.get("address", "").startswith(prefix)
    }


def enqueue(c, key, user, op, live):
    job = uuid.uuid4().hex
    now = time.time()
    c.execute(
        "INSERT INTO jobs VALUES(?,?,?,?,'queued',?,NULL,NULL,?)", (job, key, user, op, now, int(live))
    )
    c.execute("UPDATE assets SET state='queued',updated=? WHERE id=?", (now, key))
    return job


def asset(c, key):
    row = c.execute("SELECT * FROM assets WHERE id=?", (key,)).fetchone()
    check(row, "资源不存在", 404)
    return row, Spec.model_validate_json(row["spec"])


def public(row):
    return dict(
        id=row["id"],
        spec=json.loads(row["spec"]),
        state=row["state"],
        facts=json.loads(row["facts"]),
        updated=row["updated"],
        plan=row["plan"] if row["state"] == "planned" else None,
    )
