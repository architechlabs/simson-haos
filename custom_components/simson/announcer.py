"""Say on Home Assistant speakers what a call is doing, the way the user wrote it."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Coroutine
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from .announce_rules import DEFAULT_MESSAGE, CallBook, Notice, Rule, parse_contacts, words
from .const import CONF_CONTACTS
from .coordinator import SimsonConfigEntry, SimsonCoordinator
from .model import RingEvent

_LOGGER = logging.getLogger(__name__)

SUBENTRY_ANNOUNCEMENT = "announcement"
# Wait a moment so every phone of a group is known before saying who is ringing.
GATHER_SECONDS = 0.5
# A hunt group rings the next phone right after the last one stops.
SETTLE_SECONDS = 2.0
# A speaker's volume is put back once the words have had time to finish.
SPEECH_LEAD_SECONDS = 1.5
SPEECH_SECONDS_PER_CHARACTER = 0.08
MAX_PLAYBACK_WAIT = 30
_TRUTHY = {"true", "yes", "on", "1"}


class Announcer:
    """Listens to ringing phones and speaks the matching announcements."""

    def __init__(self, hass: HomeAssistant, entry: SimsonConfigEntry, coordinator: SimsonCoordinator) -> None:
        self._hass, self._entry, self._coordinator = hass, entry, coordinator
        self._book = CallBook()
        self._said: deque[tuple[str, str, str]] = deque(maxlen=256)
        self._speakers: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()

    def start(self) -> None:
        self._entry.async_on_unload(self._coordinator.async_add_ring_listener(self._on_ring))
        self._entry.async_on_unload(self.stop)

    @callback
    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()

    def rules(self) -> list[Rule]:
        return [Rule.from_data(identifier, {**item.data, "name": item.title})
                for identifier, item in self._entry.subentries.items() if item.subentry_type == SUBENTRY_ANNOUNCEMENT]

    def _run(self, work: Coroutine[Any, Any, None]) -> None:
        task = self._hass.async_create_background_task(work, "simson announcement")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @callback
    def _on_ring(self, ring: RingEvent) -> None:
        if ring.caller_kind == "message":
            return
        for notice in self._book.add(ring):
            self._consider(notice, self._book.phone_ids(ring.call_id), self._book.phones(ring.call_id))
        if ring.kind in ("ended", "missed") and self._book.idle(ring.call_id):
            self._run(self._settle(ring.call_id))

    async def _settle(self, call_id: str) -> None:
        await asyncio.sleep(SETTLE_SECONDS)
        phone_ids, phones = self._book.phone_ids(call_id), self._book.phones(call_id)
        if notice := self._book.finish(call_id):
            self._consider(notice, phone_ids, phones)

    def _consider(self, notice: Notice, phone_ids: set[str], phones: list[str]) -> None:
        for rule in self.rules():
            key = (rule.id, notice.ring.call_id, notice.event)
            if key not in self._said and rule.matches(notice.event, notice.ring, phone_ids):
                self._said.append(key)
                self._run(self._announce(rule, notice, phones))

    async def _announce(self, rule: Rule, notice: Notice, phones: list[str]) -> None:
        call_id = notice.ring.call_id
        if notice.event == "ringing":
            await asyncio.sleep(GATHER_SECONDS)
            phones = self._book.phones(call_id) or phones
        if rule.quiet_at(dt_util.now().time()):
            return
        contacts = parse_contacts(self._entry.options.get(CONF_CONTACTS))
        lines = self._coordinator.data.lines
        variables = {**words(notice.ring, lines, contacts, phones), "event": notice.event}
        if rule.condition and (self.render(rule.condition, variables) or "").strip().lower() not in _TRUTHY:
            return
        # A broken template still announces the call, in the standard words.
        message = self.render(rule.message, variables)
        if message is None:
            message = self.render(DEFAULT_MESSAGE, variables) or ""
        for turn in range(rule.repeat_times if rule.repeat_every and notice.event == "ringing" else 1):
            if turn:
                await asyncio.sleep(rule.repeat_every)
                if not self._book.ringing(call_id):
                    return
            await self.say(list(rule.speakers), message, engine=rule.tts_engine, language=rule.language, volume=rule.volume, chime=rule.chime)

    def render(self, template: str, variables: dict[str, Any]) -> str | None:
        try:
            return str(Template(template, self._hass).async_render(variables, parse_result=False)).strip()
        except Exception as error:  # noqa: BLE001 - a user's template must never break announcing
            _LOGGER.warning("A Simson announcement template could not be rendered: %s", error)
            return None

    async def say(self, speakers: list[str], message: str, *, engine: str | None = None, language: str | None = None,
                  volume: int | None = None, chime: str = "") -> None:
        """Speak on the given speakers, one announcement at a time per speaker."""
        if not speakers or not message:
            return
        engine = engine or next(iter(sorted(self._hass.states.async_entity_ids("tts"))), None)
        if engine is None:
            _LOGGER.warning("Simson cannot speak: add a text-to-speech service to Home Assistant first")
            return
        locks = [self._speakers.setdefault(speaker, asyncio.Lock()) for speaker in sorted(set(speakers))]
        for lock in locks:  # always in the same order, so two announcements cannot block each other
            await lock.acquire()
        try:
            await self._speak(speakers, message, engine, language, volume, chime)
        finally:
            for lock in locks:
                lock.release()

    async def _speak(self, speakers: list[str], message: str, engine: str, language: str | None, volume: int | None, chime: str) -> None:
        previous: dict[str, float] = {}
        if volume is not None:
            for speaker in speakers:
                state = self._hass.states.get(speaker)
                if state and isinstance(state.attributes.get("volume_level"), (int, float)):
                    previous[speaker] = state.attributes["volume_level"]
                await self._call("media_player", "volume_set", {"entity_id": speaker, "volume_level": volume / 100})
        try:
            if chime:
                await self._call("media_player", "play_media", {"entity_id": speakers, "media_content_id": chime, "media_content_type": "music", "announce": True})
            data = {"entity_id": engine, "media_player_entity_id": speakers, "message": message}
            if language:
                data["language"] = language
            await self._call("tts", "speak", data)
        finally:
            if previous:
                await self._restore(previous, message)

    async def _restore(self, previous: dict[str, float], message: str) -> None:
        await asyncio.sleep(SPEECH_LEAD_SECONDS + len(message) * SPEECH_SECONDS_PER_CHARACTER)
        for _ in range(MAX_PLAYBACK_WAIT):
            if not any((state := self._hass.states.get(speaker)) and state.state == "playing" for speaker in previous):
                break
            await asyncio.sleep(1)
        for speaker, level in previous.items():
            await self._call("media_player", "volume_set", {"entity_id": speaker, "volume_level": level})

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        try:
            await self._hass.services.async_call(domain, service, data, blocking=True)
        except Exception as error:  # noqa: BLE001 - one speaker being away must not stop the rest
            _LOGGER.warning("Simson announcement step %s.%s failed: %s", domain, service, error)
