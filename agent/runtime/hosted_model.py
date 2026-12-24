"""Run one model for one customer in this machine's Ollama.

The owner decides whether this happens at all: MODEL_SPACE_GB is how much disk
they offer, and nothing is downloaded while it is not set.

Three things here can be wrong without any error, so each is checked:

- The name leads to other weights than the reviewed ones. The digest is compared
  after the download, before anything is loaded.
- The model does not fit on the graphics card. Ollama then runs part of it on
  the processor and answers correctly, only many times slower.
- A download breaks off. Ollama reports that inside a reply that says HTTP 200.

Models the owner installed are used but never replaced or deleted. A model
downloaded here is written down first and deleted afterwards, also after a crash.
Ollama's own delete does not cover a download that was broken off, so the parts
of a model are written down too, and what is left of them is deleted here.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from agent import identity

# Longer than the pause between two touches, short enough that a model does not
# stay in graphics memory if this program dies.
KEEP_ALIVE = "5m"
TOUCH_EVERY_S = 60.0
LOAD_TIMEOUT_S = 600.0
# The longest silence during a download.
STALL_TIMEOUT_S = 120.0
# Never fill the owner's disk to the end, whatever they offered.
RESERVE_MB = 10 * 1024
PART = re.compile(r"sha256:[0-9a-f]{64}")


class HostingError(RuntimeError):
    """This machine cannot run the model. `reason` is what the server is told."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


class Stopped(Exception):
    """Told to stop while preparing. The message is the reason."""


def _models_dir() -> Path:
    configured = os.getenv("OLLAMA_MODELS")
    return Path(configured) if configured else Path.home() / ".ollama" / "models"


def _existing(path: Path) -> Path:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def space_mb() -> int:
    """Disk space for customers' models that is offered and really free."""
    try:
        offered = int(float(os.getenv("MODEL_SPACE_GB") or 0) * 1024)
        if offered <= 0:
            return 0
        free = shutil.disk_usage(_existing(_models_dir())).free // 1024**2 - RESERVE_MB
    except (ValueError, OverflowError, OSError):
        return 0
    return max(0, min(offered, free))


def _record() -> Path:
    return identity.state_dir() / "downloaded_models.json"


def _downloaded() -> dict[str, list[str]]:
    """The models this program downloaded, and the digests of their parts."""
    try:
        found = json.loads(_record().read_text(encoding="utf-8"))
        return {str(name): [str(part) for part in parts] for name, parts in found.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _write(names: dict[str, list[str]]) -> None:
    path = _record()
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(names), encoding="utf-8")
    draft.replace(path)


def _delete(client: httpx.Client, host: str, model: str) -> bool:
    """Delete a model this program downloaded. False if it may still be there."""
    try:
        reply = client.request("DELETE", f"{host}/api/delete", json={"model": model}, timeout=60)
    except httpx.HTTPError:
        return False
    if reply.status_code not in (200, 404):
        return False
    known = _downloaded()
    for part in known.get(model, []):
        if not PART.fullmatch(part):
            continue
        for path in (_models_dir() / "blobs").glob(f"{part.replace(':', '-')}-partial*"):
            try:
                path.unlink(missing_ok=True)
            except OSError:  # Windows, while Ollama still has it open
                return False
    known.pop(model, None)
    _write(known)
    return True


def clean_leftovers(host: str) -> bool:
    """Delete what a crash left behind. True once there is nothing left."""
    names = _downloaded()
    if not names:
        return True
    with httpx.Client() as client:
        return all([_delete(client, host, name) for name in names])


class HostedModel:
    def __init__(self, host: str, offer: dict, client: httpx.Client | None = None) -> None:
        self._host = host
        self._model, self._digest = offer["model"], offer["digest"]
        self._size, self._embeds = int(offer["size_bytes"]), offer["kind"] == "embedding"
        self._needs_gpu = bool(offer["needs_gpu"])
        self._client = client or httpx.Client()
        self._touched = 0.0

    def prepare(self, report: dict, why_stop: Callable[[], str | None]) -> None:
        """Download, check and load. Fills `report` as it goes."""
        digest = self._installed_digest()
        if digest is None:
            self._download(report, why_stop)
            digest = self._installed_digest()
            if digest != self._digest:
                raise HostingError("model_changed", f"{self._model} is now {digest}, not the reviewed {self._digest}")
        elif digest != self._digest:
            raise HostingError("other_version_installed", f"the owner has another version of {self._model}")
        self._check(why_stop)
        report.update(phase="loading", percent=0)
        self._load()
        self._check_it_fits()
        self._check(why_stop)
        report.update(phase="ready", percent=100)

    @staticmethod
    def _check(why_stop: Callable[[], str | None]) -> None:
        if reason := why_stop():
            raise Stopped(reason)

    def _installed_digest(self) -> str | None:
        reply = self._client.get(f"{self._host}/api/tags", timeout=30)
        reply.raise_for_status()
        for item in reply.json().get("models") or []:
            if item.get("name") == self._model:
                return str(item.get("digest") or "").removeprefix("sha256:")
        return None

    def _download(self, report: dict, why_stop: Callable[[], str | None]) -> None:
        if space_mb() * 1024**2 < self._size:
            raise HostingError("not_enough_space", f"{self._model} needs {self._size // 1024**2} MB")
        # Written down before the first byte, so a crash cannot leave it behind.
        _write({**_downloaded(), self._model: []})
        parts: dict[str, tuple[int, int]] = {}
        finished = False
        try:
            with self._client.stream(
                "POST", f"{self._host}/api/pull", json={"model": self._model, "stream": True},
                timeout=httpx.Timeout(30, read=STALL_TIMEOUT_S),
            ) as reply:
                reply.raise_for_status()
                for line in reply.iter_lines():
                    self._check(why_stop)
                    if not line.strip():
                        continue
                    news = json.loads(line)
                    if news.get("error"):
                        raise HostingError("download_failed", str(news["error"])[:200])
                    finished = news.get("status") == "success"
                    if news.get("digest"):
                        if news["digest"] not in parts:
                            _write({**_downloaded(), self._model: [*parts, news["digest"]]})
                        parts[news["digest"]] = (int(news.get("completed") or 0), int(news.get("total") or 0))
                        # Stop before the disk is full, not after.
                        if sum(total for _, total in parts.values()) > self._size * 1.05 + 1024**2:
                            raise HostingError("model_changed", f"{self._model} is larger than the reviewed one")
                        done = sum(completed for completed, _ in parts.values())
                        report["percent"] = min(99, done * 100 // self._size)
        except (httpx.HTTPError, ValueError) as exc:
            raise HostingError("download_failed", f"{type(exc).__name__}: {exc}") from exc
        if not finished:
            raise HostingError("download_failed", "the download ended early")

    def _load(self) -> None:
        """Load the model, or keep a loaded one from being unloaded."""
        # Both calls load without producing anything a customer would see.
        path, body = ("embed", {"input": "ready"}) if self._embeds else ("generate", {})
        reply = self._client.post(
            f"{self._host}/api/{path}", json={"model": self._model, "keep_alive": KEEP_ALIVE, "stream": False, **body},
            timeout=LOAD_TIMEOUT_S,
        )
        if reply.status_code != 200:
            text = reply.text[:300]
            raise HostingError("does_not_fit" if "memory" in text.lower() else "runtime_error", text)
        self._touched = time.monotonic()

    def _check_it_fits(self) -> None:
        reply = self._client.get(f"{self._host}/api/ps", timeout=30)
        reply.raise_for_status()
        loaded = next((m for m in reply.json().get("models") or [] if m.get("name") == self._model), None)
        if loaded is None:
            raise HostingError("runtime_error", "Ollama says it loaded the model, but does not list it")
        size, on_card = int(loaded.get("size") or 0), int(loaded.get("size_vram") or 0)
        if self._needs_gpu and on_card < size:
            raise HostingError("does_not_fit", f"only {on_card // 1024**2} of {size // 1024**2} MB is on the graphics card")

    def keep_loaded(self) -> None:
        """Call often. Raises when the model can no longer be used here."""
        if time.monotonic() - self._touched >= TOUCH_EVERY_S:
            self._load()

    def close(self) -> None:
        """Free the graphics memory and the disk space. Never raises."""
        try:
            self._client.post(f"{self._host}/api/generate", json={"model": self._model, "keep_alive": 0}, timeout=30)
        except httpx.HTTPError as exc:
            print(f"[model] could not unload {self._model}: {type(exc).__name__}")
        try:
            if self._model in _downloaded() and not _delete(self._client, self._host, self._model):
                print(f"[model] could not delete {self._model}; trying again at the next start")
        except OSError as exc:
            print(f"[model] could not update the list of downloaded models: {exc}")
        self._client.close()
