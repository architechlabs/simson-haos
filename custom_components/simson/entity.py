"""Shared entity base and device registry helpers."""

from __future__ import annotations

from collections.abc import Callable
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


class PhoneEntity(SimsonEntity):
    """Base for everything on one phone's device."""

    def __init__(self, coordinator: SimsonCoordinator, extension_id: str, key: str) -> None:
        super().__init__(coordinator)
        self.extension_id = extension_id
        self._attr_unique_id = f"{extension_id}_{key}"
        self._attr_translation_key = f"phone_{key}"
        self._attr_device_info = extension_device(coordinator, coordinator.data.extensions[extension_id])

    @property
    def phone(self) -> Extension | None:
        return self.coordinator.data.extensions.get(self.extension_id)

    @property
    def available(self) -> bool:
        return super().available and self.phone is not None


class PhoneSetting(PhoneEntity):
    """One of a phone's answering rules, kept in Simson."""

    def __init__(self, entry: SimsonConfigEntry, extension_id: str, key: str) -> None:
        super().__init__(entry.runtime_data.coordinator, extension_id, key)
        self.calls = entry.runtime_data.calls

    @property
    def rules(self) -> dict[str, Any] | None:
        phone = self.phone
        return phone.answering if phone else None


def for_each_phone(entry: SimsonConfigEntry, add: Callable[[list], None], build: Callable[[str], list], *, gateways: bool = False) -> None:
    """Create entities for every phone, or every gateway, now and as they are added in Simson."""
    coordinator = entry.runtime_data.coordinator
    known: set[str] = set()

    def add_new() -> None:
        fresh = []
        for extension_id, extension in coordinator.data.extensions.items():
            if extension.gateway != gateways or extension_id in known:
                continue
            known.add(extension_id)
            fresh.extend(build(extension_id))
        if fresh:
            add(fresh)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


def _for_each(entry: SimsonConfigEntry, add: Callable[[list], None], keys: Callable[[], list[str]], build: Callable[[str], list]) -> None:
    """Create entities for keys that appear later, such as a person's first device."""
    known: set[str] = set()

    def add_new() -> None:
        fresh = []
        for key in keys():
            if key not in known:
                known.add(key)
                fresh.extend(build(key))
        if fresh:
            add(fresh)

    add_new()
    entry.async_on_unload(entry.runtime_data.coordinator.async_add_listener(add_new))


def for_each_person(entry: SimsonConfigEntry, add: Callable[[list], None], build: Callable[[str], list]) -> None:
    _for_each(entry, add, entry.runtime_data.control.people, build)


def for_each_door(entry: SimsonConfigEntry, add: Callable[[list], None], build: Callable[[str], list]) -> None:
    runtime = entry.runtime_data
    _for_each(entry, add, lambda: [key for key in runtime.control.door_phones if key in runtime.coordinator.data.extensions], build)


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
