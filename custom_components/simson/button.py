"""Press a button to call a phone, or to run a call preset such as a doorbell flow."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import SimsonError
from .coordinator import SimsonConfigEntry, SimsonCoordinator
from .entity import (PhoneEntity, PhoneSetting, RoomEntity, SimsonEntity, SimsonSetting, extension_device, for_each_door,
                     for_each_person, for_each_phone, workspace_device)
from .resolve import ResolveError, default_caller, find_automation, plan_call, runnable
from .room.manager import Room


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data.coordinator
    known: set[str] = set()

    def _add_new() -> None:
        fresh: list[ButtonEntity] = []
        for ext_id, ext in coordinator.data.extensions.items():
            if ext.gateway or f"call:{ext_id}" in known:
                continue
            known.add(f"call:{ext_id}")
            fresh.append(SimsonCallButton(coordinator, ext_id))
        for automation_id in coordinator.data.automations:
            if f"preset:{automation_id}" in known:
                continue
            known.add(f"preset:{automation_id}")
            fresh.append(SimsonPresetButton(coordinator, automation_id))
        if fresh:
            async_add_entities(fresh)

    async_add_entities([SimsonCallNumber(entry), SimsonEndCalls(entry), SimsonClearStuckCalls(entry)])
    for_each_phone(entry, async_add_entities, lambda phone: [PhoneCallSpeaker(entry, phone), PhoneHangUp(entry, phone),
                                                             *(PhoneAction(entry, phone, action) for action in _ACTIONS)])
    for_each_phone(entry, async_add_entities, lambda line: [PhoneHangUp(entry, line)], gateways=True)
    for_each_person(entry, async_add_entities, lambda user: [CallPerson(entry, user)])
    for_each_door(entry, async_add_entities, lambda phone: [OpenDoor(entry, phone)])
    entry.runtime_data.rooms.on_added(lambda room: async_add_entities([
        RoomButton(room, "start", "mdi:phone"), RoomButton(room, "answer", "mdi:phone-incoming"), RoomButton(room, "end", "mdi:phone-hangup")]))
    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class SimsonCallButton(SimsonEntity, ButtonEntity):
    """Calls this phone from the default phone. Press it from a dashboard or an automation."""

    _attr_translation_key = "call_extension"

    def __init__(self, coordinator: SimsonCoordinator, extension_id: str) -> None:
        super().__init__(coordinator)
        self.extension_id = extension_id
        self._attr_unique_id = f"{extension_id}_call"
        self._attr_device_info = extension_device(coordinator, coordinator.data.extensions[extension_id])

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return super().available and self.extension_id in data.extensions and data.extensions[self.extension_id].enabled and data.media_node_id is not None

    async def async_press(self) -> None:
        data = self.coordinator.data
        target = data.extensions[self.extension_id]
        try:
            source = default_caller(data, self.coordinator.default_extension, exclude_id=target.id)
            node, source_id, target_id = plan_call(data, source, target.extension)
            await self.coordinator.api.start_call(self.coordinator.tenant_id, self.coordinator.site_id, node, source_id, target_id)
        except (ResolveError, SimsonError) as error:
            raise HomeAssistantError(str(error)) from error
        await self.coordinator.async_request_refresh()


class SimsonCallNumber(SimsonSetting, ButtonEntity):
    """Calls the number to call, through the chosen outgoing line, after the chosen delay."""

    _attr_icon = "mdi:phone-dial"

    def __init__(self, entry: SimsonConfigEntry) -> None:
        super().__init__(entry, "call_number")

    async def async_press(self) -> None:
        await self.calls.place(self.calls.target)


class SimsonEndCalls(SimsonSetting, ButtonEntity):
    """Ends every call at this location, and calls that still wait for their delay."""

    _attr_icon = "mdi:phone-hangup"

    def __init__(self, entry: SimsonConfigEntry) -> None:
        super().__init__(entry, "end_calls")

    async def async_press(self) -> None:
        await self.calls.end_all()


class SimsonClearStuckCalls(SimsonSetting, ButtonEntity):
    """Ends every call and frees every phone and line, also when no call is shown."""

    _attr_icon = "mdi:phone-remove-outline"

    def __init__(self, entry: SimsonConfigEntry) -> None:
        super().__init__(entry, "clear_stuck_calls")

    async def async_press(self) -> None:
        outcome = await self.coordinator.config_entry.runtime_data.clear_stuck_calls()
        if outcome["failed"]:
            raise HomeAssistantError(f"Could not clear {', '.join(outcome['failed'])}. Try again in a moment.")


class RoomButton(RoomEntity, ButtonEntity):
    """Start, answer or end the call of a room."""

    def __init__(self, room: Room, key: str, icon: str) -> None:
        super().__init__(room, key)
        self._attr_icon = icon

    async def async_press(self) -> None:
        rooms = self.room.manager
        await {"start": rooms.async_call, "answer": rooms.async_answer, "end": rooms.async_end}[self.key](self.room)


class SimsonPresetButton(SimsonEntity, ButtonEntity):
    """Runs a saved call preset, for example ringing the kitchen when the front door bell is pressed."""

    _attr_translation_key = "run_preset"

    def __init__(self, coordinator: SimsonCoordinator, automation_id: str) -> None:
        super().__init__(coordinator)
        self.automation_id = automation_id
        automation = coordinator.data.automations[automation_id]
        self._attr_unique_id = f"{automation_id}_preset"
        self._attr_name = automation.name
        self._attr_device_info = workspace_device(coordinator)

    @property
    def available(self) -> bool:
        automation = self.coordinator.data.automations.get(self.automation_id)
        return super().available and automation is not None and automation.enabled

    async def async_press(self) -> None:
        try:
            automation = runnable(find_automation(self.coordinator.data, self.automation_id))
            await self.coordinator.api.run_automation(self.coordinator.tenant_id, self.coordinator.site_id, automation.node_id, automation.id, automation.revision)
        except (ResolveError, SimsonError) as error:
            raise HomeAssistantError(str(error)) from error
        await self.coordinator.async_request_refresh()


class PhoneCallSpeaker(PhoneSetting, ButtonEntity):
    """Calls this phone from the default phone and asks it to answer on its loudspeaker."""

    _attr_icon = "mdi:bullhorn-outline"

    def __init__(self, entry: SimsonConfigEntry, extension_id: str) -> None:
        super().__init__(entry, extension_id, "call_speaker")

    @property
    def available(self) -> bool:
        phone = self.phone
        return super().available and phone.enabled and self.coordinator.data.media_node_id is not None

    async def async_press(self) -> None:
        await self.calls.place(self.phone.extension, delay=0, target_auto=True)


class PhoneHangUp(PhoneSetting, ButtonEntity):
    """Ends the calls on this phone or outside line."""

    _attr_icon = "mdi:phone-hangup-outline"

    def __init__(self, entry: SimsonConfigEntry, extension_id: str) -> None:
        super().__init__(entry, extension_id, "hang_up")

    async def async_press(self) -> None:
        await self.calls.release_phone(self.phone.extension)
        await self.coordinator.config_entry.runtime_data.control.release(self.phone)


# action -> (icon, the phone states in which it can be pressed, shown without being enabled first)
_ACTIONS = {
    "answer": ("mdi:phone-incoming", ("ringing",), True),
    "decline": ("mdi:phone-remove", ("ringing",), True),
    "silence": ("mdi:bell-off-outline", ("ringing",), False),
    "hold": ("mdi:pause-circle-outline", ("in_call",), False),
    "resume": ("mdi:play-circle-outline", ("in_call",), False),
}


class PhoneAction(PhoneEntity, ButtonEntity):
    """Answer, decline, silence, hold or resume this phone while it can be done."""

    def __init__(self, entry: SimsonConfigEntry, extension_id: str, action: str) -> None:
        super().__init__(entry.runtime_data.coordinator, extension_id, action)
        self.action = action
        self.control = entry.runtime_data.control
        self._attr_icon, self._states, self._attr_entity_registry_enabled_default = _ACTIONS[action]

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.phone_state(self.phone.extension) in self._states

    async def async_press(self) -> None:
        await self.control.run(self.phone, self.action)


class CallPerson(SimsonEntity, ButtonEntity):
    """Calls a Home Assistant user on their own phone or tablet."""

    _attr_icon = "mdi:account-voice"

    def __init__(self, entry: SimsonConfigEntry, user_id: str) -> None:
        coordinator = entry.runtime_data.coordinator
        super().__init__(coordinator)
        self.user_id = user_id
        self.control = entry.runtime_data.control
        self.calls = entry.runtime_data.calls
        self._attr_unique_id = f"{coordinator.tenant_id}:{coordinator.site_id}_{user_id}_call_user"
        self._attr_name = f"Call {self.control.person_name(user_id)}"
        self._attr_device_info = workspace_device(coordinator)

    @property
    def available(self) -> bool:
        return super().available and bool(self.control.phones_of(self.user_id))

    async def async_press(self) -> None:
        await self.calls.place(self.control.persons_phone(self.user_id).extension, delay=0)


class OpenDoor(PhoneEntity, ButtonEntity):
    """Sends the door phone its open code, during a call with it."""

    _attr_icon = "mdi:door-open"

    def __init__(self, entry: SimsonConfigEntry, extension_id: str) -> None:
        super().__init__(entry.runtime_data.coordinator, extension_id, "open_door")
        self.control = entry.runtime_data.control

    @property
    def available(self) -> bool:
        return (super().available and bool(self.control.door_phones.get(self.extension_id, {}).get("open_code"))
                and self.coordinator.phone_state(self.phone.extension) == "in_call")

    async def async_press(self) -> None:
        await self.hass.services.async_call("simson", "open_door", {"phone": self.phone.extension,
                                            "config_entry_id": self.coordinator.config_entry.entry_id}, blocking=True)
