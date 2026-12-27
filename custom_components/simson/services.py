"""simson.* services: calls, answering rules, announcements and inventory for automations."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from . import answering
from .api import SimsonError
from .calling import explain
from .const import (
    DOMAIN,
    MAX_CALL_DELAY,
    MAX_RING_TIME,
    SERVICE_ANNOUNCE,
    SERVICE_ANSWER_ROOM,
    SERVICE_CALL,
    SERVICE_CALL_EXTENSION,
    SERVICE_CALL_NUMBER,
    SERVICE_END_ROOM,
    SERVICE_GET_EXTENSIONS,
    SERVICE_GET_HISTORY,
    SERVICE_GET_NUMBERS,
    SERVICE_GET_PRESETS,
    SERVICE_HANGUP,
    SERVICE_HANGUP_ALL,
    SERVICE_RELEASE_PHONE,
    SERVICE_RUN_PRESET,
    SERVICE_SET_ANSWERING,
    SERVICE_START_ROOM,
)
from .coordinator import SimsonConfigEntry
from .model import history_rows
from .resolve import ResolveError, default_caller, find_automation, runnable


# Simson rings for at most a minute. Older scripts may ask for two.
_RING = vol.All(vol.Range(min=10, max=120), lambda seconds: min(seconds, MAX_RING_TIME))
_TARGET = {vol.Optional("config_entry_id"): cv.string}
# Which side of a connected call is asked to pick up by itself.
_ANSWER = ("none", "caller", "called", "both")
_CONNECT = {vol.Optional("answer_automatically", default="none"): vol.In(_ANSWER),
            vol.Optional("max_duration"): vol.All(vol.Coerce(int), vol.Range(min=10, max=4 * 3600))}
CALL_SCHEMA = vol.Schema({**_TARGET, **_CONNECT, vol.Required("from_extension"): cv.string, vol.Required("to_extension"): cv.string, vol.Optional("video", default=False): cv.boolean, vol.Optional("timeout", default=30): vol.All(vol.Coerce(int), _RING)})
HANGUP_SCHEMA = vol.Schema({**_TARGET, vol.Required("call_id"): cv.string})
CALL_EXTENSION_SCHEMA = vol.Schema({**_TARGET, **_CONNECT, vol.Required("to_extension"): cv.string, vol.Optional("from_extension"): cv.string, vol.Optional("video", default=False): cv.boolean, vol.Optional("timeout", default=30): vol.All(vol.Coerce(int), _RING)})
HISTORY_SCHEMA = vol.Schema({**_TARGET, vol.Optional("limit", default=25): vol.All(vol.Coerce(int), vol.Range(min=1, max=200))})
LIST_SCHEMA = vol.Schema({**_TARGET})
CALL_NUMBER_SCHEMA = vol.Schema({**_TARGET, **_CONNECT, vol.Required("number"): cv.string, vol.Optional("line"): cv.string, vol.Optional("from_extension"): cv.string,
                                 vol.Optional("video", default=False): cv.boolean, vol.Optional("timeout"): vol.All(vol.Coerce(int), _RING),
                                 vol.Optional("delay"): vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_CALL_DELAY))})
_ROOM_DEVICES = {vol.Optional("room"): cv.string, vol.Optional("camera"): vol.Any("", cv.entity_id), vol.Optional("microphone"): cv.string,
                 vol.Optional("speaker"): cv.string, vol.Optional("screen"): cv.string, vol.Optional("video"): cv.boolean}
START_ROOM_SCHEMA = vol.Schema({**_TARGET, **_ROOM_DEVICES, vol.Optional("to"): cv.string, vol.Optional("timeout"): vol.All(vol.Coerce(int), _RING)})
ANSWER_ROOM_SCHEMA = vol.Schema({**_TARGET, **_ROOM_DEVICES})
END_ROOM_SCHEMA = vol.Schema({**_TARGET, vol.Optional("room"): cv.string})
RUN_PRESET_SCHEMA = vol.Schema({**_TARGET, vol.Required("preset"): cv.string})
_WORDS = vol.All(cv.ensure_list, [cv.string])
SET_ANSWERING_SCHEMA = vol.Schema({**_TARGET, vol.Required("phone"): cv.string, vol.Optional("ring_from"): _WORDS, vol.Optional("answer_from"): _WORDS,
                                   vol.Optional("delay"): vol.All(vol.Coerce(int), vol.Range(min=0, max=10)),
                                   vol.Optional("answer_app_calls"): cv.boolean, vol.Optional("allow_answer_requests"): cv.boolean})
RELEASE_PHONE_SCHEMA = vol.Schema({**_TARGET, vol.Required("phone"): cv.string})
ANNOUNCE_SCHEMA = vol.Schema({**_TARGET, vol.Required("message"): cv.string, vol.Required("speakers"): cv.entity_ids,
                              vol.Optional("tts_engine"): cv.entity_id, vol.Optional("language"): cv.string,
                              vol.Optional("volume"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)), vol.Optional("chime"): cv.string})


def _sides(data: dict[str, Any]) -> dict[str, bool]:
    wanted = data.get("answer_automatically", "none")
    return {"source_auto": wanted in ("caller", "both"), "target_auto": wanted in ("called", "both")}


def _phone(data: Any, extension: str) -> Any:
    found = next((item for item in data.extensions.values() if item.extension == extension and not item.gateway), None)
    if found is None:
        raise ServiceValidationError(f"There is no phone with extension {extension}.")
    return found


def _entry(hass: HomeAssistant, data: dict[str, Any]) -> SimsonConfigEntry:
    entries = [entry for entry in hass.config_entries.async_entries(DOMAIN) if getattr(entry, "runtime_data", None)]
    wanted = data.get("config_entry_id")
    if wanted:
        entries = [entry for entry in entries if entry.entry_id == wanted]
    if not entries:
        raise ServiceValidationError("Simson is not set up in Home Assistant.")
    if len(entries) > 1:
        raise ServiceValidationError("More than one Simson location is configured. Choose one with config_entry_id.")
    return entries[0]


async def async_register_services(hass: HomeAssistant) -> None:
    async def call(service: ServiceCall) -> dict[str, Any]:
        data = service.data
        calls = _entry(hass, data).runtime_data.calls
        started = await calls.place(data["to_extension"], caller=data["from_extension"], video=data["video"], timeout=data["timeout"],
                                    delay=0, max_duration=data.get("max_duration"), **_sides(data))
        return {"call_id": started["call_id"], "state": started["state"]}

    async def hangup(service: ServiceCall) -> None:
        entry = _entry(hass, service.data)
        runtime = entry.runtime_data
        known = runtime.coordinator.data.calls.get(service.data["call_id"])
        if known is None:
            raise ServiceValidationError("That call is not active.")
        try:
            await runtime.api.hang_up(runtime.coordinator.tenant_id, runtime.coordinator.site_id, known.id, known.revision)
        except SimsonError as error:
            raise explain(error) from error
        await runtime.coordinator.async_request_refresh()

    hass.services.async_register(DOMAIN, SERVICE_CALL, call, schema=CALL_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, SERVICE_HANGUP, hangup, schema=HANGUP_SCHEMA)

    async def call_extension(service: ServiceCall) -> dict[str, Any]:
        """Call a phone from the default phone, so a script only needs to say who to ring."""
        data = service.data
        runtime = _entry(hass, data).runtime_data
        try:
            source = data.get("from_extension") or default_caller(runtime.coordinator.data, runtime.coordinator.default_extension)
        except ResolveError as error:
            raise explain(error) from error
        started = await runtime.calls.place(data["to_extension"], caller=source, video=data["video"], timeout=data["timeout"],
                                            delay=0, max_duration=data.get("max_duration"), **_sides(data))
        return {"call_id": started["call_id"], "state": started["state"], "from_extension": started["from_extension"]}

    async def run_preset(service: ServiceCall) -> dict[str, Any]:
        entry = _entry(hass, service.data)
        runtime = entry.runtime_data
        try:
            automation = runnable(find_automation(runtime.coordinator.data, service.data["preset"]))
            result = await runtime.api.run_automation(runtime.coordinator.tenant_id, runtime.coordinator.site_id, automation.node_id, automation.id, automation.revision)
        except (ResolveError, SimsonError) as error:
            raise explain(error) from error
        await runtime.coordinator.async_request_refresh()
        return {"preset": automation.name, "result": result if isinstance(result, dict) else {}}

    async def get_history(service: ServiceCall) -> dict[str, Any]:
        entry = _entry(hass, service.data)
        return {"calls": history_rows(entry.runtime_data.coordinator.data.calls, service.data["limit"])}

    async def get_extensions(service: ServiceCall) -> dict[str, Any]:
        data = _entry(hass, service.data).runtime_data.coordinator.data
        return {"extensions": [{"id": ext.id, "extension": ext.extension, "name": ext.name, "enabled": ext.enabled, "online": ext.online, "codecs": list(ext.codecs), "last_seen": ext.observed_at} for ext in data.extensions.values() if not ext.gateway]}

    async def get_numbers(service: ServiceCall) -> dict[str, Any]:
        data = _entry(hass, service.data).runtime_data.coordinator.data
        return {"numbers": [{"id": item.id, "number": item.number, "source": item.source, "rings": data.inbound.get(item.number, [])} for item in data.numbers]
                + [{"id": item.id, "number": item.number, "source": "whatsapp", "name": item.name, "calling": item.calling_enabled, "rings": data.inbound.get(item.number, [])} for item in data.whatsapp]}

    async def get_presets(service: ServiceCall) -> dict[str, Any]:
        data = _entry(hass, service.data).runtime_data.coordinator.data
        return {"presets": [{"id": item.id, "name": item.name, "enabled": item.enabled, "cooldown": item.cooldown, "video": item.video} for item in data.automations.values()]}

    async def get_targets(service: ServiceCall) -> dict[str, Any]:
        data = _entry(hass, service.data).runtime_data.coordinator.data
        return {
            "extensions": [{"id": item.id, "number": item.extension, "name": item.name, "node_id": item.node_id,
                            "online": item.online, "video": "H264" in item.codecs}
                           for item in data.extensions.values() if item.enabled and not item.gateway],
            "nodes": [{"id": node_id, "name": name} for node_id, name in data.nodes.items()],
            "outbound_routes": data.outbound_routes,
            "incoming_lines": [{"id": key, **line} for key, line in data.lines.items()],
            "presets": [{"id": item.id, "name": item.name, "node_id": item.node_id}
                        for item in data.automations.values() if item.enabled],
        }

    hass.services.async_register(DOMAIN, "get_targets", get_targets, schema=LIST_SCHEMA, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, SERVICE_CALL_EXTENSION, call_extension, schema=CALL_EXTENSION_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, SERVICE_GET_HISTORY, get_history, schema=HISTORY_SCHEMA, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, SERVICE_GET_EXTENSIONS, get_extensions, schema=LIST_SCHEMA, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, SERVICE_GET_NUMBERS, get_numbers, schema=LIST_SCHEMA, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, SERVICE_GET_PRESETS, get_presets, schema=LIST_SCHEMA, supports_response=SupportsResponse.ONLY)

    async def call_number(service: ServiceCall) -> dict[str, Any]:
        """Call an extension or an outside number through a chosen line, now or later."""
        data = service.data
        return await _entry(hass, data).runtime_data.calls.place(
            data["number"], caller=data.get("from_extension"), line=data.get("line"), video=data["video"], timeout=data.get("timeout"),
            delay=data.get("delay"), max_duration=data.get("max_duration"), **_sides(data))

    async def hangup_all(service: ServiceCall) -> dict[str, Any]:
        return {"ended": await _entry(hass, service.data).runtime_data.calls.end_all()}

    def room_choices(data: dict[str, Any]) -> dict[str, Any]:
        """Service words to room settings. A bare extension means that phone."""
        names = {"camera": "camera", "microphone": "microphone", "speaker": "speaker", "screen": "screen", "video": "send_video", "to": "target", "timeout": "ring_time"}
        choices = {setting: data[word] for word, setting in names.items() if word in data}
        for part in ("microphone", "speaker"):
            if str(choices.get(part, "")).isdigit():
                choices[part] = f"phone:{choices[part]}"
        return choices

    async def start_room(service: ServiceCall) -> None:
        rooms = _entry(hass, service.data).runtime_data.rooms
        await rooms.async_call(rooms.find(service.data.get("room")), room_choices(service.data))

    async def answer_room(service: ServiceCall) -> None:
        rooms = _entry(hass, service.data).runtime_data.rooms
        await rooms.async_answer(rooms.find(service.data.get("room")), room_choices(service.data))

    async def end_room(service: ServiceCall) -> None:
        rooms = _entry(hass, service.data).runtime_data.rooms
        await rooms.async_end(rooms.find(service.data.get("room")))

    async def set_answering(service: ServiceCall) -> None:
        """Set who may ring a phone and whom it answers by itself. Left out means unchanged."""
        data = service.data
        runtime = _entry(hass, data).runtime_data
        workspace = runtime.coordinator.data
        phone = _phone(workspace, data["phone"])
        phones = {item.extension: item.id for item in workspace.extensions.values() if not item.gateway}
        lines = {key.casefold(): key for key in workspace.lines}
        lines.update({line["name"].casefold(): key for key, line in workspace.lines.items()})
        try:
            ring_from = answering.callers(data["ring_from"], phones, lines) if "ring_from" in data else None
            answer_from = answering.callers(data["answer_from"], phones, lines) if "answer_from" in data else None
        except ValueError as error:
            raise ServiceValidationError(str(error)) from error

        def change(rules: answering.Rules) -> answering.Rules:
            result = dict(rules or {})
            if ring_from is not None:
                result["ring_from"] = ring_from
            auto = {"from": {}, "delay_seconds": 0, "app_calls": False, **(result.get("auto") or {})}
            if answer_from is not None:
                auto["from"] = answer_from
            if "delay" in data:
                auto["delay_seconds"] = data["delay"]
            if "answer_app_calls" in data:
                auto["app_calls"] = data["answer_app_calls"]
            result["auto"] = auto
            if "allow_answer_requests" in data:
                result["no_remote_auto"] = not data["allow_answer_requests"]
            return answering.tidy(result)

        await runtime.calls.change_answering(phone.id, change)

    async def release_phone(service: ServiceCall) -> dict[str, Any]:
        runtime = _entry(hass, service.data).runtime_data
        phone = _phone(runtime.coordinator.data, service.data["phone"])
        return {"ended": await runtime.calls.release_phone(phone.extension)}

    async def announce(service: ServiceCall) -> None:
        """Say something now, with the same speakers and templates as call announcements."""
        data = service.data
        announcer = _entry(hass, data).runtime_data.announcer
        message = announcer.render(data["message"], {})
        if message is None:
            raise ServiceValidationError("That message template could not be rendered.")
        await announcer.say(data["speakers"], message, engine=data.get("tts_engine"), language=data.get("language"),
                            volume=data.get("volume"), chime=data.get("chime", ""))

    hass.services.async_register(DOMAIN, SERVICE_RUN_PRESET, run_preset, schema=RUN_PRESET_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, SERVICE_SET_ANSWERING, set_answering, schema=SET_ANSWERING_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_RELEASE_PHONE, release_phone, schema=RELEASE_PHONE_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, SERVICE_ANNOUNCE, announce, schema=ANNOUNCE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CALL_NUMBER, call_number, schema=CALL_NUMBER_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, SERVICE_HANGUP_ALL, hangup_all, schema=LIST_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, SERVICE_START_ROOM, start_room, schema=START_ROOM_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_ANSWER_ROOM, answer_room, schema=ANSWER_ROOM_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_END_ROOM, end_room, schema=END_ROOM_SCHEMA)
