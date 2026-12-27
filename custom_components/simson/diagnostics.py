"""Download diagnostics with every secret and personal identifier removed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import SimsonConfigEntry

REDACT = {"token", "access_token", "refresh_token", "id_token", "tenant_id", "site_id", "tenant_name", "site_name", "password", "username", "server"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: SimsonConfigEntry) -> dict[str, Any]:
    data = entry.runtime_data.coordinator.data
    site = hass.data.get("simson_v2", {}).get("sites", {}).get(entry.data.get("site_id"))
    notifications = {}
    if site is not None and site.entry is entry:
        notifications = {
            "feed": site.connection,
            "enabled": site.notifications_enabled,
            "assignments": len(site.routes),
            "call_events": dict(site.journal.totals),
            "outcomes": dict(site.notification_counts),
        }
    return {
        "entry": async_redact_data(dict(entry.data), REDACT),
        "options": async_redact_data(dict(entry.options), REDACT | {"routes", "device_lines", "call_target"}),
        "notifications": notifications,
        "rooms": [{"line": shown["line"], "call": shown["call"], "problem": shown["problem"], "video": shown["send_video"], "auto_answer": shown["auto_answer"]}
                  for shown in (room.describe() for room in entry.runtime_data.rooms.rooms.values())],
        "workspace": {
            "presence_state": data.presence_state,
            "phones": len([ext for ext in data.extensions.values() if not ext.gateway]),
            "phones_online": len([ext for ext in data.extensions.values() if ext.online]),
            "presets": len(data.automations),
            "numbers": len(data.numbers),
            "whatsapp_numbers": len(data.whatsapp),
            "outgoing_lines": len(data.outbound_routes),
            "active_calls": data.active_calls,
            "calls_seen": data.total_calls,
        },
    }
