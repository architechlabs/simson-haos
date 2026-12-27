"""Workspace level sensors."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .coordinator import SimsonConfigEntry, SimsonCoordinator
from .entity import PhoneEntity, RoomEntity, SimsonEntity, extension_device, for_each_person, workspace_device
from .const import CONF_BROWSER_EXTENSION, CONF_BROWSER_TRANSFER_CODE, CONF_SITE_NAME, DEFAULT_BROWSER_EXTENSION
from .model import Workspace, last_call_time, parse_timestamp
from .room.manager import Room


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities([
        SimsonActiveCalls(coordinator), SimsonCallsInWindow(coordinator), SimsonVoiceStatus(coordinator),
        SimsonWorkspaceMetric(coordinator, "registered_phones", _registered_extensions),
        SimsonWorkspaceMetric(coordinator, "outbound_routes", lambda data: len(data.outbound_routes)),
        SimsonWorkspaceMetric(coordinator, "answered_calls", lambda data: data.summary.answered if data.summary.window_days else None),
        SimsonWorkspaceMetric(coordinator, "connected_seconds", lambda data: data.summary.connected_seconds if data.summary.window_days else None),
        SimsonCallState(coordinator), SimsonLastCall(coordinator),
    ])
    known: set[tuple[type, str]] = set()

    def _add_new() -> None:
        data = coordinator.data
        wanted = [(SimsonNumber, item.id) for item in (*data.numbers, *data.whatsapp)]
        wanted += [(SimsonLine, line["id"]) for line in data.outbound_routes]
        wanted += [(build, ext.id) for ext in data.extensions.values() if not ext.gateway for build in (SimsonPhoneCall, PhoneLastCaller)]
        fresh = [item for item in dict.fromkeys(wanted) if item not in known]
        known.update(fresh)
        if fresh:
            async_add_entities([build(coordinator, key) for build, key in fresh])

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))
    entry.runtime_data.rooms.on_added(lambda room: async_add_entities([RoomCall(room)]))
    for_each_person(entry, async_add_entities, lambda user: [PersonPhone(entry, user)])


class PersonPhone(SimsonEntity, SensorEntity):
    """Whether a Home Assistant user can be reached, and what their phone is doing."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["available", "offline", "calling", "ringing", "in_call"]
    _attr_translation_key = "person_phone"
    _attr_icon = "mdi:account-box-outline"

    def __init__(self, entry: SimsonConfigEntry, user_id: str) -> None:
        coordinator = entry.runtime_data.coordinator
        super().__init__(coordinator)
        self.user_id = user_id
        self.control = entry.runtime_data.control
        self._attr_unique_id = f"{coordinator.tenant_id}:{coordinator.site_id}_{user_id}_person"
        self._attr_name = f"{self.control.person_name(user_id)} phone"
        self._attr_device_info = workspace_device(coordinator)

    @property
    def available(self) -> bool:
        return super().available and bool(self.control.phones_of(self.user_id))

    @property
    def native_value(self) -> str:
        phones = self.control.phones_of(self.user_id)
        states = {self.coordinator.phone_state(phone.extension) for phone in phones}
        for state in ("in_call", "ringing", "calling"):
            if state in states:
                return state
        return "offline" if phones and all(phone.online is False for phone in phones) else "available"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"user_id": self.user_id, "extensions": [phone.extension for phone in self.control.phones_of(self.user_id)]}


def _registered_extensions(data: Workspace) -> int | None:
    if data.presence_state != "fresh":
        return None
    return sum(ext.online is True for ext in data.extensions.values() if not ext.gateway)


class _WorkspaceSensor(SimsonEntity, SensorEntity):
    def __init__(self, coordinator: SimsonCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.tenant_id}:{coordinator.site_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = workspace_device(coordinator)


class SimsonActiveCalls(_WorkspaceSensor):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        super().__init__(coordinator, "active_calls")

    @property
    def native_value(self) -> int:
        return self.coordinator.data.active_calls

    @property
    def extra_state_attributes(self) -> dict:
        # simson_calls marks this sensor for the dashboard card; calls lists the live ones.
        live = [{"id": c.id, "phase": c.phase, "started_at": c.started_at, "connected_at": c.connected_at} for c in self.coordinator.data.calls.values() if c.phase in ("requesting", "ringing", "active")]
        return {"simson_calls": True, "calls": live, "site_id": self.coordinator.site_id,
                "config_entry_id": self.coordinator.config_entry.entry_id}


class SimsonWorkspaceMetric(_WorkspaceSensor):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SimsonCoordinator, key: str, measure: Callable[[Workspace], int | None]) -> None:
        super().__init__(coordinator, key)
        self._measure = measure
        if key == "connected_seconds":
            self._attr_native_unit_of_measurement = "s"

    @property
    def native_value(self) -> int | None:
        return self._measure(self.coordinator.data)


class SimsonCallsInWindow(_WorkspaceSensor):
    """Calls in the recent history window, with how many were answered."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        super().__init__(coordinator, "recent_calls")

    @property
    def native_value(self) -> int:
        return self.coordinator.data.total_calls

    @property
    def extra_state_attributes(self) -> dict:
        return {"answered": self.coordinator.data.answered_calls}


class SimsonVoiceStatus(_WorkspaceSensor):
    """Whether the location's voice service is being observed, plus phone connection details."""

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        super().__init__(coordinator, "voice_status")

    @property
    def native_value(self) -> str:
        return self.coordinator.data.presence_state

    @property
    def extra_state_attributes(self) -> dict:
        sip = self.coordinator.data.sip or {}
        browser_sip = self.coordinator.data.browser_sip or {}
        try:
            https_url = get_url(self.hass, require_ssl=True)
        except NoURLAvailableError:
            https_url = None
        entry = self.coordinator.config_entry
        number = entry.options.get(CONF_BROWSER_EXTENSION, DEFAULT_BROWSER_EXTENSION)
        endpoint = next((ext for ext in self.coordinator.data.extensions.values()
                         if ext.extension == number and ext.enabled and not ext.gateway), None)
        return {"simson_voice": True, "config_entry_id": entry.entry_id, "site_id": self.coordinator.site_id, "home_assistant_https_url": https_url,
                "site_name": entry.data.get(CONF_SITE_NAME), "browser_extension": number, "browser_endpoint_ready": endpoint is not None,
                "browser_video": bool(endpoint and "H264" in endpoint.codecs),
                "browser_transfer_code": entry.options.get(CONF_BROWSER_TRANSFER_CODE, ""),
                "browser_registration_realm": endpoint.registration_realm if endpoint else None,
                "outbound_routes": [{"name": route["name"], "prefix": route["prefix"]} for route in self.coordinator.data.outbound_routes
                                    if number in route["extensions"]],
                "sip_server": sip.get("server"), "sip_port": sip.get("port"), "sip_transport": sip.get("transport"),
                "sip_realm": sip.get("realm"), "browser_realm": browser_sip.get("realm"), "sip_wss_port": browser_sip.get("port")}


class SimsonCallState(_WorkspaceSensor):
    """Idle, ringing or active, with who is talking. Changes at once with live events."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["idle", "ringing", "active"]
    _attr_icon = "mdi:phone-ring-outline"

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        super().__init__(coordinator, "call_state")

    @property
    def native_value(self) -> str:
        return self.coordinator.call_state

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        call_id, live = next(reversed(self.coordinator.live_calls.items()), (None, None))
        caller, callee = (live.caller or {}, live.callee or {}) if live else ({}, {})
        return {"call_id": call_id, "caller": caller.get("extension"), "caller_name": caller.get("name"),
                "callee": callee.get("extension"), "callee_name": callee.get("name")}


class SimsonLastCall(_WorkspaceSensor):
    """When the newest call started, and how it went."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:phone-log-outline"

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        super().__init__(coordinator, "last_call")

    @property
    def native_value(self) -> datetime | None:
        return parse_timestamp(last_call_time(self.coordinator.data.calls))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        started = last_call_time(self.coordinator.data.calls)
        call = next((call for call in self.coordinator.data.calls.values() if started and call.started_at == started), None)
        event = self.coordinator.last_event or {}
        people = event if call and event.get("call_id") == call.id else {}
        return {"result": None if call is None else "answered" if call.connected_at else "missed" if call.phase == "ended" else call.phase,
                "duration": call.connected_seconds if call else None,
                **{key: people.get(key) for key in ("caller_extension", "caller_name", "callee_extension", "callee_name")}}


class SimsonNumber(_WorkspaceSensor):
    """One phone number of the account: carrier, trunk or WhatsApp."""

    def __init__(self, coordinator: SimsonCoordinator, number_id: str) -> None:
        super().__init__(coordinator, f"number_{number_id}")
        self._id = number_id
        self._whatsapp = any(item.id == number_id for item in coordinator.data.whatsapp)
        self._attr_translation_key = "whatsapp_number" if self._whatsapp else "carrier_number"
        self._attr_translation_placeholders = {"number": self._item().number}
        self._attr_icon = "mdi:whatsapp" if self._whatsapp else "mdi:phone-classic"

    def _item(self) -> Any:
        data = self.coordinator.data
        return next((item for item in (data.whatsapp if self._whatsapp else data.numbers) if item.id == self._id), None)

    @property
    def available(self) -> bool:
        return super().available and self._item() is not None

    @property
    def native_value(self) -> str | None:
        item = self._item()
        return item.number if item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        item = self._item()
        if item is None:
            return {}
        line = next((line for line in self.coordinator.data.outbound_routes if line["number"] == item.number), None)
        details = {"kind": "whatsapp", "name": item.name, "calling_enabled": item.calling_enabled} if self._whatsapp else {"kind": item.source}
        return {**details, "rings": self.coordinator.data.inbound.get(item.number, []), "outgoing_line": line["name"] if line else None}


class SimsonLine(_WorkspaceSensor):
    """One outgoing line, such as a trunk, a SIM gateway or a WhatsApp number."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["online", "offline", "available"]
    _attr_icon = "mdi:phone-forward-outline"

    def __init__(self, coordinator: SimsonCoordinator, line_id: str) -> None:
        super().__init__(coordinator, f"line_{line_id}")
        self._id = line_id
        self._attr_translation_key = "outgoing_line"
        self._attr_translation_placeholders = {"name": self._line()["name"]}

    def _line(self) -> dict[str, Any] | None:
        return next((line for line in self.coordinator.data.outbound_routes if line["id"] == self._id), None)

    @property
    def available(self) -> bool:
        return super().available and self._line() is not None

    @property
    def native_value(self) -> str | None:
        line = self._line()
        return {True: "online", False: "offline", None: "available"}[line["online"]] if line else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        line = self._line()
        return {"line_id": line["id"], "kind": line["kind"], "number": line["number"], "dial_code": line["prefix"], "phones": line["extensions"]} if line else {}


class SimsonPhoneCall(SimsonEntity, SensorEntity):
    """What one phone does right now."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["idle", "calling", "ringing", "in_call"]
    _attr_translation_key = "phone_call"
    _attr_icon = "mdi:phone-in-talk-outline"

    def __init__(self, coordinator: SimsonCoordinator, extension_id: str) -> None:
        super().__init__(coordinator)
        self._id = extension_id
        self._attr_unique_id = f"{extension_id}_call_state"
        self._attr_device_info = extension_device(coordinator, coordinator.data.extensions[extension_id])

    @property
    def available(self) -> bool:
        return super().available and self._id in self.coordinator.data.extensions

    @property
    def native_value(self) -> str | None:
        phone = self.coordinator.data.extensions.get(self._id)
        return self.coordinator.phone_state(phone.extension) if phone else None


class PhoneLastCaller(PhoneEntity, SensorEntity):
    """Who called this phone last, since Home Assistant started."""

    _attr_icon = "mdi:account-voice"

    def __init__(self, coordinator: SimsonCoordinator, extension_id: str) -> None:
        super().__init__(coordinator, extension_id, "last_caller")

    @property
    def native_value(self) -> str | None:
        last = self.coordinator.last_callers.get(self.extension_id)
        return str(last["caller_name"])[:255] if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        last = self.coordinator.last_callers.get(self.extension_id) or {}
        return {key: last.get(key) for key in ("caller_number", "caller_type", "line_name", "line_number", "auto_answer", "call_id")}


class RoomCall(RoomEntity, SensorEntity):
    """The call of a room."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["idle", "calling", "ringing", "connecting", "active", "offline"]
    _attr_icon = "mdi:phone-in-talk-outline"

    def __init__(self, room: Room) -> None:
        super().__init__(room, "call")

    @property
    def native_value(self) -> str:
        status = self.room.status
        return status.call if self.room.ready or status.call != "idle" else "offline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        shown = self.room.describe()
        return {"simson_room": self.room.id, **{key: shown[key] for key in ("extension", "peer", "peer_name", "outgoing", "receiving_video", "sending_video", "problem")}}
