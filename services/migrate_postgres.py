"""One-shot, offline legacy import. No application modules or writes to the source."""

import argparse
import fcntl
import hashlib
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import psycopg
from psycopg import sql

from . import database

ORDERED = {"events", "jobs", "runs", "connections", "deliveries"}


def expected():
    domain = None
    tables = {}
    for line in (database.SQL / "schema.sql").read_text().splitlines():
        if line.startswith("-- "):
            domain = line[3:]
        if match := re.match(r"CREATE TABLE (\w+)", line):
            tables[match[1]] = domain
    return tables


def digest(row):
    return int.from_bytes(hashlib.sha256(repr(tuple(row)).encode()).digest(), "big")


def copy_table(conn, src, name):
    columns = [row[1] for row in src.execute(f'PRAGMA table_info("{name}")')]
    cols = ["username" if col == "user" else col for col in columns]
    if name in ORDERED:
        columns.append("rowid")
        cols.append("ordinal")
    spec = dict(
        conn.execute(
            "SELECT column_name,data_type FROM information_schema.columns WHERE table_schema='atlas' AND table_name=%s",
            (name,),
        )
    )
    if not set(cols) <= spec.keys() or set(spec) - set(cols) - {
        "kind" if name == "run_steps" else "live" if name == "jobs" else ""
    }:
        raise ValueError("不支持的旧表结构 " + name)
    fields = sql.SQL(",").join(map(sql.Identifier, cols))
    table = sql.Identifier(name)
    read = (
        "SELECT "
        + ",".join('"' + col.replace('"', '""') + '"' for col in columns)
        + ' FROM "'
        + name
        + '"'
    )
    count = checksum = 0
    with conn.cursor().copy(sql.SQL("COPY {} ({}) FROM STDIN").format(table, fields)) as writer:
        for row in src.execute(read):
            data = tuple(
                float(x) if spec[k] == "double precision" and x is not None else x
                for k, x in zip(cols, row)
            )
            writer.write_row(data)
            checksum += digest(data)
            count += 1
    # Compare unordered multisets, including duplicate rows and binary fields.
    seen = 0
    with conn.cursor(name="verify_" + name) as cur:
        cur.execute(sql.SQL("SELECT {} FROM {}").format(fields, table))
        for row in cur:
            checksum -= digest(row)
            seen += 1
    if checksum or seen != count:
        raise ValueError("数据不一致 " + name)
    for (column,) in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='atlas' AND table_name=%s AND is_identity='YES'",
        (name,),
    ):
        top = (
            conn.execute(
                sql.SQL("SELECT max({}) FROM {}").format(sql.Identifier(column), table)
            ).fetchone()[0]
            or 0
        )
        if src.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
            prev = src.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (name,)).fetchone()
            if prev:
                top = max(top, prev[0])
        if top:
            conn.execute(
                "SELECT setval(pg_get_serial_sequence(%s,%s),%s)", ("atlas." + name, column, top)
            )
    return count


def load(conn, root):
    tables = expected()
    total = 0
    copied = set()
    for path in sorted(root.glob("*.db")):
        if path.is_symlink() or path.stem not in database.DOMAINS:
            raise ValueError("未知数据文件 " + path.name)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src:
            src.execute("BEGIN")
            if src.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("源库完整性检查失败 " + path.name)
            names = [
                r[0]
                for r in src.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            ]
            for name in names:
                if tables.get(name) != path.stem:
                    raise ValueError("未知表 " + name)
                if (
                    name in ("jobs", "scans", "deployments", "probes")
                    and src.execute(
                        f"SELECT 1 FROM {name} WHERE state IN ('reserved','running','queued') LIMIT 1"
                    ).fetchone()
                ):
                    raise ValueError("请先排空任务 " + name)
                if (
                    name == "connections"
                    and src.execute(
                        "SELECT 1 FROM connections WHERE status='checking' LIMIT 1"
                    ).fetchone()
                ):
                    raise ValueError("请等待连接校验完毕")
                total += copy_table(conn, src, name)
                copied.add(name)
            print(path.name, len(names), "tables verified")
    if (
        not {"users", "assets", "jobs"} <= copied
        or not conn.execute("SELECT 1 FROM users WHERE name='admin'").fetchone()
    ):
        raise ValueError("源数据不完整，缺少身份或云资源数据")
    print(len(copied), "tables", total, "rows verified")


def migrate(root, commit=False):
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with psycopg.connect(database.dsn(), connect_timeout=5) as conn:
            database.initialize(conn, root, load, preview=not commit)
            if not commit:
                conn.rollback()
    print("committed" if commit else "validated and rolled back")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", action="store_true")
    args = parser.parse_args()
    migrate(Path(os.getenv("ATLAS_DATA", "var")).resolve(strict=True), args.commit)
