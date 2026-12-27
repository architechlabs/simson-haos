"""Room calls: a line that Home Assistant answers itself, wired to any mix of devices.

Everything here runs on its own thread and event loop, so a busy Home Assistant
does not make a call stutter.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, replace
import logging
import secrets
import shutil
import socket
import ssl
import struct
import threading
import time
from typing import Any

from . import media, sdp
from .live import LivePicture, jpeg
from .sip import Call, LoginRejected, SipError, SipPhone
from .srtp import Srtp, new_key

_LOGGER = logging.getLogger(__name__)

MEDIA_TIMEOUT = 20


@dataclass(frozen=True)
class Plan:
    """The devices of one call. Addresses are already resolved."""

    target: str = ""
    video: bool = True
    camera_url: str | None = None
    camera_snapshots: bool = False
    microphone: str = "none"  # none, camera, phone
    microphone_url: str | None = None
    microphone_phone: str = ""
    speaker: str = "none"  # none, player, screen, phone
    speaker_phone: str = ""
    tv: bool = False  # Also pack the received picture for a TV.
    timeout: int = 30

    @property
    def has_camera(self) -> bool:
        return self.video and (self.camera_url is not None or self.camera_snapshots)

    @property
    def phones(self) -> list[str]:
        chosen = [self.microphone_phone if self.microphone == "phone" else "", self.speaker_phone if self.speaker == "phone" else ""]
        return list(dict.fromkeys(number for number in chosen if number))


@dataclass(frozen=True)
class Status:
    """What Home Assistant shows for a room."""

    line: str = "connecting"  # connecting, ready, reconnecting, login_rejected
    call: str = "idle"  # idle, calling, ringing, connecting, active
    peer: str = ""
    peer_name: str = ""
    outgoing: bool = False
    since: float | None = None
    receiving_video: bool = False
    sending_video: bool = False
    screen_url: str = ""
    speaker_stream: str = ""
    tv_stream: str = ""
    live_stream: str = ""
    problem: str = ""


class Leg:
    """The media of one call: its ports, keys and audio timing."""

    def __init__(self, engine: "Engine", *, video: bool, send_video: bool, on_audio: Callable[[bytes], None],
                 on_video: Callable[[bytes], None] | None = None) -> None:
        self.engine = engine
        self.video_wanted, self.send_video = video, send_video
        self.out = media.AudioQueue()
        self._on_audio, self._on_video = on_audio, on_video
        self.audio: media.RtpPort | None = None
        self.video: media.RtpPort | None = None
        self.video_agreed = False
        self._keys = {"audio": new_key(), "video": new_key()}
        self._public: dict[str, tuple[str, int]] = {}
        self._session, self._version = secrets.randbits(31), 0
        self._timestamp = secrets.randbits(31)
        self._address = "127.0.0.1"
        self.active = False

    async def open(self, phone: SipPhone) -> None:
        self._address = phone.local_address
        self.audio = await media.RtpPort.open(lambda kind, marker, stamp, payload, packet: self._on_audio(payload) if kind == 0 else None)
        ports = [("audio", self.audio)]
        if self.video_wanted:
            self.video = await media.RtpPort.open(self._video_packet)
            ports.append(("video", self.video))
        self._public = {kind: (self._address, port.port) for kind, port in ports}
        if media.private_address(self._address) and not media.private_address(phone.server_address):
            stun = await self.engine.stun_address()
            if stun:
                found = await asyncio.gather(*(port.public_address(stun) for _, port in ports))
                self._public.update({kind: address for (kind, _), address in zip(ports, found) if address})

    def _video_packet(self, kind: int, marker: bool, timestamp: int, payload: bytes, packet: bytes) -> None:
        if self.video and self._on_video and kind == self.video.payload_type:
            self._on_video(packet)

    def _describe(self, kind: str, secure: bool, tag: str = "1", payload: int = 96, direction: str = "sendrecv", tones: int = 101) -> sdp.Media:
        address, port = self._public[kind]
        key = self._keys[kind] if secure else None
        if kind == "audio":
            return sdp.audio(port, address, key, tag=tag, tones=tones)
        return sdp.video(port, address, key, tag=tag, payload=payload, direction=direction)

    def _build(self, items: list[sdp.Media]) -> bytes:
        self._version += 1
        return sdp.build(self._public["audio"][0], self._session, self._version, items)

    def offer(self, secure: bool = True) -> bytes:
        items = [self._describe("audio", secure)]
        if self.video_wanted:
            items.append(self._describe("video", secure, direction="sendrecv" if self.send_video else "recvonly"))
        return self._build(items)

    def _connect(self, kind: str, remote: sdp.Media, codec: str, *, answered: bool) -> bool:
        port = self.audio if kind == "audio" else self.video
        payload = remote.payload(codec)
        if port is None or not remote.port or payload is None or not remote.address:
            return False
        if remote.secure and not remote.crypto:
            raise ValueError("No supported media encryption")
        fresh = port.remote is None
        if fresh or port.remote[0] == remote.address:
            port.remote = remote.address, remote.port
        port.payload_type = payload
        port.rtcp_port = 0 if remote.rtcp_mux else remote.port + 1
        if remote.secure:
            port.sending = port.sending or Srtp(self._keys[kind])
            if fresh or getattr(port, "remote_key", None) != remote.crypto[0][1]:
                port.receiving = Srtp(remote.crypto[0][1])
                port.remote_key = remote.crypto[0][1]
        port.last_received = time.monotonic()
        return True

    def accept_answer(self, body: bytes) -> None:
        lines = sdp.parse(body)
        audio = next((item for item in lines if item.kind == "audio"), None)
        if audio is None or not self._connect("audio", audio, "PCMU", answered=True):
            raise ValueError("The other side offered no usable audio")
        video = next((item for item in lines if item.kind == "video"), None)
        self.video_agreed = bool(video and self.video and self._connect("video", video, "H264", answered=True))
        self.active = True

    def answer(self, body: bytes) -> bytes:
        """Answer an offer line by line. Also used when the other side changes a running call."""
        items: list[sdp.Media] = []
        done: set[str] = set()
        for offered in sdp.parse(body):
            codec = {"audio": "PCMU", "video": "H264"}.get(offered.kind, "")
            if offered.kind in done or not codec or not self._connect(offered.kind, offered, codec, answered=False):
                items.append(sdp.rejected(offered))
                continue
            done.add(offered.kind)
            tag = offered.crypto[0][0] if offered.crypto else "1"
            if offered.kind == "audio":
                tones = next((number for number, name in offered.codecs.items() if name.lower().startswith("telephone-event/8000")), 101)
                items.append(self._describe("audio", offered.secure, tag, tones=tones))
            else:
                direction = sdp.reverse(offered.direction)
                if not self.send_video:
                    direction = {"sendrecv": "recvonly", "sendonly": "inactive"}.get(direction, direction)
                items.append(self._describe("video", offered.secure, tag, offered.payload("H264"), direction))
        if "audio" not in done:
            raise ValueError("The other side offered no usable audio")
        self.video_agreed = "video" in done
        self.active = True
        return self._build(items)

    def tick(self, count: int) -> None:
        if self.active and self.audio:
            self._timestamp += media.FRAME
            self.audio.send(self._timestamp, self.out.get(), payload_type=0)

    def close(self) -> None:
        self.active = False
        for port in (self.audio, self.video):
            if port:
                port.close()


class _LocalVideo(asyncio.DatagramProtocol):
    """Receives the camera's packets from ffmpeg."""

    def __init__(self, deliver: Callable[[int, bool, bytes], None]) -> None:
        self._deliver = deliver
        self.port = 0

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        sock = transport.get_extra_info("socket")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self.port = sock.getsockname()[1]

    def datagram_received(self, data: bytes, source: tuple[str, int]) -> None:
        if len(data) > 12 and data[0] >> 6 == 2 and not 192 <= data[1] <= 223:
            self._deliver(struct.unpack_from("!I", data, 4)[0], bool(data[1] & 128), data[12 + 4 * (data[0] & 15):])


class RoomLine:
    """One registered line and at most one call."""

    def __init__(self, engine: "Engine", extension: str, password: str, *, host: str, port: int, realm: str, server_name: str,
                 tls: ssl.SSLContext | None, on_status: Callable[[Status], None], on_login_rejected: Callable[[], None]) -> None:
        self.engine = engine
        self.status = Status()
        self._on_status, self._on_login_rejected = on_status, on_login_rejected
        self.phone = SipPhone(host, port, realm, extension, password, tls=tls, server_name=server_name,
                              on_state=lambda state: self._update(line=state), on_call=self._offered)
        self._task: asyncio.Task[None] | None = None
        self._job: asyncio.Task[None] | None = None
        self._call: Call | None = None
        self._leg: Leg | None = None
        self._plan = Plan()
        self._room: dict[str, tuple[Call, Leg]] = {}
        self._processes: list[media.Process] = []
        self._streams: list[str] = []
        self._transports: list[asyncio.BaseTransport] = []
        self._snapshots: media.Process | None = None
        self._speaker: media.Process | None = None
        self._screen: tuple[asyncio.DatagramTransport, int, int | None] | None = None
        self._screen_audio_sequence = 0
        self._viewers: media.Broadcast | None = None
        self._live: LivePicture | None = None
        self._tv = ""  # Name of the folder with the picture for the TV.
        self._ending = ""

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        try:
            await self.phone.run()
        except LoginRejected:
            self._on_login_rejected()

    async def stop(self) -> None:
        await self.end()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    def _update(self, **changes: Any) -> None:
        status = replace(self.status, **changes)
        if status != self.status:
            self.status = status
            self._on_status(status)

    # ---- control -------------------------------------------------------------

    def _offered(self, call: Call) -> None:
        if self._call or self._job:
            call.reject(486, "Busy Here")
            return
        self._call = call
        self._update(call="ringing", peer=call.peer, peer_name=call.name, outgoing=False, since=time.time(), problem="")
        call.ended.add_done_callback(lambda _: self._missed(call))

    def _missed(self, call: Call) -> None:
        if self._call is call and self._job is None:
            self._call = None
            self._update(call="idle", since=None)

    async def call(self, plan: Plan) -> None:
        if self._call or self._job:
            raise SipError(486)
        if self.status.line != "ready":
            raise SipError(503)
        self._plan = plan
        self._ending = ""
        self._call = self.phone.dial(plan.target)
        self._update(call="calling", peer=plan.target, peer_name="", outgoing=True, since=time.time(), problem="")
        self._job = asyncio.create_task(self._hold(self._place()))

    async def answer(self, plan: Plan) -> None:
        if self._call is None or self._job or self.status.call != "ringing":
            raise SipError(487)
        self._plan = plan
        self._ending = ""
        self._update(call="connecting")
        self._job = asyncio.create_task(self._hold(self._pick_up()))

    async def end(self) -> None:
        call, job = self._call, self._job
        if call is None:
            return
        await call.hangup()
        if job:
            await asyncio.wait({job}, timeout=6)

    async def _hold(self, connect: Coroutine[Any, Any, None]) -> None:
        """Run one call from start to finish and always release its devices."""
        problem = ""
        try:
            await connect
            self._update(call="active", since=time.time())
            await self._watch()
        except SipError as error:
            problem = "" if error.status == 487 else str(error)
        except (ValueError, OSError) as error:
            _LOGGER.debug("Room call failed: %s", error)
            problem = "The devices could not agree on audio and video."
        except asyncio.CancelledError:
            raise
        except Exception:  # A room must never stay blocked by one failed call.
            _LOGGER.exception("Room call failed")
            problem = "The call could not connect."
        finally:
            await self._release()
            self._update(call="idle", since=None, receiving_video=False, sending_video=False, problem=problem or self._ending)

    async def _release(self) -> None:
        # First, so that players and viewers stop before their stream does.
        self._update(screen_url="", speaker_stream="", tv_stream="", live_stream="")
        calls = [call for call, _ in self._room.values()] + ([self._call] if self._call else [])
        await asyncio.gather(*(call.hangup() for call in calls), return_exceptions=True)
        for leg in [leg for _, leg in self._room.values()] + ([self._leg] if self._leg else []):
            self.engine.ticker.remove(leg.tick)
            leg.close()
        self.engine.ticker.remove(self._feed)
        await asyncio.gather(*(process.stop() for process in self._processes), return_exceptions=True)
        for transport in self._transports:
            transport.close()
        for name in self._streams:
            self.engine.server.remove(name)
        if self._tv:
            shutil.rmtree(self.engine.folders.pop(self._tv), ignore_errors=True)
            self._tv = ""
        self._viewers = self._live = None
        self._processes, self._streams, self._transports, self._room = [], [], [], {}
        self._snapshots = self._speaker = self._screen = self._leg = self._call = self._job = None

    # ---- connecting -------------------------------------------------------------

    async def _open(self) -> Leg:
        plan = self._plan
        self._leg = Leg(self.engine, video=plan.video, send_video=plan.has_camera, on_audio=self._heard, on_video=self._seen)
        await self._leg.open(self.phone)
        await self._start_sources()
        for number in plan.phones:
            self._processes_task(self._ring_room_phone(number))
        return self._leg

    def _processes_task(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self.engine.keep(task)

    async def _place(self) -> None:
        call, leg = self._call, await self._open()
        try:
            answer = await call.invite(leg.offer(), self._plan.timeout)
        except SipError as error:
            # A workspace can turn media encryption off. The signaling stays on TLS.
            if error.status != 488 or call.ended.done():
                raise
            call = self._call = self.phone.dial(self._plan.target)
            answer = await call.invite(leg.offer(secure=False), self._plan.timeout)
        leg.accept_answer(answer)
        await self._connected(call, leg)

    async def _pick_up(self) -> None:
        call = self._call
        offered = any(item.kind == "video" and item.port for item in sdp.parse(call.remote_sdp))
        self._plan = replace(self._plan, video=self._plan.video and offered)
        leg = await self._open()
        call.answer(leg.answer(call.remote_sdp))
        await self._connected(call, leg)

    async def _connected(self, call: Call, leg: Leg) -> None:
        async def reoffer(body: bytes) -> bytes:
            return leg.answer(body)

        call.on_offer = reoffer
        self.engine.ticker.add(leg.tick)
        await self._start_outputs(leg)

    async def _watch(self) -> None:
        call, leg = self._call, self._leg
        asked, gaps = 0.0, 0
        while not call.ended.done():
            await asyncio.wait({call.ended}, timeout=0.25)
            if leg.video and leg.video_agreed:
                seen = leg.video.received > 0
                self._update(receiving_video=seen, sending_video=leg.send_video and leg.video.sent > 0)
                # Phones and browsers send a full picture only when asked. A TV and a new
                # viewer need one often, and lost packets need one to repair the picture.
                every = 1 if not seen or self._tv or leg.video.gaps != gaps else 2 if self._viewers and self._viewers.watched else 15
                if time.monotonic() - asked >= every:
                    asked, gaps = time.monotonic(), leg.video.gaps
                    leg.video.request_keyframe()
                if self._tv and not self.status.tv_stream and media.picture_ready(self.engine.folders[self._tv]):
                    self._update(tv_stream=self._tv)
            if time.monotonic() - leg.audio.last_received > MEDIA_TIMEOUT:
                self._ending = "The connection to the other side was lost."
                return

    # ---- devices ------------------------------------------------------------------

    async def _start_sources(self) -> None:
        plan, leg = self._plan, self._leg
        loop = asyncio.get_running_loop()
        same = plan.microphone == "camera" and plan.has_camera and plan.microphone_url == plan.camera_url and not plan.camera_snapshots
        if plan.has_camera:
            transport, local = await loop.create_datagram_endpoint(lambda: _LocalVideo(self._camera_packet), local_addr=("127.0.0.1", 0))
            self._transports.append(transport)
            self._camera(plan.camera_url or "", local.port, same, plan.camera_snapshots)
        if plan.microphone == "camera" and not same and plan.microphone_url:
            self._camera(plan.microphone_url, None, True, False)

    def _camera(self, url: str, video_port: int | None, audio: bool, snapshots: bool) -> None:
        sound = [audio]

        def failed(error: str) -> None:
            if sound[0] and video_port and ("matches no streams" in error or "does not contain any stream" in error):
                sound[0] = False  # Keep the picture when the camera has no microphone.
                self._update(problem="This camera has no microphone. Choose another microphone.")
            elif self.status.call != "idle":
                self._update(problem="The camera stopped sending. Trying again.")

        process = media.Process(lambda: media.camera_arguments(self.engine.ffmpeg, url, video_port=video_port, audio=sound[0], snapshots=snapshots),
                                on_output=(lambda data: self._leg.out.put(data) if self._leg else None) if audio else None, on_failure=failed, feed=snapshots)
        if snapshots:
            self._snapshots = process
        self._processes.append(process)
        process.start()

    async def still(self, width: int | None = None) -> bytes | None:
        """A JPEG of what the other side sends now."""
        picture = await self._live.still() if self._live else None
        return await jpeg(self.engine.ffmpeg, picture, width) if picture else None

    def snapshot(self, image: bytes) -> None:
        """A still picture from a camera that has no video stream."""
        if self._snapshots:
            self._snapshots.write(image)

    def _camera_packet(self, timestamp: int, marker: bool, payload: bytes) -> None:
        leg = self._leg
        if leg and leg.active and leg.video_agreed and leg.video:
            leg.video.send(timestamp, payload, marker=marker)

    async def _start_outputs(self, leg: Leg) -> None:
        if self._plan.speaker == "screen" and not leg.video_agreed:
            self._plan = replace(self._plan, speaker="player")  # An audio call: the TV plays it like a speaker.
        plan = self._plan
        if plan.speaker == "player":
            stream = media.Broadcast("audio/mpeg")
            self._speaker = media.Process(lambda: media.speaker_arguments(self.engine.ffmpeg), on_output=stream.write, feed=True)
            self._speaker_queue = media.AudioQueue()
            self._processes.append(self._speaker)
            self._speaker.start()
            self.engine.ticker.add(self._feed)
            name = self.engine.server.add(stream, ".mp3")
            self._streams.append(name)
            self._update(speaker_stream=name)
        if leg.video_agreed:
            sound = plan.speaker == "screen"
            video_port, audio_port = media.free_udp_port(), media.free_udp_port() if sound else None
            transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0))
            self._transports.append(transport)
            self._screen = transport, video_port, audio_port
            stream = self._viewers = media.Broadcast("video/mp2t", on_viewer=leg.video.request_keyframe)
            folder = media.memory_folder() if plan.tv else None
            if folder:
                self._tv = secrets.token_urlsafe(32)
                self.engine.folders[self._tv] = folder
            process = media.Process(lambda: media.screen_arguments(self.engine.ffmpeg, sound, folder), on_output=stream.write,
                                    on_failure=lambda _: leg.video.request_keyframe() if leg.video else None, header=media.screen_description(video_port, audio_port))
            self._processes.append(process)
            process.start()
            name = self.engine.server.add(stream, ".ts")
            self._streams.append(name)
            self._live = LivePicture(on_viewer=leg.video.request_keyframe, on_lost=leg.video.request_keyframe)
            live = self.engine.server.add(self._live, ".mp4")
            self._streams.append(live)
            self._update(screen_url=f"http://127.0.0.1:{self.engine.server.port}/{name}", live_stream=live)

    def _feed(self, count: int) -> None:
        if self._speaker:
            self._speaker.write(self._speaker_queue.get())

    def _heard(self, payload: bytes) -> None:
        """Audio from the other side."""
        plan = self._plan
        if plan.speaker == "player" and self._speaker:
            self._speaker_queue.put(payload)
        elif plan.speaker == "phone" and plan.speaker_phone in self._room:
            self._room[plan.speaker_phone][1].out.put(payload)
        elif plan.speaker == "screen" and self._screen and self._screen[2]:
            self._screen_audio_sequence = self._screen_audio_sequence + 1 & 0xFFFF
            header = struct.pack("!BBHII", 0x80, 0, self._screen_audio_sequence, self._screen_audio_sequence * media.FRAME & 0xFFFFFFFF, 1)
            self._screen[0].sendto(header + payload, ("127.0.0.1", self._screen[2]))

    def _seen(self, packet: bytes) -> None:
        """Video from the other side."""
        if self._live:
            self._live.feed(packet)
        if self._screen:
            self._screen[0].sendto(packet[:1] + bytes([packet[1] & 128 | 96]) + packet[2:], ("127.0.0.1", self._screen[1]))

    async def _ring_room_phone(self, number: str) -> None:
        """Use a desk phone as this room's microphone, speaker or both."""
        plan, main = self._plan, self._call
        talks, listens = plan.microphone == "phone" and plan.microphone_phone == number, plan.speaker == "phone" and plan.speaker_phone == number

        def spoken(payload: bytes) -> None:
            if talks and self._leg:
                self._leg.out.put(payload)

        leg = Leg(self.engine, video=False, send_video=False, on_audio=spoken)
        call = self.phone.dial(number)
        try:
            await leg.open(self.phone)
            self._room[number] = call, leg
            body = await call.invite(leg.offer(), max(30, plan.timeout))
            leg.accept_answer(body)
            if self._call is not main or main.ended.done():
                await call.hangup()
                return

            async def reoffer(changed: bytes) -> bytes:
                return leg.answer(changed)

            call.on_offer = reoffer
            self.engine.ticker.add(leg.tick)
            await asyncio.wait({call.ended, main.ended}, return_when=asyncio.FIRST_COMPLETED)
            if not main.ended.done() and self._call is main:
                await main.hangup()  # Putting the room phone down ends the room call.
        except (SipError, ValueError, OSError) as error:
            if self._call is main and not main.ended.done():
                what = "microphone" if talks and not listens else "speaker" if listens and not talks else "phone"
                self._update(problem=f"The room {what} {number} did not join. {error if isinstance(error, SipError) else ''}".strip())
        finally:
            if self._room.get(number, (None,))[0] is not call or self._call is not main:
                self.engine.ticker.remove(leg.tick)
                leg.close()


class Engine:
    """Owns the thread, the 20 ms clock and the local media server of every room."""

    def __init__(self, ffmpeg: str = "ffmpeg", stun: tuple[str, int] | None = media.STUN_SERVER) -> None:
        self.ffmpeg = media.ffmpeg_binary(ffmpeg)
        self._stun = stun
        self._resolved: tuple[float, tuple[str, int]] | None = None
        self.ticker = media.Ticker()
        self.server = media.StreamServer()
        self.folders: dict[str, str] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    def start(self) -> None:
        """Block for the few milliseconds the thread needs to start."""
        if self._thread:
            return
        ready = threading.Event()

        def run() -> None:
            loop = self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self.server.start())
            loop.call_soon(ready.set)
            try:
                loop.run_forever()
            finally:
                self.server.stop()
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.close()

        self._thread = threading.Thread(target=run, name="simson-rooms", daemon=True)
        self._thread.start()
        ready.wait(5)
        self.loop.call_soon_threadsafe(self.ticker.start)

    def stop(self) -> None:
        if self._thread and self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self._thread.join(8)
            self._thread = self.loop = None

    def keep(self, task: asyncio.Task[None]) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def submit(self, work: Coroutine[Any, Any, Any]) -> Any:
        """Run a coroutine on the engine's loop and await it from another loop."""
        if self.loop is None:
            work.close()
            raise SipError(503)
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(work, self.loop))

    async def stun_address(self) -> tuple[str, int] | None:
        if self._stun is None:
            return None
        if self._resolved is None or time.monotonic() - self._resolved[0] > 3600:
            try:
                found = await asyncio.get_running_loop().getaddrinfo(*self._stun, family=socket.AF_INET, type=socket.SOCK_DGRAM)
            except OSError:
                return self._resolved[1] if self._resolved else None
            self._resolved = time.monotonic(), found[0][4]
        return self._resolved[1]
