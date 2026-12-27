"""Actions on live calls, people, door phones and rooms."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv

from . import alerts
from .const import CONF_DOOR_PHONES, DOMAIN, MAX_RING_TIME
from .control import VOICES, PhoneControl
from .lines import PATH

_TARGET = {vol.Optional("config_entry_id"): cv.string}
_PHONE = {vol.Optional("phone"): cv.string}
_ONE_PHONE = vol.Schema({**_TARGET, vol.Required("phone"): cv.string})
_SOME_PHONE = vol.Schema({**_TARGET, **_PHONE})
_DIGITS = vol.All(cv.string, vol.Match(r"^[0-9A-D*#wW]{1,32}\Z"))
_RING = vol.All(vol.Coerce(int), vol.Range(min=10, max=MAX_RING_TIME))

MOVE_SCHEMA = vol.Schema({**_TARGET, **_PHONE, vol.Required("to"): cv.string, vol.Optional("answer_automatically", default=False): cv.boolean})
DIGITS_SCHEMA = vol.Schema({**_TARGET, vol.Required("phone"): cv.string, vol.Required("digits"): _DIGITS})
SAY_SCHEMA = vol.Schema({**_TARGET, vol.Required("to"): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1, max=16)),
                         vol.Required("message"): cv.string, vol.Optional("voice", default=VOICES[0]): vol.In(VOICES),
                         vol.Optional("answer_automatically", default=True): cv.boolean})
CALL_USER_SCHEMA = vol.Schema({**_TARGET, vol.Required("user"): cv.string, vol.Optional("from_extension"): cv.string,
                               vol.Optional("video", default=False): cv.boolean, vol.Optional("timeout", default=30): _RING,
                               vol.Optional("answer_automatically", default=False): cv.boolean})
NOTIFY_SCHEMA = vol.Schema({**_TARGET, vol.Required("user"): cv.string, vol.Optional("devices"): vol.All(cv.ensure_list, [cv.string]),
                            vol.Optional("dashboard_path"): vol.All(cv.string, vol.Match(PATH))})
TEST_NOTIFY_SCHEMA = vol.Schema({**_TARGET, vol.Required("user"): cv.string})
DOOR_SCHEMA = vol.Schema({**_TARGET, vol.Required("phone"): cv.string, vol.Optional("camera"): vol.Any("", cv.entity_domain("camera")),
                          vol.Optional("open_code"): vol.Any("", _DIGITS), vol.Optional("remove", default=False): cv.boolean})
ROOM_SCHEMA = vol.Schema({**_TARGET, vol.Optional("room"): cv.string, vol.Optional("name"): cv.string,
                          vol.Optional("camera"): vol.Any("", cv.entity_id), vol.Optional("microphone"): cv.string,
                          vol.Optional("speaker"): cv.string, vol.Optional("screen"): cv.string, vol.Optional("to"): cv.string,
                          vol.Optional("video"): cv.boolean, vol.Optional("auto_answer"): cv.boolean, vol.Optional("ring_time"): _RING,
                          vol.Optional("allowed"): vol.All(cv.ensure_list, [cv.string])})
REMOVE_ROOM_SCHEMA = vol.Schema({**_TARGET, vol.Required("room"): cv.string})
_ROOM_WORDS = {"name": "name", "camera": "camera", "microphone": "microphone", "speaker": "speaker", "screen": "screen", "to": "target",
               "video": "send_video", "auto_answer": "auto_answer", "ring_time": "ring_time", "allowed": "allowed"}


def room_settings(data: dict[str, Any], words: dict[str, str]) -> dict[str, Any]:
    """Action fields to room settings. A bare extension means that phone."""
    choices = {setting: data[word] for word, setting in words.items() if word in data}
    for part in ("microphone", "speaker"):
        if str(choices.get(part, "")).isdigit():
            choices[part] = f"phone:{choices[part]}"
    return choices


async def _require_admin(hass: HomeAssistant, call: ServiceCall) -> None:
    """Automations have no user. A person has to be an administrator."""
    if call.context.user_id is None:
        return
    user = await hass.auth.async_get_user(call.context.user_id)
    if user is None or not user.is_admin:
        raise Unauthorized(context=call.context)


def async_register_actions(hass: HomeAssistant, find_entry) -> None:
    def runtime(call: ServiceCall):
        return find_entry(hass, call.data).runtime_data

    def control(call: ServiceCall) -> PhoneControl:
        return runtime(call).control

    async def answer_call(call: ServiceCall) -> None:
        phones = control(call)
        await phones.run(phones.ringing_phone(call.data.get("phone")), "answer")

    async def decline_call(call: ServiceCall) -> None:
        phones = control(call)
        await phones.run(phones.ringing_phone(call.data.get("phone"), one_call_is_enough=True), "decline")

    async def silence_phone(call: ServiceCall) -> None:
        phones = control(call)
        await phones.run(phones.ringing_phone(call.data.get("phone")), "silence")

    async def move_call(call: ServiceCall) -> None:
        phones = control(call)
        source = phones.ringing_phone(call.data.get("phone"), one_call_is_enough=True)
        target = phones.phone_or_person(call.data["to"])
        if source.id == target.id:
            raise ServiceValidationError("Choose a different phone to move the call to.")
        await phones.run(source, "move", target_endpoint_id=target.id, auto_answer=call.data["answer_automatically"] or None)

    async def hold_phone(call: ServiceCall) -> None:
        await control(call).run(control(call).phone(call.data["phone"]), "hold")

    async def resume_phone(call: ServiceCall) -> None:
        await control(call).run(control(call).phone(call.data["phone"]), "resume")

    async def send_digits(call: ServiceCall) -> None:
        phones = control(call)
        await phones.run(phones.phone(call.data["phone"], gateways=True), "digits", digits=call.data["digits"])

    async def open_door(call: ServiceCall) -> None:
        phones = control(call)
        phone, door = phones.door_phone(call.data.get("phone"))
        if not door.get("open_code"):
            raise ServiceValidationError(f"Set an open code for {phone.extension} {phone.name} first.")
        await phones.run(phone, "digits", digits=door["open_code"])

    async def say(call: ServiceCall) -> None:
        data, phones = call.data, control(call)
        message = runtime(call).announcer.render(data["message"], {})
        if message is None:
            raise ServiceValidationError("That message template could not be rendered.")
        chosen = {phone.id: phone for phone in (phones.phone_or_person(item) for item in data["to"])}
        failures = []
        for phone in chosen.values():
            try:
                await phones.say(phone, message, voice=data["voice"], auto_answer=data["answer_automatically"])
            except ServiceValidationError as error:
                failures.append(str(error))
        if failures:
            raise ServiceValidationError(" ".join(failures))

    async def clear_stuck_calls(call: ServiceCall) -> dict[str, Any]:
        data, phones = call.data, control(call)
        if data.get("phone"):
            phone = phones.phone(data["phone"], gateways=True)
            return {"released": [phone.extension] if await phones.release(phone) else [], "failed": []}
        await runtime(call).calls.end_all()
        return await phones.release_all()

    async def call_user(call: ServiceCall) -> dict[str, Any]:
        data, phones = call.data, control(call)
        user = phones.user_id(data["user"])
        if user is None:
            raise ServiceValidationError(f"{data['user']} is not a Home Assistant person with a sign-in.")
        target = phones.persons_phone(user)
        caller = phones.phone(data["from_extension"]).extension if data.get("from_extension") else None
        return await runtime(call).calls.place(target.extension, caller=caller, video=data["video"], timeout=data["timeout"], delay=0,
                                               target_auto=data["answer_automatically"])

    def person(call: ServiceCall) -> tuple[PhoneControl, str]:
        phones = control(call)
        user = phones.user_id(call.data["user"])
        if user is None:
            raise ServiceValidationError(f"{call.data['user']} is not a Home Assistant person with a sign-in.")
        return phones, user

    async def set_user_notification(call: ServiceCall) -> None:
        phones, user = person(call)
        if call.context.user_id != user:
            await _require_admin(hass, call)
        entry = find_entry(hass, call.data)
        targets = alerts.push_targets(hass, user)
        chosen = None
        if "devices" in call.data:
            by_name = {**{device: device for device in targets}, **{service: device for device, service in targets.items()},
                       **{f"notify.{service}": device for device, service in targets.items()}}
            unknown = [item for item in call.data["devices"] if item not in by_name]
            if unknown:
                raise ServiceValidationError(f"{', '.join(unknown)} does not receive notifications for {phones.person_name(user)}.")
            chosen = list(dict.fromkeys(by_name[item] for item in call.data["devices"]))
        theirs = phones.phones_of(user)
        if not theirs:
            phones.persons_phone(user)  # says what to do
        routes = dict(entry.options.get("routes", {}))
        for phone in theirs:
            saved = routes.get(phone.id, {})
            before = saved if saved.get("user_id") == user else {}
            routes[phone.id] = {"extension": phone.extension, "user_id": user,
                                "devices": before.get("devices", []) if chosen is None else chosen,
                                "dashboard_path": call.data.get("dashboard_path") or before.get("dashboard_path", "/lovelace")}
        hass.config_entries.async_update_entry(entry, options={**entry.options, "routes": routes})

    async def test_user_notification(call: ServiceCall) -> None:
        phones, user = person(call)
        entry = find_entry(hass, call.data)
        routes = [route for route in entry.options.get("routes", {}).values() if route.get("user_id") == user]
        selected = {device for route in routes for device in route.get("devices", [])}
        path = routes[0].get("dashboard_path", "/lovelace") if routes else "/lovelace"
        services = [service for device, service in alerts.push_targets(hass, user).items() if not selected or device in selected]
        if not services:
            raise ServiceValidationError(f"No phone or tablet of {phones.person_name(user)} can receive notifications. "
                                         "Install the Home Assistant app and sign in as them.")
        for service in services:
            await hass.services.async_call("notify", service, {
                "title": "Simson", "message": "Test notification. Calls for you arrive like this.",
                "data": {"tag": "simson_test", "url": path, "clickAction": path}}, blocking=True)

    async def set_door_phone(call: ServiceCall) -> None:
        await _require_admin(hass, call)
        data, phones = call.data, control(call)
        entry = find_entry(hass, data)
        phone = phones.phone(data["phone"])
        doors = dict(entry.options.get(CONF_DOOR_PHONES, {}))
        if data["remove"]:
            doors.pop(phone.id, None)
        else:
            door = dict(doors.get(phone.id, {}))
            door.update({key: data[key] for key in ("camera", "open_code") if key in data})
            doors[phone.id] = door
        hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_DOOR_PHONES: doors})

    async def configure_room(call: ServiceCall) -> dict[str, Any]:
        await _require_admin(hass, call)
        rooms = runtime(call).rooms
        changes = room_settings(call.data, _ROOM_WORDS)
        try:
            if call.data.get("room"):
                room = rooms.find(call.data["room"])
                await rooms.async_update(room, changes)
            else:
                if not str(changes.get("name") or "").strip():
                    raise ServiceValidationError("Give the new room a name, or say which room to change.")
                room = await rooms.async_create(changes)
        except ValueError as error:
            raise ServiceValidationError(str(error)) from error
        return {"room": room.describe()}

    async def remove_room(call: ServiceCall) -> None:
        await _require_admin(hass, call)
        rooms = runtime(call).rooms
        await rooms.async_remove(rooms.find(call.data["room"]))

    async def get_rooms(call: ServiceCall) -> dict[str, Any]:
        return {"rooms": [room.describe() for room in runtime(call).rooms.rooms.values()]}

    for name, work, schema in (
        ("answer_call", answer_call, _SOME_PHONE), ("decline_call", decline_call, _SOME_PHONE),
        ("silence_phone", silence_phone, _SOME_PHONE), ("move_call", move_call, MOVE_SCHEMA),
        ("hold_phone", hold_phone, _ONE_PHONE), ("resume_phone", resume_phone, _ONE_PHONE),
        ("send_digits", send_digits, DIGITS_SCHEMA), ("open_door", open_door, _SOME_PHONE), ("say", say, SAY_SCHEMA),
        ("set_user_notification", set_user_notification, NOTIFY_SCHEMA),
        ("test_user_notification", test_user_notification, TEST_NOTIFY_SCHEMA),
        ("set_door_phone", set_door_phone, DOOR_SCHEMA), ("remove_room", remove_room, REMOVE_ROOM_SCHEMA),
    ):
        hass.services.async_register(DOMAIN, name, work, schema=schema)
    for name, work, schema in (("clear_stuck_calls", clear_stuck_calls, _SOME_PHONE), ("call_user", call_user, CALL_USER_SCHEMA),
                               ("configure_room", configure_room, ROOM_SCHEMA)):
        hass.services.async_register(DOMAIN, name, work, schema=schema, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, "get_rooms", get_rooms, schema=vol.Schema(_TARGET), supports_response=SupportsResponse.ONLY)
