"""Live sessions against a real Windows desktop.

Everything here goes wrong without an error: a click lands beside its target, a
key reaches the provider's own program, the picture shows what is behind the
game. So these open real windows and read back what they received.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path

import pytest

from agent.sessions import controls, gamepad, launcher

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs a Windows desktop")
needs_gstreamer = pytest.mark.skipif(find_spec("gstreamer_libs") is None, reason="requirements-sessions.txt is not installed")

ROOT = Path(__file__).resolve().parents[2]
CORAL, BLUE = "FF7552", "2B3FF2"
KEY_W = 0x11


def wait_for(check, seconds=15.0):
    deadline = time.monotonic() + seconds
    while not (found := check()) and time.monotonic() < deadline:
        time.sleep(0.05)
    return found


class App:
    def __init__(self, folder, title, colour):
        self.log = folder / f"{title}.log"
        self.log.touch()
        script = Path(__file__).with_name("window_app.py")
        self.tree = launcher.Contained([sys.executable, str(script), title, colour, str(self.log)], folder)
        windows = wait_for(self.tree.windows)
        assert windows, f"{title} never showed a window"
        self.window, self.pid = windows[0]

    def got(self, kind):
        events = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        return [event[1:] for event in events if event[0] == kind]


@pytest.fixture
def apps(tmp_path):
    controls.use_real_pixels()
    opened = []

    def start(title, colour):
        opened.append(App(tmp_path, title, colour))
        return opened[-1]

    yield start
    assert [app.tree.stop() for app in opened] == [True] * len(opened)


def test_a_window_is_found_and_is_gone_once_its_program_is_stopped(apps):
    app = apps("game", CORAL)
    assert app.pid in app.tree.pids()
    assert app.tree.stop() is True
    # Asked again, the answer must be about the game and not about this process.
    assert app.tree.windows() == [] and app.tree.pids() == set() and app.tree.stop() is True


def test_input_reaches_the_game_and_nothing_else(apps):
    game, private = apps("game", CORAL), apps("private", BLUE)
    injector = controls.WindowsInjector(game.window)
    gate = controls.Gate(injector)
    controls.WindowsInjector(private.window).focus()
    assert wait_for(lambda: not injector.allowed()), "the other window never came to the front"

    press, release = '{"t":"k","c":"KeyW","d":1}', '{"t":"k","c":"KeyW","d":0}'
    assert not gate.handle(press) and not gate.handle(release)

    # A click brings the game back and is not itself passed on.
    assert not gate.handle('{"t":"b","b":0,"d":1}')
    assert wait_for(injector.allowed), "the game did not come to the front"
    assert game.got("button") == []

    assert gate.handle(press) and gate.handle(release)
    assert wait_for(lambda: len(game.got("key")) >= 2)
    assert [KEY_W, True] in game.got("key") and [KEY_W, False] in game.got("key")

    for spot in (0.25, 0.75):
        gate.handle(json.dumps({"t": "p", "x": spot, "y": spot}))
        gate.handle('{"t":"b","b":0,"d":1}')
        gate.handle('{"t":"b","b":0,"d":0}')
    assert wait_for(lambda: len(game.got("button")) >= 4)
    box = controls.wintypes.RECT()
    controls._user32.GetClientRect(game.window, controls.ctypes.byref(box))
    pressed = [(x, y) for _button, down, x, y in game.got("button") if down]
    for (x, y), spot in zip(pressed, (0.25, 0.75), strict=True):
        assert abs(x - spot * box.right) <= 2 and abs(y - spot * box.bottom) <= 2

    # Letting go must work even after the game has lost its place in front.
    gate.handle(press)
    gate.release_all()
    assert wait_for(lambda: game.got("key")[-1] == [KEY_W, False])
    assert [KEY_W, True] not in private.got("key") and private.got("button") == []


def test_a_pc_without_the_controller_driver_says_so_and_keeps_working(apps, monkeypatch):
    monkeypatch.setattr(gamepad, "driver_path", lambda: None)
    injector = controls.WindowsInjector(apps("game", CORAL).window)
    assert injector.has_pads is False and injector.pad(0x1000, 0, 0, (0, 0, 0, 0)) is False
    with pytest.raises(OSError, match="not installed"):
        gamepad.VirtualPad()


class _Pad(gamepad.ctypes.Structure):
    """XINPUT_STATE: what a game reads."""

    _fields_ = [("packet", gamepad.ctypes.c_uint32), ("buttons", gamepad.ctypes.c_uint16), ("left", gamepad.ctypes.c_uint8),
                ("right", gamepad.ctypes.c_uint8), ("sticks", gamepad.ctypes.c_int16 * 4)]


def _pads():
    """Every controller Windows shows to games right now."""
    found, xinput = [], gamepad.ctypes.WinDLL("xinput1_4")
    for slot in range(4):
        state = _Pad()
        if xinput.XInputGetState(slot, gamepad.ctypes.byref(state)) == 0:
            found.append((state.buttons, state.left, state.right, tuple(state.sticks)))
    return found


def _what_windows_says():
    """Whether Windows could set the controller up: status, problem and driver."""
    command = r"Get-PnpDevice -InstanceId 'USB\VID_045E&PID_028E*' | ForEach-Object { $_.Status, $_.Problem, $_.Service -join ' ' }"
    asked = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=60)
    return " | ".join((asked.stdout + asked.stderr).split("\n")).strip()[:300]


@pytest.mark.skipif(sys.platform != "win32" or gamepad.driver_path() is None, reason="the ViGEmBus driver is not installed")
def test_a_game_sees_the_controller_and_it_is_gone_afterwards():
    before = len(_pads())
    link = controls.PadLink(gamepad.VirtualPad)

    def shows(*state):
        link.settle()
        return state in _pads()

    pushed = (0x1000, 255, 0, (-32768, 32767, 0, 5))
    try:
        assert link.set(*pushed), "the driver did not plug it in"
        if not wait_for(lambda: shows(*pushed), controls.PAD_SETUP_S - 3):
            found = _what_windows_says()
            # Windows' own words for "I have no driver for this device".
            if "FAILED_INSTALL" in found:
                pytest.skip(f"this Windows has no Xbox controller driver: {found}")
            pytest.fail(f"plugged in, but no game would see it: {found!r}, {_pads()}")
        # Faster than Windows picks them up. The last one has to arrive.
        for pressure in range(1, 200):
            link.set(0, pressure, 0, (0, 0, 0, 0))
        assert wait_for(lambda: shows(0, 199, 0, (0, 0, 0, 0))), _pads()
        link.set(*controls.PAD_REST)
        assert wait_for(lambda: not shows(0, 199, 0, (0, 0, 0, 0)))
        assert link.works
    finally:
        link.close()
    assert wait_for(lambda: len(_pads()) == before), "the controller stayed plugged in"


def run_gstreamer(code, *arguments):
    """In a process of its own, like the real thing."""
    done = subprocess.run(
        [sys.executable, "-c", code, *map(str, arguments)], cwd=ROOT, capture_output=True, text=True, timeout=180,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@needs_gstreamer
def test_everything_the_stream_names_is_in_the_packages():
    parts = run_gstreamer("import sys; from agent.sessions import stream; stream.main(['--self-test'])")
    assert parts["missing"] == [] and parts["capture"] is True


# The packages' own encoder that needs no graphics card, so this runs anywhere.
# Unlike the real ones it does not take NV12.
ENCODER = "videoconvert ! openh264enc"
ENCODE = f"""
import sys
from agent.sessions import stream
stream.OTHER_ENCODERS = (({ENCODER!r}, {{"rate-control": "bitrate", "gop-size": "1024", "complexity": "low"}}),)
stream.Stream._apply_bitrate = lambda self: self.encoder.set_property("bitrate", self.bitrate.kbps * 1000)
sys.exit(stream.main([]))
"""


@needs_gstreamer
def test_the_stream_encodes_makes_an_offer_and_ends_with_the_agent(tmp_path):
    """The offer describes the encoded picture, so there is none until a frame
    has gone all the way through. More frames only flow once a player connects.
    """
    with (tmp_path / "errors.log").open("w+", encoding="utf-8") as errors:
        media = subprocess.Popen(
            [sys.executable, "-c", ENCODE], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True,
        )
        try:
            start = {"type": "start", "source": {"kind": "test"}, "encoder": ENCODER, "ice_policy": "all",
                     "ice_servers": [], "width": 640, "height": 360, "fps": 30, "bitrate_kbps": 2000}
            media.stdin.write(json.dumps(start) + "\n")
            media.stdin.flush()
            events = {}
            for line in media.stdout:
                event = json.loads(line)
                events.setdefault(event["type"], []).append(event)
                # Two reports are four seconds: time for a late failure to show.
                if event["type"] == "error" or len(events.get("stats", [])) >= (2 if "offer" in events else 10):
                    break
            errors.seek(0)
            assert "offer" in events and "error" not in events, (events, errors.read()[-2000:])
            sdp = events["offer"][0]["sdp"]
            assert "H264" in sdp and "OPUS" in sdp and "webrtc-datachannel" in sdp
            media.stdin.close()  # what the process sees when the agent dies
            assert media.wait(timeout=20) == 0
        finally:
            media.kill()


CAPTURE = """
import json, sys
from agent.sessions import controls, stream
controls.use_real_pixels()
_glib, Gst, _sdp, _rtc = stream._gst()
pipeline = Gst.parse_launch(
    stream.window_picture(int(sys.argv[1]), 320, 200, 30)
    + "! d3d11download ! videoconvert ! video/x-raw,format=RGB ! appsink name=out sync=false max-buffers=1 drop=true"
)
pipeline.set_state(Gst.State.PLAYING)
out = pipeline.get_by_name("out")
sample = None
for _ in range(5):
    sample = out.emit("try-pull-sample", 4 * Gst.SECOND) or sample
    if sample: break
problem = pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
colours = []
if sample:
    ok, view = sample.get_buffer().map(Gst.MapFlags.READ)
    data, stride = bytes(view.data), len(view.data) // 200
    colours = [list(data[y * stride + x * 3 : y * stride + x * 3 + 3]) for x in (4, 160, 315) for y in (4, 100, 195)]
pipeline.set_state(Gst.State.NULL)
print(json.dumps({"colours": colours, "problem": problem.parse_error()[0].message if problem else None}))
"""


@needs_gstreamer
def test_the_picture_is_the_game_and_not_what_covers_it(apps):
    game, private = apps("game", CORAL), apps("private", BLUE)  # opens on top, in the same place
    controls.WindowsInjector(private.window).focus()
    seen = run_gstreamer(CAPTURE, game.window)
    if not seen["colours"]:
        pytest.skip(f"this computer cannot capture a window: {seen['problem']}")
    wanted = [int(CORAL[i : i + 2], 16) for i in (0, 2, 4)]
    for colour in seen["colours"]:
        assert max(abs(a - b) for a, b in zip(colour, wanted, strict=True)) <= 24, seen["colours"]
