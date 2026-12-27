"""When to announce a call and what to say (no Home Assistant imports)."""

from __future__ import annotations

import re
import time as clock
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import time
from typing import Any

from .model import RingEvent

EVENTS = ("ringing", "answered", "auto_answered", "missed", "ended")
DEFAULT_MESSAGE = "{{ caller }} is calling {{ phone }}"
CONTACT_DIGITS = 10  # numbers are compared by their last digits, so +91 98... matches 098...
MIN_REPEAT, MAX_REPEAT, MAX_REPEATS = 3, 120, 10
_FORGET_AFTER = 4 * 3600


def parse_contacts(text: str | None) -> dict[str, str]:
    """Lines of "number = name" typed by the user. Unreadable lines are skipped."""
    contacts: dict[str, str] = {}
    for line in (text or "").splitlines():
        number, _, name = line.partition("=")
        digits = re.sub(r"\D", "", number)[-CONTACT_DIGITS:]
        if digits and name.strip():
            contacts[digits] = name.strip()
    return contacts


def words(ring: RingEvent, lines: Mapping[str, Mapping[str, Any]], contacts: Mapping[str, str], phones: list[str]) -> dict[str, Any]:
    """Everything a message template may use."""
    number = ring.number
    digits = re.sub(r"\D", "", number)[-CONTACT_DIGITS:]
    spoken = " ".join(number)
    line = lines.get(ring.line_id or "") or {}
    caller = contacts.get(digits) if digits else None
    if ring.source is not None:
        caller = caller or ring.source.name
    return {
        "caller": caller or ring.name or spoken or "Someone",
        "caller_name": ring.name or (ring.source.name if ring.source else ""),
        "caller_number": number or (ring.source.extension if ring.source else ""),
        "caller_number_spoken": spoken,
        "caller_type": ring.caller_kind,
        "phone": ring.phone.name,
        "phone_extension": ring.phone.extension,
        "phones": " and ".join([", ".join(phones[:-1]), phones[-1]] if len(phones) > 1 else phones),
        "line": line.get("name") or "",
        "line_number": line.get("number") or "",
        "auto_answer": ring.auto_answer,
    }


def _clock(value: Any) -> time | None:
    try:
        return time.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _number(value: Any, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(int(value), high))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Rule:
    """One announcement the user set up."""

    id: str
    name: str
    events: frozenset[str]
    phones: frozenset[str]  # empty means any phone
    callers: tuple[str, ...]  # empty means anyone
    speakers: tuple[str, ...]
    tts_engine: str | None
    language: str | None
    message: str
    condition: str
    chime: str
    volume: int | None  # percent, or None to leave the speaker as it is
    repeat_every: int  # seconds while still ringing, 0 to say it once
    repeat_times: int
    quiet_start: time | None
    quiet_end: time | None
    enabled: bool

    @classmethod
    def from_data(cls, identifier: str, data: Mapping[str, Any]) -> Rule:
        volume = data.get("volume")
        every = _number(data.get("repeat_every"), 0, MAX_REPEAT, 0)
        return cls(
            id=identifier,
            name=str(data.get("name") or "Announcement"),
            events=frozenset(data.get("events") or ["ringing"]) & frozenset(EVENTS),
            phones=frozenset(data.get("phones") or []),
            callers=tuple(data.get("callers") or []),
            speakers=tuple(data.get("speakers") or []),
            tts_engine=data.get("tts_engine") or None,
            language=data.get("language") or None,
            message=str(data.get("message") or DEFAULT_MESSAGE),
            condition=str(data.get("condition") or ""),
            chime=str(data.get("chime") or ""),
            volume=None if volume in (None, "") else _number(volume, 0, 100, 50),
            repeat_every=max(every, MIN_REPEAT) if every else 0,
            repeat_times=_number(data.get("repeat_times"), 1, MAX_REPEATS, 1),
            quiet_start=_clock(data.get("quiet_start")),
            quiet_end=_clock(data.get("quiet_end")),
            enabled=data.get("enabled", True) is not False,
        )

    def matches(self, event: str, ring: RingEvent, phone_ids: set[str]) -> bool:
        if not self.enabled or event not in self.events or (self.phones and not self.phones & phone_ids):
            return False
        if not self.callers:
            return True
        kinds = {"phone": "phones", "line": "outside", "app": "app"}
        wanted = {kinds.get(ring.caller_kind, "")}
        if ring.line_id:
            wanted.add(f"line:{ring.line_id}")
        if ring.source:
            wanted.add(f"phone:{ring.source.id}")
        return bool(wanted & set(self.callers))

    def quiet_at(self, now: time) -> bool:
        start, end = self.quiet_start, self.quiet_end
        if start is None or end is None or start == end:
            return False
        return start <= now < end if start < end else now >= start or now < end


@dataclass(frozen=True)
class Notice:
    """A moment in a call worth telling the user about."""

    event: str
    ring: RingEvent


@dataclass
class _Call:
    first: RingEvent
    legs: dict[str, str] = field(default_factory=dict)  # leg -> ringing | active | done
    phones: dict[str, str] = field(default_factory=dict)  # phone id -> name, in the order rung
    seen: set[tuple[str, str]] = field(default_factory=set)
    answered: bool = False
    started: float = field(default_factory=clock.monotonic)


class CallBook:
    """Turns per-phone ring events into what happened to the call as a whole.

    A group ring has one leg per phone, and a hunt group starts the next phone
    after the previous one stops, so "missed" is only known once nothing rings.
    """

    def __init__(self) -> None:
        self._calls: dict[str, _Call] = {}

    def add(self, ring: RingEvent) -> list[Notice]:
        for call_id, old in list(self._calls.items()):
            if clock.monotonic() - old.started > _FORGET_AFTER:
                del self._calls[call_id]
        call = self._calls.setdefault(ring.call_id, _Call(ring))
        if (ring.leg_id, ring.kind) in call.seen:
            return []
        call.seen.add((ring.leg_id, ring.kind))
        call.phones.setdefault(ring.phone.id, ring.phone.name)
        if ring.kind == "ringing":
            call.legs.setdefault(ring.leg_id, "ringing")
            return [Notice("ringing", ring)]
        if ring.kind == "answered":
            call.legs[ring.leg_id] = "active"
            call.answered = True
            return [Notice("answered", ring), *([Notice("auto_answered", ring)] if ring.auto_answer else [])]
        call.legs[ring.leg_id] = "done"
        return []

    def ringing(self, call_id: str) -> bool:
        call = self._calls.get(call_id)
        return bool(call) and not call.answered and "ringing" in call.legs.values()

    def idle(self, call_id: str) -> bool:
        call = self._calls.get(call_id)
        return bool(call) and set(call.legs.values()) <= {"done"}

    def phones(self, call_id: str) -> list[str]:
        call = self._calls.get(call_id)
        return list(call.phones.values()) if call else []

    def phone_ids(self, call_id: str) -> set[str]:
        call = self._calls.get(call_id)
        return set(call.phones) if call else set()

    def finish(self, call_id: str) -> Notice | None:
        """Close a call that has stopped everywhere: ended when someone answered, else missed."""
        if not self.idle(call_id):
            return None
        call = self._calls.pop(call_id)
        return Notice("ended" if call.answered else "missed", call.first)
