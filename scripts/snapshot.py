"""Offline Atlas backup. Requires an encrypted local filesystem for staging."""

import argparse
import fcntl
import os
import secrets
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = b"ATLAS01"
BLOCK = 1024 * 1024


def validate(root, restore=False):
    if (root / ".postgres").exists():
        raise ValueError("PostgreSQL 实例请使用专用备份流程，见 docs/17-postgresql.md")
    for name in ("iam.db", "cloud.db"):
        if not (root / name).is_file():
            raise ValueError("Missing " + name)
    for path in root.glob("*.db"):
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as c:
            if c.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Integrity check failed: " + path.name)
            if path.name == "iam.db" and restore:
                with c:
                    for table in ("sessions", "flows"):
                        c.execute("DELETE FROM " + table)
            if path.name == "cloud.db":
                for table in ("jobs", "scans", "deployments", "probes"):
                    if c.execute(
                        "SELECT 1 FROM "
                        + table
                        + " WHERE state IN ('queued','running','reserved') LIMIT 1"
                    ).fetchone():
                        raise ValueError("Drain pending work in " + table)


def files(root):
    for base, dirs, names in os.walk(root, onerror=raise_error):
        parent = Path(base)
        dirs[:] = [d for d in dirs if d not in (".terraform", "plugins")]
        for d in dirs:
            if (parent / d).is_symlink():
                raise ValueError("Unexpected linked directory")
        for name in names:
            if name in ("worker.lock", "worker.deadline", "worker.deadline.tmp"):
                continue
            path = parent / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("Regular data files required")
            yield path


def raise_error(exc):
    raise exc


def backup(root, dest, key):
    root = root.resolve(strict=True)
    if dest.resolve().is_relative_to(root):
        raise ValueError("Keep backups outside the data directory")
    with (root / "worker.lock").open("a") as lock, tempfile.TemporaryFile(dir=dest.parent) as raw:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        validate(root)
        with zipfile.ZipFile(raw, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for p in files(root):
                z.write(p, p.relative_to(root))
        raw.seek(0)
        nonce = secrets.token_bytes(12)
        enc = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
        with tempfile.NamedTemporaryFile(dir=dest.parent) as out:
            out.write(MAGIC + nonce)
            while data := raw.read(BLOCK):
                out.write(enc.update(data))
            out.write(enc.finalize() + enc.tag)
            out.flush()
            os.fsync(out.fileno())
            os.link(out.name, dest)


def restore(src, target, key):
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    with src.open("rb") as inp, tempfile.TemporaryFile(dir=target.parent) as raw:
        if inp.read(len(MAGIC)) != MAGIC:
            raise ValueError("Unknown archive format")
        nonce = inp.read(12)
        offset = inp.tell()
        size = inp.seek(-16, 2) - offset
        dec = Cipher(algorithms.AES(key), modes.GCM(nonce, inp.read(16))).decryptor()
        inp.seek(offset)
        while size > 0:
            data = inp.read(min(size, BLOCK))
            if not data:
                raise ValueError("Incomplete archive")
            raw.write(dec.update(data))
            size -= len(data)
        raw.write(dec.finalize())
        with tempfile.TemporaryDirectory(dir=target.parent) as stage, zipfile.ZipFile(raw) as z:
            root = Path(stage) / "data"
            root.mkdir(mode=0o700)
            for item in z.infolist():
                name = Path(item.filename)
                if name.is_absolute() or ".." in name.parts or item.is_dir():
                    raise ValueError("Unexpected path")
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(item) as source, path.open("xb") as dest:
                    shutil.copyfileobj(source, dest)
            validate(root, True)
            root.rename(target)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "restore"])
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--key-file", required=True, type=Path)
    args = parser.parse_args()
    if args.key_file.stat().st_mode & 0o077:
        parser.error("Key must be private (0600)")
    key = args.key_file.read_bytes()
    if len(key) != 32:
        parser.error("Expected 32 random bytes")
    if args.action == "backup" and args.key_file.resolve().is_relative_to(args.source.resolve()):
        parser.error("Keep the key outside the data directory")
    (backup if args.action == "backup" else restore)(args.source, args.destination, key)
    print("OK", args.action)
