"""Bounded PostgreSQL history queries for machine and container measurements."""

import json
import re

from .catalog import Spec
from .common import check, require

DAY = 86400
METRIC_DAYS = 30
LOG_DAYS = 7


def authorize(c, key, u, logs=False):
    row = c.execute("SELECT spec FROM assets WHERE id=?", (key,)).fetchone()
    check(row, "资源不存在", 404)
    spec = Spec.model_validate_json(row["spec"])
    require(u, "view", **spec.scope())
    if logs:
        require(u, "logs", **spec.scope())


def trends(c, key, host, days, now):
    step = {7: 3600, 30: 21600}[days]
    start = int(now) - days * DAY + 1
    source = (
        """SELECT at,'机器' AS component,(body::jsonb->>'cpu')::float8 cpu,
        (body::jsonb->>'memory')::float8 memory,(body::jsonb->>'disk')::float8 disk
        FROM samples WHERE machine=?"""
        if host
        else """SELECT at,component,cpu,memory,NULL::float8 disk
        FROM telemetry WHERE asset=? AND (cpu IS NOT NULL OR memory IS NOT NULL)"""
    )
    rows = c.execute(
        f"""
        SELECT component,(at-?::bigint)/?::bigint AS bucket,max(at) AS latest,count(*) AS samples,
            avg(cpu) AS cpu,max(cpu) AS cpu_peak,count(cpu) AS cpu_count,
            avg(memory) AS memory,max(memory) AS memory_peak,count(memory) AS memory_count,
            avg(disk) AS disk,max(disk) AS disk_peak,count(disk) AS disk_count
        FROM ({source} AND at>=? AND at<?) AS readings
        GROUP BY component,bucket ORDER BY component,bucket
        """,
        (start, step, key, start, int(now) + 1),
    )
    groups = {}
    for r in rows:
        item = dict(r)
        groups.setdefault(item.pop("component"), []).append(item)
    return dict(start=start, step=step, end=int(now), groups=groups)


def log_page(c, b, cutoff, until):
    if b.source == "machine":
        statement = """SELECT at,'系统',line FROM entries WHERE machine=%s AND at>%s AND at<%s
          ORDER BY at DESC,position DESC"""
    else:
        statement = """SELECT at,component,lines FROM telemetry WHERE asset=%s AND at>%s AND at<%s"""
        if b.component:
            statement += " AND component=%s"
        statement += " ORDER BY at DESC,component"
    params = [b.key, cutoff, until]
    if b.source == "middleware" and b.component:
        params.append(b.component)
    result = []
    seen = set()
    needle = b.text.casefold()
    with c.conn.cursor(name="atlas_log_page") as rows:
        rows.itersize = 256
        rows.execute(statement, params)
        for at, name, payload in rows:
            if b.component and b.component != name:
                continue
            for line in [payload] if b.source == "machine" else reversed(json.loads(payload)):
                if needle not in line.casefold() or (name, line) in seen:
                    continue
                level = severity(line)
                if b.level and b.level != level:
                    continue
                if len(result) >= 200 and result[-1]["at"] != at:
                    return result, result[-1]["at"]
                if b.source == "middleware":
                    seen.add((name, line))
                result.append(dict(at=at, component=name, text=line, level=level))
    return result, None


LEVEL = re.compile(r"\b(error|fatal|panic|critical|warn(?:ing)?|info|debug|trace)\b", re.I)


def severity(line):
    match = LEVEL.search(line)
    if not match:
        return "other"
    name = match.group().lower()
    if name.startswith("warn"):
        return "warn"
    if name in ("debug", "trace"):
        return "debug"
    return "info" if name == "info" else "error"


def prune(now):
    from .common import db

    with db("cloud") as c:
        for stmt, days in [
            (
                "DELETE FROM telemetry WHERE ctid IN (SELECT ctid FROM telemetry WHERE at<? LIMIT 1000)",
                METRIC_DAYS,
            ),
            (
                """UPDATE telemetry SET lines='[]' WHERE ctid IN
                (SELECT ctid FROM telemetry WHERE at<? AND lines!='[]' LIMIT 1000)""",
                LOG_DAYS,
            ),
        ]:
            while True:
                with c.transaction():
                    size = c.execute(stmt, (now - days * DAY,)).rowcount
                if size < 1000:
                    break
