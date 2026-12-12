"""Room configuration and short-lived signaling. Media stays on the peers."""
import asyncio
import re
from time import monotonic
from uuid import UUID, uuid5

from .people import mapped_extension

PHASES = ("ringing", "answered", "ended", "missed")
FIELDS = {"camera", "microphone", "speaker", "phone", "display", "viewer",
          "dashboard", "view", "actions", "revision", "layout"}
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")


def validate(site, endpoint, draft, users, routes=()):
    if isinstance(draft, dict) and "output_phone" in draft:
        output = draft["output_phone"]
        draft = {k:v for k,v in draft.items() if k != "output_phone"}
    else:
        output = ""
    if not isinstance(output, str) or len(output) > 128:
        raise ValueError
    if not isinstance(draft, dict) or set(draft) != FIELDS:
        raise ValueError
    route = site.routes.get(endpoint)
    phones = (site.inventory or {}).get("phones", {})
    if not route or route["user_id"] not in users or endpoint not in phones or not mapped_extension(site, endpoint, route):
        raise ValueError
    if any(not isinstance(draft[k], str) or len(draft[k]) > 128 for k in FIELDS - {"actions", "layout", "revision"}):
        raise ValueError
    if draft["microphone"] not in ("browser", "camera", "sip") or draft["speaker"] not in ("browser", "display", "sip"):
        raise ValueError
    def check(entity, domains):
        domain, _, slug = entity.partition(".")
        if domain not in domains or not SLUG.fullmatch(slug) or not site.hass.states.get(entity):
            raise ValueError
    if draft["camera"]:
        check(draft["camera"], ("camera",))
        if not phones[endpoint].video:
            raise ValueError
    elif draft["microphone"] == "camera":
        raise ValueError
    if "sip" in (draft["speaker"], draft["microphone"]):
        other = phones.get(draft["phone"])
        if not other or other.gateway or not other.enabled or endpoint == other.id:
            raise ValueError
    if output and draft["speaker"] == draft["microphone"] == "sip":
        target = phones.get(output)
        if not target or target.gateway or not target.enabled or endpoint == target.id:
            raise ValueError
    else:
        output = ""
    if draft["display"]:
        check(draft["display"], ("media_player",))
        if draft["viewer"] not in users or not all(SLUG.fullmatch(draft[k]) for k in ("dashboard", "view")):
            raise ValueError
    elif draft["speaker"] == "display":
        raise ValueError
    if not isinstance(draft["actions"], dict) or set(draft["actions"]) - set(PHASES):
        raise ValueError
    for steps in draft["actions"].values():
        if not isinstance(steps, list) or len(steps) > 6:
            raise ValueError
        if steps and isinstance(steps[-1], str) and steps[-1].startswith("wait."):
            raise ValueError
        delay = 0
        for step in steps:
            if not isinstance(step, str) or len(step) > 128:
                raise ValueError
            if step.startswith("route."):
                if step[6:] not in routes:
                    raise ValueError
            elif step.startswith("wait."):
                if step[5:] not in ("1","2","3","5","10","15","20","30"):
                    raise ValueError
                delay += int(step[5:])
                if delay > 30:
                    raise ValueError
            elif step.startswith("rest_command."):
                command = step.partition(".")[2]
                if not SLUG.fullmatch(command) or not site.hass.services.has_service("rest_command", command):
                    raise ValueError
            else:
                check(step, ("script", "automation"))
        actions = [s for s in steps if not s.startswith("wait.")]
        if len(set(actions)) != len(actions):
            raise ValueError
    if not isinstance(draft["layout"], dict) or len(draft["layout"]) > 10:
        raise ValueError
    for node, point in draft["layout"].items():
        if not SLUG.fullmatch(node) or not isinstance(point, list) or len(point)!=2 or not all(type(n) is int and 0 <= n <= 2000 for n in point):
            raise ValueError
    return {**draft, "output_phone": output, "user_id": route["user_id"], "revision": draft["revision"]+1}


def current(site, endpoint):
    room = site.entry.options.get("rooms", {}).get(endpoint)
    route = site.routes.get(endpoint)
    if room and route and room["user_id"] == route["user_id"] and mapped_extension(site, endpoint, route):
        return room
    return None


async def execute(site, event, room):
    """Only admin-selected HA actions. Never accept arbitrary service names or URLs."""
    endpoint = event["endpoint_id"]
    for step in room["actions"].get(event["state"], []):
        if current(site, endpoint) != room:
            break
        latest = site.calls.get(event["call_id"])
        if not latest or latest[1] <= monotonic() or latest[0]["revision"] != event["revision"]:
            break
        domain = step.partition(".")[0]
        if domain == "wait":
            await asyncio.sleep(int(step[5:]))
            continue
        # One route per location per minute, across all phases and endpoints.
        # Limit re-entry if a destination itself has an incoming call rule.
        key = ("route", step) if domain == "route" else (endpoint, step, event["state"])
        last = site.room_actions.get(key)
        if last is not None and monotonic()-last < (60 if domain == "route" else 5):
            site.hass.bus.async_fire("simson_v2_room_error", {"site_id":site.site_id,"endpoint_id":endpoint,"reason":"cooldown"})
            continue
        site.room_actions[key] = monotonic()
        if len(site.room_actions)>512:
            site.room_actions.pop(next(iter(site.room_actions)))
        data = {"entity_id": step}
        service = "turn_on" if domain=="script" else "trigger"
        if domain == "route":
            domain, service = "simson_v2", "trigger_automation"
            identity = f'{endpoint}/{event["state"]}/{step}'
            data = {"site_id": site.site_id, "automation": step[6:],
                    "event_id": str(uuid5(UUID(event["call_id"]), identity)),
                    "occurred_at": event["occurred_at"]}
        elif domain=="rest_command":
            service=step.partition(".")[2]
            data={k:event[k] for k in ("call_id","site_id","extension","state","endpoint_id")}
        elif domain == "script":
            data["variables"] = {k: event[k] for k in ("call_id", "site_id", "extension", "state", "endpoint_id")}
        else:
            data["skip_condition"] = False
        try:
            async with asyncio.timeout(9 if domain == "simson_v2" else 4):
                await site.hass.services.async_call(domain, service, data, blocking=True)
        except Exception:
            site.hass.bus.async_fire("simson_v2_room_error", {"site_id": site.site_id, "endpoint_id": endpoint, "step": step})


def signal(site, endpoint, user, operation, generation, sdp, client):
    room = current(site, endpoint)
    if not room or not room["display"] or user != room["viewer" if operation in ("poll", "answer") else "user_id"]:
        raise ValueError
    if not re.fullmatch(r"[a-f0-9-]{36}", generation) or len(sdp) > 32768:
        raise ValueError
    now = monotonic()
    session = site.room_sessions.get(endpoint)
    if session and (session["expires"] <= now or session["revision"] != room["revision"]):
        site.room_sessions.pop(endpoint)
        session = None
    if operation == "poll":
        return {"offer":session["offer"], "generation":session["generation"]} if session and session.get("viewer",client) is client else {}
    if operation == "offer":
        if session or not sdp.startswith("v=0"):
            raise ValueError
        site.room_sessions[endpoint] = {"source":client,"revision":room["revision"],"generation":generation,"offer":sdp,"expires":now+25}
        site.hass.loop.call_later(26,site.clear_room,endpoint,generation)
        return {}
    if not session or generation != session["generation"]:
        raise ValueError
    if operation == "answer":
        if "viewer" in session or not sdp.startswith("v=0"):
            raise ValueError
        session.update(viewer=client,answer=sdp)
    elif session["source"] is not client:
        raise ValueError
    elif operation == "check":
        session["expires"] = now+15
        site.hass.loop.call_later(16,site.clear_room,endpoint,generation)
        return {"answer":session.get("answer")}
    elif operation == "stop":
        site.room_sessions.pop(endpoint)
    else:
        raise ValueError
    return {}
