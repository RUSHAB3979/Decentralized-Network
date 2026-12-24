"""A customer's own machine for one model: who gets it, who may use it, what it costs."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from orchestrator import db, deployments, deps, inference, ledger
from orchestrator.tests.session_kit import NODE_ID, Kit

GB = 1024**3
MODEL = "qwen2.5:7b"
DIGEST = "a" * 64
SECOND = "second-node-0002"


@pytest.fixture
def kit(client, monkeypatch):
    deployments.create_limit.reset()
    monkeypatch.setenv("DISPATCH_WAIT_SEC", "5")
    made = Kit(client, monkeypatch)
    made.sql("UPDATE users SET deployments_enabled = TRUE")
    made.boss = made.customer("boss@example.test", operator=True)
    ready_machine(made, NODE_ID)
    assert add_model(made).status_code == 200
    key = inference.issue_api_key()
    made.sql(
        "INSERT INTO marketplace_api_keys (key_id, name, key_prefix, key_hash, user_id) VALUES ('key_1','k',%s,%s,'usr_player')",
        key.prefix, key.digest,
    )
    made.key = {"Authorization": f"Bearer {key.secret}"}
    return made


def ready_machine(kit, node_id, space_gb=50, vram=12_000, models="{}"):
    kit.sql(
        """UPDATE provider_nodes SET inference_eligible = TRUE, render_eligible = TRUE, ollama_reachable = TRUE,
           blender_version = '4.3.2', model_space_mb = %s, vram_total_mb = %s, local_models = %s WHERE node_id = %s""",
        space_gb * 1024, vram, models, node_id,
    )


def add_model(kit, model=MODEL, **change):
    return kit.client.put("/v1/operator/models", headers=kit.boss, json={
        "model": model, "digest": DIGEST, "kind": "chat", "size_bytes": 5 * GB, "min_vram_mb": 8_000,
        "licence": "Apache-2.0", "evidence": "https://example.test/licence", "available": True, **change,
    })


def order(kit, user=None, **body):
    return kit.client.post("/v1/deployments", json={"model": MODEL, "max_minutes": 60, **body}, headers=user or kit.user)


def view(kit, dep):
    return kit.client.get(f"/v1/deployments/{dep}", headers=kit.user).json()


def claim(kit, node_id=NODE_ID, token=None):
    kit.sql("UPDATE provider_nodes SET last_heartbeat_at = %s", deps.utcnow())
    reply = kit.client.post("/providers/deployments/claim", params={"node_id": node_id}, headers=token or kit.token)
    assert reply.status_code == 200, reply.text
    return reply.json()["deployment"]


def report(kit, host, phase="ready", percent=100, node_id=NODE_ID, token=None):
    return kit.client.post(
        f"/providers/leases/deployment/{host}/renew", params={"node_id": node_id},
        json={"phase": phase, "percent": percent}, headers=token or kit.token,
    )


def ended(kit, host, reason, node_id=NODE_ID, token=None):
    return kit.client.post(
        f"/providers/deployments/{host}/ended", params={"node_id": node_id}, json={"reason": reason}, headers=token or kit.token
    )


def running(kit, **body):
    """A deployment whose machine is ready. Returns (deployment_id, host_id)."""
    dep = order(kit, **body).json()["deployment_id"]
    host = claim(kit)["host_id"]
    assert report(kit, host).status_code == 200
    return dep, host


def serve(kit, host, seconds, step=30):
    for _ in range(0, seconds, step):
        kit.clock.forward(step)
        assert report(kit, host).status_code == 200


def ask(kit, model=MODEL, key=None):
    return kit.client.post(
        "/v1/chat/completions", headers=key or kit.key,
        json={"model": model, "messages": [{"role": "user", "content": "hello"}], "max_tokens": 20},
    )


def take_job(kit, node_id=NODE_ID, token=None):
    return kit.client.post("/providers/work/claim", params={"node_id": node_id}, headers=token or kit.token).json()["job"]


def answer(kit, job, node_id=NODE_ID, token=None):
    return kit.client.post(f"/providers/work/{job['job_id']}/result", params={"node_id": node_id}, headers=token or kit.token, json={
        "status": "completed", "content": "hi there", "finish_reason": "stop", "prompt_tokens": 5, "completion_tokens": 2,
        "total_duration_ms": 10,
    })


def charged(kit):
    return kit.sql("SELECT work_kind, units, amount_micros FROM ledger_entries WHERE entry_type = 'customer_charge' ORDER BY entry_id")


# ------------------------------------------------------------------ the normal path


def test_from_order_to_answer_to_bill(kit):
    catalog = kit.client.get("/v1/model-catalog", headers=kit.user).json()
    assert [(m["model"], m["machines_ready"], m["price_micros_per_hour"]) for m in catalog] == [(MODEL, 1, 460_000)]
    dep = order(kit).json()
    assert dep["state"] == "waiting"
    offer = claim(kit)
    assert (offer["model"], offer["digest"], offer["needs_gpu"]) == (MODEL, DIGEST, True)
    assert report(kit, offer["host_id"], "downloading", 40).json()["end"] is False
    assert (view(kit, dep["deployment_id"])["state"], view(kit, dep["deployment_id"])["percent"]) == ("downloading", 40)
    report(kit, offer["host_id"], "loading", 0)
    kit.clock.forward(60)
    report(kit, offer["host_id"])
    assert view(kit, dep["deployment_id"])["billable_seconds"] == 0, "starting up is free"
    with ThreadPoolExecutor(1) as pool:
        asked = pool.submit(ask, kit)
        job = None
        while not job:
            job = take_job(kit)
        assert answer(kit, job).status_code == 200
        assert asked.result(10).json()["choices"][0]["message"]["content"] == "hi there"
    assert [m["id"] for m in kit.client.get("/v1/models", headers=kit.key).json()["data"]] == [MODEL]
    serve(kit, offer["host_id"], 600)
    kit.clock.forward(10)
    stopped = kit.client.delete(f"/v1/deployments/{dep['deployment_id']}", headers=kit.user).json()
    assert (stopped["state"], stopped["billable_seconds"]) == ("stopping", 600)
    told = report(kit, offer["host_id"]).json()
    assert (told["end"], told["reason"]) == (True, "stopped")
    assert ended(kit, offer["host_id"], "stopped").status_code == 204
    done = view(kit, dep["deployment_id"])
    assert (done["state"], done["end_reason"], done["billable_seconds"]) == ("ended", "stopped", 610)
    # The time, once, and nothing for the tokens.
    assert charged(kit) == [{"work_kind": "deployment", "units": 610, "amount_micros": 610 * 460_000 // 3600}]
    assert ended(kit, offer["host_id"], "stopped").status_code == 204
    assert len(charged(kit)) == 1


# ------------------------------------------------------------------ who may use the machine


def test_a_rented_machine_answers_only_its_customer(kit):
    ready_machine(kit, NODE_ID, models="{qwen2.5:7b,other:1b}")
    dep, host = running(kit)
    kit.customer("other@example.test")
    key = inference.issue_api_key()
    kit.sql(
        "INSERT INTO marketplace_api_keys (key_id, name, key_prefix, key_hash, user_id) VALUES ('key_2','k',%s,%s,'usr_other')",
        key.prefix, key.digest,
    )
    # Another customer is told that nobody can help, not left to wait.
    assert ask(kit, key={"Authorization": f"Bearer {key.secret}"}).status_code == 503
    # Work that was already queued for anyone is not handed to it.
    kit.sql("INSERT INTO inference_requests (request_id, api_key_id, node_id, model, status) VALUES ('r1','key_2',%s,%s,'running')", NODE_ID, MODEL)
    kit.sql("INSERT INTO inference_jobs (job_id, request_id, node_id, model, payload) VALUES ('job_public','r1',%s,%s,'{}')", NODE_ID, MODEL)
    assert take_job(kit) is None
    render = kit.client.post("/providers/render/claim", params={"node_id": NODE_ID}, headers=kit.token)
    assert render.json()["frame"] is None
    waiting = kit.create().json()["session_id"]
    assert kit.claim()["session"] is None
    # It was the deployment, and nothing else, that kept them away.
    kit.client.delete(f"/v1/deployments/{dep}", headers=kit.user)
    ended(kit, host, "stopped")
    assert kit.claim()["session"]["session_id"] == waiting


def test_a_request_never_goes_to_a_machine_that_was_not_rented_for_it(kit):
    """While the customer's own is loading, a shared one would be charged by the token."""
    token = kit.machine(SECOND, "prv_two")
    ready_machine(kit, SECOND, models="{qwen2.5:7b}")
    order(kit)
    host = claim(kit)["host_id"]
    report(kit, host, "downloading", 10)
    refused = ask(kit)
    assert refused.status_code == 503 and "not ready yet (downloading)" in refused.json()["detail"]
    report(kit, host)
    with ThreadPoolExecutor(1) as pool:
        asked = pool.submit(ask, kit)
        while not kit.sql("SELECT 1 FROM inference_jobs"):
            pass
        assert take_job(kit, SECOND, token) is None
        job = None
        while not job:
            job = take_job(kit)
        answer(kit, job)
        assert asked.result(10).status_code == 200


def test_failed_requests_do_not_rest_a_machine_its_customer_pays_for(kit):
    dep, _host = running(kit)
    for n in range(4):
        kit.sql("INSERT INTO inference_requests (request_id, api_key_id, node_id, model, status) VALUES (%s,'key_1',%s,%s,'failed')", f"r{n}", NODE_ID, MODEL)
        kit.sql("""INSERT INTO inference_jobs (job_id, request_id, node_id, model, payload, status, completed_at, deployment_id)
                   VALUES (%s,%s,%s,%s,'{}','failed', now(), %s)""", f"j{n}", f"r{n}", NODE_ID, MODEL, dep)
    kit.sql("INSERT INTO inference_jobs (job_id, request_id, node_id, model, payload, deployment_id) VALUES ('next','r0',%s,%s,%s,%s)", NODE_ID, MODEL, '{"model": "m"}', dep)
    assert take_job(kit)["job_id"] == "next"


@pytest.mark.parametrize("change", [
    "model_space_mb = 0", "model_space_mb = 5000", "vram_total_mb = 6000", "accepts_work = FALSE",
    "inference_eligible = FALSE", "ollama_reachable = FALSE",
])
def test_a_machine_that_did_not_offer_enough_is_not_used(kit, change):
    order(kit)
    kit.sql(f"UPDATE provider_nodes SET {change}")
    assert claim(kit) is None
    assert kit.client.get("/v1/model-catalog", headers=kit.user).json()[0]["machines_ready"] == 0


def test_a_busy_machine_is_not_taken(kit):
    order(kit)
    kit.sql("INSERT INTO inference_requests (request_id, api_key_id, node_id, model, status) VALUES ('r1','key_1',%s,'m','running')", NODE_ID)
    kit.sql("""INSERT INTO inference_jobs (job_id, request_id, node_id, model, payload, status, lease_expires_at)
               VALUES ('j1','r1',%s,'m','{}','claimed', now() + interval '1 minute')""", NODE_ID)
    assert claim(kit) is None
    kit.sql("UPDATE inference_jobs SET status = 'completed', completed_at = now()")
    assert claim(kit)


# ------------------------------------------------------------------ losing a machine


def test_a_silent_machine_is_paid_to_its_last_word_and_replaced(kit):
    token = kit.machine(SECOND, "prv_two")
    ready_machine(kit, SECOND)
    dep, host = running(kit)
    serve(kit, host, 300)
    kit.clock.forward(89)
    assert claim(kit, SECOND, token) is None
    kit.clock.forward(2)
    assert view(kit, dep)["state"] == "waiting"
    assert report(kit, host).status_code == 409, "a lapsed lease is never revived"
    second = claim(kit, SECOND, token)["host_id"]
    assert report(kit, second, node_id=SECOND, token=token).status_code == 200
    now = view(kit, dep)
    assert (now["state"], now["machines_used"], now["billable_seconds"]) == ("ready", 2, 300)
    assert [row["units"] for row in charged(kit)] == [300]
    earned = kit.sql("SELECT provider_account_id FROM ledger_entries WHERE entry_type = 'provider_earning'")
    assert earned == [{"provider_account_id": "prv_one"}]


def test_reading_the_balance_closes_a_machine_that_vanished(kit):
    _dep, host = running(kit)
    serve(kit, host, 120)
    kit.clock.forward(3600)
    assert kit.client.get("/v1/billing/statement", headers=kit.user).json()["totals"] == {"deployment": 120 * 460_000 // 3600}


def test_a_crashed_agent_that_comes_back_can_take_it_again(kit):
    dep, host = running(kit)
    serve(kit, host, 60)
    again = claim(kit)
    assert again["host_id"] != host and view(kit, dep)["machines_used"] == 2
    assert [row["units"] for row in charged(kit)] == [60]


def test_the_time_limit_covers_all_machines_together(kit):
    token = kit.machine(SECOND, "prv_two")
    ready_machine(kit, SECOND)
    dep, host = running(kit, max_minutes=10)
    serve(kit, host, 420)
    assert ended(kit, host, "provider_stopped").status_code == 204
    second = claim(kit, SECOND, token)["host_id"]
    report(kit, second, node_id=SECOND, token=token)
    last = None
    for _ in range(8):
        kit.clock.forward(30)
        last = report(kit, second, node_id=SECOND, token=token).json()
    assert (last["end"], last["reason"]) == (True, "time_limit")
    ended(kit, second, "stopped", SECOND, token)
    final = view(kit, dep)
    assert (final["state"], final["end_reason"], final["billable_seconds"]) == ("ended", "time_limit", 600)
    assert sum(row["units"] for row in charged(kit)) == 600


def test_a_machine_that_failed_is_not_asked_again(kit):
    dep = order(kit).json()["deployment_id"]
    assert ended(kit, claim(kit)["host_id"], "does_not_fit").status_code == 204
    assert claim(kit) is None
    assert view(kit, dep)["state"] == "waiting"
    kit.clock.forward(601)
    assert (view(kit, dep)["state"], view(kit, dep)["end_reason"]) == ("ended", "no_machine")
    assert charged(kit) == []


def test_changed_weights_end_the_whole_deployment(kit):
    token = kit.machine(SECOND, "prv_two")
    ready_machine(kit, SECOND)
    dep = order(kit).json()["deployment_id"]
    ended(kit, claim(kit)["host_id"], "model_changed")
    assert (view(kit, dep)["state"], view(kit, dep)["end_reason"]) == ("ended", "model_changed")
    assert claim(kit, SECOND, token) is None


def test_a_download_that_never_finishes_is_given_up(kit):
    dep = order(kit).json()["deployment_id"]
    host = claim(kit)["host_id"]
    for _ in range(119):
        kit.clock.forward(60)
        assert report(kit, host, "downloading", 5).status_code == 200
    kit.clock.forward(60)
    assert report(kit, host, "downloading", 5).status_code == 409
    assert claim(kit) is None
    assert kit.sql("SELECT end_reason FROM deployment_hosts") == [{"end_reason": "too_slow"}]
    assert view(kit, dep)["billable_seconds"] == 0


def test_a_big_model_does_not_block_a_small_one(kit):
    add_model(kit, "huge:70b", size_bytes=400 * GB, min_vram_mb=80_000)
    order(kit, model="huge:70b")
    small = order(kit).json()["deployment_id"]
    assert claim(kit)["deployment_id"] == small


# ------------------------------------------------------------------ limits, money and owners


def test_two_clicks_make_one_deployment(kit):
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(lambda _: order(kit).status_code, range(4)))
    assert codes == [201, 409, 409, 409]


def test_running_models_hold_back_the_credit_they_can_still_cost(kit, monkeypatch):
    monkeypatch.setenv("BILLING_ENFORCED", "true")
    add_model(kit, "second:7b")
    assert order(kit).status_code == 402
    with db.connect() as conn, conn.cursor() as cur:
        ledger.grant(cur, "usr_player", 700_000, "g1", "test")
    dep = order(kit).json()["deployment_id"]
    assert order(kit, model="second:7b").status_code == 402
    host = claim(kit)["host_id"]
    report(kit, host)
    serve(kit, host, 60)
    kit.client.delete(f"/v1/deployments/{dep}", headers=kit.user)
    ended(kit, host, "stopped")
    assert order(kit, model="second:7b").status_code == 201


def test_a_deployment_belongs_to_its_customer(kit):
    dep, _host = running(kit)
    other = kit.customer("other@example.test")
    for method in ("get", "delete"):
        assert getattr(kit.client, method)(f"/v1/deployments/{dep}", headers=other).status_code == 404
    assert kit.client.get("/v1/deployments", headers=other).json() == []
    assert order(kit, other).status_code == 403
    assert view(kit, dep)["state"] == "ready"


def test_another_machine_cannot_speak_for_the_one_that_holds_it(kit):
    token = kit.machine(SECOND, "prv_two")
    dep, host = running(kit)
    assert report(kit, host, node_id=SECOND, token=token).status_code == 409
    assert ended(kit, host, "stopped", SECOND, token).status_code == 409
    assert view(kit, dep)["state"] == "ready"


def test_only_an_operator_edits_the_catalogue_and_running_ones_keep_their_digest(kit):
    assert kit.client.put("/v1/operator/models", headers=kit.user, json={}).status_code in (403, 422)
    body = {"model": MODEL, "digest": "b" * 64, "kind": "chat", "size_bytes": 1, "min_vram_mb": 0, "licence": "MIT",
            "evidence": "a reviewed file", "available": False}
    assert kit.client.put("/v1/operator/models", headers=kit.user, json=body).status_code == 403
    order(kit)
    assert kit.client.put("/v1/operator/models", headers=kit.boss, json=body).status_code == 200
    assert claim(kit)["digest"] == DIGEST
    assert order(kit, kit.boss).status_code in (403, 404)


def test_quitting_the_app_hands_the_deployment_back(kit):
    dep, host = running(kit)
    serve(kit, host, 60)
    assert kit.client.post(f"/providers/leases/deployment/{host}/release", params={"node_id": NODE_ID}, headers=kit.token).status_code == 204
    assert view(kit, dep)["state"] == "waiting" and [row["units"] for row in charged(kit)] == [60]


def test_a_lease_report_must_fit_the_kind_of_work(kit):
    _dep, host = running(kit)
    for body in (None, {"connected": True}):
        reply = kit.client.post(f"/providers/leases/deployment/{host}/renew", params={"node_id": NODE_ID}, json=body, headers=kit.token)
        assert reply.status_code == 422
    reply = kit.client.post("/providers/leases/render/abcd/renew", params={"node_id": NODE_ID}, json={"phase": "ready", "percent": 1}, headers=kit.token)
    assert reply.status_code == 422
