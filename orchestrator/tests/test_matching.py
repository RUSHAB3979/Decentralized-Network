"""A render only reaches a machine whose GPU is big enough and really works."""

from __future__ import annotations

import pytest

from orchestrator import main, matching, quotes, sessions
from orchestrator.tests.session_kit import NODE_ID, Kit
from orchestrator.tests.test_quotes import Bucket, submit


@pytest.fixture
def kit(client, monkeypatch):
    for limiter in (sessions.create_limit, quotes.create_limit):
        limiter.reset()
    monkeypatch.setattr(main, "_render_storage", Bucket)
    made = Kit(client, monkeypatch)
    made.sql("UPDATE users SET render_enabled = TRUE")
    return made


def machine(kit, vram=12_282, device="OPTIX", version="4.3.2"):
    kit.sql("""UPDATE provider_nodes SET render_eligible = TRUE, last_heartbeat_at = now(), blender_version = %s,
               vram_total_mb = %s, render_device = %s""", version, vram, device)


def queue(kit, **body):
    job = submit(kit, 2, **body).json()["job_id"]
    assert kit.client.post(f"/v1/render/jobs/{job}/uploaded", headers=kit.user).status_code == 200
    return job


def claim(kit):
    return kit.client.post("/providers/render/claim", params={"node_id": NODE_ID}, headers=kit.token).json()["frame"]


def view(kit, job):
    return kit.client.get(f"/v1/render/jobs/{job}", headers=kit.user).json()


@pytest.mark.parametrize(("vram", "device", "wanted", "gets_it"), [
    (12_282, "OPTIX", 12_000, True),   # RTX 4070: a "12 GB" card reports less than 12 * 1024
    (24_564, "CUDA", 24_000, True),    # RTX 4090
    (8_188, "OPTIX", 12_000, False),
    (24_564, "CPU", 8_000, False),     # A big card that Blender cannot use
    (24_564, None, 8_000, False),      # An agent too old to say
    (None, "HIP", 8_000, False),       # A size nobody measured
    (None, "CPU", 0, True),
    (None, None, 0, True),
])
def test_the_offer_and_the_count_agree(kit, vram, device, wanted, gets_it):
    machine(kit, vram, device)
    job = queue(kit, min_vram_mb=wanted)
    assert view(kit, job)["machines_online"] == int(gets_it)
    sizes = kit.client.get("/v1/render/machines", params={"blender_version": "4.3"}, headers=kit.user).json()["sizes"]
    assert {row["min_vram_mb"]: row["online"] for row in sizes}[wanted] == int(gets_it)
    assert (claim(kit) is not None) is gets_it


def test_a_job_too_big_for_this_machine_does_not_block_the_one_behind_it(kit):
    machine(kit, 8_188)
    queue(kit, min_vram_mb=24_000)
    small = queue(kit, min_vram_mb=8_000)
    assert claim(kit)["job_id"] == small


@pytest.mark.parametrize("change", [
    "last_heartbeat_at = now() - interval '1 hour'", "render_eligible = FALSE", "accepts_work = FALSE", "blender_version = '4.2.1'",
])
def test_only_machines_that_could_really_take_it_are_counted(kit, change):
    machine(kit)
    job = queue(kit)
    assert view(kit, job)["machines_online"] == 1
    kit.sql(f"UPDATE provider_nodes SET {change}")
    assert view(kit, job)["machines_online"] == 0
    assert claim(kit) is None


def test_the_heartbeat_stores_the_device_and_refuses_an_unknown_one(kit):
    def beat(device):
        return kit.client.post("/providers/heartbeat", headers=kit.token, json={
            "node_id": NODE_ID, "status": "idle", "accepts_work": True,
            "metrics": {"ollama_reachable": False, "blender_version": "4.3.2", "render_device": device},
        })

    assert beat("OPTIX").status_code == 200, beat("OPTIX").text
    assert kit.sql("SELECT render_device FROM provider_nodes")[0]["render_device"] == "OPTIX"
    assert beat("TOASTER").status_code == 422


def test_the_count_needs_a_login(kit):
    assert kit.client.get("/v1/render/machines", params={"blender_version": "4.3"}).status_code == 401


def test_every_gpu_device_an_agent_can_report_counts_as_one():
    from agent.runtime import blender
    assert set(blender.GPU_DEVICES) == matching.GPU_DEVICES
