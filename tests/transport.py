"""HTTP through the gateway in memory. No listening ports or external connections."""

import json
import sys
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from . import conftest

# isort: off
from services import cloud, cluster, common, gateway, iam, worker, operations
# isort: on


def relay():
    clients = {
        gateway.targets["iam"]: iam.app,
        gateway.targets["cloud"]: cloud.app,
        gateway.targets["cluster"]: cluster.app,
        gateway.targets["operations"]: operations.app,
    }

    async def dispatch(request):
        host = str(request.url).split(request.url.path, 1)[0]
        transport = httpx.ASGITransport(app=clients[host])
        return await transport.handle_async_request(request)

    gateway.httpx = SimpleNamespace(
        AsyncClient=lambda **kwargs: httpx.AsyncClient(
            transport=httpx.MockTransport(dispatch), **kwargs
        ),
        HTTPError=httpx.HTTPError,
    )
    common.httpx = SimpleNamespace(
        get=lambda url, **kwargs: TestClient(iam.app, cookies=kwargs["cookies"]).get("/me"),
        HTTPError=httpx.HTTPError,
    )
    cluster.CLUSTERS = {
        "local": {"context": "lab", "cloud": "aws", "project": "test", "environment": "dev"}
    }

    def fixture(context, ns, *args, **kw):
        if args[0] == "logs":
            return "ready"
        if args[0] != "get":
            return "updated"
        meta = {"name": "api", "namespace": ns, "labels": {"app": "api"}}
        obj = {
            "kind": args[1],
            "metadata": meta,
            "spec": {
                "replicas": 3,
                "selector": {"app": "api"},
                "containers": [{"name": "web", "image": "nginx"}],
            },
            "status": {"readyReplicas": 2},
        }
        return json.dumps({"items": [obj]} if len(args) == 4 else obj)

    cluster.kube = fixture
    cluster.cluster_import.probe = lambda raw, ns: "v1.34.1"
    from services import connections, inventory

    inventory.topology.ec2_client = lambda *_: None
    inventory.topology.aws = lambda _, vpc: inventory.topology.graph(
        vpc,
        {"cidr_block": "10.21.0.0/16"},
        [
            dict(
                external="subnet-01",
                table="rtb-a",
                params=dict(
                    vpc_id=vpc,
                    cidr_block="10.21.2.0/24",
                    availability_zone="us-east-1a",
                    map_public_ip_on_launch=True,
                ),
            )
        ],
        {"rtb-a": [["0.0.0.0/0", "nat-test", "active"]]},
        [],
        [],
        [],
    )

    def fake_cloud(path, *args):
        if args[0] == "show" and args[-1] == "verify.plan":
            return json.dumps({"planned_values": {"outputs": {"account": {"value": "test-account"}}}})
        if args[0] == "show" and args[-1] == "scan.plan":
            return json.dumps(
                {
                    "planned_values": {
                        "outputs": {"found_aws_network": {"value": ["vpc-alpha", "vpc-beta"]}}
                    }
                }
            )
        if args[0] == "import":
            (path / "test-id").write_text(args[-1])
        if args[0] == "show":
            return json.dumps(
                {
                    "values": {
                        "root_module": {
                            "resources": [
                                {
                                    "name": "managed",
                                    "values": {
                                        "id": (path / "test-id").read_text(),
                                        **(
                                            {"private_ip": "10.42.1.5", "vpc_id": "vpc-lab"}
                                            if (path / "test-id").read_text() == "i-existing"
                                            else {}
                                        ),
                                    },
                                }
                            ]
                        }
                    }
                }
            )
        return ""

    worker.tf = fake_cloud
    with TestClient(gateway.app) as c:
        for line in sys.stdin:
            q = json.loads(line)
            resp = c.request(q["method"], q["path"], content=q.get("body"), headers=q.get("headers"))
            while connections.verify_once(fake_cloud) or inventory.once(fake_cloud) or worker.once():
                pass
            print(json.dumps({"status": resp.status_code, "body": resp.text}), flush=True)


if __name__ == "__main__":
    assert common.ROOT.samefile(conftest.folder.name) and not worker.LIVE
    relay()
