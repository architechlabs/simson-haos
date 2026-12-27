"""Shared entity base and device registry helpers."""

from __future__ import annotations

from typing import Any

from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_SITE_NAME, CONF_TENANT_NAME, DOMAIN
from .coordinator import SimsonConfigEntry, SimsonCoordinator
from .devices import under
from .model import Extension
from .room.manager import Room


def workspace_details(coordinator: SimsonCoordinator) -> dict[str, Any]:
    entry = coordinator.config_entry
    return {
        "identifiers": {(DOMAIN, f"{coordinator.tenant_id}:{coordinator.site_id}")},
        "name": f"{entry.data.get(CONF_TENANT_NAME, 'Simson')} · {entry.data.get(CONF_SITE_NAME, '')}".strip(" ·"),
        "manufacturer": "Architech Labs",
        "model": "Simson location",
        "configuration_url": "https://simson.architechlabs.in/dashboard/",
    }


def workspace_device(coordinator: SimsonCoordinator) -> DeviceInfo:
    return DeviceInfo(**workspace_details(coordinator))


def extension_device(coordinator: SimsonCoordinator, extension: Extension) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, extension.id)},
        name=f"{extension.extension} {extension.name}".strip(),
        manufacturer="Architech Labs",
        model="SIP gateway" if extension.gateway else "SIP phone",
        **under(coordinator.hass, coordinator.config_entry.entry_id, f"{coordinator.tenant_id}:{coordinator.site_id}"),
    )


class SimsonEntity(CoordinatorEntity[SimsonCoordinator]):
    """Base for everything that reads the shared workspace snapshot."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        super().__init__(coordinator)


class SimsonSetting(SimsonEntity):
    """A choice about calls, kept in the options of the integration."""

    def __init__(self, entry: SimsonConfigEntry, key: str) -> None:
        super().__init__(entry.runtime_data.coordinator)
        self.calls = entry.runtime_data.calls
        self.key = key
        self._attr_translation_key = key
        self._attr_unique_id = f"{self.coordinator.tenant_id}:{self.coordinator.site_id}_{key}"
        self._attr_device_info = workspace_device(self.coordinator)


class RoomEntity(Entity):
    """Base for everything that belongs to one room."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, room: Room, key: str) -> None:
        self.room, self.key = room, key
        self._attr_translation_key = f"room_{key}"
        self._attr_unique_id = f"{room.id}_{key}"
        coordinator = room.manager.coordinator
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room:{room.id}")}, name=room.settings.name, manufacturer="Architech Labs", model="Simson room",
            **under(coordinator.hass, coordinator.config_entry.entry_id, f"{coordinator.tenant_id}:{coordinator.site_id}"))

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.room.listen(self._room_changed))

    @callback
    def _room_changed(self) -> None:
        self.async_write_ha_state()

    async def choose(self, value: Any) -> None:
        """Change this setting of the room."""
        try:
            await self.room.manager.async_update(self.room, {self.key: value})
        except ValueError as error:
            raise ServiceValidationError(str(error)) from error
