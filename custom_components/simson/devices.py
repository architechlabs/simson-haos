"""Device registry helpers that work before and after Home Assistant 2026.8."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN

# Newer versions look devices up per config entry and retire the old calls.
_BY_ENTRY = hasattr(dr.DeviceRegistry, "async_get_device_by_identifier")


@callback
def find_device(hass: HomeAssistant, entry_id: str, identifier: str) -> dr.DeviceEntry | None:
    registry = dr.async_get(hass)
    if _BY_ENTRY:
        return registry.async_get_device_by_identifier((DOMAIN, identifier), entry_id)
    return registry.async_get_device(identifiers={(DOMAIN, identifier)})


@callback
def under(hass: HomeAssistant, entry_id: str, identifier: str) -> dict[str, Any]:
    """The part of a DeviceInfo that places a device below another one."""
    if not _BY_ENTRY:
        return {"via_device": (DOMAIN, identifier)}
    parent = find_device(hass, entry_id, identifier)
    return {"via_device_id": parent.id} if parent else {}
