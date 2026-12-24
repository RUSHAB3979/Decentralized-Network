"""Projects: stored files, jobs made from them, and deletion that really deletes."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from orchestrator import db, deps, ledger, limits, main, projects, quotes, sessions, storage
from orchestrator.tests.session_kit import NODE_ID, Kit

GB = 1024**3


class Bucket:
    """Storage that keeps objects, and can be told to fail."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.sizes: dict[str, int] = {}
        self.refuses: set[str] = set()

    def put(self, key, data=b"BLENDER-v430 and more", size=None):
        self.objects[key] = data
        self.sizes[key] = len(data) if size is None else size

    def head(self, key):
        return self.sizes.get(key)

    def head_prefix(self, key, length):
        return self.objects.get(key, b"")[:length]

    def delete(self, key):
        if key in self.refuses:
            raise storage.StorageError("bucket returned 500 for DELETE")
        self.objects.pop(key, None)
        self.sizes.pop(key, None)

    def presign_get(self, key, *_a, **_k):
        return f"https://storage.test/get/{key}"

    def presign_put(self, key, *_a, **_k):
        return f"https://storage.test/put/{key}"


@pytest.fixture
def bucket():
    return Bucket()


@pytest.fixture
def kit(client, monkeypatch, bucket):
    for limiter in (sessions.create_limit, quotes.create_limit, projects.create_limit):
        limiter.reset()
    monkeypatch.setattr(main, "_render_storage", lambda: bucket)
    monkeypatch.setattr(deps, "render_storage", lambda: bucket)
    made = Kit(client, monkeypatch)
    made.sql("UPDATE users SET render_enabled = TRUE")
    made.sql("""UPDATE provider_nodes SET render_eligible = TRUE, last_heartbeat_at = now(), blender_version = '4.3.2',
                vram_total_mb = 24564, render_device = 'OPTIX'""")
    return made


def call(kit, method, path, body=None, user=None):
    extra = {} if body is None else {"json": body}
    return getattr(kit.client, method)(path, headers=user or kit.user, **extra)


def new_project(kit, name="Short film", user=None):
    made = call(kit, "post", "/v1/projects", {"name": name}, user)
    assert made.status_code == 201, made.text
    return made.json()["project_id"]


def reserve(kit, project, name="scene.blend", kind="blend", size=21, user=None):
    return call(kit, "post", f"/v1/projects/{project}/files", {"name": name, "kind": kind, "size_bytes": size}, user)


def add_file(kit, bucket, project, kind="blend", data=b"BLENDER-v430 and more"):
    made = reserve(kit, project, kind=kind, size=len(data))
    assert made.status_code == 201, made.text
    file_id = made.json()["file"]["file_id"]
    bucket.put(made.json()["upload_url"].split("/put/")[1], data)
    done = call(kit, "post", f"/v1/project-files/{file_id}/uploaded")
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "ready"
    return file_id


def render(kit, file_id, frames=3, request_id="request-number-0001", user=None, **body):
    return call(kit, "post", f"/v1/project-files/{file_id}/render", {
        "blender_version": "4.3", "engine": "cycles", "frame_start": 1, "frame_end": frames, "output_format": "png",
        "request_id": request_id, **body,
    }, user)


def claim(kit, **extra):
    return kit.client.post("/providers/render/claim", params={"node_id": NODE_ID, **extra}, headers=kit.token).json()["frame"]


def do_frame(kit, bucket, seconds=0, **extra):
    """One machine takes a frame, stores a picture and reports it."""
    frame = claim(kit, **extra)
    if frame:
        head = b"\x00\x00\x00\x20ftypisom" if extra.get("media") else b"\x89PNG\r\n\x1a\n"
        bucket.put(frame["output_url"].split("/put/")[1], head + b"x" * 100)
        done = kit.client.post(
            f"/providers/render/frames/{frame['frame_id']}/result", params={"node_id": NODE_ID}, headers=kit.token,
            json={"status": "completed", "output_bytes": 1, "render_seconds": seconds},
        )
        assert done.json()["status"] == "completed", done.text
    return frame


def detail(kit, project):
    return call(kit, "get", f"/v1/projects/{project}").json()


# ------------------------------------------------------------------ files and jobs


def test_one_upload_can_be_rendered_many_times(kit, bucket):
    project = new_project(kit)
    file_id = add_file(kit, bucket, project)
    test, full = render(kit, file_id, 1).json(), render(kit, file_id, 3, "request-number-0002").json()
    assert (test["status"], full["status"], full["frame_count"]) == ("queued", "queued", 3)
    assert (full["project_id"], full["source_name"]) == (project, "scene.blend")
    sources = {do_frame(kit, bucket)["source_url"] for _ in range(4)}
    assert sources == {f"https://storage.test/get/projects/{project}/{file_id}"}
    listed = call(kit, "get", f"/v1/render/jobs?project_id={project}").json()["jobs"]
    assert {job["job_id"]: job["status"] for job in listed} == {test["job_id"]: "completed", full["job_id"]: "completed"}


def test_a_repeated_request_is_one_job_and_one_bill(kit, bucket):
    file_id = add_file(kit, bucket, new_project(kit))
    with ThreadPoolExecutor(4) as pool:
        replies = list(pool.map(lambda _: render(kit, file_id), range(4)))
    assert [reply.status_code for reply in replies] == [202] * 4
    assert len({reply.json()["job_id"] for reply in replies}) == 1
    assert kit.sql("SELECT COUNT(*) AS n FROM render_frames")[0]["n"] == 3
    # The same id with other settings is a mistake, not a repeat.
    assert render(kit, file_id, 4).status_code == 409


def test_a_video_file_is_converted_and_kinds_are_not_mixed(kit, bucket):
    project = new_project(kit)
    video = add_file(kit, bucket, project, "video", b"any video bytes")
    blend = add_file(kit, bucket, project)
    body = {"preset": "mp4-720p", "request_id": "request-number-0009"}
    assert render(kit, video).status_code == 409
    assert call(kit, "post", f"/v1/project-files/{blend}/convert", body).status_code == 409
    made = call(kit, "post", f"/v1/project-files/{video}/convert", body)
    assert (made.status_code, made.json()["preset"]) == (202, "mp4-720p")
    assert do_frame(kit, bucket, media=True)["job_id"] == made.json()["job_id"]


def test_a_file_is_measured_before_it_counts_as_uploaded(kit, bucket):
    project = new_project(kit)
    made = reserve(kit, project, size=100).json()
    file_id, key = made["file"]["file_id"], made["upload_url"].split("/put/")[1]
    confirm = f"/v1/project-files/{file_id}/uploaded"
    assert call(kit, "post", confirm).status_code == 409
    assert render(kit, file_id).status_code == 409
    bucket.put(key, b"BLENDER", size=99)
    assert call(kit, "post", confirm).status_code == 409
    bucket.put(key, b"\x89PNG", size=100)
    assert call(kit, "post", confirm).status_code == 422
    for start in (b"BLENDER", b"\x1f\x8b\x08", b"\x28\xb5\x2f\xfd"):
        assert start.startswith(projects.BLEND_MAGIC)
    bucket.put(key, b"BLENDER", size=100)
    assert call(kit, "post", confirm).json()["status"] == "ready"


def test_a_finished_file_can_never_be_uploaded_over(kit, bucket):
    file_id = add_file(kit, bucket, new_project(kit))
    assert call(kit, "post", f"/v1/project-files/{file_id}/upload-url").status_code == 409
    job = render(kit, file_id).json()["job_id"]
    assert call(kit, "post", f"/v1/render/jobs/{job}/upload-url").status_code == 409


def test_a_file_that_vanished_from_storage_starts_no_job(kit, bucket):
    file_id = add_file(kit, bucket, new_project(kit))
    bucket.sizes.clear()
    assert render(kit, file_id).status_code == 409
    assert kit.sql("SELECT 1 FROM render_jobs") == []


def test_quotes_and_credit_apply_to_stored_files_too(kit, bucket, monkeypatch):
    file_id = add_file(kit, bucket, new_project(kit))
    quote = call(kit, "post", "/v1/quotes", {"frame_count": 100, "seconds_per_frame": 30}).json()
    monkeypatch.setenv("BILLING_ENFORCED", "true")
    assert render(kit, file_id, 100, quote_id=quote["quote_id"]).status_code == 402
    with db.connect() as conn, conn.cursor() as cur:
        ledger.grant(cur, "usr_player", 500_000, "g1", "test")
    made = render(kit, file_id, 100, quote_id=quote["quote_id"])
    assert (made.status_code, made.json()["spending_limit_usd"]) == (202, 0.5)
    assert render(kit, file_id, 100, "request-number-0002", quote_id=quote["quote_id"]).status_code in (402, 409)
    assert len(kit.sql("SELECT 1 FROM render_jobs")) == 1


def test_the_numbers_on_a_project_are_not_multiplied_by_each_other(kit, bucket):
    project = new_project(kit)
    first = add_file(kit, bucket, project)
    add_file(kit, bucket, project)
    job = render(kit, first, 3).json()["job_id"]
    render(kit, first, 1, "request-number-0002")
    kit.clock.forward(0)
    for _ in range(4):
        do_frame(kit, bucket)
    for index, frame in enumerate(kit.sql("SELECT frame_id FROM render_frames ORDER BY frame_id")):
        with db.connect() as conn, conn.cursor() as cur:
            rate = {"amount_micros": 100, "per_units": 1}
            # Replaces the zero-second charge recorded above with a visible one.
            cur.execute("ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_append_only")
            cur.execute("DELETE FROM ledger_entries WHERE work_id = %s", (frame["frame_id"],))
            cur.execute("ALTER TABLE ledger_entries ENABLE TRIGGER ledger_entries_append_only")
            ledger.settle(cur, "render", frame["frame_id"], user_id="usr_player", provider_account_id="prv_one", lines=[("gpu_ms", 10, rate)])
            if index == 0:
                ledger.refund(cur, "render", frame["frame_id"], "one frame was wrong")
    video = call(kit, "post", f"/v1/render/jobs/{job}/video", {"fps": 24}).json()
    assert video["project_id"] == project
    got = detail(kit, project)
    assert (got["files"], got["stored_bytes"], got["jobs"], got["spent_micros"]) == (2, 42, 3, 3000)
    assert len(got["file_list"]) == 2


# ------------------------------------------------------------------ limits and owners


def test_the_quota_holds_when_two_uploads_ask_together(kit, monkeypatch):
    monkeypatch.setenv("PROJECT_STORAGE_GB", "3")
    project = new_project(kit)
    with ThreadPoolExecutor(1) as pool, db.connect() as conn, conn.cursor() as cur:
        # The first upload has taken its 2 GB but has not committed yet.
        projects.lock_customer(cur, "usr_player")
        cur.execute("""INSERT INTO project_files (file_id, project_id, name, kind, object_key, declared_bytes, created_at)
                       VALUES ('fil_first', %s, 'a', 'blend', 'k', %s, now())""", (project, 2 * GB))
        second = pool.submit(reserve, kit, project, size=2 * GB)
        with pytest.raises(TimeoutError):
            second.result(timeout=1)
        conn.commit()
        assert second.result(timeout=10).status_code == 413


def test_an_old_upload_link_is_not_free_storage(kit, bucket, monkeypatch):
    """Deleting a file cannot take its link back, so the space stays taken until it ends."""
    monkeypatch.setenv("PROJECT_STORAGE_GB", "3")
    project = new_project(kit)
    made = reserve(kit, project, size=2 * GB).json()
    assert call(kit, "delete", f"/v1/project-files/{made['file']['file_id']}").status_code == 204
    key = made["upload_url"].split("/put/")[1]
    bucket.put(key, size=2 * GB)
    refused = reserve(kit, project, size=2 * GB)
    assert refused.status_code == 413 and "within an hour" in refused.json()["detail"]
    kit.sql("UPDATE project_files SET upload_expires_at = now() - interval '1 second'")
    bucket.refuses.add(key)
    assert reserve(kit, project, size=2 * GB).status_code == 413
    bucket.refuses.clear()
    assert reserve(kit, project, size=2 * GB).status_code == 201
    assert bucket.objects == {}


def test_nobody_else_can_see_or_use_a_project(kit, bucket):
    project = new_project(kit)
    file_id = add_file(kit, bucket, project)
    other = kit.customer("other@example.test")
    kit.sql("UPDATE users SET render_enabled = TRUE")
    assert call(kit, "get", "/v1/projects", user=other).json()["projects"] == []
    for method, path, body in (
        ("get", f"/v1/projects/{project}", None), ("patch", f"/v1/projects/{project}", {"name": "mine"}),
        ("delete", f"/v1/projects/{project}", None), ("get", f"/v1/project-files/{file_id}", None),
        ("delete", f"/v1/project-files/{file_id}", None), ("post", f"/v1/project-files/{file_id}/uploaded", None),
        ("post", f"/v1/project-files/{file_id}/upload-url", None),
    ):
        assert call(kit, method, path, body, other).status_code == 404, path
    assert reserve(kit, project, user=other).status_code == 404
    assert render(kit, file_id, user=other).status_code == 404
    assert call(kit, "get", f"/v1/render/jobs?project_id={project}", user=other).json()["jobs"] == []
    assert len(bucket.objects) == 1


def test_an_account_without_rendering_can_delete_but_not_add(kit, bucket):
    project = new_project(kit)
    add_file(kit, bucket, project)
    kit.sql("UPDATE users SET render_enabled = FALSE")
    assert call(kit, "post", "/v1/projects", {"name": "x"}).status_code == 403
    assert reserve(kit, project).status_code == 403
    assert call(kit, "delete", f"/v1/projects/{project}").json()["status"] == "deleted"
    assert bucket.objects == {}


@pytest.mark.parametrize("name", ["", "   ", "a\u202eb", "x" * 201, "a\x00b"])
def test_a_name_must_be_readable(kit, name):
    assert call(kit, "post", "/v1/projects", {"name": name}).status_code == 422


def test_a_project_can_be_renamed(kit):
    project = new_project(kit)
    assert call(kit, "patch", f"/v1/projects/{project}", {"name": "  Final   cut "}).status_code == 204
    assert detail(kit, project)["name"] == "Final cut"


# ------------------------------------------------------------------ deletion


def test_deleting_a_project_removes_every_object_but_not_the_bill(kit, bucket):
    project = new_project(kit)
    file_id = add_file(kit, bucket, project)
    job = render(kit, file_id, 2).json()["job_id"]
    do_frame(kit, bucket)
    # The second machine's picture was refused, but its bytes are in storage.
    frame = claim(kit)
    bucket.put(frame["output_url"].split("/put/")[1], b"not a picture" * 10)
    kit.client.post(f"/providers/render/frames/{frame['frame_id']}/result", params={"node_id": NODE_ID}, headers=kit.token,
                    json={"status": "completed", "output_bytes": 1, "render_seconds": 0})
    bucket.put("renders/somebody-else/frames/000001.png")
    assert len(bucket.objects) == 4
    bills = kit.sql("SELECT COUNT(*) AS n FROM ledger_entries")
    assert call(kit, "delete", f"/v1/projects/{project}").json() == {"status": "deleted", "objects_left": 0}
    assert list(bucket.objects) == ["renders/somebody-else/frames/000001.png"]
    assert call(kit, "delete", f"/v1/projects/{project}").json()["status"] == "deleted"
    assert call(kit, "get", f"/v1/projects/{project}").status_code == 404
    assert call(kit, "get", f"/v1/render/jobs/{job}").status_code == 404
    assert call(kit, "get", f"/v1/render/jobs/{job}/artifacts").status_code == 404
    assert call(kit, "get", "/v1/render/jobs").json()["jobs"] == []
    assert kit.sql("SELECT COUNT(*) AS n FROM ledger_entries") == bills
    assert kit.sql("SELECT p.name AS a, x.name AS b FROM projects p JOIN project_files x USING (project_id)") == [{"a": "", "b": ""}]


def test_a_deletion_that_storage_refused_is_not_called_done(kit, bucket):
    project = new_project(kit)
    file_id = add_file(kit, bucket, project)
    render(kit, file_id, 2)
    do_frame(kit, bucket)
    do_frame(kit, bucket)
    stuck = f"projects/{project}/{file_id}"
    bucket.refuses.add(stuck)
    reply = call(kit, "delete", f"/v1/projects/{project}")
    assert reply.status_code == 503 and "files are left: 1" in reply.json()["detail"]
    assert detail(kit, project)["status"] == "deleting"
    assert render(kit, file_id, 1, "request-number-0002").status_code == 404
    assert reserve(kit, project).status_code == 404
    bucket.refuses.clear()
    assert call(kit, "delete", f"/v1/projects/{project}").json()["status"] == "deleted"
    assert bucket.objects == {}


def test_a_long_animation_is_deleted_in_several_requests(kit, bucket, monkeypatch):
    monkeypatch.setattr(projects, "DELETE_BATCH", 4)
    project = new_project(kit)
    render(kit, add_file(kit, bucket, project), 6)
    while do_frame(kit, bucket):
        pass
    left = []
    while not left or left[-1]:
        left.append(call(kit, "delete", f"/v1/projects/{project}").json()["objects_left"])
    assert left == [3, 0] and bucket.objects == {}


def test_nothing_is_deleted_under_a_machine_that_is_working(kit, bucket):
    project = new_project(kit)
    file_id = add_file(kit, bucket, project)
    job = render(kit, file_id, 2).json()["job_id"]
    paths = (f"/v1/projects/{project}", f"/v1/project-files/{file_id}")
    assert [call(kit, "delete", path).status_code for path in paths] == [409, 409]
    frame = claim(kit, renews=True)
    assert call(kit, "delete", f"/v1/render/jobs/{job}").json()["status"] == "cancelled"
    # Cancelled, but this machine can still upload until its lease ends.
    assert [call(kit, "delete", path).status_code for path in paths] == [409, 409]
    assert frame and len(bucket.objects) == 1
    # An upload that started just before the lease ended may still be running.
    kit.sql("UPDATE render_frames SET lease_expires_at = now() - interval '1 second' WHERE status = 'claimed'")
    assert [call(kit, "delete", path).status_code for path in paths] == [409, 409]
    kit.sql("UPDATE render_frames SET lease_expires_at = now() - interval '11 minutes' WHERE status = 'claimed'")
    assert call(kit, "delete", paths[1]).status_code == 204
    assert call(kit, "delete", paths[0]).json()["status"] == "deleted"


def test_deleting_never_waits_for_a_machine_that_is_taking_a_frame(kit, bucket):
    """Waiting would deadlock with a machine that is about to charge this customer."""
    project = new_project(kit)
    job = render(kit, add_file(kit, bucket, project), 1).json()["job_id"]
    call(kit, "delete", f"/v1/render/jobs/{job}")
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE render_frames SET status = 'claimed', claimed_at = now(), attempts = 1,
                       lease_expires_at = now() + interval '90 seconds' WHERE job_id = %s""", (job,))
        with ThreadPoolExecutor(1) as pool:
            during = pool.submit(call, kit, "delete", f"/v1/projects/{project}")
            assert during.result(timeout=5).status_code == 409
        conn.commit()
    assert call(kit, "delete", f"/v1/projects/{project}").status_code == 409
    assert detail(kit, project)["status"] == "active"


def test_deleting_a_file_keeps_the_frames_made_from_it(kit, bucket):
    project = new_project(kit)
    file_id = add_file(kit, bucket, project)
    job = render(kit, file_id, 1).json()["job_id"]
    do_frame(kit, bucket)
    bucket.refuses.add(f"projects/{project}/{file_id}")
    assert call(kit, "delete", f"/v1/project-files/{file_id}").status_code == 503
    assert detail(kit, project)["file_list"][0]["status"] == "deleting"
    bucket.refuses.clear()
    assert call(kit, "delete", f"/v1/project-files/{file_id}").status_code == 204
    assert detail(kit, project)["file_list"] == []
    assert call(kit, "get", f"/v1/render/jobs/{job}").json()["source_name"] is None
    assert len(call(kit, "get", f"/v1/render/jobs/{job}/artifacts").json()["artifacts"]) == 1


# ------------------------------------------------------------------ storage


@pytest.mark.parametrize(("status", "fine"), [(204, True), (200, True), (404, True), (403, False), (500, False)])
def test_only_a_confirmed_delete_counts(monkeypatch, status, fine):
    seen = []

    def fake(url, timeout):
        seen.append((url, timeout))
        return type("Reply", (), {"status_code": status})()

    monkeypatch.setattr(storage.httpx, "delete", fake)
    real = storage.Bucket(endpoint="https://s.test", bucket="b", access_key="a", secret_key="s", region="auto")
    if fine:
        real.delete("projects/p/f")
    else:
        with pytest.raises(storage.StorageError):
            real.delete("projects/p/f")
    assert seen[0][0].startswith("https://s.test/b/projects/p/f?") and seen[0][1]


def test_the_limiter_is_a_real_one():
    assert isinstance(projects.create_limit, limits.RateLimiter)
