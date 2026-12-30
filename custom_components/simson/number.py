"""Ring time and call delay, and how long each phone waits before it answers by itself."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import answering
from .const import CONF_CALL_DELAY, CONF_CALL_TIME_LIMIT, CONF_RING_TIME, DEFAULT_RING_TIME, MAX_CALL_DELAY, MAX_CALL_TIME_LIMIT, MAX_RING_TIME
from .coordinator import SimsonConfigEntry
from .entity import PhoneSetting, SimsonSetting, for_each_phone


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([
        SimsonSeconds(entry, CONF_RING_TIME, DEFAULT_RING_TIME, 10, MAX_RING_TIME, "mdi:bell-ring-outline"),
        SimsonSeconds(entry, CONF_CALL_DELAY, 0, 0, MAX_CALL_DELAY, "mdi:timer-sand"),
        SimsonCallTimeLimit(entry, CONF_CALL_TIME_LIMIT, 0, 0, MAX_CALL_TIME_LIMIT, "mdi:timer-off-outline"),
    ])
    for_each_phone(entry, async_add_entities, lambda phone: [PhoneAnswerDelay(entry, phone)])


class SimsonSeconds(SimsonSetting, NumberEntity):
    """A time that applies to every call Home Assistant starts."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_native_step = 1

    def __init__(self, entry: SimsonConfigEntry, key: str, default: int, low: int, high: int, icon: str) -> None:
        super().__init__(entry, key)
        self._default = default
        self._attr_native_min_value, self._attr_native_max_value, self._attr_icon = low, high, icon

    @property
    def native_value(self) -> int:
        return int(self.calls.setting(self.key, self._default))

    async def async_set_native_value(self, value: float) -> None:
        self.calls.save(**{self.key: int(value)})


class SimsonCallTimeLimit(SimsonSeconds):
    """Ends calls Home Assistant started after this many minutes. 0, the default, never does."""

    _attr_native_unit_of_measurement = UnitOfTime.MINUTES


class PhoneAnswerDelay(PhoneSetting, NumberEntity):
    """How long this phone rings before it picks up by itself."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_native_min_value, _attr_native_max_value, _attr_native_step = 0, 10, 1
    _attr_icon = "mdi:timer-outline"

    def __init__(self, entry: SimsonConfigEntry, extension_id: str) -> None:
        super().__init__(entry, extension_id, "auto_answer_delay")

    @property
    def available(self) -> bool:
        # There is nothing to delay until the phone answers something by itself.
        return super().available and (answering.mode(self.rules) != "off" or answering.app_calls(self.rules))

    @property
    def native_value(self) -> int:
        return answering.delay(self.rules)

    async def async_set_native_value(self, value: float) -> None:
        await self.calls.change_answering(self.extension_id, lambda rules: answering.with_delay(rules, int(value)))
