"""Place and end calls for the services, buttons and settings of one location."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from . import answering
from .api import SimsonCallBridgeUnavailable, SimsonConflict, SimsonError, SimsonNotFound, SimsonPermissionError, SimsonPlanError
from .const import CONF_CALL_DELAY, CONF_CALL_TARGET, CONF_CALL_TIME_LIMIT, CONF_DND_RESTORE, CONF_OUTGOING_LINE, CONF_RING_TIME, DEFAULT_RING_TIME
from .coordinator import LIVE_PHASES, SimsonCoordinator
from .resolve import ResolveError, plan_any_call


def explain(error: Exception) -> HomeAssistantError:
    """Turn a failure into words that say what to do."""
    if isinstance(error, (ResolveError, SimsonCallBridgeUnavailable)):
        return ServiceValidationError(str(error))
    if isinstance(error, SimsonPlanError):
        return ServiceValidationError("This feature is not included in the workspace plan.")
    if isinstance(error, SimsonPermissionError):
        return ServiceValidationError("This Simson account is not allowed to do that. Reconnect with the needed permissions, or ask a workspace admin.")
    if isinstance(error, SimsonNotFound):
        return ServiceValidationError("That record no longer exists in Simson.")
    if isinstance(error, SimsonConflict):
        return HomeAssistantError("Simson changed this record at the same time. Try again.")
    return HomeAssistantError(f"Simson did not complete the request: {error}")


class Calls:
    """Calls that Home Assistant starts between phones and outside numbers."""

    def __init__(self, coordinator: SimsonCoordinator) -> None:
        self._coordinator = coordinator
        self._waiting: set[asyncio.Task[Any]] = set()

    def setting(self, key: str, default: Any = None) -> Any:
        return self._coordinator.config_entry.options.get(key, default)

    def save(self, **changes: Any) -> None:
        entry = self._coordinator.config_entry
        self._coordinator.hass.config_entries.async_update_entry(entry, options={**entry.options, **changes})

    @property
    def target(self) -> str:
        return self.setting(CONF_CALL_TARGET, "")

    async def place(self, target: str, *, caller: str | None = None, line: str | None = None, video: bool = False,
                    timeout: int | None = None, delay: int | None = None, source_auto: bool = False, target_auto: bool = False,
                    max_duration: int | None = None) -> dict[str, Any]:
        """Call an extension or an outside number, now or after a delay."""
        wait = int(self.setting(CONF_CALL_DELAY, 0) if delay is None else delay)
        ring = int(timeout or self.setting(CONF_RING_TIME, DEFAULT_RING_TIME))
        line = line or self.setting(CONF_OUTGOING_LINE) or None
        max_duration = max_duration or int(self.setting(CONF_CALL_TIME_LIMIT, 0)) * 60 or None
        plan = self._plan(target, caller, line)  # Say what is wrong now, not after the delay.
        call = (target, caller, line, video, ring, source_auto, target_auto, max_duration)
        if not wait:
            return await self._start(*call)
        self._background(self._later(wait, *call), "Simson delayed call")
        return {"call_id": None, "state": "waiting", "starts_in": wait, "from_extension": plan.source_extension}

    def _background(self, work: Any, name: str) -> None:
        task = self._coordinator.config_entry.async_create_background_task(self._coordinator.hass, work, name)
        self._waiting.add(task)
        task.add_done_callback(self._waiting.discard)

    def _plan(self, target: str, caller: str | None, line: str | None):
        try:
            return plan_any_call(self._coordinator.data, target, caller=caller, preferred=self._coordinator.default_extension, line=line)
        except ResolveError as error:
            raise explain(error) from error

    async def _later(self, wait: int, *call: Any) -> None:
        await asyncio.sleep(wait)
        await self._start(*call)

    async def _start(self, target: str, caller: str | None, line: str | None, video: bool, ring: int,
                     source_auto: bool = False, target_auto: bool = False, max_duration: int | None = None) -> dict[str, Any]:
        coordinator = self._coordinator
        plan = self._plan(target, caller, line)
        try:
            started = await coordinator.api.start_call(coordinator.tenant_id, coordinator.site_id, plan.node_id, plan.source_id, plan.target_id,
                                                       timeout=ring, video=video and not plan.number, route=plan.route_id, number=plan.number,
                                                       source_auto=source_auto, target_auto=target_auto and not plan.number)
        except SimsonError as error:
            raise explain(error) from error
        await coordinator.async_request_refresh()
        call_id = started.get("id") or started.get("call_id")
        if max_duration and call_id:
            self._background(self._end_after(max_duration, call_id), "Simson call time limit")
        return {"call_id": call_id, "state": started.get("state"), "from_extension": plan.source_extension}

    async def _end_after(self, seconds: int, call_id: str) -> None:
        """A safety limit, so a call started by an automation cannot stay up unnoticed."""
        await asyncio.sleep(seconds)
        coordinator = self._coordinator
        await coordinator.async_refresh()
        call = coordinator.data.calls.get(call_id)
        if call and call.phase in LIVE_PHASES:
            await self._hang_up([call])

    async def _hang_up(self, live: list) -> None:
        coordinator = self._coordinator
        results = await asyncio.gather(*(coordinator.api.hang_up(coordinator.tenant_id, coordinator.site_id, call.id, call.revision) for call in live), return_exceptions=True)
        await coordinator.async_request_refresh()
        failed = [result for result in results if isinstance(result, BaseException) and not isinstance(result, (SimsonNotFound, SimsonConflict))]
        if failed:
            raise explain(failed[0]) from failed[0]

    async def end_all(self) -> int:
        """End every live call and forget the ones that still wait. Returns how many ended."""
        waiting = [task for task in self._waiting if task.cancel()]
        live = [call for call in self._coordinator.data.calls.values() if call.phase in LIVE_PHASES]
        await self._hang_up(live)
        return len(live) + len(waiting)

    async def release_phone(self, extension: str) -> int:
        """End the calls one phone takes part in. Returns how many ended."""
        coordinator = self._coordinator
        await coordinator.async_refresh()
        theirs = {call_id for call_id, call in coordinator.live_calls.items() if call.role(extension)}
        theirs.update(phone.call_id for phone in coordinator.ringing.values() if phone.extension == extension)
        live = [call for call_id, call in coordinator.data.calls.items() if call_id in theirs and call.phase in LIVE_PHASES]
        await self._hang_up(live)
        return len(live)

    # ---- answering rules ----------------------------------------------------

    async def change_answering(self, endpoint_id: str, change: Callable[[answering.Rules], answering.Rules]) -> None:
        """Apply one change to a phone's rules, on top of whatever the portal saved meanwhile."""
        coordinator = self._coordinator
        for _ in range(2):
            phone = coordinator.data.extensions.get(endpoint_id)
            if phone is None or phone.gateway:
                raise ServiceValidationError("That phone no longer exists in Simson.")
            rules = change(phone.answering)
            if rules == phone.answering:
                return
            try:
                await coordinator.api.set_answering(coordinator.tenant_id, coordinator.site_id, endpoint_id, rules, phone.revision)
            except SimsonConflict:
                await coordinator.async_refresh()
                continue
            except SimsonError as error:
                raise explain(error) from error
            await coordinator.async_refresh()
            return
        raise HomeAssistantError("Simson changed this phone at the same time. Try again.")

    async def set_do_not_disturb(self, endpoint_id: str, on: bool) -> None:
        phone = self._coordinator.data.extensions.get(endpoint_id)
        saved = dict(self.setting(CONF_DND_RESTORE, {}))
        if on and phone and not answering.do_not_disturb(phone.answering):
            saved[endpoint_id] = (phone.answering or {}).get("ring_from")
            self.save(**{CONF_DND_RESTORE: saved})
        restore = None if on else saved.get(endpoint_id)
        await self.change_answering(endpoint_id, lambda rules: answering.with_dnd(rules, on, restore))
