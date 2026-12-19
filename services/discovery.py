from .catalog import PROVIDERS


def discovery(row):
    cloud = row["cloud"]
    name, source, version = PROVIDERS[cloud]
    provider = {"region": row["region"]}
    if cloud == "aws":
        data = {
            "aws_caller_identity": {},
            "aws_subnets": {},
            "aws_security_groups": {},
            "aws_availability_zones": {"state": "available"},
        }
        values = {
            "account": "aws_caller_identity.current.account_id",
            "subnets": "aws_subnets.current.ids",
            "groups": "aws_security_groups.current.ids",
            "zones": "aws_availability_zones.current.names",
        }
    elif cloud == "ali":
        data = {
            "alicloud_account": {},
            "alicloud_vswitches": {},
            "alicloud_security_groups": {},
            "alicloud_zones": {},
        }
        values = {
            "account": "alicloud_account.current.id",
            "subnets": "alicloud_vswitches.current.ids",
            "groups": "alicloud_security_groups.current.ids",
            "zones": "alicloud_zones.current.ids",
        }
    else:
        provider["project"] = row["gcp"]
        data = {
            "google_project": {"project_id": row["gcp"]},
            "google_compute_subnetworks": {},
            "google_compute_zones": {},
        }
        values = {
            "account": "google_project.current.project_id",
            "subnets": "google_compute_subnetworks.current.subnetworks[*].name",
            "zones": "google_compute_zones.current.names",
        }
    return {
        "terraform": {"required_providers": {name: dict(source=source, version=version)}},
        "provider": {name: provider},
        "data": {k: {"current": v} for k, v in data.items()},
        "output": {k: {"value": "${data." + v + "}"} for k, v in values.items()},
    }
