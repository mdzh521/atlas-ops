"""Optional integration check. Run from the project root after scripts.validate and installing
moto[server] in .check/moto. Uses a loopback-only API, temporary state and synthetic credentials.
"""

import os
import subprocess
import tempfile
from pathlib import Path

FIXTURE = """
import boto3, logging,sys
from moto.server import ThreadedMotoServer
from werkzeug.serving import WSGIRequestHandler
original=WSGIRequestHandler.make_environ
state_calls=[]
def observe(self):
    env=original(self)
    if env["PATH_INFO"].startswith("/atlas-state-local"):
        state_calls.append(("Credential=STATEONLY/" in env.get("HTTP_AUTHORIZATION",""),env["REQUEST_METHOD"],env["PATH_INFO"].endswith(".tflock")))
    return env
WSGIRequestHandler.make_environ=observe
logging.getLogger("werkzeug").setLevel(logging.ERROR)
srv=ThreadedMotoServer(ip_address="127.0.0.1",port=0,verbose=False)
srv.start()
url="http://127.0.0.1:"+str(srv.get_host_and_port()[1])
ec2=boto3.client("ec2",region_name="us-east-1",aws_access_key_id="test",aws_secret_access_key="test",endpoint_url=url)
vpc=ec2.create_vpc(CidrBlock="10.10.0.0/16")["Vpc"]["VpcId"]
sub=ec2.create_subnet(VpcId=vpc,CidrBlock="10.10.1.0/24")["Subnet"]["SubnetId"]
image=ec2.describe_images()["Images"][0]["ImageId"]
print(url,sub,image,flush=True)
for line in sys.stdin:
    if line.strip()=="end":break
    if line.strip()=="state-check":
        print(bool(state_calls) and all(x[0] for x in state_calls) and (True,"PUT",True) in state_calls and (True,"DELETE",True) in state_calls,flush=True)
        continue
    if line.startswith("vpc-"):
        filters=[{"Name":"vpc-id","Values":[line.strip()]}]
        tables=ec2.describe_route_tables(Filters=filters)["RouteTables"]
        associated={t["RouteTableId"] for t in tables if any(a.get("SubnetId") for a in t.get("Associations",[]))}
        routes=[r for t in tables if t["RouteTableId"] in associated for r in t["Routes"] if r.get("DestinationCidrBlock")=="0.0.0.0/0"]
        eps=ec2.describe_vpc_endpoints()["VpcEndpoints"]
        print(len(associated)==2 and any(r.get("NatGatewayId") for r in routes) and any(r.get("GatewayId","").startswith("igw-") for r in routes) and any(e["ServiceName"]=="com.amazonaws.us-east-1.s3" and set(e["RouteTableIds"])==associated for e in eps),flush=True)
        continue
    instance=ec2.describe_instances(InstanceIds=[line.strip()])["Reservations"][0]["Instances"][0]
    interfaces=ec2.describe_network_interfaces(Filters=[{"Name":"attachment.instance-id","Values":[instance["InstanceId"]]}])["NetworkInterfaces"]
    bindings={g["GroupId"] for g in instance.get("SecurityGroups",[])}
    for nic in instance["NetworkInterfaces"]+interfaces:
        bindings.update(g["GroupId"] for g in nic.get("Groups",[]))
    print("Interface security groups",bindings,file=sys.stderr)
    groups=ec2.describe_security_groups(GroupIds=list(bindings))["SecurityGroups"]
    assert len(bindings)==1
    print(groups[0]["VpcId"]==vpc and any(r["FromPort"]==6543 and r["IpRanges"][0]["CidrIp"]=="10.10.2.0/24" for r in groups[0]["IpPermissions"]),flush=True)
srv.stop()
"""


def test_flow(root, fixture):
    from services import cloud, connections, iam, worker

    assert iam.app
    import select

    from fastapi.testclient import TestClient

    if not select.select([fixture.stdout], [], [], 25)[0]:
        fixture.terminate()
        raise RuntimeError("Moto startup timed out")
    url, subnet, ami = fixture.stdout.readline().split()
    assert url.startswith("http://127.0.0.1:")

    def loopback(fn):
        def wrapper(*args):
            cfg = fn(*args)
            cfg["provider"]["aws"].update(
                endpoints=[{"ec2": url, "sts": url, "iam": url}], skip_metadata_api_check=True
            )
            return cfg

        return wrapper

    connections.discovery = loopback(connections.discovery)
    worker.render = loopback(worker.render)
    worker.inventory.scan_config = loopback(worker.inventory.scan_config)
    cloud.app.dependency_overrides[cloud.identity] = lambda: {
        "admin": True,
        "name": "admin",
        "rules": [],
    }
    client = TestClient(cloud.app)

    def post(url, body):
        res = client.post(url, json=body)
        assert res.is_success, (res.status_code, res.text)
        return res.json()

    def verify(ok, msg):
        if not ok:
            for failure in root.rglob("failure.log"):
                print(failure.read_text()[:1000])
            raise AssertionError(msg)

    connection = post(
        "/connections",
        dict(
            name="lab",
            project="dev",
            environment="lab",
            cloud="aws",
            region="us-east-1",
            access="ATLASMOCKTEST",
            secret="synthetic-value",
        ),
    )["id"]

    def trace(path, *args):
        try:
            return worker.tf(path, *args)
        except RuntimeError:
            print((path / "failure.log").read_text()[:1000])
            raise

    assert connections.verify_once(trace)
    row = client.get("/connections").json()["items"][0]
    verify(row["status"] == "verified", row["message"])
    assert subnet in row["inventory"]["subnets"]
    post("/connections/" + connection + "/enable", {})
    scan = post("/scans/" + connection + "/aws.network_subnet", {})["id"]
    assert worker.inventory.once(trace)
    found = client.get("/scans/" + scan).json()
    verify(found["state"] == "ready" and any(x["external"] == subnet for x in found["items"]), found)
    imported = post(
        "/assets",
        dict(
            name="atlas-sub",
            product="aws.network_subnet",
            region="us-east-1",
            project="dev",
            environment="lab",
            connection=connection,
            external=subnet,
            params=dict(vpc_id="vpc-sample", cidr_block="10.10.1.0/24", availability_zone="us-east-1a"),
        ),
    )
    assert worker.once()
    verify(client.get("/assets/" + imported["id"]).json()["facts"].get("id") == subnet, "import")
    assert any(
        x["asset"] == imported["id"] and x["state"] == "managed"
        for x in client.get("/scans/" + scan).json()["items"]
    )
    print("PASS discovery, subnet import, duplicate matching", flush=True)
    import boto3

    api = boto3.client(
        "ec2",
        endpoint_url=url,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    actual_vpc = api.describe_subnets(SubnetIds=[subnet])["Subnets"][0]["VpcId"]
    agent = post("/agents", dict(connection=connection, vpc=actual_vpc, name="app-agent"))
    other = post("/agents", dict(connection=connection, vpc="vpc-other", name="other"))
    spec = dict(
        name="atlas-test",
        agent=agent["id"],
        agent_vpc=actual_vpc,
        connection=connection,
        project="dev",
        environment="lab",
        region="us-east-1",
        product="aws.server",
        params=dict(ami=ami, subnet_id=subnet),
        machine={"tags": {"team": "cloud"}},
        apps=[dict(name="PostgreSQL", port=6543, version="16", option=100, memory=512, cpus=1)],
        security=dict(
            sources={"PostgreSQL": ["10.10.2.0/24"]}, custom=[dict(port=22, source="10.10.1.5/32")]
        ),
    )
    key = post("/assets", spec)["id"]
    endpoint = "/assets/" + key

    def complete(state):
        assert worker.once()
        result = client.get(endpoint).json()
        verify(result["state"] == state, result["jobs"][0]["result"])
        print(state, flush=True)
        return result

    pool = post("/pools", dict(project="dev", environment="lab", name="regional", cidr="10.30.0.0/16"))[
        "id"
    ]
    lease = post("/pools/" + pool + "/reserve", dict(label="integration"))
    assert lease["cidr"] == "10.30.0.0/16"
    network = dict(
        name="atlas-base",
        project="dev",
        environment="lab",
        connection=connection,
        region="us-east-1",
        product="aws.network",
        params=dict(cidr_block="10.30.0.0/16"),
        foundation=dict(
            nat="shared",
            endpoints=["s3"],
            reservation=lease["id"],
            strict_ipam=True,
            acl_subnets=["app"],
            acl_rules=[
                dict(direction=d, action="allow", protocol="all", number=100, cidr="10.30.0.0/16")
                for d in ["in", "out"]
            ],
            subnets=[
                dict(name="edge", role="public", zone="us-east-1a", cidr="10.30.0.0/24"),
                dict(name="app", zone="us-east-1a", cidr="10.30.1.0/24"),
            ],
        ),
    )
    plan = complete("planned")
    post(endpoint + "/apply", dict(plan=plan["plan"]))
    result = complete("managed")
    assert len(result["facts"]["related"]) == 4
    headers = {"X-Worker-Token": agent["token"]}
    assert result["deployment"]["state"] == "queued"
    assert client.post("/agent/claim", headers={"X-Worker-Token": other["token"]}, json={}).json() == {}
    task = client.post("/agent/claim", headers=headers, json={}).json()
    assert task["address"] == result["facts"]["private_ip"] and task["apps"] == spec["apps"]
    assert client.post(
        "/agent/report", headers=headers, json=dict(asset=key, lease=task["lease"], result="healthy")
    ).is_success
    print("PASS: VPC check, private target and scoped deployment receipt (synthetic)", flush=True)
    fixture.stdin.write(result["facts"]["id"] + "\n")
    fixture.stdin.flush()
    assert fixture.stdout.readline().strip() == "True"
    from services import migrate_state, state

    bucket = "atlas-state-local"
    statefile = root / "state-credentials"
    statefile.write_text(
        "[atlas-state]\\naws_access_key_id=STATEONLY\\naws_secret_access_key=state-only-test\\n".replace(
            "\\n", "\n"
        )
    )
    os.environ.update(
        ATLAS_STATE_BUCKET=bucket, ATLAS_STATE_REGION="us-east-1", ATLAS_STATE_FILE=str(statefile)
    )
    s3 = boto3.client(
        "s3",
        region_name="us-east-1",
        endpoint_url=url,
        aws_access_key_id="STATEONLY",
        aws_secret_access_key="state-only-test",
    )
    s3.create_bucket(Bucket=bucket)
    s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
    state.client = lambda _: s3
    settings = state.settings
    state.settings = lambda key: dict(
        settings(key),
        endpoints={"s3": url, "sts": url},
        use_path_style=True,
        skip_metadata_api_check=True,
        skip_credentials_validation=True,
        skip_requesting_account_id=True,
    )
    assert not migrate_state.migrate(key)["committed"]
    assert migrate_state.migrate(key, True)["committed"]
    print("PASS: local state migration to versioned S3", flush=True)
    post(endpoint + "/refresh", {})
    complete("managed")
    print(
        "PASS: real Terraform CLI and AWS provider, local Moto EC2 + SG, TCP 6543, refresh", flush=True
    )

    endpoint = "/assets/" + post("/assets", network)["id"]
    plan = complete("planned")
    post(endpoint + "/apply", dict(plan=plan["plan"]))
    result = complete("managed")
    fixture.stdin.write(result["facts"]["id"] + "\n")
    fixture.stdin.flush()
    assert fixture.stdout.readline().strip() == "True"
    from services import topology

    topology.ec2_client = lambda region, env: boto3.client(
        "ec2",
        region_name=region,
        aws_access_key_id="test",
        aws_secret_access_key="test",
        endpoint_url=url,
    )
    scan = post("/scans/" + connection + "/aws.network", {"vpc": result["facts"]["id"]})["id"]
    assert worker.inventory.once(trace)
    snapshot = client.get("/scans/" + scan).json()
    verify(snapshot["state"] == "ready", snapshot)
    graph = snapshot["topology"]
    assert len(graph["subnets"]) == 2 and all(
        s["state"] == "managed" and s["table"] in graph["routes"] for s in graph["subnets"]
    ), graph
    assert graph["nats"] and graph["groups"] and len(graph["endpoints"][0][4]) == 2
    ec2 = topology.ec2_client("us-east-1", {})
    acls = ec2.describe_network_acls(Filters=[{"Name": "vpc-id", "Values": [result["facts"]["id"]]}])[
        "NetworkAcls"
    ]
    assert any(
        not a["IsDefault"]
        and a["Associations"]
        and len([r for r in a["Entries"] if r["RuleNumber"] == 100]) == 2
        for a in acls
    ), acls
    print("PASS: subnet ACL and bidirectional rules", flush=True)
    peer = ec2.describe_subnets(SubnetIds=[subnet])["Subnets"][0]["VpcId"]
    network["foundation"]["routes"] = [
        dict(subnet="app", destination="10.10.0.0/16", target="peer", next_hop=peer)
    ]
    post(endpoint + "/plan", dict(foundation=network["foundation"]))
    plan = complete("planned")
    post(endpoint + "/apply", dict(plan=plan["plan"]))
    result = complete("managed")
    assert any(x["address"] == "aws_route.net_custom_0" for x in result["facts"]["related"])
    pool_state = client.get("/pools").json()[0]
    assert pool_state["free"] == 0 and pool_state["leases"][0]["asset"] == result["id"]
    print("PASS: IPAM reserved, bound, applied and retained")
    obj = state.settings(result["id"])["key"]
    assert len(s3.list_object_versions(Bucket=bucket, Prefix=obj)["Versions"]) >= 2
    assert not (root / "states" / result["id"] / "terraform.tfstate").exists()
    assert not s3.list_objects_v2(Bucket=bucket, Prefix=obj + ".tflock").get("Contents")
    fixture.stdin.write("state-check\n")
    fixture.stdin.flush()
    assert fixture.stdout.readline().strip() == "True", "state credentials or locking mismatch"
    print("PASS: isolated S3 credentials, object versions, lock acquired and released")
    assert result["locked_routes"] == 1
    network["foundation"]["routes"] = []
    assert (
        client.post(endpoint + "/plan", json=dict(foundation=network["foundation"])).status_code == 409
    )
    ec2.create_tags(Resources=[result["facts"]["id"]], Tags=[{"Key": "Name", "Value": "outside-change"}])
    version = s3.head_object(Bucket=bucket, Key=obj)["VersionId"]
    post("/monitor/" + result["id"] + "/drift", {})
    assert worker.monitor_once()
    probe = next(x for x in client.get("/monitor").json() if x["id"] == result["id"])["probes"]["drift"]
    assert probe["state"] == "alert" and "tags" in str(probe) and "outside-change" not in str(probe), (
        probe
    )
    assert s3.head_object(Bucket=bucket, Key=obj)["VersionId"] == version
    print("PASS: tag drift detected without committing S3 state")
    print("PASS: append peering and route, reject removal")
    print("PASS: reverse discovery and ownership of foundation subnets")
    print("PASS: VPC, public and private subnets, IGW, NAT, S3 endpoint and route table associations")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        mirror = Path(".check/.terraform/providers").resolve()
        assert mirror.exists()
        cli = root / "mirror.tfrc"
        cli.write_text(
            'provider_installation {\n filesystem_mirror {\n path = "' + str(mirror) + '"\n }\n}\n'
        )
        from scripts.testdb import temporary_database

        test_dsn = temporary_database()
        for k in list(os.environ):
            if k.startswith(("AWS_", "TF_", "ATLAS_", "GOOGLE_", "ALICLOUD_")):
                os.environ.pop(k)
        os.environ.update(
            ATLAS_DATABASE_URL=test_dsn,
            ATLAS_DATA=tmp,
            TF_CLI_CONFIG_FILE=str(cli),
            CHECKPOINT_DISABLE="1",
            HOME=tmp,
        )
        fixture = subprocess.Popen(
            [".check/moto/bin/python", "-c", FIXTURE],
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        try:
            test_flow(root, fixture)
        finally:
            fixture.stdin.close()
            fixture.wait(timeout=10)
