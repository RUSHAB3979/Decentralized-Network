"""Price quotes, and videos made from finished renders."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from orchestrator import db, ledger, main, quotes, sessions
from orchestrator.tests.session_kit import NODE_ID, Kit


class Bucket:
    head = staticmethod(lambda _key: 5000)
    head_prefix = staticmethod(lambda _key, _n: b"\x00\x00\x00\x20ftypisom")

    def __getattr__(self, name):
        return lambda key, *_a, **_k: f"https://storage.test/{name}/{key}"


@pytest.fixture
def kit(client, monkeypatch):
    for limiter in (sessions.create_limit, quotes.create_limit):
        limiter.reset()
    monkeypatch.setattr(main, "_render_storage", Bucket)
    made = Kit(client, monkeypatch)
    made.sql("UPDATE users SET render_enabled = TRUE")
    return made


def ask(kit, user=None, **body):
    return kit.client.post("/v1/quotes", json={"frame_count": 10, **body}, headers=user or kit.user)


def submit(kit, frames=10, user=None, **body):
    return kit.client.post("/v1/render/jobs", headers=user or kit.user, json={
        "blender_version": "4.3", "engine": "cycles", "frame_start": 1, "frame_end": frames, "output_format": "png", "source_bytes": 5000, **body,
    })


def limit(kit, job_id):
    return float(kit.sql("SELECT spending_limit_usd FROM render_jobs WHERE job_id = %s", job_id)[0]["spending_limit_usd"])


def finish(kit, job_id, seconds):
    """Finish every frame as if a machine held each one a little longer than it reports."""
    for frame in kit.sql("SELECT frame_id FROM render_frames WHERE job_id = %s ORDER BY frame_number", job_id):
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute(
                """UPDATE render_frames SET status = 'completed', node_id = %s, provider_account_id = 'prv_one',
                   output_object_key = 'renders/' || job_id || '/' || frame_number, output_bytes = 1000,
                   claimed_at = now() - interval '1 hour' WHERE frame_id = %s RETURNING *""",
                (NODE_ID, frame["frame_id"]),
            )
            main._settle_frame(cur, cur.fetchone(), seconds, main._now())


def rendered(kit, frames=3, seconds=10, **body):
    made = submit(kit, frames, **body)
    assert made.status_code == 202, made.text
    job = made.json()["job_id"]
    assert kit.client.post(f"/v1/render/jobs/{job}/uploaded", headers=kit.user).status_code == 200
    finish(kit, job, seconds)
    return job


def test_a_quote_has_an_estimate_a_higher_maximum_in_cents_and_an_end(kit):
    quote = ask(kit, frame_count=100, seconds_per_frame=30).json()
    assert quote["estimate_micros"] == 3_000_000 * 400_000 // 3_600_000 == 333_333
    assert quote["max_micros"] == 500_000 and quote["basis"] == "customer"
    tiny = ask(kit, frame_count=1, seconds_per_frame=0.001).json()
    assert tiny["max_micros"] == 10_000


@pytest.mark.parametrize("body", [
    {}, {"seconds_per_frame": 1, "sample_job_id": "abcd"}, {"seconds_per_frame": 0},
    {"seconds_per_frame": 1, "frame_count": 0}, {"seconds_per_frame": 1, "frame_count": 2001},
])
def test_a_quote_needs_exactly_one_sensible_basis(kit, body):
    assert ask(kit, **body).status_code == 422


def test_a_price_change_does_not_reach_a_quoted_job(kit):
    quote = ask(kit, frame_count=2, seconds_per_frame=10).json()["quote_id"]
    kit.sql("INSERT INTO prices (work_kind, unit, amount_micros, per_units) VALUES ('render','gpu_ms',4000000,3600000)")
    quoted, plain = rendered(kit, 2, quote_id=quote), rendered(kit, 2)
    paid = {row["job_id"]: row["n"] for row in kit.sql(
        """SELECT f.job_id, SUM(l.amount_micros)::bigint AS n FROM ledger_entries l JOIN render_frames f ON f.frame_id = l.work_id
           WHERE l.entry_type = 'customer_charge' GROUP BY f.job_id""")}
    assert paid[quoted] == 2 * (10_000 * 400_000 // 3_600_000)
    assert paid[plain] == 2 * (10_000 * 4_000_000 // 3_600_000)


def test_the_quote_is_a_hard_maximum(kit):
    quote = ask(kit, frame_count=3, seconds_per_frame=60).json()
    job = rendered(kit, 3, seconds=3000, quote_id=quote["quote_id"], spending_limit_usd=50)
    assert limit(kit, job) == quote["max_micros"] / 1_000_000
    total = kit.sql("SELECT SUM(amount_micros)::bigint AS n FROM ledger_entries WHERE entry_type = 'customer_charge'")[0]["n"]
    assert quote["max_micros"] - 10 <= total <= quote["max_micros"]


def test_a_lower_limit_of_your_own_wins(kit):
    quote = ask(kit, seconds_per_frame=600).json()["quote_id"]
    assert limit(kit, submit(kit, quote_id=quote, spending_limit_usd=0.05).json()["job_id"]) == 0.05


def test_a_quote_works_once_even_for_two_requests_together(kit):
    quote = ask(kit, seconds_per_frame=1).json()["quote_id"]
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(lambda _: submit(kit, quote_id=quote).status_code, range(4)))
    assert codes == [202, 409, 409, 409]
    assert len(kit.sql("SELECT 1 FROM render_jobs")) == 1


def test_a_quote_is_refused_when_late_the_wrong_size_or_somebody_elses(kit):
    quote = ask(kit, seconds_per_frame=1).json()["quote_id"]
    other = kit.customer("other@example.test")
    kit.sql("UPDATE users SET render_enabled = TRUE")
    assert submit(kit, user=other, quote_id=quote).status_code == 404
    assert submit(kit, frames=11, quote_id=quote).status_code == 409
    kit.clock.forward(24 * 3600 + 1)
    kit.sql("UPDATE render_quotes SET expires_at = now() - interval '1 second'")
    assert "expired" in submit(kit, quote_id=quote).json()["detail"]
    assert kit.sql("SELECT 1 FROM render_jobs") == []


def test_a_finished_job_can_be_the_measurement(kit):
    job = rendered(kit, 3, seconds=20)
    quote = ask(kit, sample_job_id=job).json()
    assert (quote["ms_per_frame"], quote["basis"]) == (20_000, "sample")
    other = kit.customer("other@example.test")
    assert ask(kit, user=other, sample_job_id=job).status_code == 404


def test_a_job_cut_short_or_unfinished_is_not_a_measurement(kit):
    unfinished = submit(kit).json()["job_id"]
    assert "no finished frame" in ask(kit, sample_job_id=unfinished).json()["detail"]
    job = rendered(kit, 3)
    kit.sql("UPDATE render_jobs SET error_code = 'spending_limit_reached' WHERE job_id = %s", job)
    assert ask(kit, sample_job_id=job).status_code == 409


def test_the_maximum_must_be_covered_by_credit(kit, monkeypatch):
    monkeypatch.setenv("BILLING_ENFORCED", "true")
    quote = ask(kit, frame_count=100, seconds_per_frame=30).json()["quote_id"]
    assert submit(kit, 100, quote_id=quote).status_code == 402
    with db.connect() as conn, conn.cursor() as cur:
        ledger.grant(cur, "usr_player", 500_000, "g1", "test")
    assert submit(kit, 100, quote_id=quote).status_code == 202


# ------------------------------------------------------------------ videos


def video(kit, job, fps=24, user=None, **body):
    return kit.client.post(f"/v1/render/jobs/{job}/video", json={"fps": fps, **body}, headers=user or kit.user)


def test_a_finished_render_becomes_a_video_with_every_frame_in_order(kit):
    job = rendered(kit, 12)
    made = video(kit, job)
    assert made.status_code == 202, made.text
    assert (made.json()["status"], made.json()["frames_job_id"], made.json()["preset"]) == ("queued", job, "join-24")
    kit.sql("UPDATE provider_nodes SET render_eligible = TRUE, last_heartbeat_at = now()")

    def claim(**extra):
        return kit.client.post("/providers/render/claim", params={"node_id": NODE_ID, **extra}, headers=kit.token).json()["frame"]

    assert claim() is None
    frame = claim(media=True)
    assert frame["frame_urls"] == [f"https://storage.test/presign_get/renders/{job}/{n}" for n in range(1, 13)]
    done = kit.client.post(
        f"/providers/render/frames/{frame['frame_id']}/result", params={"node_id": NODE_ID}, headers=kit.token,
        json={"status": "completed", "output_bytes": 1, "render_seconds": 0},
    )
    assert done.json()["status"] == "completed"
    assert kit.client.get(f"/v1/render/jobs/{made.json()['job_id']}", headers=kit.user).json()["status"] == "completed"


def test_asking_twice_makes_one_video_and_a_failed_one_can_be_retried(kit):
    job = rendered(kit)
    with ThreadPoolExecutor(3) as pool:
        ids = {reply.json()["job_id"] for reply in pool.map(lambda _: video(kit, job), range(3))}
    assert len(ids) == 1
    assert video(kit, job, 30).json()["job_id"] not in ids
    kit.sql("UPDATE render_frames SET status = 'failed' WHERE job_id = %s", ids.copy().pop())
    assert video(kit, job).json()["job_id"] not in ids


def test_no_video_from_a_render_with_a_missing_frame(kit):
    job = rendered(kit)
    kit.sql("UPDATE render_frames SET status = 'failed' WHERE job_id = %s AND frame_number = 2", job)
    assert video(kit, job).status_code == 409


def test_only_your_own_png_render_can_become_a_video(kit):
    job = rendered(kit)
    made = video(kit, job).json()["job_id"]
    finish(kit, made, 1)
    assert video(kit, made).status_code == 409
    assert ask(kit, sample_job_id=made).status_code == 409
    assert video(kit, rendered(kit, output_format="exr")).status_code == 409
    other = kit.customer("other@example.test")
    kit.sql("UPDATE users SET render_enabled = TRUE")
    assert video(kit, job, user=other).status_code == 404
    assert video(kit, job, 23).status_code == 422


def test_frames_too_big_together_are_refused(kit):
    job = rendered(kit)
    kit.sql("UPDATE render_frames SET output_bytes = %s WHERE job_id = %s", 1024**3, job)
    assert video(kit, job).status_code == 413
