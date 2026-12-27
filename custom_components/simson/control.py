"""Act on a call as it happens, and find the phones of a person."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .api import SimsonConflict, SimsonError
from .calling import explain
from .const import CONF_DEVICE_LINES, CONF_DOOR_PHONES
from .coordinator import SimsonCoordinator
from .model import Extension

# The server already waits about three seconds; this covers a busy voice service.
STATUS_CHECKS = 4
STATUS_WAIT = 1.0
VOICES = ("slt", "kal", "awb", "rms")
MAX_MESSAGE = 300

REASONS = {
    "not_ringing": "{phone} is not ringing.",
    "not_connected": "{phone} has no connected call.",
    "nothing_to_end": "There is nothing to end on {phone}.",
    "not_movable": "That call cannot be moved. Only a caller who is still waiting can be sent to another phone.",
    "do_not_disturb": "{phone} is set to do not disturb.",
    "offline": "{phone} is not connected to Simson right now.",
    "remote_answer_off": "{phone} does not allow being answered from elsewhere.",
    "expired": "The voice service did not get to this in time. Try again.",
    "failed": "The voice service could not do that.",
}


class CommandRefused(ServiceValidationError):
    """A command the voice service understood and could not carry out."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class PhoneControl:
    """Answer, decline, move, speak and release, and resolve who is meant."""

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        self._coordinator = coordinator

    @property
    def _hass(self):
        return self._coordinator.hass

    @property
    def _options(self):
        return self._coordinator.config_entry.options

    # ---- who is meant ---------------------------------------------------------

    def find_phone(self, wanted: Any, *, gateways: bool = False) -> Extension | None:
        """A phone by extension, name or id."""
        text = str(wanted).strip().casefold()
        phones = [item for item in self._coordinator.data.extensions.values() if gateways or not item.gateway]
        for match in (lambda item: item.extension == text or item.id == text, lambda item: item.name.casefold() == text):
            found = [item for item in phones if match(item)]
            if len(found) == 1:
                return found[0]
            if found:
                raise ServiceValidationError(f"More than one phone is called {wanted}. Use its extension number.")
        return None

    def phone(self, wanted: Any, *, gateways: bool = False) -> Extension:
        found = self.find_phone(wanted, gateways=gateways)
        if found is None:
            raise ServiceValidationError(f"There is no phone called {wanted}.")
        return found

    def person_name(self, user_id: str) -> str:
        """The Home Assistant name of a user, else the name their device was saved with."""
        for state in self._hass.states.async_all("person"):
            if state.attributes.get("user_id") == user_id:
                return state.name
        for line in self._options.get(CONF_DEVICE_LINES, {}).values():
            if line.get("user_id") == user_id and line.get("name"):
                return str(line["name"]).split(", ")[0]
        return "Home Assistant user"

    def user_id(self, wanted: Any) -> str | None:
        """A person entity, a user id or a person's name."""
        text = str(wanted).strip()
        if text.startswith("person."):
            state = self._hass.states.get(text)
            return state.attributes.get("user_id") if state else None
        known = set(self.people())
        if text in known:
            return text
        named = {state.attributes.get("user_id") for state in self._hass.states.async_all("person") if state.name.casefold() == text.casefold()}
        named |= {user for user in known if self.person_name(user).casefold() == text.casefold()}
        named.discard(None)
        return next(iter(named)) if len(named) == 1 else None

    def _assignments(self):
        yield from self._options.get(CONF_DEVICE_LINES, {}).values()
        for endpoint, route in self._options.get("routes", {}).items():
            yield {**route, "endpoint_id": endpoint}

    def people(self) -> list[str]:
        """Users who have at least one phone."""
        extensions = self._coordinator.data.extensions
        return list(dict.fromkeys(item["user_id"] for item in self._assignments() if item.get("user_id") and item.get("endpoint_id") in extensions))

    def phones_of(self, user_id: str) -> list[Extension]:
        """A person's phones, connected ones first."""
        extensions = self._coordinator.data.extensions
        found = {item["endpoint_id"]: extensions[item["endpoint_id"]] for item in self._assignments()
                 if item.get("user_id") == user_id and item.get("endpoint_id") in extensions}
        usable = [item for item in found.values() if item.enabled and not item.gateway]
        return sorted(usable, key=lambda item: (item.online is False, item.extension))

    def phone_or_person(self, wanted: Any) -> Extension:
        found = self.find_phone(wanted)
        if found is not None:
            return found
        user = self.user_id(wanted)
        if user is None:
            raise ServiceValidationError(f"There is no phone or person called {wanted}.")
        return self.persons_phone(user)

    def persons_phone(self, user_id: str) -> Extension:
        phones = self.phones_of(user_id)
        if not phones:
            raise ServiceValidationError(f"{self.person_name(user_id)} has no Simson phone yet. Open the Simson card once on their phone or tablet.")
        return phones[0]

    def ringing_phone(self, wanted: Any | None, *, one_call_is_enough: bool = False) -> Extension:
        """The phone to act on. Without a name there has to be only one choice."""
        if wanted:
            return self.phone(wanted)
        ringing = [item for item in self._coordinator.ringing_now() if item.state == "ringing"]
        if not ringing:
            raise ServiceValidationError("Nothing is ringing.")
        calls, extensions = {item.call_id for item in ringing}, sorted({item.extension for item in ringing})
        if len(extensions) > 1 and not (one_call_is_enough and len(calls) == 1):
            raise ServiceValidationError(f"Phones {', '.join(extensions)} are ringing. Say which phone.")
        return self.phone(extensions[0])

    # ---- door phones ------------------------------------------------------------

    @property
    def door_phones(self) -> dict[str, dict[str, str]]:
        return self._options.get(CONF_DOOR_PHONES, {})

    def door_phone(self, wanted: Any | None) -> tuple[Extension, dict[str, str]]:
        configured = {key: value for key, value in self.door_phones.items() if key in self._coordinator.data.extensions}
        if wanted:
            phone = self.phone(wanted)
            if phone.id not in configured:
                raise ServiceValidationError(f"{phone.extension} {phone.name} is not set up as a door phone.")
            return phone, configured[phone.id]
        if not configured:
            raise ServiceValidationError("No door phone is set up yet. Use the “Set up a door phone” action first.")
        phones = [self._coordinator.data.extensions[key] for key in configured]
        if len(phones) > 1:
            busy = [item for item in phones if self._coordinator.phone_state(item.extension) == "in_call"]
            if len(busy) != 1:
                raise ServiceValidationError("Say which door phone.")
            phones = busy
        return phones[0], configured[phones[0].id]

    # ---- acting -----------------------------------------------------------------

    async def run(self, phone: Extension, action: str, **fields: Any) -> None:
        """Carry out one command and say in plain words when it could not be done."""
        coordinator = self._coordinator
        request = {"action": action, **{key: value for key, value in fields.items() if value is not None}}
        try:
            status = await coordinator.api.phone_command(coordinator.tenant_id, coordinator.site_id, phone.id, request)
            for _ in range(STATUS_CHECKS):
                if status.get("state") != "pending":
                    break
                await asyncio.sleep(STATUS_WAIT)
                status = await coordinator.api.phone_command_status(coordinator.tenant_id, coordinator.site_id, status["id"])
        except SimsonConflict as error:
            raise HomeAssistantError("Too many commands at once. Try again in a moment.") from error
        except SimsonError as error:
            raise explain(error) from error
        if status.get("state") == "done":
            return
        reason = status.get("reason") or ("expired" if status.get("state") == "pending" else "failed")
        raise CommandRefused(reason, REASONS.get(reason, REASONS["failed"]).format(phone=f"{phone.extension} {phone.name}"))

    async def say(self, phone: Extension, message: str, *, voice: str = VOICES[0], auto_answer: bool = True) -> None:
        text = message.strip()
        if not text or len(text) > MAX_MESSAGE:
            raise ServiceValidationError(f"A spoken message needs 1 to {MAX_MESSAGE} characters.")
        await self.run(phone, "say", message=text, voice=voice, auto_answer=auto_answer)

    async def release(self, phone: Extension) -> bool:
        """End everything on a phone or line. False when there was nothing."""
        try:
            await self.run(phone, "release")
        except CommandRefused as error:
            if error.reason != "nothing_to_end":
                raise
            return False
        return True

    async def release_all(self) -> dict[str, list[str]]:
        """Release every phone and line of the location, a few at a time."""
        phones = [item for item in self._coordinator.data.extensions.values() if item.enabled]
        gate = asyncio.Semaphore(4)

        async def one(phone: Extension) -> bool:
            async with gate:
                return await self.release(phone)

        results = await asyncio.gather(*(one(phone) for phone in phones), return_exceptions=True)
        outcome: dict[str, list[str]] = {"released": [], "failed": []}
        for phone, result in zip(phones, results):
            if isinstance(result, BaseException):
                outcome["failed"].append(phone.extension)
            elif result:
                outcome["released"].append(phone.extension)
        return outcome
