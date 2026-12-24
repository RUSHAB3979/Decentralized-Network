"""Video conversion against the real FFmpeg, including files built to misbehave."""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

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


# ------------------------------------------------------------------ joining frames


def pictures(tmp_path, count, size="320x240", source="testsrc2"):
    folder = tmp_path / "frames"
    folder.mkdir()
    subprocess.run(
        [FFMPEG, "-v", "error", "-f", "lavfi", "-i", source if ":" in source else f"{source}=size={size}:rate=10", "-frames:v", str(count),
         str(folder / "%04d.png")], check=True, timeout=30,
    )
    return [path.read_bytes() for path in sorted(folder.iterdir())]


def join(frames, preset="join-24", **options):
    sent, asked = [], []

    def storage(request):
        if request.method == "GET":
            asked.append(request.url.path)
            return httpx.Response(200, content=frames[int(request.url.path.strip("/"))])
        sent.append(request.read())
        return httpx.Response(200)

    urls = [f"https://s.test/{number}" for number in range(len(frames))]
    with httpx.Client(transport=httpx.MockTransport(storage)) as client:
        try:
            media.join(preset, urls, "https://s.test/out", storage=client, **options)
        finally:
            join.sent, join.asked = sent, asked
    return sent[0]


def probe(tmp_path, data, entries):
    path = tmp_path / "joined.mp4"
    path.write_bytes(data)
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-count_packets", "-show_entries", f"stream={entries}", "-of", "default=nk=1:nw=1", str(path)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return done.stdout.split()


@pytest.mark.parametrize(("preset", "rate"), [("join-24", "24/1"), ("join-60", "60/1")])
def test_every_frame_is_in_the_video_at_the_chosen_speed(tmp_path, preset, rate):
    data = join(pictures(tmp_path, 13), preset)
    assert probe(tmp_path, data, "r_frame_rate,nb_read_packets") == [rate, "13"]


def test_an_odd_sized_render_still_makes_a_video(tmp_path):
    data = join(pictures(tmp_path, 3, size="321x241"))
    assert probe(tmp_path, data, "width,height") == ["320", "240"]


def test_the_colours_survive(tmp_path):
    """Red, stored one way and read another, comes back as a different red."""
    data = join(pictures(tmp_path, 3, size="64x64", source="color=c=0xC83214:rate=10:size=64x64"))
    assert probe(tmp_path, data, "color_space,color_range") == ["tv", "bt709"]
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(tmp_path / "joined.mp4"), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True, timeout=30,
    ).stdout
    assert all(abs(got - want) <= 4 for got, want in zip(raw[:3], (0xC8, 0x32, 0x14), strict=True)), tuple(raw[:3])


def test_a_damaged_frame_fails_the_video_instead_of_vanishing(tmp_path):
    frames = pictures(tmp_path, 6)
    frames[3] = frames[3][:60]
    with pytest.raises(media.MediaError):
        join(frames)
    assert join.sent == []


def test_a_frame_that_is_not_a_picture_is_refused_before_ffmpeg_sees_it(tmp_path):
    frames = pictures(tmp_path, 3)
    frames[1] = b"#EXTM3U\nfile:///etc/passwd\n"
    with pytest.raises(media.MediaError, match="frame 2 is not a PNG"):
        join(frames)
    assert join.sent == []


def test_losing_the_job_stops_the_downloads(tmp_path):
    lost = threading.Event()
    lost.set()
    with pytest.raises(media.MediaError, match="no longer assigned"):
        join(pictures(tmp_path, 3), cancel=lost)
    assert join.asked == [] and join.sent == []


def test_the_size_limit_counts_all_frames_together(tmp_path, monkeypatch):
    frames = pictures(tmp_path, 4)
    monkeypatch.setattr(media.blender, "MAX_SOURCE_BYTES", len(frames[0]) * 2)
    with pytest.raises(media.MediaError, match="size limit"):
        join(frames)
    assert len(join.asked) < 4


# ------------------------------------------------------------------ upscaling


@pytest.fixture(scope="module")
def can_upscale():
    if not media.upscales(Path(FFMPEG)):
        pytest.skip("no graphics card here that FFmpeg can upscale on")


def psnr(tmp_path, data, reference):
    (tmp_path / "big.mp4").write_bytes(data)
    done = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(tmp_path / "big.mp4"), "-i", str(reference), "-lavfi", "psnr", "-f", "null", "-"],
        check=True, capture_output=True, text=True, timeout=60,
    )
    return float(re.search(r" y:([0-9.]+)", done.stderr)[1])


def test_upscaling_doubles_the_size_and_beats_plain_stretching(tmp_path, can_upscale):
    """The right size proves nothing: the filter also delivers it without the network."""
    drawing = "color=c=0x305080:s=960x540:r=10:d=1,drawgrid=w=47:h=31:t=3:c=white,drawgrid=w=90:h=70:t=2:c=0xe07050,rotate=0.2"
    sharp, small = tmp_path / "sharp.mkv", tmp_path / "small.mkv"
    for source, target, change in ((["-f", "lavfi", "-i", drawing], sharp, "null"), (["-i", str(sharp)], small, "scale=480:270")):
        subprocess.run([FFMPEG, "-v", "error", "-y", *source, "-vf", change, "-pix_fmt", "yuv420p", "-c:v", "libx264", "-qp", "0", str(target)],
                       check=True, timeout=30)
    data, _ = convert(small.read_bytes(), media.UPSCALE)
    assert shape(tmp_path, data) == "h264,960,540"
    plain = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(small), "-vf", "scale=960:540:flags=lanczos", "-c:v", "libx264", "-preset", "medium",
         "-crf", "21", "-f", "matroska", "-"], check=True, capture_output=True, timeout=30,
    ).stdout
    assert psnr(tmp_path, data, sharp) > psnr(tmp_path, plain, sharp) + 0.5


def test_a_picture_stored_as_rgb_still_goes_through_the_network(tmp_path, can_upscale):
    """The network reads brightness. An RGB picture has none, so it would be skipped silently."""
    runs = []
    for network in (media.UPSCALER.name, None):
        shutil.copyfile(media.UPSCALER, tmp_path / media.UPSCALER.name)
        runs.append(subprocess.run(
            [FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=1,format=gbrp", "-frames:v", "1",
             "-vf", media._upscale_filter(network), "-f", "rawvideo", "-"], cwd=tmp_path, check=True, capture_output=True, timeout=60,
        ).stdout)
    assert runs[0] != runs[1]


def test_a_network_that_does_not_run_fails_the_job(tmp_path, can_upscale, monkeypatch):
    broken = tmp_path / "ArtCNN_C4F16.glsl"
    broken.write_text(media.UPSCALER.read_text(encoding="utf-8").replace("void hook()", "void hook() { nonsense(); }\nvoid other()"), encoding="utf-8")
    source = clip(tmp_path / "in.mp4", size="320x180", seconds=1)
    monkeypatch.setattr(media, "upscales", lambda _ffmpeg: True)
    monkeypatch.setattr(media, "UPSCALER", broken)
    with pytest.raises(media.MediaError):
        convert(source, media.UPSCALE)


def test_a_machine_is_not_offered_for_upscaling_when_the_network_changes_nothing(tmp_path, monkeypatch):
    real = media._upscale_filter
    monkeypatch.setattr(media, "_upscale_filter", lambda _network: real(None))
    assert media.upscales.__wrapped__(Path(FFMPEG)) is False


def test_a_software_graphics_driver_does_not_count(monkeypatch):
    pictures = iter([b"a" * (640 * 360 * 3 // 2), b"b" * (640 * 360 * 3 // 2)])
    log = b"[Vulkan] Using device: llvmpipe (LLVM 21.1.0, 256 bits)"
    monkeypatch.setattr(media.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess([], 0, next(pictures), log))
    assert media.upscales.__wrapped__(Path(FFMPEG)) is False


def test_a_video_that_is_already_large_is_refused_by_name(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "upscales", lambda _ffmpeg: True)
    with pytest.raises(media.AlreadyLarge):
        convert(clip(tmp_path / "in.mp4", size="2560x1440", seconds=1), media.UPSCALE)
