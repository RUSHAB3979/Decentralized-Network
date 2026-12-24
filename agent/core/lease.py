"""Holding claimed work, and noticing when it is no longer ours.

The orchestrator owns every lease. This side renews while the work is alive and
stops the work when the lease is gone. Each bug here leaves a working system
that wastes GPUs, so the timing is written down:

- Renew at a third of the lease. With a 90s lease that is every 30s, so two
  renewals in a row can fail outright before the lease is at risk.
- A renewal times out after at most 15s, which is longer than the
  orchestrator's slowest honest answer (a 5s connect timeout per address plus
  the query) and shorter than the gap between renewals.
- The deadline is measured from BEFORE the request was sent, on this machine's
  monotonic clock, using a duration from the server. Neither a wrong wall clock
  nor a slow reply can make us believe we hold work longer than we do.
- Sleep is the normal case. The monotonic clock may not advance during suspend,
  so waking up is handled by asking the server, whose answer is final.
- The server caps how long one claim can be renewed. Without that, a hung
  runtime beside a healthy renewal thread would hold a job forever.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

MAX_RENEW_TIMEOUT_S = 15.0
MIN_RENEW_INTERVAL_S = 1.0


class LeaseLost(Exception):
    """The orchestrator says this machine no longer holds the work."""


@dataclass(frozen=True)
class Lease:
    """One unit of claimed work. `deadline` is on time.monotonic()'s clock."""

    kind: str  # "inference", "render" or "session"
    work_id: str
    duration_s: float
    deadline: float

    @classmethod
    def starting(cls, kind: str, work_id: str, duration_s: float, asked_at: float) -> Lease:
        """`asked_at` is time.monotonic() from before the request went out."""
        return cls(kind, work_id, duration_s, asked_at + duration_s)


# Sends one authenticated POST for this node: (path, timeout, json) -> response.
Post = Callable[[str, float, "dict | None"], httpx.Response]


def renew(post: Post, lease: Lease, report: dict | None = None) -> tuple[Lease, dict]:
    """Extend a lease. Raises LeaseLost when the server says it is gone."""
    asked_at = time.monotonic()
    timeout = min(MAX_RENEW_TIMEOUT_S, max(MIN_RENEW_INTERVAL_S, lease.duration_s / 3))
    response = post(f"/providers/leases/{lease.kind}/{lease.work_id}/renew", timeout, report)
    if response.status_code in (401, 404, 409):
        raise LeaseLost(f"{lease.kind} {lease.work_id}: HTTP {response.status_code}")
    response.raise_for_status()
    body = response.json()
    renewed = Lease.starting(lease.kind, lease.work_id, float(body["expires_in_s"]), asked_at)
    return renewed, body


def release(post: Post, lease: Lease) -> None:
    """Hand unfinished work back now instead of letting the lease run out.

    Safe to call twice and after expiry. A failure is swallowed on purpose: the
    lease still lapses by itself, and this runs while the app is closing.
    """
    try:
        post(f"/providers/leases/{lease.kind}/{lease.work_id}/release", 5.0, None)
    except (httpx.HTTPError, OSError):
        pass


class LeaseKeeper:
    """Renews one lease on its own thread for as long as the `with` block runs.

    `lost` is set once, when the work is no longer ours. The owner decides what
    stopping means: a stream is torn down, a finished render is dropped.
    """

    def __init__(
        self,
        post: Post,
        lease: Lease,
        on_lost: Callable[[], None] | None = None,
        on_renewed: Callable[[dict], None] | None = None,
        *,
        report: Callable[[], dict] | None = None,
        interval_s: float | None = None,
    ) -> None:
        """`report` is sent with each renewal. `interval_s` renews more often
        than a third of the lease, for sessions whose renewals carry news."""
        self._post = post
        self._lease = lease
        self._on_lost = on_lost
        self._on_renewed = on_renewed
        self._report = report
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.lost = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name=f"lease-{lease.kind}", daemon=True
        )

    @property
    def lease(self) -> Lease:
        return self._lease

    def __enter__(self) -> LeaseKeeper:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def stop(self) -> None:
        """Stop renewing. Does not release: finished work is reported instead."""
        self._stop.set()
        self._wake.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=MAX_RENEW_TIMEOUT_S + 1)

    def renew_now(self) -> None:
        """Renew without waiting for the next turn, because the report changed."""
        self._wake.set()

    def _lose(self) -> None:
        if self._stop.is_set() or self.lost.is_set():
            return
        self.lost.set()
        if self._on_lost:
            self._on_lost()

    def _interval(self) -> float:
        third = self._lease.duration_s / 3
        return max(MIN_RENEW_INTERVAL_S, min(third, self._interval_s or third))

    def _run(self) -> None:
        interval = self._interval()
        wait = interval
        while True:
            self._wake.wait(wait)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self._lease, body = renew(
                    self._post, self._lease, self._report() if self._report else None
                )
            except LeaseLost as exc:
                print(f"[lease] lost {exc}")
                self._lose()
                return
            except (httpx.HTTPError, OSError, ValueError, KeyError) as exc:
                left = self._lease.deadline - time.monotonic()
                status = getattr(getattr(exc, "response", None), "status_code", None)
                why = f"HTTP {status}" if status else type(exc).__name__
                print(f"[lease] renewal failed ({why}); {max(0, left):.0f}s left")
                if left <= 0:
                    self._lose()
                    return
                # Retry sooner than a healthy renewal, never in a tight loop.
                wait = max(MIN_RENEW_INTERVAL_S, min(interval / 3, left))
                continue
            wait = interval = self._interval()
            if self._on_renewed:
                self._on_renewed(body)
