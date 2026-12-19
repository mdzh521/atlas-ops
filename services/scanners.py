"""Read one catalog product per request. Optionally expand one network."""

import json
import time

import httpx
import jwt

from .catalog import PROVIDERS

SOURCES = {
    "aws.network": ("aws_vpcs", "ids"),
    "aws.network_subnet": ("aws_subnets", "ids"),
    "aws.server": ("aws_instances", "ids"),
    "aws.k8s": ("aws_eks_clusters", "names"),
    "aws.lb": ("aws_lbs", "arns"),
    "aws.database": ("aws_db_instances", "instance_identifiers"),
    "ali.network": ("alicloud_vpcs", "ids"),
    "ali.network_subnet": ("alicloud_vswitches", "ids"),
    "ali.server": ("alicloud_instances", "ids"),
    "ali.k8s": ("alicloud_cs_managed_kubernetes_clusters", "ids"),
    "ali.lb": ("alicloud_slb_load_balancers", "ids"),
    "ali.database": ("alicloud_db_instances", "ids"),
}
SUPPORTED = set(SOURCES) | {
    "gcp." + k for k in ("network", "network_subnet", "server", "k8s", "lb", "database")
}


def scan_config(row, product):
    name, source, version = PROVIDERS[row["cloud"]]
    kind, field = SOURCES[product]
    args = {}
    if product == "aws.server":
        args["instance_state_names"] = ["pending", "running", "stopping", "stopped"]
    return {
        "terraform": {"required_providers": {name: dict(source=source, version=version)}},
        "provider": {name: {"region": row["region"]}},
        "data": {kind: {"inventory": args}},
        "output": {
            "found_" + product.replace(".", "_"): {
                "value": "${data." + kind + ".inventory." + field + "}"
            }
        },
    }


def google_scan(row, product, env, vpc=None):
    cred = json.loads(env["GOOGLE_CREDENTIALS"])
    now = int(time.time())
    token_url = "https://oauth2.googleapis.com/token"
    assertion = jwt.encode(
        dict(
            iss=cred["client_email"],
            aud=token_url,
            iat=now,
            exp=now + 600,
            scope="https://www.googleapis.com/auth/cloud-platform"
            if product in ("gcp.k8s", "gcp.database")
            else "https://www.googleapis.com/auth/compute.readonly",
        ),
        cred["private_key"],
        algorithm="RS256",
    )
    with httpx.Client(timeout=25, trust_env=False) as client:
        access = (
            client.post(
                token_url,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
            .raise_for_status()
            .json()["access_token"]
        )

        def fetch(url, params):
            return (
                client.get(url, params=params, headers={"Authorization": "Bearer " + access})
                .raise_for_status()
                .json()
            )

        if vpc:
            from .topology import google

            return google(row, vpc, fetch)
        return google_ids(row, product, fetch)


def google_ids(row, product, fetch):
    proj = "projects/" + row["gcp"]
    region = row["region"]
    regional = proj + "/regions/" + region
    compute = "https://compute.googleapis.com/compute/v1/"
    paths = {
        "gcp.server": compute + proj + "/aggregated/instances",
        "gcp.k8s": "https://container.googleapis.com/v1/" + proj + "/locations/-/clusters",
        "gcp.network": compute + proj + "/global/networks",
        "gcp.network_subnet": compute + regional + "/subnetworks",
        "gcp.lb": compute + regional + "/forwardingRules",
        "gcp.database": "https://sqladmin.googleapis.com/sql/v1beta4/" + proj + "/instances",
    }
    params = {}
    found = []
    for _ in range(100):
        page = fetch(paths[product], params)
        if page.get("missingZones") or page.get("missingLocations") or page.get("unreachables"):
            raise ValueError("incomplete")
        if product == "gcp.server":
            for zone, group in page.get("items", {}).items():
                if zone.startswith("zones/" + region + "-"):
                    found.extend(
                        proj + "/" + zone + "/instances/" + o["name"] for o in group.get("instances", [])
                    )
        elif product == "gcp.k8s":
            for o in page.get("clusters", []):
                loc = o["location"]
                if loc == region or loc.startswith(region + "-"):
                    found.append(proj + "/locations/" + loc + "/clusters/" + o["name"])
        else:
            for o in page.get("items", []):
                name = o["name"]
                if product == "gcp.database":
                    if o["region"] == region:
                        found.append(proj + "/instances/" + name)
                elif product == "gcp.network":
                    found.append(proj + "/global/networks/" + name)
                elif product == "gcp.network_subnet":
                    found.append(regional + "/subnetworks/" + name)
                elif o.get("loadBalancingScheme") == "INTERNAL" and o.get("backendService"):
                    found.append(regional + "/forwardingRules/" + name)
        if not page.get("nextPageToken"):
            return found
        params = {"pageToken": page["nextPageToken"]}
    raise ValueError("incomplete")
