import json
import time

import pytest
from fastapi.testclient import TestClient

from services import cluster
from services.common import db, identity


@pytest.fixture
def history_api(monkeypatch):
    user = dict(
        name="alice", admin=False, rules=[dict(actions=["view", "logs"], deny=False, resource="*")]
    )
    monkeypatch.setitem(cluster.app.dependency_overrides, identity, lambda: user)
    monkeypatch.setitem(
        cluster.CLUSTERS,
        "archive",
        dict(context="archive", project="lab", environment="dev", cloud="aws"),
    )

    def fake(context, ns, *args):
        if args[0] == "logs":
            return "useful line\nAuthorization: hidden"
        return json.dumps(
            dict(
                items=[
                    dict(
                        kind="Pod",
                        metadata=dict(name=name),
                        spec=dict(nodeName="node01"),
                        status=dict(phase="Pending"),
                    )
                    for name in ("one", "two")
                ]
            )
        )

    monkeypatch.setattr(cluster, "kube", fake)
    yield TestClient(cluster.app), user
    with db("cluster") as c:
        c.execute("DELETE FROM snapshots WHERE alias='archive'")


def test_read_after_disconnect_and_scope(history_api, monkeypatch):
    api, user = history_api
    user["rules"].append(dict(actions=["view"], deny=True, resource="Pod/two"))
    assert len(api.get("/archive/team/Pod").json()) == 1
    path = "/history/archive?ns=team&kind=Pod"
    monkeypatch.setattr(cluster, "kube", lambda *a: pytest.fail("snapshot must work offline"))
    assert api.get(path).json()[0]["objects"] == [dict(name="one", status="等待中")]
    user["name"] = "other"
    assert api.get(path).json() == []
    user.update(name="alice", rules=[])
    assert api.get(path).json() == []


def test_log_capture(history_api):
    api, user = history_api
    endpoint = "/archive/team/Pod/one/capture"
    params = dict(container="web", lines=40)
    for _ in range(11):
        api.post(endpoint, json=params).raise_for_status()
    with db("cluster") as c:
        blobs = c.execute("SELECT body FROM snapshots WHERE alias='archive'").fetchall()
        assert len(blobs) == 10
        assert all(b"useful" not in r[0] for r in blobs)
    path = "/history/archive?ns=team&kind=PodLog"
    rows = TestClient(cluster.app).get(path).json()
    assert len(rows) == 10 and rows[0]["text"] == "useful line\n[已隐藏敏感行]"
    user["rules"][0]["actions"] = ["view"]
    assert api.get(path).json() == []
    assert api.post(endpoint, json=params).status_code == 403
    with db("cluster") as c:
        c.execute("UPDATE snapshots SET at=? WHERE alias='archive'", (time.time() - 87000,))
    cluster.clean_history()
    with db("cluster") as c:
        assert not c.execute("SELECT 1 FROM snapshots WHERE alias='archive'").fetchone()


def test_metric_history(history_api, monkeypatch):
    api, user = history_api
    user["admin"] = True
    samples = iter(
        [
            dict(nodes=[dict(name="n", cpu="1", memory="1Gi")], services=None, capacity=True),
            dict(nodes=None, services=None),
        ]
    )
    monkeypatch.setattr(cluster.observability, "snapshot", lambda *args: next(samples))
    path = "/observe/archive"
    api.get(path).raise_for_status()
    result = api.get(path).json()
    assert result["nodes"] is None
    assert result["history"][0]["nodeSamples"][0]["cpu"] == "1"
    assert result["history"][0]["calls"] is None


@pytest.mark.parametrize("accessible", [True, False])
def test_single_node_usage(accessible):
    from fastapi import HTTPException

    def fake(context, ns, *args):
        if args[1] == "nodes":
            return json.dumps(
                dict(
                    items=[
                        dict(
                            metadata=dict(name="desktop"),
                            status=dict(allocatable=dict(cpu="4", memory="8Gi")),
                        )
                    ]
                )
            )
        if args[-1] == "/api/v1/nodes/desktop/proxy/stats/summary" and accessible:
            return json.dumps(
                dict(
                    node=dict(
                        nodeName="desktop",
                        cpu=dict(usageNanoCores=1500000, time="now"),
                        memory=dict(workingSetBytes=2048),
                    )
                )
            )
        raise HTTPException(403)

    result = cluster.observability.snapshot(fake, "local")
    assert result["capacity"] is not accessible
    assert result["nodes"][0]["cpu"] == ("1500000n" if accessible else "4")
    assert result["nodes"][0]["memory"] == ("2Ki" if accessible else "8Gi")


def test_sampler_and_pod_metrics(history_api, monkeypatch):
    api, user = history_api

    def fake(ctx, ns, *args):
        if args[-1].endswith("/nodes"):
            return json.dumps(
                dict(
                    items=[
                        dict(
                            metadata=dict(name="node"),
                            usage=dict(cpu="50m", memory="1Gi"),
                            timestamp="now",
                        )
                    ]
                )
            )
        if args[-1].endswith("/pods"):
            return json.dumps(
                dict(
                    items=[
                        dict(
                            metadata=dict(namespace="lab", name="api"),
                            containers=[
                                dict(usage=dict(cpu="0.1", memory="1Mi")),
                                dict(usage=dict(cpu="500000n", memory="1024Ki")),
                            ],
                        )
                    ]
                )
            )
        return 'atlas_duration_milliseconds_count{service_name="atlas-diagnostic-probe"} 1'

    monkeypatch.setattr(cluster, "kube", fake)
    cluster.collect("archive")
    assert api.get("/observe/archive").status_code == 403
    user["admin"] = True
    d = api.get("/observe/archive").json()
    assert d["pods"] == [dict(name="api", namespace="lab", cpu=100.5, memory=2)]
    assert d["services"] == [] and d["probe"]["calls"] == 1
    assert d["history"][1]["podCount"] == 1 and d["history"][1]["calls"] == 0
    assert "pods" not in d["history"][1]
