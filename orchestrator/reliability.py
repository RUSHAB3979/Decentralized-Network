"""Resting a machine whose recent work keeps failing.

A broken machine is the fastest one in the fleet: it fails each job in a second
and is first in line for the next. Left alone it eats the whole queue while
every healthy machine sits idle, and no single failure looks unusual.

So after FAILURES failures in a row a machine is offered nothing for REST, then
gets another chance. This is derived from the work itself, like liveness, so
there is nothing to reset and no job that has to run.

Render frames do not count. A frame usually fails because of the customer's
scene file, and would rest every machine that tried it.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import psycopg

FAILURES = 3
REST = timedelta(minutes=10)

# Ways a live session ends that point at the machine rather than the player.
HOST_FAULTS = (
    "could_not_start", "no_window", "stream_failed", "host_error", "host_lost", "not_installed",
    "download_failed", "runtime_error", "too_slow",  # model deployments
)


def resting_until(cur: psycopg.Cursor, node_id: str, now: datetime) -> datetime | None:
    """When this machine may work again, or None if it may work now."""
    cur.execute(
        """
        (SELECT completed_at AS at, status = 'failed' AS failed FROM inference_jobs
         WHERE node_id = %(node)s AND completed_at IS NOT NULL AND status IN ('completed', 'failed')
           -- Closed by the orchestrator because the customer stopped waiting.
           AND error_code IS DISTINCT FROM 'request_timed_out'
         ORDER BY completed_at DESC LIMIT %(n)s)
        UNION ALL
        (SELECT ended_at, end_reason = ANY(%(faults)s) FROM live_sessions
         WHERE node_id = %(node)s AND ended_at IS NOT NULL
         ORDER BY ended_at DESC LIMIT %(n)s)
        UNION ALL
        (SELECT ended_at, end_reason = ANY(%(faults)s) FROM deployment_hosts
         WHERE node_id = %(node)s AND ended_at IS NOT NULL
         ORDER BY ended_at DESC LIMIT %(n)s)
        ORDER BY at DESC LIMIT %(n)s
        """,
        {"node": node_id, "n": FAILURES, "faults": list(HOST_FAULTS)},
    )
    recent = cur.fetchall()
    if len(recent) < FAILURES or not all(row["failed"] for row in recent):
        return None
    until = recent[0]["at"] + REST
    return until if until > now else None
