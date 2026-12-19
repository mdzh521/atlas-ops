"""Pin one native Terraform backend per asset. No access keys in plans."""

import configparser
import json
import os
import re
from pathlib import Path

import boto3
from botocore.config import Config

from .common import check, db


def location(c, key):
    r = c.execute("SELECT location FROM state_locations WHERE asset=?", (key,)).fetchone()
    return r[0] if r else None


def settings(key):
    bucket = os.getenv("ATLAS_STATE_BUCKET", "")
    region = os.getenv("ATLAS_STATE_REGION", "")
    if not bucket and not region:
        check(os.getenv("ATLAS_STATE_REQUIRED") != "1", "未配置 S3 状态桶，禁止本地执行", 409)
        return None
    prefix = os.getenv("ATLAS_STATE_PREFIX", "atlas")
    file = os.getenv("ATLAS_STATE_FILE", "/run/atlas/state-credentials")
    check(
        re.fullmatch("[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
        and re.fullmatch("[a-z0-9-]{3,40}", region)
        and re.fullmatch("[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*", prefix)
        and re.fullmatch("[a-f0-9]{32}", key),
        "S3 状态配置无效",
        409,
    )
    check(Path(file).is_absolute() and Path(file).is_file(), "缺少独立的 S3 凭据文件", 409)
    cfg = dict(
        bucket=bucket,
        region=region,
        key=f"{prefix}/{key}/terraform.tfstate",
        encrypt=True,
        use_lockfile=True,
        profile="atlas-state",
        shared_credentials_files=[file],
    )
    kms = os.getenv("ATLAS_STATE_KMS", "")
    if kms:
        check(re.fullmatch("[a-zA-Z0-9:/_-]+", kms), "KMS 标识无效")
        cfg["kms_key_id"] = kms
    return cfg


def address(cfg):
    return f"s3://{cfg['bucket']}/{cfg['key']}" if cfg else "local"


def client(cfg):
    parser = configparser.RawConfigParser()
    parser.read(cfg["shared_credentials_files"])
    p = parser["atlas-state"]
    return boto3.client(
        "s3",
        region_name=cfg["region"],
        aws_access_key_id=p["aws_access_key_id"],
        aws_secret_access_key=p["aws_secret_access_key"],
        aws_session_token=p.get("aws_session_token"),
        config=Config(
            ignore_configured_endpoint_urls=True,
            connect_timeout=5,
            read_timeout=20,
            retries={"total_max_attempts": 3},
        ),
    )


def preflight(cfg):
    s3 = client(cfg)
    check(
        s3.get_bucket_versioning(Bucket=cfg["bucket"]).get("Status") == "Enabled",
        "S3 状态桶必须开启版本控制",
        409,
    )
    return s3


def exists(s3, cfg):
    from botocore.exceptions import ClientError

    try:
        s3.head_object(Bucket=cfg["bucket"], Key=cfg["key"])
        return True
    except ClientError as err:
        if err.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        return False


def prepare(path, row, config):
    key = row["id"]
    cfg = settings(key)
    target = address(cfg)
    with db("cloud") as c:
        previous = c.execute("SELECT location FROM state_locations WHERE asset=?", (key,)).fetchone()
    check(not previous or previous[0] == target, "状态后端已锁定，请先离线迁移，禁止自动切换", 409)
    cached = path / ".terraform" / "terraform.tfstate"
    if cached.exists():
        backend = json.loads(cached.read_text()).get("backend") or {}
        if backend.get("type") == "s3":
            check(target == address(backend["config"]), "缓存后端与目标不一致，停止执行", 409)
    if cfg:
        check(
            not any((path / n).exists() for n in ("terraform.tfstate", "errored.tfstate")),
            "检测到本地状态，请先迁移或恢复",
            409,
        )
        remote = exists(preflight(cfg), cfg)
        check(previous or not remote, "目标对象已存在，拒绝覆盖", 409)
        check(remote or row["facts"] == "{}", "S3 状态缺失，请恢复对象版本", 409)
        config["terraform"]["backend"] = {"s3": cfg}
    if not previous:
        with db("cloud") as c:
            c.execute("INSERT INTO state_locations VALUES(?,?)", (key, target))
    return bool(cfg), remote if cfg else (path / "terraform.tfstate").exists()
