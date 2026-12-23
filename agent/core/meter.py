"""A provider's own durable record of the work this machine did.

This is EVIDENCE, not the bill. The orchestrator computes what is owed from
things it observed itself, because a machine that reports its own earnings can
report anything. This journal exists for the other direction: so a provider can
show work that the marketplace failed to record, for example when a finished
answer could not be delivered.

What is sold, decided here once:
- inference: tokens, as counted by the runtime and bounded by the orchestrator;
- render: GPU time, bounded by how long the orchestrator saw the claim held;
- live sessions: seconds the orchestrator saw both ends connected.
Model loading is not billed. It is a cost of offering a model, and no customer
asked for it.

Two properties matter, and both are quiet when broken:
- a record survives the machine being switched off the moment record() returns;
- the same piece of work is counted once, however many times it is recorded.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from agent import identity

_FILENAME = "usage.sqlite3"
_lock = threading.Lock()


@dataclass(frozen=True)
class Usage:
    """What one finished piece of work used. Integers only, so sums are exact."""

    kind: str  # "inference", "render" or "session"
    work_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    gpu_ms: int = 0

    def __post_init__(self) -> None:
        for name in ("input_tokens", "output_tokens", "gpu_ms"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")


def _path() -> Path:
    return identity.state_dir() / _FILENAME


def _open() -> sqlite3.Connection:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    # FULL: commit returns only after the data is on disk. This is a gaming PC;
    # it gets put to sleep and switched off at the wall mid-job.
    conn.execute("PRAGMA synchronous = FULL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS usage (
            kind TEXT NOT NULL, work_id TEXT NOT NULL,
            input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
            gpu_ms INTEGER NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0,
            recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (kind, work_id)
        )
        """
    )
    return conn


def record(usage: Usage) -> None:
    """Save usage durably. Recording the same work twice changes nothing.

    A second record that disagrees raises. Keeping either number silently would
    be a guess about somebody's money.
    """
    values = (usage.input_tokens, usage.output_tokens, usage.gpu_ms)
    with _lock, closing(_open()) as conn, conn:
        conn.execute(
            "INSERT OR IGNORE INTO usage (kind, work_id, input_tokens, output_tokens, gpu_ms)"
            " VALUES (?, ?, ?, ?, ?)",
            (usage.kind, usage.work_id, *values),
        )
        saved = conn.execute(
            "SELECT input_tokens, output_tokens, gpu_ms FROM usage WHERE kind = ? AND work_id = ?",
            (usage.kind, usage.work_id),
        ).fetchone()
    if saved != values:
        raise ValueError(f"{usage.kind} {usage.work_id} was already recorded differently")


def pending(limit: int = 200) -> list[Usage]:
    """Usage the orchestrator has not confirmed yet, oldest first."""
    with _lock, closing(_open()) as conn:
        rows = conn.execute(
            "SELECT kind, work_id, input_tokens, output_tokens, gpu_ms FROM usage"
            " WHERE acknowledged = 0 ORDER BY rowid LIMIT ?",
            (limit,),
        ).fetchall()
    return [Usage(*row) for row in rows]


def acknowledge(usage: list[Usage]) -> None:
    """Mark usage as confirmed. Kept rather than deleted, so it can be disputed.

    Idempotent. Work that was never recorded here is ignored.
    """
    with _lock, closing(_open()) as conn, conn:
        conn.executemany(
            "UPDATE usage SET acknowledged = 1 WHERE kind = ? AND work_id = ?",
            [(item.kind, item.work_id) for item in usage],
        )


def save(usage: Usage) -> None:
    """record(), for callers whose real job must not fail over a full disk."""
    _quietly(record, usage)


def confirm(usage: Usage) -> None:
    """acknowledge() one record, on the same terms as save()."""
    _quietly(acknowledge, [usage])


def _quietly(action: Callable, argument: object) -> None:
    try:
        action(argument)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"[meter] the local usage record was not updated: {type(exc).__name__}: {exc}")
