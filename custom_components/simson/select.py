"""Choices about calls: the calling phone, the line, what a phone answers, and room devices."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import answering
from .const import CONF_CALL_TARGET, CONF_DEFAULT_EXTENSION, CONF_OUTGOING_LINE, DOMAIN
from .coordinator import SimsonConfigEntry, SimsonCoordinator
from .entity import PhoneSetting, RoomEntity, SimsonEntity, SimsonSetting, for_each_phone, workspace_device
from .resolve import ResolveError, default_caller
from .room.manager import Room

AUTOMATIC = "Automatic"
NONE = "None"


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    for_each_phone(entry, async_add_entities, lambda phone: [PhoneAutoAnswer(entry, phone)])
    async_add_entities([SimsonDefaultPhone(entry.runtime_data.coordinator), SimsonPhoneToCall(entry), SimsonOutgoingLine(entry)])
    entry.runtime_data.rooms.on_added(lambda room: async_add_entities([
        RoomChoice(room, "camera", "mdi:cctv"), RoomChoice(room, "microphone", "mdi:microphone-outline"), RoomChoice(room, "speaker", "mdi:speaker"),
        RoomChoice(room, "screen", "mdi:television"), RoomChoice(room, "target", "mdi:phone-outgoing-outline")]))


class SimsonDefaultPhone(SimsonEntity, SelectEntity):
    """The calling phone for the Call buttons and for services that leave `from_extension` out."""

    _attr_translation_key = "default_phone"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.tenant_id}:{coordinator.site_id}_default_phone"
        self._attr_device_info = workspace_device(coordinator)

    def _usable(self) -> dict[str, str]:
        return {ext.extension: f"{ext.extension} {ext.name}".strip() for ext in self.coordinator.data.extensions.values() if ext.enabled and not ext.gateway}

    @property
    def options(self) -> list[str]:
        return [self._usable()[number] for number in sorted(self._usable(), key=lambda n: (len(n), n))]

    @property
    def current_option(self) -> str | None:
        try:
            return self._usable().get(default_caller(self.coordinator.data, self.coordinator.default_extension))
        except ResolveError:
            return None

    async def async_select_option(self, option: str) -> None:
        number = next((number for number, label in self._usable().items() if label == option), None)
        if number is None:
            return
        entry = self.coordinator.config_entry
        self.hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_DEFAULT_EXTENSION: number})
        self.async_write_ha_state()


def phone_labels(coordinator: SimsonCoordinator, *, without: str = "") -> dict[str, str]:
    """Every phone that can be called, as extension -> label, in number order."""
    phones = [ext for ext in coordinator.data.extensions.values() if ext.enabled and not ext.gateway and ext.id != without]
    return {ext.extension: f"{ext.extension} {ext.name}".strip() for ext in sorted(phones, key=lambda ext: (len(ext.extension), ext.extension))}


class SimsonPhoneToCall(SimsonSetting, SelectEntity):
    """Puts a phone's extension into Number to call."""

    _attr_icon = "mdi:phone-outgoing-outline"

    def __init__(self, entry: SimsonConfigEntry) -> None:
        super().__init__(entry, "phone_to_call")

    @property
    def options(self) -> list[str]:
        return list(phone_labels(self.coordinator).values())

    @property
    def current_option(self) -> str | None:
        return phone_labels(self.coordinator).get(self.calls.target)

    async def async_select_option(self, option: str) -> None:
        self.calls.save(**{CONF_CALL_TARGET: next(number for number, label in phone_labels(self.coordinator).items() if label == option)})


class SimsonOutgoingLine(SimsonSetting, SelectEntity):
    """The trunk, gateway or WhatsApp number that calls to outside numbers use."""

    _attr_icon = "mdi:phone-forward-outline"

    def __init__(self, entry: SimsonConfigEntry) -> None:
        super().__init__(entry, CONF_OUTGOING_LINE)

    def _lines(self) -> dict[str, str]:
        """Label -> id. Lines that only a phone can dial are left out."""
        labels: dict[str, str] = {}
        for line in self.coordinator.data.outbound_routes:
            if line["gateway_id"]:
                labels[line["name"] if line["name"] not in labels else f"{line['name']} ({line['prefix']})"] = line["id"]
        return labels

    @property
    def options(self) -> list[str]:
        return [AUTOMATIC, *self._lines()]

    @property
    def current_option(self) -> str:
        chosen = self.calls.setting(CONF_OUTGOING_LINE)
        return next((label for label, line in self._lines().items() if line == chosen), AUTOMATIC)

    async def async_select_option(self, option: str) -> None:
        self.calls.save(**{CONF_OUTGOING_LINE: self._lines().get(option, "")})


class RoomChoice(RoomEntity, SelectEntity):
    """Choose one device of a room. The list follows what Home Assistant has."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, room: Room, key: str, icon: str) -> None:
        super().__init__(room, key)
        self._attr_icon = icon

    def _entities(self, domain: str, *, without_class: str = "") -> dict[str, str]:
        registry = er.async_get(self.hass)
        found = {}
        for state in self.hass.states.async_all(domain):
            if without_class and state.attributes.get("device_class") == without_class:
                continue
            known = registry.async_get(state.entity_id)
            if not known or known.platform != DOMAIN or not known.unique_id.endswith("_incoming"):
                found[state.entity_id] = state.name
        return dict(sorted(found.items(), key=lambda item: item[1].casefold()))

    def _values(self) -> dict[str, str]:
        """Setting value -> label."""
        coordinator = self.room.manager.coordinator
        own = self.room.settings.endpoint_id
        if self.key == "camera":
            return {"": NONE, **self._entities("camera")}
        if self.key == "screen":
            return {"none": NONE, **self._entities("media_player", without_class="speaker")}
        if self.key == "target":
            return phone_labels(coordinator, without=own)
        phones = {f"phone:{ext.id}": f"Phone {ext.extension} {ext.name}".strip() for ext in coordinator.data.extensions.values()
                  if ext.enabled and not ext.gateway and ext.id != own}
        if self.key == "microphone":
            return {"none": NONE, "camera": "The camera's microphone", **phones, **self._entities("camera")}
        return {"none": NONE, "screen": "Same as the screen", **phones, **self._entities("media_player")}

    def _labels(self) -> dict[str, str]:
        """Unique label -> setting value, always including the current one."""
        values = self._values()
        current = getattr(self.room.settings, self.key)
        if current and current not in values:
            values[current] = current.removeprefix("phone:")
        labels: dict[str, str] = {}
        for value, label in values.items():
            labels[label if label not in labels else f"{label} ({value})"] = value
        return labels

    @property
    def options(self) -> list[str]:
        return list(self._labels())

    @property
    def current_option(self) -> str | None:
        current = getattr(self.room.settings, self.key)
        return next((label for label, value in self._labels().items() if value == current), None)

    async def async_select_option(self, option: str) -> None:
        await self.choose(self._labels()[option])


class PhoneAutoAnswer(PhoneSetting, SelectEntity):
    """Who this phone picks up by itself, on its loudspeaker when the phone supports it."""

    _attr_icon = "mdi:phone-in-talk"

    def __init__(self, entry: SimsonConfigEntry, extension_id: str) -> None:
        super().__init__(entry, extension_id, "auto_answer")

    @property
    def options(self) -> list[str]:
        # A rule naming particular phones or lines is set with the set_answering action.
        return [mode for mode in answering.MODES if mode != "custom" or self.current_option == "custom"]

    @property
    def current_option(self) -> str:
        return answering.mode(self.rules)

    async def async_select_option(self, option: str) -> None:
        await self.calls.change_answering(self.extension_id, lambda rules: answering.with_mode(rules, option))
