"""Ring the Companion app of the person whose line is called.

Only used when the Simson V2 companion integration is absent, which does the
same with more choices.
"""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlencode

from homeassistant.core import HomeAssistant, callback

from .const import CONF_DEVICE_LINES
from .coordinator import SimsonConfigEntry
from .model import CallEvent

_LOGGER = logging.getLogger(__name__)


def push_targets(hass: HomeAssistant, user_id: str) -> dict[str, str]:
    """Device id to notify service, for the phones and tablets where this user is signed in."""
    if not hass.data.get("mobile_app", {}).get("config_entries"):
        return {}
    from homeassistant.components.mobile_app.util import get_notify_service, supports_push

    services: dict[str, str] = {}
    for webhook, entry in hass.data["mobile_app"]["config_entries"].items():
        try:
            if entry.disabled_by or entry.data.get("user_id") != user_id or not supports_push(hass, webhook):
                continue
            service = get_notify_service(hass, webhook)
        except (AttributeError, KeyError, TypeError):
            continue
        if service and hass.services.has_service("notify", service):
            services[str(entry.data.get("device_id") or webhook)] = service
    return services


def push_services(hass: HomeAssistant, user_id: str, devices: list[str] | None = None) -> list[str]:
    """The notify services to use: the chosen devices, or all of the user's."""
    return [service for device, service in push_targets(hass, user_id).items() if not devices or device in devices]


class CallAlerts:
    """Sends one alert per call and removes it as soon as the call is taken or over."""

    def __init__(self, hass: HomeAssistant, entry: SimsonConfigEntry) -> None:
        self._hass, self._entry = hass, entry
        self._sent: dict[str, list[str]] = {}

    @callback
    def handle(self, event: CallEvent) -> None:
        call = event.call.id
        if event.kind != "incoming":
            for service in self._sent.pop(call, []):
                self._send(service, {"message": "clear_notification", "data": {"tag": f"simson_{call}"}})
            return
        number = event.callee["extension"] if event.callee else None
        line = next((line for line in self._entry.options.get(CONF_DEVICE_LINES, {}).values() if number and line["extension"] == number), None)
        if line is None or call in self._sent:
            return
        route = self._entry.options.get("routes", {}).get(line["endpoint_id"], {})
        path = f"{route.get('dashboard_path', '/lovelace')}?" + urlencode(
            {"simson_site": self._entry.data["site_id"], "simson_extension": number, "simson_call": call})
        caller = event.caller["name"] or event.caller["extension"] if event.caller else "Simson"
        self._sent[call] = push_services(self._hass, line["user_id"], route.get("devices") if route.get("user_id") == line["user_id"] else None)
        while len(self._sent) > 32:
            self._sent.pop(next(iter(self._sent)))
        for service in self._sent[call]:
            self._send(service, {"title": caller, "message": "Incoming call. Tap to answer.", "data": {
                "tag": f"simson_{call}", "url": path, "clickAction": path, "ttl": 0, "priority": "high", "channel": "Simson incoming calls",
                "importance": "high", "visibility": "private", "timeout": 45, "persistent": True, "sticky": True,
                "push": {"interruption-level": "time-sensitive", "sound": "default"},
                "actions": [{"action": "URI", "title": "Answer", "uri": path}]}})

    def _send(self, service: str, body: dict) -> None:
        async def deliver() -> None:
            try:
                async with asyncio.timeout(8):
                    await self._hass.services.async_call("notify", service, body, blocking=True)
            except Exception as error:  # noqa: BLE001 - a push provider must never disturb the call
                _LOGGER.debug("A call alert was not delivered: %s", type(error).__name__)

        self._entry.async_create_background_task(self._hass, deliver(), "Simson call alert")
