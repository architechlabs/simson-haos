"""One phone's answering rules, changed one setting at a time (no Home Assistant imports).

The shape is Simson's: {"ring_from": callers, "auto": {"from": callers,
"delay_seconds", "app_calls"}, "no_remote_auto"}. An absent part means the
normal behaviour, and no rules at all is None.
"""

from __future__ import annotations

from typing import Any

Rules = dict[str, Any] | None

MODES = ("off", "everyone", "outside", "custom")
_PRESETS = {"everyone": {"anyone": True}, "outside": {"outside_lines": True}}


def _people(callers: Any) -> dict[str, Any]:
    return {key: value for key, value in (callers or {}).items() if value}


def tidy(rules: dict[str, Any]) -> Rules:
    """Drop parts that say nothing."""
    result = {key: value for key, value in rules.items() if value not in (None, False)}
    if result.get("ring_from", {}).get("anyone"):
        del result["ring_from"]
    auto = result.get("auto")
    if auto and not _people(auto.get("from")) and not auto.get("app_calls"):
        del result["auto"]
    return result or None


def _auto(rules: Rules) -> dict[str, Any]:
    auto = (rules or {}).get("auto") or {}
    return {"from": _people(auto.get("from")), "delay_seconds": int(auto.get("delay_seconds") or 0), "app_calls": bool(auto.get("app_calls"))}


def mode(rules: Rules) -> str:
    """Who this phone answers by itself."""
    people = _auto(rules)["from"]
    if not people:
        return "off"
    return next((name for name, preset in _PRESETS.items() if people == preset), "custom")


def with_mode(rules: Rules, choice: str) -> Rules:
    if choice == "custom":
        return rules
    return tidy({**(rules or {}), "auto": {**_auto(rules), "from": dict(_PRESETS.get(choice, {}))}})


def app_calls(rules: Rules) -> bool:
    return _auto(rules)["app_calls"]


def with_app_calls(rules: Rules, on: bool) -> Rules:
    return tidy({**(rules or {}), "auto": {**_auto(rules), "app_calls": on}})


def delay(rules: Rules) -> int:
    return _auto(rules)["delay_seconds"]


def with_delay(rules: Rules, seconds: int) -> Rules:
    return tidy({**(rules or {}), "auto": {**_auto(rules), "delay_seconds": int(seconds)}})


def do_not_disturb(rules: Rules) -> bool:
    callers = (rules or {}).get("ring_from")
    return callers is not None and not _people(callers)


def with_dnd(rules: Rules, on: bool, restore: dict[str, Any] | None = None) -> Rules:
    """restore is the allow list the phone had before do not disturb."""
    return tidy({**(rules or {}), "ring_from": {} if on else (restore if _people(restore) else None)})


def remote_allowed(rules: Rules) -> bool:
    return not (rules or {}).get("no_remote_auto")


def with_remote(rules: Rules, allowed: bool) -> Rules:
    return tidy({**(rules or {}), "no_remote_auto": not allowed})


def callers(items: list[str], phones: dict[str, str], lines: dict[str, str]) -> dict[str, Any]:
    """Turn words into Simson's caller set.

    items are "anyone", "outside", "nobody", phone extensions or line names.
    phones maps extension to id; lines maps a folded line name or id to id.
    """
    words = [str(item).strip() for item in items if str(item).strip()]
    folded = {word.casefold() for word in words}
    if "anyone" in folded:
        return {"anyone": True}
    endpoint_ids, route_ids = [], []
    for word in words:
        if word.casefold() in ("outside", "nobody"):
            continue
        if word in phones:
            endpoint_ids.append(phones[word])
        elif word.casefold() in lines:
            route_ids.append(lines[word.casefold()])
        else:
            raise ValueError(f"There is no phone or line called {word}.")
    outside = "outside" in folded
    return _people({"outside_lines": outside, "endpoint_ids": list(dict.fromkeys(endpoint_ids)),
                    "route_ids": [] if outside else list(dict.fromkeys(route_ids))})
