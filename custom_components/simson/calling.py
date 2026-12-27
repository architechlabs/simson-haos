"""Place and end calls for the services, buttons and settings of one location."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .api import SimsonCallBridgeUnavailable, SimsonConflict, SimsonError, SimsonNotFound, SimsonPermissionError, SimsonPlanError
from .const import CONF_CALL_DELAY, CONF_CALL_TARGET, CONF_OUTGOING_LINE, CONF_RING_TIME, DEFAULT_RING_TIME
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
                    timeout: int | None = None, delay: int | None = None) -> dict[str, Any]:
        """Call an extension or an outside number, now or after a delay."""
        wait = int(self.setting(CONF_CALL_DELAY, 0) if delay is None else delay)
        ring = int(timeout or self.setting(CONF_RING_TIME, DEFAULT_RING_TIME))
        line = line or self.setting(CONF_OUTGOING_LINE) or None
        plan = self._plan(target, caller, line)  # Say what is wrong now, not after the delay.
        if not wait:
            return await self._start(target, caller, line, video, ring)
        task = self._coordinator.config_entry.async_create_background_task(
            self._coordinator.hass, self._later(wait, target, caller, line, video, ring), "Simson delayed call")
        self._waiting.add(task)
        task.add_done_callback(self._waiting.discard)
        return {"call_id": None, "state": "waiting", "starts_in": wait, "from_extension": plan.source_extension}

    def _plan(self, target: str, caller: str | None, line: str | None):
        try:
            return plan_any_call(self._coordinator.data, target, caller=caller, preferred=self._coordinator.default_extension, line=line)
        except ResolveError as error:
            raise explain(error) from error

    async def _later(self, wait: int, *call: Any) -> None:
        await asyncio.sleep(wait)
        await self._start(*call)

    async def _start(self, target: str, caller: str | None, line: str | None, video: bool, ring: int) -> dict[str, Any]:
        coordinator = self._coordinator
        plan = self._plan(target, caller, line)
        try:
            started = await coordinator.api.start_call(coordinator.tenant_id, coordinator.site_id, plan.node_id, plan.source_id, plan.target_id,
                                                       timeout=ring, video=video and not plan.number, route=plan.route_id, number=plan.number)
        except SimsonError as error:
            raise explain(error) from error
        await coordinator.async_request_refresh()
        return {"call_id": started.get("id") or started.get("call_id"), "state": started.get("state"), "from_extension": plan.source_extension}

    async def end_all(self) -> int:
        """End every live call and forget the ones that still wait. Returns how many ended."""
        waiting = [task for task in self._waiting if task.cancel()]
        coordinator = self._coordinator
        live = [call for call in coordinator.data.calls.values() if call.phase in LIVE_PHASES]
        results = await asyncio.gather(*(coordinator.api.hang_up(coordinator.tenant_id, coordinator.site_id, call.id, call.revision) for call in live), return_exceptions=True)
        await coordinator.async_request_refresh()
        failed = [result for result in results if isinstance(result, BaseException) and not isinstance(result, (SimsonNotFound, SimsonConflict))]
        if failed:
            raise explain(failed[0]) from failed[0]
        return len(live) + len(waiting)
