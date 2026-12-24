"""Shared fixtures for the orchestrator suite."""

from __future__ import annotations

import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from orchestrator import limits, main


@pytest.fixture(autouse=True)
def _fresh_admission_control():
    """Give every test the whole rate-limit budget.

    The limiters are module-level singletons, because their state has to outlive
    a request. Under pytest that means one test's attempts are charged against
    the next one's allowance: the suite drives every request from the same
    client address, so a handful of tests that each post to /v1/auth/signup add
    up to a 429 in whichever test happens to run sixth. That failure moves when
    tests are added, reordered, or run with -k, which is the worst kind of
    flake to chase.

    Clearing on both sides also means a test that deliberately exhausts a limit
    cannot leave it exhausted for everything after it.
    """
    limits.auth_by_address.reset()
    limits.auth_by_account.reset()
    yield
    limits.auth_by_address.reset()
    limits.auth_by_account.reset()


@pytest.fixture
def client(monkeypatch):
    """The real app on its own schema in a disposable Postgres."""
    dsn = os.environ.get("TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("set TEST_POSTGRES_DSN to run against a disposable Postgres instance")
    name = f"provider_test_{uuid4().hex}"
    identifier = sql.Identifier(name)
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        try:
            monkeypatch.setenv("DATABASE_URL", make_conninfo(dsn, options=f"-csearch_path={name}"))
            monkeypatch.setenv("SIGNUPS_OPEN", "true")
            monkeypatch.setattr(main, "_schema_error", None)
            with TestClient(main.app) as session:
                assert session.get("/health").status_code == 200
                yield session
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))
