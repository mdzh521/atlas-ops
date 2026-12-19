mock_provider "aws" {
  mock_data "aws_subnet" {
    defaults = { vpc_id = "vpc-0123456789abcdef0" }
  }
}
mock_provider "alicloud" {
  mock_data "alicloud_vswitches" {
    defaults = { vswitches = [{ vpc_id = "vpc-sample" }] }
  }
}
mock_provider "google" {
  mock_data "google_compute_subnetwork" {
    defaults = { network = "projects/atlas-sample/global/networks/network" }
  }
}
run "catalog" {
  command = plan
  assert {
    condition = aws_instance.managed.ami == "ami-0123456789abcdef0" && google_compute_instance.managed.name == "atlas-sample" && alicloud_instance.managed.instance_name == "atlas-sample"
    error_message = "Unexpected VM settings"
  }
  assert {
    condition = aws_security_group.host.vpc_id == "vpc-0123456789abcdef0" && alicloud_security_group.host.vpc_id == "vpc-sample" && length(google_compute_instance.managed.tags) == 1
    error_message = "Network selection mismatch"
  }
}

run "provision" {
  command = apply
  assert {
    condition = aws_route.net_apps.nat_gateway_id == aws_nat_gateway.net_shared.id && contains(aws_vpc_endpoint.net_s3.route_table_ids,aws_route_table.net_apps.id) && aws_route_table_association.net_edge.subnet_id == aws_subnet.net_edge.id
    error_message = "VPC routes and S3 endpoint must use the selected subnets and route tables."
  }
  assert {
    condition = alicloud_route_table_attachment.net_apps.vswitch_id == alicloud_vswitch.net_apps.id && alicloud_route_entry.net_apps.nexthop_id == alicloud_nat_gateway.net_nat.id && google_compute_router_nat.net_nat.router == google_compute_router.net_router.name
    error_message = "Network address translation references do not match."
  }
  assert {
    condition = contains(aws_instance.managed.vpc_security_group_ids, aws_security_group.host.id) && contains(alicloud_instance.managed.security_groups, alicloud_security_group.host.id)
    error_message = "Compute instances must use the new security groups."
  }
}
