"""The picture for dashboards: H.264 packets in, a live MP4 out that ffmpeg plays back exactly."""

import asyncio
import shutil
import struct
import subprocess

import pytest

from conftest import pure

live = pure("room.live")
FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")


def _film(size="320x240", frames=30, profile="baseline", slices=1):
    """Annex B video with a keyframe every ten frames, as a list of frames of NAL units."""
    data = subprocess.run([FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=15", "-frames:v", str(frames), "-pix_fmt", "yuv420p", "-c:v", "libx264",
                           "-profile:v", profile, "-g", "10", "-bf", "0", "-x264-params", f"slices={slices}:aud=1", "-f", "h264", "pipe:1"], capture_output=True, check=True).stdout
    units = [unit.rstrip(b"\0") for unit in data.replace(b"\0\0\0\1", b"\0\0\1").split(b"\0\0\1")[1:]]
    result = []
    for unit in units:
        if unit[0] & 31 == 9:
            result.append([])
        result[-1].append(unit)
    return result


def _packets(film, sequence=65530, step=6000):
    """Send it the way browsers do: parameters together, large units in pieces."""
    result = []
    for number, units in enumerate(film):
        payloads = []
        small = [unit for unit in units if unit[0] & 31 in (7, 8)]
        if small:
            payloads.append(bytes([24]) + b"".join(struct.pack("!H", len(unit)) + unit for unit in small))
        for unit in units:
            if unit[0] & 31 in (7, 8):
                continue
            if len(unit) <= 900:
                payloads.append(unit)
                continue
            pieces = [unit[1:][at:at + 900] for at in range(0, len(unit) - 1, 900)]
            for at, piece in enumerate(pieces):
                payloads.append(bytes([unit[0] & 0xE0 | 28, (at == 0) << 7 | (at == len(pieces) - 1) << 6 | unit[0] & 31]) + piece)
        for at, payload in enumerate(payloads):
            result.append(struct.pack("!BBHII", 0x80, 96 | (at == len(payloads) - 1) << 7, sequence & 0xFFFF, 4294960000 + number * step & 0xFFFFFFFF, 7) + payload)
            sequence += 1
    return result


def _play(mp4):
    out = subprocess.run([FFMPEG, "-loglevel", "error", "-i", "pipe:0", "-fps_mode", "passthrough", "-f", "framemd5", "pipe:1"], input=mp4, capture_output=True, check=True)
    assert out.stderr == b""
    return [line.split(b",")[-1].strip() for line in out.stdout.splitlines() if not line.startswith(b"#")]


def _watch(packets, **options):
    """Everything one viewer gets who was there from the start."""
    stream = live.LivePicture(**options)
    viewer = stream.join()
    for packet in packets:
        stream.feed(packet)
    chunks = []
    while not viewer.empty():
        chunks.append(viewer.get_nowait())
    return chunks


@needs_ffmpeg
@pytest.mark.parametrize("profile", ["baseline", "high"])
def test_every_frame_arrives_unchanged(profile):
    film = _film(profile=profile)
    raw = b"".join(b"\0\0\0\1" + unit for units in film for unit in units)
    expected = subprocess.run([FFMPEG, "-loglevel", "error", "-f", "h264", "-i", "pipe:0", "-fps_mode", "passthrough", "-f", "framemd5", "pipe:1"], input=raw, capture_output=True, check=True).stdout
    wanted = [line.split(b",")[-1].strip() for line in expected.splitlines() if not line.startswith(b"#")]
    # The newest frame waits for the next one, which tells how long it lasts.
    assert _play(b"".join(_watch(_packets(film)))) == wanted[:-1]


@needs_ffmpeg
def test_swapped_packets_are_put_back_in_order():
    packets = _packets(_film())
    ordered = _watch(packets)
    for at in range(3, len(packets) - 1, 7):
        packets[at], packets[at + 1] = packets[at + 1], packets[at]
    assert _watch(packets) == ordered


@needs_ffmpeg
def test_after_a_lost_packet_the_picture_waits_for_a_whole_one():
    film, asked = _film(), []
    packets = _packets(film)
    lost = next(at for at, packet in enumerate(packets) if (struct.unpack_from("!I", packet, 4)[0] - 4294960000 & 0xFFFFFFFF) == 3 * 6000)
    del packets[lost]
    frames = _play(b"".join(_watch(packets, on_lost=lambda: asked.append(1))))
    assert len(frames) == 3 + 20 - 1  # Frames 0 to 2, then from the next keyframe on.
    assert asked == [1]


@needs_ffmpeg
def test_half_a_keyframe_is_never_shown():
    packets = _packets(_film(slices=4))
    lost = [at for at, packet in enumerate(packets) if (struct.unpack_from("!I", packet, 4)[0] - 4294960000 & 0xFFFFFFFF) == 10 * 6000]
    del packets[lost[1]]  # A piece of the first slice. The other slices arrive.
    assert len(_play(b"".join(_watch(packets)))) == 10 + 10 - 1
    packets = _packets(_film(slices=4))
    del packets[lost[0] - 1:lost[1] + 1]  # Across the border of two frames.
    assert len(_play(b"".join(_watch(packets)))) == 9 + 10 - 1


@needs_ffmpeg
def test_who_comes_later_starts_with_a_keyframe():
    asked = []
    packets, stream = _packets(_film()), live.LivePicture(on_viewer=lambda: asked.append(1))
    half = len(packets) // 2
    for packet in packets[:half]:
        stream.feed(packet)
    viewer = stream.join()
    assert asked == [1]
    for packet in packets[half:]:
        stream.feed(packet)
    chunks = [viewer.get_nowait() for _ in range(viewer.qsize())]
    assert len(_play(b"".join(chunks))) == 19  # From frame 10, the last full picture before joining.


@needs_ffmpeg
def test_who_comes_later_sees_the_picture_at_once():
    packets, stream = _packets(_film()), live.LivePicture()
    for packet in packets:
        stream.feed(packet)
    viewer = stream.join()
    assert len(_play(viewer.get_nowait())) == 9  # Frames 20 to 28. Frame 29 is still held.
    assert viewer.empty()


@needs_ffmpeg
async def test_a_still_is_the_newest_full_picture():
    asked = []
    packets, stream = _packets(_film()), live.LivePicture(on_viewer=lambda: asked.append(1))
    assert await stream.still(0.01) is None
    for packet in packets[:len(packets) // 2]:
        stream.feed(packet)
    waiting = asyncio.create_task(stream.still(2))
    await asyncio.sleep(0)
    for packet in packets[len(packets) // 2:]:
        stream.feed(packet)
    assert _play(await waiting) == _play(b"".join(_watch(packets)))[20:21]
    assert _play(await stream.still(0.01)) == _play(await stream.still(0.01)), "without a new one, the last one"
    jpeg = await live.jpeg(FFMPEG, await stream.still(0.01), width=160)
    assert jpeg[:2] == b"\xff\xd8"
    assert await live.jpeg(FFMPEG, b"nothing") is None


@needs_ffmpeg
def test_a_new_size_in_the_middle_of_a_call_is_announced():
    first, second = _packets(_film("320x240", 10)), _packets(_film("640x360", 10))
    sequence = 65530 + len(first)
    second = [packet[:2] + struct.pack("!HI", sequence + at & 0xFFFF, struct.unpack_from("!I", packet, 4)[0] + 60000 & 0xFFFFFFFF) + packet[8:] for at, packet in enumerate(second)]
    joined = b"".join(_watch(first + second))
    assert joined.count(b"ftyp") == 2
    assert [live.picture_size(sps) for sps in (_film("320x240", 1)[0][1], _film("640x360", 1)[0][1], _film("1920x1080", 1, "high")[0][1])] == [(320, 240), (640, 360), (1920, 1080)]


def test_broken_packets_are_ignored():
    stream = live.LivePicture()
    viewer = stream.join()
    for payload in (b"", b"\x18\xff\xff\x01", b"\x1c", b"\x18\x00\x01\x67", b"\x65\x00", b"\x1f\x00"):
        stream.feed(struct.pack("!BBHII", 0x80, 0xE0, 1, 0, 7) + payload)
    stream.feed(b"\x80")
    assert viewer.empty()
