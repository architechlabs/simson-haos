"""Lines that Home Assistant makes for the phones, tablets and browsers of its users."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
import time
from typing import Any

from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant

from .api import SimsonApiError, SimsonConflict, SimsonConnectionError, SimsonError, SimsonNotFound, SimsonPermissionError
from .const import CONF_DEVICE_LINES, CONF_SELF_SETUP, MAX_LINES_PER_USER, SCOPE_CONNECT
from .coordinator import SimsonConfigEntry

DEVICE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
PATH = re.compile(r"^/(?!/)[A-Za-z0-9_/-]{1,120}$")
_NAME_LENGTH = 60
_STUN = [{"urls": ["stun:stun.cloudflare.com:3478"]}]
APPROVE = "A Home Assistant admin has to sign in to Simson once more: Settings, Devices & services, Simson, Reconfigure."


class LineError(Exception):
    """Refused, with a code for the card and words for the person."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def can_connect(entry: SimsonConfigEntry) -> bool:
    """Whether the Simson sign-in includes making lines. Sign-ins from before 0.2.0 do not."""
    return SCOPE_CONNECT in str((entry.data.get("token") or {}).get("scope") or "").split()


def ask_for_approval(hass: HomeAssistant, entry: SimsonConfigEntry) -> bool:
    """Whether lines can be made. When not, Home Assistant is told to offer the sign-in."""
    if can_connect(entry):
        return True
    entry.async_start_reauth(hass)
    return False


def owned_lines(entry: SimsonConfigEntry, user_id: str) -> dict[str, dict[str, Any]]:
    return {device: line for device, line in entry.options.get(CONF_DEVICE_LINES, {}).items() if line.get("user_id") == user_id}


def check_owner(entry: SimsonConfigEntry, user: User, device: str) -> None:
    """Stop one person from taking over or using up the lines of the house."""
    lines = entry.options.get(CONF_DEVICE_LINES, {})
    current = lines.get(device)
    if current and current.get("user_id") != user.id:
        raise LineError("not_yours", "This device already has a line for another Home Assistant user.")
    if not user.is_admin and not entry.options.get(CONF_SELF_SETUP, True):
        raise LineError("not_allowed", "Ask your Home Assistant administrator to set up this device.")
    if not current and len(owned_lines(entry, user.id)) >= MAX_LINES_PER_USER:
        raise LineError("limit", f"You already connected {MAX_LINES_PER_USER} devices. Remove one you no longer use.")


def line_name(user: User, device: str) -> str:
    """Name the person too, so two equal phones can be told apart."""
    person = (user.name or "").strip()[:max(0, _NAME_LENGTH - len(device) - 2)].strip()
    return f"{person}, {device}" if person else device


async def async_new_password(hass: HomeAssistant, entry: SimsonConfigEntry, device: str, name: str, kind: str, public_key: str) -> dict[str, Any]:
    """Ask Simson for a line. Every failure explains what to do next."""
    coordinator = entry.runtime_data.coordinator
    if not ask_for_approval(hass, entry):
        raise LineError("sign_in", APPROVE)
    try:
        return await coordinator.api.connect_line(coordinator.tenant_id, coordinator.site_id, device, name, kind, public_key)
    except SimsonPermissionError as error:
        raise LineError("switched_off", "Simson refused this line. Check that the phone is switched on in the Simson dashboard and that the connected account is an admin.") from error
    except SimsonConflict as error:
        raise LineError("full", "This location has no free line. Remove a device you no longer use.") from error
    except SimsonNotFound as error:
        raise LineError("unsupported", "The Simson service does not offer one-tap setup yet.") from error
    except SimsonConnectionError as error:
        raise LineError("offline", "Simson could not be reached. Try again in a moment.") from error
    except (SimsonApiError, SimsonError) as error:
        raise LineError("failed", str(error)) from error


async def async_connect(hass: HomeAssistant, entry: SimsonConfigEntry, user: User, device: str, name: str, public_key: str, path: str) -> dict[str, Any]:
    """Give this user's device its own extension. Repeating it only changes the password."""
    check_owner(entry, user, device)
    name = line_name(user, name)
    result = await async_new_password(hass, entry, device, name, "phone", public_key)
    line = result["line"]
    # Options may have changed while Simson answered.
    routes = dict(entry.options.get("routes", {}))
    for known, route in list(routes.items()):
        if known != line["endpoint_id"] and entry.options.get(CONF_DEVICE_LINES, {}).get(device, {}).get("endpoint_id") == known:
            del routes[known]
    before = routes.get(line["endpoint_id"], {})
    keep = before if before.get("user_id") == user.id else {}
    routes[line["endpoint_id"]] = {"extension": line["extension"], "user_id": user.id, "devices": keep.get("devices", []),
                                   "dashboard_path": path if PATH.fullmatch(path) else keep.get("dashboard_path", "/lovelace")}
    lines = {**entry.options.get(CONF_DEVICE_LINES, {}), device: {"endpoint_id": line["endpoint_id"], "extension": line["extension"], "user_id": user.id, "name": name}}
    hass.config_entries.async_update_entry(entry, options={**entry.options, "routes": routes, CONF_DEVICE_LINES: lines})
    coordinator = entry.runtime_data.coordinator
    if line["endpoint_id"] not in coordinator.data.extensions:
        await coordinator.async_refresh()
    return {**result, "tenant_id": coordinator.tenant_id, "site_id": coordinator.site_id}


async def async_release(hass: HomeAssistant, entry: SimsonConfigEntry, user: User, device: str) -> None:
    line = entry.options.get(CONF_DEVICE_LINES, {}).get(device)
    if line is None or line.get("user_id") != user.id and not user.is_admin:
        raise LineError("not_found", "This device has no line.")
    coordinator = entry.runtime_data.coordinator
    try:
        await coordinator.api.release_line(coordinator.tenant_id, coordinator.site_id, device)
    except SimsonNotFound:
        pass  # Already gone in Simson.
    except SimsonError as error:
        raise LineError("failed", str(error)) from error
    options = dict(entry.options)
    options[CONF_DEVICE_LINES] = {key: value for key, value in options.get(CONF_DEVICE_LINES, {}).items() if key != device}
    options["routes"] = {key: value for key, value in options.get("routes", {}).items() if key != line["endpoint_id"]}
    hass.config_entries.async_update_entry(entry, options=options)
    await coordinator.async_request_refresh()


class IceServers:
    """Relay addresses, shared by every device and renewed before they expire."""

    def __init__(self, entry: SimsonConfigEntry) -> None:
        self._entry = entry
        self._lock = asyncio.Lock()
        self._value: dict[str, Any] = {}
        self._until = 0.0

    async def get(self) -> dict[str, Any]:
        async with self._lock:
            if time.time() < self._until:
                return self._value
            coordinator = self._entry.runtime_data.coordinator
            try:
                fresh = await coordinator.api.ice_servers(coordinator.tenant_id, coordinator.site_id)
                self._value = {"ice_servers": fresh["ice_servers"], "relay": fresh.get("relay") is True}
                self._until = self._renewal(fresh.get("expires_at"))
            except (SimsonError, KeyError):
                # Calls on ordinary networks work without a relay. Ask again soon.
                self._value, self._until = self._value or {"ice_servers": _STUN, "relay": False}, time.time() + 60
            return self._value

    @staticmethod
    def _renewal(expires: str | None) -> float:
        """Renew at half life, so a call that starts now keeps its relay."""
        now = time.time()
        try:
            end = datetime.fromisoformat(str(expires).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
        except ValueError:
            return now + 3600
        return now + max(60, min((end - now) / 2, 6 * 3600))
