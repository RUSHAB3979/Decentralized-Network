"""A price for a render before it starts.

A quote is an estimate, a hard maximum and a locked price, valid for a day. The
estimate needs a time per frame, and this server will not invent one: it comes
from the customer or from a job of theirs that already finished.

What could go wrong without anything raising, and what stops it:

- The price changes after the quote. The job is charged at the quote's price,
  which _settle_frame in main.py reads from here.
- One quote is used for two jobs. A unique index on render_jobs refuses it.
- A quote for 10 frames is used for 1,000. take() compares the counts.
- The sample job was cut short by its own limit, so its last frame looks cheap.
  Such a job is refused as a sample.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from orchestrator import db, deps, ledger, limits, sessions
from orchestrator.models import MAX_FRAMES_PER_JOB, Strict

router = APIRouter()
create_limit = limits.RateLimiter(30, 60)

VALID_FOR = timedelta(hours=24)
# Frames differ, and the machine that runs the job may be slower than the one
# that was measured. The maximum is half as much again as the estimate.
MARGIN_PERCENT = 150
CENT = 10_000  # micro-dollars


class QuoteRequest(Strict):
    frame_count: int = Field(ge=1, le=MAX_FRAMES_PER_JOB)
    seconds_per_frame: float | None = Field(default=None, gt=0, le=21_600, allow_inf_nan=False)
    sample_job_id: str | None = Field(default=None, min_length=4, max_length=80)

    @model_validator(mode="after")
    def _one_basis(self):
        if (self.seconds_per_frame is None) == (self.sample_job_id is None):
            raise ValueError("give either seconds_per_frame or sample_job_id")
        return self


class Quote(BaseModel):
    quote_id: str
    frame_count: int
    ms_per_frame: int
    # "customer" for a time they typed, "sample" for one that was measured.
    basis: str
    estimate_micros: int
    max_micros: int
    expires_at: datetime


def _measured_ms(cur: psycopg.Cursor, job_id: str, user_id: str) -> int:
    """Average charged GPU time per finished frame of one of this customer's jobs."""
    cur.execute(
        """
        SELECT j.engine, j.error_code, CEIL(AVG(l.units))::bigint AS ms
        FROM render_jobs j
        LEFT JOIN render_frames f ON f.job_id = j.job_id AND f.status = 'completed'
        LEFT JOIN ledger_entries l ON l.work_kind = 'render' AND l.work_id = f.frame_id
            AND l.entry_type = 'customer_charge' AND l.line = 'gpu_ms'
        WHERE j.job_id = %s AND j.user_id = %s GROUP BY j.job_id
        """,
        (job_id, user_id),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="no such render job")
    if row["engine"] == "ffmpeg":
        raise HTTPException(status_code=409, detail="a video job cannot be used to price a render")
    if row["error_code"] == "spending_limit_reached":
        raise HTTPException(status_code=409, detail="that job stopped at its spending limit, so its times are not complete")
    if not row["ms"]:
        raise HTTPException(status_code=409, detail="that job has no finished frame to measure yet")
    return int(row["ms"])


@router.post("/v1/quotes", response_model=Quote, status_code=201)
def create_quote(req: QuoteRequest, authorization: sessions.Auth = None):
    user_id = deps.authenticate_session(authorization)["user_id"]
    deps.rate_limit(create_limit, user_id)
    now = deps.utcnow()
    try:
        with db.connect() as conn, conn.cursor() as cur:
            if req.sample_job_id:
                basis, ms = "sample", _measured_ms(cur, req.sample_job_id, user_id)
            else:
                basis, ms = "customer", max(1, round(req.seconds_per_frame * 1000))
            rate = ledger.price(cur, "render", "gpu_ms")
            estimate = ledger.amount(ms * req.frame_count, rate["amount_micros"], rate["per_units"])
            # Rounded up to a cent, because a spending limit is stored in cents.
            most = max(CENT, -(-estimate * MARGIN_PERCENT // (100 * CENT)) * CENT)
            cur.execute(
                """
                INSERT INTO render_quotes (quote_id, user_id, frame_count, ms_per_frame, basis,
                    price_micros, price_per_units, estimate_micros, max_micros, created_at, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
                """,
                (f"quo_{uuid4().hex}", user_id, req.frame_count, ms, basis, rate["amount_micros"],
                 rate["per_units"], estimate, most, now, now + VALID_FOR),
            )
            return Quote(**cur.fetchone())
    except sessions.STORAGE_ERRORS as exc:
        raise deps.unavailable(exc) from exc


def take(cur: psycopg.Cursor, quote_id: str, user_id: str, frame_count: int, now: datetime) -> dict:
    """The quote, if this customer may use it for a job of this size."""
    cur.execute("SELECT * FROM render_quotes WHERE quote_id = %s AND user_id = %s", (quote_id, user_id))
    quote = cur.fetchone()
    if not quote:
        raise HTTPException(status_code=404, detail="no such quote")
    if quote["expires_at"] <= now:
        raise HTTPException(status_code=409, detail="that quote has expired; ask for a new one")
    if quote["frame_count"] != frame_count:
        raise HTTPException(
            status_code=409, detail=f"that quote is for {quote['frame_count']} frames, not {frame_count}"
        )
    return quote
