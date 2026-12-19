"""Asynchronous read-only inventory. Each snapshot belongs to the requesting user."""

import json
import re
import tempfile
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from . import connections, topology
from .catalog import PRODUCTS
from .common import ROOT, allowed, audit, check, db, identity, principal, require
from .scanners import SUPPORTED, google_scan, scan_config
from .store import linked_subnets

router = APIRouter()


def authorize(user, row, product):
    check(connections.ENABLED and row["status"] == "enabled", "连接未启用", 409)
    check(product in SUPPORTED and PRODUCTS[product]["cloud"] == row["cloud"], "此产品不支持自动发现")
    sc = dict(
        project=row["project"],
        environment=row["environment"],
        cloud=row["cloud"],
        connection=row["id"],
        category=PRODUCTS[product]["category"],
    )
    require(user, "discover", **sc)
    return sc


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vpc: str = ""


@router.post("/scans/{account}/{product}")
def start(account: str, product: str, options: Options = Options(), u=Depends(identity)):
    key = uuid.uuid4().hex
    with db("cloud") as c:
        c.lock()
        r = connections.lookup(c, account)
        authorize(u, r, product)
        if options.vpc:
            topology.validate(r, product, options.vpc)
        c.execute("DELETE FROM scans WHERE finished<?", (time.time() - 3600,))
        check(
            not c.execute(
                "SELECT 1 FROM scans WHERE actor=? AND state IN ('queued','running')", (u["name"],)
            ).fetchone(),
            "已有发现任务，请等待完成",
            409,
        )
        c.execute(
            "INSERT INTO scans VALUES(?,?,?,?,?,'queued',?,NULL,?)",
            (
                key,
                u["name"],
                account,
                product,
                r["checked"],
                time.time(),
                json.dumps({"vpc": options.vpc} if options.vpc else []),
            ),
        )
    audit(u["name"], "inventory.start", dict(scan=key, connection=account, product=product))
    return {"id": key}


def validate_scan(c, job, user):
    check(job and user and job["actor"] == user["name"], "任务不可用", 404)
    r = connections.lookup(c, job["account"])
    sc = authorize(user, r, job["product"])
    check(r["checked"] == job["checked"], "云账号已变更，请重新发现", 409)
    return r, sc


@router.get("/scans")
def history(u=Depends(identity)):
    with db("cloud") as c:
        rows = []
        for job in c.execute(
            "SELECT * FROM scans WHERE actor=? AND (finished IS NULL OR finished>?) ORDER BY created DESC LIMIT 20",
            (u["name"], time.time() - 3600),
        ):
            try:
                validate_scan(c, job, u)
            except HTTPException:
                continue
            rows.append({k: job[k] for k in ("id", "account", "product", "created", "state")})
            info = json.loads(job["result"])
            if isinstance(info, dict):
                rows[-1]["vpc"] = info["vpc"]
        return rows


@router.get("/scans/{key}")
def results(key: str, u=Depends(identity)):
    with db("cloud") as c:
        job = c.execute("SELECT * FROM scans WHERE id=?", (key,)).fetchone()
        r, sc = validate_scan(c, job, u)
        check(not job["finished"] or job["finished"] > time.time() - 3600, "快照已过期", 410)
        data = json.loads(job["result"])
        items = []
        detail = None

        def match(product, ids):
            items = []
            known = {
                v["external"]: v
                for v in c.execute(
                    "SELECT id,external,spec,facts FROM assets WHERE product=? AND (region=? OR product='gcp.network') AND external!=''",
                    (product, r["region"]),
                )
            }
            known.update(linked_subnets(c, product, r["region"]))
            for external in ids:
                rec = known.get(external)
                link = None
                state = "available"
                if rec:
                    s = json.loads(rec["spec"])
                    state = "conflict"
                    if s.get("connection") == r["id"] and allowed(u, "view", resource=s["name"], **sc):
                        link = rec["id"]
                        state = "managed" if rec["facts"] != "{}" else "registered"
                items.append(dict(external=external, state=state, asset=link))
            return items

        if job["state"] == "ready":
            product = job["product"]
            if isinstance(data, dict):
                detail = data
                items = match(product, [detail["vpc"]])
                subnets = detail["subnets"]
                for sub, status in zip(
                    subnets, match(product + "_subnet", [s["external"] for s in subnets])
                ):
                    sub.update(status)
            else:
                items = match(product, data)
        return dict(
            topology=detail,
            state=job["state"],
            items=items,
            product=job["product"],
            account=r["id"],
            finished=job["finished"],
            canImport=allowed(u, "import", **sc),
            error=data if job["state"] == "failed" else "",
        )


def once(tf):
    with db("cloud") as c:
        c.lock()
        c.execute("DELETE FROM scans WHERE finished<?", (time.time() - 3600,))
        job = c.execute("SELECT * FROM scans WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
        if not job:
            return False
        c.execute("UPDATE scans SET state='running' WHERE id=?", (job["id"],))
    token = connections.runtime.set(None)
    try:
        with db("iam") as iam, db("cloud") as c:
            r, _ = validate_scan(c, job, principal(iam, job["actor"]))
        env = connections.env_for(r)
        product = job["product"]
        request = json.loads(job["result"])
        vpc = request.get("vpc") if isinstance(request, dict) else None
        if vpc:
            topology.validate(r, product, vpc)
        if vpc and r["cloud"] == "aws":
            found = topology.aws(topology.ec2_client(r["region"], env), vpc)
        elif r["cloud"] == "gcp":
            found = google_scan(r, product, env, vpc) if vpc else google_scan(r, product, env)
        else:
            connections.runtime.set(env)
            with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                path = Path(tmp)
                (path / "main.tf.json").write_text(
                    json.dumps(topology.ali_config(r, vpc) if vpc else scan_config(r, product))
                )
                tf(path, "init", "-input=false", "-no-color")
                tf(path, "plan", "-input=false", "-no-color", "-out=scan.plan")
                outputs = json.loads(tf(path, "show", "-json", "scan.plan"))["planned_values"]["outputs"]
                found = (
                    topology.ali(vpc, outputs["topology"]["value"])
                    if vpc
                    else outputs["found_" + product.replace(".", "_")]["value"]
                )
        ids = [vpc] + [s["external"] for s in found["subnets"]] if vpc else found
        check(
            isinstance(ids, list)
            and all(
                isinstance(v, str) and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9./_:@+-]{0,512}", v)
                for v in ids
            ),
            "云端返回了无法识别的资源 ID",
        )
        check(len(ids) <= 5000, "结果超过 5000 条，请按 ID 纳管")
        check(len(json.dumps(found)) <= 8 * 1024 * 1024, "快照过大，请按 ID 纳管")
        state, result = "ready", found if vpc else sorted(set(found))
    except HTTPException as exc:
        state, result = "failed", exc.detail
    except Exception:
        state, result = "failed", "读取失败，请检查账号的产品查询权限、区域、服务启用情况和网络连接"
    finally:
        connections.runtime.reset(token)
    with db("cloud") as c:
        c.execute(
            "UPDATE scans SET state=?,finished=?,result=? WHERE id=?",
            (state, time.time(), json.dumps(result), job["id"]),
        )
    audit(
        job["actor"],
        "inventory." + state,
        dict(scan=job["id"], count=len(ids) if state == "ready" else 0),
    )
    return True
