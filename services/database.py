"""PostgreSQL transactions. One database per installation, one bounded pool per process."""

import os
import threading
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg_pool import ConnectionPool

SQL = Path(__file__).parent
_LOCK = threading.RLock()
_pool = None
DOMAINS = {"iam": 1, "cloud": 2, "cluster": 3, "operations": 4, "audit": 5}


def dsn():
    value = os.environ.get("ATLAS_DATABASE_URL")
    if not value:
        raise RuntimeError("请配置 ATLAS_DATABASE_URL 指向独立 PostgreSQL 数据库")
    return value


def history_indexes(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS atlas.archive_queue(
          seq BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,source TEXT NOT NULL,target TEXT NOT NULL,
          component TEXT NOT NULL,stamp BIGINT NOT NULL,UNIQUE(source,target,component,stamp));
        CREATE TABLE IF NOT EXISTS atlas.archive_stats(id INTEGER PRIMARY KEY, exported BIGINT, expired BIGINT,last_sent DOUBLE PRECISION);
        INSERT INTO atlas.archive_stats VALUES (1,0,0,NULL) ON CONFLICT DO NOTHING;
        CREATE TABLE IF NOT EXISTS atlas.archive_targets(asset TEXT PRIMARY KEY,latest BIGINT NOT NULL);
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS telemetry_logs ON atlas.telemetry(at) WHERE lines!='[]'")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS telemetry_search ON atlas.telemetry(asset,at DESC,component)"
    )


def initialize(conn, root, loader=None, *, preview=False):
    # DDL, data copy, validation and trigger installation commit together.
    conn.execute("SELECT pg_advisory_xact_lock(9210,0)")
    tenant = os.getenv("ATLAS_TENANT", "")
    marker = root / ".postgres"
    if (root / ".tenant").exists() and (root / ".tenant").read_text() != tenant:
        raise RuntimeError("数据卷租户不匹配")
    if conn.execute("SELECT to_regclass('atlas.metadata')").fetchone()[0]:
        meta = conn.execute("SELECT version,tenant,legacy,volume FROM atlas.metadata").fetchone()
        if not meta or meta[:2] != (1, tenant):
            raise RuntimeError("数据库版本或租户不匹配")
        if loader:
            raise RuntimeError("目标数据库已初始化，禁止覆盖")
        if not marker.is_file() or marker.read_text() != meta[3]:
            raise RuntimeError("数据库和密钥卷不匹配，请恢复配套备份")
        if not meta[2] and any(root.glob("*.db")):
            raise RuntimeError("数据卷含未迁移的旧库，请核对数据库连接")
        history_indexes(conn)
        return
    if not loader and any(root.glob("*.db")):
        raise RuntimeError("发现旧数据库，请先停服并运行 services.migrate_postgres")
    if marker.exists():
        raise RuntimeError("已绑定的数据卷不能连接空库，请恢复原数据库")
    conn.execute("CREATE SCHEMA atlas")
    conn.execute("SET LOCAL search_path TO atlas")
    conn.execute(
        "CREATE TABLE metadata(version integer PRIMARY KEY, tenant text NOT NULL, legacy boolean NOT NULL,volume text NOT NULL)"
    )
    conn.execute((SQL / "schema.sql").read_text())
    if loader:
        loader(conn, root)
    history_indexes(conn)
    conn.execute((SQL / "triggers.sql").read_text())
    volume = os.urandom(24).hex()
    conn.execute("INSERT INTO metadata VALUES (1,%s,%s,%s)", (tenant, bool(loader), volume))
    if not preview:
        with marker.open("x") as f:
            f.write(volume)


def pool(root):
    global _pool
    with _LOCK:
        if _pool is None:
            url = dsn()
            with psycopg.connect(url, connect_timeout=5) as conn:
                initialize(conn, root)
            _pool = ConnectionPool(
                url,
                min_size=0,
                max_size=int(os.getenv("ATLAS_POOL_SIZE", "12")),
                timeout=8,
                kwargs=dict(
                    connect_timeout=5,
                    options="-c search_path=atlas -c lock_timeout=15000 -c statement_timeout=45000",
                ),
                check=ConnectionPool.check_connection,
                open=True,
            )
        return _pool


class Row(tuple):
    def keys(self):
        return self.names

    def __getitem__(self, key):
        return super().__getitem__(self.names.index(key) if isinstance(key, str) else key)


def row_factory(cursor):
    names = tuple(d.name for d in cursor.description or ())

    def make(values):
        row = Row(values)
        row.names = names
        return row

    return make


class Session:
    def __init__(self, conn, domain):
        self.conn = conn
        self.domain = domain

    def lock(self):
        # Short cross-table state transitions, never held during cloud calls.
        self.execute("SELECT pg_advisory_xact_lock(9210,?)", (DOMAINS[self.domain],))

    def execute(self, statement, params=None):
        return self.conn.cursor(row_factory=row_factory).execute(statement.replace("?", "%s"), params)

    def executemany(self, statement, rows):
        return self.conn.cursor().executemany(statement.replace("?", "%s"), rows)

    def transaction(self):
        return self.conn.transaction()


@contextmanager
def connect(root, domain):
    with pool(root).connection() as conn:
        yield Session(conn, domain)
