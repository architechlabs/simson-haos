"""One coordinator per workspace location: a single refresh feeds every entity."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import SimsonApi, SimsonAuthError, SimsonError, SimsonPermissionError
from .const import (
    BUS_EVENT,
    BUS_EXTENSION_EVENT,
    BUS_PHONE_EVENT,
    CONF_CONTACTS,
    CONF_DEFAULT_EXTENSION,
    CONF_DOOR_PHONES,
    CONF_SCAN_ACTIVE,
    CONF_SCAN_IDLE,
    CONF_SITE_ID,
    CONF_TENANT_ID,
    DOMAIN,
    SCAN_INTERVAL_ACTIVE,
    SCAN_INTERVAL_IDLE,
    SLOW_REFRESH_EVERY,
)
from .announce_rules import parse_contacts, words
from .stream import EventStreamer
from .model import (
    Automation,
    CallEvent,
    CallInfo,
    CarrierNumber,
    RingEvent,
    Summary,
    WhatsAppNumber,
    Workspace,
    build_extensions,
    diff_calls,
    diff_presence,
    inbound_phones,
    incoming_lines,
    interval_for,
    outbound_routes,
    parse_automations,
    parse_browser_listener,
    parse_calls,
    parse_numbers,
    parse_runtime,
    parse_summary,
    parse_timestamp,
    parse_whatsapp,
)

if TYPE_CHECKING:
    from .announcer import Announcer
    from .calling import Calls
    from .control import PhoneControl
    from .lines import IceServers
    from .room.manager import RoomManager

_LOGGER = logging.getLogger(__name__)
LIVE_PHASES = ("requesting", "ringing", "active")
# A ring older than this is a replay after a reconnect, not something to react to.
STALE_RING = timedelta(seconds=30)
# Forget a phone whose end was never reported: ringing is short, talking may not be.
LOST_AFTER = {"ringing": 180, "active": 4 * 3600}

type SimsonConfigEntry = ConfigEntry["SimsonRuntime"]


@dataclass
class SimsonRuntime:
    coordinator: "SimsonCoordinator"
    api: SimsonApi
    calls: "Calls"
    rooms: "RoomManager"
    ice: "IceServers"
    announcer: "Announcer"
    control: "PhoneControl"

    async def clear_stuck_calls(self) -> dict[str, list[str]]:
        """End every call and free every phone and line. Says which were freed and which failed."""
        try:
            await self.calls.end_all()
        except HomeAssistantError as error:
            _LOGGER.warning("A call could not be ended normally, freeing the phones instead: %s", error)
        return await self.control.release_all()


@dataclass
class LiveCall:
    """One call in progress, as far as live events told us."""

    phase: str  # ringing or active
    caller: dict[str, str] | None = None
    callee: dict[str, str] | None = None
    seen: float = field(default_factory=time.monotonic)

    def role(self, extension: str) -> str | None:
        """What this call means for one phone: calling, ringing or in_call."""
        for party, waiting in ((self.caller, "calling"), (self.callee, "ringing")):
            if party and party["extension"] == extension:
                return "in_call" if self.phase == "active" else waiting
        return None


@dataclass
class RingingPhone:
    """One phone that rings or talks, from the ringing feed."""

    extension: str
    call_id: str
    state: str  # ringing or active
    seen: float = field(default_factory=time.monotonic)


class SimsonCoordinator(DataUpdateCoordinator[Workspace]):
    """Fetches the location snapshot, who is online and the call list together."""

    config_entry: SimsonConfigEntry

    def __init__(self, hass: HomeAssistant, entry: SimsonConfigEntry, api: SimsonApi) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=timedelta(seconds=entry.options.get(CONF_SCAN_IDLE, SCAN_INTERVAL_IDLE)))
        self.api = api
        self.tenant_id: str = entry.data[CONF_TENANT_ID]
        self.site_id: str = entry.data[CONF_SITE_ID]
        self._previous_calls: dict[str, CallInfo] | None = None
        self._previous_extensions = None
        self._call_listeners: list[Callable[[CallEvent], None]] = []
        self._tick = 0
        self._automations: dict[str, Automation] = {}
        self._numbers: list[CarrierNumber] = []
        self._whatsapp: list[WhatsAppNumber] = []
        self.live_calls: dict[str, LiveCall] = {}
        self._finished: deque[str] = deque(maxlen=64)
        self.last_event: dict[str, Any] | None = None
        self.ringing: dict[str, RingingPhone] = {}  # by ringing leg
        self.last_callers: dict[str, dict[str, Any]] = {}  # by phone id
        self._ring_listeners: list[Callable[[RingEvent], None]] = []
        self.live = False  # True while the live event stream is connected
        self.streamer = EventStreamer(hass, api, self.tenant_id, on_event=self._on_live, on_state=self._on_live_state, on_auth_failed=self._on_stream_auth)

    # ---- live events -----------------------------------------------------

    def _announce(self, event: CallEvent, source: str) -> None:
        call = event.call
        self._track(event)
        payload = {"event": event.kind, "call_id": call.id, "phase": call.phase, "connected_seconds": call.connected_seconds, "site_id": self.site_id, "source": source}
        for role, party in (("caller", event.caller), ("callee", event.callee)):
            payload[f"{role}_extension"] = party["extension"] if party else None
            payload[f"{role}_name"] = party["name"] if party else None
        self.last_event = payload
        self.hass.bus.async_fire(BUS_EVENT, payload)
        for listener in list(self._call_listeners):
            listener(event)
        self.async_update_listeners()

    def _track(self, event: CallEvent) -> None:
        if event.kind in ("ended", "missed"):
            self.live_calls.pop(event.call.id, None)
            self._finished.append(event.call.id)
            return
        before = self.live_calls.get(event.call.id)
        self.live_calls[event.call.id] = LiveCall("active" if event.kind == "answered" else "ringing",
                                                  event.caller or (before.caller if before else None), event.callee or (before.callee if before else None))

    def _settle(self, calls: dict[str, CallInfo]) -> None:
        """Follow the call list too, so a lost event never leaves a phone ringing forever."""
        for call_id, call in calls.items():
            if call.phase not in LIVE_PHASES:
                self.live_calls.pop(call_id, None)
            elif call_id not in self._finished and call_id not in self.live_calls:
                self.live_calls[call_id] = LiveCall("active" if call.phase == "active" else "ringing")
        for call_id, live in list(self.live_calls.items()):
            if call_id not in calls and time.monotonic() - live.seen > 120:
                self.live_calls.pop(call_id)

    def ringing_now(self) -> list[RingingPhone]:
        now = time.monotonic()
        for leg, phone in list(self.ringing.items()):
            if now - phone.seen > LOST_AFTER[phone.state]:
                del self.ringing[leg]
        return list(self.ringing.values())

    @property
    def call_state(self) -> str:
        phases = {call.phase for call in self.live_calls.values()} | {phone.state for phone in self.ringing_now()}
        return "active" if "active" in phases else "ringing" if phases else "idle"

    def phone_state(self, extension: str) -> str:
        roles = {call.role(extension) for call in self.live_calls.values()}
        roles.update("in_call" if phone.state == "active" else "ringing" for phone in self.ringing_now() if phone.extension == extension)
        return next((state for state in ("in_call", "ringing", "calling") if state in roles), "idle")

    def describe_caller(self, ring: RingEvent) -> dict[str, Any]:
        """Who is calling, in the words announcements and automations use."""
        contacts = parse_contacts(self.config_entry.options.get(CONF_CONTACTS))
        lines = self.data.lines if self.data else {}
        return words(ring, lines, contacts, [ring.phone.name])

    def _on_ring(self, ring: RingEvent) -> None:
        if ring.kind in ("ended", "missed"):
            self.ringing.pop(ring.leg_id, None)
        else:
            self.ringing[ring.leg_id] = RingingPhone(ring.phone.extension, ring.call_id, "active" if ring.kind == "answered" else "ringing")
        happened = parse_timestamp(ring.occurred_at)
        fresh = happened is None or datetime.now(timezone.utc) - happened < STALE_RING
        if fresh:
            said = self.describe_caller(ring)
            door = self.config_entry.options.get(CONF_DOOR_PHONES, {}).get(ring.source.id) if ring.source else None
            payload = {
                "event": ring.kind, "call_id": ring.call_id, "site_id": self.site_id,
                "phone_endpoint_id": ring.phone.id, "phone_extension": ring.phone.extension, "phone_name": ring.phone.name,
                "caller_type": ring.caller_kind, "caller_name": said["caller"], "caller_number": said["caller_number"],
                "calling_extension": ring.source.extension if ring.source else None,
                "line_id": ring.line_id, "line_name": said["line"] or None, "line_number": said["line_number"] or None,
                "auto_answer": ring.auto_answer,
                "door_phone": door is not None, "camera_entity": (door or {}).get("camera") or None,
            }
            if ring.kind == "ringing" and ring.caller_kind != "message":
                self.last_callers[ring.phone.id] = payload
            self.hass.bus.async_fire(BUS_PHONE_EVENT, payload)
            for listener in list(self._ring_listeners):
                listener(ring)
        self.async_update_listeners()

    def async_add_ring_listener(self, listener: Callable[[RingEvent], None]) -> Callable[[], None]:
        self._ring_listeners.append(listener)
        return lambda: self._ring_listeners.remove(listener)

    def _on_live(self, event: CallEvent | RingEvent) -> None:
        if isinstance(event, RingEvent):
            self._on_ring(event)
            if event.kind == "ringing":
                return
        else:
            self._announce(event, "stream")
        # Refresh counters and the call list soon; several events in a burst share one refresh.
        self.hass.async_create_task(self.async_request_refresh())

    def _on_live_state(self, connected: bool) -> None:
        self.live = connected
        _LOGGER.debug("Simson live events %s", "connected" if connected else "disconnected")

    def _on_stream_auth(self) -> None:
        self.config_entry.async_start_reauth(self.hass)

    # ---- options ---------------------------------------------------------

    @property
    def default_extension(self) -> str | None:
        return self.config_entry.options.get(CONF_DEFAULT_EXTENSION)

    @property
    def _idle(self) -> int:
        return int(self.config_entry.options.get(CONF_SCAN_IDLE, SCAN_INTERVAL_IDLE))

    @property
    def _active(self) -> int:
        return int(self.config_entry.options.get(CONF_SCAN_ACTIVE, SCAN_INTERVAL_ACTIVE))

    def async_add_call_listener(self, listener: Callable[[CallEvent], None]) -> Callable[[], None]:
        self._call_listeners.append(listener)
        return lambda: self._call_listeners.remove(listener)

    # ---- fetching ----------------------------------------------------------

    async def _dashboard(self) -> dict:
        try:
            return await self.api.call_dashboard(self.tenant_id)
        except SimsonPermissionError:
            return {}  # the user did not grant call history; everything else still works

    async def _slow_data(self, nodes: list[str]) -> None:
        """Things that rarely change are refreshed every few polls, not every poll."""
        results = await asyncio.gather(
            *(self.api.automations(self.tenant_id, self.site_id, node) for node in nodes),
            self.api.numbers(self.tenant_id, self.site_id),
            return_exceptions=True,
        )
        *lists, numbers = results
        good = [item for item in lists if isinstance(item, dict)]
        if good or not nodes:
            # Each automation item already carries its node id.
            self._automations = parse_automations(good)
        if isinstance(numbers, dict):
            self._numbers = parse_numbers(numbers.get("items") or [])
            self._whatsapp = parse_whatsapp(numbers)
        for failure in (*lists, numbers):
            if isinstance(failure, SimsonAuthError):
                raise failure

    async def _async_update_data(self) -> Workspace:
        try:
            snapshot, presence, dashboard = await asyncio.gather(
                self.api.snapshot(self.tenant_id, self.site_id),
                self.api.presence(self.tenant_id, self.site_id),
                self._dashboard(),
            )
            nodes = [item["id"] for item in snapshot.get("nodes", []) if item.get("desired_enabled", True)]
            if self._tick % SLOW_REFRESH_EVERY == 0:
                await self._slow_data(nodes)
            self._tick += 1
        except SimsonAuthError as error:
            raise ConfigEntryAuthFailed("Sign in to Simson again.") from error
        except SimsonError as error:
            raise UpdateFailed(str(error)) from error

        node, sip = parse_runtime(presence)
        calls = parse_calls(dashboard)
        extensions = build_extensions(snapshot, presence)
        workspace = Workspace(
            nodes={item["id"]: item.get("display_name", "") for item in snapshot.get("nodes", [])},
            extensions=extensions,
            outbound_routes=outbound_routes(snapshot, extensions, self._numbers, self._whatsapp),
            inbound=inbound_phones(snapshot, extensions),
            lines=incoming_lines(snapshot, extensions, self._whatsapp),
            automations=self._automations,
            numbers=self._numbers,
            whatsapp=self._whatsapp,
            presence_state=presence.get("state", "unknown"),
            media_node_id=node,
            sip=sip,
            browser_sip=parse_browser_listener(presence),
            calls=calls,
            summary=parse_summary(dashboard) if dashboard else Summary(),
            active_calls=sum(1 for call in calls.values() if call.phase == "active"),
            total_calls=len(calls),
            answered_calls=sum(1 for call in calls.values() if call.connected_at),
        )
        # While the live stream is connected it reports every change; polling only fills in when it is not.
        for event in diff_calls(self._previous_calls, calls):
            if not self.live:
                self._announce(event, "poll")
        for changed, change in diff_presence(self._previous_extensions, extensions):
            self.hass.bus.async_fire(BUS_EXTENSION_EVENT, {"change": change, "extension": changed.extension, "name": changed.name, "endpoint_id": changed.id, "site_id": self.site_id})
        self._settle(calls)
        self._previous_calls = calls
        self._previous_extensions = extensions
        self.update_interval = timedelta(seconds=interval_for(workspace, self._idle, self._active))
        return workspace
