"""Legacy import must be atomic and preserve old workflows and sequences."""

import sqlite3
from contextlib import closing

import psycopg
import pytest

from scripts.testdb import temporary_database
from services import database
from services.migrate_postgres import migrate


def test_migrate_run_steps(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_DATABASE_URL", temporary_database())
    with closing(sqlite3.connect(tmp_path / "cloud.db")) as c:
        c.executescript("""
        CREATE TABLE assets(id TEXT PRIMARY KEY,spec TEXT,name TEXT, product TEXT,region TEXT,project TEXT,environment TEXT,external TEXT,state TEXT,facts TEXT,plan TEXT,updated REAL);
        CREATE TABLE jobs(id TEXT PRIMARY KEY,asset TEXT,actor TEXT,operation TEXT,state TEXT,created REAL,finished REAL,result TEXT);
        INSERT INTO jobs VALUES('old','server','admin','plan','queued',500.25,NULL,NULL);
        CREATE TABLE run_steps(run TEXT,pos INTEGER,asset TEXT,state TEXT,result TEXT,PRIMARY KEY(run,pos));
        INSERT INTO run_steps VALUES('old',0,'server','checking','');
        """)
    with closing(sqlite3.connect(tmp_path / "iam.db")) as c:
        c.executescript("""
        CREATE TABLE users(name TEXT PRIMARY KEY,password,teams,disabled);
        INSERT INTO users VALUES('admin','test','[]',0);
        CREATE TABLE grants(id INTEGER PRIMARY KEY AUTOINCREMENT,policy);
        INSERT INTO grants VALUES(14,'{}');
        """)
    with pytest.raises(ValueError, match="排空"):
        migrate(tmp_path, True)
    with closing(sqlite3.connect(tmp_path / "cloud.db")) as c, c:
        c.execute("UPDATE jobs SET state='failed'")
    migrate(tmp_path)
    with psycopg.connect(database.dsn()) as conn:
        assert conn.execute("SELECT to_regclass('atlas.metadata')").fetchone() == (None,)
    migrate(tmp_path, True)
    with psycopg.connect(database.dsn()) as conn:
        assert conn.execute("SELECT kind,state FROM atlas.run_steps").fetchone() == ("drift", "checking")
        assert conn.execute("SELECT live,created FROM atlas.jobs").fetchone() == (0, 500.25)
        assert conn.execute("INSERT INTO atlas.grants(policy) VALUES('{}') RETURNING id").fetchone() == (
            15,
        )
        assert conn.execute("SELECT count(*) FROM atlas.notices").fetchone() == (0,)
    other = tmp_path / "other"
    other.mkdir()
    with psycopg.connect(database.dsn()) as conn, pytest.raises(RuntimeError, match="不匹配"):
        database.initialize(conn, other)
    with pytest.raises(RuntimeError, match="禁止覆盖"):
        migrate(tmp_path, True)
