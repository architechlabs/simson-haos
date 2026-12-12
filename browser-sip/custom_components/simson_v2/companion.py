"""Resolve only push-enabled mobile devices assigned to a Home Assistant user."""
import re
from urllib.parse import urlsplit

from .protocol import HA_ID

DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
MOBILE_OS = {"android", "ios", "ipados"}


def companion_targets(hass):
    registrations = hass.data.get("mobile_app", {}).get("config_entries", {})
    devices = {}
    if not registrations:
        return devices
    from homeassistant.components.mobile_app.util import get_notify_service, supports_push

    for target, entry in registrations.items():
        data = entry.data
        user = data.get("user_id")
        device = data.get("device_id")
        if (
            not isinstance(user, str) or not HA_ID.fullmatch(user)
            or not isinstance(device, str) or not DEVICE_ID.fullmatch(device)
            or entry.disabled_by
            or str(data.get("os_name", "")).casefold() not in MOBILE_OS
        ):
            continue
        try:
            if not supports_push(hass, target):
                continue
            service = get_notify_service(hass, target)
        except (AttributeError, KeyError, TypeError):
            continue
        if not service or not hass.services.has_service("notify", service):
            continue
        name = str(data.get("device_name") or entry.title)
        devices.setdefault(user, {}).setdefault(device, (name[:80], service, entry))
    return devices


def companion_devices(hass):
    return {user: {device: (name, service) for device, (name, service, _) in targets.items()}
            for user, targets in companion_targets(hass).items()}


async def send_call_notification(hass, target, body):
    """Prefer Companion's remote provider for call alerts and their clear messages."""
    _, service, entry = target
    app = entry.data.get("app_data") or {}
    url = urlsplit(app.get("push_url") or "")
    if (app.get("push_token") and url.scheme == "https"
            and url.netloc == "mobile-apps.home-assistant.io"):
        try:
            from homeassistant.components.mobile_app.notify import _send_message
        except ImportError:
            # Older Core versions only expose the device notification action.
            pass
        else:
            from homeassistant.helpers.aiohttp_client import async_get_clientsession

            await _send_message(async_get_clientsession(hass), entry.title, entry.data, body)
            return
    await hass.services.async_call("notify", service, body, blocking=True)


async def active_users(hass):
    return {user.id: user for user in await hass.auth.async_get_users()
            if user.is_active and not user.system_generated and HA_ID.fullmatch(user.id)}


def directory_devices(hass):
    """Expose the tracker for the exact push registration, never infer it by name."""
    from homeassistant.helpers import entity_registry as er
    registry = er.async_get(hass)
    users = {}
    for user, targets in companion_targets(hass).items():
        phones = []
        for device, (name, service, entry) in list(targets.items())[:16]:
            row = {"id": device, "name": name, "notify_service": f"notify.{service}"}
            entries = er.async_entries_for_config_entry(registry, entry.entry_id)
            trackers = [entity.entity_id for entity in entries if not entity.disabled_by
                        and entity.entity_id.startswith("device_tracker.")]
            if len(trackers) == 1:
                row["entity_id"] = trackers[0]
            phones.append(row)
        users[user] = phones
    return users
