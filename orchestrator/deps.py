"""What every orchestrator route shares: identity, storage errors and pacing.

Moved out of main.py so that a feature can live in its own router module without
importing main (which imports the router) and without a second copy of the code
that decides who is calling. There is exactly one implementation of each check.
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone

import psycopg
from fastapi import HTTPException, Request

from orchestrator import auth, db, inference, limits, storage


def ttl() -> timedelta:
    """How long a node stays online after its last heartbeat.

    Read per call rather than captured at import so the value can be changed
    without a code change, and so tests can vary it. It must stay comfortably
    larger than heartbeat_interval_s() -- if it ever drops below, every node
    goes offline between heartbeats and the whole fleet flaps.
    """
    try:
        ms = int(os.getenv("PROVIDER_TTL_MS", "120000"))
    except ValueError:
        ms = 120_000
    return timedelta(milliseconds=max(1000, ms))


def utcnow() -> datetime:
    """Server time, always timezone-aware.

    Naive datetimes compared against TIMESTAMPTZ values are the classic way a
    staleness check silently goes wrong by exactly one timezone offset -- five
    and a half hours here -- which is long enough that dead nodes read online
    and nothing raises.
    """
    return datetime.now(timezone.utc)


def unavailable(exc: Exception) -> HTTPException:
    """Turn a storage failure into a 503 the caller can act on.

    503 rather than 500: the agent's heartbeat loop retries on 5xx, and this is
    genuinely transient. The exception class is included because 'database is
    unreachable' and 'DATABASE_URL is unset' are different problems for
    whoever is reading the agent's log.
    """
    return HTTPException(
        status_code=503,
        detail=f"orchestrator storage unavailable: {exc.__class__.__name__}: {exc}",
    )


def disable_node_work(cur: psycopg.Cursor, node_id: str) -> None:
    cur.execute(
        """
        UPDATE provider_nodes
        SET accepts_work = FALSE, inference_eligible = FALSE, render_eligible = FALSE,
            session_eligible = FALSE
        WHERE node_id = %s
        """,
        (node_id,),
    )


def unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def trust_proxy_header() -> bool:
    """Whether X-Forwarded-For may be believed when identifying a caller.

    OFF BY DEFAULT, and the default is the safe one. If this process is reachable
    directly, an attacker sets that header themselves and gets a fresh rate-limit
    bucket for every request -- the limiter would be present, passing its tests,
    and enforcing nothing.

    It has to be switchable on because the opposite failure is just as real:
    behind a proxy, every request arrives from the proxy's address, so all
    callers share one bucket and the first person to fail five logins locks out
    everybody. Neither default is correct everywhere, so the deployment says
    which one it is. Render terminates TLS in front of this app, so production
    sets it; a laptop does not.
    """
    return os.getenv("TRUST_PROXY_HEADER", "").strip().lower() in {"1", "true", "yes"}


def client_key(request: Request) -> str:
    """A stable identifier for whoever is calling, for rate-limiting purposes.

    Only ever used as a limiter key. It is not an identity and nothing is
    authorised by it.
    """
    if trust_proxy_header():
        forwarded = request.headers.get("x-forwarded-for", "")
        # Leftmost entry is the original client; the rest are proxies. Both ends
        # are attacker-influenced when the header is not trusted, which is why
        # this branch is behind the flag above.
        first = forwarded.split(",")[0].strip()
        if first:
            return first[:64]
    client = request.client
    return client.host if client else "unknown"


def rate_limit(limiter: limits.RateLimiter, key: str) -> None:
    """Apply one limiter, converting a refusal into a 429 with Retry-After."""
    try:
        limiter.check(key)
    except limits.RateLimited as exc:
        raise HTTPException(
            status_code=429,
            detail=(
                "too many attempts; wait before trying again. This limit exists "
                "because verifying a password is deliberately expensive."
            ),
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc


def authenticate_session(authorization: str | None) -> dict:
    """Resolve a login token to a user row, or raise 401.

    Validity is derived from the row's own columns at read time
    (`auth.session_is_valid`), never from a status column something else has to
    keep current. A sweeper that marked sessions dead on a timer would, when it
    died, leave every expired session working indefinitely with nothing raising
    -- the same failure liveness.py exists to avoid, applied to logins.
    """
    try:
        token = inference.bearer_token(authorization)
    except ValueError as exc:
        raise unauthorized(str(exc)) from exc

    now = utcnow()
    try:
        with db.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.session_id, s.expires_at, s.revoked_at,
                           u.user_id, u.email, u.display_name, u.created_at,
                           u.render_enabled, u.sessions_enabled, u.is_operator
                    FROM user_sessions s
                    JOIN users u ON u.user_id = s.user_id
                    WHERE s.token_hash = %s
                    """,
                    (auth.hash_token(token),),
                )
                row = cur.fetchone()
    except (db.NotConfigured, psycopg.Error, OSError) as exc:
        raise unavailable(exc) from exc

    # One message for "no such token", "expired" and "revoked". Distinguishing
    # them tells an attacker holding a stale token that it was once real, which
    # is information we gain nothing by giving away. Contrast with
    # db.NotConfigured, where the distinction helps the operator and helps
    # nobody else.
    if not row or not auth.session_is_valid(row["expires_at"], row["revoked_at"], now):
        raise unauthorized("invalid or expired session")
    return row


def bearer_digest(authorization: str | None) -> str:
    try:
        return auth.hash_token(inference.bearer_token(authorization))
    except ValueError as exc:
        raise unauthorized(str(exc)) from exc


def authenticate_provider_session(authorization: str | None) -> dict:
    token_hash = bearer_digest(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.provider_account_id, p.email, p.display_name,
                       p.created_at, s.expires_at, s.revoked_at
                FROM provider_sessions s
                JOIN provider_accounts p ON p.provider_account_id = s.provider_account_id
                WHERE s.token_hash = %s
                """,
                (token_hash,),
            )
            row = cur.fetchone()
    except (db.NotConfigured, psycopg.Error, OSError) as exc:
        raise unavailable(exc) from exc
    if not row or not auth.session_is_valid(row["expires_at"], row["revoked_at"], utcnow()):
        raise unauthorized("invalid or expired session")
    return row


def record_provider_node_event(
    cur: psycopg.Cursor, node_id: str, provider_account_id: str, actor_id: str, event_type: str,
) -> None:
    cur.execute(
        """
        INSERT INTO provider_node_events (node_id, provider_account_id, actor_id, event_type)
        VALUES (%s, %s, %s, %s)
        """,
        (node_id, provider_account_id, actor_id, event_type),
    )


# How long an agent should wait between claim attempts when there is no work.
# Sent to the agent rather than compiled into it, so the whole fleet's polling
# rate can be changed without shipping a new desktop build.
#
# This endpoint answers immediately; it does not hold the request open. The
# interval is therefore the floor on how long a queued job waits before anyone
# picks it up, and also what stops an idle fleet from becoming a self-inflicted
# denial of service. Three seconds is the compromise. Long-polling or
# LISTEN/NOTIFY would beat it on both counts and needs a held connection per
# waiting agent, which is a hosting decision rather than a code one.
def max_frame_attempts() -> int:
    try:
        return max(1, int(os.getenv("RENDER_MAX_ATTEMPTS", "3")))
    except ValueError:
        return 3


def claim_poll_interval_s() -> int:
    try:
        return max(1, int(os.getenv("CLAIM_POLL_INTERVAL_SEC", "3")))
    except ValueError:
        return 3


def node_credential(cur: psycopg.Cursor, node_id: str) -> dict | None:
    # Every owned-node claim holds this lock through the queue update. A
    # credential change or revocation therefore has a defined order vs claims.
    cur.execute(
        """
        SELECT provider_account_id, token_hash, issued_at, revoked_at
        FROM provider_node_credentials WHERE node_id = %s FOR UPDATE
        """,
        (node_id,),
    )
    return cur.fetchone()


def verify_node_credential(credential: dict | None, digest: str) -> None:
    if (
        not credential
        or credential["revoked_at"] is not None
        or not secrets.compare_digest(credential["token_hash"], digest)
    ):
        raise unauthorized("invalid node credential")


def authenticate_node(
    cur: psycopg.Cursor,
    node_id: str,
    digest: str,
    *,
    telemetry_only: bool = False,
) -> dict:
    credential = node_credential(cur, node_id)
    if credential or not telemetry_only:
        verify_node_credential(credential, digest)

    cur.execute(
        """
        SELECT node_token_hash, accepts_work, inference_eligible,
               render_eligible, blender_version, ollama_reachable, last_heartbeat_at, local_models,
               session_eligible, session_profiles, vram_total_mb, render_device, model_space_mb
        FROM provider_nodes WHERE node_id = %s FOR UPDATE
        """,
        (node_id,),
    )
    row = cur.fetchone()
    if credential and row is None:
        raise HTTPException(status_code=404, detail="node telemetry missing; register again")
    if not credential:
        legacy_digest = row["node_token_hash"] if row else None
        if not legacy_digest or not secrets.compare_digest(legacy_digest, digest):
            raise unauthorized("invalid node credential")
    return {
        **row,
        "issued_at": credential["issued_at"] if credential else None,
        "provider_account_id": credential["provider_account_id"] if credential else None,
    }


def render_storage():
    """The bucket, or a 503 that names the missing variable.

    StorageNotConfigured is turned into 503 rather than 500 for the same reason
    db.NotConfigured is: the request is not malformed and the caller did nothing
    wrong. Somebody has not finished setting the deployment up, and the message
    has to say which variable so that person can act on it.
    """
    try:
        return storage.bucket()
    except storage.StorageNotConfigured as exc:
        raise HTTPException(
            status_code=503,
            detail=f"render storage is not configured: {exc}",
        ) from exc


def require_render_enabled(user_row: dict) -> None:
    """The customer half of the gate.

    403 with an explicit reason rather than pretending the feature does not
    exist. During the pilot this is expected to be the common answer, and a
    customer who hits it needs to know it is a deliberate restriction and not a
    fault.
    """
    if not user_row.get("render_enabled"):
        raise HTTPException(
            status_code=403,
            detail=(
                "rendering is limited to accounts enabled for the pilot. "
                "A .blend file can execute embedded code on the provider's "
                "machine, and the sandbox that would contain it is not built "
                "yet, so render jobs run only on hardware whose owner has "
                "explicitly opted in."
            ),
        )
