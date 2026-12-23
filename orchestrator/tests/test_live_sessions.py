"""Live sessions against a real Postgres, mostly by making them fail."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from orchestrator import ledger, sessions
from orchestrator.tests.session_kit import NODE_ID, Kit

HOURLY = 460_000


@pytest.fixture
def kit(client, monkeypatch):
    sessions.create_limit.reset()
    return Kit(client, monkeypatch)


def test_a_session_runs_and_bills_only_the_time_both_ends_were_connected(kit):
    sid = kit.create().json()["session_id"]
    assert kit.view(sid)["state"] == "queued"
    assert kit.claim()["session"]["session_id"] == sid
    kit.clock.forward(20)  # launching and connecting is not billed
    kit.renew(sid)
    assert kit.view(sid)["state"] == "connecting"
    assert kit.ping(sid)["state"] == "live"
    kit.play(sid, 60)
    assert kit.view(sid)["billable_seconds"] == 60
    assert kit.view(sid)["host_stats"]["path"] == "relay"
    ending = kit.client.delete(f"/v1/sessions/{sid}", headers=kit.user).json()
    assert (ending["state"], ending["end_reason"]) == ("ending", "player_ended")
    assert kit.renew(sid).json()["end"] is True
    kit.clock.forward(5)
    assert kit.ended(sid).status_code == 204
    final = kit.view(sid)
    assert (final["state"], final["end_reason"], final["billable_seconds"]) == ("ended", "player_ended", 60)
    charge = 60 * HOURLY // 3600
    assert kit.charges(sid) == {
        "customer_charge": charge, "provider_earning": charge - charge * 2000 // 10_000,
        "platform_fee": charge * 2000 // 10_000,
    }


def test_a_host_that_loses_power_is_not_paid_past_its_last_sign_of_life(kit):
    sid = kit.live()
    kit.play(sid, 30)
    kit.clock.forward(600)
    view = kit.view(sid)
    assert (view["state"], view["end_reason"], view["billable_seconds"]) == ("ended", "host_lost", 30)
    # The machine wakes up and tries to carry on as if nothing happened.
    assert kit.renew(sid).status_code == 409
    assert kit.view(sid)["billable_seconds"] == 30


def test_a_lost_session_is_settled_by_reading_the_balance(kit):
    sid = kit.live()
    kit.play(sid, 30)
    kit.clock.forward(600)
    assert kit.charges(sid) == {}
    statement = kit.client.get("/v1/billing/statement", headers=kit.user).json()
    assert statement["balance_micros"] == -(30 * HOURLY // 3600)
    assert kit.client.get("/v1/billing/statement", headers=kit.user).json()["balance_micros"] == statement["balance_micros"]


def test_a_host_cannot_bill_a_player_who_left(kit):
    sid = kit.live()
    kit.play(sid, 10)
    for _ in range(12):  # the host keeps claiming to be connected for a minute
        kit.clock.forward(5)
        reply = kit.renew(sid).json()
    assert reply["end"] is True and reply["reason"] == "player_left"
    kit.ended(sid)
    assert kit.view(sid)["billable_seconds"] == 10


def test_a_host_cannot_start_the_clock_alone(kit):
    sid = kit.create().json()["session_id"]
    kit.claim()
    for _ in range(10):
        kit.clock.forward(5)
        kit.renew(sid, connected=True)
    view = kit.view(sid)
    assert view["live_at"] is None and view["billable_seconds"] == 0


def test_two_ends_that_were_never_connected_together_do_not_go_live(kit):
    sid = kit.create().json()["session_id"]
    kit.claim()
    kit.renew(sid, connected=True)
    for _ in range(8):
        kit.clock.forward(5)
        kit.renew(sid, connected=False)
    assert kit.ping(sid)["live_at"] is None


def test_the_time_limit_ends_the_session_and_caps_the_bill(kit):
    sid = kit.live(max_minutes=1)
    kit.play(sid, 60)
    for _ in range(6):
        kit.clock.forward(5)
        reply = kit.renew(sid).json()
        kit.ping(sid)
    assert reply == {**reply, "end": True, "reason": "time_limit"}
    assert kit.view(sid)["billable_seconds"] == 60


def test_a_connection_that_never_forms_ends_without_a_charge(kit):
    sid = kit.create().json()["session_id"]
    kit.claim()
    for _ in range(19):
        kit.clock.forward(5)
        reply = kit.renew(sid, connected=False).json()
    assert reply["reason"] == "could_not_connect"
    kit.ended(sid)
    assert kit.view(sid)["state"] == "ended" and kit.charges(sid) == {}


def test_an_unclaimed_session_gives_up_and_is_not_handed_out_late(kit):
    sid = kit.create().json()["session_id"]
    for _ in range(13):
        kit.clock.forward(10)
        kit.ping(sid, connected=False)
    assert kit.view(sid)["end_reason"] == "no_host_available"
    assert kit.claim()["session"] is None


def test_a_player_who_closed_the_page_while_queued_does_not_take_a_machine(kit):
    kit.create()
    kit.clock.forward(40)
    assert kit.claim()["session"] is None


def test_a_machine_gets_nothing_new_until_the_last_session_is_cleaned(kit):
    sid = kit.live()
    kit.clock.forward(600)
    assert kit.create().status_code == 201
    assert kit.claim() == {**kit.claim(), "session": None, "cleanup": [sid]}
    assert kit.ended(sid, reason="recovered").status_code == 204
    assert kit.ended(sid, reason="recovered").status_code == 204
    kit.create()
    assert kit.view(sid)["end_reason"] == "host_lost"


def test_a_machine_that_cannot_clean_up_is_taken_out_of_service(kit):
    sid = kit.live()
    kit.ended(sid, cleaned=False)
    node = kit.sql("SELECT session_eligible FROM provider_nodes")[0]
    events = [e["event_type"] for e in kit.sql("SELECT event_type FROM provider_node_events")]
    assert node["session_eligible"] is False and events == ["sessions_quarantined"]
    kit.ended(sid, cleaned=True)
    kit.create()
    assert kit.claim()["session"] is None  # clean again, still needs an operator


def test_the_database_itself_refuses_two_open_sessions_on_one_machine(kit):
    import psycopg

    kit.live()
    with pytest.raises(psycopg.errors.UniqueViolation):
        kit.sql(
            """INSERT INTO live_sessions (session_id, user_id, title_id, ice_policy, max_minutes,
               price_micros_per_hour, queue_expires_at, node_id)
               VALUES ('ses_x', 'usr_player', 'stream-test', 'relay', 5, 0, now(), %s)""", NODE_ID,
        )


def test_two_machines_asking_at_once_get_one_session_between_them(kit):
    other = kit.machine("session-node-0002", "prv_two")
    sid = kit.create().json()["session_id"]
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda a: kit.claim(*a), [(NODE_ID, kit.token), ("session-node-0002", other)]))
    assert [r["session"]["session_id"] for r in replies if r["session"]] == [sid]


def test_two_clicks_open_one_session(kit):
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: kit.create(), range(2)))
    assert codes == [201, 409]


def test_gates_fail_closed(kit):
    outsider = kit.customer("outsider@example.test", enabled=False)
    assert kit.create(user=outsider).status_code == 403
    kit.sql("UPDATE provider_nodes SET session_eligible = FALSE")
    kit.create()
    assert kit.claim()["session"] is None
    kit.sql("UPDATE provider_nodes SET session_eligible = TRUE")
    kit.sql("UPDATE users SET sessions_enabled = FALSE")  # revoked while queued
    assert kit.claim()["session"] is None


def test_a_busy_gpu_is_not_offered_a_session_and_a_session_blocks_other_work(kit):
    sid = kit.live()
    kit.sql("UPDATE provider_nodes SET inference_eligible = TRUE, ollama_reachable = TRUE, local_models = '{m}'")
    reply = kit.client.post("/providers/work/claim", params={"node_id": NODE_ID}, headers=kit.token)
    assert reply.json()["job"] is None
    kit.ended(sid)
    kit.sql("INSERT INTO marketplace_api_keys (key_id, name, key_prefix, key_hash, user_id) VALUES ('k','n','p','h','usr_player')")
    kit.sql("INSERT INTO inference_requests (request_id, api_key_id, node_id, model, status) VALUES ('r','k',%s,'m','running')", NODE_ID)
    kit.sql("INSERT INTO inference_jobs (job_id, request_id, node_id, model, payload, status, lease_expires_at) VALUES ('job_1','r',%s,'m','{}','claimed', now() + interval '1 hour')", NODE_ID)
    kit.create()
    assert kit.claim()["session"] is None


def test_sessions_are_private_to_their_customer_and_machine(kit):
    sid = kit.live()
    stranger, other = kit.customer("other@example.test"), kit.machine("session-node-0002", "prv_two")
    for call in (
        lambda: kit.client.get(f"/v1/sessions/{sid}", headers=stranger),
        lambda: kit.client.delete(f"/v1/sessions/{sid}", headers=stranger),
        lambda: kit.client.get(f"/v1/sessions/{sid}/signals", headers=stranger),
        lambda: kit.client.post(f"/v1/sessions/{sid}/signals", json={"kind": "answer", "sdp": "v=0"}, headers=stranger),
    ):
        assert call().status_code == 404
    assert kit.renew(sid, node_id="session-node-0002", token=other).status_code == 409
    assert kit.renew(sid, token=other).status_code == 401  # another machine's credential
    assert kit.view(sid)["state"] == "live"


def test_signals_reach_the_other_end_once_in_order_without_addresses(kit, monkeypatch):
    monkeypatch.setenv("SESSION_ICE_POLICY", "relay")
    monkeypatch.setenv("TURN_URLS", "turn:relay.test:3478")
    monkeypatch.setenv("TURN_STATIC_SECRET", "s3cret")
    sid = kit.create().json()["session_id"]
    offer = kit.claim()["session"]
    assert offer["ice_policy"] == "relay" and offer["ice_servers"][0]["username"].endswith("-host")
    path, params = f"/providers/sessions/{sid}/signals", {"node_id": NODE_ID}

    def send(**body):
        return kit.client.post(path, params=params, json=body, headers=kit.token).status_code

    assert send(kind="offer", sdp="v=0\r\nc=IN IP4 203.0.113.9\r\n") == 202
    assert send(kind="candidate", candidate="candidate:1 1 UDP 1 203.0.113.9 5 typ host") == 202
    assert send(kind="candidate", candidate="candidate:3 1 UDP 1 198.51.100.7 6 typ relay raddr 203.0.113.9 rport 5") == 202
    assert send(kind="answer", sdp="v=0") == 422
    inbox = kit.client.get(f"/v1/sessions/{sid}/signals", headers=kit.user).json()
    assert [s["kind"] for s in inbox["signals"]] == ["offer", "candidate"]
    assert "203.0.113.9" not in str(inbox) and "s3cret" not in str(kit.view(sid))
    again = kit.client.get(f"/v1/sessions/{sid}/signals", params={"after": inbox["cursor"]}, headers=kit.user).json()
    assert again["signals"] == []


def test_a_title_needs_a_current_approval(kit):
    operator = kit.customer("boss@example.test", operator=True)
    post = lambda url, body: kit.client.post(url, json=body, headers=operator)  # noqa: E731
    assert post("/v1/operator/session-titles", {"title_id": "kart", "kind": "game", "name": "Kart", "publisher": "P"}).status_code == 201
    names = lambda who: [t["title_id"] for t in kit.client.get("/v1/session-titles", headers=who).json()]  # noqa: E731
    approvals = "/v1/operator/session-titles/kart/approvals"
    decision = {"rights_basis": "open_licence", "commercial_status": "approved", "evidence": "https://example.test/licence"}
    assert names(kit.user) == ["stream-test"]
    assert post(approvals, {**decision, "rights_basis": "internal_demo_only"}).status_code == 422
    assert kit.client.post(approvals, json=decision, headers=kit.user).status_code == 403
    post(approvals, {**decision, "rights_basis": "internal_demo_only", "commercial_status": "conditional"})
    assert names(kit.user) == ["stream-test"] and "kart" in names(operator)
    post(approvals, decision)
    assert "kart" in names(kit.user)
    post(approvals, {**decision, "expires_at": "2020-01-01T00:00:00Z"})
    assert "kart" not in names(kit.user) and kit.create(title_id="kart").status_code == 404


def test_no_credit_no_session_when_billing_is_enforced(kit, monkeypatch):
    monkeypatch.setenv("BILLING_ENFORCED", "true")
    assert kit.create(max_minutes=30).status_code == 402
    from orchestrator import db

    with db.connect() as conn, conn.cursor() as cur:
        assert ledger.grant(cur, "usr_player", 230_000, "pilot-1", "pilot")
        assert not ledger.grant(cur, "usr_player", 230_000, "pilot-1", "pilot")
    assert kit.create(max_minutes=31).status_code == 402
    assert kit.create(max_minutes=30).status_code == 201
