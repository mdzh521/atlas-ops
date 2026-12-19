"""Admin-managed kubeconfigs. Only reconstruct explicitly supported inline fields."""

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException
from pydantic import Field

from .common import ROOT, Model, audit, check, db, identity


class Upload(Model):
    config: str = Field(min_length=1, max_length=350000)


class Selection(Upload):
    context: str = Field(min_length=1, max_length=512)
    namespace: str = Field(pattern=r"^[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?$")
    desktop: bool = False


class Binding(Selection):
    alias: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    project: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    environment: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    cloud: Literal["local", "aws", "ali", "gcp"]


def admin(u=Depends(identity)):
    check(u["admin"], "仅管理员可管理集群接入", 403)
    return u


class StrictLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError()
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep)
        if len(mapping) != len(node.value):
            raise ValueError()
        return mapping


def parse(raw):
    try:
        doc = yaml.load(raw, Loader=StrictLoader)
        if not isinstance(doc, dict) or doc.get("kind") != "Config" or doc.get("apiVersion") != "v1":
            raise ValueError()

        def index(group, field):
            rows = doc[group]
            if not isinstance(rows, list) or not 1 <= len(rows) <= 256:
                raise ValueError()
            out = {}
            for row in rows:
                name, obj = row["name"], row[field]
                if (
                    not isinstance(name, str)
                    or not 1 <= len(name) <= 512
                    or name in out
                    or not isinstance(obj, dict)
                ):
                    raise ValueError()
                out[name] = obj
            return out

        contexts = index("contexts", "context")
        clusters = index("clusters", "cluster")
        users = index("users", "user")
        result = {}
        for name, ctx in contexts.items():
            ns = ctx.get("namespace") or "default"
            if not isinstance(ns, str):
                raise ValueError()
            result[name] = (clusters.get(ctx.get("cluster"), {}), users.get(ctx.get("user"), {}), ns)
        current = doc.get("current-context")
        return result, current if current in result else next(iter(result))
    except (yaml.YAMLError, TypeError, KeyError, ValueError, RecursionError, OverflowError):
        raise HTTPException(
            422, "无法解析，请提供 v1 Config 格式的 kubeconfig，检查重复名称、缩进和上下文。"
        )


def server_of(cluster):
    url = cluster.get("server")
    try:
        if isinstance(url, str) and re.fullmatch(
            r"https://(?:[A-Za-z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]+)?(?:/[A-Za-z0-9_./~-]*)?", url
        ):
            parts = urlsplit(url)
            if parts.hostname and parts.port != 0 and ".." not in parts.path:
                return url.rstrip("/")
    except ValueError:
        pass
    raise HTTPException(422, "API Server 必须为有效的 HTTPS 地址，不能包含凭据或查询参数")


DESKTOP = "https://kubernetes.docker.internal:6443"


def local(server):
    return server in {"https://127.0.0.1:6443", "https://localhost:6443"}


def prepare(b):
    entries, _ = parse(b.config)
    check(b.context in entries, "请选择有效的上下文")
    cluster, user, _ = entries[b.context]
    server = server_of(cluster)
    check(
        not cluster.get("insecure-skip-tls-verify")
        and set(cluster)
        <= {
            "server",
            "certificate-authority-data",
            "insecure-skip-tls-verify",
            "extensions",
            "disable-compression",
        },
        "需启用 TLS 校验并内嵌 CA，不支持本地路径、自定义代理或 TLS 名称覆盖",
    )
    if b.desktop:
        check(local(server), "仅支持替换本机 6443 端口地址")
        server = DESKTOP
    reduced = {"server": server}
    if "certificate-authority-data" in cluster:
        reduced["certificate-authority-data"] = cluster["certificate-authority-data"]
    auth = {k: v for k, v in user.items() if k != "extensions"}
    check(
        set(auth) in ({"token"}, {"client-certificate-data", "client-key-data"}),
        "仅支持内嵌 Token 或客户端证书与私钥。请移除 exec、外部身份插件、文件引用和模拟身份设置。",
    )
    for k, value in {**reduced, **auth}.items():
        if k.endswith("-data"):
            try:
                check(
                    isinstance(value, str) and bool(base64.b64decode(value, validate=True)),
                    "请检查内嵌证书及私钥格式",
                )
            except ValueError:
                raise HTTPException(422, "内嵌证书或私钥的 Base64 编码无效")
        if k == "token":
            check(isinstance(value, str) and re.fullmatch(r"[!-~]+", value), "Token 为空或格式错误")
    doc = {
        "apiVersion": "v1",
        "kind": "Config",
        "current-context": "atlas",
        "clusters": [{"name": "cluster", "cluster": reduced}],
        "users": [{"name": "user", "user": auth}],
        "contexts": [
            {
                "name": "atlas",
                "context": {"cluster": "cluster", "user": "user", "namespace": b.namespace},
            }
        ],
    }
    return server, json.dumps(doc).encode()


def cipher(c):
    path = ROOT / "cluster.key"
    if not path.exists():
        check(
            not c.execute("SELECT 1 FROM imports WHERE secret IS NOT NULL LIMIT 1").fetchone(),
            "集群密钥缺失，请恢复备份",
            503,
        )
        with path.open("xb") as f:
            f.write(Fernet.generate_key())
    try:
        return Fernet(path.read_bytes())
    except ValueError:
        raise HTTPException(503, "集群密钥无效，请恢复备份")


def records():
    with db("cluster") as c:
        return {
            r["alias"]: dict(r)
            for r in c.execute(
                "SELECT alias,project,environment,cloud,namespace,updated FROM imports WHERE secret IS NOT NULL"
            )
        }


def config(alias):
    with db("cluster") as c:
        row = c.execute(
            "SELECT secret FROM imports WHERE alias=? AND secret IS NOT NULL", (alias,)
        ).fetchone()
        check(row, "未接入集群", 404)
        try:
            return cipher(c).decrypt(row["secret"])
        except InvalidToken:
            raise HTTPException(503, "集群凭据解密失败，请检查备份密钥")


def execute(raw, ns, args, data=None, testing=False):
    with tempfile.TemporaryDirectory(prefix="atlas-kube-") as tmp:
        path = Path(tmp) / "config"
        path.write_bytes(raw)
        cmd = [
            "kubectl",
            "--kubeconfig",
            str(path),
            "--cache-dir",
            tmp + "/cache",
            "--context",
            "atlas",
            "--request-timeout=" + ("8s" if testing else "20s"),
        ]
        if ns != "_":
            cmd += ["--namespace", ns]
        try:
            p = subprocess.run(
                cmd + list(args),
                capture_output=True,
                text=True,
                input=data,
                timeout=12 if testing else 35,
                env={**os.environ, "HOME": tmp, "KUBECONFIG": str(path)},
            )
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            raise HTTPException(502, "kubectl 不可用或连接超时，请检查集群服务到 API Server 的网络")
        if p.returncode:
            err = p.stderr.lower()
            if "x509" in err or "certificate" in err:
                raise HTTPException(502, "证书验证失败，请检查 CA、服务器地址和证书有效期")
            if "forbidden" in err or "unauthorized" in err or "credentials" in err:
                raise HTTPException(
                    502, "认证或授权失败，请检查凭据及目标命名空间的 Deployment 列表权限"
                )
            raise HTTPException(502, "集群请求失败，请检查 API Server 网络、凭据、权限与操作参数")
        return p.stdout


def probe(raw, ns):
    try:
        version = json.loads(execute(raw, ns, ["get", "--raw", "/version"], testing=True))["gitVersion"]
        result = json.loads(
            execute(
                raw,
                ns,
                ["get", "--raw", f"/apis/apps/v1/namespaces/{ns}/deployments?limit=1"],
                testing=True,
            )
        )
        check(
            isinstance(version, str) and result.get("kind") == "DeploymentList",
            "未获得有效的 Kubernetes 响应",
            502,
        )
        return version
    except (KeyError, AttributeError, ValueError, TypeError):
        raise HTTPException(502, "API Server 返回的不是有效的 Kubernetes 响应")


def register(app, static):
    @app.post("/imports/inspect")
    def inspect(b: Upload, u=Depends(admin)):
        entries, current = parse(b.config)
        choices = []
        for name, (cluster, _, ns) in entries.items():
            try:
                server = server_of(cluster)
            except HTTPException:
                server = ""
            choices.append(dict(name=name, namespace=ns, server=server, local=local(server)))
        return dict(contexts=choices, current=current, desktop=DESKTOP)

    @app.post("/imports/test")
    def test(b: Selection, u=Depends(admin)):
        server, raw = prepare(b)
        version = probe(raw, b.namespace)
        audit(u["name"], "cluster.test", {"namespace": b.namespace})
        return dict(server=server, version=version)

    @app.post("/imports")
    def add(b: Binding, u=Depends(admin)):
        check(b.alias not in static(), "集群别名已由部署配置占用", 409)
        server, raw = prepare(b)
        version = probe(raw, b.namespace)
        metadata = (
            b.project,
            b.environment,
            b.cloud,
            b.namespace,
            hashlib.sha256(server.encode()).hexdigest(),
        )
        with db("cluster") as c:
            c.lock()
            old = c.execute(
                "SELECT project,environment,cloud,namespace,endpoint,secret FROM imports WHERE alias=?",
                (b.alias,),
            ).fetchone()
            check(
                not old or (old["secret"] is None and tuple(old)[:5] == metadata),
                "别名已使用或原绑定范围不同，请使用其他别名",
                409,
            )
            secret = cipher(c).encrypt(raw)
            c.execute(
                "INSERT INTO imports VALUES(?,?,?,?,?,?,?,?) ON CONFLICT (alias) DO UPDATE SET project=excluded.project,environment=excluded.environment,cloud=excluded.cloud,namespace=excluded.namespace,endpoint=excluded.endpoint,secret=excluded.secret,updated=excluded.updated",
                (b.alias, *metadata, secret, time.time()),
            )
        audit(
            u["name"],
            "cluster.import",
            dict(alias=b.alias, project=b.project, environment=b.environment),
        )
        return dict(alias=b.alias, version=version)

    @app.delete("/imports/{alias}")
    def remove(alias: str, u=Depends(admin)):
        check(alias not in static(), "部署配置中的集群须从部署配置移除", 409)
        with db("cluster") as c:
            check(
                c.execute(
                    "UPDATE imports SET secret=NULL,updated=? WHERE alias=? AND secret IS NOT NULL",
                    (time.time(), alias),
                ).rowcount,
                "没有该浏览器接入记录",
                404,
            )
            c.execute("DELETE FROM snapshots WHERE alias=?", (alias,))
        audit(u["name"], "cluster.disconnect", dict(alias=alias))
        return {}
