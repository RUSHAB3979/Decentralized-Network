"""Money records. A wrong amount never raises, so every rule gets a test."""

from __future__ import annotations

import base64
import struct
import threading
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi import HTTPException

from orchestrator import db, ledger, main, sessions
from orchestrator.tests.session_kit import NODE_ID, Kit

RATE = {"amount_micros": 460_000, "per_units": 3600}


@pytest.fixture
def kit(client, monkeypatch):
    sessions.create_limit.reset()
    return Kit(client, monkeypatch)


def settle(work_id, units=100, provider="prv_one"):
    with db.connect() as conn, conn.cursor() as cur:
        return ledger.settle(cur, "session", work_id, user_id="usr_player", provider_account_id=provider, lines=[("second", units, RATE)])


def test_charges_round_down_and_reject_negative_units():
    assert ledger.amount(1, 460_000, 3600) == 127
    with pytest.raises(ValueError):
        ledger.amount(-1, 1, 1)


def test_every_charge_splits_exactly_into_earning_and_fee(kit, monkeypatch):
    for index, (units, bps) in enumerate([(1, 2000), (7, 3333), (99, 1), (3599, 10_000), (0, 2000), (12345, 0)]):
        monkeypatch.setenv("PLATFORM_FEE_BPS", str(bps))
        settle(f"w{index}", units)
        got = kit.charges(f"w{index}")
        assert got["customer_charge"] == got["provider_earning"] + got["platform_fee"], (units, bps)


def test_settling_twice_at_once_charges_once(kit):
    barrier = threading.Barrier(4)

    def go(_):
        barrier.wait()
        return settle("race")

    with ThreadPoolExecutor(4) as pool:
        totals = sorted(pool.map(go, range(4)))
    assert totals == [0, 0, 0, 12_777]
    assert kit.charges("race")["customer_charge"] == 12_777


def test_entries_cannot_be_edited_or_deleted(kit):
    settle("fixed")
    for statement in ("UPDATE ledger_entries SET amount_micros = 0", "DELETE FROM ledger_entries"):
        with pytest.raises(psycopg.errors.RaiseException):
            kit.sql(statement)


def test_a_refund_reverses_every_share_once(kit):
    settle("bad")
    with db.connect() as conn, conn.cursor() as cur:
        assert ledger.refund(cur, "session", "bad", "stream failed") == 12_777
        assert ledger.refund(cur, "session", "bad", "again") == 0
        assert ledger.balance(cur, "usr_player") == 0 and ledger.earnings(cur, "prv_one") == 0


def test_a_missing_price_is_an_error_not_free_work(kit):
    with db.connect() as conn, conn.cursor() as cur, pytest.raises(LookupError):
        ledger.price(cur, "session", "parsec")


# ------------------------------------------------------------------ inference


def queue_job(kit, content="hello"):
    kit.sql("UPDATE provider_nodes SET inference_eligible = TRUE, ollama_reachable = TRUE, local_models = '{m}', last_heartbeat_at = now()")
    kit.sql("INSERT INTO marketplace_api_keys (key_id, name, key_prefix, key_hash, user_id) VALUES ('k','n','p','h','usr_player') ON CONFLICT DO NOTHING")
    kit.sql("INSERT INTO inference_requests (request_id, api_key_id, node_id, model, status) VALUES ('r1','k',%s,'m','running')", NODE_ID)
    kit.sql(
        "INSERT INTO inference_jobs (job_id, request_id, node_id, model, payload) VALUES ('job_1','r1',%s,'m',%s)", NODE_ID,
        psycopg.types.json.Json({"model": "m", "messages": [{"role": "user", "content": content}], "temperature": None, "max_tokens": None}),
    )


def claim_job(kit, **params):
    return kit.client.post("/providers/work/claim", params={"node_id": NODE_ID, **params}, headers=kit.token).json()["job"]


def finish_job(kit, **body):
    return kit.client.post(
        "/providers/work/job_1/result", params={"node_id": NODE_ID}, headers=kit.token,
        json={"status": "completed", "content": "hi there", "prompt_tokens": 5, "completion_tokens": 3, **body},
    )


def test_a_provider_cannot_bill_for_tokens_it_did_not_deliver(kit):
    queue_job(kit)
    claim_job(kit)
    assert finish_job(kit, prompt_tokens=9_000_000, completion_tokens=9_000_000).status_code == 200
    units = {r["line"]: r["units"] for r in kit.sql("SELECT line, units FROM ledger_entries WHERE entry_type = 'customer_charge'")}
    assert units == {"input_token": len("hello") + 16 + 64, "output_token": len("hi there")}


def test_failed_work_is_not_billed(kit):
    queue_job(kit)
    claim_job(kit)
    assert finish_job(kit, status="failed").status_code == 200
    assert kit.sql("SELECT 1 FROM ledger_entries") == []


def test_an_answer_nobody_waited_for_is_refused_and_not_billed(kit):
    queue_job(kit)
    claim_job(kit)
    assert main._abandon_job("job_1") is True
    assert finish_job(kit).status_code == 409
    assert kit.sql("SELECT 1 FROM ledger_entries") == []


def test_an_answer_that_beat_the_timeout_is_still_delivered(kit):
    queue_job(kit)
    claim_job(kit)
    finish_job(kit)
    assert main._abandon_job("job_1") is False
    assert main._await_job("job_1", deadline_s=0)["result_content"] == "hi there"


# ------------------------------------------------------------------ leases


def lease(kit, verb, kind="inference", work="job_1"):
    return kit.client.post(f"/providers/leases/{kind}/{work}/{verb}", params={"node_id": NODE_ID}, headers=kit.token)


def test_a_renewing_agent_gets_a_short_lease_and_an_old_one_keeps_the_long_one(kit):
    queue_job(kit)
    assert claim_job(kit)["expires_in_s"] == 180
    assert lease(kit, "release").status_code == 204
    assert claim_job(kit, renews=True)["expires_in_s"] == 90
    assert lease(kit, "renew").json() == {"expires_in_s": 90}


def test_released_work_is_available_again_and_release_is_repeatable(kit):
    queue_job(kit)
    claim_job(kit, renews=True)
    assert lease(kit, "release").status_code == lease(kit, "release").status_code == 204
    assert lease(kit, "renew").status_code == 409
    assert claim_job(kit)["job_id"] == "job_1"


def test_a_hung_job_cannot_be_renewed_forever(kit):
    queue_job(kit)
    claim_job(kit, renews=True)
    kit.clock.forward(16 * 60)
    assert lease(kit, "renew").status_code == 409


# ------------------------------------------------------------------ rendering


def queue_frames(kit, limit):
    kit.sql("UPDATE users SET render_enabled = TRUE")
    kit.sql("""INSERT INTO render_jobs (job_id, user_id, status, blender_version, engine, frame_start, frame_end,
        output_format, source_object_key, spending_limit_usd) VALUES ('rj','usr_player','queued','4.3','cycles',1,3,'png','k',%s)""", limit)
    for n in (1, 2, 3):
        kit.sql("""INSERT INTO render_frames (frame_id, job_id, frame_number, status, node_id, provider_account_id, claimed_at)
            VALUES (%s,'rj',%s,'claimed',%s,'prv_one', now() - interval '60 seconds')""", f"frame_{n}", n, NODE_ID)


def settle_frame(kit, n, seconds):
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("UPDATE render_frames SET status = 'completed' WHERE frame_id = %s RETURNING *", (f"frame_{n}",))
        main._settle_frame(cur, cur.fetchone(), seconds, main._now())


def test_render_time_is_capped_by_how_long_the_frame_was_held(kit):
    queue_frames(kit, None)
    settle_frame(kit, 1, seconds=80_000)
    units = kit.sql("SELECT units FROM ledger_entries WHERE entry_type = 'customer_charge'")[0]["units"]
    assert 60_000 <= units <= 62_000


def test_the_spending_limit_is_never_exceeded_and_stops_the_job_out_loud(kit):
    queue_frames(kit, 0.01)  # one 60s frame costs about 6,666 micros
    settle_frame(kit, 1, 60)
    settle_frame(kit, 2, 60)
    total = kit.sql("SELECT SUM(amount_micros)::bigint AS n FROM ledger_entries WHERE entry_type = 'customer_charge'")[0]["n"]
    assert 9_990 <= total <= 10_000
    job = kit.sql("SELECT status, error_code FROM render_jobs")[0]
    assert (job["status"], job["error_code"]) == ("cancelled", "spending_limit_reached")


# ------------------------------------------------------------------ credit


def test_a_finished_render_gives_back_the_credit_it_did_not_use(kit, monkeypatch):
    monkeypatch.setenv("BILLING_ENFORCED", "true")
    with db.connect() as conn, conn.cursor() as cur:
        ledger.grant(cur, "usr_player", 1_000_000, "g1", "test")
    queue_frames(kit, 0.90)
    with db.connect() as conn, conn.cursor() as cur:
        assert ledger.available(cur, "usr_player") == 100_000
        with pytest.raises(HTTPException) as refused:
            ledger.require(cur, "usr_player", 100_001, "more")
        assert refused.value.status_code == 402
    for n in (1, 2, 3):
        settle_frame(kit, n, 60)
    with db.connect() as conn, conn.cursor() as cur:
        assert ledger.available(cur, "usr_player") == ledger.balance(cur, "usr_player") > 900_000


def test_a_request_that_could_cost_too_much_never_reaches_a_machine(kit, monkeypatch):
    monkeypatch.setenv("BILLING_ENFORCED", "true")
    queue_job(kit)
    ask = main.ChatCompletionRequest(model="m", messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(HTTPException) as refused:
        main._dispatch_chat_completion(ask, {"key_id": "k", "user_id": "usr_player"})
    assert refused.value.status_code == 402
    assert len(kit.sql("SELECT 1 FROM inference_jobs")) == 1


# ------------------------------------------------------------------ embeddings


def ask_for_vectors(kit, vectors, encoding="float", **reported):
    """Run one embedding request with a machine answering it from another thread."""
    kit.sql("UPDATE provider_nodes SET inference_eligible = TRUE, ollama_reachable = TRUE, local_models = '{e}', last_heartbeat_at = now()")
    kit.sql("INSERT INTO marketplace_api_keys (key_id, name, key_prefix, key_hash, user_id) VALUES ('k','n','p','h','usr_player') ON CONFLICT DO NOTHING")
    offers = []

    def machine():
        for _ in range(100):
            assert claim_job(kit) is None, "an agent that cannot embed was given an embedding"
            job = claim_job(kit, embeds=True)
            if job:
                offers.append(job)
                kit.client.post(
                    f"/providers/work/{job['job_id']}/result", params={"node_id": NODE_ID}, headers=kit.token,
                    json={"status": "completed", "embeddings": vectors, "prompt_tokens": 9_000_000, **reported},
                )
                return
            threading.Event().wait(0.05)

    worker = threading.Thread(target=machine)
    worker.start()
    try:
        return kit.client.post(
            "/v1/embeddings", json={"model": "e", "input": ["one", "two"], "encoding_format": encoding},
            headers={"Authorization": "Bearer test"},
        ), offers
    finally:
        worker.join(10)


@pytest.fixture
def any_key(monkeypatch):
    monkeypatch.setattr(main, "_authenticate_api_key", lambda _h: {"key_id": "k", "user_id": "usr_player"})


def test_embeddings_come_back_in_order_and_only_input_is_billed(kit, any_key):
    reply, offers = ask_for_vectors(kit, [[1.0, 2.0], [3.0, 4.0]])
    assert reply.status_code == 200, reply.text
    assert [(d["index"], d["embedding"]) for d in reply.json()["data"]] == [(0, [1.0, 2.0]), (1, [3.0, 4.0])]
    assert offers[0]["payload"]["input"] == ["one", "two"]
    charges = kit.sql("SELECT line, units FROM ledger_entries WHERE entry_type = 'customer_charge'")
    assert [(c["line"], c["units"]) for c in charges] == [("input_token", 3 + 3 + 32 + 64)]


def test_the_base64_form_openai_clients_ask_for(kit, any_key):
    reply, _ = ask_for_vectors(kit, [[1.0, 2.0], [3.0, 4.0]], encoding="base64")
    raw = base64.b64decode(reply.json()["data"][1]["embedding"])
    assert struct.unpack("<2f", raw) == (3.0, 4.0)


@pytest.mark.parametrize("vectors", [[[1.0, 2.0]], [[1.0, 2.0], [3.0]], [[], []], None])
def test_vectors_that_do_not_match_the_input_fail_and_are_not_billed(kit, any_key, vectors):
    reply, _ = ask_for_vectors(kit, vectors)
    assert reply.status_code == 502 and "bad_vectors" in reply.text
    assert kit.sql("SELECT 1 FROM ledger_entries") == []


# ------------------------------------------------------------------ failing machines


def history(kit, *results, minutes_ago=1):
    for index, status in enumerate(results):
        kit.sql("INSERT INTO inference_requests (request_id, api_key_id, node_id, model, status) VALUES (%s,'k',%s,'m','x')", f"h{index}", NODE_ID)
        kit.sql(
            """INSERT INTO inference_jobs (job_id, request_id, node_id, model, payload, status, completed_at, error_code)
            VALUES (%s,%s,%s,'m','{}',%s, now() - %s * interval '1 minute' - %s * interval '1 second', %s)""",
            f"h{index}", f"h{index}", NODE_ID, status.split(":")[0], minutes_ago, index, status.partition(":")[2] or None,
        )


@pytest.mark.parametrize(("results", "minutes_ago", "rests"), [
    (("failed",) * 3, 1, True),
    (("failed",) * 3, 11, False),
    (("failed", "failed"), 1, False),
    (("failed", "completed", "failed", "failed"), 1, False),
    (("failed:request_timed_out",) * 3, 1, False),
])
def test_a_machine_rests_after_three_failures_in_a_row(kit, results, minutes_ago, rests):
    queue_job(kit)
    history(kit, *results, minutes_ago=minutes_ago)
    assert (claim_job(kit) is None) is rests


# ------------------------------------------------------------------ video


class Bucket:
    """Object storage that already holds whatever is asked about."""

    head = staticmethod(lambda _key: 5000)
    head_prefix = staticmethod(lambda _key, _n: b"\x00\x00\x00\x20ftypisom")

    def __getattr__(self, name):
        return lambda key, *_a, **_k: f"https://storage.test/{name}/{key}"


def test_a_video_goes_only_to_a_machine_that_can_convert_it(kit, monkeypatch):
    monkeypatch.setattr(main, "_render_storage", Bucket)
    kit.sql("UPDATE users SET render_enabled = TRUE")
    kit.sql("UPDATE provider_nodes SET render_eligible = TRUE, blender_version = '4.3.1', last_heartbeat_at = now()")
    made = kit.client.post("/v1/media/jobs", json={"preset": "mp4-720p", "source_bytes": 5000}, headers=kit.user)
    assert made.status_code == 202, made.text
    job = made.json()["job_id"]
    assert kit.client.post(f"/v1/render/jobs/{job}/uploaded", headers=kit.user).json()["preset"] == "mp4-720p"

    def claim(**extra):
        return kit.client.post("/providers/render/claim", params={"node_id": NODE_ID, **extra}, headers=kit.token).json()["frame"]

    assert claim() is None and claim(media=False) is None
    kit.sql("UPDATE provider_nodes SET blender_version = NULL")
    frame = claim(media=True)
    assert (frame["engine"], frame["preset"]) == ("ffmpeg", "mp4-720p") and frame["output_url"].endswith("000001.mp4")
    done = kit.client.post(
        f"/providers/render/frames/{frame['frame_id']}/result", params={"node_id": NODE_ID}, headers=kit.token,
        json={"status": "completed", "output_bytes": 1, "render_seconds": 0},
    )
    assert done.json()["status"] == "completed"
    assert kit.client.get(f"/v1/render/jobs/{job}", headers=kit.user).json()["status"] == "completed"


def test_upscaling_waits_for_a_machine_that_proved_it_can(kit, monkeypatch):
    """An agent from before upscaling does not say so, and must not be given one."""
    monkeypatch.setattr(main, "_render_storage", Bucket)
    kit.sql("UPDATE users SET render_enabled = TRUE")
    kit.sql("UPDATE provider_nodes SET render_eligible = TRUE, blender_version = '4.3.1', last_heartbeat_at = now()")
    made = kit.client.post("/v1/media/jobs", json={"preset": "upscale-2x", "source_bytes": 5000}, headers=kit.user)
    kit.client.post(f"/v1/render/jobs/{made.json()['job_id']}/uploaded", headers=kit.user)

    def claim(**extra):
        return kit.client.post("/providers/render/claim", params={"node_id": NODE_ID, **extra}, headers=kit.token).json()["frame"]

    assert claim(media=True) is None and claim(upscale=True) is None
    assert claim(media=True, upscale=True)["preset"] == "upscale-2x"


def test_a_made_up_preset_is_refused(kit):
    assert kit.client.post("/v1/media/jobs", json={"preset": "-i /etc/passwd", "source_bytes": 1}, headers=kit.user).status_code == 422
