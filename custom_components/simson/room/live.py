"""The picture of a call for dashboards, with about one frame of delay.

Home Assistant's own player keeps several seconds in reserve, which is fine for
a camera and useless for a conversation. This packs each received H.264 frame
into its own MP4 fragment. Nothing is decoded, so it costs next to nothing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass
import struct

from .media import Broadcast

CLOCK = 90000
_WAIT_FOR_LATE = 24  # packets
_USUAL_FRAME = CLOCK // 15
_KEEP = 2 << 20  # bytes since the last full picture, for who comes later


@dataclass(frozen=True)
class Frame:
    time: int
    units: tuple[bytes, ...]
    keyframe: bool
    header: bytes


class _Bits:
    """Reads the exp-Golomb values of a sequence parameter set."""

    def __init__(self, data: bytes) -> None:
        self._bits = int.from_bytes(data, "big")
        self._left = len(data) * 8

    def take(self, count: int) -> int:
        if count > self._left:
            raise ValueError("The picture description is too short.")
        self._left -= count
        return self._bits >> self._left & (1 << count) - 1

    def value(self) -> int:
        zeros = 0
        while not self.take(1):
            zeros += 1
        return (1 << zeros) - 1 + (self.take(zeros) if zeros else 0)

    def signed(self) -> int:
        value = self.value()
        return value + 1 >> 1 if value & 1 else -(value >> 1)


def picture_size(sps: bytes) -> tuple[int, int]:
    """Width and height from a sequence parameter set."""
    bits = _Bits(sps[1:].replace(b"\0\0\3", b"\0\0"))
    profile = bits.take(8)
    bits.take(16)
    bits.value()
    chroma = 1
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma = bits.value()
        if chroma == 3:
            bits.take(1)
        bits.value(), bits.value(), bits.take(1)
        if bits.take(1):
            for number in range(12 if chroma == 3 else 8):
                if bits.take(1):
                    last = following = 8
                    for _ in range(16 if number < 6 else 64):
                        if following:
                            following = (last + bits.signed()) % 256
                        last = following or last
    bits.value()
    order = bits.value()
    if order == 0:
        bits.value()
    elif order == 1:
        bits.take(1), bits.signed(), bits.signed()
        for _ in range(bits.value()):
            bits.signed()
    bits.value(), bits.take(1)
    width, rows, whole = (bits.value() + 1) * 16, bits.value() + 1, bits.take(1)
    height = rows * 16 * (2 - whole)
    if not whole:
        bits.take(1)
    bits.take(1)
    if bits.take(1):
        left, right, top, bottom = (bits.value() for _ in range(4))
        across, down = 2 if chroma in (1, 2) else 1, (2 if chroma == 1 else 1) * (2 - whole)
        width, height = width - (left + right) * across, height - (top + bottom) * down
    if not 0 < width <= 8192 or not 0 < height <= 8192:
        raise ValueError("The picture has an impossible size.")
    return width, height


def _box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack("!I", len(body) + 8) + kind + body


def _header(sps: bytes, pps: bytes) -> bytes:
    """The start of an MP4 with one H.264 track and no frames yet."""
    width, height = picture_size(sps)
    matrix = struct.pack("!9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    settings = b"\1" + sps[1:4] + b"\xff\xe1" + struct.pack("!H", len(sps)) + sps + b"\1" + struct.pack("!H", len(pps)) + pps
    entry = _box(b"avc1", bytes(6), struct.pack("!H", 1), bytes(16), struct.pack("!HHIIIH", width, height, 0x480000, 0x480000, 0, 1), bytes(32), struct.pack("!Hh", 24, -1), _box(b"avcC", settings))
    table = _box(b"stbl", _box(b"stsd", struct.pack("!II", 0, 1), entry), _box(b"stts", bytes(8)), _box(b"stsc", bytes(8)), _box(b"stsz", bytes(12)), _box(b"stco", bytes(8)))
    media = _box(b"mdia", _box(b"mdhd", struct.pack("!IIIIIHH", 0, 0, 0, CLOCK, 0, 0x55C4, 0)), _box(b"hdlr", bytes(8), b"vide", bytes(12), b"Simson\0"),
                 _box(b"minf", _box(b"vmhd", struct.pack("!I", 1), bytes(8)), _box(b"dinf", _box(b"dref", struct.pack("!II", 0, 1), _box(b"url ", struct.pack("!I", 1)))), table))
    track = _box(b"trak", _box(b"tkhd", struct.pack("!IIIIII", 3, 0, 0, 1, 0, 0), bytes(16), matrix, struct.pack("!II", width << 16, height << 16)), media)
    movie = _box(b"mvhd", struct.pack("!IIIIIIH", 0, 0, 0, CLOCK, 0, 0x10000, 0x100), bytes(10), matrix, bytes(24), struct.pack("!I", 2))
    return _box(b"ftyp", b"iso5", struct.pack("!I", 512), b"iso5iso6avc1mp41") + _box(b"moov", movie, track, _box(b"mvex", _box(b"trex", struct.pack("!IIIIII", 0, 1, 1, 0, 0, 0))))


def _fragment(number: int, time: int, duration: int, frame: Frame) -> bytes:
    data = b"".join(struct.pack("!I", len(unit)) + unit for unit in frame.units)
    flags = 0x02000000 if frame.keyframe else 0x01010000

    def moof(offset: int) -> bytes:
        run = _box(b"trun", struct.pack("!IIiIII", 0x701, 1, offset, duration, len(data), flags))
        return _box(b"moof", _box(b"mfhd", struct.pack("!II", 0, number)),
                    _box(b"traf", _box(b"tfhd", struct.pack("!II", 0x020000, 1)), _box(b"tfdt", struct.pack("!IQ", 0x01000000, time)), run))

    return moof(len(moof(0)) + 8) + _box(b"mdat", data)


class FrameReader:
    """Puts RTP packets in order and gives back whole frames that can be shown."""

    def __init__(self, on_lost: Callable[[], None] | None = None) -> None:
        self._on_lost = on_lost
        self._source: int | None = None
        self._next = 0
        self._early: dict[int, tuple[int, bool, bytes]] = {}
        self._sps = self._pps = self._header = b""
        self._units: list[bytes] = []
        self._part = bytearray()
        self._time = 0
        self._damaged = self._gap = False
        self._waiting = True  # for a keyframe

    def feed(self, packet: bytes) -> Iterator[Frame]:
        if len(packet) < 13 or packet[0] >> 6 != 2:
            return
        sequence, time, source = struct.unpack_from("!HII", packet, 2)
        start, end = 12 + 4 * (packet[0] & 15), len(packet)
        if packet[0] & 16:
            if len(packet) < start + 4:
                return
            start += 4 + 4 * struct.unpack_from("!H", packet, start + 2)[0]
        if packet[0] & 32:
            end -= packet[-1]
        if source != self._source:
            self._source, self._next, self._early = source, sequence, {}
            self._units, self._part, self._damaged, self._gap, self._waiting = [], bytearray(), False, False, True
        ahead = sequence - self._next & 0xFFFF
        if ahead >= 0x8000:
            return
        self._early[sequence] = time, bool(packet[1] & 128), packet[start:end]
        if len(self._early) > _WAIT_FOR_LATE:
            self._lost()
            self._next = min(self._early, key=lambda number: number - self._next & 0xFFFF)
        while (item := self._early.pop(self._next, None)) is not None:
            self._next = self._next + 1 & 0xFFFF
            yield from self._take(*item)

    def _lost(self) -> None:
        self._damaged = self._gap = True
        self._part = bytearray()
        if not self._waiting:
            self._waiting = True
            if self._on_lost:
                self._on_lost()

    def _take(self, time: int, last: bool, payload: bytes) -> Iterator[Frame]:
        if time != self._time:
            yield from self._finish()  # The packet with the end mark never came.
            self._time = time
        if self._gap:  # The frame after the gap may have lost its start.
            self._damaged, self._gap = True, False
        kind = payload[0] & 31 if payload else 0
        if 1 <= kind <= 23:
            self._unit(payload)
        elif kind == 24:
            at = 1
            while at + 2 < len(payload):
                size = struct.unpack_from("!H", payload, at)[0]
                if at + 2 + size > len(payload):
                    break
                self._unit(payload[at + 2:at + 2 + size])
                at += 2 + size
        elif kind == 28 and len(payload) > 2:
            if payload[1] & 128:
                self._part = bytearray([payload[0] & 0xE0 | payload[1] & 31])
            if self._part:
                self._part += payload[2:]
                if payload[1] & 64:
                    self._unit(bytes(self._part))
                    self._part = bytearray()
        if last:
            yield from self._finish()

    def _unit(self, unit: bytes) -> None:
        kind = unit[0] & 31 if unit else 0
        if kind == 7 and len(unit) > 4 and unit != self._sps:
            self._sps, self._header = unit, b""
        elif kind == 8 and unit != self._pps:
            self._pps, self._header = unit, b""
        elif 1 <= kind <= 5:
            self._units.append(unit)

    def _finish(self) -> Iterator[Frame]:
        units, self._units = tuple(self._units), []
        damaged, self._damaged, self._part = self._damaged, False, bytearray()
        if not units:
            return
        keyframe = any(unit[0] & 31 == 5 for unit in units)
        if damaged or self._waiting and not keyframe or not self._sps or not self._pps:
            return
        if not self._header:
            try:
                self._header = _header(self._sps, self._pps)
            except ValueError:
                return
        self._waiting = False
        yield Frame(self._time, units, keyframe, self._header)


class LivePicture(Broadcast):
    """One call's picture for any number of dashboards."""

    def __init__(self, on_viewer: Callable[[], None] | None = None, on_lost: Callable[[], None] | None = None) -> None:
        super().__init__("video/mp4", on_viewer)
        self._reader = FrameReader(on_lost)
        self._held: Frame | None = None
        self._number = self._clock = 0
        self._headers: dict[asyncio.Queue[bytes | None], bytes] = {}
        self._recent: list[bytes] = []
        self._recent_header = b""
        self._fresh = asyncio.Event()

    def join(self) -> asyncio.Queue[bytes | None]:
        viewer = super().join()
        if self._recent:
            self._headers[viewer] = self._recent_header
            viewer.put_nowait(b"".join((self._recent_header, *self._recent)))
        return viewer

    def feed(self, packet: bytes) -> None:
        for frame in self._reader.feed(packet):
            held, self._held = self._held, frame
            if held:
                duration = frame.time - held.time & 0xFFFFFFFF
                self._send(held, duration if 0 < duration <= CLOCK * 10 else _USUAL_FRAME)

    def _send(self, frame: Frame, duration: int) -> None:
        self._number += 1
        data = _fragment(self._number, self._clock, duration, frame)
        self._clock += duration
        if frame.keyframe:
            self._recent, self._recent_header = [data], frame.header
            self._fresh.set()
        elif self._recent:
            self._recent.append(data)
            if sum(map(len, self._recent)) > _KEEP:
                self._recent = []
        self._headers = {viewer: header for viewer, header in self._headers.items() if viewer in self._viewers}
        for viewer in tuple(self._viewers):
            known = self._headers.get(viewer)
            if known is None and not frame.keyframe:
                continue
            self._headers[viewer] = frame.header
            self.give(viewer, data if known == frame.header else frame.header + data)

    async def still(self, wait: float = 1.2) -> bytes | None:
        """The newest full picture as a one-frame MP4. Asks for a new one first."""
        self._fresh.clear()
        if self._on_viewer:
            self._on_viewer()
        try:
            async with asyncio.timeout(wait):
                await self._fresh.wait()
        except TimeoutError:
            pass
        return self._recent_header + self._recent[0] if self._recent else None


async def jpeg(binary: str, picture: bytes, width: int | None = None) -> bytes | None:
    """Turn one picture into a JPEG."""
    size = ["-vf", f"scale={max(16, width)}:-2"] if width else []
    process = await asyncio.create_subprocess_exec(
        binary, "-hide_banner", "-loglevel", "error", "-f", "mp4", "-i", "pipe:0", "-frames:v", "1", *size, "-q:v", "4", "-f", "mjpeg", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        async with asyncio.timeout(6):
            image, _ = await process.communicate(picture)
    except TimeoutError:
        image = b""
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return image or None
