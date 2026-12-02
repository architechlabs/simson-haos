"""Simson: call between phones and extensions, with Home Assistant automations."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session
from homeassistant.helpers.typing import ConfigType
from homeassistant.setup import async_setup_component

from .api import SimsonApi
from .const import API_BASE, CONF_SITE_ID
from .coordinator import SimsonConfigEntry, SimsonCoordinator, SimsonRuntime
from .frontend import async_register_card
from .oauth import SimsonOAuth2Implementation
from .services import async_register_services

PLATFORMS = ["binary_sensor", "sensor", "event", "button", "select"]
COMPANION = "simson_v2"
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services and dashboard card once."""
    await async_register_services(hass)
    await async_register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry) -> bool:
    session = OAuth2Session(hass, entry, SimsonOAuth2Implementation(hass))

    async def token() -> str:
        await session.async_ensure_token_valid()
        return session.token["access_token"]

    api = SimsonApi(async_get_clientsession(hass), API_BASE, token)
    coordinator = SimsonCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = SimsonRuntime(coordinator=coordinator, api=api)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await _async_attach_notifications(hass, entry, token)
    coordinator.streamer.start()
    entry.async_on_unload(coordinator.streamer.stop)
    entry.async_on_unload(entry.add_update_listener(_async_update_options))
    return True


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
    site = hass.data.get(COMPANION, {}).get("sites", {}).get(entry.data[CONF_SITE_ID])
    if site is not None and site.entry is entry:
        from ..simson_v2 import async_detach_site

        await async_detach_site(hass, site)
    return True
