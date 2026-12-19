"""Offline, one-way migration of a single idle asset to a versioned S3 backend."""

import argparse
import fcntl
import hashlib
import json
import re

from . import state
from .common import ROOT, audit, check, db
from .store import asset


def migrate(key, commit=False):
    check(re.fullmatch("[0-9a-f]{32}", key), "资产 ID 无效")
    cfg = state.settings(key)
    check(cfg, "请配置 S3")
    path = ROOT / "states" / key
    src = path / "terraform.tfstate"
    dest = path / "pre-s3.tfstate.backup"
    with (ROOT / "worker.lock").open("a") as lock, db("cloud") as c:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        c.lock()
        row, _ = asset(c, key)
        check(
            row["state"] not in ("queued", "running") and not (path / "errored.tfstate").exists(),
            "请先处理运行中任务或失败状态",
        )
        old = c.execute("SELECT location FROM state_locations WHERE asset=?", (key,)).fetchone()
        check(not old or old[0] == "local", "已使用远程状态")
        check(src.is_file() != dest.is_file(), "本地状态文件缺失或冲突")
        raw = (src if src.exists() else dest).read_bytes()
        doc = json.loads(raw)
        check(
            doc.get("lineage") and doc.get("version") == 4 and doc.get("resources"),
            "请核对本地状态格式和资源",
        )
        api = state.preflight(cfg)
        obj = dict(Bucket=cfg["bucket"], Key=cfg["key"])
        digest = hashlib.sha256(raw).hexdigest()
        present = state.exists(api, cfg)
        if not present:
            history = api.list_object_versions(Bucket=cfg["bucket"], Prefix=cfg["key"], MaxKeys=1)
            check(
                not history.get("Versions") and not history.get("DeleteMarkers"),
                "目标存在历史版本或锁，请人工核对",
            )
        else:
            check(api.get_object(**obj)["Body"].read() == raw, "远端已有不同状态，拒绝覆盖")
        if commit:
            if not present:
                encryption = (
                    dict(ServerSideEncryption="aws:kms", SSEKMSKeyId=cfg["kms_key_id"])
                    if "kms_key_id" in cfg
                    else dict(ServerSideEncryption="AES256")
                )
                api.put_object(**obj, Body=raw, IfNoneMatch="*", **encryption)
            check(api.get_object(**obj)["Body"].read() == raw, "回读校验失败，未切换后端")
            if src.exists():
                src.rename(dest)
            c.execute(
                "INSERT INTO state_locations VALUES (?,?) ON CONFLICT (asset) DO UPDATE SET location=excluded.location",
                (key, state.address(cfg)),
            )
            c.execute(
                "UPDATE assets SET plan=NULL,state=CASE WHEN state='planned' THEN 'stale' ELSE state END WHERE id=?",
                (key,),
            )
            (path / "saved.plan").unlink(missing_ok=True)
    if commit:
        audit("offline", "state.migrate", dict(asset=key, sha256=digest))
    return dict(asset=key, location=state.address(cfg), sha256=digest, committed=commit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("asset")
    parser.add_argument("--commit", action="store_true")
    args = parser.parse_args()
    print(json.dumps(migrate(args.asset, args.commit)))
