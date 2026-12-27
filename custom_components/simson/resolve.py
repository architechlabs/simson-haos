"""Turn what a user typed into the identifiers the API needs (no Home Assistant imports)."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from .model import Automation, Extension, Workspace

EXTENSION = re.compile(r"^[1-9][0-9]{1,7}$")


class ResolveError(Exception):
    """The request cannot be carried out; the message is safe to show the user."""


def find_extension(workspace: Workspace, number: str) -> Extension:
    value = str(number).strip()
    if not EXTENSION.fullmatch(value):
        raise ResolveError(f"“{number}” is not a valid extension number.")
    for extension in workspace.extensions.values():
        if extension.extension == value:
            return extension
    raise ResolveError(f"There is no extension {value} at this location.")


def plan_call(workspace: Workspace, from_extension: str, to_extension: str) -> tuple[str, str, str]:
    """Return (media node id, source endpoint id, target endpoint id) for a phone-to-phone call."""
    source, target = find_extension(workspace, from_extension), find_extension(workspace, to_extension)
    if source.id == target.id:
        raise ResolveError("A phone cannot call itself.")
    for ext in (source, target):
        if not ext.enabled:
            raise ResolveError(f"Extension {ext.extension} is turned off.")
        if workspace.nodes and not ext.node_id:
            raise ResolveError(f"Assign extension {ext.extension} to a phone group in Simson first.")
        if ext.gateway:
            raise ResolveError(f"Extension {ext.extension} is a carrier gateway. Use a browser SIP card for an authorized carrier route.")
    if not workspace.media_node_id:
        raise ResolveError("This location has no active voice service yet.")
    return workspace.media_node_id, source.id, target.id


def default_caller(workspace: Workspace, preferred: str | None = None, *, exclude_id: str | None = None) -> str:
    """The phone calls come from when a script does not say: the chosen one, else the first usable."""
    usable = sorted(
        (ext for ext in workspace.extensions.values()
         if ext.enabled and not ext.gateway and ext.id != exclude_id and (not workspace.nodes or ext.node_id)),
        key=lambda ext: (ext.online is not True, len(ext.extension), ext.extension),
    )
    if preferred and any(ext.extension == str(preferred) for ext in usable):
        return str(preferred)
    if not usable:
        if exclude_id:
            raise ResolveError("This button needs another enabled phone at the same location to ring first.")
        raise ResolveError("There is no enabled phone to call from. Enable a phone in Simson first.")
    return usable[0].extension


@dataclass(frozen=True)
class CallPlan:
    """What the API needs to place one call."""

    node_id: str
    source_id: str
    target_id: str
    source_extension: str
    route_id: str | None = None  # set for an outside number
    number: str | None = None


def outside_number(value: str) -> str:
    """Normalize what people type, such as "+91 98765-43210" or "0091…"."""
    digits = re.sub(r"[\s().\-]", "", str(value))
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if not re.fullmatch(r"\+[1-9][0-9]{5,14}", digits):
        raise ResolveError(f"Write “{value}” with its country code, such as +91 98765 43210.")
    return digits


def find_line(workspace: Workspace, wanted: str) -> dict[str, Any]:
    """Find an outgoing line by its id, name, dial code or own number."""
    text = str(wanted).strip().casefold()
    for key in ("id", "prefix", "number", "name"):
        matches = [line for line in workspace.outbound_routes if str(line[key] or "").casefold() == text]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise ResolveError(f"More than one outgoing line is named “{wanted}”. Use its dial code.")
    raise ResolveError(f"There is no outgoing line “{wanted}” at this location.")


def plan_any_call(workspace: Workspace, target: str, *, caller: str | None = None, preferred: str | None = None, line: str | None = None) -> CallPlan:
    """Plan a call to a phone or to an outside number.

    caller is a demand; preferred is the default phone, which gives way to
    another phone when the chosen line does not allow it.
    """
    wanted = str(target or "").strip()
    if not wanted:
        raise ResolveError("Enter an extension or a phone number to call.")
    if any(ext.extension == wanted for ext in workspace.extensions.values()):
        source = str(caller or default_caller(workspace, preferred, exclude_id=find_extension(workspace, wanted).id))
        node, source_id, target_id = plan_call(workspace, source, wanted)
        return CallPlan(node, source_id, target_id, source)
    if EXTENSION.fullmatch(wanted) and len(wanted) <= 5:
        raise ResolveError(f"There is no extension {wanted} at this location.")
    number = outside_number(wanted)
    if not workspace.media_node_id:
        raise ResolveError("This location has no active voice service yet.")
    source = find_extension(workspace, caller).extension if caller else default_caller(workspace, preferred)
    if line:
        chosen = find_line(workspace, line)
    else:
        usable = [item for item in workspace.outbound_routes if item["gateway_id"]]
        usable.sort(key=lambda item: (source not in item["extensions"], item["online"] is False))
        if not usable:
            raise ResolveError("No outgoing line at this location can call outside numbers. Add one in Simson first.")
        chosen = usable[0]
    if not chosen["gateway_id"]:
        raise ResolveError(f"“{chosen['name']}” is dialed from a phone: dial {chosen['prefix']}{number}.")
    if source not in chosen["extensions"]:
        if caller:
            raise ResolveError(f"Extension {source} is not allowed on “{chosen['name']}”. Allow it on that line in Simson, or call from {', '.join(chosen['extensions'][:3])}.")
        phones = {ext.extension: ext for ext in workspace.extensions.values()}
        source = min(chosen["extensions"], key=lambda item: phones[item].online is not True)
    return CallPlan(workspace.media_node_id, find_extension(workspace, source).id, chosen["gateway_id"], source, chosen["id"], number)


def find_automation(workspace: Workspace, wanted: str) -> Automation:
    """Find a call preset by its id or its name (case-insensitive)."""
    text = str(wanted).strip()
    if text in workspace.automations:
        return workspace.automations[text]
    matches = [item for item in workspace.automations.values() if item.name.casefold() == text.casefold()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ResolveError(f"More than one call preset is named “{text}”. Use its id.")
    raise ResolveError(f"There is no call preset “{text}” at this location.")


def runnable(automation: Automation) -> Automation:
    if not automation.enabled:
        raise ResolveError(f"The call preset “{automation.name}” is turned off.")
    return automation
