"""Simson: call between phones and extensions, with Home Assistant automations."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session
from homeassistant.helpers.typing import ConfigType
from homeassistant.setup import async_setup_component

from .alerts import CallAlerts
from .announcer import Announcer
from .api import SimsonApi
from .calling import Calls
from .const import API_BASE, CONF_SITE_ID
from .control import PhoneControl
from .coordinator import SimsonConfigEntry, SimsonCoordinator, SimsonRuntime
from .entity import workspace_details
from .frontend import async_register_card
from .lines import IceServers
from .model import CallEvent
from .oauth import SimsonOAuth2Implementation
from .room.manager import RoomLiveView, RoomManager, RoomPictureView, RoomSoundView
from .services import async_register_services
from .websocket import async_register_commands

PLATFORMS = ["binary_sensor", "sensor", "event", "button", "select", "number", "text", "switch", "camera"]
COMPANION = "simson_v2"
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services and dashboard card once."""
    await async_register_services(hass)
    await async_register_card(hass)
    async_register_commands(hass)
    hass.http.register_view(RoomSoundView(hass))
    hass.http.register_view(RoomPictureView(hass))
    hass.http.register_view(RoomLiveView(hass))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry) -> bool:
    session = OAuth2Session(hass, entry, SimsonOAuth2Implementation(hass))

    async def token() -> str:
        await session.async_ensure_token_valid()
        return session.token["access_token"]

    api = SimsonApi(async_get_clientsession(hass), API_BASE, token)
    coordinator = SimsonCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    rooms = RoomManager(hass, entry)
    await rooms.async_load()
    announcer = Announcer(hass, entry, coordinator)
    entry.runtime_data = SimsonRuntime(coordinator=coordinator, api=api, calls=Calls(coordinator), rooms=rooms, ice=IceServers(entry), announcer=announcer,
                                       control=PhoneControl(coordinator))
    # The location comes first, because phones and rooms are placed below it.
    dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, **workspace_details(coordinator))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await _async_attach_notifications(hass, entry, token)
    _async_attach_alerts(hass, entry, coordinator)
    announcer.start()
    coordinator.streamer.start()
    rooms.start()
    entry.async_on_unload(coordinator.streamer.stop)
    entry.async_on_unload(entry.add_update_listener(_async_update_options))
    return True


def _async_attach_alerts(hass: HomeAssistant, entry: SimsonConfigEntry, coordinator: SimsonCoordinator) -> None:
    """Alert the owners of device lines, unless the companion integration already does."""
    alerts = CallAlerts(hass, entry)

    def handle(event: CallEvent) -> None:
        if entry.data[CONF_SITE_ID] not in hass.data.get(COMPANION, {}).get("sites", {}):
            alerts.handle(event)

    entry.async_on_unload(coordinator.async_add_call_listener(handle))


async def _async_attach_notifications(hass, entry, token):
    bundled = await hass.async_add_executor_job(
        (Path(__file__).parent.parent / COMPANION / "manifest.json").is_file
    )
    if not bundled or not await async_setup_component(hass, COMPANION, {}):
        return
    from ..simson_v2 import async_attach_shared_site

    try:
        await async_attach_shared_site(hass, entry, token)
    except (OSError, ValueError):
        _LOGGER.warning("Could not load the Simson notification checkpoint")


async def _async_update_options(_hass: HomeAssistant, entry: SimsonConfigEntry) -> None:
    """Publish changes to the selected card extension without reconnecting OAuth."""
    entry.runtime_data.coordinator.async_update_listeners()


async def async_unload_entry(hass: HomeAssistant, entry: SimsonConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.rooms.async_stop()
    site = hass.data.get(COMPANION, {}).get("sites", {}).get(entry.data[CONF_SITE_ID])
    if site is not None and site.entry is entry:
        from ..simson_v2 import async_detach_site

        await async_detach_site(hass, site)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: SimsonConfigEntry) -> None:
    """Forget the rooms of a removed location."""
    await RoomManager(hass, entry).async_forget()
