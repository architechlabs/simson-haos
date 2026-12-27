"""Rooms: any camera, microphone, speaker and screen of the house as one phone.

A room has its own Simson line. Home Assistant answers and places its calls and
joins the devices that are chosen for it. The engine in this folder carries the
media; this module chooses devices, keeps the settings and tells the entities.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields, replace
import logging
from pathlib import Path
import re
import time
from typing import Any
import uuid

from aiohttp import ClientError, ClientTimeout, web
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components.http import KEY_HASS_USER, HomeAssistantView
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.storage import Store
from homeassistant.util.ssl import get_default_context

from ..const import DOMAIN
from ..credential import CredentialKey
from ..devices import find_device
from ..lines import LineError, async_new_password
from ..resolve import ResolveError, outside_number
from .engine import Engine, Plan, RoomLine, Status
from .media import PLAYLIST
from .sip import SipError

_LOGGER = logging.getLogger(__name__)

MAX_ROOMS = 16
STREAM_URL = "/api/simson/room/{name}"
PICTURE_URL = "/api/simson/room/{name}/{file}"
LIVE_URL = "/api/simson/rooms/{room_id}/live"
# A new password needs a moment to reach the voice server.
SETTLE_SECONDS = 90
_SNAPSHOT_INTERVAL = 0.2
_DIAL = re.compile(r"^[0-9*]{2,24}$")


@dataclass(frozen=True)
class RoomSettings:
    """What a person chose for a room.

    camera      a camera entity or empty
    microphone  none, camera (the one above), a camera entity, or phone:<line id>
    speaker     none, screen (sound follows the picture), a media player, or phone:<line id>
    screen      none or a media player
    """

    id: str
    name: str
    camera: str = ""
    microphone: str = "none"
    speaker: str = "none"
    screen: str = "none"
    target: str = ""
    send_video: bool = True
    auto_answer: bool = False
    allowed: tuple[str, ...] = ()
    ring_time: int = 30
    extension: str = ""
    endpoint_id: str = ""

    def checked(self) -> "RoomSettings":
        """Reject anything a dashboard or service could not have meant."""
        def entity(value: str, domain: str) -> bool:
            return re.fullmatch(rf"{domain}\.[a-z0-9_]{{1,200}}", value) is not None

        phone = re.compile(r"phone:[A-Za-z0-9-]{1,64}")
        name = self.name.strip()
        if not name or len(name) > 60 or not name.isprintable():
            raise ValueError("Give the room a name of up to 60 characters.")
        if self.camera and not entity(self.camera, "camera"):
            raise ValueError("Choose a camera entity.")
        if self.microphone not in ("none", "camera") and not entity(self.microphone, "camera") and not phone.fullmatch(self.microphone):
            raise ValueError("Choose a camera or a phone as the microphone.")
        if self.microphone == "camera" and not self.camera:
            raise ValueError("Choose the camera whose microphone this room uses.")
        if self.speaker not in ("none", "screen") and not entity(self.speaker, "media_player") and not phone.fullmatch(self.speaker):
            raise ValueError("Choose a media player or a phone as the speaker.")
        if self.screen != "none" and not entity(self.screen, "media_player"):
            raise ValueError("Choose a media player as the screen.")
        if len(self.target) > 24 or len(self.allowed) > 64 or not 10 <= self.ring_time <= 60:
            raise ValueError("Check the number to call and the ring time.")
        return replace(self, name=name, target=self.target.strip())


EDITABLE = tuple(item.name for item in fields(RoomSettings) if item.name not in ("id", "extension", "endpoint_id"))


def merge(settings: RoomSettings, changes: dict[str, Any]) -> RoomSettings:
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise ValueError(f"Unknown room setting: {', '.join(sorted(unknown))}")
    try:
        if "allowed" in changes:
            changes = {**changes, "allowed": tuple(str(item).strip() for item in changes["allowed"] if str(item).strip())}
        return replace(settings, **changes).checked()
    except (TypeError, AttributeError):
        raise ValueError("Check the room settings.") from None


def dial_string(target: str, extension: str, lines: list[dict[str, Any]]) -> str:
    """What the room's line dials. Outside numbers need a line that allows this room."""
    value = target.strip()
    if not value:
        raise ResolveError("Choose who this room calls first.")
    if value == extension:
        raise ResolveError("A room cannot call itself.")
    if _DIAL.fullmatch(value) and (value.startswith("*") or len(value) <= 8):
        return value
    number = outside_number(value)
    usable = sorted((line for line in lines if extension in line["extensions"]), key=lambda line: line["online"] is False)
    if not usable:
        raise ResolveError(f"Allow extension {extension} on an outgoing line in Simson, then this room can call outside numbers.")
    return usable[0]["prefix"] + number


@dataclass
class Room:
    """One room, as the entities see it."""

    manager: "RoomManager"
    settings: RoomSettings
    status: Status = field(default_factory=Status)
    problem: str = ""  # why the line itself is not ready
    line: RoomLine | None = None
    active: RoomSettings | None = None  # settings of the running call, with its one-time choices
    listeners: list[Callable[[], None]] = field(default_factory=list)
    playing: list[str] = field(default_factory=list)
    password: str = ""
    password_time: float = 0.0
    connecting: asyncio.Task[None] | None = None
    snapshots: asyncio.Task[None] | None = None
    removed: bool = False

    @property
    def id(self) -> str:
        return self.settings.id

    @property
    def ready(self) -> bool:
        return self.line is not None and self.status.line == "ready"

    @callback
    def changed(self) -> None:
        for listener in tuple(self.listeners):
            listener()

    def listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def describe(self) -> dict[str, Any]:
        """For the dashboard. Never contains the password or stream addresses."""
        shown = asdict(self.settings)
        shown.pop("endpoint_id")
        shown["picture"] = self.manager.picture_entity(self)
        status = self.status
        return {**shown, "allowed": list(self.settings.allowed), "line": status.line if self.line else "connecting", "call": status.call, "peer": status.peer, "peer_name": status.peer_name,
                "outgoing": status.outgoing, "since": status.since, "receiving_video": status.receiving_video, "sending_video": status.sending_video,
                "problem": self.problem or status.problem}


class RoomManager:
    """Owns the rooms of one location. Nothing runs until the first room exists."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        self.hass, self.entry = hass, entry
        self.rooms: dict[str, Room] = {}
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.rooms.{entry.entry_id}")
        self._engine: Engine | None = None
        self._engine_lock = asyncio.Lock()
        self._added: list[Callable[[Room], None]] = []
        self._changed: list[Callable[[], None]] = []
        self._closing = False

    @property
    def coordinator(self) -> Any:
        return self.entry.runtime_data.coordinator

    # ---- lifetime ------------------------------------------------------------

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        for item in saved.get("rooms", []):
            try:
                settings = RoomSettings(**{**item, "allowed": tuple(item.get("allowed", ()))}).checked()
            except (TypeError, ValueError):
                _LOGGER.warning("Skipped a saved Simson room that this version cannot read")
                continue
            self.rooms[settings.id] = Room(self, settings)

    async def async_forget(self) -> None:
        await self._store.async_remove()

    @callback
    def start(self) -> None:
        self.entry.async_on_unload(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._on_stop))
        for room in self.rooms.values():
            self._connect(room)

    async def _on_stop(self, _event: Any) -> None:
        await self.async_stop()

    async def async_stop(self) -> None:
        self._closing = True
        await asyncio.gather(*(self._disconnect(room) for room in self.rooms.values()), return_exceptions=True)
        engine, self._engine = self._engine, None
        if engine:
            await self.hass.async_add_executor_job(engine.stop)

    async def _running_engine(self) -> Engine:
        async with self._engine_lock:
            if self._engine is None:
                ffmpeg = getattr(self.hass.data.get("ffmpeg"), "binary", None) or "ffmpeg"

                def launch() -> Engine:
                    engine = Engine(ffmpeg)
                    engine.start()
                    return engine

                self._engine = await self.hass.async_add_executor_job(launch)
            return self._engine

    # ---- settings --------------------------------------------------------------

    def on_added(self, listener: Callable[[Room], None]) -> None:
        """Tell a platform about every room, now and later."""
        self._added.append(listener)
        for room in self.rooms.values():
            listener(room)

    def on_change(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._changed.append(listener)
        return lambda: self._changed.remove(listener)

    @callback
    def _announce(self, room: Room) -> None:
        room.changed()
        for listener in tuple(self._changed):
            listener()

    async def _save(self) -> None:
        await self._store.async_save({"rooms": [{**asdict(room.settings), "allowed": list(room.settings.allowed)} for room in self.rooms.values()]})

    async def async_create(self, changes: dict[str, Any]) -> Room:
        if len(self.rooms) >= MAX_ROOMS:
            raise ValueError(f"A location can have up to {MAX_ROOMS} rooms.")
        settings = merge(RoomSettings(id=str(uuid.uuid4()), name=str(changes.get("name") or "")), changes)
        room = Room(self, settings)
        await self._renew(room)  # Fails here, with words, when Simson has no line for it.
        self.rooms[settings.id] = room
        await self._save()
        for listener in tuple(self._added):
            listener(room)
        self._connect(room)
        self._announce(room)
        self.entry.async_create_background_task(self.hass, self.coordinator.async_request_refresh(), "Simson room refresh")
        return room

    async def async_update(self, room: Room, changes: dict[str, Any]) -> None:
        renamed = changes.get("name", room.settings.name) != room.settings.name
        room.settings = merge(room.settings, changes)
        await self._save()
        if renamed:
            device = find_device(self.hass, self.entry.entry_id, f"room:{room.id}")
            if device:
                dr.async_get(self.hass).async_update_device(device.id, name=room.settings.name)
        self._announce(room)

    async def async_remove(self, room: Room) -> None:
        room.removed = True
        await self._disconnect(room)
        self.rooms.pop(room.id, None)
        await self._save()
        coordinator = self.coordinator
        try:
            await coordinator.api.release_line(coordinator.tenant_id, coordinator.site_id, room.id)
        except Exception as error:  # noqa: BLE001 - the room is gone here even when Simson is not reachable
            _LOGGER.warning("Simson could not release the line of a removed room: %s", type(error).__name__)
        device = find_device(self.hass, self.entry.entry_id, f"room:{room.id}")
        if device:
            dr.async_get(self.hass).async_remove_device(device.id)
        self._announce(room)

    def find(self, wanted: str | None) -> Room:
        """Find a room by id, name or extension. The only room needs no name."""
        text = str(wanted or "").strip().casefold()
        matches = [room for room in self.rooms.values() if not text or text in (room.id, room.settings.name.casefold(), room.settings.extension)]
        if len(matches) == 1:
            return matches[0]
        if not self.rooms:
            raise ServiceValidationError("There is no Simson room yet. Add one with the Simson room card.")
        raise ServiceValidationError(f"There is no Simson room “{wanted}”." if text and not matches else "Say which Simson room to use.")

    # ---- the line -----------------------------------------------------------------

    async def _renew(self, room: Room) -> None:
        """Get a new password for the room's line. It is only ever kept in memory."""
        key = await self.hass.async_add_executor_job(CredentialKey)
        result = await async_new_password(self.hass, self.entry, room.id, room.settings.name, "room", key.public_key)
        coordinator, line = self.coordinator, result["line"]
        room.password = key.open(result["credential"], coordinator.tenant_id, coordinator.site_id, line["endpoint_id"])
        room.password_time = time.monotonic()
        if (line["extension"], line["endpoint_id"]) != (room.settings.extension, room.settings.endpoint_id):
            room.settings = replace(room.settings, extension=line["extension"], endpoint_id=line["endpoint_id"])
            if room.id in self.rooms:
                await self._save()

    def _connect(self, room: Room, delay: float = 0) -> None:
        if self._closing or room.removed or room.connecting and not room.connecting.done():
            return
        room.connecting = self.entry.async_create_background_task(self.hass, self._open(room, delay), f"Simson room {room.settings.name}")

    async def _open(self, room: Room, delay: float) -> None:
        await asyncio.sleep(delay)
        wait = 5.0
        while not self._closing and not room.removed:
            try:
                if not room.password:
                    await self._renew(room)
                await self._register(room)
                room.problem = ""
                self._announce(room)
                return
            except LineError as error:
                room.problem = str(error)
                if error.code == "sign_in":
                    wait = 300
            except ValueError as error:
                room.problem = str(error)
            except (OSError, SipError) as error:
                room.problem = "The room could not reach Simson. Trying again."
                _LOGGER.debug("Room line failed to start: %s", error)
            self._announce(room)
            await asyncio.sleep(wait)
            wait = min(wait * 2, 300)

    async def _register(self, room: Room) -> None:
        coordinator = self.coordinator
        connection = coordinator.data.sip or {}
        realm = connection.get("realm")
        if not realm or not connection.get("port"):
            raise ValueError("This location has no secure phone connection yet. Turn it on in Simson.")
        engine = await self._running_engine()
        known = coordinator.data.extensions.get(room.settings.endpoint_id)
        loop = self.hass.loop

        async def launch() -> RoomLine:
            line = RoomLine(engine, room.settings.extension, room.password, host=realm, port=int(connection["port"]),
                            realm=(known.registration_realm if known else None) or realm, server_name=realm, tls=get_default_context(),
                            on_status=lambda status: loop.call_soon_threadsafe(self._status, room, line, status),
                            on_login_rejected=lambda: loop.call_soon_threadsafe(self._rejected, room, line))
            line.start()
            return line

        room.line = await engine.submit(launch())

    async def _disconnect(self, room: Room) -> None:
        if room.connecting:
            room.connecting.cancel()
            await asyncio.gather(room.connecting, return_exceptions=True)
        line, room.line = room.line, None
        if line and self._engine:
            try:
                async with asyncio.timeout(8):
                    await self._engine.submit(line.stop())
            except (TimeoutError, SipError):
                _LOGGER.debug("A room line did not close in time")
        await self._leave_devices(room)

    @callback
    def _rejected(self, room: Room, line: RoomLine) -> None:
        """The server does not accept the password: too new, or replaced elsewhere."""
        if room.line is not line:
            return
        room.line = None
        if time.monotonic() - room.password_time < SETTLE_SECONDS:
            self._connect(room, 3)
            return
        room.password = ""
        self._connect(room, 5)

    # ---- calls -----------------------------------------------------------------------

    @callback
    def _status(self, room: Room, line: RoomLine, status: Status) -> None:
        if room.line is not None and room.line is not line:
            return
        before, room.status = room.status, status
        if status.call == "ringing" and before.call != "ringing" and self._welcome(room, status):
            self.entry.async_create_background_task(self.hass, self._auto_answer(room), "Simson room answer")
        if status.speaker_stream and status.speaker_stream != before.speaker_stream:
            self._run(room, self._play_sound(room, status.speaker_stream))
        if status.tv_stream and status.tv_stream != before.tv_stream:
            self._run(room, self._show_picture(room, status.tv_stream))
        if status.call == "idle" and before.call != "idle":
            self._run(room, self._leave_devices(room))
        self._announce(room)

    @staticmethod
    def _welcome(room: Room, status: Status) -> bool:
        return room.settings.auto_answer and (not room.settings.allowed or status.peer in room.settings.allowed)

    def _run(self, room: Room, work: Any) -> None:
        self.entry.async_create_background_task(self.hass, work, f"Simson room devices {room.settings.name}")

    async def _auto_answer(self, room: Room) -> None:
        try:
            await self.async_answer(room)
        except HomeAssistantError as error:
            _LOGGER.warning("The room %s could not answer: %s", room.settings.name, error)

    def _phone(self, value: str, settings: RoomSettings) -> str:
        """The number behind phone:<line id>, or behind a plain extension from a service."""
        wanted = value.removeprefix("phone:")
        for phone in self.coordinator.data.extensions.values():
            if wanted in (phone.id, phone.extension) and not phone.gateway:
                if phone.id == settings.endpoint_id:
                    raise ServiceValidationError("A room cannot use itself as a phone.")
                if not phone.enabled:
                    raise ServiceValidationError(f"Extension {phone.extension} is turned off.")
                return phone.extension
        raise ServiceValidationError("The phone chosen for this room no longer exists.")

    async def _stream(self, entity: str) -> str | None:
        from homeassistant.components.camera import async_get_stream_source

        try:
            async with asyncio.timeout(10):
                return await async_get_stream_source(self.hass, entity)
        except (HomeAssistantError, TimeoutError) as error:
            raise ServiceValidationError(f"{self._label(entity)} is not available right now.") from error

    def _label(self, entity: str) -> str:
        state = self.hass.states.get(entity)
        return state.name if state else entity

    async def _plan(self, settings: RoomSettings, target: str) -> Plan:
        """Turn the chosen entities into addresses, checking all of them before the call."""
        plan: dict[str, Any] = {"target": target, "video": settings.send_video or settings.screen != "none" or settings.speaker == "screen", "timeout": settings.ring_time,
                                "tv": settings.screen != "none"}
        if settings.camera and settings.send_video:
            plan["camera_url"] = await self._stream(settings.camera)
            plan["camera_snapshots"] = plan["camera_url"] is None
        if settings.microphone.startswith("phone:"):
            plan.update(microphone="phone", microphone_phone=self._phone(settings.microphone, settings))
        elif settings.microphone != "none":
            source = settings.camera if settings.microphone == "camera" else settings.microphone
            url = plan.get("camera_url") if source == settings.camera and plan.get("camera_url") else await self._stream(source)
            if url is None:
                raise ServiceValidationError(f"{self._label(source)} sends no sound. Choose another microphone.")
            plan.update(microphone="camera", microphone_url=url)
        if settings.speaker.startswith("phone:"):
            plan.update(speaker="phone", speaker_phone=self._phone(settings.speaker, settings))
        elif settings.speaker == "screen" or settings.speaker == settings.screen != "none":
            plan["speaker"] = "screen"
        elif settings.speaker != "none":
            plan["speaker"] = "player"
        return Plan(**plan)

    def _choices(self, room: Room, changes: dict[str, Any]) -> RoomSettings:
        try:
            return merge(room.settings, {key: value for key, value in changes.items() if value is not None})
        except ValueError as error:
            raise ServiceValidationError(str(error)) from error

    async def _do(self, room: Room, work: Callable[[RoomLine], Any]) -> None:
        if not room.line or not self._engine:
            raise HomeAssistantError(room.problem or "The room is still connecting to Simson.")
        try:
            await self._engine.submit(work(room.line))
        except SipError as error:
            words = {486: "This room is already in a call.", 487: "Nobody is calling this room.", 503: "The room is still connecting to Simson."}
            raise ServiceValidationError(words.get(error.status, str(error))) from error

    async def async_call(self, room: Room, changes: dict[str, Any] | None = None) -> None:
        """Call from this room. changes apply to this call only."""
        settings = self._choices(room, changes or {})
        if room.status.call != "idle":
            raise ServiceValidationError("This room is already in a call.")
        try:
            target = dial_string(settings.target, settings.extension, self.coordinator.data.outbound_routes)
        except ResolveError as error:
            raise ServiceValidationError(str(error)) from error
        plan = await self._plan(settings, target)
        room.active = settings
        await self._do(room, lambda line: line.call(plan))
        self._watch_snapshots(room, plan)

    async def async_answer(self, room: Room, changes: dict[str, Any] | None = None) -> None:
        settings = self._choices(room, changes or {})
        plan = await self._plan(settings, "")
        room.active = settings
        await self._do(room, lambda line: line.answer(plan))
        self._watch_snapshots(room, plan)

    async def async_end(self, room: Room) -> None:
        if room.line and self._engine:
            await self._do(room, lambda line: line.end())

    # ---- devices ----------------------------------------------------------------------

    def _watch_snapshots(self, room: Room, plan: Plan) -> None:
        if not plan.camera_snapshots:
            return
        if room.snapshots:
            room.snapshots.cancel()
        room.snapshots = self.entry.async_create_background_task(self.hass, self._snapshots(room, room.active.camera), "Simson room camera")

    async def _snapshots(self, room: Room, camera: str) -> None:
        """Feed still pictures from a camera that offers no stream address."""
        from homeassistant.components.camera import async_get_image

        while room.status.call != "idle" and room.line and self._engine and self._engine.loop:
            begin = time.monotonic()
            try:
                image = await async_get_image(self.hass, camera, timeout=5)
                self._engine.loop.call_soon_threadsafe(room.line.snapshot, image.content)
            except HomeAssistantError:
                await asyncio.sleep(1)
            await asyncio.sleep(max(0.02, _SNAPSHOT_INTERVAL - (time.monotonic() - begin)))

    async def _media(self, service: str, data: dict[str, Any], domain: str = "media_player") -> None:
        async with asyncio.timeout(20):
            await self.hass.services.async_call(domain, service, data, blocking=True)

    async def _play_sound(self, room: Room, stream: str) -> None:
        """Play the other side on the chosen speaker, or on the screen when there is no picture."""
        settings = room.active or room.settings
        player = settings.screen if settings.speaker == "screen" else settings.speaker
        if not player.startswith("media_player."):
            return
        try:
            address = get_url(self.hass, prefer_external=False) + STREAM_URL.format(name=stream)
            room.playing.append(player)
            await self._media("play_media", {"entity_id": player, "media_content_id": address, "media_content_type": "music",
                                             "extra": {"title": f"Simson call, {settings.name}", "stream_type": "LIVE"}})
        except NoURLAvailableError:
            self._report(room, "Set a local network address in Home Assistant so that speakers can play the call.")
        except (HomeAssistantError, TimeoutError, ValueError) as error:
            _LOGGER.debug("Speaker failed: %s", error)
            self._report(room, f"{self._label(player)} could not play the call.")

    async def _show_picture(self, room: Room, stream: str) -> None:
        """Send the other side's video to the TV."""
        settings = room.active or room.settings
        if settings.screen == "none":
            return
        try:
            address = get_url(self.hass, prefer_external=False) + PICTURE_URL.format(name=stream, file=PLAYLIST)
            room.playing.append(settings.screen)
            await self._media("play_media", {"entity_id": settings.screen, "media_content_id": address, "media_content_type": "application/vnd.apple.mpegurl",
                                             "extra": {"title": f"Simson call, {settings.name}", "stream_type": "LIVE"}})
        except NoURLAvailableError:
            self._report(room, "Set a local network address in Home Assistant so that the TV can show the call.")
        except (HomeAssistantError, TimeoutError, ValueError) as error:
            _LOGGER.debug("Screen failed: %s", error)
            self._report(room, f"{self._label(settings.screen)} could not show the call.")

    @callback
    def _report(self, room: Room, problem: str) -> None:
        room.status = replace(room.status, problem=problem)
        self._announce(room)

    async def _leave_devices(self, room: Room) -> None:
        if room.snapshots:
            room.snapshots.cancel()
            room.snapshots = None
        players, room.playing, room.active = list(dict.fromkeys(room.playing)), [], None
        for player in players:
            try:
                await self._media("media_stop", {"entity_id": player})
            except (HomeAssistantError, TimeoutError, ValueError) as error:
                _LOGGER.debug("A player did not stop: %s", error)

    async def async_open_stream(self, name: str) -> Any | None:
        """Open a call's sound for a speaker. The name is the permission."""
        if not any(room.status.speaker_stream == name for room in self.rooms.values() if name):
            return None
        return await self._fetch(name)

    async def async_still(self, room: Room, width: int | None = None) -> bytes | None:
        """A picture of the other side for cards, notifications and automations."""
        if not room.status.receiving_video or room.line is None or self._engine is None:
            return None
        try:
            return await self._engine.submit(room.line.still(width))
        except SipError:
            return None  # The engine is stopping.

    async def async_open_live(self, room: Room) -> Any | None:
        """Open a call's picture for a dashboard. The caller checked who is asking."""
        return await self._fetch(room.status.live_stream) if room.status.live_stream else None

    async def _fetch(self, name: str) -> Any | None:
        engine = self._engine
        if engine is None:
            return None
        return await async_get_clientsession(self.hass).get(f"http://127.0.0.1:{engine.server.port}/{name}", timeout=ClientTimeout(total=None, connect=3, sock_read=20))

    def picture_entity(self, room: Room) -> str | None:
        """The camera entity that shows the other side."""
        return er.async_get(self.hass).async_get_entity_id("camera", DOMAIN, f"{room.id}_incoming")

    def picture_file(self, name: str, file: str) -> Path | None:
        """One part of a call's picture for a TV. The name is the permission."""
        folder = self._engine.folders.get(name) if self._engine else None
        if folder is None or file != PLAYLIST and not re.fullmatch(r"\d{5,9}\.ts", file):
            return None
        return Path(folder) / file


class RoomSoundView(HomeAssistantView):
    """Serves the sound of a running call to speakers, which cannot sign in."""

    url = STREAM_URL
    name = "api:simson:room"
    requires_auth = False
    cors_allowed = True  # Cast devices ask from another origin.

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def head(self, request: web.Request, name: str) -> web.Response:
        """Some speakers look before they play."""
        return web.Response(headers={"Content-Type": "audio/mpeg", "Cache-Control": "no-store"})

    async def get(self, request: web.Request, name: str) -> web.StreamResponse:
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            runtime = getattr(entry, "runtime_data", None)
            if runtime is None or runtime.rooms is None:
                continue
            try:
                source = await runtime.rooms.async_open_stream(name)
            except (ClientError, TimeoutError):
                source = None
            if source is None:
                continue
            return await _pass_on(request, source, "audio/mpeg")
        raise web.HTTPNotFound


async def _pass_on(request: web.Request, source: Any, kind: str) -> web.StreamResponse:
    """Hand a live stream to a player until either side leaves."""
    response = web.StreamResponse(headers={"Content-Type": kind, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Accel-Buffering": "no"})
    try:
        await response.prepare(request)
        async for data in source.content.iter_any():
            await response.write(data)
    except (ClientError, ConnectionError, TimeoutError):
        pass  # The call ended or the player left.
    finally:
        source.close()
    return response


class RoomLiveView(HomeAssistantView):
    """Serves the picture of a running call to a dashboard, with hardly any delay."""

    url = LIVE_URL
    name = "api:simson:room:live"

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def get(self, request: web.Request, room_id: str) -> web.StreamResponse:
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            runtime = getattr(entry, "runtime_data", None)
            room = runtime.rooms.rooms.get(room_id) if runtime and runtime.rooms else None
            if room is None:
                continue
            camera = runtime.rooms.picture_entity(room)
            if camera is None or not request[KEY_HASS_USER].permissions.check_entity(camera, POLICY_READ):
                raise web.HTTPForbidden
            try:
                source = await runtime.rooms.async_open_live(room)
            except (ClientError, TimeoutError):
                source = None
            if source is not None:
                return await _pass_on(request, source, "video/mp4")
        raise web.HTTPNotFound


class RoomPictureView(HomeAssistantView):
    """Serves the picture of a running call to a TV, which cannot sign in."""

    url = PICTURE_URL
    name = "api:simson:room:picture"
    requires_auth = False
    cors_allowed = True

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def get(self, request: web.Request, name: str, file: str) -> web.Response:
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            runtime = getattr(entry, "runtime_data", None)
            path = runtime.rooms.picture_file(name, file) if runtime else None
            if path is None:
                continue
            try:
                body = await self._hass.async_add_executor_job(path.read_bytes)
            except OSError:
                break
            kind = "application/vnd.apple.mpegurl" if file == PLAYLIST else "video/mp2t"
            return web.Response(body=body, headers={"Content-Type": kind, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
        raise web.HTTPNotFound
