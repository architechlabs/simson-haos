"""Expose each installed scoped Simson automation as a native HA button."""
from pathlib import Path

from homeassistant.components.button import ButtonEntity
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .automation import NAME, read_automation_key
from .cloud import PRIVATE_DIR
from .companion import active_users
from .entity import SiteEntity
from .people import assigned_phones
from .protocol import DOMAIN


def automation_names(site_id):
    directory = Path(PRIVATE_DIR) / site_id
    names = []
    try:
        for candidate in sorted(directory.iterdir())[:256]:
            if candidate.suffix == ".key" and NAME.fullmatch(candidate.stem):
                try:
                    read_automation_key(site_id, candidate.stem)
                except (OSError, ValueError):
                    continue
                names.append(candidate.stem)
    except OSError:
        return []
    return names[:64]


async def async_setup_entry(hass, entry, async_add_entities):
    names = await hass.async_add_executor_job(automation_names, entry.runtime_data.site_id)
    site = entry.runtime_data
    async_add_entities([RefreshInventory(site), *[AutomationButton(site, name) for name in names]])
    added, task = {}, None

    async def discover():
        users = await active_users(hass)
        targets = {route["user_id"] for route in site.routes.values()} & users.keys()
        for user_id in sorted(targets - added.keys()):
            added[user_id] = CallPerson(site, user_id, users[user_id].name or "Home Assistant user")
            async_add_entities([added[user_id]])

    @callback
    def refresh():
        nonlocal task
        if task is None or task.done():
            task = entry.async_create_background_task(hass, discover(), "Simson people buttons")

    entry.async_on_unload(async_dispatcher_connect(hass, site.route_signal, refresh))
    await discover()


class CallPerson(SiteEntity, ButtonEntity):
    _attr_icon = "mdi:account-voice"

    def __init__(self, site, user_id, name):
        super().__init__(site, f"person:{user_id}:call", f"Call {name}", signals=(site.route_signal, site.inventory_signal))
        self.user_id = user_id

    @property
    def available(self):
        return len(assigned_phones(self.site, self.user_id)) == 1

    async def async_press(self):
        await self.hass.services.async_call(DOMAIN, "call_user", {
            "site_id": self.site.site_id, "user_id": self.user_id,
        }, blocking=True, context=self._context)


class RefreshInventory(SiteEntity, ButtonEntity):
    _attr_icon = "mdi:refresh"

    def __init__(self, site):
        super().__init__(site, "refresh_presence", "Refresh extension status", signals=(site.inventory_signal,))

    async def async_press(self):
        if self.site.inventory_feed is not None:
            self.site.inventory_feed.request()


class AutomationButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:phone-outgoing"

    def __init__(self, site, name):
        self.site = site
        self.automation = name
        self._attr_name = name.replace("_", " ").replace("-", " ").capitalize()
        self._attr_unique_id = f"{site.site_id}:automation:{name}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, site.site_id)}, name="Simson location",
            manufacturer="Architech Labs", entry_type=DeviceEntryType.SERVICE,
        )

    async def async_press(self):
        await self.hass.services.async_call(DOMAIN, "trigger_automation", {
            "site_id": self.site.site_id, "automation": self.automation,
        }, blocking=True, context=self._context)
