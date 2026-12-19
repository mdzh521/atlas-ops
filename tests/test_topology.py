import pytest
from fastapi import HTTPException

from services import topology

GCP = dict(cloud="gcp", gcp="lab", region="us-east1")
NET = "projects/lab/global/networks/test"


@pytest.mark.parametrize(
    "product,vpc",
    [
        ("gcp.network", NET.replace("lab", "other")),
        ("gcp.network", NET + "/../../other"),
        ("gcp.network_subnet", NET),
        ("aws.network", "vpc-${file(x)}"),
        ("ali.server", "vpc-123"),
    ],
)
def test_invalid_target(product, vpc):
    with pytest.raises(HTTPException):
        topology.validate({**GCP, "cloud": product.split(".")[0]}, product, vpc)


def test_google_scope():
    url = "https://compute.googleapis.com/compute/v1/" + NET

    def fetch(path, q):
        if path.endswith(NET):
            return dict(selfLink=url, mtu=1500)
        kind = path.split("/")[-1]
        if kind in ("routers", "subnetworks"):
            assert "/regions/us-east1/" in path
        if not q:
            return dict(items=[dict(network=url + "-other")], nextPageToken="two")
        assert q == {"pageToken": "two"}
        return dict(
            items=[
                dict(
                    network=url,
                    name="lab",
                    **{
                        "routers": dict(
                            nats=[dict(name="out", subnetworks=[dict(name="/subnetworks/lab")])]
                        ),
                        "subnetworks": dict(ipCidrRange="10.0.0.0/24"),
                        "routes": dict(destRange="0.0.0.0/0", nextHopGateway="internet"),
                        "firewalls": {},
                    }[kind],
                )
            ]
        )

    result = topology.google(GCP, NET, fetch)
    assert result["groups"] == ["lab"]
    assert result["subnets"][0]["external"] == "projects/lab/regions/us-east1/subnetworks/lab"
    assert result["subnets"][0]["params"]["private_ip_google_access"] is False
    assert result["nats"] == [["lab/out", "lab", "PUBLIC"]]
    assert result["routes"]["VPC"][0][1] == "internet"


def test_ali_mapping():
    cfg = topology.ali_config(dict(cloud="ali", region="cn-hangzhou"), "vpc-01")
    assert "resource" not in cfg and "provider" in cfg
    result = topology.ali(
        "vpc-01",
        dict(
            vpcs=[
                dict(
                    id="vpc-01",
                    description="",
                    cidr_block="10.0.0.0/16",
                    ipv6_cidr_block="",
                    route_table_id="main",
                )
            ],
            tables=[dict(id="rtb-01", vpc_id="vpc-01", vswitch_ids=["vsw-01"])],
            routes={"rtb-01": [["0.0.0.0/0", "nat-01", "NatGateway", "Available"]]},
            vswitches=[
                dict(
                    id="vsw-01",
                    vpc_id="vpc-01",
                    description="",
                    zone_id="a",
                    route_table_id="",
                    cidr_block="10.0.1.0/24",
                )
            ],
            groups=[dict(vpc_id="vpc-other", id="sg-other")],
            gateways=[dict(id="nat-01", vpc_id="vpc-01", vswitch_id="vsw-01", status="Available")],
        ),
    )
    assert result["subnets"][0]["table"] == "rtb-01"
    assert result["routes"]["rtb-01"][0][1] == result["nats"][0][0]
    assert not result["groups"]


def test_main_route_and_pagination():
    class EC2:
        def describe_vpcs(self, **kw):
            return dict(Vpcs=[dict(VpcId="vpc-a", CidrBlock="10.0.0.0/16", InstanceTenancy="default")])

        def describe_vpc_attribute(self, Attribute, **kw):
            return {"E" + Attribute[1:]: {"Value": True}}

        def describe_route_tables(self, **kw):
            return dict(
                RouteTables=[
                    dict(VpcId="vpc-a", RouteTableId="main", Associations=[dict(Main=True)], Routes=[])
                ]
            )

        def describe_subnets(self, **kw):
            if "NextToken" not in kw:
                return dict(Subnets=[dict(VpcId="vpc-x")], NextToken="next")
            return dict(
                Subnets=[
                    dict(
                        VpcId="vpc-a",
                        SubnetId="subnet-b",
                        AvailabilityZone="a",
                        MapPublicIpOnLaunch=False,
                    )
                ]
            )

        def describe_security_groups(self, **kw):
            return dict(SecurityGroups=[])

        def describe_vpc_endpoints(self, **kw):
            return dict(VpcEndpoints=[])

        def describe_nat_gateways(self, **kw):
            return dict(NatGateways=[])

    result = topology.aws(EC2(), "vpc-a")
    (sub,) = result["subnets"]
    assert sub["implicit"] and sub["table"] == "main"
