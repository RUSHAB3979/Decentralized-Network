"""Renewing and releasing claimed work, for every kind of work.

An agent that renews gets a short lease, so a machine that disappears frees its
work in seconds instead of half an hour. An agent that does not (an older build)
keeps the long fixed lease it was designed for.

Every claim also has a hard limit. A hung runtime next to a healthy renewal
thread would otherwise hold a job forever, with every light green.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Body, Header, HTTPException, Path

from orchestrator import db, deployments, deps, sessions, storage

router = APIRouter()

RENEWABLE = timedelta(seconds=90)
HOLD_LIMIT = {"inference": timedelta(minutes=15), "render": timedelta(hours=6)}

Kind = Literal["inference", "render", "session", "deployment"]
WorkId = Annotated[str, Path(min_length=4, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")]

_RENEW = {
    "inference": """
        UPDATE inference_jobs SET lease_expires_at = %(until)s
        WHERE job_id = %(id)s AND node_id = %(node)s AND status = 'claimed' AND claimed_at > %(oldest)s
        RETURNING job_id
    """,
    # A cancelled job stops being renewable, which is how a machine learns to
    # stop rendering something nobody wants any more.
    "render": """
        UPDATE render_frames f SET lease_expires_at = %(until)s FROM render_jobs j
        WHERE f.frame_id = %(id)s AND f.node_id = %(node)s AND f.status = 'claimed' AND f.claimed_at > %(oldest)s
          AND j.job_id = f.job_id AND j.status = 'queued'
        RETURNING f.job_id, f.frame_number, j.output_format
    """,
}
_RELEASE = {
    "inference": """
        UPDATE inference_jobs SET status = 'queued', claimed_at = NULL, lease_expires_at = NULL
        WHERE job_id = %(id)s AND node_id = %(node)s AND status = 'claimed'
    """,
    # Handing a frame back is not a failed attempt.
    "render": """
        UPDATE render_frames SET status = 'queued', claimed_at = NULL, lease_expires_at = NULL,
            node_id = NULL, attempts = GREATEST(attempts - 1, 0)
        WHERE frame_id = %(id)s AND node_id = %(node)s AND status = 'claimed'
    """,
}


@router.post("/providers/leases/{kind}/{work_id}/renew")
def renew(
    kind: Kind, work_id: WorkId, node_id: sessions.NodeId, authorization: sessions.Auth = None,
    body: Annotated[sessions.PingRequest | deployments.HostReport | None, Body()] = None,
) -> dict:
    try:
        with db.connect() as conn, conn.cursor() as cur:
            if kind == "deployment":
                if not isinstance(body, deployments.HostReport):
                    raise HTTPException(status_code=422, detail="say which phase the deployment is in")
                return deployments.renew(cur, work_id, node_id, authorization, body)
            if isinstance(body, deployments.HostReport):
                raise HTTPException(status_code=422, detail="only a deployment has a phase")
            if kind == "session":
                return sessions.renew(
                    cur, work_id, node_id, authorization, body or sessions.PingRequest(connected=False)
                )
            deps.authenticate_node(cur, node_id, deps.bearer_digest(authorization))
            now = deps.utcnow()
            cur.execute(
                _RENEW[kind],
                {"until": now + RENEWABLE, "id": work_id, "node": node_id, "oldest": now - HOLD_LIMIT[kind]},
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=409, detail="this machine no longer holds that work")
            reply = {"expires_in_s": RENEWABLE.total_seconds()}
            if kind == "render":
                # Upload links expire with the lease, so each renewal needs a
                # new one or a long render could never deliver its result.
                key = storage.frame_key(row["job_id"], row["frame_number"], row["output_format"])
                reply["output_url"] = storage.bucket().presign_put(key, int(RENEWABLE.total_seconds()), now=now)
            return reply
    except storage.StorageNotConfigured as exc:
        raise HTTPException(status_code=503, detail=f"render storage is not configured: {exc}") from exc
    except (db.NotConfigured, psycopg.Error, OSError) as exc:
        raise deps.unavailable(exc) from exc


@router.post("/providers/leases/{kind}/{work_id}/release", status_code=204)
def release(
    kind: Literal["inference", "render", "deployment"], work_id: WorkId, node_id: sessions.NodeId,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    """Hand unfinished work back. Succeeds when there is nothing to release."""
    try:
        with db.connect() as conn, conn.cursor() as cur:
            if kind == "deployment":
                deployments.end(cur, work_id, node_id, authorization, "provider_stopped")
                return
            deps.authenticate_node(cur, node_id, deps.bearer_digest(authorization))
            cur.execute(_RELEASE[kind], {"id": work_id, "node": node_id})
    except (db.NotConfigured, psycopg.Error, OSError) as exc:
        raise deps.unavailable(exc) from exc
