"""Live sessions: cloud gaming and remote workstations. See docs/adr/0007.

A session gives a customer an application running on a provider's PC. The
orchestrator picks the machine, carries the connection messages, and decides
when the session is over and what it cost. Video and input never pass through
here.

State is DERIVED from timestamps by state(), never stored. A host that loses
power, a player who closes a laptop and a time limit all take effect because
time passes, with no background task that could die and leave a GPU held.

    queued -> connecting -> live -> ending -> ended

"ended" is final. The machine still cannot take another session until its agent
has confirmed the application is gone (cleaned_at), because a lapsed lease does
not prove that a process stopped.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

import psycopg
from fastapi import APIRouter, Header, HTTPException, Path, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from orchestrator import db, deps, ice, ledger, limits, reliability
from orchestrator.liveness import liveness
from orchestrator.models import Strict

router = APIRouter()

STORAGE_ERRORS = (db.NotConfigured, psycopg.Error, OSError)

# The agent renews every few seconds, so this survives several lost renewals.
LEASE = timedelta(seconds=30)
# Launching an application and connecting through a relay.
CONNECT_LIMIT = timedelta(seconds=90)
# How long either end may be silent or disconnected before the session ends.
SILENCE_LIMIT = timedelta(seconds=25)
# How long a customer waits for a free machine.
QUEUE_LIMIT = timedelta(minutes=2)
# Enough for both ends to restart their connection several times over.
MAX_SIGNALS = 400

create_limit = limits.RateLimiter(10, 60)

SessionId = Annotated[str, Path(pattern=r"^ses_[0-9a-f]{32}$")]
NodeId = Annotated[str, Query(min_length=8, max_length=64)]
Auth = Annotated[str | None, Header(alias="Authorization")]


# --------------------------------------------------------------------------- models


class TitleView(BaseModel):
    title_id: str
    kind: str
    name: str
    publisher: str
    summary: str
    status: str
    hosts_ready: int
    price_micros_per_hour: int


class SessionCreateRequest(Strict):
    title_id: str = Field(min_length=2, max_length=64)
    max_minutes: int = Field(default=30, ge=1, le=480)


class SessionView(BaseModel):
    session_id: str
    title_id: str
    title_name: str
    kind: str
    state: str
    end_reason: str | None
    ice_policy: str
    ice_servers: list[dict] = []
    max_minutes: int
    price_micros_per_hour: int
    billable_seconds: int
    cost_micros: int
    created_at: datetime
    live_at: datetime | None
    ends_by: datetime | None
    host_stats: dict | None
    server_time: datetime


class SignalRequest(Strict):
    # "restart": the player's page was reloaded and needs a fresh offer.
    kind: Literal["offer", "answer", "candidate", "restart"]
    sdp: str | None = Field(default=None, max_length=65_536)
    candidate: str | None = Field(default=None, max_length=600)
    sdp_mline_index: int | None = Field(default=None, ge=0, le=16)


class SignalList(BaseModel):
    signals: list[dict]
    cursor: int
    state: str


class StreamStats(Strict):
    """Connection quality as one end measured it. Shown, never billed from."""

    fps: float | None = Field(default=None, ge=0, le=1000)
    bitrate_kbps: float | None = Field(default=None, ge=0, le=1_000_000)
    rtt_ms: float | None = Field(default=None, ge=0, le=60_000)
    jitter_ms: float | None = Field(default=None, ge=0, le=60_000)
    packet_loss_pct: float | None = Field(default=None, ge=0, le=100)
    input_delay_ms: float | None = Field(default=None, ge=0, le=60_000)
    width: int | None = Field(default=None, ge=0, le=16_384)
    height: int | None = Field(default=None, ge=0, le=16_384)
    path: Literal["relay", "direct"] | None = None
    encoder: str | None = Field(default=None, max_length=64)


class PingRequest(Strict):
    connected: bool
    stats: StreamStats | None = None


class SessionOffer(BaseModel):
    session_id: str
    title_id: str
    kind: str
    ice_policy: str
    ice_servers: list[dict]
    max_minutes: int
    expires_in_s: float


class SessionClaimResponse(BaseModel):
    session: SessionOffer | None = None
    # Sessions this machine once held and never confirmed as cleaned up. The
    # agent must deal with these before it is offered anything new.
    cleanup: list[str] = []
    poll_interval_s: int


class SessionEndedRequest(Strict):
    reason: str = Field(min_length=1, max_length=64, pattern=r"^[a-z_]+$")
    # True only when the agent saw the application's whole process tree gone.
    cleaned: bool


# --------------------------------------------------------------------------- state


def state(row: dict, now: datetime) -> tuple[str, str | None]:
    """The session's state and why it ended. The only place this is decided."""
    reason = row["end_reason"]
    if row["ended_at"] is not None:
        return "ended", reason
    if row["claimed_at"] is None:
        if row["end_requested_at"] is not None:
            return "ended", reason
        if now >= row["queue_expires_at"]:
            return "ended", "no_host_available"
        return "queued", None
    if now >= row["lease_expires_at"]:
        return "ended", reason or "host_lost"
    if row["end_requested_at"] is not None:
        return "ending", reason
    if row["live_at"] is None:
        if now >= row["claimed_at"] + CONNECT_LIMIT:
            return "ending", "could_not_connect"
        return "connecting", None
    if now >= row["live_at"] + timedelta(minutes=row["max_minutes"]):
        return "ending", "time_limit"
    if now >= row["client_connected_at"] + SILENCE_LIMIT:
        return "ending", "player_left"
    if now >= row["host_connected_at"] + SILENCE_LIMIT:
        return "ending", "stream_lost"
    return "live", None


def billable_seconds(row: dict) -> int:
    """Seconds both ends were seen connected, up to the time limit.

    Uses the last moment EACH end proved it was there and takes the earliest.
    So a host that vanishes is not paid for the time until its lease lapses, a
    player who vanishes is not charged for it, and neither can stretch the bill
    alone. The error is a few seconds in the customer's favour.
    """
    if row["live_at"] is None:
        return 0
    ends = (
        row["live_at"] + timedelta(minutes=row["max_minutes"]),
        row["host_connected_at"], row["client_connected_at"],
        row["end_requested_at"], row["ended_at"],
    )
    end = min(moment for moment in ends if moment is not None)
    return max(0, int((end - row["live_at"]).total_seconds()))


def _settle_if_ended(cur: psycopg.Cursor, row: dict, now: datetime) -> None:
    """Write the charge once a session is over. Safe to call on every read."""
    seconds = billable_seconds(row)
    if seconds and state(row, now)[0] == "ended":
        rate = {"amount_micros": row["price_micros_per_hour"], "per_units": 3600}
        ledger.settle(
            cur, "session", row["session_id"], user_id=row["user_id"],
            provider_account_id=row["provider_account_id"], lines=[("second", seconds, rate)],
        )


def settle_finished(cur: psycopg.Cursor, *, user_id: str | None = None, provider_account_id: str | None = None) -> None:
    """Settle sessions that ended without anyone reporting it.

    Called before a balance is shown. A session whose host lost power has no
    final message, so reading the balance is what closes it.
    """
    cur.execute(
        """
        SELECT s.* FROM live_sessions s
        WHERE (s.user_id = %(user)s OR s.provider_account_id = %(provider)s) AND s.live_at IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM ledger_entries l WHERE l.work_kind = 'session' AND l.work_id = s.session_id)
        ORDER BY s.created_at LIMIT 200
        """,
        {"user": user_id, "provider": provider_account_id},
    )
    now = deps.utcnow()
    for row in cur.fetchall():
        _settle_if_ended(cur, row, now)


def _view(row: dict, now: datetime, *, connection: bool = False) -> SessionView:
    current, reason = state(row, now)
    seconds = billable_seconds(row)
    ends_by = row["live_at"] + timedelta(minutes=row["max_minutes"]) if row["live_at"] else None
    return SessionView(
        session_id=row["session_id"], title_id=row["title_id"], title_name=row["name"], kind=row["kind"],
        state=current, end_reason=reason, ice_policy=row["ice_policy"],
        ice_servers=_ice_servers(row, "client", now) if connection and current in ("connecting", "live") else [],
        max_minutes=row["max_minutes"], price_micros_per_hour=row["price_micros_per_hour"],
        billable_seconds=seconds, cost_micros=ledger.amount(seconds, row["price_micros_per_hour"], 3600),
        created_at=row["created_at"], live_at=row["live_at"], ends_by=ends_by,
        host_stats=row["host_stats"], server_time=now,
    )


def _ice_servers(row: dict, role: str, now: datetime) -> list[dict]:
    lifetime = timedelta(minutes=row["max_minutes"]) + CONNECT_LIMIT + timedelta(minutes=5)
    try:
        return ice.servers(row["session_id"], role, now, lifetime)
    except ice.RelayNotConfigured as exc:
        raise HTTPException(status_code=503, detail=f"live sessions are not set up: {exc}") from exc


_SELECT = """
    SELECT s.*, t.name, t.kind FROM live_sessions s JOIN session_titles t ON t.title_id = s.title_id
"""

# The newest approval decides. 'conditional' titles are for operators only: that
# is the plan's technical-demo lane, with explicit participants.
_TITLES = """
    SELECT t.*, CASE WHEN a.expires_at <= now() THEN 'blocked' ELSE a.commercial_status END AS status
    FROM session_titles t
    JOIN LATERAL (
        SELECT commercial_status, rights_basis, expires_at FROM title_approvals
        WHERE title_id = t.title_id ORDER BY approval_id DESC LIMIT 1
    ) a ON a.rights_basis <> 'blocked' AND a.commercial_status <> 'blocked'
"""


def _allowed(status: str, is_operator: bool) -> bool:
    return status == "approved" or (status == "conditional" and is_operator)


# --------------------------------------------------------------------------- customer


@router.get("/v1/session-titles", response_model=list[TitleView])
def list_titles(authorization: Auth = None):
    user = deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            rate = ledger.price(cur, "session", "second")
            cur.execute(_TITLES + " ORDER BY t.kind = 'test' DESC, t.name")
            titles = [t for t in cur.fetchall() if _allowed(t["status"], user["is_operator"])]
            cur.execute(
                """
                SELECT n.session_profiles, n.vram_total_mb, n.last_heartbeat_at
                FROM provider_nodes n JOIN provider_node_credentials c ON c.node_id = n.node_id
                WHERE c.revoked_at IS NULL AND n.session_eligible AND n.accepts_work
                  AND NOT EXISTS (SELECT 1 FROM live_sessions s
                                  WHERE s.node_id = n.node_id AND s.cleaned_at IS NULL)
                """
            )
            now = deps.utcnow()
            hosts = [h for h in cur.fetchall() if liveness(h["last_heartbeat_at"], now, deps.ttl()) == "online"]
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return [
        TitleView(
            **{k: t[k] for k in ("title_id", "kind", "name", "publisher", "summary", "status")},
            hosts_ready=sum(
                t["title_id"] in h["session_profiles"] and (h["vram_total_mb"] or 0) >= t["min_vram_mb"]
                for h in hosts
            ),
            price_micros_per_hour=ledger.amount(3600, rate["amount_micros"], rate["per_units"]),
        )
        for t in titles
    ]


@router.post("/v1/sessions", response_model=SessionView, status_code=201)
def create_session(req: SessionCreateRequest, authorization: Auth = None):
    user = deps.authenticate_session(authorization)
    deps.rate_limit(create_limit, user["user_id"])
    now = deps.utcnow()
    session_id = f"ses_{uuid4().hex}"
    policy = ice.policy()
    # Refuse now rather than after a machine has been taken for it.
    _ice_servers({"session_id": session_id, "max_minutes": req.max_minutes}, "client", now)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            # The lock makes "one session per customer" hold under two clicks.
            cur.execute("SELECT sessions_enabled FROM users WHERE user_id = %s FOR UPDATE", (user["user_id"],))
            if not cur.fetchone()["sessions_enabled"]:
                raise HTTPException(status_code=403, detail="live sessions are limited to accounts in the pilot")
            cur.execute(_TITLES + " WHERE t.title_id = %s", (req.title_id,))
            title = cur.fetchone()
            if not title or not _allowed(title["status"], user["is_operator"]):
                raise HTTPException(status_code=404, detail="that title is not available")
            cur.execute("SELECT * FROM live_sessions WHERE user_id = %s AND ended_at IS NULL", (user["user_id"],))
            if any(state(row, now)[0] != "ended" for row in cur.fetchall()):
                raise HTTPException(status_code=409, detail="you already have a session open")
            rate = ledger.price(cur, "session", "second")
            hourly = ledger.amount(3600, rate["amount_micros"], rate["per_units"])
            if ledger.enforced():
                settle_finished(cur, user_id=user["user_id"])
                ledger.require(cur, user["user_id"], ledger.amount(req.max_minutes * 60, hourly, 3600), "a session this long")
            cur.execute(
                """
                INSERT INTO live_sessions (session_id, user_id, title_id, ice_policy, max_minutes,
                    price_micros_per_hour, created_at, queue_expires_at, client_seen_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (session_id, user["user_id"], req.title_id, policy, req.max_minutes, hourly, now,
                 now + QUEUE_LIMIT, now),
            )
            row = _owned(cur, session_id, user)
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return _view(row, now)


def _owned(cur: psycopg.Cursor, session_id: str, user: dict, lock: bool = False) -> dict:
    cur.execute(
        _SELECT + " WHERE s.session_id = %s AND s.user_id = %s" + (" FOR UPDATE OF s" if lock else ""),
        (session_id, user["user_id"]),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="session not found")
    return row


@router.get("/v1/sessions", response_model=list[SessionView])
def list_sessions(authorization: Auth = None):
    user = deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute(_SELECT + " WHERE s.user_id = %s ORDER BY s.created_at DESC LIMIT 50", (user["user_id"],))
            rows = cur.fetchall()
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    now = deps.utcnow()
    return [_view(row, now) for row in rows]


@router.get("/v1/sessions/{session_id}", response_model=SessionView)
def get_session(session_id: SessionId, authorization: Auth = None):
    user = deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            row = _owned(cur, session_id, user)
            now = deps.utcnow()
            _settle_if_ended(cur, row, now)
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return _view(row, now, connection=True)


@router.post("/v1/sessions/{session_id}/ping", response_model=SessionView)
def ping_session(session_id: SessionId, req: PingRequest, authorization: Auth = None):
    """The player's page says it is still there, and whether video is playing."""
    user = deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            row = _owned(cur, session_id, user, lock=True)
            now = deps.utcnow()
            if _counts_as_alive(row, now):
                _mark_seen(cur, row, "client", req, now)
                row = _owned(cur, session_id, user)
            _settle_if_ended(cur, row, now)
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return _view(row, now)


def _counts_as_alive(row: dict, now: datetime) -> bool:
    """Whether a check-in still moves the clock.

    True just past the time limit as well: that check-in proves the last few
    seconds before the limit were played, and billable_seconds() stops there.
    """
    current, reason = state(row, now)
    return current in ("queued", "connecting", "live") or (current == "ending" and reason == "time_limit")


def _mark_seen(cur: psycopg.Cursor, row: dict, end: str, req: PingRequest, now: datetime) -> None:
    """Record one end's proof of life. The session goes live on the second one."""
    connected = now if req.connected and row["claimed_at"] else None
    stats = Jsonb(req.stats.model_dump(exclude_none=True)) if req.stats else None
    other = row["host_connected_at"] if end == "client" else row["client_connected_at"]
    # Both ends connected at the same time, not merely both at some point.
    goes_live = connected and row["live_at"] is None and other and now - other < SILENCE_LIMIT
    column = f"{end}_connected_at"
    cur.execute(
        f"""
        UPDATE live_sessions SET {column} = COALESCE(%s, {column}), {end}_stats = COALESCE(%s, {end}_stats),
            client_seen_at = CASE WHEN %s THEN %s ELSE client_seen_at END,
            live_at = CASE WHEN %s THEN %s ELSE live_at END
        WHERE session_id = %s
        """,  # noqa: S608 -- `end` is one of two literals chosen by this module
        (connected, stats, end == "client", now, bool(goes_live), now, row["session_id"]),
    )
    if goes_live:
        # From here both clocks run together, so neither starts behind live_at.
        cur.execute(
            "UPDATE live_sessions SET host_connected_at = %s, client_connected_at = %s WHERE session_id = %s",
            (now, now, row["session_id"]),
        )


@router.delete("/v1/sessions/{session_id}", response_model=SessionView)
def end_session(session_id: SessionId, authorization: Auth = None):
    user = deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            row = _owned(cur, session_id, user, lock=True)
            now = deps.utcnow()
            if state(row, now)[0] != "ended" and row["end_requested_at"] is None:
                cur.execute(
                    "UPDATE live_sessions SET end_requested_at = %s, end_reason = 'player_ended' WHERE session_id = %s",
                    (now, session_id),
                )
                row = _owned(cur, session_id, user)
            _settle_if_ended(cur, row, now)
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return _view(row, now)


# --------------------------------------------------------------------------- signaling


def _post_signal(cur: psycopg.Cursor, row: dict, sender: str, req: SignalRequest, now: datetime) -> int | None:
    """Store one message for the other end. Returns its id, or None if dropped."""
    if state(row, now)[0] not in ("connecting", "live"):
        raise HTTPException(status_code=409, detail="this session is not connecting")
    if req.kind in (("answer", "restart") if sender == "host" else ("offer",)):
        raise HTTPException(status_code=422, detail="the host offers and the player answers")
    if req.kind == "candidate":
        candidate = ice.clean_candidate(req.candidate or "", row["ice_policy"])
        if candidate is None:
            return None  # Dropped, as relay mode requires. Not an error for the sender.
        payload = {"candidate": candidate, "sdp_mline_index": req.sdp_mline_index or 0}
    elif req.kind == "restart":
        payload = {}
    elif not req.sdp:
        raise HTTPException(status_code=422, detail="sdp is required")
    else:
        payload = {"sdp": ice.clean_sdp(req.sdp, row["ice_policy"])}
    cur.execute("SELECT count(*) AS n FROM session_signals WHERE session_id = %s", (row["session_id"],))
    if cur.fetchone()["n"] >= MAX_SIGNALS:
        raise HTTPException(status_code=429, detail="too many connection messages for one session")
    cur.execute(
        "INSERT INTO session_signals (session_id, sender, kind, payload) VALUES (%s, %s, %s, %s) RETURNING signal_id",
        (row["session_id"], sender, req.kind, Jsonb(payload)),
    )
    return cur.fetchone()["signal_id"]


def _read_signals(cur: psycopg.Cursor, row: dict, sender: str, after: int, now: datetime) -> SignalList:
    cur.execute(
        """
        SELECT signal_id, kind, payload FROM session_signals
        WHERE session_id = %s AND sender = %s AND signal_id > %s ORDER BY signal_id LIMIT 100
        """,
        (row["session_id"], sender, after),
    )
    rows = cur.fetchall()
    return SignalList(
        signals=[{"kind": r["kind"], **r["payload"]} for r in rows],
        cursor=rows[-1]["signal_id"] if rows else after, state=state(row, now)[0],
    )


@router.post("/v1/sessions/{session_id}/signals", status_code=202)
def client_signal(session_id: SessionId, req: SignalRequest, authorization: Auth = None):
    user = deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            # The row lock also keeps signal ids in commit order for one
            # session, so a reader's cursor can never skip a late one.
            sent = _post_signal(cur, _owned(cur, session_id, user, lock=True), "client", req, deps.utcnow())
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    # After a restart the page reads only messages newer than this one.
    return {"signal_id": sent}


@router.get("/v1/sessions/{session_id}/signals", response_model=SignalList)
def client_inbox(session_id: SessionId, after: Annotated[int, Query(ge=0)] = 0, authorization: Auth = None):
    user = deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            return _read_signals(cur, _owned(cur, session_id, user), "host", after, deps.utcnow())
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


# --------------------------------------------------------------------------- provider


def _held(cur: psycopg.Cursor, session_id: str, node_id: str, authorization: str | None) -> dict:
    """A session this machine was given, after proving it is this machine."""
    deps.authenticate_node(cur, node_id, deps.bearer_digest(authorization))
    cur.execute(_SELECT + " WHERE s.session_id = %s AND s.node_id = %s FOR UPDATE OF s", (session_id, node_id))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=409, detail="this machine does not hold that session")
    return row


def node_has_open_session(cur: psycopg.Cursor, node_id: str) -> bool:
    """Whether a session still occupies this machine. Checked by every claim."""
    cur.execute("SELECT 1 FROM live_sessions WHERE node_id = %s AND cleaned_at IS NULL", (node_id,))
    return cur.fetchone() is not None


def _node_has_batch_work(cur: psycopg.Cursor, node_id: str, now: datetime) -> bool:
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


@router.post("/providers/sessions/claim", response_model=SessionClaimResponse)
def claim_session(node_id: NodeId, authorization: Auth = None):
    interval = deps.claim_poll_interval_s()
    try:
        with db.connect() as conn, conn.cursor() as cur:
            # Holds this node's row lock to the end, so its claims are serial.
            node = deps.authenticate_node(cur, node_id, deps.bearer_digest(authorization))
            now = deps.utcnow()
            # An agent asking for work is not running a session. Anything still
            # open under its name is left over from a crash or a reboot.
            cur.execute("SELECT session_id FROM live_sessions WHERE node_id = %s AND cleaned_at IS NULL", (node_id,))
            leftovers = [r["session_id"] for r in cur.fetchall()]
            if leftovers:
                return SessionClaimResponse(cleanup=leftovers, poll_interval_s=interval)
            if (
                not (node["accepts_work"] and node["session_eligible"])
                or liveness(node["last_heartbeat_at"], now, deps.ttl()) != "online"
                or _node_has_batch_work(cur, node_id, now)
                or reliability.resting_until(cur, node_id, now)
            ):
                return SessionClaimResponse(poll_interval_s=interval)
            cur.execute(
                f"""
                UPDATE live_sessions SET node_id = %(node)s, provider_account_id = %(account)s,
                    claimed_at = %(now)s, lease_expires_at = %(lease)s
                WHERE session_id = (
                    SELECT s.session_id FROM live_sessions s
                    JOIN users u ON u.user_id = s.user_id AND u.sessions_enabled
                    JOIN ({_TITLES}) t ON t.title_id = s.title_id
                    WHERE s.node_id IS NULL AND s.end_requested_at IS NULL AND s.queue_expires_at > %(now)s
                      AND s.client_seen_at > %(seen)s
                      AND s.title_id = ANY(%(profiles)s) AND t.min_vram_mb <= %(vram)s
                      AND (t.status = 'approved' OR (t.status = 'conditional' AND u.is_operator))
                    ORDER BY s.created_at LIMIT 1 FOR UPDATE OF s SKIP LOCKED
                )
                RETURNING session_id
                """,  # noqa: S608 -- _TITLES is a constant in this module
                {
                    "node": node_id, "account": node["provider_account_id"], "now": now, "lease": now + LEASE,
                    "seen": now - SILENCE_LIMIT, "profiles": node["session_profiles"], "vram": node["vram_total_mb"] or 0,
                },
            )
            claimed = cur.fetchone()
            if not claimed:
                return SessionClaimResponse(poll_interval_s=interval)
            row = _held(cur, claimed["session_id"], node_id, authorization)
            offer = SessionOffer(
                session_id=row["session_id"], title_id=row["title_id"], kind=row["kind"],
                ice_policy=row["ice_policy"], ice_servers=_ice_servers(row, "host", now),
                max_minutes=row["max_minutes"], expires_in_s=LEASE.total_seconds(),
            )
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return SessionClaimResponse(session=offer, poll_interval_s=interval)


def renew(cur: psycopg.Cursor, session_id: str, node_id: str, authorization: str | None, req: PingRequest) -> dict:
    """Extend a host's lease and tell it whether to keep going.

    A lapsed lease is never revived. The session already reads as ended to the
    customer and may already be billed, so the host is told it has lost it.
    """
    row = _held(cur, session_id, node_id, authorization)
    now = deps.utcnow()
    if state(row, now)[0] == "ended":
        raise HTTPException(status_code=409, detail="this session is over")
    cur.execute("UPDATE live_sessions SET lease_expires_at = %s WHERE session_id = %s", (now + LEASE, session_id))
    if _counts_as_alive(row, now):
        _mark_seen(cur, row, "host", req, now)
    row = _held(cur, session_id, node_id, authorization)
    current, reason = state(row, now)
    return {"expires_in_s": LEASE.total_seconds(), "state": current, "end": current == "ending", "reason": reason}


@router.post("/providers/sessions/{session_id}/signals", status_code=202)
def host_signal(session_id: SessionId, req: SignalRequest, node_id: NodeId, authorization: Auth = None):
    try:
        with db.connect() as conn, conn.cursor() as cur:
            _post_signal(cur, _held(cur, session_id, node_id, authorization), "host", req, deps.utcnow())
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return {}


@router.get("/providers/sessions/{session_id}/signals", response_model=SignalList)
def host_inbox(session_id: SessionId, node_id: NodeId, after: Annotated[int, Query(ge=0)] = 0, authorization: Auth = None):
    try:
        with db.connect() as conn, conn.cursor() as cur:
            return _read_signals(cur, _held(cur, session_id, node_id, authorization), "client", after, deps.utcnow())
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.post("/providers/sessions/{session_id}/ended", status_code=204)
def host_ended(session_id: SessionId, req: SessionEndedRequest, node_id: NodeId, authorization: Auth = None):
    """The host stopped the session and says whether the machine is clean.

    Repeating this is safe. `cleaned: false` takes the machine out of service:
    a process we could not stop belongs to the last customer, and an operator
    has to look before anyone else is let in.
    """
    try:
        with db.connect() as conn, conn.cursor() as cur:
            row = _held(cur, session_id, node_id, authorization)
            now = deps.utcnow()
            already_over, reason = state(row, now)
            if row["ended_at"] is None:
                ended_at = min(now, row["lease_expires_at"]) if already_over == "ended" else now
                cur.execute(
                    "UPDATE live_sessions SET ended_at = %s, end_reason = %s WHERE session_id = %s",
                    (ended_at, reason or req.reason, session_id),
                )
            if req.cleaned:
                cur.execute(
                    "UPDATE live_sessions SET cleaned_at = COALESCE(cleaned_at, %s) WHERE session_id = %s",
                    (now, session_id),
                )
            else:
                cur.execute(
                    "UPDATE provider_nodes SET session_eligible = FALSE WHERE node_id = %s AND session_eligible", (node_id,)
                )
                if cur.rowcount and row["provider_account_id"]:
                    deps.record_provider_node_event(
                        cur, node_id, row["provider_account_id"], "orchestrator", "sessions_quarantined"
                    )
            _settle_if_ended(cur, _held(cur, session_id, node_id, authorization), now)
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc

