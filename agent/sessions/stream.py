"""The media process: capture -> encode -> WebRTC, and controls coming back.

Runs as its own process, one per session. A crash in a video driver then ends
one stream instead of the provider's app, and killing the process is a complete
clean-up. It talks to agent/sessions/host.py in JSON lines: commands on stdin,
events on stdout. When stdin closes, the parent is gone and this exits too.

Choices that fail quietly if they are wrong, and why they are what they are:

- No B-frames and no lookahead. Both add whole frames of delay and look better
  in every still picture, which is why defaults include them.
- No periodic keyframes. Each one is a burst that stalls a home upload. A
  keyframe is sent when the player's browser asks for one after a loss.
- The newest frame always wins. Every queue here holds one frame and drops the
  old one; a queue that waits turns a short stall into permanent delay.
- The last frame is sent again when the screen stops changing. Windows stops
  delivering frames for a still window, and without this a player who lost a
  packet on a menu screen would look at the damage until something moved.
- Bitrate follows measured loss. A fixed one works on the developer's network.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from urllib.parse import quote

from agent.sessions import controls

REPEAT_AFTER_S = 0.1
STATS_EVERY_S = 2

# (element, settings). Tried in order; the first one that really encodes a few
# frames on this machine is used.
_LOW_DELAY_NV = {
    "rc-mode": "cbr", "preset": "p3", "tune": "ultra-low-latency", "zerolatency": "true",
    "gop-size": "-1", "bframes": "0", "repeat-sequence-header": "true",
}
WINDOWS_ENCODERS = (
    ("nvd3d11h264enc", _LOW_DELAY_NV),
    ("amfh264enc", {"usage": "ultra-low-latency", "rate-control": "cbr", "gop-size": "1024"}),
    ("qsvh264enc", {"low-latency": "true", "rate-control": "cbr", "gop-size": "1024", "b-frames": "0"}),
    ("mfh264enc", {"low-latency": "true", "rc-mode": "cbr", "gop-size": "1024", "bframes": "0"}),
)
OTHER_ENCODERS = (
    ("vah264lpenc", {"rate-control": "cbr", "key-int-max": "1024", "b-frames": "0", "target-usage": "7"}),
    ("vah264enc", {"rate-control": "cbr", "key-int-max": "1024", "b-frames": "0", "target-usage": "7"}),
    ("x264enc", {"tune": "zerolatency", "speed-preset": "superfast", "key-int-max": "1024", "bframes": "0"}),
)
# A missing one of these changes behaviour enough that the encoder is not used.
_ESSENTIAL = {"bframes", "b-frames", "gop-size", "key-int-max"}

TEST_COLOURS = (0xFF2B3FF2, 0xFFFF7552)


class BitrateController:
    """Loss-based bitrate, in kbit/s. Falls fast, recovers slowly."""

    def __init__(self, start: int, floor: int = 800, ceiling: int = 20_000) -> None:
        self.floor, self.ceiling = floor, ceiling
        self.kbps = max(floor, min(ceiling, start))

    def update(self, fraction_lost: float) -> int:
        if fraction_lost > 0.10:
            self.kbps = max(self.floor, int(self.kbps * (1 - 0.5 * min(1.0, fraction_lost)) * 0.85))
        elif fraction_lost < 0.02:
            self.kbps = min(self.ceiling, int(self.kbps * 1.05) + 1)
        return self.kbps


def turn_uri(url: str, username: str, credential: str) -> str:
    """`turn:host:port?x` plus credentials, in the form webrtcbin wants.

    Both parts are escaped in full. The username contains ':' and the password
    is base64; unescaped they parse as something else and the relay simply never
    answers.
    """
    scheme, _, rest = url.partition(":")
    return f"{scheme}://{quote(username, safe='')}:{quote(credential, safe='')}@{rest}"


def emit(kind: str, **fields: object) -> None:
    sys.stdout.write(json.dumps({"type": kind, **fields}) + "\n")
    sys.stdout.flush()


def _gst():
    """GStreamer's bindings. Imported late so the rest of the app never needs them."""
    try:
        # The Windows packages keep their files in folders of their own, where
        # Python does not look until this is called.
        import gstreamer_libs  # noqa: PLC0415
    except ImportError:
        pass  # Installed by the system instead, as on Linux.
    else:
        gstreamer_libs.setup_python_environment()
    import gi  # noqa: PLC0415

    gi.require_version("Gst", "1.0")
    gi.require_version("GstSdp", "1.0")
    gi.require_version("GstWebRTC", "1.0")
    from gi.repository import GLib, Gst, GstSdp, GstWebRTC  # noqa: PLC0415

    Gst.init(None)
    return GLib, Gst, GstSdp, GstWebRTC


def _configure(Gst, element, settings: dict[str, str]) -> set[str]:
    """Apply settings this build knows. Returns the names it does not."""
    missing = set()
    for name, value in settings.items():
        if element.find_property(name) is None:
            missing.add(name)
        else:
            Gst.util_set_object_arg(element, name, value)
    return missing


def _to_encoder(Gst, name: str) -> str:
    """How a picture that is on the GPU reaches this encoder."""
    templates = Gst.ElementFactory.find(name).get_static_pad_templates()
    on_gpu = any(
        "memory:D3D11Memory" in t.get_caps().to_string() for t in templates if t.direction == Gst.PadDirection.SINK
    )
    return "" if on_gpu else "! d3d11download "


def window_picture(window: int, width: int, height: int, fps: int) -> str:
    """One window's inside, scaled on the GPU. Never the screen around or above it."""
    return (
        f"d3d11screencapturesrc window-handle={int(window)} capture-api=wgc "
        f"window-capture-mode=client show-cursor=true ! video/x-raw(memory:D3D11Memory),framerate={fps}/1 "
        "! d3d11convert ! video/x-raw(memory:D3D11Memory),format=NV12,"
        f"width={width},height={height},pixel-aspect-ratio=1/1 "
    )


def find_encoder() -> tuple[str, bool] | None:
    """The first encoder that actually produces video here, and if it is hardware."""
    _GLib, Gst, _sdp, _rtc = _gst()
    if Gst.ElementFactory.find("webrtcbin") is None or Gst.ElementFactory.find("nicesrc") is None:
        return None
    windows = sys.platform == "win32"
    for name, settings in WINDOWS_ENCODERS if windows else OTHER_ENCODERS:
        factory = Gst.ElementFactory.find(name)
        if factory is None:
            continue
        # The same formats a session uses. An encoder that passes here and then
        # refuses the real picture would fail every customer it is given.
        gpu = f"! d3d11upload ! video/x-raw(memory:D3D11Memory),format=NV12 {_to_encoder(Gst, name)}" if windows else ""
        pipeline = Gst.parse_launch(
            "videotestsrc num-buffers=10 ! video/x-raw,format=NV12,width=1280,height=720,framerate=60/1 "
            f"{gpu}! {name} name=encoder ! video/x-h264,profile=constrained-baseline ! fakesink"
        )
        missing = _configure(Gst, pipeline.get_by_name("encoder"), settings)
        if missing & _ESSENTIAL:
            print(f"[stream] {name} lacks {sorted(missing & _ESSENTIAL)}", file=sys.stderr)
            continue
        pipeline.set_state(Gst.State.PLAYING)
        message = pipeline.get_bus().timed_pop_filtered(
            8 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR
        )
        pipeline.set_state(Gst.State.NULL)
        if message is not None and message.type == Gst.MessageType.EOS:
            return name, "Hardware" in factory.get_metadata("klass")
        print(f"[stream] {name} is installed but does not work here", file=sys.stderr)
    return None


class _TestPicture:
    """Input target for the stream test: every press flips the background.

    That gives the player's browser something to time, so the delay it shows is
    the full trip from press to changed picture.
    """

    def __init__(self, source) -> None:
        self._source, self._flips = source, 0
        self._pad_buttons, self.has_pads = 0, True

    def allowed(self) -> bool:
        return True

    def focus(self) -> None: ...

    def _flip(self, down: bool) -> None:
        if down:
            self._flips += 1
            self._source.set_property("background-color", TEST_COLOURS[self._flips % 2])

    def key(self, scan_code: int, down: bool) -> None:
        self._flip(down)

    def button(self, index: int, down: bool) -> None:
        self._flip(down)

    def move(self, dx: int, dy: int) -> None: ...
    def point(self, x: float, y: float) -> None: ...
    def wheel(self, steps: int) -> None: ...

    def pad(self, buttons: int, left: int, right: int, sticks: tuple[int, int, int, int]) -> bool:
        """A flip per press, so a controller can be tried without a game."""
        pressed, self._pad_buttons = buttons & ~self._pad_buttons, buttons
        self._flip(bool(pressed))
        return True

    def settle_pad(self) -> None: ...


def can_capture() -> bool:
    """Whether one program's window and sound can be taken on their own here.

    GStreamer leaves these settings out on a Windows that cannot do it. Offering
    games there would send customers to sessions that can never start.
    """
    _GLib, Gst, _sdp, _rtc = _gst()
    for name, setting in (("d3d11screencapturesrc", "window-handle"), ("wasapi2src", "loopback-target-pid")):
        element = Gst.ElementFactory.make(name)
        if element is None or element.find_property(setting) is None:
            return False
    return True


class Stream:
    def __init__(self, start: dict) -> None:
        self.GLib, self.Gst, self.GstSdp, self.GstWebRTC = _gst()
        self.loop = self.GLib.MainLoop()
        self.stopping = threading.Event()
        self.connected = False
        self._controls_lock = threading.Lock()
        self._frames = self._bytes = 0
        self._stats_at = time.monotonic()
        self.bitrate = BitrateController(int(start.get("bitrate_kbps", 8000)))
        self._build(start)

    # ---------------------------------------------------------------- pipeline

    def _build(self, start: dict) -> None:
        Gst, source = self.Gst, start["source"]
        width, height, fps = start.get("width", 1920), start.get("height", 1080), start.get("fps", 60)
        encoder, settings = next(
            (name, conf) for name, conf in (*WINDOWS_ENCODERS, *OTHER_ENCODERS) if name == start["encoder"]
        )
        if source["kind"] == "test":
            picture = (
                f"videotestsrc name=picture is-live=true pattern=ball foreground-color={0xFFFFFFFF} "
                f"background-color={TEST_COLOURS[0]} ! video/x-raw,width={width},height={height},framerate={fps}/1 "
                "! videoconvert ! video/x-raw,format=NV12"
            )
            sound = "audiotestsrc is-live=true wave=ticks volume=0.05"
        else:
            picture = window_picture(source["window"], width, height, fps) + _to_encoder(Gst, encoder)
            # Only the game's own sound. The provider's calls and music are not
            # the customer's to hear.
            sound = (
                "wasapi2src loopback=true low-latency=true loopback-mode=include-process-tree "
                f"loopback-target-pid={int(source['pid'])}"
            )
        self.pipeline = Gst.parse_launch(
            "webrtcbin name=rtc bundle-policy=max-bundle latency=0 "
            f"{picture} ! appsink name=captured sync=false max-buffers=1 drop=true "
            "appsrc name=frames is-live=true do-timestamp=true format=time max-buffers=1 leaky-type=downstream "
            f"! {encoder} name=encoder ! video/x-h264,profile=constrained-baseline "
            "! h264parse name=encoded config-interval=-1 "
            "! rtph264pay aggregate-mode=zero-latency pt=96 "
            "! application/x-rtp,media=video,encoding-name=H264,payload=96 ! rtc. "
            f"{sound} ! audioconvert ! audioresample ! audio/x-raw,rate=48000,channels=2 "
            "! queue max-size-time=40000000 leaky=downstream ! opusenc frame-size=10 bitrate=96000 "
            "! rtpopuspay pt=97 ! application/x-rtp,media=audio,encoding-name=OPUS,payload=97 ! rtc."
        )
        self.encoder = self.pipeline.get_by_name("encoder")
        for name in _configure(Gst, self.encoder, settings):
            print(f"[stream] {encoder} has no setting {name!r}", file=sys.stderr)
        self._apply_bitrate()
        self.pipeline.get_by_name("encoded").get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._count)

        self.rtc = self.pipeline.get_by_name("rtc")
        for server in start["ice_servers"]:
            for url in server["urls"]:
                if not self.rtc.emit("add-turn-server", turn_uri(url, server["username"], server["credential"])):
                    raise RuntimeError("the relay server address was refused")
        if start["ice_policy"] == "relay":
            self.rtc.set_property("ice-transport-policy", self.GstWebRTC.WebRTCICETransportPolicy.RELAY)
        self.rtc.connect("on-negotiation-needed", self._offer)
        self.rtc.connect("on-ice-candidate", self._local_candidate)
        self.rtc.connect("notify::connection-state", self._connection_changed)
        for index in range(2):
            transceiver = self.rtc.emit("get-transceiver", index)
            transceiver.set_property("direction", self.GstWebRTC.WebRTCRTPTransceiverDirection.SENDONLY)
            # Pictures only. Resending 10 ms of sound arrives too late to use,
            # and browsers reject an offer that promises it for this track.
            transceiver.set_property("do-nack", index == 0)

        if source["kind"] == "test":
            target: controls.Injector = _TestPicture(self.pipeline.get_by_name("picture"))
        else:
            target = controls.WindowsInjector(int(source["window"]))
        self.gate = controls.Gate(target)
        self.target = target
        target.focus()

        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._pipeline_error)

    def run(self) -> None:
        Gst = self.Gst
        # Data channels can only be created once webrtcbin is READY, and have to
        # exist before the offer is made or the offer will not include them.
        self.pipeline.set_state(Gst.State.READY)
        channel = self.rtc.emit("create-data-channel", "controls", None)
        channel.connect("on-message-string", self._message)
        self.channel = channel
        if self.pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError("the capture or the encoder did not start")
        threading.Thread(target=self._move_frames, name="frames", daemon=True).start()
        self.GLib.timeout_add_seconds(STATS_EVERY_S, self._stats)
        self.GLib.timeout_add(20, self._watch_controller)
        try:
            self.loop.run()
        finally:
            self.stopping.set()
            self._release_controls()
            self.pipeline.set_state(Gst.State.NULL)

    def _move_frames(self) -> None:
        try:
            self._pump()
        except Exception as exc:  # noqa: BLE001 -- without this the stream stays up with no picture
            emit("error", detail=f"{type(exc).__name__}: {exc}"[:200])
            self.GLib.idle_add(self.loop.quit)

    def _pump(self) -> None:
        """Move the newest captured frame to the encoder, repeating a still one."""
        Gst = self.Gst
        # Everything but its time, which appsrc sets. Newer bindings refuse to
        # change the time of a frame that already has one.
        parts = Gst.BufferCopyFlags.FLAGS | Gst.BufferCopyFlags.META | Gst.BufferCopyFlags.MEMORY
        captured, frames = self.pipeline.get_by_name("captured"), self.pipeline.get_by_name("frames")
        last = None
        while not self.stopping.is_set():
            sample = captured.emit("try-pull-sample", int(REPEAT_AFTER_S * Gst.SECOND))
            if sample is not None:
                if last is None:
                    frames.set_property("caps", sample.get_caps())
                last = sample
            elif last is None or captured.get_property("eos"):
                time.sleep(0.02)
                continue
            # A new header on the same picture memory: nothing is copied, even
            # when the picture lives on the GPU.
            picture = last.get_buffer()
            frames.emit("push-buffer", picture.copy_region(parts, 0, picture.get_size()))

    def _count(self, _pad, info):
        self._frames += 1
        self._bytes += info.get_buffer().get_size()
        return self.Gst.PadProbeReturn.OK

    def _apply_bitrate(self) -> None:
        self.encoder.set_property("bitrate", self.bitrate.kbps)

    # -------------------------------------------------------------- negotiation

    def _offer(self, _rtc) -> None:
        def created(promise, _data) -> None:
            # `reply` must stay referenced. The offer points into it, and letting
            # it go early crashes the process inside GStreamer.
            reply = promise.get_reply()
            offer = reply.get_value("offer")
            self.rtc.emit("set-local-description", offer, self.Gst.Promise.new())
            emit("offer", sdp=offer.sdp.as_text())

        self.rtc.emit("create-offer", None, self.Gst.Promise.new_with_change_func(created, None))

    def _local_candidate(self, _rtc, index: int, candidate: str) -> None:
        if candidate:
            emit("candidate", candidate=candidate, sdp_mline_index=index)

    def command(self, message: dict) -> bool:
        """One line from the parent, on the main loop."""
        kind = message.get("type")
        if kind == "answer":
            _result, sdp = self.GstSdp.SDPMessage.new_from_text(message["sdp"])
            answer = self.GstWebRTC.WebRTCSessionDescription.new(self.GstWebRTC.WebRTCSDPType.ANSWER, sdp)
            self.rtc.emit("set-remote-description", answer, self.Gst.Promise.new())
        elif kind == "candidate":
            self.rtc.emit("add-ice-candidate", message["sdp_mline_index"], message["candidate"])
        elif kind == "stop":
            self.loop.quit()
        return False

    def _connection_changed(self, rtc, _spec) -> None:
        name = rtc.get_property("connection-state").value_nick
        self.connected = name == "connected"
        if not self.connected:
            self._release_controls()
        emit("connection", state=name)

    # ----------------------------------------------------------------- controls

    def _message(self, channel, text: str) -> None:
        if text.startswith('{"t":"ping"') and len(text) < 64:
            channel.emit("send-string", text.replace("ping", "pong", 1))
        elif text == '{"t":"bye"}':
            emit("bye")
        else:
            with self._controls_lock:
                if not self.stopping.is_set():
                    self.gate.handle(text)

    def _watch_controller(self) -> bool:
        with self._controls_lock:
            self.gate.check_silence()
        return not self.stopping.is_set()

    def _release_controls(self) -> None:
        with self._controls_lock:
            self.gate.release_all()

    # -------------------------------------------------------------------- stats

    def _stats(self) -> bool:
        def ready(promise, _data) -> None:
            lost, rtt = 0.0, None
            reply = promise.get_reply()
            for index in range(reply.n_fields()):
                entry = reply.get_value(reply.nth_field_name(index))
                if isinstance(entry, self.Gst.Structure) and entry.has_field("fraction-lost"):
                    lost = max(lost, entry.get_value("fraction-lost") or 0.0)
                    if entry.has_field("round-trip-time"):
                        rtt = entry.get_value("round-trip-time")
            now = time.monotonic()
            elapsed, self._stats_at = now - self._stats_at, now
            frames, size, self._frames, self._bytes = self._frames, self._bytes, 0, 0
            if self.connected:
                # Lets the page say why keys do nothing, instead of looking broken.
                self.channel.emit("send-string", json.dumps({"t": "host", "front": self.target.allowed(), "pad": self.target.has_pads}))
            if self.connected:
                self.bitrate.update(lost)
                self._apply_bitrate()
            emit(
                "stats", fps=round(frames / elapsed, 1), bitrate_kbps=round(size * 8 / 1000 / elapsed),
                packet_loss_pct=round(min(1.0, lost) * 100, 2), rtt_ms=None if rtt is None else round(rtt * 1000, 1),
            )

        self.rtc.emit("get-stats", None, self.Gst.Promise.new_with_change_func(ready, None))
        return True

    def _pipeline_error(self, _bus, message) -> None:
        error, _debug = message.parse_error()
        emit("error", detail=error.message[:200])
        self.loop.quit()


_PARTS = (
    "webrtcbin", "nicesrc", "nicesink", "dtlsenc", "dtlsdec", "srtpenc", "srtpdec", "sctpenc", "sctpdec", "rtpbin",
    "h264parse", "rtph264pay", "opusenc", "rtpopuspay", "audioconvert", "audioresample", "appsink", "appsrc",
    "videotestsrc", "audiotestsrc", "queue", "d3d11screencapturesrc", "d3d11convert", "d3d11upload", "d3d11download",
    "wasapi2src", "nvd3d11h264enc",
)
_PART_SETTINGS = {
    "d3d11screencapturesrc": {
        "capture-api": "wgc", "window-capture-mode": "client", "show-cursor": "true", "window-handle": "1",
    },
    "wasapi2src": {
        "loopback": "true", "low-latency": "true", "loopback-mode": "include-process-tree", "loopback-target-pid": "1",
    },
}


def missing_parts() -> list[str]:
    """What a Windows session needs and this GStreamer does not have.

    An owner would only see that live sessions are off, so the packaged version
    is not released before this list is empty.
    """
    _glib, Gst, _sdp, _rtc = _gst()
    missing = []
    for name in _PARTS:
        # NVIDIA's encoder only registers where there is an NVIDIA card. Its
        # plugin file has to be there on every machine.
        found = Gst.Registry.get().find_plugin("nvcodec") if name == "nvd3d11h264enc" else Gst.ElementFactory.find(name)
        if found is None:
            missing.append(name)
    for name, values in _PART_SETTINGS.items():
        if name in missing:
            continue
        element = Gst.ElementFactory.make(name)
        unknown = _configure(Gst, element, values)
        missing += [f"{name}.{setting}" for setting in sorted(unknown)]
        for setting, value in values.items():
            if setting not in unknown:
                got = element.get_property(setting)
                if getattr(got, "value_nick", str(got).lower()) != value:
                    missing.append(f"{name}.{setting}={value}")
    return missing


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if sys.platform == "win32":
        controls.use_real_pixels()
    if "--self-test" in arguments:
        missing = missing_parts()
        emit("self-test", missing=missing, capture=can_capture())
        return 1 if missing else 0
    if "--probe" in arguments:
        try:
            found = find_encoder()
            capture = can_capture()
        except (ImportError, ValueError) as exc:
            print(f"[stream] GStreamer is not installed: {exc}", file=sys.stderr)
            found, capture = None, False
        emit("probe", encoder=found[0] if found else None, hardware=bool(found and found[1]), capture=capture)
        return 0
    try:
        stream = Stream(json.loads(sys.stdin.readline()))
    except Exception as exc:  # noqa: BLE001 -- the parent needs a reason, whatever it was
        emit("error", detail=f"{type(exc).__name__}: {exc}"[:200])
        return 1

    def listen() -> None:
        for line in sys.stdin:
            stream.GLib.idle_add(stream.command, json.loads(line))
        stream.GLib.idle_add(stream.command, {"type": "stop"})

    threading.Thread(target=listen, name="commands", daemon=True).start()
    try:
        stream.run()
    except RuntimeError as exc:
        emit("error", detail=str(exc)[:200])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
