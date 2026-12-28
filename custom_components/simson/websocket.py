"""Commands for the Simson cards. Each one acts as the signed-in Home Assistant user."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import CONF_SELF_SETUP, DOMAIN
from .coordinator import SimsonConfigEntry
from .lines import DEVICE, LineError, ask_for_approval, async_connect, async_release, can_connect, owned_lines

_ENTRY = {vol.Required("config_entry_id"): vol.All(str, vol.Length(max=64))}
_DEVICE = vol.All(str, vol.Match(DEVICE))
_ROOM = vol.All(str, vol.Length(min=1, max=64))


def _entry(hass: HomeAssistant, message: dict[str, Any]) -> SimsonConfigEntry:
    entry = hass.config_entries.async_get_entry(message["config_entry_id"])
    if entry is None or entry.domain != DOMAIN or getattr(entry, "runtime_data", None) is None:
        raise LineError("not_ready", "Simson is still starting in Home Assistant.")
    return entry


def _command(schema: dict[Any, Any], *, admin: bool = False):
    """Register a command whose errors reach the card as plain words."""
    def wrap(work: Callable[[HomeAssistant, Any, SimsonConfigEntry, dict[str, Any]], Awaitable[Any]]):
        async def handle(hass: HomeAssistant, connection: Any, message: dict[str, Any]) -> None:
            try:
                connection.send_result(message["id"], await work(hass, connection, _entry(hass, message), message))
            except LineError as error:
                connection.send_error(message["id"], error.code, str(error))
            except (HomeAssistantError, ValueError) as error:
                connection.send_error(message["id"], "failed", str(error))

        handle = websocket_api.async_response(handle)
        if admin:
            handle = websocket_api.require_admin(handle)
        return websocket_api.websocket_command({**_ENTRY, **schema})(handle)
    return wrap


@_command({vol.Required("type"): "simson/my_lines"})
async def _my_lines(hass: HomeAssistant, connection: Any, entry: SimsonConfigEntry, message: dict[str, Any]) -> dict[str, Any]:
    user = connection.user
    known = entry.runtime_data.coordinator.data.extensions
    return {
        "lines": [{"device_id": device, "extension": known[line["endpoint_id"]].extension if line["endpoint_id"] in known else line["extension"], "name": line["name"]}
                  for device, line in owned_lines(entry, user.id).items()],
        "can_connect": can_connect(entry),
        "allowed": user.is_admin or entry.options.get(CONF_SELF_SETUP, True),
    }


@_command({vol.Required("type"): "simson/connect_line", vol.Required("device_id"): _DEVICE,
           vol.Required("name"): vol.All(str, vol.Strip, vol.Length(min=1, max=60)),
           vol.Required("public_key"): vol.All(str, vol.Match(r"^[A-Za-z0-9_-]{87}\Z")),
           vol.Optional("path", default=""): vol.All(str, vol.Length(max=200))})
async def _connect_line(hass: HomeAssistant, connection: Any, entry: SimsonConfigEntry, message: dict[str, Any]) -> dict[str, Any]:
    return await async_connect(hass, entry, connection.user, message["device_id"], message["name"], message["public_key"], message["path"])


@_command({vol.Required("type"): "simson/release_line", vol.Required("device_id"): _DEVICE})
async def _release_line(hass: HomeAssistant, connection: Any, entry: SimsonConfigEntry, message: dict[str, Any]) -> dict[str, Any]:
    await async_release(hass, entry, connection.user, message["device_id"])
    return {}


@_command({vol.Required("type"): "simson/ice_servers"})
async def _ice_servers(hass: HomeAssistant, connection: Any, entry: SimsonConfigEntry, message: dict[str, Any]) -> dict[str, Any]:
    return await entry.runtime_data.ice.get()


def _rooms(entry: SimsonConfigEntry) -> list[dict[str, Any]]:
    return [room.describe() for room in entry.runtime_data.rooms.rooms.values()]


@websocket_api.websocket_command({vol.Required("type"): "simson/rooms", **_ENTRY})
@callback
def _watch_rooms(hass: HomeAssistant, connection: Any, message: dict[str, Any]) -> None:
    """Send every room now and after each change."""
    try:
        entry = _entry(hass, message)
    except LineError as error:
        connection.send_error(message["id"], error.code, str(error))
        return

    @callback
    def send() -> None:
        connection.send_message(websocket_api.event_message(message["id"], {"rooms": _rooms(entry), "can_connect": can_connect(entry)}))

    ask_for_approval(hass, entry)  # So that the card can lead straight to it.
    connection.subscriptions[message["id"]] = entry.runtime_data.rooms.on_change(send)
    connection.send_result(message["id"])
    send()


@_command({vol.Required("type"): "simson/save_room", vol.Optional("room_id"): _ROOM, vol.Required("settings"): dict}, admin=True)
async def _save_room(hass: HomeAssistant, connection: Any, entry: SimsonConfigEntry, message: dict[str, Any]) -> dict[str, Any]:
    rooms = entry.runtime_data.rooms
    if "room_id" not in message:
        return {"room": (await rooms.async_create(message["settings"])).describe()}
    room = rooms.find(message["room_id"])
    await rooms.async_update(room, message["settings"])
    return {"room": room.describe()}


@_command({vol.Required("type"): "simson/remove_room", vol.Required("room_id"): _ROOM}, admin=True)
async def _remove_room(hass: HomeAssistant, connection: Any, entry: SimsonConfigEntry, message: dict[str, Any]) -> dict[str, Any]:
    rooms = entry.runtime_data.rooms
    await rooms.async_remove(rooms.find(message["room_id"]))
    return {}


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    for command in (_my_lines, _connect_line, _release_line, _ice_servers, _watch_rooms, _save_room, _remove_room):
        websocket_api.async_register_command(hass, command)
