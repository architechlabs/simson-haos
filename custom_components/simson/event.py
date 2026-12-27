"""A single event entity for call lifecycle changes: incoming, answered, ended, missed."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import EVENT_TYPES
from .coordinator import SimsonConfigEntry, SimsonCoordinator
from .entity import PhoneEntity, for_each_phone, workspace_device
from .model import CallEvent, RingEvent


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities([SimsonCallEvents(coordinator)])
    for_each_phone(entry, async_add_entities, lambda phone: [PhoneRinging(coordinator, phone)])


class SimsonCallEvents(EventEntity):
    """Fires for every call change, so automations can trigger on them."""

    _attr_has_entity_name = True
    _attr_translation_key = "calls"
    _attr_icon = "mdi:phone-log"
    _attr_event_types = EVENT_TYPES

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.tenant_id}:{coordinator.site_id}_call_events"
        self._attr_device_info = workspace_device(coordinator)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.async_add_call_listener(self._handle))

    @callback
    def _handle(self, event: CallEvent) -> None:
        call = event.call
        self._trigger_event(event.kind, {
            "call_id": call.id, "phase": call.phase, "started_at": call.started_at, "connected_at": call.connected_at, "ended_at": call.ended_at, "connected_seconds": call.connected_seconds,
            "caller_extension": event.caller["extension"] if event.caller else None, "caller_name": event.caller["name"] if event.caller else None,
            "callee_extension": event.callee["extension"] if event.callee else None, "callee_name": event.callee["name"] if event.callee else None,
        })
        self.async_write_ha_state()


class PhoneRinging(PhoneEntity, EventEntity):
    """Fires when this phone starts ringing, is answered or stops, whoever is calling."""

    _attr_icon = "mdi:phone-ring-outline"
    _attr_event_types = ["ringing", "answered", "ended", "missed"]

    def __init__(self, coordinator: SimsonCoordinator, extension_id: str) -> None:
        super().__init__(coordinator, extension_id, "ringing")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_ring_listener(self._handle))

    @callback
    def _handle(self, ring: RingEvent) -> None:
        if ring.phone.id != self.extension_id:
            return
        said = self.coordinator.describe_caller(ring)
        self._trigger_event(ring.kind, {
            "caller_name": said["caller"], "caller_number": said["caller_number"], "caller_type": ring.caller_kind,
            "line_name": said["line"] or None, "auto_answer": ring.auto_answer, "call_id": ring.call_id,
        })
        self.async_write_ha_state()
