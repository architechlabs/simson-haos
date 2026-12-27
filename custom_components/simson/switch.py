"""Do not disturb and auto answer for phones, and the on/off choices of rooms."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import answering
from .coordinator import SimsonConfigEntry
from .entity import PhoneSetting, RoomEntity, for_each_phone
from .room.manager import Room


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    entry.runtime_data.rooms.on_added(lambda room: async_add_entities([
        RoomSwitch(room, "auto_answer", "mdi:phone-in-talk-outline"), RoomSwitch(room, "send_video", "mdi:video-outline")]))
    for_each_phone(entry, async_add_entities, lambda phone: [
        PhoneDoNotDisturb(entry, phone), PhoneAppCalls(entry, phone), PhoneAllowRequests(entry, phone)])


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


class PhoneDoNotDisturb(PhoneSetting, SwitchEntity):
    """Nobody rings this phone."""

    _attr_icon = "mdi:bell-off-outline"

    def __init__(self, entry: SimsonConfigEntry, extension_id: str) -> None:
        super().__init__(entry, extension_id, "dnd")

    @property
    def is_on(self) -> bool:
        return answering.do_not_disturb(self.rules)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.calls.set_do_not_disturb(self.extension_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.calls.set_do_not_disturb(self.extension_id, False)


class PhoneAppCalls(PhoneSetting, SwitchEntity):
    """Calls started by the Simson app, Home Assistant or a preset are picked up by themselves."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:robot-outline"

    def __init__(self, entry: SimsonConfigEntry, extension_id: str) -> None:
        super().__init__(entry, extension_id, "answer_app_calls")

    @property
    def is_on(self) -> bool:
        return answering.app_calls(self.rules)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.calls.change_answering(self.extension_id, lambda rules: answering.with_app_calls(rules, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.calls.change_answering(self.extension_id, lambda rules: answering.with_app_calls(rules, False))


class PhoneAllowRequests(PhoneSetting, SwitchEntity):
    """Whether one call may ask this phone to answer by itself."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:phone-check-outline"

    def __init__(self, entry: SimsonConfigEntry, extension_id: str) -> None:
        super().__init__(entry, extension_id, "allow_auto_requests")

    @property
    def is_on(self) -> bool:
        return answering.remote_allowed(self.rules)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.calls.change_answering(self.extension_id, lambda rules: answering.with_remote(rules, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.calls.change_answering(self.extension_id, lambda rules: answering.with_remote(rules, False))
