"""Rooms, device lines and call alerts with real Home Assistant classes."""

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import ServiceValidationError

from custom_components.simson import lines
from custom_components.simson.alerts import CallAlerts
from custom_components.simson.api import SimsonConflict, SimsonPermissionError
from custom_components.simson.model import CallEvent
from custom_components.simson.resolve import ResolveError
from custom_components.simson.room.engine import Status
from custom_components.simson.room.manager import Room, RoomManager, RoomSettings, dial_string, merge

LINE = {"prefix": "9", "extensions": ["2001"], "online": True}
DEVICE = "11111111-1111-4111-8111-111111111111"


def _room(**changes):
    return merge(RoomSettings(id="r", name="Hall", extension="2001"), changes)


@pytest.mark.parametrize("changes", [
    {"name": " "}, {"camera": "light.lamp"}, {"microphone": "camera"}, {"microphone": "phone:../x"}, {"speaker": "camera.door"},
    {"screen": "screen"}, {"ring_time": 5}, {"extension": "9999"}, {"password": "x"},
])
def test_a_room_refuses_settings_that_cannot_work(changes):
    with pytest.raises(ValueError):
        _room(**changes)


def test_a_room_accepts_every_kind_of_device():
    room = _room(camera="camera.door", microphone="phone:abc-1", speaker="media_player.kitchen", screen="media_player.tv", allowed=[" 1201 ", ""])
    assert room.allowed == ("1201",)
    assert merge(room, {"speaker": "screen"}).speaker == "screen"


def test_what_a_room_dials():
    assert dial_string("1201", "2001", []) == "1201"
    assert dial_string("*81", "2001", []) == "*81"
    assert dial_string("+91 98765 43210", "2001", [LINE]) == "9+919876543210"
    with pytest.raises(ResolveError):
        dial_string("+919876543210", "2002", [LINE])
    for wrong in ("", "2001"):
        with pytest.raises(ResolveError):
            dial_string(wrong, "2001", [LINE])


def test_only_allowed_callers_are_answered_automatically():
    manager = SimpleNamespace()
    closed = Room(manager, _room(auto_answer=True, allowed=["1201"]))
    assert RoomManager._welcome(closed, Status(call="ringing", peer="1201"))
    assert not RoomManager._welcome(closed, Status(call="ringing", peer="1999"))
    assert not RoomManager._welcome(Room(manager, _room()), Status(call="ringing", peer="1201"))


def test_a_dashboard_never_sees_the_room_password():
    room = Room(SimpleNamespace(picture_entity=lambda room: "camera.hall"), _room(), password="secret-value", status=Status(speaker_stream="sound-name", tv_stream="tv-name", live_stream="live-name", screen_url="http://x"))
    shown = str(room.describe())
    assert not any(value in shown for value in ("secret-value", "sound-name", "tv-name", "live-name", "http://x"))


def _entry(options=None, scope="calls.read phones.connect", api=None):
    async def refresh():
        return None

    coordinator = SimpleNamespace(tenant_id="t", site_id="s", api=api, data=SimpleNamespace(extensions={}), async_refresh=refresh, async_request_refresh=refresh)
    entry = SimpleNamespace(options=options or {}, data={"token": {"scope": scope}, "site_id": "s"}, runtime_data=SimpleNamespace(coordinator=coordinator), reauths=0)

    def reauth(_hass):
        entry.reauths += 1

    entry.async_start_reauth = reauth
    return entry


HASS = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=lambda entry, options: setattr(entry, "options", options)))
ANNA, BEN = SimpleNamespace(id="anna", name="Anna", is_admin=False), SimpleNamespace(id="ben", name=None, is_admin=False)


class LineApi:
    def __init__(self, error=None):
        self.error, self.released, self.names = error, [], []

    async def connect_line(self, tenant, site, device, name, kind, public_key):
        if self.error:
            raise self.error
        self.names.append(name)
        return {"line": {"endpoint_id": "e1", "extension": "2005"}, "credential": {}}

    async def release_line(self, tenant, site, device):
        self.released.append(device)


async def test_a_device_gets_a_line_and_gives_it_back():
    api = LineApi()
    entry = _entry(api=api)
    result = await lines.async_connect(HASS, entry, ANNA, DEVICE, "Phone", "key", "/lovelace/home")
    assert result["line"]["extension"] == "2005" and result["site_id"] == "s"
    assert entry.options["routes"]["e1"] == {"extension": "2005", "user_id": "anna", "devices": [], "dashboard_path": "/lovelace/home"}
    with pytest.raises(lines.LineError) as refused:
        await lines.async_connect(HASS, entry, BEN, DEVICE, "Phone", "key", "/")
    assert refused.value.code == "not_yours"
    with pytest.raises(lines.LineError):
        await lines.async_release(HASS, entry, BEN, DEVICE)
    await lines.async_release(HASS, entry, ANNA, DEVICE)
    assert api.released == [DEVICE] and entry.options["routes"] == {} and entry.options["device_lines"] == {}


async def test_people_can_tell_two_equal_devices_apart():
    api = LineApi()
    await lines.async_connect(HASS, _entry(api=api), ANNA, DEVICE, "iPhone", "key", "/")
    await lines.async_connect(HASS, _entry(api=api), BEN, DEVICE, "iPhone", "key", "/")
    await lines.async_connect(HASS, _entry(api=api), SimpleNamespace(id="c", name="C" * 90, is_admin=False), DEVICE, "iPhone", "key", "/")
    assert api.names[:2] == ["Anna, iPhone", "iPhone"]
    assert len(api.names[2]) <= 60 and api.names[2].endswith(", iPhone")


async def test_refusals_say_what_to_do():
    old = _entry(scope="calls.read", api=LineApi())
    with pytest.raises(lines.LineError) as refused:
        await lines.async_connect(HASS, old, ANNA, DEVICE, "Phone", "key", "/")
    assert refused.value.code == "sign_in" and old.reauths == 1
    # The words name the button Home Assistant really shows.
    assert "Devices & services, Simson, Reconfigure" in str(refused.value)
    for error, code in ((SimsonConflict("x"), "full"), (SimsonPermissionError("x"), "switched_off")):
        with pytest.raises(lines.LineError) as refused:
            await lines.async_connect(HASS, _entry(api=LineApi(error)), ANNA, DEVICE, "Phone", "key", "/")
        assert refused.value.code == code
    with pytest.raises(lines.LineError) as refused:
        lines.check_owner(_entry({"self_setup": False}), ANNA, DEVICE)
    assert refused.value.code == "not_allowed"


def test_opening_rooms_with_an_old_sign_in_makes_home_assistant_offer_a_new_one():
    old, current = _entry(scope="calls.read"), _entry()
    assert lines.ask_for_approval(HASS, old) is False and old.reauths == 1
    assert lines.ask_for_approval(HASS, current) is True and current.reauths == 0


async def test_the_owner_is_alerted_and_the_alert_is_cleared(monkeypatch):
    sent = []

    async def deliver(domain, service, body, blocking):
        sent.append((service, body))

    monkeypatch.setattr("custom_components.simson.alerts.push_services", lambda hass, user, devices=None: [f"mobile_{user}"])
    entry = _entry({"device_lines": {DEVICE: {"extension": "2005", "endpoint_id": "e1", "user_id": "anna"}}, "routes": {"e1": {"dashboard_path": "/lovelace/home"}}})
    entry.async_create_background_task = lambda hass, work, name: asyncio.ensure_future(work)
    alerts = CallAlerts(SimpleNamespace(services=SimpleNamespace(async_call=deliver)), entry)

    def event(kind, extension="2005"):
        return CallEvent(kind=kind, call=SimpleNamespace(id="c1"), caller={"extension": "1201", "name": "Door"}, callee={"extension": extension, "name": ""})

    alerts.handle(event("incoming", "2999"))
    alerts.handle(event("incoming"))
    alerts.handle(event("incoming"))
    alerts.handle(event("ended"))
    await asyncio.sleep(0)
    await asyncio.sleep(0.01)
    assert [service for service, _ in sent] == ["mobile_anna", "mobile_anna"]
    assert sent[0][1]["title"] == "Door" and sent[0][1]["data"]["url"].startswith("/lovelace/home?simson_site=s&simson_extension=2005")
    assert sent[1][1]["message"] == "clear_notification"


def test_phones_of_a_room_are_checked():
    phones = {"e": SimpleNamespace(id="e", extension="1201", gateway=False, enabled=False)}
    manager = SimpleNamespace(coordinator=SimpleNamespace(data=SimpleNamespace(extensions=phones)))
    for value in ("phone:e", "phone:gone"):
        with pytest.raises(ServiceValidationError):
            RoomManager._phone(manager, value, _room())


def test_no_class_defines_a_method_twice():
    """The second one silently replaces the first."""
    import ast
    from collections import Counter
    from pathlib import Path

    for path in (Path(__file__).parents[1] / "custom_components" / "simson").rglob("*.py"):
        for item in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(item, ast.ClassDef):
                names = Counter(part.name for part in item.body if isinstance(part, ast.FunctionDef | ast.AsyncFunctionDef)
                                and not any(isinstance(mark, ast.Attribute) and mark.attr == "setter" for mark in part.decorator_list))
                assert not [name for name, count in names.items() if count > 1], f"{path.name}: {item.name}"


def test_settings_of_the_wrong_type_are_refused_in_words():
    for changes in ({"name": 5}, {"allowed": 7}, {"ring_time": "soon"}):
        with pytest.raises(ValueError):
            merge(RoomSettings(id="r", name="Hall", extension="2001"), changes)
