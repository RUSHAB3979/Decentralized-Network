"""One live session on this machine, from claim to proven clean-up.

Order matters, and is the reason this file exists:

    claimed -> application started -> window found -> media process started
    -> offer sent -> player connected -> ... -> media stopped
    -> application's whole process tree gone -> "ended, cleaned" reported

The report comes last and says what was observed. If the machine loses power
half way, nothing is reported, the lease lapses, and the orchestrator asks for
the clean-up before it offers this machine anything else.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from agent import identity
from agent.core import meter
from agent.core.lease import Lease, LeaseKeeper
from agent.sessions import launcher, profiles

ROOT = Path(__file__).resolve().parents[2]
# The first run on a PC also has to index a few hundred GStreamer files.
PROBE_TIMEOUT_S = 180.0
WINDOW_TIMEOUT_S = 60.0
REQUEST_TIMEOUT_S = 10.0
RENEW_EVERY_S = 5.0
MAX_STREAM_STARTS = 12
REPORT_ATTEMPTS = 6


@dataclass(frozen=True)
class Capability:
    encoder: str | None = None
    titles: tuple[str, ...] = ()


_encoder: str | None = None
_captures = False  # one program's window and sound, apart from the rest of the PC


def _stream_command() -> list[str] | None:
    if getattr(sys, "frozen", False):
        # A folder of its own beside the app, for owners who want live sessions.
        # The app unpacks itself at every start and this is several times larger.
        packaged = Path(sys.executable).with_name("GPUStream") / "GPUStream.exe"
        return [str(packaged)] if packaged.is_file() else None
    # SESSION_PYTHON is for systems where GStreamer's bindings belong to a
    # different interpreter than the agent's (most Linux distributions).
    return [os.getenv("SESSION_PYTHON") or sys.executable, "-m", "agent.sessions.stream"]


def probe() -> None:
    """Find out, once, whether this machine can encode a stream. Slow."""
    global _encoder, _captures
    command = _stream_command()
    if command is None:
        print("[sessions] no GPUStream folder beside this app; live sessions are off")
        return
    try:
        process = launcher.Contained([*command, "--probe"], ROOT, stdout=subprocess.PIPE, text=True)
    except launcher.LaunchError as exc:
        print(f"[sessions] cannot check for a video encoder: {exc}")
        return
    try:
        output, _none = process.process.communicate(timeout=PROBE_TIMEOUT_S)
        found = json.loads(output.strip().splitlines()[-1])
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        print("[sessions] the video encoder check did not finish")
        return
    finally:
        process.stop()
    if found["encoder"] and (found["hardware"] or sys.platform != "win32"):
        # Encoding in software on a gaming PC takes the CPU from the game.
        _encoder, _captures = found["encoder"], bool(found.get("capture"))
    print(f"[sessions] video encoder: {_encoder or 'none, live sessions are off'}")
    if _encoder and not _captures:
        print("[sessions] one program cannot be captured here; offering the stream test only")


def capability() -> Capability:
    """What this machine can host right now. Never blocks."""
    if _encoder is None:
        return Capability()
    titles = profiles.load()
    if not _captures:
        titles = {k: v for k, v in titles.items() if v.executable is None}
    return Capability(_encoder, tuple(sorted(titles))[:100])


class _Media:
    """The stream.py process, and its events as they arrive."""

    def __init__(self, start: dict, events: queue.Queue, number: int) -> None:
        self.window = start["source"].get("window")
        self.number = number
        log = identity.state_dir() / "stream.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("w", encoding="utf-8") as errors:
            self._tree = launcher.Contained(
                _stream_command(), ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                text=True, encoding="utf-8", bufsize=1,
            )
        threading.Thread(target=self._read, args=(events,), name="stream-events", daemon=True).start()
        self.send(start)

    def _read(self, events: queue.Queue) -> None:
        for line in self._tree.process.stdout:
            try:
                events.put((self.number, json.loads(line)))
            except ValueError:
                continue
        events.put((self.number, {"type": "exited"}))

    def send(self, message: dict) -> None:
        try:
            self._tree.process.stdin.write(json.dumps(message) + "\n")
            self._tree.process.stdin.flush()
        except (OSError, ValueError):
            pass  # It has exited; the reader reports that.

    def stop(self) -> bool:
        """Ask first, so held keys are released, then make sure."""
        self.send({"type": "stop"})
        try:
            self._tree.process.stdin.close()
        except OSError:
            pass
        try:
            self._tree.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            print("[sessions] the stream did not stop when asked; ending it")
        return self._tree.stop()


class SessionHost:
    """Runs sessions one at a time for one enrolled machine."""

    def __init__(self, base_url: str, node_id: str, token: Callable[[], str | None]) -> None:
        self._base_url, self._node_id, self._token = base_url, node_id, token
        # Anything that would not die. While this is not empty the machine is
        # not clean, whatever session is being asked about.
        self._stuck: list[launcher.Contained | _Media] = []
        self.active = False

    def _request(self, client: httpx.Client, method: str, path: str, *, timeout: float = REQUEST_TIMEOUT_S,
                 body: dict | None = None, **params: object) -> httpx.Response:
        token = self._token()
        if not token:
            raise httpx.TransportError("this machine is not enrolled")
        return client.request(
            method, f"{self._base_url}{path}", params={"node_id": self._node_id, **params}, json=body,
            headers={"Authorization": f"Bearer {token}"}, follow_redirects=False, timeout=timeout,
        )

    # ------------------------------------------------------------------- running

    def run(self, offer: dict, asked_at: float, stop: threading.Event) -> str:
        """Host one session. Returns why it ended. Blocks until it is cleaned up."""
        self.active = True
        try:
            with httpx.Client() as client:
                return _Run(self, client, offer, asked_at, stop).go()
        finally:
            self.active = False

    def recover(self, session_ids: list[str]) -> None:
        """Answer for sessions this machine never finished reporting.

        After a crash or a power cut nothing can be left: Windows ends every
        contained process when this app's handles close. What can be left is a
        process that refused to die while the app kept running.
        """
        self._stuck = [item for item in self._stuck if not item.stop()]
        with httpx.Client() as client:
            for session_id in session_ids:
                print(f"[sessions] confirming {session_id} is over; clean: {not self._stuck}")
                self.report_ended(client, session_id, "recovered", attempts=1)

    def keep_stuck(self, item: launcher.Contained | _Media) -> None:
        print("[sessions] a process would not stop; this machine takes no more sessions")
        self._stuck.append(item)

    def report_ended(self, client: httpx.Client, session_id: str, reason: str, attempts: int) -> bool:
        """Safe to repeat: the orchestrator keeps the first answer."""
        for attempt in range(attempts):
            if attempt:
                time.sleep(min(2.0**attempt, 10.0))
            try:
                reply = self._request(
                    client, "POST", f"/providers/sessions/{session_id}/ended",
                    body={"reason": reason, "cleaned": not self._stuck},
                )
            except (httpx.HTTPError, OSError) as exc:
                print(f"[sessions] could not report the end of {session_id}: {type(exc).__name__}")
                continue
            if reply.status_code < 500:
                return reply.is_success
        return False


class _Run:
    """The state of one session while it is on this machine."""

    def __init__(self, host: SessionHost, client: httpx.Client, offer: dict, asked_at: float,
                 stop: threading.Event) -> None:
        self.host, self.client, self.offer, self.stop = host, client, offer, stop
        self.session_id = offer["session_id"]
        self.path = f"/providers/sessions/{self.session_id}/signals"
        self.lease = Lease.starting("session", self.session_id, float(offer["expires_in_s"]), asked_at)
        self.events: queue.Queue[tuple[int, dict]] = queue.Queue()
        self.media: _Media | None = None
        self.application: launcher.Contained | None = None
        self.starts = 0
        self.connected = False
        self.worked = False  # whether the current stream ever reached the player
        self.connected_s, self._since = 0.0, None
        self.stats: dict = {}
        self.reason: str | None = None
        self.over = threading.Event()

    def end(self, reason: str) -> None:
        if self.reason is None:
            self.reason = reason
        self.over.set()

    def go(self) -> str:
        started = time.monotonic()
        self.keeper = keeper = LeaseKeeper(
            lambda path, timeout, body: self.host._request(self.client, "POST", path, timeout=timeout, body=body),
            self.lease, on_lost=lambda: self.end("lease_lost"), on_renewed=self._renewed,
            report=lambda: {"connected": self.connected, **({"stats": self.stats} if self.stats else {})},
            interval_s=RENEW_EVERY_S,
        )
        try:
            with keeper:
                profile = profiles.load().get(self.offer["title_id"])
                if profile is None:
                    self.end("not_installed")
                elif profile.executable is None:
                    self._start_media({"kind": "test"})
                else:
                    self.application = launcher.launch(profile)
                threading.Thread(target=self._read_inbox, name="session-inbox", daemon=True).start()
                while self.reason is None:
                    self._step(started)
        except launcher.LaunchError as exc:
            print(f"[sessions] {exc}")
            self.end("could_not_start")
        except Exception as exc:  # noqa: BLE001 -- whatever broke, the clean-up below must run and be reported
            print(f"[sessions] stopped by an unexpected {type(exc).__name__}: {exc}")
            self.end("host_error")
        finally:
            self.over.set()
            self._clean_up()
        return self.reason

    def _step(self, started: float) -> None:
        if self.stop.is_set():
            self.end("host_stopped")
            return
        self._watch_application(started)
        try:
            number, event = self.events.get(timeout=0.25)
        except queue.Empty:
            return
        if number in (0, self.starts):  # 0 is the inbox; others are old streams
            self._handle(event)

    def _watch_application(self, started: float) -> None:
        if self.application is None or self.reason:
            return
        if not self.application.running():
            self.end("application_closed")
            return
        windows = self.application.windows()
        if windows and (self.media is None or self.media.window not in [w for w, _pid in windows]):
            # First window, or a launcher that has been replaced by its game.
            window, pid = windows[0]
            self._start_media({"kind": "window", "window": window, "pid": pid})
        elif self.media is None and time.monotonic() - started > WINDOW_TIMEOUT_S:
            self.end("no_window")

    def _start_media(self, source: dict) -> None:
        self._set_connected(False)
        if self.media and not self.media.stop():
            self.host.keep_stuck(self.media)
            self.media = None
            self.end("host_error")
            return
        self.media = None
        if self.starts >= MAX_STREAM_STARTS:
            self.end("too_many_restarts")
            return
        self.starts += 1
        self.worked = False
        self.source = source
        self.media = _Media(
            {
                "type": "start", "source": source, "encoder": capability().encoder,
                "ice_policy": self.offer["ice_policy"], "ice_servers": self.offer["ice_servers"],
                **json.loads(os.getenv("SESSION_VIDEO") or "{}"),
            },
            self.events, self.starts,
        )

    def _handle(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "offer":
            self._send({"kind": "offer", "sdp": event["sdp"]})
        elif kind == "candidate":
            self._send({k: event[k] for k in ("candidate", "sdp_mline_index")} | {"kind": "candidate"})
        elif kind == "connection":
            self._set_connected(event["state"] == "connected")
            self.worked = self.worked or self.connected
            self.keeper.renew_now()
            print(f"[sessions] {self.session_id}: {event['state']}")
        elif kind == "stats":
            self.stats = {k: v for k, v in event.items() if k != "type" and v is not None}
            self.stats["encoder"] = capability().encoder
        elif kind == "bye":
            self.end("player_ended")
        elif kind in ("error", "exited"):
            print(f"[sessions] the stream stopped: {event.get('detail', 'its process exited')}")
            if self.worked:
                # Usually the player's side vanishing: a reload, a closed lid.
                # The application is still running, so offer a new stream. The
                # orchestrator ends the session if nobody takes it.
                self._start_media(self.source)
            else:
                self.end("stream_failed")
        elif kind == "inbox":
            for signal in event["signals"]:
                if signal["kind"] == "restart":
                    if self.media:
                        self._start_media(self.source)
                elif self.media:
                    self.media.send({"type": signal["kind"], **{k: v for k, v in signal.items() if k != "kind"}})

    def _set_connected(self, connected: bool) -> None:
        if self._since is not None:
            self.connected_s += time.monotonic() - self._since
        self._since = time.monotonic() if connected else None
        self.connected = connected

    # ------------------------------------------------------------------- messages

    def _renewed(self, body: dict) -> None:
        if body.get("end"):
            self.end(body.get("reason") or "host_stopped")

    def _send(self, body: dict) -> None:
        """Deliver one connection message, retrying.

        A repeat after a lost reply can deliver twice. Both kinds are harmless
        doubled: the page ignores an offer it already has, and WebRTC ignores a
        candidate it already knows.
        """
        for attempt in range(4):
            try:
                reply = self.host._request(self.client, "POST", self.path, body=body)
            except (httpx.HTTPError, OSError) as exc:
                print(f"[sessions] a connection message was not delivered: {type(exc).__name__}")
            else:
                if reply.is_success:
                    return
                print(f"[sessions] the server refused a {body['kind']}: HTTP {reply.status_code}")
                if reply.status_code < 500:
                    return  # Asking again would get the same answer.
            if self.over.wait(1 + attempt):
                return

    def _read_inbox(self) -> None:
        after = 0
        while not self.over.wait(2.0 if self.connected else 0.5):
            try:
                reply = self.host._request(self.client, "GET", self.path, after=after)
                reply.raise_for_status()
                body = reply.json()
            except (httpx.HTTPError, OSError, ValueError):
                continue  # The lease decides whether the session is still ours.
            after = body["cursor"]
            if body["signals"]:
                self.events.put((0, {"type": "inbox", "signals": body["signals"]}))

    # ------------------------------------------------------------------- clean-up

    def _clean_up(self) -> None:
        self._set_connected(False)
        # The stream first: it lets go of any key the player was holding while
        # the application is still there to notice.
        for item in (self.media, self.application):
            if item is not None and not item.stop():
                self.host.keep_stuck(item)
        usage = meter.Usage("session", self.session_id, gpu_ms=round(self.connected_s * 1000))
        meter.save(usage)
        quitting = self.stop.is_set()
        if self.host.report_ended(self.client, self.session_id, self.reason, 1 if quitting else REPORT_ATTEMPTS):
            meter.confirm(usage)
