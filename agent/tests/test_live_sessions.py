"""Hosting a session, mostly the ways it goes wrong.

The media process here is a small stand-in script, so these run anywhere. No
automatic test plays a real stream in a browser. That is done by hand, with the
stream test described in docs/adr/0007.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from agent import identity
from agent.core import meter
from agent.sessions import controls, gamepad, host, launcher, profiles, stream

SID = "ses_" + "a" * 32

# ------------------------------------------------------------------ launch profiles


def write_profiles(entries):
    path = identity.state_dir() / profiles.FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(entries if isinstance(entries, str) else json.dumps(entries), encoding="utf-8")


def test_only_programs_the_owner_listed_and_installed_can_start():
    good = {"executable": sys.executable, "arguments": ["-V"]}
    write_profiles({
        "kart": good, "gone": {"executable": "/no/such/program"}, "relative": {"executable": "python"},
        "../up": good, "stream-test": good, "shell": {**good, "shell": True}, "args": {**good, "arguments": "-c x"},
        "list": [], "nothing": {},
    })
    found = profiles.load()
    assert set(found) == {"stream-test", "kart"}
    assert found["stream-test"].executable is None
    assert found["kart"].arguments == ("-V",)


@pytest.mark.parametrize("text", ["{", "[]", "null", "\x00"])
def test_a_broken_profile_file_leaves_only_the_stream_test(text):
    write_profiles(text)
    assert set(profiles.load()) == {"stream-test"}


# ------------------------------------------------------------------ controls


class Recorder:
    def __init__(self):
        self.front, self.log, self.focused = True, [], 0

    def allowed(self):
        return self.front

    def focus(self):
        self.focused += 1

    def key(self, code, down):
        self.log.append(("key", code, down))

    def button(self, index, down):
        self.log.append(("button", index, down))

    def move(self, dx, dy):
        self.log.append(("move", dx, dy))

    def point(self, x, y):
        self.log.append(("point", x, y))

    def wheel(self, steps):
        self.log.append(("wheel", steps))

    def pad(self, *state):
        self.log.append(("pad", *state))
        return True

    def settle_pad(self):
        self.settled = True


@pytest.fixture
def pad():
    out = Recorder()
    gate = controls.Gate(out)
    return out, lambda **m: gate.handle(json.dumps(m))


def test_everything_held_is_released_even_when_the_game_lost_focus(pad):
    out, send = pad
    send(t="k", c="KeyW", d=1)
    send(t="b", b=0, d=1)
    out.front = False
    out.log.clear()
    assert not send(t="k", c="KeyA", d=1)
    assert sorted(out.log) == [("button", 0, False), ("key", controls.SCAN_CODES["KeyW"], False)]


def test_nothing_reaches_a_window_that_is_not_the_game_but_a_click_brings_it_back(pad):
    out, send = pad
    out.front = False
    for _ in range(5):
        send(t="b", b=0, d=1)
        send(t="m", x=5, y=5)
        send(t="k", c="Enter", d=1)
    assert out.log == [] and out.focused == 1


@pytest.mark.parametrize("combo", [("AltLeft", "Tab"), ("AltRight", "F4"), ("ControlLeft", "Escape"), ("AltLeft", "Escape")])
def test_combinations_that_leave_the_game_are_refused(pad, combo):
    out, send = pad
    assert send(t="k", c=combo[0], d=1)
    assert not send(t="k", c=combo[1], d=1)


@pytest.mark.parametrize("text", [
    "", "null", "[]", "{}", '{"t":"k"}', '{"t":"k","c":"MetaLeft","d":1}', '{"t":"k","c":["KeyW"],"d":1}',
    '{"t":"b","b":9,"d":1}', '{"t":"b","b":true,"d":1}', '{"t":"m","x":NaN,"y":0}', '{"t":"m","x":1e999,"y":0}',
    '{"t":"p","x":2,"y":0}', '{"t":"run","c":"calc.exe"}', '{"t":"k","c":"KeyW","d":0}', "[" * 200, "x" * 5000,
])
def test_hostile_messages_do_nothing(text):
    out = Recorder()
    assert controls.Gate(out).handle(text) is False
    assert out.log == []


def test_mouse_movement_is_bounded_and_a_flood_is_cut_off(pad):
    out, send = pad
    send(t="m", x=9_999_999, y=-9_999_999)
    assert out.log == [("move", 4000, -4000)]
    for _ in range(controls.MAX_MESSAGES_PER_S + 500):
        send(t="m", x=1, y=0)
    assert len(out.log) <= controls.MAX_MESSAGES_PER_S


# ------------------------------------------------------------------ controllers

RELEASED = ("pad", 0, 0, 0, (0, 0, 0, 0))


def test_a_controller_is_passed_on_without_its_guide_button(pad):
    out, send = pad
    assert send(t="g", b=0x1000 | 0x0400, l=255, r=0, s=[-32768, 32767, 0, 5])
    assert out.log == [("pad", 0x1000, 255, 0, (-32768, 32767, 0, 5))]


@pytest.mark.parametrize("change", [
    {"b": -1}, {"b": 65536}, {"b": True}, {"b": 1.5}, {"l": 256}, {"r": None}, {"s": [0, 0, 0]}, {"s": [0, 0, 0, 40000]},
    {"s": [0, 0, 0, "1"]}, {"s": "0000"}, {"s": None}, {"s": [0, 0, 0, 0.5]},
])
def test_a_malformed_controller_state_does_nothing(pad, change):
    out, send = pad
    assert send(**{"t": "g", "b": 1, "l": 0, "r": 0, "s": [0, 0, 0, 0], **change}) is False
    assert out.log == []


def test_a_controller_is_let_go_when_the_player_goes_silent(monkeypatch):
    """A frozen browser with a stick pushed would keep the character running."""
    clock = [100.0]
    monkeypatch.setattr(controls.time, "monotonic", lambda: clock[0])
    out = Recorder()
    gate = controls.Gate(out)
    push = json.dumps({"t": "g", "b": 0, "l": 0, "r": 0, "s": [0, 32767, 0, 0]})
    gate.handle(push)
    clock[0] += 0.9
    gate.check_silence()
    assert out.log[-1] != RELEASED
    clock[0] += 0.2
    gate.check_silence()
    gate.check_silence()
    assert out.log.count(RELEASED) == 1


def test_a_controller_is_let_go_with_everything_else(pad):
    out, send = pad
    send(t="g", b=1, l=0, r=0, s=[0, 0, 0, 0])
    send(t="up")
    assert out.log[-1] == RELEASED
    send(t="g", b=1, l=0, r=0, s=[0, 0, 0, 0])
    out.front = False
    out.log.clear()
    assert not send(t="g", b=1, l=0, r=0, s=[0, 0, 0, 0])
    assert out.log == [RELEASED], "a controller reaches every program, not only the one in front"


class Driver:
    """Refuses like the real one: a refused state is forgotten."""

    def __init__(self):
        self.refuses, self.state, self.plugged_in = False, controls.PAD_REST, True

    def send(self, *state):
        if state != self.state:  # it accepts "no change" at any time
            if self.refuses:
                raise OSError(259, "no more data is available")
            self.state = state

    def close(self):
        self.plugged_in = False


@pytest.fixture
def link(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(controls.time, "monotonic", lambda: clock[0])
    driver = Driver()
    made = controls.PadLink(lambda: driver)

    def later(seconds):
        clock[0] += seconds
        made.settle()

    return made, driver, later


PUSHED = (0, 0, 0, (32767, 0, 0, 0))


def test_a_refused_let_go_is_delivered_later(link):
    """The browser sends it once. Lost, the character would run on for good."""
    made, driver, later = link
    made.set(*PUSHED)
    driver.refuses = True
    assert made.set(*controls.PAD_REST) is True and driver.state == PUSHED
    later(0.02)
    driver.refuses = False
    later(0.02)
    assert driver.state == controls.PAD_REST and made.works


def test_only_the_newest_state_is_delivered(link):
    made, driver, later = link
    made.set(*PUSHED)
    driver.refuses = True
    made.set(1, 0, 0, (0, 0, 0, 0))
    made.set(2, 0, 0, (0, 0, 0, 0))
    driver.refuses = False
    later(0.02)
    assert driver.state == (2, 0, 0, (0, 0, 0, 0))


def test_windows_gets_time_to_set_up_a_new_controller(link):
    made, driver, later = link
    driver.refuses = True
    made.set(*controls.PAD_REST)  # accepted, and proves nothing
    made.set(*PUSHED)
    later(controls.PAD_SETUP_S - 1)
    assert made.works and driver.plugged_in
    driver.refuses = False
    later(0.02)
    assert driver.state == PUSHED


@pytest.mark.parametrize(("worked_before", "patience"), [(False, controls.PAD_SETUP_S), (True, controls.PAD_REFUSED_S)])
def test_a_controller_whose_driver_fails_is_unplugged_not_left_pushed(link, worked_before, patience):
    made, driver, later = link
    if worked_before:
        made.set(*PUSHED)
        later(3600)  # a long pause is not a refusal
    driver.refuses = True
    made.set(1, 0, 0, (0, 0, 0, 0))
    later(patience + 0.1)
    assert not driver.plugged_in and not made.works
    assert made.set(*PUSHED) is False


def test_a_missing_driver_is_reported_at_the_first_touch():
    def plug_in():
        raise OSError("not installed")

    made = controls.PadLink(plug_in)
    assert made.set(*PUSHED) is False and made.works is False


def test_refused_states_are_tried_again_by_the_stream(pad):
    out, _send = pad
    controls.Gate(out).check_silence()
    assert out.settled


def test_the_driver_messages_have_the_layout_its_header_gives():
    sizes = [gamepad.ctypes.sizeof(kind) for kind in (gamepad.Request, gamepad.PlugIn, gamepad.Report)]
    assert sizes == [8, 16, 20]
    assert [hex(code) for code in (gamepad.PLUG_IN, gamepad.CHECK_VERSION, gamepad.WAIT_READY, gamepad.SUBMIT)] == [
        "0x2aa004", "0x2aa00c", "0x2aa010", "0x2aa808",
    ]


# ------------------------------------------------------------------ stream settings


def test_bitrate_falls_with_loss_recovers_and_stays_in_bounds():
    rate = stream.BitrateController(8000)
    for _ in range(50):
        rate.update(0.5)
    assert rate.kbps == rate.floor
    before = rate.kbps
    rate.update(0.05)
    assert rate.kbps == before
    for _ in range(200):
        rate.update(0.0)
    assert rate.kbps == rate.ceiling


def test_relay_credentials_are_escaped():
    uri = stream.turn_uri("turn:relay.test:3478?transport=udp", "1700:ses_a-host", "a+b/c=")
    assert uri == "turn://1700%3Ases_a-host:a%2Bb%2Fc%3D@relay.test:3478?transport=udp"


def test_a_stream_that_loses_its_picture_says_so_and_ends(capsys):
    ended = []

    class Broken:
        GLib = type("GLib", (), {"idle_add": staticmethod(lambda call: call())})
        loop = type("Loop", (), {"quit": staticmethod(lambda: ended.append(True))})

        def _pump(self):
            raise RuntimeError("the frame was refused")

    stream.Stream._move_frames(Broken())
    said = json.loads(capsys.readouterr().out)
    assert said["type"] == "error" and "the frame was refused" in said["detail"] and ended == [True]


# ------------------------------------------------------------------ processes


def test_stopping_an_application_also_stops_what_it_started(tmp_path):
    child = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)']); time.sleep(301)"
    app = launcher.Contained([sys.executable, "-c", child], tmp_path)
    deadline = time.monotonic() + 10
    while len(app.pids()) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(app.windows()) == 0 and app.running()
    children = app._tree.pids()
    assert len(children) >= 2
    assert app.stop() is True and app.stop() is True
    assert not app.running()


def test_a_program_that_does_not_exist_is_an_error():
    with pytest.raises(launcher.LaunchError):
        launcher.Contained(["/no/such/program"], Path("/"))


# ------------------------------------------------------------------ one session

FAKE_STREAM = '''
import json, sys, time
mode = sys.argv[1]
start = json.loads(sys.stdin.readline())
say = lambda **m: print(json.dumps(m), flush=True)
if mode == "crash": sys.exit(3)
say(type="offer", sdp="offer")
if mode == "stubborn":
    while True: time.sleep(1)
for line in sys.stdin:
    message = json.loads(line)
    if message["type"] == "answer":
        say(type="connection", state="connected")
        say(type="stats", fps=60.0, bitrate_kbps=8000, packet_loss_pct=0.0, rtt_ms=None)
        if mode == "error": say(type="error", detail="encoder lost")
        if mode == "bye": say(type="bye")
    if message["type"] == "stop": break
'''


class Marketplace:
    """Just enough of the orchestrator, with switches for its bad days."""

    def __init__(self):
        self.sent, self.renewals, self.ended = [], [], []
        self.inbox = []
        self.end_after, self.renew_code, self.ended_failures = None, 200, 0

    def __call__(self, request):
        path, body = request.url.path, json.loads(request.content or b"null")
        if path.endswith("/renew"):
            self.renewals.append(body)
            if self.renew_code != 200:
                return httpx.Response(self.renew_code)
            over = self.end_after is not None and len(self.renewals) >= self.end_after
            return httpx.Response(200, json={"expires_in_s": 30, "end": over, "reason": "player_ended" if over else None})
        if path.endswith("/ended"):
            if self.ended_failures:
                self.ended_failures -= 1
                return httpx.Response(503)
            self.ended.append(body)
            return httpx.Response(204)
        if request.method == "GET":
            after = int(request.url.params["after"])
            return httpx.Response(200, json={"signals": self.inbox[after:], "cursor": len(self.inbox), "state": "live"})
        self.sent.append(body)
        if body["kind"] == "offer":  # The player answers every offer it is sent.
            self.inbox.append({"kind": "answer", "sdp": "answer"})
        return httpx.Response(202, json={})


@pytest.fixture
def play(monkeypatch, tmp_path):
    market = Marketplace()
    script = tmp_path / "fake_stream.py"
    script.write_text(FAKE_STREAM)
    real = httpx.Client
    monkeypatch.setattr(host.httpx, "Client", lambda: real(transport=httpx.MockTransport(market)))
    monkeypatch.setattr(host, "_encoder", "fake")
    monkeypatch.setattr(host, "RENEW_EVERY_S", 0.2)
    monkeypatch.setattr("agent.core.lease.MIN_RENEW_INTERVAL_S", 0.1)
    subject = host.SessionHost("https://orch.invalid", "node-0001", lambda: "nf_node_ok")

    def run(mode="normal", title="stream-test", stop=None):
        monkeypatch.setattr(host, "_stream_command", lambda: [sys.executable, str(script), mode])
        offer = {"session_id": SID, "title_id": title, "ice_policy": "all", "ice_servers": [], "expires_in_s": 30}
        return subject.run(offer, time.monotonic(), stop or threading.Event())

    run.market, run.host = market, subject
    return run


def test_a_session_runs_until_the_player_ends_it_and_is_reported_clean(play):
    play.market.end_after = 6
    assert play() == "player_ended"
    assert play.market.sent[0] == {"kind": "offer", "sdp": "offer"}
    assert play.market.renewals[-1] == {
        "connected": True, "stats": {"fps": 60.0, "bitrate_kbps": 8000, "packet_loss_pct": 0.0, "encoder": "fake"}}
    assert play.market.ended == [{"reason": "player_ended", "cleaned": True}]
    assert meter.pending() == []  # recorded and confirmed


@pytest.mark.parametrize(("mode", "reason"), [("crash", "stream_failed"), ("bye", "player_ended")])
def test_the_stream_ending_by_itself_ends_the_session(play, mode, reason):
    assert play(mode) == reason
    assert play.market.ended == [{"reason": reason, "cleaned": True}]


def test_a_stream_that_breaks_after_working_is_offered_again_but_not_forever(play, monkeypatch):
    monkeypatch.setattr(host, "MAX_STREAM_STARTS", 3)
    assert play("error") == "too_many_restarts"
    assert [m["kind"] for m in play.market.sent].count("offer") == 3
    assert play.market.ended[0]["cleaned"] is True


def test_losing_the_lease_stops_the_stream(play):
    play.market.renew_code = 409
    assert play() == "lease_lost"


def test_a_title_that_is_not_installed_starts_nothing(play):
    assert play(title="kart") == "not_installed"
    assert play.market.sent == []


def test_quitting_the_app_ends_the_session(play):
    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    assert play(stop=stop) == "host_stopped"
    assert play.market.ended[0]["cleaned"] is True


def test_a_reloaded_page_gets_a_new_offer(play):
    play.market.inbox += [{"kind": "restart"}, {"kind": "answer", "sdp": "again"}]
    play.market.end_after = 8
    play()
    assert [m["kind"] for m in play.market.sent].count("offer") == 2


def test_a_page_that_keeps_restarting_is_cut_off(play, monkeypatch):
    monkeypatch.setattr(host, "MAX_STREAM_STARTS", 3)
    play.market.inbox += [{"kind": "restart"}] * 5
    assert play() == "too_many_restarts"


def test_a_stream_that_ignores_stop_is_killed(play, monkeypatch):
    real_wait = subprocess.Popen.wait
    monkeypatch.setattr(subprocess.Popen, "wait", lambda self, timeout=None: real_wait(self, timeout and min(timeout, 0.3)))
    play.market.end_after = 2
    play("stubborn")
    assert play.market.ended == [{"reason": "player_ended", "cleaned": True}]


def test_a_process_that_will_not_die_is_reported_and_blocks_recovery(play, monkeypatch):
    monkeypatch.setattr(launcher.Contained, "stop", lambda self: False)
    play("bye")
    assert play.market.ended == [{"reason": "player_ended", "cleaned": False}]
    play.host.recover([SID])
    assert play.market.ended[-1] == {"reason": "recovered", "cleaned": False}
    monkeypatch.undo()


def test_the_end_is_reported_again_after_an_outage(play, monkeypatch):
    monkeypatch.setattr(host.time, "sleep", lambda _s: None)
    play.market.ended_failures = 2
    play("bye")
    assert len(play.market.ended) == 1


def test_an_application_that_closes_or_never_shows_a_window_ends_the_session(play, monkeypatch):
    write_profiles({"quick": {"executable": sys.executable, "arguments": ["-c", "pass"]},
                    "blank": {"executable": sys.executable, "arguments": ["-c", "import time; time.sleep(60)"]}})
    assert play(title="quick") == "application_closed"
    monkeypatch.setattr(host, "WINDOW_TIMEOUT_S", 0.5)
    assert play(title="blank") == "no_window"
    assert all(e["cleaned"] for e in play.market.ended)


def test_games_are_offered_only_where_one_program_can_be_captured(monkeypatch):
    write_profiles({"game": {"executable": sys.executable}})
    monkeypatch.setattr(host, "_encoder", None)
    monkeypatch.setattr(host, "_captures", False)
    for answer, offered in ((False, (profiles.STREAM_TEST,)), (True, ("game", profiles.STREAM_TEST))):
        found = {"type": "probe", "encoder": "fake", "hardware": True, "capture": answer}
        monkeypatch.setattr(host, "_stream_command", lambda f=found: [sys.executable, "-c", f"print({json.dumps(f)!r})"])
        host.probe()
        assert host.capability().titles == tuple(sorted(offered))


def test_a_machine_without_an_encoder_offers_nothing(monkeypatch):
    monkeypatch.setattr(host, "_encoder", None)
    assert host.capability() == host.Capability()
    monkeypatch.setattr(host, "_stream_command", lambda: [sys.executable, "-c", "print('nonsense')"])
    host.probe()
    assert host.capability().titles == ()


def test_the_packaged_app_uses_the_stream_program_beside_it_and_nothing_else(monkeypatch, tmp_path):
    """Its own .exe is not a Python: started as one, it would open a second app."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "GPUProvider.exe"))
    monkeypatch.setenv("SESSION_PYTHON", "/usr/bin/python3")
    assert host._stream_command() is None
    packaged = tmp_path / "GPUStream" / "GPUStream.exe"
    packaged.parent.mkdir()
    packaged.touch()
    assert host._stream_command() == [str(packaged)]
