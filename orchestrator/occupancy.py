"""What a machine is busy with. Every claim asks here first.

One GPU, one workload. Two at once would push each other out of graphics memory:
both still give right answers, only many times slower, and nothing raises.
"""

from __future__ import annotations

from datetime import datetime

import psycopg


def session_open(cur: psycopg.Cursor, node_id: str) -> bool:
    """A live session keeps its machine until the agent proved it is clean."""
    cur.execute("SELECT 1 FROM live_sessions WHERE node_id = %s AND cleaned_at IS NULL", (node_id,))
    return cur.fetchone() is not None


def deployment_open(cur: psycopg.Cursor, node_id: str, now: datetime) -> str | None:
    """The deployment this machine is running, or None."""
    cur.execute(
        "SELECT deployment_id FROM deployment_hosts WHERE node_id = %s AND ended_at IS NULL AND lease_expires_at > %s",
        (node_id, now),
    )
    row = cur.fetchone()
    return row["deployment_id"] if row else None


def batch_work(cur: psycopg.Cursor, node_id: str, now: datetime) -> bool:
    """Whether it is answering a request or rendering a frame."""
    cur.execute(
        """
        SELECT 1 FROM inference_jobs WHERE node_id = %(n)s AND status = 'claimed' AND lease_expires_at > %(t)s
        UNION ALL
        SELECT 1 FROM render_frames WHERE node_id = %(n)s AND status = 'claimed' AND lease_expires_at > %(t)s
        LIMIT 1
        """,
        {"n": node_id, "t": now},
    )
    return cur.fetchone() is not None
