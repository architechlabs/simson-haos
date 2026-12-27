"""The number that the Call number button dials."""

from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_CALL_TARGET
from .coordinator import SimsonConfigEntry
from .entity import SimsonSetting


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([SimsonCallTarget(entry)])


class SimsonCallTarget(SimsonSetting, TextEntity):
    """An extension such as 1202, or an outside number such as +91 98765 43210."""

    _attr_icon = "mdi:dialpad"
    _attr_native_max = 24
    _attr_pattern = r"^[0-9+*(). \-]*$"

    def __init__(self, entry: SimsonConfigEntry) -> None:
        super().__init__(entry, CONF_CALL_TARGET)

    @property
    def native_value(self) -> str:
        return self.calls.target

    async def async_set_value(self, value: str) -> None:
        self.calls.save(**{self.key: value.strip()})
