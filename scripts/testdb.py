"""Create a randomly named disposable Postgres database on a dedicated test server."""

import atexit
import os
import uuid

import psycopg
from psycopg.conninfo import make_conninfo

admin = os.environ.get("ATLAS_TEST_PG")
if not admin:
    raise RuntimeError("Use sh verify.sh or configure ATLAS_TEST_PG for an isolated test instance")


def temporary_database():
    name = "atlas_test_" + uuid.uuid4().hex
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute("CREATE DATABASE " + name)

    def cleanup():
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute("DROP DATABASE " + name + " WITH (FORCE)")

    atexit.register(cleanup)
    return make_conninfo(admin, dbname=name)
