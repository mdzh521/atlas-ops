"""Bounded preflight failover. Once start is granted, never replay automatically."""

import time

TTL = 1800
PREFLIGHT = 60


def snapshot(c, key, s):
    c.execute("DELETE FROM candidates WHERE asset=?", (key,))
    if s.agent_pool:
        c.execute(
            """INSERT INTO candidates(asset,agent,queued)
          SELECT ?,id,? FROM agents WHERE enabled=1 AND connection=? AND vpc=?""",
            (key, time.time(), s.connection, s.agent_vpc),
        )


def release(c, key, reason):
    # Only a reservation can return to the queue. Preserve the original deadline.
    waiting = c.execute(
        """SELECT min(q.queued) FROM candidates q JOIN agents a ON a.id=q.agent
        WHERE q.asset=? AND q.tried=0 AND a.enabled=1 AND q.queued>?""",
        (key, time.time() - TTL),
    ).fetchone()[0]
    c.execute(
        """UPDATE deployments SET state=?,updated=?,lease=NULL,reason=?
        WHERE asset=? AND state='reserved'""",
        ("queued" if waiting else "failed", waiting or time.time(), reason, key),
    )


def recover(c):
    for d in c.execute(
        "SELECT asset FROM deployments WHERE state='reserved' AND updated<=?", (time.time() - PREFLIGHT,)
    ).fetchall():
        release(c, d["asset"], "预检租约失效")


def next_job(c, agent, protocol):
    now = time.time()
    if c.execute(
        """SELECT 1 FROM deployments WHERE agent=? AND state IN ('reserved','running') AND updated>?""",
        (agent, now - TTL),
    ).fetchone():
        return None
    return c.execute(
        """SELECT d.*,q.agent AS member FROM deployments d
        LEFT JOIN candidates q ON q.asset=d.asset AND q.agent=?
        WHERE d.state='queued' AND d.updated>? AND
          (?=2 OR NOT EXISTS(SELECT 1 FROM host_requests h WHERE h.asset=d.asset)) AND
          ((?=2 AND q.tried=0) OR (d.agent=? AND NOT EXISTS (SELECT 1 FROM candidates WHERE asset=d.asset)))
        ORDER BY d.updated,d.asset LIMIT 1""",
        (agent, now - TTL, protocol, protocol, agent),
    ).fetchone()
