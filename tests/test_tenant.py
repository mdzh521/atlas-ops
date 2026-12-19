import pytest
import yaml

from scripts.tenant import provision
from services.common import bind_volume


def test_tenant_volume_lock(tmp_path):
    bind_volume(tmp_path, "tenant-one")
    bind_volume(tmp_path, "tenant-one")
    for other in ("tenant-two", ""):
        with pytest.raises(RuntimeError):
            bind_volume(tmp_path, other)
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "iam.db").touch()
    with pytest.raises(RuntimeError):
        bind_volume(legacy, "other")


def test_tenant_profiles(tmp_path):
    def config(slug, port):
        path = provision(slug, port, tmp_path)
        return yaml.safe_load((path / "compose.yaml").read_text())

    a, b = config("tenant-a", 9301), config("tenant-b", 9302)
    assert a["name"] != b["name"]
    assert (
        a["services"]["worker"]["environment"]["ATLAS_STATE_PREFIX"]
        != b["services"]["worker"]["environment"]["ATLAS_STATE_PREFIX"]
    )
    assert a["services"]["cloud"]["environment"]["ATLAS_LIVE"] == "0"
    assert not any("./private" in v for s in a["services"].values() for v in s.get("volumes", []))
    with pytest.raises(FileExistsError):
        config("tenant-a", 9303)
    with pytest.raises(ValueError):
        config("../outside", 9304)
