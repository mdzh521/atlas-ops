"""Validate actual generated configurations with the pinned providers. No backend or credentials required."""

import json
import subprocess
import sys
from pathlib import Path

from services.catalog import PRODUCTS, Spec, render
from services.firewall import Firewall, Machine, Rule
from services.foundation import Foundation
from services.middleware import APPS


def example(product):
    p = PRODUCTS[product]
    params = {
        k: {
            "cidr": "10.0.0.0/16",
            "cidrs": "10.0.0.0/16",
            "list": "id-123,id-234",
            "text": "sample",
        }.get(f["type"], "sample")
        for k, f in p["fields"].items()
        if f["default"] == "" and f["type"] != "optional"
    }
    values = {
        "groups": "projects/atlas-sample/zones/asia-southeast1-a/instanceGroups/test",
        "health_checks": "projects/atlas-sample/regions/asia-southeast1/healthChecks/test",
        "target": "arn:aws:elasticloadbalancing:ap-southeast-1:123456789012:targetgroup/sample/1234567890abcdef",
        "load_balancer_arn": "arn:aws:elasticloadbalancing:ap-southeast-1:123456789012:loadbalancer/app/sample/1234567890abcdef",
        "load_balancer_id": "lb-example",
        "vswitch_ids": "vsw-123,vsw-234",
        "ami": "ami-0123456789abcdef0",
        "subnet_id": "subnet-0123456789abcdef0",
        "subnets": "subnet-0123456789abcdef0,subnet-0123456789abcdef1",
        "vpc_id": "vpc-0123456789abcdef0",
        "role_arn": "arn:aws:iam::123456789012:role/example",
        "node_role_arn": "arn:aws:iam::123456789012:role/node",
        "ports": "80,443",
        "vswitch_id": "vsw-123456789",
        "zone": "asia-southeast1-a",
        "location": "asia-southeast1",
        "network": "atlas-network",
        "private_network": "projects/atlas-sample/global/networks/my-net",
        "backend_service": "projects/atlas-sample/regions/asia-southeast1/backendServices/atlas",
        "service_cidr": "172.24.0.0/16",
        "engine_version": "16" if p["cloud"] == "aws" else "8.0",
    }
    params.update({k: v for k, v in values.items() if k in p["fields"]})
    apps = (
        [
            dict(name=name, version=values[1][0], port=values[2], option=values[6], memory=1024, cpus=1)
            for name, values in APPS.items()
        ]
        if p["category"] == "server"
        else []
    )
    return Spec(
        product=product,
        name="atlas-sample",
        project="team",
        environment="dev",
        region="asia-southeast1" if p["cloud"] == "gcp" else "ap-southeast-1",
        params=params,
        apps=apps,
    )


if __name__ == "__main__":
    root = Path(".check")
    root.mkdir(exist_ok=True)
    merged = {"terraform": {"required_providers": {}}, "provider": {}, "resource": {}}
    merged["data"] = {}
    for k in PRODUCTS:
        spec = example(k)
        if k.endswith(".server"):
            for app in spec.apps:
                app.metrics = app.collect_logs = True
            spec.params.pop("vpc_security_group_ids", None)
            spec.params.pop("security_groups", None)
            spec.security = Firewall(
                sources={a.name: ["10.0.0.0/16"] for a in spec.apps},
                custom=[Rule(port=22, source="10.1.0.1/32")],
            )
            spec.machine = Machine(data_disk_gb=60, protected=True, tags={"owner": "platform"})
        if k.endswith(".network"):
            cloud = k.split(".")[0]
            zones = {"aws": "ap-southeast-1a", "ali": "ap-southeast-1-a", "gcp": ""}
            subs = [dict(name="apps", cidr="10.0.1.0/24", zone=zones[cloud])]
            if cloud != "gcp":
                subs.append(
                    dict(
                        name="edge",
                        cidr="10.0.2.0/24",
                        role="public" if cloud == "aws" else "egress",
                        zone=zones[cloud],
                    )
                )
            spec.foundation = Foundation(
                restrict_default=cloud == "aws",
                flow_bucket="atlas-flow-log-demo" if cloud == "aws" else "",
                services_cidr="10.40.0.0/16" if cloud == "gcp" else "",
                subnets=subs,
                routes=[
                    dict(
                        subnet="" if cloud == "gcp" else "apps",
                        destination="172.18.0.0/16",
                        target={"aws": "peer", "ali": "instance", "gcp": "ip"}[cloud],
                        next_hop={"aws": "vpc-12345678", "ali": "i-12345678", "gcp": "10.0.1.4"}[cloud],
                    )
                ],
                acl_subnets=["apps"] if cloud == "aws" else [],
                acl_rules=[
                    dict(number=100, direction="in", action="allow", protocol="all", cidr="10.0.0.0/16")
                ]
                if cloud == "aws"
                else [],
                nat="shared",
                ports=[443],
                endpoints={
                    "aws": ["s3", "dynamodb", "ssm", "ecr.api"],
                    "ali": ["oss"],
                    "gcp": ["google"],
                }[cloud],
                bucket="atlas-demo-bucket" if cloud != "gcp" else "",
            )
        cfg = render(spec, "atlas-sample")
        merged["data"].update(cfg.get("data", {}))
        merged["terraform"]["required_providers"].update(cfg["terraform"]["required_providers"])
        merged["provider"].update(cfg["provider"])
        for kind, nodes in cfg["resource"].items():
            merged["resource"].setdefault(kind, {}).update(nodes)
    assert set(p["type"] for p in PRODUCTS.values()) <= merged["resource"].keys()
    from services.discovery import discovery

    merged["output"] = {}
    for cloud in ["aws", "ali", "gcp"]:
        cfg = discovery(
            {
                "cloud": cloud,
                "gcp": "atlas-sample",
                "region": "asia-southeast1" if cloud == "gcp" else "ap-southeast-1",
            }
        )
        for key, instances in cfg["data"].items():
            merged["data"].setdefault(key, {}).update(instances)
        merged["output"].update({cloud + "_" + key: v for key, v in cfg["output"].items()})
    from services.scanners import SOURCES, scan_config

    for product in SOURCES:
        cfg = scan_config({"cloud": product.split(".")[0], "region": "ap-southeast-1"}, product)
        for kind, nodes in cfg["data"].items():
            merged["data"].setdefault(kind, {}).update(nodes)
        merged["output"].update(cfg["output"])
    from services.topology import ali_config

    cfg = ali_config({"cloud": "ali", "region": "cn-hangzhou"}, "vpc-sample")
    for kind, nodes in cfg["data"].items():
        merged["data"].setdefault(kind, {}).update(nodes)
    merged["output"].update(cfg["output"])
    (root / "main.tf.json").write_text(json.dumps(merged, indent=2))
    (root / "catalog.tftest.hcl").write_text(Path("tests/catalog.tftest.hcl").read_text())
    if "--render" not in sys.argv:
        subprocess.run(
            ["terraform", "-chdir=.check", "init", "-backend=false", "-input=false"], check=True
        )
        subprocess.run(["terraform", "-chdir=.check", "validate", "-no-color"], check=True)

        subprocess.run(["terraform", "-chdir=.check", "test", "-no-color"], check=True)
