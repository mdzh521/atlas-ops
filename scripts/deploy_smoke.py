"""Run inside the IAM container of a disposable preview deployment only."""

import os
import sys
import time
from pathlib import Path

import httpx

url, mode = sys.argv[1:]
assert mode in ("create", "check")
with httpx.Client(base_url=url, headers={"X-Atlas": "1"}, trust_env=False, timeout=10) as client:

    def api(path, data=None):
        r = client.get("/api/" + path) if data is None else client.post("/api/" + path, json=data)
        r.raise_for_status()
        return r.json()

    assert client.get("/health").json()["service"] == "gateway"
    assert client.get("/ready").status_code == 200
    assert "Atlas Ops" in client.get("/").text
    password = (Path(os.environ["ATLAS_DATA"]) / "initial-password").read_text().strip()
    api("iam/login", {"name": "admin", "password": password})
    assert api("iam/me")["admin"]
    assert api("operations/deliveries")["config"] == "disabled"
    catalog = api("cloud/catalog")
    assert not catalog["live"] and len(catalog["products"]) == 24
    assert not api("cluster/contexts")["clusters"]
    assert api("cloud/connections")["items"] == []
    template = {
        "product": "aws.server",
        "project": "lab",
        "environment": "test",
        "region": "ap-southeast-1",
        "name": "atlas-linked-test",
        "params": {"subnet_id": "subnet-demo", "ami": "ami-demo"},
        "apps": [
            {
                "name": "PostgreSQL",
                "port": 6543,
                "memory": 1024,
                "cpus": 1,
                "option": 100,
                "version": "16",
            }
        ],
        "security": {"sources": {"PostgreSQL": ["10.10.2.0/24"]}},
    }
    review = api("cloud/review", template)
    assert not review["live"] and review["rules"][0]["port"] == 6543
    assert "aws_security_group.host" in review["resources"]
    assert (
        "0.0.0.0:6543:5432"
        in api("cloud/preview", template)["resource"]["aws_instance"]["managed"]["user_data"]
    )
    if mode == "create":
        assert not api("cloud/assets"), "Only run on a fresh test instance"
        api(
            "cloud/assets",
            {
                "product": "aws.network",
                "project": "lab",
                "name": "atlas-deploy-test",
                "environment": "test",
                "region": "ap-southeast-1",
                "params": {"cidr_block": "10.90.0.0/16"},
            },
        )
    for _ in range(20):
        records = api("cloud/assets")
        if len(records) == 1 and records[0]["state"] == "preview":
            break
        time.sleep(1)
    assert len(records) == 1 and records[0]["state"] == "preview"
    assert records[0]["spec"]["name"] == "atlas-deploy-test"
    dash = api("cloud/dashboard")
    if mode == "create":
        assert dash["items"][0]["jobs"] == [[0, 1, 0]] and dash["items"][0]["week"] == [[0, 1, 0]]
    group = {"name": "HTTP 验收", "projects": ["lab", "future-project"]}
    if mode == "create":
        assert not dash["groups"]
        key = api("cloud/project-groups", group)["id"]
        url = "/api/cloud/project-groups/" + key
        change = dict(**group, revision=1)
        assert client.put(url, json=change).status_code == 200
        assert client.put(url, json=change).status_code == 409
        api(
            "cloud/dashboard/views",
            dict(name="每周视图", pinned=True, filters=dict(group=key, period="7d")),
        )
    else:
        assert len(dash["groups"]) == 1
        saved = dash["groups"][0]
        assert saved["revision"] == 2 and saved["projects"] == ["future-project", "lab"]
        pinned = dash["views"][0]
        assert (
            pinned["pinned"]
            and pinned["filters"]["group"] == saved["id"]
            and pinned["filters"]["period"] == "7d"
        )
        assert (
            client.delete("/api/cloud/dashboard/views/" + pinned["id"] + "?revision=1").status_code
            == 200
        )
        assert not api("cloud/dashboard")["views"]
        url = "/api/cloud/project-groups/" + saved["id"]
        assert client.delete(url + "?revision=2").status_code == 200
        assert not api("cloud/dashboard")["groups"] and len(api("cloud/assets")) == 1
    if mode == "create":
        from services import sensor

        registration = api(
            "operations/machines", dict(project="lab", environment="test", name="linux-smoke", logs=True)
        )
        frame = sensor.sample()
        frame["lines"] = ["atlas probe ok", "password=filtered"]
        response = client.post(
            "/api/operations/report", json=frame, headers={"X-Machine-Token": registration["token"]}
        )
        assert response.json() == {"logs": True}, response.status_code
    machines = api("operations/machines")
    assert len(machines) == 1 and machines[0]["frame"]["cores"] > 0
    machine = machines[0]["id"]
    assert [x["text"] for x in api("operations/logs", dict(source="machine", key=machine))["rows"]] == [
        "atlas probe ok"
    ]
    if mode == "check":
        api("operations/machines/" + machine + "/access/disable", {})
        assert api("operations/machines")[0]["state"] == "disabled"
    assert any(item["event"] == "worker.preview" for item in api("iam/audit"))
    api("iam/logout", {})
    assert client.get("/api/iam/me").status_code == 401
    assert client.get("/api/cloud/dashboard").status_code == 401
    print(
        "PASS",
        str(client.base_url),
        mode,
        "gateway, IAM, 24 products, EC2 + SG + PostgreSQL review, cluster API, worker preview, dashboard, personal home, project groups, Linux sensor, log filtering, audit, logout",
    )
