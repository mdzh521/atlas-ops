"""Optional single-tenant ClickHouse history, with a transactional PostgreSQL outbox."""

import asyncio
import json
import logging
import os
import time
from pathlib import Path

import httpx
from fastapi import HTTPException

from .common import check, db
from .history import DAY, severity

ENABLED = os.getenv("ATLAS_ARCHIVE_ENABLED") == "1"
URL = os.getenv("ATLAS_ARCHIVE_URL", "")
DDL = """CREATE TABLE IF NOT EXISTS archive_samples(
 source LowCardinality(String), target String, component LowCardinality(String),
 stamp DateTime('UTC'), version UInt64, cpu Nullable(Float64), memory Nullable(Float64),
 disk Nullable(Float64), logs Array(Tuple(String,String)) TTL stamp + INTERVAL 30 DAY
) ENGINE=ReplacingMergeTree(version)
PARTITION BY toYYYYMM(stamp) ORDER BY (source,target,stamp,component)
TTL stamp + INTERVAL 90 DAY"""
last_success = None
available = False


def enqueue(c, source, key, component, stamp):
    if ENABLED:
        if source == "middleware":
            c.execute(
                """INSERT INTO archive_targets VALUES(?,?) ON CONFLICT(asset)
                       DO UPDATE SET latest=greatest(archive_targets.latest,excluded.latest)""",
                (key, stamp),
            )
        c.execute(
            """INSERT INTO archive_queue(source,target,component,stamp) VALUES(?,?,?,?)
        ON CONFLICT(source,target,component,stamp) DO UPDATE SET seq=DEFAULT""",
            (source, key, component, stamp),
        )


def request(query, body=""):
    password = (
        os.getenv("ATLAS_ARCHIVE_PASSWORD")
        or Path(os.environ["ATLAS_ARCHIVE_PASSWORD_FILE"]).read_text().strip()
    )
    if not password or not URL:
        raise ValueError("archive configuration")
    with httpx.Client(timeout=12, trust_env=False, auth=("atlas", password)) as client:
        r = client.post(
            URL,
            params={"database": "atlas", "output_format_json_quote_64bit_integers": "0"},
            content=(query + "\n" + body).encode(),
        )
        r.raise_for_status()
        return [json.loads(line) for line in r.text.splitlines() if line]


def batch():
    with db("operations") as c:
        rows = c.execute("""WITH q AS (SELECT * FROM archive_queue ORDER BY seq LIMIT 256)
        SELECT q.*, s.body, t.cpu, t.memory, t.lines,
            CASE WHEN s.body IS NOT NULL THEN
             (SELECT json_agg(line ORDER BY position) FROM entries WHERE machine=q.target AND at=q.stamp)
            END AS entries
        FROM q LEFT JOIN samples s ON q.source='machine' AND s.machine=q.target AND s.at=q.stamp
        LEFT JOIN telemetry t ON q.source='middleware' AND t.asset=q.target AND t.component=q.component AND t.at=q.stamp
        ORDER BY q.seq""").fetchall()
    if not rows:
        return 0
    payload = []
    for r in rows:
        if r["body"] is None and r["lines"] is None:
            continue
        metrics = json.loads(r["body"]) if r["body"] else dict(cpu=r["cpu"], memory=r["memory"])
        lines = (r["entries"] or []) if r["body"] else json.loads(r["lines"])
        payload.append(
            json.dumps(
                dict(
                    source=r["source"],
                    target=r["target"],
                    component=r["component"],
                    stamp=r["stamp"],
                    version=r["seq"],
                    cpu=metrics.get("cpu"),
                    memory=metrics.get("memory"),
                    disk=metrics.get("disk"),
                    logs=[[severity(line), line] for line in lines],
                ),
                ensure_ascii=False,
            )
        )
    if payload:
        request("INSERT INTO archive_samples FORMAT JSONEachRow", "\n".join(payload))
    with db("operations") as c:
        c.execute("DELETE FROM archive_queue WHERE seq=ANY(?)", ([r["seq"] for r in rows],))
        c.execute(
            "UPDATE archive_stats SET exported=exported+?,expired=expired+?,last_sent=? WHERE id=1",
            (len(payload), len(rows) - len(payload), time.time()),
        )
    return len(rows)


async def run():
    global available, last_success
    if not ENABLED:
        return
    delay = 1
    while True:
        try:
            if not available or time.monotonic() - (last_success or 0) > 30:
                await asyncio.to_thread(request, DDL)
                last_success = time.monotonic()
            count = await asyncio.to_thread(batch)
            available = True
            delay = 1
            await asyncio.sleep(0.2 if count == 256 else 5)
        except Exception as exc:
            available = False
            logging.warning("Archive unavailable (%s), retry in %s seconds", type(exc).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


def status(admin):
    result = dict(enabled=ENABLED, available=available)
    if ENABLED and admin:
        with db("operations") as c:
            result.update(
                dict(
                    c.execute(
                        "SELECT exported,expired,last_sent,(SELECT count(*) FROM archive_queue) AS pending FROM archive_stats WHERE id=1"
                    ).fetchone()
                )
            )
    return result


def literal(text):
    return "unhex('" + text.encode().hex() + "')"


def select(query):
    global available
    check(ENABLED, "未配置独立归档", 503)
    try:
        return request(query + " FORMAT JSONEachRow")
    except Exception:
        available = False
        raise HTTPException(503, "历史归档暂不可用，请改用短期查询或稍后重试") from None


def trends(source, key, now):
    start = int(now) - 90 * DAY + 1
    fields = ",".join(
        f"avg({k}) AS avg_{k},max({k}) AS {k}_peak,count({k}) AS {k}_count"
        for k in ("cpu", "memory", "disk")
    )
    rows = select(f"""SELECT component,intDiv(toInt64(toUnixTimestamp(stamp))-{start},{DAY}) AS bucket,
    max(toUnixTimestamp(stamp)) AS latest,count() AS samples,{fields}
    FROM archive_samples FINAL WHERE source={literal(source)} AND target={literal(key)}
    AND stamp>={start} AND stamp<={int(now)} AND (cpu IS NOT NULL OR memory IS NOT NULL OR disk IS NOT NULL)
    GROUP BY component,bucket ORDER BY component,bucket""")
    groups = {}
    for row in rows:
        for k in ("cpu", "memory", "disk"):
            row[k] = row.pop("avg_" + k)
        groups.setdefault(row.pop("component"), []).append(row)
    return dict(start=start, end=int(now), step=DAY, groups=groups, archive=True)


def logs(b, cutoff, until):
    filters = []
    if b.level:
        filters.append("x.1=" + literal(b.level))
    if b.text:
        filters.append("positionCaseInsensitiveUTF8(x.2," + literal(b.text) + ")>0")
    lines = "arrayFilter(x -> " + " AND ".join(filters) + ",logs)" if filters else "logs"
    component = " AND component=" + literal(b.component) if b.component else ""
    # Retrieve full timestamps, never cut a multi-line sample at page boundaries.
    rows = select(f"""SELECT toUnixTimestamp(stamp) AS ts,groupArray((component,matches)) AS blocks
    FROM (SELECT stamp,component,{lines} AS matches FROM archive_samples FINAL
    WHERE source={literal(b.source)} AND target={literal(b.key)} AND stamp>{int(cutoff)} AND stamp<{int(until)}
    {component} AND notEmpty(matches)) GROUP BY ts ORDER BY ts DESC LIMIT 201""")
    result = []
    seen = set()
    for r in rows:
        if len(result) >= 200:
            return result, result[-1]["at"]
        for name, lines in sorted(r["blocks"]):
            for level, text in reversed(lines):
                if b.source == "middleware":
                    if (name, text) in seen:
                        continue
                    seen.add((name, text))
                result.append(dict(at=r["ts"], component=name, level=level, text=text))
    return result, rows[-1]["ts"] if len(rows) == 201 else None
