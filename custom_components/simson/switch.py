"""Room choices that are on or off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import SimsonConfigEntry
from .entity import RoomEntity
from .room.manager import Room


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    entry.runtime_data.rooms.on_added(lambda room: async_add_entities([
        RoomSwitch(room, "auto_answer", "mdi:phone-in-talk-outline"), RoomSwitch(room, "send_video", "mdi:video-outline")]))


class RoomSwitch(RoomEntity, SwitchEntity):
    """Auto answer, or sharing the room's camera."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, room: Room, key: str, icon: str) -> None:
        super().__init__(room, key)
        self._attr_icon = icon

    @property
    def is_on(self) -> bool:
        return getattr(self.room.settings, self.key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.choose(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.choose(False)
