"""The picture that a room receives, usable like any other camera."""

from __future__ import annotations

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import SimsonConfigEntry
from .entity import RoomEntity
from .room.manager import Room


async def async_setup_entry(hass: HomeAssistant, entry: SimsonConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    entry.runtime_data.rooms.on_added(lambda room: async_add_entities([RoomIncomingVideo(room)]))


class RoomIncomingVideo(RoomEntity, Camera):
    """Shows the other side during a video call. Put it on a dashboard or send it to a TV."""

    _attr_icon = "mdi:video-account"
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, room: Room) -> None:
        Camera.__init__(self)
        RoomEntity.__init__(self, room, "incoming")
        self._shown = ""

    @property
    def is_streaming(self) -> bool:
        return self.room.status.receiving_video

    @property
    def is_on(self) -> bool:
        return bool(self.room.status.screen_url)

    async def stream_source(self) -> str | None:
        return self.room.status.screen_url or None

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        return await self.room.manager.async_still(self.room, width)

    @callback
    def _room_changed(self) -> None:
        """Each call has a new address, so drop the stream of the last one."""
        if self.room.status.screen_url != self._shown:
            self._shown = self.room.status.screen_url
            stream, self.stream = self.stream, None
            if stream:
                self.hass.async_create_task(stream.stop())
            self.hass.async_create_task(self.async_refresh_providers())
        super()._room_changed()
