import os
import sqlite3
from contextlib import closing

import pytest
from cryptography.exceptions import InvalidTag

from scripts.snapshot import backup, restore


def test_encrypted_roundtrip(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    for name, tables in (
        ("iam", ["sessions", "flows"]),
        ("cloud", ["jobs", "deployments", "scans", "probes"]),
        ("operations", ["machines"]),
    ):
        with closing(sqlite3.connect(root / (name + ".db"))) as c, c:
            for table in tables:
                c.execute("CREATE TABLE " + table + "(state TEXT)")
                c.execute("INSERT INTO " + table + " VALUES ('done')")
    (root / "connection.key").write_bytes(os.urandom(32))
    archive = tmp_path / "safe.atlas"
    key = os.urandom(32)
    backup(root, archive, key)
    assert archive.stat().st_mode & 0o077 == 0
    restored = tmp_path / "restored"
    with pytest.raises(InvalidTag):
        restore(archive, restored, os.urandom(32))
    assert not restored.exists()
    restore(archive, restored, key)
    assert (restored / "connection.key").read_bytes() == (root / "connection.key").read_bytes()
    with closing(sqlite3.connect(restored / "iam.db")) as c:
        assert not c.execute("SELECT * FROM sessions").fetchall()
    with closing(sqlite3.connect(restored / "operations.db")) as c:
        assert c.execute("SELECT * FROM machines").fetchone() == ("done",)
    with pytest.raises(FileExistsError):
        restore(archive, restored, key)
    with closing(sqlite3.connect(root / "cloud.db")) as c, c:
        c.execute("UPDATE jobs SET state='queued'")
    with pytest.raises(ValueError, match="Drain"):
        backup(root, tmp_path / "busy.atlas", key)
