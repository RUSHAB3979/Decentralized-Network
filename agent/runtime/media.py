"""Convert one customer video, or join rendered frames into one, with FFmpeg.

The file is a stranger's, and FFmpeg will follow references inside a file to
other files. A playlist renamed to .mp4 could otherwise read this machine's
documents and hand them back as "video". So the formats are an allow-list with
no playlist types in it, and the only protocol allowed is a plain local file.

This is not a sandbox. A bug in FFmpeg's own decoders is still a bug on this
machine, which is why media work needs the same owner approval as rendering.

Upscaling runs a small neural network, ArtCNN (MIT licence, its text is in the
file), on the graphics card through FFmpeg's libplacebo filter. When a network
does not run, that filter still delivers a video of the right size, only plainly
stretched. So upscales() compares pictures with and without the network before
this machine offers it, and a job fails if the filter reports any problem.

The command is built here from a preset name. Nothing the server or customer
sends becomes a command-line argument.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from functools import cache
from pathlib import Path

import httpx

from agent import winproc
from agent.runtime import blender
from agent.sessions.launcher import Contained, LaunchError

PROBE_TIMEOUT_S = 30.0
# The driver compiles the network the first time, which can take a while.
UPSCALE_PROBE_TIMEOUT_S = 120.0
TIMEOUT_S = 6 * 60 * 60.0
MAX_OUTPUT_BYTES = 2 * 1024 * 1024 * 1024  # The orchestrator refuses more.
SAFE_INPUT = [
    "-protocol_whitelist", "file",
    "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,flv,asf,mxf",
]
# (codec family, longest edge limits)
PRESETS = {
    "mp4-1080p": ("h264", 1920, 1080),
    "mp4-720p": ("h264", 1280, 720),
    "hevc-1080p": ("hevc", 1920, 1080),
}
UPSCALE = "upscale-2x"
UPSCALER = Path(__file__).with_name("ArtCNN_C4F16.glsl")
# Twice this is the largest picture the hardware H.264 encoders take.
UPSCALE_MAX_EDGES = (2048, 1152)
# Vulkan also "works" on these, at a few frames a minute.
SOFTWARE_VULKAN = ("llvmpipe", "lavapipe", "swiftshader", "basic render")
JOIN_SPEEDS = {"join-24": 24, "join-25": 25, "join-30": 30, "join-60": 60}
MAX_FRAMES = 2_000  # The orchestrator's own limit for one render.
PNG = b"\x89PNG\r\n\x1a\n"
QUALITY = {
    "h264_nvenc": ["-preset", "p5", "-rc", "vbr", "-cq", "23", "-b:v", "0"],
    "hevc_nvenc": ["-preset", "p5", "-rc", "vbr", "-cq", "26", "-b:v", "0", "-tag:v", "hvc1"],
    "libx264": ["-preset", "medium", "-crf", "21"],
    "libx265": ["-preset", "medium", "-crf", "24", "-tag:v", "hvc1"],
}


class MediaError(RuntimeError):
    """The file could not be converted."""


class AlreadyLarge(MediaError):
    """The video is too large to double. The customer sees this name's text."""


def tools() -> tuple[Path, Path] | None:
    """FFmpeg and its companion ffprobe, or None. FFMPEG_PATH overrides PATH."""
    configured = os.getenv("FFMPEG_PATH")
    found = Path(configured) if configured else shutil.which("ffmpeg")
    if not found or not Path(found).is_file():
        return None
    ffmpeg = Path(found)
    ffprobe = ffmpeg.with_name("ffprobe" + ffmpeg.suffix)
    return (ffmpeg, ffprobe) if ffprobe.is_file() else None


@cache
def encoder(ffmpeg: Path, family: str) -> str | None:
    """The first encoder that really encodes here.

    FFmpeg lists NVENC on machines with no NVIDIA card, so each candidate has
    to produce a few frames before it is believed.
    """
    software = {"h264": "libx264", "hevc": "libx265"}[family]
    for name in (f"{family}_nvenc", software):
        command = [
            str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi",
            "-i", "testsrc2=size=320x240:rate=30", "-frames:v", "5", "-c:v", name, "-f", "null", "-",
        ]
        try:
            if winproc.run(command, timeout=PROBE_TIMEOUT_S, check=False).returncode == 0:
                return name
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def available() -> bool:
    found = tools()
    return bool(found and encoder(found[0], "h264") and encoder(found[0], "hevc"))


def _upscale_filter(network: str | None) -> str:
    """Double the size. `network` is a file name in FFmpeg's working directory.

    A bare name on purpose: a Windows path has colons and backslashes, which
    mean something else inside a filter.
    """
    return (
        # The network works on brightness, so a picture stored as RGB would skip it.
        "format=yuv420p|yuv422p|yuv444p|yuv420p10|yuv422p10|yuv444p10,"
        "libplacebo=w=iw*2:h=ih*2"
        + (f":custom_shader_path={network}" if network else "")
        + ":colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv:format=yuv420p"
    )


@cache
def upscales(ffmpeg: Path) -> bool:
    """Whether the network really runs here, on a real graphics card."""
    pictures = []
    with tempfile.TemporaryDirectory(prefix="gpu-provider-media-") as folder:
        try:
            shutil.copyfile(UPSCALER, Path(folder) / UPSCALER.name)
            for network in (UPSCALER.name, None):
                done = subprocess.run(
                    [str(ffmpeg), "-hide_banner", "-nostdin", "-v", "verbose", "-f", "lavfi",
                     "-i", "testsrc2=size=320x180:rate=1", "-frames:v", "1", "-vf", _upscale_filter(network),
                     "-f", "rawvideo", "-"],
                    cwd=folder, capture_output=True, timeout=UPSCALE_PROBE_TIMEOUT_S, check=False,
                    creationflags=winproc.CREATE_NO_WINDOW,
                )
                log = done.stderr.decode("utf-8", "replace").lower()
                if done.returncode != 0 or any(name in log for name in SOFTWARE_VULKAN):
                    return False
                pictures.append(done.stdout)
        except (OSError, subprocess.SubprocessError):
            return False
    return len(pictures[0]) == 640 * 360 * 3 // 2 and pictures[0] != pictures[1]


def picture_size(ffprobe: Path, path: Path) -> tuple[int, int]:
    argv = [
        str(ffprobe), "-v", "error", *SAFE_INPUT, "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "json", str(path),
    ]
    try:
        found = json.loads(winproc.run(argv, timeout=PROBE_TIMEOUT_S, check=False).stdout or "{}")["streams"][0]
        return int(found["width"]), int(found["height"])
    except (OSError, subprocess.SubprocessError, KeyError, IndexError, ValueError) as exc:
        raise MediaError("the size of the picture could not be read") from exc


def inspect(ffprobe: Path, path: Path, *, untrusted: bool) -> tuple[float, bool]:
    """How long a file plays, and whether it has a picture."""
    command = [
        str(ffprobe), "-v", "error", *(SAFE_INPUT if untrusted else []),
        "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(path),
    ]
    try:
        done = winproc.run(command, timeout=PROBE_TIMEOUT_S, check=False)
        found = json.loads(done.stdout or "{}")
        seconds = float(found.get("format", {}).get("duration") or 0)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise MediaError(f"the file could not be read: {type(exc).__name__}") from exc
    if done.returncode != 0:
        raise MediaError("the file is not a video this machine accepts")
    return seconds, any(s.get("codec_type") == "video" for s in found.get("streams", []))


def _codec(ffmpeg: Path, family: str) -> str:
    codec = encoder(ffmpeg, family)
    if codec is None:
        raise MediaError(f"no working {family} encoder")
    return codec


def _fit(wide: int, high: int, colour: str = "") -> str:
    """Shrink to these limits, never enlarge. Portrait gets them on their side."""
    return (
        f"scale=w='min(iw,if(gte(iw,ih),{wide},{high}))':h='min(ih,if(gte(iw,ih),{high},{wide}))'"
        f":force_original_aspect_ratio=decrease:force_divisible_by=2{colour},format=yuv420p"
    )


def join_command(ffmpeg: Path, folder: Path, output: Path, preset: str) -> list[str]:
    if preset not in JOIN_SPEEDS:
        raise MediaError("this machine does not know that preset")
    codec = _codec(ffmpeg, "h264")
    # Without the bt709 parts the file does not say how its colours were
    # stored, and players guess: the video looks slightly wrong, never broken.
    fit = _fit(3840, 2160, ":out_color_matrix=bt709:out_range=tv")
    return [
        str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file",
        "-f", "image2", "-framerate", str(JOIN_SPEEDS[preset]), "-start_number", "0", "-c:v", "png",
        "-i", str(folder / "%06d.png"), "-map_metadata", "-1", "-vf", fit,
        "-c:v", codec, *QUALITY[codec], "-an",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-movflags", "+faststart", "-fs", str(MAX_OUTPUT_BYTES), "-f", "mp4", str(output),
    ]


def count_pictures(ffprobe: Path, path: Path) -> int:
    argv = [
        str(ffprobe), "-v", "error", "-select_streams", "v:0", "-count_packets",
        "-show_entries", "stream=nb_read_packets", "-of", "json", str(path),
    ]
    try:
        done = winproc.run(argv, timeout=PROBE_TIMEOUT_S, check=False)
        return int(json.loads(done.stdout or "{}")["streams"][0]["nb_read_packets"])
    except (OSError, subprocess.SubprocessError, KeyError, IndexError, ValueError) as exc:
        raise MediaError("the finished video could not be read") from exc


def command(ffmpeg: Path, source: Path, output: Path, preset: str) -> list[str]:
    if preset == UPSCALE:
        codec, fit = _codec(ffmpeg, "h264"), _upscale_filter(UPSCALER.name)
    elif preset in PRESETS:
        family, wide, high = PRESETS[preset]
        codec, fit = _codec(ffmpeg, family), _fit(wide, high)
    else:
        raise MediaError("this machine does not know that preset")
    return [
        str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-y", *SAFE_INPUT, "-i", str(source),
        "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1", "-vf", fit,
        "-c:v", codec, *QUALITY[codec], "-c:a", "aac", "-b:a", "160k", "-ac", "2",
        "-movflags", "+faststart", "-fs", str(MAX_OUTPUT_BYTES), "-f", "mp4", str(output),
    ]


def _download(client: httpx.Client, url: str, path: Path, size: int = 0) -> int:
    """Fetch one file. `size` is what was fetched before it; returns the new total."""
    with client.stream("GET", url, timeout=blender.DOWNLOAD_TIMEOUT_S) as response, path.open("wb") as file:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > blender.MAX_SOURCE_BYTES:
                raise MediaError("the source file is over the size limit")
            file.write(chunk)
    return size


def _upload(client: httpx.Client, output_url: str | Callable[[], str], output: Path) -> int:
    size = output.stat().st_size
    client.put(
        output_url() if callable(output_url) else output_url, content=blender._file_chunks(output),
        headers={"Content-Length": str(size)}, timeout=blender.UPLOAD_TIMEOUT_S,
    ).raise_for_status()
    return size


def _run(argv: list[str], work: Path, cancel: threading.Event | None) -> None:
    log_path = work / "ffmpeg.log"
    with log_path.open("wb") as log:
        try:
            program = Contained(argv, work, stderr=log)
        except LaunchError as exc:
            raise MediaError(str(exc)) from exc
        problem, started = None, time.monotonic()
        while program.process.poll() is None:
            if cancel is not None and cancel.is_set():
                problem = "the job is no longer assigned to this machine"
            elif time.monotonic() - started > TIMEOUT_S:
                problem = "the conversion took too long"
            if problem:
                break
            time.sleep(0.2)
        code = program.process.poll()
        if not program.stop():
            raise MediaError("FFmpeg could not be stopped")
    if problem:
        raise MediaError(problem)
    if code != 0:
        raise MediaError(f"FFmpeg exited with code {code}: {blender._last_log_line(log_path)[:300]}")


def transcode(
    preset: str, source_url: str, output_url: str | Callable[[], str], *,
    cancel: threading.Event | None = None, storage: httpx.Client | None = None,
) -> tuple[int, float]:
    """Download, convert and upload. Returns (bytes uploaded, seconds spent converting)."""
    found = tools()
    if not found:
        raise MediaError("FFmpeg is not installed")
    ffmpeg, ffprobe = found
    work = Path(tempfile.mkdtemp(prefix="gpu-provider-media-"))
    client = storage or httpx.Client()
    try:
        source, output = work / "source", work / "output.mp4"
        _download(client, source_url, source)
        expected, has_picture = inspect(ffprobe, source, untrusted=True)
        if not has_picture:
            raise MediaError("the file has no video in it")
        argv = command(ffmpeg, source, output, preset)
        if preset == UPSCALE:
            if not upscales(ffmpeg):
                raise MediaError("this machine cannot upscale")
            edges = picture_size(ffprobe, source)
            if max(edges) > UPSCALE_MAX_EDGES[0] or min(edges) > UPSCALE_MAX_EDGES[1]:
                raise AlreadyLarge(f"the video is already {edges[0]}x{edges[1]}")
            shutil.copyfile(UPSCALER, work / UPSCALER.name)
        started = time.monotonic()
        _run(argv, work, cancel)
        seconds = time.monotonic() - started
        if preset == UPSCALE and "libplacebo" in (work / "ffmpeg.log").read_text("utf-8", "replace"):
            raise MediaError(f"the network did not run: {blender._last_log_line(work / 'ffmpeg.log')[:300]}")
        # FFmpeg exits 0 on a damaged file it gave up on halfway, and when it
        # reaches the size limit. Both look like success until someone watches.
        got, _ = inspect(ffprobe, output, untrusted=False)
        if got <= 0 or expected - got > max(1.0, expected * 0.02):
            raise MediaError(f"the result plays for {got:.1f}s but the original for {expected:.1f}s")
        return _upload(client, output_url, output), seconds
    finally:
        if storage is None:
            client.close()
        blender._remove_work_dir(work)


def join(
    preset: str, frame_urls: list[str], output_url: str | Callable[[], str], *,
    cancel: threading.Event | None = None, storage: httpx.Client | None = None,
) -> tuple[int, float]:
    """Turn rendered PNG frames into one MP4. Returns (bytes uploaded, seconds spent encoding).

    The frames are numbered here, in the order given. FFmpeg stops without an
    error at the first missing number, so the original numbers are not used.
    """
    found = tools()
    if not found:
        raise MediaError("FFmpeg is not installed")
    if not 1 <= len(frame_urls) <= MAX_FRAMES:
        raise MediaError("a video needs between 1 and 2000 frames")
    ffmpeg, ffprobe = found
    work = Path(tempfile.mkdtemp(prefix="gpu-provider-media-"))
    client = storage or httpx.Client()
    try:
        output, total = work / "output.mp4", 0
        argv = join_command(ffmpeg, work, output, preset)
        for number, url in enumerate(frame_urls):
            if cancel is not None and cancel.is_set():
                raise MediaError("the job is no longer assigned to this machine")
            path = work / f"{number:06d}.png"
            total = _download(client, url, path, total)
            with path.open("rb") as file:
                if file.read(len(PNG)) != PNG:
                    raise MediaError(f"frame {number + 1} is not a PNG picture")
        started = time.monotonic()
        _run(argv, work, cancel)
        seconds = time.monotonic() - started
        # A damaged picture is dropped and FFmpeg still exits 0.
        pictures = count_pictures(ffprobe, output)
        if pictures != len(frame_urls):
            raise MediaError(f"the video has {pictures} pictures but the render has {len(frame_urls)}")
        return _upload(client, output_url, output), seconds
    finally:
        if storage is None:
            client.close()
        blender._remove_work_dir(work)
