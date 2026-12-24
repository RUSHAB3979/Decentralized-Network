"""Running a customer's model: the right weights, on the card, and gone afterwards."""

from __future__ import annotations

import json
import threading
import time

import httpx
import pytest

from agent import worker
from agent.runtime import hosted_model
from agent.state import ProviderState

MB = 1024**2
OFFER = {"host_id": "dho_1", "deployment_id": "dep_1", "model": "tiny:1b", "digest": "a" * 64, "kind": "chat",
         "size_bytes": 100 * MB, "needs_gpu": True, "expires_in_s": 90.0}


class Ollama:
    """Answers like the real server, and can be told to misbehave."""

    def __init__(self):
        self.installed: dict[str, str] = {}
        self.publishes = "a" * 64
        self.loaded = False
        self.on_card = 100
        self.pull_lines = None
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        self.calls.append((path, body))
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n, "digest": d} for n, d in self.installed.items()]})
        if path == "/api/pull":
            self.written_down_first = list(hosted_model._downloaded())
            lines = self.pull_lines
            if lines is None:
                self.installed[body["model"]] = self.publishes
                lines = [{"status": "pulling", "digest": "sha256:x", "total": 100 * MB, "completed": 50 * MB}, {"status": "success"}]
            return httpx.Response(200, text="\n".join(json.dumps(line) for line in lines))
        if path in ("/api/generate", "/api/embed"):
            self.loaded = body["keep_alive"] != 0
            return httpx.Response(200, json={"done": True})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "tiny:1b", "size": 100, "size_vram": self.on_card}] if self.loaded else []})
        if path == "/api/delete":
            return httpx.Response(200 if self.installed.pop(body["model"], None) else 404)
        raise AssertionError(path)


@pytest.fixture
def ollama(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("MODEL_SPACE_GB", "5")
    monkeypatch.setattr(hosted_model, "RESERVE_MB", 0)
    return Ollama()


def hosted(ollama, **change):
    return hosted_model.HostedModel("http://ollama.test", {**OFFER, **change}, httpx.Client(transport=httpx.MockTransport(ollama)))


def prepare(model, why_stop=lambda: None):
    report = {"phase": "downloading", "percent": 0}
    model.prepare(report, why_stop)
    return report


def test_it_downloads_loads_and_leaves_nothing_behind(ollama):
    model = hosted(ollama)
    assert prepare(model) == {"phase": "ready", "percent": 100}
    assert ollama.loaded and list(hosted_model._downloaded()) == ["tiny:1b"]
    assert ollama.written_down_first == ["tiny:1b"], "a crash now would leave the download behind"
    model.close()
    assert not ollama.loaded and ollama.installed == {} and hosted_model._downloaded() == {}


def test_a_model_the_owner_installed_is_used_but_never_deleted(ollama):
    ollama.installed = {"tiny:1b": "a" * 64}
    model = hosted(ollama)
    prepare(model)
    model.close()
    assert ollama.installed == {"tiny:1b": "a" * 64}
    assert "/api/pull" not in [path for path, _ in ollama.calls]


def test_the_owners_other_version_is_not_replaced(ollama):
    ollama.installed = {"tiny:1b": "c" * 64}
    model = hosted(ollama)
    with pytest.raises(hosted_model.HostingError) as error:
        prepare(model)
    model.close()
    assert error.value.reason == "other_version_installed"
    assert ollama.installed == {"tiny:1b": "c" * 64}


def test_weights_that_were_not_reviewed_are_never_loaded(ollama):
    ollama.publishes = "b" * 64
    model = hosted(ollama)
    with pytest.raises(hosted_model.HostingError) as error:
        prepare(model)
    assert error.value.reason == "model_changed" and not ollama.loaded
    model.close()
    assert ollama.installed == {}


@pytest.mark.parametrize(("lines", "reason", "detail"), [
    ([{"status": "pulling"}, {"error": "connection reset"}], "download_failed", "connection reset"),
    ([{"status": "pulling", "digest": "x", "total": 5, "completed": 5}], "download_failed", "ended early"),
    # Noticed from its size, before the disk is full.
    ([{"digest": "x", "total": 900 * MB, "completed": 0}, {"status": "success"}], "model_changed", "larger than"),
])
def test_a_bad_download_is_noticed_although_the_reply_says_200(ollama, lines, reason, detail):
    ollama.pull_lines = lines
    with pytest.raises(hosted_model.HostingError) as error:
        prepare(hosted(ollama))
    assert error.value.reason == reason and detail in str(error.value)


def test_a_model_that_is_partly_on_the_processor_is_refused(ollama):
    """It would answer correctly and be many times slower."""
    ollama.on_card = 60
    with pytest.raises(hosted_model.HostingError) as error:
        prepare(hosted(ollama))
    assert error.value.reason == "does_not_fit"
    prepare(hosted(ollama, needs_gpu=False))


def test_nothing_is_offered_until_the_owner_says_so(ollama, monkeypatch):
    assert hosted_model.space_mb() > 0
    for value in ("", "0", "-5", "lots", "nan", "inf"):
        monkeypatch.setenv("MODEL_SPACE_GB", value)
        assert hosted_model.space_mb() == 0, value
    monkeypatch.setenv("MODEL_SPACE_GB", "5")
    monkeypatch.setattr(hosted_model, "RESERVE_MB", 10**9)
    assert hosted_model.space_mb() == 0


def test_too_little_space_stops_before_the_download(ollama):
    with pytest.raises(hosted_model.HostingError) as error:
        prepare(hosted(ollama, size_bytes=6 * 1024**3))
    assert error.value.reason == "not_enough_space"
    assert "/api/pull" not in [path for path, _ in ollama.calls]


def test_what_a_crash_left_behind_is_deleted_at_the_next_start(ollama, monkeypatch):
    prepare(hosted(ollama))  # and then the program dies
    ollama.installed["owners:7b"] = "d" * 64
    real = httpx.Client
    monkeypatch.setattr(hosted_model.httpx, "Client", lambda: real(transport=httpx.MockTransport(lambda _r: httpx.Response(500))))
    assert hosted_model.clean_leftovers("http://ollama.test") is False
    monkeypatch.setattr(hosted_model.httpx, "Client", lambda: real(transport=httpx.MockTransport(ollama)))
    assert hosted_model.clean_leftovers("http://ollama.test") is True
    assert ollama.installed == {"owners:7b": "d" * 64}


def test_an_interrupted_download_leaves_no_partial_files(ollama, tmp_path, monkeypatch):
    """Ollama answers 404 for a model that never finished, and keeps its parts."""
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    blobs = tmp_path / "models" / "blobs"
    blobs.mkdir(parents=True)
    mine, owners = "sha256:" + "1" * 64, "sha256-" + "2" * 64
    for name in (mine.replace(":", "-") + "-partial", mine.replace(":", "-") + "-partial-0", owners + "-partial", owners):
        (blobs / name).write_bytes(b"x")
    # The second digest would match every file here if it were used as it is.
    ollama.pull_lines = [{"digest": mine, "total": 5, "completed": 1}, {"digest": "*", "total": 5, "completed": 1},
                         {"error": "connection reset"}]
    model = hosted(ollama)
    with pytest.raises(hosted_model.HostingError):
        prepare(model)
    model.close()
    assert sorted(path.name for path in blobs.iterdir()) == [owners, owners + "-partial"]


def test_stopping_during_the_download_stops_it(ollama):
    with pytest.raises(hosted_model.Stopped, match="provider_stopped"):
        prepare(hosted(ollama), lambda: "provider_stopped")
    assert not ollama.loaded


# ------------------------------------------------------------------ the worker around it


class Server:
    """The orchestrator's side of one deployment."""

    def __init__(self):
        self.posts: list[tuple[str, dict | None]] = []
        self.end = False
        self.lost = False

    def post(self, path, timeout, body):
        self.posts.append((path, body))
        request = httpx.Request("POST", "http://server.test")
        if path.endswith("/renew"):
            return httpx.Response(409 if self.lost else 200, json={"expires_in_s": 3.0, "end": self.end}, request=request)
        return httpx.Response(204, request=request)

    def reasons(self):
        return [body["reason"] for path, body in self.posts if path.endswith("/ended")]


@pytest.fixture
def machine(ollama, monkeypatch):
    server = Server()
    supervisor = type("Supervisor", (), {"host": "http://ollama.test"})()
    made = worker.Worker(ProviderState(), supervisor, "http://server.test")
    made.poll_interval = 0.02
    monkeypatch.setattr(made, "_post", server.post)
    monkeypatch.setattr(made, "claim", lambda _client: None)
    build = hosted_model.HostedModel
    monkeypatch.setattr(
        hosted_model, "HostedModel", lambda host, offer: build(host, offer, httpx.Client(transport=httpx.MockTransport(ollama)))
    )
    made.server, made.accepting, made.stop = server, threading.Event(), threading.Event()
    made.accepting.set()
    return made


def host(machine):
    thread = threading.Thread(target=worker._host_model, args=(
        machine, None, machine.state, {**OFFER, "expires_in_s": 3.0}, time.monotonic(), machine.accepting, machine.stop,
    ))
    thread.start()
    return thread


def wait_for(check):
    until = time.monotonic() + 8
    while not check():
        assert time.monotonic() < until, "timed out"
        time.sleep(0.02)


@pytest.mark.parametrize(("event", "reasons"), [
    ("customer", ["stopped"]), ("drain", ["provider_stopped"]), ("quit", ["provider_stopped"]), ("lost", []),
])
def test_however_it_ends_the_model_is_gone_and_the_server_knows(machine, ollama, event, reasons):
    thread = host(machine)
    wait_for(lambda: any(body == {"phase": "ready", "percent": 100} for _, body in machine.server.posts))
    if event == "customer":
        machine.server.end = True
    elif event == "drain":
        machine.accepting.clear()
    elif event == "quit":
        machine.stop.set()
    else:
        machine.server.lost = True
    thread.join(10)
    assert not thread.is_alive()
    assert machine.server.reasons() == reasons
    assert ollama.installed == {} and not ollama.loaded
    assert machine._held == [] and machine.keep_alive is None


def test_a_machine_that_cannot_run_it_says_why(machine, ollama):
    ollama.on_card = 10
    host(machine).join(10)
    assert machine.server.reasons() == ["does_not_fit"] and ollama.installed == {}


def test_requests_are_answered_with_the_model_kept_loaded(machine, monkeypatch):
    jobs, seen = [{"job_id": "job_1", "model": "tiny:1b", "payload": {"model": "tiny:1b", "messages": []}}], []
    monkeypatch.setattr(machine, "claim", lambda _client: jobs.pop() if jobs else None)

    def run(job, runtime=None):
        seen.append(machine.keep_alive)
        return {"status": "failed", "error_code": "x"}

    monkeypatch.setattr(machine, "run", run)
    monkeypatch.setattr(machine, "report", lambda *_a: True)
    thread = host(machine)
    wait_for(lambda: seen)
    machine.server.end = True
    thread.join(10)
    assert seen == [hosted_model.KEEP_ALIVE]


def test_quitting_hands_back_the_request_before_the_deployment(machine):
    with machine.holding("deployment", "dho_1", {"expires_in_s": 90}, time.monotonic(), report=lambda: {}), \
         machine.holding("inference", "job_1", {"expires_in_s": 90}, time.monotonic()):
        machine.hand_back()
    assert [path for path, _ in machine.server.posts if path.endswith("release")] == [
        "/providers/leases/inference/job_1/release", "/providers/leases/deployment/dho_1/release",
    ]
