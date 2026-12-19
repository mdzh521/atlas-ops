"""Single-instance incident outbox. Never hold a PostgreSQL transaction during HTTP."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
import uuid

import httpx
from fastapi import APIRouter, Depends

from .common import check, db, identity

router = APIRouter()
URL = os.getenv("ATLAS_ALERT_URL", "").strip()
KEY = os.getenv("ATLAS_ALERT_KEY", "").encode()
DELAYS = (15, 60, 300, 900)


def configured():
    if not URL and not KEY:
        return "disabled"
    try:
        u = httpx.URL(URL)
        if u.scheme == "https" and u.host and not u.userinfo and not u.fragment and len(KEY) >= 32:
            return "enabled"
    except (httpx.InvalidURL, ValueError):
        pass
    return "invalid"


def destination():
    return hashlib.sha256(URL.encode()).hexdigest()


def enqueue(c, m, incident, phase, at, title):
    if configured() != "enabled":
        return
    key = uuid.uuid4().hex
    payload = dict(
        id=key,
        incident=incident["id"],
        phase=phase,
        at=at,
        started=incident["started"],
        kind=incident["kind"],
        title=title,
        machine=m["id"],
        name=m["name"],
        project=m["project"],
        environment=m["environment"],
        cloud=m["cloud"],
    )
    c.execute(
        "INSERT INTO deliveries VALUES(?,?,?,?,?,?,'pending',0,?,'')",
        (key, destination(), incident["id"], phase, at, json.dumps(payload, ensure_ascii=False), at),
    )


def claim(now):
    with db("operations") as c:
        c.lock()
        row = c.execute(
            """SELECT * FROM deliveries d WHERE destination=? AND state='pending' AND due<=?
        AND NOT EXISTS (SELECT 1 FROM deliveries older WHERE older.incident=d.incident
        AND older.destination=d.destination AND older.ordinal<d.ordinal AND older.state='pending')
        ORDER BY due,ordinal LIMIT 1 FOR UPDATE OF d SKIP LOCKED""",
            (destination(), now),
        ).fetchone()
        if not row:
            return None
        c.execute("UPDATE deliveries SET attempts=attempts+1,due=? WHERE id=?", (now + 30, row["id"]))
        return dict(row)


def finish(row, success, result):
    n = row["attempts"]
    state = "sent" if success else "failed" if n >= len(DELAYS) else "pending"
    due = time.time() + (DELAYS[n] if state == "pending" else 0)
    with db("operations") as c:
        c.execute(
            "UPDATE deliveries SET state=?,result=?,due=? WHERE id=? AND attempts=?",
            (state, result, due, row["id"], n + 1),
        )


async def deliver(client):
    if configured() != "enabled":
        return False
    row = await asyncio.to_thread(claim, time.time())
    if row is None:
        return False
    body = row["payload"].encode()
    ts = str(int(time.time()))
    signature = hmac.new(KEY, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Atlas-Timestamp": ts,
        "X-Atlas-Signature": signature,
        "Idempotency-Key": row["id"],
    }
    try:
        async with asyncio.timeout(8):
            async with client.stream(
                "POST", URL, content=body, headers=headers, follow_redirects=False
            ) as response:
                status = response.status_code
        ok, result = 200 <= status < 300, f"HTTP {status}"
    except (httpx.HTTPError, TimeoutError, httpx.InvalidURL):
        ok, result = False, "网络异常或超时"
    await asyncio.to_thread(finish, row, ok, result)
    return True


def cleanup():
    with db("operations") as c:
        with c.transaction():
            c.execute(
                "DELETE FROM deliveries WHERE ordinal IN (SELECT ordinal FROM deliveries WHERE created<? LIMIT 1000)",
                (time.time() - 30 * 86400,),
            )


async def run():
    if configured() != "enabled":
        if configured() == "invalid":
            logging.error("Invalid Atlas notification configuration, delivery disabled")
        return
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        while True:
            try:
                if await deliver(client):
                    continue
            except Exception:
                logging.error("Notification delivery loop interrupted, retrying")
            await asyncio.sleep(3)


@router.get("/deliveries")
def history(u=Depends(identity)):
    check(u["admin"], "仅管理员可查看投递记录", 403)
    with db("operations") as c:
        counts = {r[0]: r[1] for r in c.execute("SELECT state,count(*) FROM deliveries GROUP BY state")}
        rows = [
            dict(r)
            for r in c.execute(
                """SELECT d.id,d.phase,d.created,d.attempts,d.result,d.state,d.due,
            d.destination=? AS current,(d.payload::json->>'name') AS name,(d.payload::json->>'title') AS title
            FROM deliveries d ORDER BY d.created DESC,d.ordinal DESC LIMIT 100""",
                (destination(),),
            )
        ]
    return dict(config=configured(), counts=counts, rows=rows)
