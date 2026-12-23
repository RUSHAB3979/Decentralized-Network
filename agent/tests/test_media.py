"""Video conversion against the real FFmpeg, including files built to misbehave."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time

import httpx
import pytest

from agent.runtime import media

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(not FFMPEG or not shutil.which("ffprobe"), reason="FFmpeg is not installed")


@pytest.fixture(autouse=True)
def _real_ffmpeg(_no_real_ffmpeg, monkeypatch):
    monkeypatch.setenv("FFMPEG_PATH", FFMPEG)


def clip(path, *extra, size="1280x720", seconds=2):
    subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=10:duration={seconds}",
         "-c:v", "libx264", "-preset", "ultrafast", *extra, str(path)], check=True, timeout=30,
    )
    return path.read_bytes()


def convert(source: bytes, preset="mp4-720p", **options):
    """Returns (what was uploaded, or None; the call's own result)."""
    sent = []

    def storage(request):
        if request.method == "GET":
            return httpx.Response(200, content=source)
        sent.append(request.read())
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(storage)) as client:
        result = media.transcode(preset, "https://s.test/in", "https://s.test/out", storage=client, **options)
    return sent[0], result


def shape(tmp_path, data):
    path = tmp_path / "result.mp4"
    path.write_bytes(data)
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return done.stdout.strip()


@pytest.mark.parametrize(("size", "preset", "expected"), [
    ("1920x1080", "mp4-720p", "h264,1280,720"),
    ("1080x1920", "mp4-720p", "h264,720,1280"),
    ("320x240", "mp4-1080p", "h264,320,240"),
    ("640x360", "hevc-1080p", "hevc,640,360"),
])
def test_a_video_is_fitted_and_never_enlarged(tmp_path, size, preset, expected):
    sent, (size_bytes, seconds) = convert(clip(tmp_path / "in.mp4", size=size), preset)
    assert shape(tmp_path, sent) == expected
    assert size_bytes == len(sent) and seconds > 0 and sent[4:8] == b"ftyp"


def test_a_playlist_cannot_read_files_on_this_machine(tmp_path):
    secret = tmp_path / "secret.ts"
    clip(secret)
    playlists = [
        f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n{secret}\n#EXT-X-ENDLIST\n",
        f"ffconcat version 1.0\nfile '{secret}'\n",
    ]
    for text in playlists:
        with pytest.raises(media.MediaError):
            convert(text.encode())


def test_the_format_allow_list_is_what_stops_a_playlist(tmp_path):
    """The same playlist opens without the list, so the refusal is ours, not luck."""
    clip(tmp_path / "other.mp4")
    playlist = tmp_path / "source"
    playlist.write_text("ffconcat version 1.0\nfile other.mp4\n")
    ffmpeg, ffprobe = media.tools()
    assert media.inspect(ffprobe, playlist, untrusted=False)[1] is True
    with pytest.raises(media.MediaError):
        media.inspect(ffprobe, playlist, untrusted=True)
    argv = media.command(ffmpeg, playlist, tmp_path / "out.mp4", "mp4-720p")
    assert subprocess.run(argv, capture_output=True, timeout=30).returncode != 0


def test_half_a_video_is_a_failure_not_a_shorter_video(tmp_path):
    whole = clip(tmp_path / "in.mp4", "-movflags", "+faststart", seconds=20)
    with pytest.raises(media.MediaError):
        convert(whole[: len(whole) // 2])


def test_a_file_that_is_not_a_video_is_refused():
    with pytest.raises(media.MediaError):
        convert(b"not a video at all" * 100)


def test_losing_the_job_stops_ffmpeg_and_uploads_nothing(tmp_path):
    source = clip(tmp_path / "in.mp4", size="1920x1080", seconds=60)
    lost = threading.Event()
    threading.Timer(0.5, lost.set).start()
    started = time.monotonic()
    with pytest.raises(media.MediaError, match="no longer assigned"):
        convert(source, "hevc-1080p", cancel=lost)
    assert time.monotonic() - started < 10


def test_an_unknown_preset_never_becomes_a_command(tmp_path):
    with pytest.raises(media.MediaError, match="does not know"):
        media.command(media.tools()[0], tmp_path / "a", tmp_path / "b", "-vf movie=/etc/passwd")
