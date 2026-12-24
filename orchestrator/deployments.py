"""Deployments: one machine that runs one approved model for one customer.

The customer picks a model from a reviewed catalogue and a time limit. A machine
whose owner offered disk space downloads the model, loads it and says it is
ready. From then on the customer's requests for that model go only there, and
nobody else's do. The customer pays for the ready time and not by the token.

State is DERIVED by state(), never stored:

    waiting -> downloading -> loading -> ready -> stopping -> ended
       ^______________________________________|   (the machine was lost)

What could go wrong without anything raising, and what stops it:

- The name now points at other weights than the ones that were reviewed. The
  agent compares the digest and the whole deployment ends as "model_changed".
- A machine goes silent and the customer keeps paying. Billing stops at the last
  moment it said it was ready, not when its lease ran out.
- Requests are answered by a shared machine and charged by the token while the
  customer's own is still loading. They are refused with an explanation instead.
- Someone else's request lands on a rented machine. A claim from that machine
  only ever returns this deployment's requests.

Not prevented: "ready" is the machine's own word. A customer whose requests fail
has to stop the deployment.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

import psycopg
from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field

from orchestrator import db, deps, ledger, limits, occupancy, reliability, sessions
from orchestrator.liveness import liveness
from orchestrator.models import Strict

router = APIRouter()
create_limit = limits.RateLimiter(10, 60)

LEASE = timedelta(seconds=90)
# How long to look for a machine, at the start and again after losing one.
SEARCH_LIMIT = timedelta(minutes=10)
# A machine that is not ready by then gives the deployment up.
START_LIMIT = timedelta(hours=2)
# Nothing outlives this, however often machines come and go.
MAX_LIFE = timedelta(days=3)
MAX_OPEN = 3
# Machines that may fail on one deployment before it is given up.
MAX_FAILED_HOSTS = 3

# Reasons that count against a machine. Leaving or losing power does not.
FAILED = ("download_failed", "not_enough_space", "does_not_fit", "other_version_installed", "runtime_error", "too_slow")
MODEL_CHANGED = "model_changed"

DeploymentId = Annotated[str, Path(pattern=r"^dep_[0-9a-f]{32}$")]
HostId = Annotated[str, Path(pattern=r"^dho_[0-9a-f]{32}$")]


class CatalogModel(BaseModel):
    model: str
    kind: str
    size_bytes: int
    min_vram_mb: int
    licence: str
    machines_ready: int
    price_micros_per_hour: int


class DeploymentRequest(Strict):
    model: str = Field(min_length=3, max_length=160)
    max_minutes: int = Field(default=60, ge=1, le=1440)


class DeploymentView(BaseModel):
    deployment_id: str
    model: str
    kind: str
    state: str
    percent: int
    end_reason: str | None
    max_minutes: int
    price_micros_per_hour: int
    billable_seconds: int
    cost_micros: int
    machines_used: int
    created_at: datetime
    ready_at: datetime | None


class DeploymentOffer(BaseModel):
    host_id: str
    deployment_id: str
    model: str
    digest: str
    kind: str
    size_bytes: int
    needs_gpu: bool
    expires_in_s: float


class DeploymentClaim(BaseModel):
    deployment: DeploymentOffer | None = None
    poll_interval_s: int


class HostReport(Strict):
    phase: Literal["downloading", "loading", "ready"]
    percent: int = Field(ge=0, le=100)


class HostEnded(Strict):
    reason: Literal["provider_stopped", "stopped", "download_failed", "not_enough_space", "does_not_fit",
                    "other_version_installed", "runtime_error", "model_changed"]


# --------------------------------------------------------------------- state


def _over_at(host: dict, now: datetime) -> datetime | None:
    """When this machine stopped holding the deployment, or None if it still does."""
    if host["ended_at"]:
        return host["ended_at"]
    until = host["lease_expires_at"]
    if host["ready_at"] is None:
        until = min(until, host["claimed_at"] + START_LIMIT)
    return until if now >= until else None


def _seconds(row: dict) -> list[int]:
    """Billable seconds of each machine, in order. Together never over the limit."""
    left, found = row["max_minutes"] * 60, []
    for host in row["hosts"]:
        seconds = 0
        if host["ready_at"] and host["served_until"]:
            end = min(host["served_until"], row["end_requested_at"] or host["served_until"])
            seconds = min(left, max(0, int((end - host["ready_at"]).total_seconds())))
        left -= seconds
        found.append(seconds)
    return found


def state(row: dict, now: datetime) -> tuple[str, str | None]:
    """The deployment's state and why it ended. The only place this is decided."""
    hosts = row["hosts"]
    holding = bool(hosts) and _over_at(hosts[-1], now) is None
    over = None
    if row["end_requested_at"]:
        over = row["end_reason"]
    elif any(host["end_reason"] == MODEL_CHANGED for host in hosts):
        over = MODEL_CHANGED
    elif sum(_seconds(row)) >= row["max_minutes"] * 60 or now >= row["created_at"] + MAX_LIFE:
        over = "time_limit"
    elif sum(host["end_reason"] in FAILED for host in hosts) >= MAX_FAILED_HOSTS:
        over = "could_not_start"
    elif holding:
        return hosts[-1]["phase"], None
    else:
        since = _over_at(hosts[-1], now) if hosts else row["created_at"]
        if now < since + SEARCH_LIMIT:
            return "waiting", None
        over = "no_machine"
    return ("stopping" if holding else "ended"), over


def _load(cur: psycopg.Cursor, where: str, params: tuple, suffix: str = "DESC LIMIT 100") -> list[dict]:
    cur.execute(f"SELECT d.* FROM deployments d WHERE {where} ORDER BY d.created_at {suffix}", params)  # noqa: S608
    rows = cur.fetchall()
    cur.execute(
        "SELECT * FROM deployment_hosts WHERE deployment_id = ANY(%s) ORDER BY claimed_at, host_id",
        ([row["deployment_id"] for row in rows],),
    )
    hosts = cur.fetchall()
    return [{**row, "hosts": [h for h in hosts if h["deployment_id"] == row["deployment_id"]]} for row in rows]


def _settle(cur: psycopg.Cursor, row: dict, now: datetime) -> None:
    """Charge for every machine that is finished. Safe to repeat."""
    for host, seconds in zip(row["hosts"], _seconds(row), strict=True):
        if seconds and _over_at(host, now):
            ledger.settle(
                cur, "deployment", host["host_id"], user_id=row["user_id"], provider_account_id=host["provider_account_id"],
                lines=[("second", seconds, {"amount_micros": row["price_micros_per_hour"], "per_units": 3600})],
            )


def settle_finished(cur: psycopg.Cursor, *, user_id: str | None = None, provider_account_id: str | None = None) -> None:
    """Charge for machines that vanished without a last message."""
    now = deps.utcnow()
    for row in _load(
        cur,
        """
        EXISTS (SELECT 1 FROM deployment_hosts h WHERE h.deployment_id = d.deployment_id AND h.ready_at IS NOT NULL
          AND (d.user_id = %s OR h.provider_account_id = %s)
          AND NOT EXISTS (SELECT 1 FROM ledger_entries l WHERE l.work_kind = 'deployment' AND l.work_id = h.host_id))
        """,
        (user_id, provider_account_id),
    ):
        _settle(cur, row, now)


def promised(cur: psycopg.Cursor, user_id: str) -> int:
    """The most that this customer's open deployments can still cost."""
    now, total = deps.utcnow(), 0
    for row in _open(cur, user_id, now):
        charged = sum(s for h, s in zip(row["hosts"], _seconds(row), strict=True) if _over_at(h, now))
        total += ledger.amount(row["max_minutes"] * 60 - charged, row["price_micros_per_hour"], 3600)
    return total


ledger.SETTLERS.append(settle_finished)
ledger.PROMISES.append(promised)


def _open(cur: psycopg.Cursor, user_id: str, now: datetime) -> list[dict]:
    rows = _load(cur, "d.user_id = %s AND d.end_requested_at IS NULL AND d.created_at > %s", (user_id, now - MAX_LIFE), "")
    return [row for row in rows if state(row, now)[0] != "ended"]


def _view(row: dict, now: datetime) -> DeploymentView:
    current, reason = state(row, now)
    seconds = _seconds(row)
    last = row["hosts"][-1] if row["hosts"] else None
    return DeploymentView(
        **{k: row[k] for k in ("deployment_id", "model", "kind", "max_minutes", "price_micros_per_hour", "created_at")},
        state=current, end_reason=reason, percent=last["percent"] if last and current == last["phase"] else 0,
        billable_seconds=sum(seconds),
        cost_micros=sum(ledger.amount(s, row["price_micros_per_hour"], 3600) for s in seconds),
        machines_used=len(row["hosts"]), ready_at=last["ready_at"] if last else None,
    )


# ------------------------------------------------------------------- routing


def for_request(cur: psycopg.Cursor, user_id: str, model: str) -> dict | None:
    """This customer's own machine for a model: {deployment_id, node_id}, or None.

    Refuses while it is starting. Sending the request to a shared machine would
    work, but would also be charged and be seen by a machine they did not rent.
    """
    now = deps.utcnow()
    for row in _open(cur, user_id, now):
        if row["model"] != model:
            continue
        current, _ = state(row, now)
        if current == "ready":
            return {"deployment_id": row["deployment_id"], "node_id": row["hosts"][-1]["node_id"]}
        if current != "stopping":
            raise HTTPException(
                status_code=503, detail=f"your own machine for {model} is not ready yet ({current}); try again soon",
                headers={"Retry-After": "15"},
            )
    return None


def ready_models(cur: psycopg.Cursor, user_id: str) -> list[dict]:
    now = deps.utcnow()
    return [
        {"model": row["model"], "created_at": row["created_at"]}
        for row in _open(cur, user_id, now) if state(row, now)[0] == "ready"
    ]


# ------------------------------------------------------------------ customer


def _capable(node: dict, model: dict) -> bool:
    return (node["vram_total_mb"] or 0) >= model["min_vram_mb"] and node["model_space_mb"] * 1024**2 >= model["size_bytes"]


@router.get("/v1/model-catalog", response_model=list[CatalogModel])
def list_catalog(authorization: sessions.Auth = None):
    """Reviewed models, and how many machines could start each one now."""
    deps.authenticate_session(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            rate = ledger.price(cur, "deployment", "second")
            now = deps.utcnow()
            cur.execute("SELECT * FROM model_catalog WHERE available ORDER BY kind, size_bytes")
            models = cur.fetchall()
            cur.execute(
                """
                SELECT n.node_id, n.vram_total_mb, n.model_space_mb, n.last_heartbeat_at FROM provider_nodes n
                JOIN provider_node_credentials c ON c.node_id = n.node_id AND c.revoked_at IS NULL
                WHERE n.accepts_work AND n.inference_eligible AND n.ollama_reachable AND n.model_space_mb > 0
                """
            )
            free = [
                node for node in cur.fetchall()
                if liveness(node["last_heartbeat_at"], now, deps.ttl()) == "online"
                and not occupancy.session_open(cur, node["node_id"]) and not occupancy.deployment_open(cur, node["node_id"], now)
            ]
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return [
        CatalogModel(
            **{k: m[k] for k in ("model", "kind", "size_bytes", "min_vram_mb", "licence")},
            machines_ready=sum(_capable(node, m) for node in free),
            price_micros_per_hour=ledger.amount(3600, rate["amount_micros"], rate["per_units"]),
        )
        for m in models
    ]


@router.post("/v1/deployments", response_model=DeploymentView, status_code=201)
def create_deployment(req: DeploymentRequest, authorization: sessions.Auth = None):
    user = deps.authenticate_session(authorization)
    deps.rate_limit(create_limit, user["user_id"])
    now, deployment_id = deps.utcnow(), f"dep_{uuid4().hex}"
    try:
        with db.connect() as conn, conn.cursor() as cur:
            # The lock makes the checks below hold under two clicks.
            cur.execute("SELECT deployments_enabled FROM users WHERE user_id = %s FOR UPDATE", (user["user_id"],))
            if not cur.fetchone()["deployments_enabled"]:
                raise HTTPException(status_code=403, detail="running your own model is limited to accounts in the pilot")
            cur.execute("SELECT * FROM model_catalog WHERE model = %s AND available", (req.model,))
            model = cur.fetchone()
            if not model:
                raise HTTPException(status_code=404, detail="that model is not in the catalogue")
            already = _open(cur, user["user_id"], now)
            if any(row["model"] == req.model for row in already):
                raise HTTPException(status_code=409, detail="you are already running that model")
            if len(already) >= MAX_OPEN:
                raise HTTPException(status_code=409, detail=f"you can run at most {MAX_OPEN} models at once")
            rate = ledger.price(cur, "deployment", "second")
            hourly = ledger.amount(3600, rate["amount_micros"], rate["per_units"])
            if ledger.enforced():
                ledger.settle_finished(cur, user_id=user["user_id"])
                ledger.require(cur, user["user_id"], ledger.amount(req.max_minutes * 60, hourly, 3600), "running it this long")
            cur.execute(
                """
                INSERT INTO deployments (deployment_id, user_id, model, digest, kind, size_bytes, min_vram_mb,
                    max_minutes, price_micros_per_hour, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (deployment_id, user["user_id"], req.model, model["digest"], model["kind"], model["size_bytes"],
                 model["min_vram_mb"], req.max_minutes, hourly, now),
            )
            return _view(_owned(cur, deployment_id, user["user_id"]), now)
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


def _owned(cur: psycopg.Cursor, deployment_id: str, user_id: str) -> dict:
    rows = _load(cur, "d.deployment_id = %s AND d.user_id = %s", (deployment_id, user_id))
    if not rows:
        raise HTTPException(status_code=404, detail="no such deployment")
    return rows[0]


@router.get("/v1/deployments", response_model=list[DeploymentView])
def list_deployments(authorization: sessions.Auth = None):
    user_id = deps.authenticate_session(authorization)["user_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            now = deps.utcnow()
            rows = _load(cur, "d.user_id = %s", (user_id,))
            for row in rows:
                _settle(cur, row, now)
            return [_view(row, now) for row in rows]
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.get("/v1/deployments/{deployment_id}", response_model=DeploymentView)
def get_deployment(deployment_id: DeploymentId, authorization: sessions.Auth = None):
    user_id = deps.authenticate_session(authorization)["user_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            return _view(_owned(cur, deployment_id, user_id), deps.utcnow())
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.delete("/v1/deployments/{deployment_id}", response_model=DeploymentView)
def stop_deployment(deployment_id: DeploymentId, authorization: sessions.Auth = None):
    """Stop it. Billing ends now, not when the machine notices."""
    user_id = deps.authenticate_session(authorization)["user_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            now = deps.utcnow()
            if state(_owned(cur, deployment_id, user_id), now)[0] not in ("ended", "stopping"):
                cur.execute(
                    """
                    UPDATE deployments SET end_requested_at = %s, end_reason = 'stopped'
                    WHERE deployment_id = %s AND end_requested_at IS NULL
                    """,
                    (now, deployment_id),
                )
            row = _owned(cur, deployment_id, user_id)
            _settle(cur, row, now)
            return _view(row, now)
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


# ------------------------------------------------------------------- machine


@router.post("/providers/deployments/claim", response_model=DeploymentClaim)
def claim_deployment(node_id: sessions.NodeId, authorization: sessions.Auth = None):
    interval = deps.claim_poll_interval_s()
    try:
        with db.connect() as conn, conn.cursor() as cur:
            # Holds this node's row lock to the end, so its claims are serial.
            node = deps.authenticate_node(cur, node_id, deps.bearer_digest(authorization))
            now = deps.utcnow()
            # An agent that asks for work is not running a deployment. One still
            # open under its name is left over from a crash.
            for row in _load(cur, "d.deployment_id IN (SELECT deployment_id FROM deployment_hosts WHERE node_id = %s AND ended_at IS NULL)", (node_id,)):
                _end_host(cur, row, row["hosts"][-1], "host_lost", now)
            if (
                not (node["accepts_work"] and node["inference_eligible"] and node["ollama_reachable"] and node["model_space_mb"])
                or liveness(node["last_heartbeat_at"], now, deps.ttl()) != "online"
                or occupancy.session_open(cur, node_id) or occupancy.batch_work(cur, node_id, now)
                or reliability.resting_until(cur, node_id, now)
            ):
                return DeploymentClaim(poll_interval_s=interval)
            for row in _load(
                cur,
                """
                d.end_requested_at IS NULL AND d.min_vram_mb <= %s AND d.size_bytes <= %s
                AND d.created_at > %s
                AND EXISTS (SELECT 1 FROM users u WHERE u.user_id = d.user_id AND u.deployments_enabled)
                AND NOT EXISTS (SELECT 1 FROM deployment_hosts h WHERE h.deployment_id = d.deployment_id AND (
                    (h.ended_at IS NULL AND h.lease_expires_at > %s) OR (h.node_id = %s AND h.end_reason = ANY(%s))))
                """,
                (node["vram_total_mb"] or 0, node["model_space_mb"] * 1024**2, now - MAX_LIFE, now, node_id, list(FAILED)),
                "ASC LIMIT 20 FOR UPDATE OF d SKIP LOCKED",
            ):
                current, reason = state(row, now)
                if current == "ended":
                    # Written down so that it leaves the queue for good.
                    cur.execute(
                        "UPDATE deployments SET end_requested_at = %s, end_reason = %s WHERE deployment_id = %s",
                        (now, reason, row["deployment_id"]),
                    )
                    continue
                if current != "waiting":
                    continue
                # A machine that vanished still has an open row.
                if row["hosts"] and row["hosts"][-1]["ended_at"] is None:
                    _end_host(cur, row, row["hosts"][-1], "host_lost", now)
                host_id = f"dho_{uuid4().hex}"
                cur.execute(
                    """
                    INSERT INTO deployment_hosts (host_id, deployment_id, node_id, provider_account_id, claimed_at, lease_expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (host_id, row["deployment_id"], node_id, node["provider_account_id"], now, now + LEASE),
                )
                return DeploymentClaim(poll_interval_s=interval, deployment=DeploymentOffer(
                    host_id=host_id, **{k: row[k] for k in ("deployment_id", "model", "digest", "kind", "size_bytes")},
                    needs_gpu=row["min_vram_mb"] > 0, expires_in_s=LEASE.total_seconds(),
                ))
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return DeploymentClaim(poll_interval_s=interval)


def _held(cur: psycopg.Cursor, host_id: str, node_id: str, authorization: str | None) -> tuple[dict, dict]:
    """A deployment this machine was given, after proving it is this machine."""
    deps.authenticate_node(cur, node_id, deps.bearer_digest(authorization))
    rows = _load(
        cur, "d.deployment_id = (SELECT deployment_id FROM deployment_hosts WHERE host_id = %s AND node_id = %s)",
        (host_id, node_id), "DESC FOR UPDATE OF d",
    )
    if not rows:
        raise HTTPException(status_code=409, detail="this machine does not hold that deployment")
    return rows[0], next(host for host in rows[0]["hosts"] if host["host_id"] == host_id)


def renew(cur: psycopg.Cursor, host_id: str, node_id: str, authorization: str | None, report: HostReport) -> dict:
    """Extend a machine's lease and tell it whether to keep going."""
    row, host = _held(cur, host_id, node_id, authorization)
    now = deps.utcnow()
    if _over_at(host, now):
        raise HTTPException(status_code=409, detail="this machine no longer holds that deployment")
    ready = report.phase == "ready"
    cur.execute(
        """
        UPDATE deployment_hosts SET lease_expires_at = %s, phase = %s, percent = %s,
            ready_at = CASE WHEN %s THEN COALESCE(ready_at, %s) ELSE ready_at END,
            served_until = CASE WHEN %s THEN %s ELSE served_until END
        WHERE host_id = %s
        """,
        (now + LEASE, report.phase, report.percent, ready, now, ready, now, host_id),
    )
    current, reason = state(_load(cur, "d.deployment_id = %s", (row["deployment_id"],))[0], now)
    return {"expires_in_s": LEASE.total_seconds(), "end": current == "stopping", "reason": reason}


def end(cur: psycopg.Cursor, host_id: str, node_id: str, authorization: str | None, reason: str) -> None:
    row, host = _held(cur, host_id, node_id, authorization)
    _end_host(cur, row, host, reason, deps.utcnow())


def _end_host(cur: psycopg.Cursor, row: dict, host: dict, reason: str, now: datetime) -> None:
    """Close one machine's part and charge for it. Repeating it changes nothing."""
    if host["ended_at"] is None:
        lapsed = _over_at(host, now)
        if lapsed:
            reason = "host_lost" if lapsed == host["lease_expires_at"] else "too_slow"
        # A machine that says goodbye was ready until now. One that went silent
        # is only paid up to its last word.
        served = now if host["phase"] == "ready" and not lapsed and reason != "host_lost" else host["served_until"]
        cur.execute(
            "UPDATE deployment_hosts SET ended_at = %s, end_reason = %s, served_until = %s WHERE host_id = %s",
            (lapsed or now, reason, served, host["host_id"]),
        )
        row = _load(cur, "d.deployment_id = %s", (row["deployment_id"],))[0]
    _settle(cur, row, now)


@router.post("/providers/deployments/{host_id}/ended", status_code=204)
def host_ended(
    host_id: HostId, req: HostEnded, node_id: sessions.NodeId, authorization: sessions.Auth = None
) -> None:
    """The machine stopped serving, and why."""
    try:
        with db.connect() as conn, conn.cursor() as cur:
            end(cur, host_id, node_id, authorization, req.reason)
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
