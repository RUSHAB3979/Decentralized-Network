"""What is owed, computed only from things the orchestrator observed.

A wrong bill looks exactly like a right one, so the rules are few and each has a
test:

1. Amounts are integers in micro-dollars. Charges round down.
2. charge = provider earning + platform fee, exactly, for every piece of work.
3. Settling the same work again changes nothing. The database's unique key is
   what guarantees it, not a check in this file.
4. Entries are never edited. A refund is a new set of entries that reverses the
   original, share by share.
5. Failed work is not billed.

No real money moves. These are records in test credits.
"""

from __future__ import annotations

import os
from collections.abc import Callable

import psycopg
from fastapi import HTTPException

from orchestrator.deps import max_frame_attempts


# Work that is paid by time ends without a last message when a machine loses
# power. Each such feature registers here how to charge for it, and how much of
# the balance its running work can still cost.
SETTLERS: list[Callable[..., None]] = []
PROMISES: list[Callable[[psycopg.Cursor, str], int]] = []


def settle_finished(cur: psycopg.Cursor, *, user_id: str | None = None, provider_account_id: str | None = None) -> None:
    """Charge for everything that has ended. Call it before showing a balance."""
    for settler in SETTLERS:
        settler(cur, user_id=user_id, provider_account_id=provider_account_id)


def fee_basis_points() -> int:
    """The platform's share, in hundredths of a percent. 2000 is 20%."""
    try:
        return min(10_000, max(0, int(os.getenv("PLATFORM_FEE_BPS", "2000"))))
    except ValueError:
        return 2000


def enforced() -> bool:
    """Whether work is refused when a customer has no credit left."""
    return os.getenv("BILLING_ENFORCED", "").strip().lower() in {"1", "true", "yes"}


def price(cur: psycopg.Cursor, work_kind: str, unit: str) -> dict:
    cur.execute(
        """
        SELECT amount_micros, per_units FROM prices
        WHERE work_kind = %s AND unit = %s AND effective_from <= now()
        ORDER BY effective_from DESC, price_id DESC LIMIT 1
        """,
        (work_kind, unit),
    )
    row = cur.fetchone()
    if not row:
        # Free by accident is a quiet failure. Refuse to guess a price.
        raise LookupError(f"no price is set for {work_kind} {unit}")
    return row


def amount(units: int, amount_micros: int, per_units: int) -> int:
    if units < 0:
        raise ValueError("units cannot be negative")
    return units * amount_micros // per_units


def _add(cur: psycopg.Cursor, entry_type: str, work: tuple[str, str], line: str, micros: int, **extra) -> int:
    values = {
        "user_id": None, "provider_account_id": None, "units": None,
        "price_micros": None, "price_per_units": None, "note": None, "recorded_by": None, **extra,
    }
    cur.execute(
        """
        INSERT INTO ledger_entries (entry_type, work_kind, work_id, line, amount_micros,
            user_id, provider_account_id, units, price_micros, price_per_units, note, recorded_by)
        VALUES (%(entry_type)s, %(kind)s, %(id)s, %(line)s, %(micros)s,
            %(user_id)s, %(provider_account_id)s, %(units)s, %(price_micros)s, %(price_per_units)s, %(note)s, %(recorded_by)s)
        ON CONFLICT (work_kind, work_id, entry_type, line) DO NOTHING
        """,
        {"entry_type": entry_type, "kind": work[0], "id": work[1], "line": line, "micros": micros, **values},
    )
    return cur.rowcount


def settle(
    cur: psycopg.Cursor,
    work_kind: str,
    work_id: str,
    *,
    user_id: str,
    provider_account_id: str | None,
    lines: list[tuple[str, int, dict]],
) -> int:
    """Record one finished piece of work: (unit, units, price) per line.

    Runs in the caller's transaction, so the work and its charge are saved
    together or not at all. Returns the total charged now, or 0 if this work was
    already settled.
    """
    work = (work_kind, work_id)
    # Serialises two settlers of the same work. Without it, one could write the
    # charges while the other wrote the shares from different numbers.
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"ledger:{work_kind}:{work_id}",))
    cur.execute(
        "SELECT 1 FROM ledger_entries WHERE work_kind = %s AND work_id = %s LIMIT 1", work
    )
    if cur.fetchone():
        return 0
    total = 0
    for unit, units, rate in lines:
        micros = amount(units, rate["amount_micros"], rate["per_units"])
        total += micros
        _add(
            cur, "customer_charge", work, unit, micros, user_id=user_id, units=units,
            price_micros=rate["amount_micros"], price_per_units=rate["per_units"],
        )
    fee = total * fee_basis_points() // 10_000
    if provider_account_id is None:
        # A machine with no account behind it has nobody to pay.
        fee = total
    else:
        _add(cur, "provider_earning", work, "total", total - fee, provider_account_id=provider_account_id)
    _add(cur, "platform_fee", work, "total", fee)
    return total


_REVERSES = {
    "customer_charge": "customer_refund",
    "provider_earning": "provider_reversal",
    "platform_fee": "fee_reversal",
}


def refund(cur: psycopg.Cursor, work_kind: str, work_id: str, note: str, recorded_by: str | None = None) -> int:
    """Reverse a piece of work in full. Returns what the customer got back now."""
    cur.execute(
        "SELECT * FROM ledger_entries WHERE work_kind = %s AND work_id = %s", (work_kind, work_id)
    )
    returned = 0
    for row in cur.fetchall():
        reversal = _REVERSES.get(row["entry_type"])
        if not reversal:
            continue
        added = _add(
            cur, reversal, (work_kind, work_id), row["line"], row["amount_micros"],
            user_id=row["user_id"], provider_account_id=row["provider_account_id"], note=note,
            recorded_by=recorded_by,
        )
        if added and reversal == "customer_refund":
            returned += row["amount_micros"]
    return returned


def grant(
    cur: psycopg.Cursor, user_id: str, micros: int, grant_id: str, note: str, recorded_by: str | None = None
) -> bool:
    """Add test credit once per grant_id."""
    return bool(_add(
        cur, "credit_grant", ("grant", grant_id), "total", micros,
        user_id=user_id, note=note, recorded_by=recorded_by,
    ))


def balance(cur: psycopg.Cursor, user_id: str) -> int:
    cur.execute(
        """
        SELECT COALESCE(SUM(CASE entry_type
            WHEN 'credit_grant' THEN amount_micros WHEN 'customer_refund' THEN amount_micros
            WHEN 'customer_charge' THEN -amount_micros ELSE 0 END), 0)::bigint AS micros
        FROM ledger_entries WHERE user_id = %s
        """,
        (user_id,),
    )
    return cur.fetchone()["micros"]


def available(cur: psycopg.Cursor, user_id: str) -> int:
    """Balance that is not already promised to work that is still running."""
    cur.execute(
        """
        SELECT COALESCE(SUM(GREATEST(0, (j.spending_limit_usd * 1000000)::bigint - COALESCE((
            SELECT SUM(l.amount_micros) FROM ledger_entries l
            JOIN render_frames f ON f.frame_id = l.work_id AND f.job_id = j.job_id
            WHERE l.work_kind = 'render' AND l.entry_type = 'customer_charge'), 0))), 0)::bigint AS promised
        FROM render_jobs j WHERE j.user_id = %s AND j.status = 'queued' AND j.spending_limit_usd IS NOT NULL
          -- The stored status stays 'queued' after the last frame lands, so ask
          -- the frames, or a finished job would hold its whole limit forever.
          AND EXISTS (SELECT 1 FROM render_frames f WHERE f.job_id = j.job_id AND (f.status = 'queued'
              OR (f.status = 'claimed' AND (f.attempts < %s OR f.lease_expires_at > now()))))
        """,
        (user_id, max_frame_attempts()),
    )
    promised = cur.fetchone()["promised"] + sum(promise(cur, user_id) for promise in PROMISES)
    return balance(cur, user_id) - promised


def require(cur: psycopg.Cursor, user_id: str, micros: int, what: str) -> None:
    """Refuse work that could cost more than the customer has. 402 if so.

    Only when billing is enforced. Checked against the most the work can cost,
    before it starts, because afterwards the GPU time is already spent. Requests
    sent at the same moment can each pass, so the overshoot is bounded by the
    per-key limit on simultaneous requests rather than being zero.
    """
    if enforced() and available(cur, user_id) < micros:
        raise HTTPException(status_code=402, detail=f"not enough credit for {what}")


def earnings(cur: psycopg.Cursor, provider_account_id: str) -> int:
    cur.execute(
        """
        SELECT COALESCE(SUM(CASE entry_type WHEN 'provider_earning' THEN amount_micros
            WHEN 'provider_reversal' THEN -amount_micros ELSE 0 END), 0)::bigint AS micros
        FROM ledger_entries WHERE provider_account_id = %s
        """,
        (provider_account_id,),
    )
    return cur.fetchone()["micros"]
