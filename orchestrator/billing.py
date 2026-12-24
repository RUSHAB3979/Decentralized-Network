"""Statements for customers and providers, and the operator's controls.

Everything here is in test credits. No payment provider is connected.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field

from orchestrator import auth, db, deps, ledger, sessions
from orchestrator.liveness import liveness
from orchestrator.models import Strict

router = APIRouter()
STORAGE_ERRORS = sessions.STORAGE_ERRORS


class LedgerLine(BaseModel):
    entry_type: str
    work_kind: str
    work_id: str
    line: str
    units: int | None
    amount_micros: int
    note: str | None
    created_at: datetime


class Statement(BaseModel):
    balance_micros: int
    test_credits: bool = True
    totals: dict[str, int]
    entries: list[LedgerLine]


class CreditRequest(Strict):
    email: str = Field(min_length=3, max_length=320)
    amount_micros: int = Field(gt=0, le=1_000_000_000)
    # Chosen by the caller, so a retried request cannot grant twice.
    grant_id: str = Field(min_length=4, max_length=80)
    note: str = Field(min_length=1, max_length=200)


class RefundRequest(Strict):
    work_kind: Literal["inference", "render", "session", "deployment"]
    work_id: str = Field(min_length=4, max_length=80)
    note: str = Field(min_length=1, max_length=200)


class AccessRequest(Strict):
    """What one customer may use. Leaving a field out keeps it as it is."""

    email: str = Field(min_length=3, max_length=320)
    sessions_enabled: bool | None = None
    deployments_enabled: bool | None = None


class ModelRequest(Strict):
    """A reviewed model. The digest is the one `ollama list` shows, in full."""

    model: str = Field(pattern=r"^[a-z0-9][a-z0-9._/-]{0,90}:[A-Za-z0-9._-]{1,60}$")
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    kind: Literal["chat", "embedding"]
    size_bytes: int = Field(gt=0, le=2 * 1024**4)
    # 0 lets machines without a graphics card run it.
    min_vram_mb: int = Field(ge=0, le=1_000_000)
    licence: str = Field(min_length=2, max_length=120)
    evidence: str = Field(min_length=8, max_length=500)
    available: bool


class TitleRequest(Strict):
    title_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    kind: Literal["game", "workstation"]
    name: str = Field(min_length=1, max_length=120)
    publisher: str = Field(min_length=1, max_length=120)
    summary: str = Field(default="", max_length=400)
    min_vram_mb: int = Field(default=0, ge=0, le=1_000_000)


class ApprovalRequest(Strict):
    rights_basis: Literal[
        "open_licence", "written_permission", "platform_program", "counsel_approved", "internal_demo_only", "blocked"
    ]
    commercial_status: Literal["approved", "conditional", "blocked"]
    # A link or a file reference a later reader can check.
    evidence: str = Field(min_length=8, max_length=500)
    expires_at: datetime | None = None


class NodeSessionApproval(Strict):
    provider_account_id: str = Field(min_length=4, max_length=80)
    approved: bool


def _statement(cur: psycopg.Cursor, column: Literal["user_id", "provider_account_id"], owner: str, balance: int) -> Statement:
    cur.execute(
        f"SELECT * FROM ledger_entries WHERE {column} = %s ORDER BY entry_id DESC LIMIT 100", (owner,)  # noqa: S608
    )
    entries = [LedgerLine(**row) for row in cur.fetchall()]
    cur.execute(
        f"""
        SELECT work_kind, entry_type, SUM(amount_micros)::bigint AS micros FROM ledger_entries
        WHERE {column} = %s GROUP BY work_kind, entry_type
        """,  # noqa: S608
        (owner,),
    )
    totals: dict[str, int] = {}
    for row in cur.fetchall():
        sign = {"customer_charge": 1, "customer_refund": -1, "provider_earning": 1, "provider_reversal": -1}
        if row["entry_type"] in sign:
            totals[row["work_kind"]] = totals.get(row["work_kind"], 0) + sign[row["entry_type"]] * row["micros"]
    return Statement(balance_micros=balance, totals=totals, entries=entries)


@router.get("/v1/billing/statement", response_model=Statement)
def customer_statement(authorization: sessions.Auth = None):
    user_id = deps.authenticate_session(authorization)["user_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            ledger.settle_finished(cur, user_id=user_id)
            return _statement(cur, "user_id", user_id, ledger.balance(cur, user_id))
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.get("/v1/provider/earnings", response_model=Statement)
def provider_statement(authorization: sessions.Auth = None):
    account = deps.authenticate_provider_session(authorization)["provider_account_id"]
    try:
        with db.connect() as conn, conn.cursor() as cur:
            ledger.settle_finished(cur, provider_account_id=account)
            return _statement(cur, "provider_account_id", account, ledger.earnings(cur, account))
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


def _operator(authorization: str | None) -> dict:
    user = deps.authenticate_session(authorization)
    if not user["is_operator"]:
        raise HTTPException(status_code=403, detail="operator access required")
    return user


@router.post("/v1/operator/credits")
def grant_credit(req: CreditRequest, authorization: sessions.Auth = None) -> dict:
    operator = _operator(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT user_id FROM users WHERE email = %s", (auth.normalise_email(req.email),))
            user = cur.fetchone()
            if not user:
                raise HTTPException(status_code=404, detail="no customer has that email")
            added = ledger.grant(
                cur, user["user_id"], req.amount_micros, req.grant_id, req.note, operator["user_id"]
            )
            return {"added": added, "balance_micros": ledger.balance(cur, user["user_id"])}
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.post("/v1/operator/refunds")
def refund_work(req: RefundRequest, authorization: sessions.Auth = None) -> dict:
    operator = _operator(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            refunded = ledger.refund(cur, req.work_kind, req.work_id, req.note, operator["user_id"])
            return {"refunded_micros": refunded}
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.post("/v1/operator/customers/access")
def set_customer_access(req: AccessRequest, authorization: sessions.Auth = None) -> dict:
    _operator(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users SET sessions_enabled = COALESCE(%s, sessions_enabled),
                    deployments_enabled = COALESCE(%s, deployments_enabled)
                WHERE email = %s RETURNING sessions_enabled, deployments_enabled
                """,
                (req.sessions_enabled, req.deployments_enabled, auth.normalise_email(req.email)),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="no customer has that email")
            return row
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.put("/v1/operator/models")
def set_model(req: ModelRequest, authorization: sessions.Auth = None) -> dict:
    """Add a reviewed model, change it, or take it out of the catalogue.

    Deployments that already exist keep the digest they were made with.
    """
    operator = _operator(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO model_catalog (model, digest, kind, size_bytes, min_vram_mb, licence, evidence, reviewer, available, updated_at)
                VALUES (%(model)s, %(digest)s, %(kind)s, %(size_bytes)s, %(min_vram_mb)s, %(licence)s, %(evidence)s,
                    %(reviewer)s, %(available)s, %(now)s)
                ON CONFLICT (model) DO UPDATE SET digest = EXCLUDED.digest, kind = EXCLUDED.kind,
                    size_bytes = EXCLUDED.size_bytes, min_vram_mb = EXCLUDED.min_vram_mb, licence = EXCLUDED.licence,
                    evidence = EXCLUDED.evidence, reviewer = EXCLUDED.reviewer, available = EXCLUDED.available,
                    updated_at = EXCLUDED.updated_at
                """,
                {**req.model_dump(), "reviewer": operator["user_id"], "now": deps.utcnow()},
            )
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return {"model": req.model, "available": req.available}


@router.post("/v1/operator/session-titles", status_code=201)
def add_title(req: TitleRequest, authorization: sessions.Auth = None) -> dict:
    """Describe a title. It stays invisible until its rights are approved."""
    _operator(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO session_titles (title_id, kind, name, publisher, summary, min_vram_mb)
                VALUES (%(title_id)s, %(kind)s, %(name)s, %(publisher)s, %(summary)s, %(min_vram_mb)s)
                ON CONFLICT (title_id) DO NOTHING RETURNING title_id
                """,
                req.model_dump(),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=409, detail="that title already exists")
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return {"title_id": req.title_id}


@router.post("/v1/operator/session-titles/{title_id}/approvals", status_code=201)
def approve_title(
    title_id: Annotated[str, Path(max_length=64)], req: ApprovalRequest, authorization: sessions.Auth = None
) -> dict:
    """Record a rights decision. The newest one is in force."""
    operator = _operator(authorization)
    if req.commercial_status == "approved" and req.rights_basis in ("internal_demo_only", "blocked"):
        raise HTTPException(status_code=422, detail="that rights basis does not allow commercial use")
    try:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM session_titles WHERE title_id = %s", (title_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="title not found")
            cur.execute(
                """
                INSERT INTO title_approvals (title_id, rights_basis, commercial_status, evidence, reviewer, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING approval_id
                """,
                (title_id, req.rights_basis, req.commercial_status, req.evidence, operator["user_id"], req.expires_at),
            )
            return {"title_id": title_id, "approval_id": cur.fetchone()["approval_id"]}
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


@router.post("/v1/operator/providers/nodes/{node_id}/session-approval")
def approve_node_sessions(
    node_id: Annotated[str, Path(min_length=8, max_length=64)], req: NodeSessionApproval, authorization: sessions.Auth = None
) -> dict:
    """Let one machine host live sessions, or stop it. Mirrors inference approval."""
    operator = _operator(authorization)
    try:
        with db.connect() as conn, conn.cursor() as cur:
            credential = deps.node_credential(cur, node_id)
            if not credential or credential["provider_account_id"] != req.provider_account_id:
                raise HTTPException(status_code=404, detail="enrolled node for this provider not found")
            cur.execute(
                "SELECT session_eligible, last_heartbeat_at FROM provider_nodes WHERE node_id = %s FOR UPDATE", (node_id,)
            )
            node = cur.fetchone()
            if not node:
                raise HTTPException(status_code=409, detail="the machine must register first")
            if req.approved and (
                credential["revoked_at"] is not None
                or liveness(node["last_heartbeat_at"], deps.utcnow(), deps.ttl()) != "online"
                or node["last_heartbeat_at"] < credential["issued_at"]
            ):
                raise HTTPException(status_code=409, detail="a fresh heartbeat with the current credential is required")
            changed = node["session_eligible"] != req.approved
            if changed:
                cur.execute("UPDATE provider_nodes SET session_eligible = %s WHERE node_id = %s", (req.approved, node_id))
                deps.record_provider_node_event(
                    cur, node_id, req.provider_account_id, operator["user_id"],
                    "sessions_approved" if req.approved else "sessions_paused",
                )
    except STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc
    return {"node_id": node_id, "session_eligible": req.approved, "changed": changed}
