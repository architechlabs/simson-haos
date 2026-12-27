"""How long a call rings, and how long Home Assistant waits before it calls."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_CALL_DELAY, CONF_RING_TIME, DEFAULT_RING_TIME, MAX_CALL_DELAY, MAX_RING_TIME
from .coordinator import SimsonConfigEntry
from .entity import SimsonSetting


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([
        SimsonSeconds(entry, CONF_RING_TIME, DEFAULT_RING_TIME, 10, MAX_RING_TIME, "mdi:bell-ring-outline"),
        SimsonSeconds(entry, CONF_CALL_DELAY, 0, 0, MAX_CALL_DELAY, "mdi:timer-sand"),
    ])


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
