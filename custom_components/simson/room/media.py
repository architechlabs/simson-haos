"""RTP sockets, timed audio and the ffmpeg processes of one room call."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import ipaddress
import logging
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import tempfile
import time

from .srtp import Srtp

_LOGGER = logging.getLogger(__name__)

FRAME = 160  # 20 ms of G.711
SILENCE = b"\xff" * FRAME
STUN_SERVER = ("stun.cloudflare.com", 3478)
_STUN_COOKIE = 0x2112A442
_STREAM_BACKLOG = 4 << 20
PLAYLIST = "live.m3u8"


def private_address(address: str) -> bool:
    return ipaddress.ip_address(address).is_private


class RtpPort(asyncio.DatagramProtocol):
    """One UDP port that carries one audio or video stream in both directions."""

    def __init__(self, on_packet: Callable[[int, bool, int, bytes, bytes], None]) -> None:
        # on_packet(payload type, marker, timestamp, payload, whole plain packet)
        self._on_packet = on_packet
        self._transport: asyncio.DatagramTransport | None = None
        self._stun: tuple[bytes, asyncio.Future[tuple[str, int]]] | None = None
        self.port = 0
        self.remote: tuple[str, int] | None = None
        self.rtcp_port = 0  # Zero when RTCP shares the RTP port.
        self.payload_type = 0
        self.sending: Srtp | None = None
        self.receiving: Srtp | None = None
        self.ssrc = secrets.randbits(32) or 1
        self.remote_ssrc = 0
        self.sequence = secrets.randbelow(0x8000)
        self.received = 0
        self.sent = 0
        self.last_received = 0.0
        self.gaps = 0  # How often packets were missing.
        self._expected: int | None = None

    @classmethod
    async def open(cls, on_packet: Callable[[int, bool, int, bytes, bytes], None], address: str = "0.0.0.0") -> "RtpPort":
        _, port = await asyncio.get_running_loop().create_datagram_endpoint(lambda: cls(on_packet), local_addr=(address, 0))
        return port

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport  # type: ignore[assignment]
        sock = transport.get_extra_info("socket")
        self.port = sock.getsockname()[1]
        for option in (socket.SO_RCVBUF, socket.SO_SNDBUF):
            sock.setsockopt(socket.SOL_SOCKET, option, 1 << 20)

    def error_received(self, exc: Exception) -> None:
        """The other side may not listen yet."""

    def close(self) -> None:
        if self._transport:
            self._transport.close()
            self._transport = None

    async def public_address(self, server: tuple[str, int]) -> tuple[str, int] | None:
        """Ask a STUN server how the internet sees this port."""
        identifier = secrets.token_bytes(12)
        future: asyncio.Future[tuple[str, int]] = asyncio.get_running_loop().create_future()
        self._stun = identifier, future
        request = struct.pack("!HHI", 1, 0, _STUN_COOKIE) + identifier
        try:
            for wait in (0.25, 0.5, 0.75):
                if self._transport is None:
                    return None
                self._transport.sendto(request, server)
                try:
                    async with asyncio.timeout(wait):
                        return await asyncio.shield(future)
                except TimeoutError:
                    continue
            return None
        finally:
            self._stun = None

    def _stun_reply(self, data: bytes) -> None:
        if self._stun is None or data[8:20] != self._stun[0] or data[:2] != b"\x01\x01":
            return
        position = 20
        while position + 4 <= len(data):
            kind, size = struct.unpack_from("!HH", data, position)
            value = data[position + 4:position + 4 + size]
            if kind == 0x20 and size >= 8 and value[1] == 1:
                port = struct.unpack_from("!H", value, 2)[0] ^ _STUN_COOKIE >> 16
                address = socket.inet_ntoa(struct.pack("!I", struct.unpack_from("!I", value, 4)[0] ^ _STUN_COOKIE))
                if not self._stun[1].done():
                    self._stun[1].set_result((address, port))
                return
            position += 4 + size + (-size % 4)

    def datagram_received(self, data: bytes, source: tuple[str, int]) -> None:
        if len(data) < 12:
            return
        if data[0] < 4:
            if struct.unpack_from("!I", data, 4)[0] == _STUN_COOKIE:
                self._stun_reply(data)
            return
        if data[0] >> 6 != 2 or 192 <= data[1] <= 223:
            return
        if self.receiving:
            try:
                data = self.receiving.unprotect(data)
            except ValueError:
                return
            self.remote = source[:2]  # An authentic packet shows the real route.
        elif self.remote is None or source[0] != self.remote[0]:
            return
        else:
            self.remote = source[:2]
        size = 12 + 4 * (data[0] & 15)
        if data[0] & 16:
            size += 4 + 4 * struct.unpack_from("!H", data, size + 2)[0]
        payload = data[size:]
        if data[0] & 32 and payload:
            payload = payload[:-payload[-1]] if payload[-1] <= len(payload) else b""
        self.received += 1
        sequence = struct.unpack_from("!H", data, 2)[0]
        ahead = 0 if self._expected is None else sequence - self._expected & 0xFFFF
        if ahead < 0x8000:  # An older packet that arrives late is no new gap.
            self.gaps += ahead > 0
            self._expected = sequence + 1 & 0xFFFF
        self.last_received = time.monotonic()
        self.remote_ssrc = struct.unpack_from("!I", data, 8)[0]
        if payload:
            self._on_packet(data[1] & 127, bool(data[1] & 128), struct.unpack_from("!I", data, 4)[0], payload, data)

    def send(self, timestamp: int, payload: bytes, *, marker: bool = False, payload_type: int | None = None) -> None:
        if self._transport is None or self.remote is None:
            return
        self.sequence = self.sequence + 1 & 0xFFFF
        kind = self.payload_type if payload_type is None else payload_type
        packet = struct.pack("!BBHII", 0x80, kind | (128 if marker else 0), self.sequence, timestamp & 0xFFFFFFFF, self.ssrc) + payload
        self._transport.sendto(self.sending.protect(packet) if self.sending else packet, self.remote)
        self.sent += 1

    def request_keyframe(self) -> None:
        """RTCP receiver report followed by a picture loss indication."""
        if self._transport is None or self.remote is None:
            return
        packet = struct.pack("!BBHI", 0x80, 201, 1, self.ssrc) + struct.pack("!BBHII", 0x81, 206, 2, self.ssrc, self.remote_ssrc)
        self._transport.sendto(self.sending.protect_rtcp(packet) if self.sending else packet, (self.remote[0], self.rtcp_port or self.remote[1]))


class AudioQueue:
    """Evens out arriving audio so that every tick has a frame or silence."""

    def __init__(self, start: int = 3, limit: int = 12) -> None:
        self._frames: deque[bytes] = deque()
        self._start, self._limit = start, limit
        self._rest = b""
        self._playing = False

    def put(self, data: bytes) -> None:
        self._rest += data
        while len(self._rest) >= FRAME:
            self._frames.append(self._rest[:FRAME])
            self._rest = self._rest[FRAME:]
        while len(self._frames) > self._limit:
            self._frames.popleft()
        self._playing = self._playing or len(self._frames) >= self._start

    def get(self) -> bytes:
        if self._playing and self._frames:
            return self._frames.popleft()
        self._playing = False
        return SILENCE


class Ticker:
    """Calls every subscriber once per 20 ms frame, and catches up after a pause."""

    def __init__(self) -> None:
        self.callbacks: list[Callable[[int], None]] = []
        self._task: asyncio.Task[None] | None = None
        self._busy = asyncio.Event()

    def add(self, callback: Callable[[int], None]) -> None:
        self.callbacks.append(callback)
        self._busy.set()

    def remove(self, callback: Callable[[int], None]) -> None:
        if callback in self.callbacks:
            self.callbacks.remove(callback)

    def start(self) -> None:
        self._task = self._task or asyncio.create_task(self._run())

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    async def _run(self) -> None:
        begin, count = time.monotonic(), 0
        while True:
            if not self.callbacks:  # No call, no work.
                self._busy.clear()
                await self._busy.wait()
                begin, count = time.monotonic(), 0
            due = int((time.monotonic() - begin) / 0.02) + 1
            if due - count > 25:  # After half a second, skip instead of sending a burst.
                count = due - 1
            while count < due:
                for callback in tuple(self.callbacks):
                    callback(count)
                count += 1
            await asyncio.sleep(max(0.0, begin + count * 0.02 - time.monotonic()))


class Broadcast:
    """Shares one live ffmpeg output between any number of local viewers."""

    def __init__(self, content_type: str, on_viewer: Callable[[], None] | None = None) -> None:
        self.content_type = content_type
        self._viewers: set[asyncio.Queue[bytes | None]] = set()
        self._on_viewer = on_viewer
        self.closed = False
        self.started = asyncio.Event()

    @property
    def watched(self) -> bool:
        return bool(self._viewers)

    def write(self, data: bytes) -> None:
        self.started.set()
        for viewer in tuple(self._viewers):
            self.give(viewer, data)

    def give(self, viewer: asyncio.Queue[bytes | None], data: bytes) -> None:
        """Send to one viewer, and let go of one that no longer keeps up."""
        if viewer.qsize() * len(data) > _STREAM_BACKLOG or viewer.full():
            self._viewers.discard(viewer)
            while not viewer.empty():
                viewer.get_nowait()
            viewer.put_nowait(None)
        else:
            viewer.put_nowait(data)

    def join(self) -> asyncio.Queue[bytes | None]:
        viewer: asyncio.Queue[bytes | None] = asyncio.Queue(2048)
        self._viewers.add(viewer)
        if self._on_viewer:
            self._on_viewer()
        return viewer

    def close(self) -> None:
        self.closed = True
        for viewer in self._viewers:
            if viewer.full():
                viewer.get_nowait()
            viewer.put_nowait(None)
        self._viewers.clear()

    async def serve(self, writer: asyncio.StreamWriter) -> None:
        if self.closed or len(self._viewers) >= 16:
            writer.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: {self.content_type}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n".encode())
        queue = self.join()
        try:
            while (data := await queue.get()) is not None:
                writer.write(data)
                await writer.drain()
        finally:
            self._viewers.discard(queue)


class StreamServer:
    """Serves live call media on this machine only, under names nobody can guess."""

    def __init__(self) -> None:
        self._streams: dict[str, Broadcast] = {}
        self._server: asyncio.Server | None = None
        self.port = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    def stop(self) -> None:
        for name in tuple(self._streams):
            self.remove(name)
        if self._server:
            self._server.close()

    def add(self, stream: Broadcast, suffix: str) -> str:
        name = secrets.token_urlsafe(32) + suffix
        self._streams[name] = stream
        return name

    def remove(self, name: str) -> None:
        stream = self._streams.pop(name, None)
        if stream:
            stream.close()

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(5):
                head = await reader.readuntil(b"\r\n\r\n")
            parts = head.split(b" ", 2)
            stream = self._streams.get(parts[1].decode("ascii", "replace").lstrip("/")) if parts[0] == b"GET" and len(parts) == 3 else None
            if stream is None:
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            else:
                await stream.serve(writer)
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()


class Process:
    """An ffmpeg process that restarts while its call lasts."""

    def __init__(self, arguments: Callable[[], list[str]], *, on_output: Callable[[bytes], None] | None = None,
                 on_failure: Callable[[str], None] | None = None, feed: bool = False, header: bytes = b"") -> None:
        self._arguments, self._on_output, self._on_failure = arguments, on_output, on_failure
        self._feed, self._header = feed, header
        self._process: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task[None] | None = None
        self.last_error = ""

    def start(self) -> None:
        self._task = self._task or asyncio.create_task(self._run())

    def write(self, data: bytes) -> None:
        pipe = self._process.stdin if self._process else None
        if pipe and not pipe.is_closing() and pipe.transport.get_write_buffer_size() < 1 << 20:
            pipe.write(data)

    async def _run(self) -> None:
        failures = 0
        while True:
            begin = time.monotonic()
            arguments = self._arguments()
            process = self._process = await asyncio.create_subprocess_exec(
                *arguments, stdin=asyncio.subprocess.PIPE if self._feed or self._header else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE if self._on_output else asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            try:
                if self._header:
                    process.stdin.write(self._header)
                    if not self._feed:
                        process.stdin.close()
                await asyncio.gather(self._read_output(process), self._read_errors(process))
                await process.wait()
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
                self._process = None
            failures = failures + 1 if time.monotonic() - begin < 10 else 1
            _LOGGER.debug("ffmpeg stopped with code %s", process.returncode)
            if self._on_failure:
                self._on_failure(self.last_error)
            await asyncio.sleep(min(0.3 * 2 ** failures, 8))

    async def _read_output(self, process: asyncio.subprocess.Process) -> None:
        if process.stdout and self._on_output:
            while data := await process.stdout.read(8192):
                self._on_output(data)

    async def _read_errors(self, process: asyncio.subprocess.Process) -> None:
        tail = b""
        while data := await process.stderr.read(2048):
            tail = (tail + data)[-2048:]
        self.last_error = tail.decode("utf-8", "replace")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _source(url: str, snapshots: bool) -> list[str]:
    if snapshots:
        return ["-f", "mjpeg", "-framerate", "5", "-i", "pipe:0"]
    options = ["-rtsp_transport", "tcp", "-timeout", "8000000"] if url.lower().startswith("rtsp") else []
    return [*options, "-fflags", "nobuffer", "-flags", "low_delay", "-analyzeduration", "1500000", "-probesize", "1000000", "-i", url]


def camera_arguments(binary: str, url: str, *, video_port: int | None, audio: bool, snapshots: bool = False) -> list[str]:
    """Turn any camera into the H.264 and G.711 that every Simson phone and browser can play.

    Baseline video with a keyframe each second needs no feedback from the
    receiver, so a lost packet repairs itself within a second.

    Frames that are not sent are dropped before scaling, and the encoder gets
    two threads: one per core costs more than encoding a picture this small.
    """
    arguments = [binary, "-hide_banner", "-loglevel", "error", *([] if snapshots else ["-nostdin"]), *_source(url, snapshots)]
    if video_port:
        # Without this ffmpeg describes an RTP-only output on stdout, where the sound is read.
        arguments += ["-sdp_file", os.devnull, "-map", "0:v:0", "-an", "-vf", "fps=15,scale=w='min(960,iw)':h=-2:flags=fast_bilinear,format=yuv420p", "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast",
                      "-tune", "zerolatency", "-profile:v", "baseline", "-level:v", "3.1", "-g", "15", "-keyint_min", "15", "-sc_threshold", "0",
                      "-b:v", "900k", "-maxrate", "1000k", "-bufsize", "500k", "-bsf:v", "dump_extra=freq=keyframe",
                      "-f", "rtp", "-payload_type", "96", f"rtp://127.0.0.1:{video_port}?pkt_size=1200"]
    if audio:
        arguments += ["-map", "0:a:0", "-vn", "-c:a", "pcm_mulaw", "-ar", "8000", "-ac", "1", "-f", "mulaw", "-flush_packets", "1", "pipe:1"]
    return arguments


def speaker_arguments(binary: str) -> list[str]:
    """Live MP3, which speakers and TVs of every brand can play."""
    return [binary, "-hide_banner", "-loglevel", "error", "-fflags", "nobuffer", "-probesize", "32", "-analyzeduration", "0", "-f", "mulaw", "-ar", "8000", "-ac", "1", "-i", "pipe:0",
            "-c:a", "libmp3lame", "-ar", "44100", "-ac", "2", "-b:a", "128k", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "-flush_packets", "1", "pipe:1"]


def screen_description(video_port: int, audio_port: int | None) -> bytes:
    rows = ["v=0", "o=- 0 0 IN IP4 127.0.0.1", "s=Simson", "c=IN IP4 127.0.0.1", "t=0 0", f"m=video {video_port} RTP/AVP 96", "a=rtpmap:96 H264/90000",
            "a=fmtp:96 packetization-mode=1"]
    if audio_port:
        rows += [f"m=audio {audio_port} RTP/AVP 0", "a=rtpmap:0 PCMU/8000"]
    return ("\r\n".join(rows) + "\r\n").encode()


def memory_folder() -> str:
    """A new folder for a few seconds of video, in memory where possible to spare the disk."""
    memory = Path("/dev/shm")
    return tempfile.mkdtemp(prefix="simson-tv-", dir=memory if memory.is_dir() else None)


def picture_ready(folder: str) -> bool:
    """A TV can start when the list names two complete parts."""
    try:
        return (Path(folder) / PLAYLIST).read_text().count("#EXTINF") >= 2
    except OSError:
        return False


def screen_arguments(binary: str, audio: bool, folder: str | None = None) -> list[str]:
    """Pack received video for Home Assistant, and for a TV when there is a folder, without decoding it."""
    arguments = [binary, "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "pipe,udp,rtp", "-fflags", "nobuffer+genpts", "-analyzeduration", "3000000", "-probesize", "500000",
                 "-reorder_queue_size", "64", "-f", "sdp", "-i", "pipe:0", "-map", "0:v:0", "-c:v", "copy"]
    sound = ["-map", "0:a:0", "-c:a", "aac", "-ar", "44100", "-b:a", "96k"] if audio else []
    arguments += [*sound, "-f", "mpegts", "-mpegts_flags", "+resend_headers", "-muxdelay", "0", "-flush_packets", "1", "pipe:1"]
    if folder:
        arguments += ["-map", "0:v:0", "-c:v", "copy", *sound, "-f", "hls", "-hls_time", "0.8", "-hls_list_size", "6", "-hls_delete_threshold", "4",
                      "-hls_flags", "delete_segments+omit_endlist+append_list+independent_segments+temp_file",
                      "-hls_segment_filename", f"{folder}/%05d.ts", f"{folder}/{PLAYLIST}"]
    return arguments


def ffmpeg_binary(preferred: str = "ffmpeg") -> str:
    return shutil.which(preferred) or preferred
