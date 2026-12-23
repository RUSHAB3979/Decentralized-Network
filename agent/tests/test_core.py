"""Credentials, leases and usage: the parts that look fine when they are wrong."""

from __future__ import annotations

import sys
import threading
import time

import httpx
import pytest

from agent import identity, worker
from agent.core import creds, lease, meter
from agent.state import ProviderState

SECRET = "nf_node_" + "s" * 43
REAL_LOAD, REAL_CLEAR = creds.load, creds.clear


@pytest.fixture
def vault(monkeypatch):
    """The real store with a reversible stand-in for DPAPI off Windows."""
    monkeypatch.setattr(creds, "load", REAL_LOAD)
    monkeypatch.setattr(creds, "clear", REAL_CLEAR)
    monkeypatch.setattr(creds, "_cached", None)
    if sys.platform != "win32":
        monkeypatch.setattr(creds, "_protect", lambda data: bytes(b ^ 0x5A for b in data))
        monkeypatch.setattr(creds, "_unprotect", lambda data: bytes(b ^ 0x5A for b in data))
    return creds


def forget(vault, monkeypatch):
    monkeypatch.setattr(vault, "_cached", None)  # as a restarted app would


def test_a_credential_survives_a_restart_and_is_not_on_disk_in_plain_text(vault, monkeypatch):
    assert vault.load() is None
    vault.store(SECRET)
    forget(vault, monkeypatch)
    assert vault.load() == SECRET
    for file in identity.state_dir().iterdir():
        assert SECRET.encode() not in file.read_bytes()


@pytest.mark.parametrize("damage", [b"", b"nf_node_plain", creds._MAGIC + b"\xff\xfe\x00"])
def test_a_damaged_credential_is_an_error_not_an_unenrolled_machine(vault, monkeypatch, damage):
    vault.store(SECRET)
    vault._path().write_bytes(damage)
    forget(vault, monkeypatch)
    with pytest.raises((OSError, RuntimeError)) as caught:
        vault.load()
    assert SECRET not in str(caught.value)


def test_an_interrupted_rotation_keeps_the_old_credential(vault, monkeypatch):
    vault.store(SECRET)

    def power_cut(*_args):
        raise OSError("disk went away")

    monkeypatch.setattr(creds.os, "replace", power_cut)
    with pytest.raises(OSError):
        vault.store("nf_node_" + "n" * 43)
    forget(vault, monkeypatch)
    assert vault.load() == SECRET
    assert [f.name for f in identity.state_dir().iterdir()] == ["node_credential.bin"]


def test_clearing_forgets_at_once_and_removes_an_old_plain_text_copy(vault):
    vault.store(SECRET)
    legacy = identity.state_dir() / "node_token"
    legacy.write_text(SECRET)
    vault.clear()
    vault.clear()
    assert vault.load() is None and not legacy.exists()


def test_clearing_stops_use_even_when_the_file_cannot_be_deleted(vault, monkeypatch):
    vault.store(SECRET)
    monkeypatch.setattr(creds.Path, "unlink", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError):
        vault.clear()
    assert vault._cached is None


@pytest.mark.skipif(sys.platform == "win32", reason="checks the other platforms")
def test_there_is_no_plain_text_fallback_without_dpapi(monkeypatch):
    with pytest.raises(RuntimeError):
        creds.store(SECRET)
    assert not creds._path().exists()


# ------------------------------------------------------------------ leases


def held(seconds=0.3):
    return lease.Lease.starting("render", "frame_1", seconds, time.monotonic())


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(lease, "MIN_RENEW_INTERVAL_S", 0.02)


def test_a_lease_is_kept_through_failures_and_then_reports_what_changed(quick):
    replies = iter([httpx.ConnectError("down"), httpx.Response(503), httpx.Response(200, json={"expires_in_s": 0.3, "output_url": "new"})])
    news = threading.Event()
    sent = []

    def post(path, _timeout, body):
        sent.append((path, body))
        reply = next(replies, httpx.Response(200, json={"expires_in_s": 0.3}))
        if isinstance(reply, Exception):
            raise reply
        reply.request = httpx.Request("POST", "http://x")
        return reply

    with lease.LeaseKeeper(post, held(), on_renewed=lambda b: "output_url" in b and news.set(), report=lambda: {"n": 1}) as keeper:
        assert news.wait(2)
        time.sleep(0.4)  # well past the first lease
        assert not keeper.lost.is_set()
    assert sent[0] == ("/providers/leases/render/frame_1/renew", {"n": 1})


@pytest.mark.parametrize("code", [401, 404, 409])
def test_a_refusal_ends_the_lease_at_once(quick, code):
    told = threading.Event()
    with lease.LeaseKeeper(lambda *_a: httpx.Response(code), held(30), on_lost=told.set, interval_s=0.02) as keeper:
        assert told.wait(2) and keeper.lost.is_set()


def test_news_is_sent_without_waiting_for_the_next_renewal():
    told = threading.Event()

    def post(*_a):
        told.set()
        return httpx.Response(409)

    with lease.LeaseKeeper(post, held(3000)) as keeper:
        assert not told.wait(0.1)
        keeper.renew_now()
        assert told.wait(2)


def test_a_silent_server_loses_the_lease_when_it_runs_out_not_before(quick):
    def post(*_a):
        raise httpx.ConnectTimeout("no answer")

    started = time.monotonic()
    with lease.LeaseKeeper(post, held(0.3)) as keeper:
        assert keeper.lost.wait(3)
    assert 0.28 <= time.monotonic() - started < 1.0


def test_a_slow_reply_does_not_stretch_the_deadline():
    def slow(*_a):
        time.sleep(0.2)
        reply = httpx.Response(200, json={"expires_in_s": 10})
        reply.request = httpx.Request("POST", "http://x")
        return reply

    before = time.monotonic()
    renewed, _body = lease.renew(slow, held())
    assert renewed.deadline <= before + 10.05


def test_quitting_hands_back_the_work_that_is_held(monkeypatch):
    class Supervisor:
        host = "http://ollama.invalid"

    subject = worker.Worker(ProviderState(), Supervisor(), base_url="https://orch.invalid")
    calls = []
    monkeypatch.setattr(subject, "_post", lambda path, *_a: calls.append(path) or httpx.Response(204))
    subject.hand_back()
    with subject.holding("inference", "job_1", {"expires_in_s": 90}, time.monotonic()):
        subject.hand_back()
    subject.hand_back()
    assert calls == ["/providers/leases/inference/job_1/release"]


# ------------------------------------------------------------------ usage


def test_usage_is_counted_once_and_a_disagreement_is_loud():
    usage = meter.Usage("inference", "job_1", 5, 3, 1200)
    meter.record(usage)
    meter.record(usage)
    assert meter.pending() == [usage]
    with pytest.raises(ValueError):
        meter.record(meter.Usage("inference", "job_1", 5, 4, 1200))
    assert meter.pending() == [usage]
    meter.acknowledge([usage])
    assert meter.pending() == []


@pytest.mark.parametrize("bad", [-1, 1.5, True, None])
def test_usage_refuses_numbers_that_cannot_be_summed(bad):
    with pytest.raises(ValueError):
        meter.Usage("render", "frame_1", gpu_ms=bad)


def test_a_broken_usage_file_does_not_stop_the_work(capsys):
    identity.state_dir().mkdir(parents=True)
    (identity.state_dir() / "usage.sqlite3").write_bytes(b"not a database" * 100)
    meter.save(meter.Usage("render", "frame_1"))
    assert "not updated" in capsys.readouterr().out
