"""Run offline on a separate signing host. Never distribute the private key."""

import argparse
import base64
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def encode(value):
    return base64.b64encode(value).decode("ascii")


def sign(key, terms):
    raw = json.dumps(terms, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return encode(raw) + "." + encode(key.sign(raw))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--key", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    issue = sub.add_parser("issue")
    for name, kind in [
        ("instance", str),
        ("customer", str),
        ("seats", int),
        ("serial", int),
        ("expires", str),
    ]:
        issue.add_argument("--" + name, type=kind, required=True)
    args = parser.parse_args()
    if args.command == "init":
        key = Ed25519PrivateKey.generate()
        with os.fdopen(os.open(args.key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(key.private_bytes_raw())
        print(encode(key.public_key().public_bytes_raw()))
        return
    key = Ed25519PrivateKey.from_private_bytes(args.key.read_bytes())
    end = int(datetime.strptime(args.expires, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    if (
        not 1 <= args.seats <= 1000000
        or not 1 <= args.serial <= 2**53 - 1
        or not 1 <= len(args.customer.strip()) <= 120
    ):
        parser.error("签发参数无效")
    print(
        sign(
            key,
            dict(
                instance=uuid.UUID(args.instance).hex,
                customer=args.customer.strip(),
                seats=args.seats,
                serial=args.serial,
                expires=end,
            ),
        )
    )


if __name__ == "__main__":
    main()
