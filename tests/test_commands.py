"""Acting on a call as it happens: answer, decline, move, speak, open the door, reach a person."""

from types import SimpleNamespace

import pytest

from test_phones import GATE, HALL, TRUNK, home, until  # noqa: F401 - home is a fixture


async def act(home, action, **data):
    return await home.hass.services.async_call("simson", action, data, blocking=True)


async def ring(home, phone=HALL, leg="leg-1", call="call-1", **extra):
    home.server.ring("phone_ringing", phone, leg, call=call, **extra)
    await until(lambda: leg in home.coordinator.ringing)


def lines(home, *items):
    saved = {f"device-{index}": {"endpoint_id": endpoint, "extension": extension, "user_id": user, "name": name}
             for index, (endpoint, extension, user, name) in enumerate(items)}
    home.hass.config_entries.async_update_entry(home.entry, options={**home.entry.options, "device_lines": saved})


async def test_the_ringing_call_needs_no_phone_named(home):
    from homeassistant.exceptions import ServiceValidationError

    with pytest.raises(ServiceValidationError, match="Nothing is ringing"):
        await act(home, "decline_call")
    await ring(home)
    await act(home, "decline_call")
    assert home.server.commands[-1] == (HALL, {"action": "decline"})
    await act(home, "answer_call")
    assert home.server.commands[-1] == (HALL, {"action": "answer"})


async def test_an_unclear_choice_is_asked_back_instead_of_guessed(home):
    from homeassistant.exceptions import ServiceValidationError

    await ring(home)
    await ring(home, GATE, "leg-2")
    with pytest.raises(ServiceValidationError, match="Say which phone"):
        await act(home, "answer_call")
    await act(home, "decline_call")  # one call, so declining any of its phones ends it
    assert len(home.server.commands) == 1
    await ring(home, GATE, "leg-3", call="call-2")
    with pytest.raises(ServiceValidationError, match="Say which phone"):
        await act(home, "decline_call")
    await act(home, "answer_call", phone="Kitchen")
    assert home.server.commands[-1] == (GATE, {"action": "answer"})
    await act(home, "silence_phone", phone="1040")
    assert home.server.commands[-1] == (HALL, {"action": "silence"})


async def test_moving_a_ringing_caller_and_holding(home):
    await ring(home)
    await act(home, "move_call", to="1041", answer_automatically=True)
    assert home.server.commands[-1] == (HALL, {"action": "move", "target_endpoint_id": GATE, "auto_answer": True})
    await act(home, "hold_phone", phone="1040")
    await act(home, "resume_phone", phone="1040")
    assert [item[1]["action"] for item in home.server.commands[-2:]] == ["hold", "resume"]


async def test_a_message_is_spoken_to_each_chosen_phone(home):
    from homeassistant.exceptions import ServiceValidationError

    home.hass.states.async_set("sensor.meal", "Dinner")
    await act(home, "say", to=["1040", "Kitchen"], message="{{ states('sensor.meal') }} is ready")
    wanted = {"action": "say", "message": "Dinner is ready", "voice": "slt", "auto_answer": True}
    assert home.server.commands[-2:] == [(HALL, wanted), (GATE, wanted)]
    home.server.refusals["say"] = "do_not_disturb"
    with pytest.raises(ServiceValidationError, match="do not disturb"):
        await act(home, "say", to=["1040"], message="Hello", answer_automatically=False, voice="rms")
    assert home.server.commands[-1][1] == {"action": "say", "message": "Hello", "voice": "rms", "auto_answer": False}


async def test_a_slow_command_is_followed_until_it_finishes(home):
    from homeassistant.exceptions import ServiceValidationError

    home.server.slow, home.server.refusals["hold"] = True, "not_connected"
    with pytest.raises(ServiceValidationError, match="no connected call"):
        await act(home, "hold_phone", phone="1040")


async def test_key_tones_and_the_door(home):
    import voluptuous as vol
    from homeassistant.exceptions import ServiceValidationError

    await act(home, "send_digits", phone="1040", digits="12#")
    assert home.server.commands[-1] == (HALL, {"action": "digits", "digits": "12#"})
    with pytest.raises(vol.Invalid):
        await act(home, "send_digits", phone="1040", digits="open sesame")
    with pytest.raises(ServiceValidationError, match="door phone"):
        await act(home, "open_door")
    home.hass.states.async_set("camera.gate", "idle")
    await act(home, "set_door_phone", phone="1041", camera="camera.gate", open_code="9#")
    await act(home, "open_door")
    assert home.server.commands[-1] == (GATE, {"action": "digits", "digits": "9#"})

    events = []
    home.hass.bus.async_listen("simson_phone_event", lambda event: events.append(event.data))
    await ring(home, source={"id": GATE, "extension": "1041", "name": "Kitchen"}, caller={"kind": "phone"})
    await home.hass.async_block_till_done()
    assert events[-1]["camera_entity"] == "camera.gate" and events[-1]["door_phone"] is True
    await act(home, "set_door_phone", phone="1041", remove=True)
    with pytest.raises(ServiceValidationError):
        await act(home, "open_door")


async def test_a_spoken_message_is_not_announced_as_a_caller(home):
    events = []
    home.hass.bus.async_listen("simson_phone_event", lambda event: events.append(event.data))
    await ring(home, caller={"kind": "app", "name": "Simson"})
    await home.hass.async_block_till_done()
    assert events[-1]["caller_type"] == "message"
    assert HALL not in home.coordinator.last_callers
    assert not home.spoken


async def test_releasing_a_phone_also_clears_the_voice_server(home):
    await act(home, "release_phone", phone="1040")
    assert home.server.commands[-1] == (HALL, {"action": "release"})
    home.server.refusals["release"] = "nothing_to_end"
    await act(home, "clear_stuck_calls")
    assert {endpoint for endpoint, request in home.server.commands if request["action"] == "release"} >= {HALL, GATE}


async def test_a_person_is_called_on_their_own_device(home):
    from homeassistant.exceptions import ServiceValidationError

    home.hass.states.async_set("person.alex", "home", {"user_id": "user-alex", "friendly_name": "Alex"})
    with pytest.raises(ServiceValidationError, match="no Simson phone"):
        await act(home, "call_user", user="person.alex", from_extension="1041")
    lines(home, (HALL, "1040", "user-alex", "Alex, iPhone"))
    await act(home, "call_user", user="person.alex", from_extension="1041")
    assert home.server.calls[-1]["source"] == GATE and home.server.calls[-1]["target"] == HALL
    await act(home, "say", to=["person.alex"], message="Hi")
    assert home.server.commands[-1][0] == HALL


async def test_each_person_has_a_call_button_and_a_status(home):
    lines(home, (HALL, "1040", "user-alex", "Alex, iPhone"))
    await until(lambda: any(item.unique_id.endswith("user-alex_call_user") for item in home.entities("button")))
    status = home.entity("sensor", next(item.unique_id for item in home.entities("sensor") if item.unique_id.endswith("user-alex_person")))
    assert status.native_value == "available" and status.extra_state_attributes["extensions"] == ["1040"]
    await ring(home)
    assert status.native_value == "ringing"


async def test_notifications_go_to_the_chosen_devices(home, monkeypatch):
    from custom_components.simson import alerts
    from homeassistant.exceptions import ServiceValidationError

    sent = []

    async def notify(call):
        sent.append((call.service, dict(call.data)))

    for name in ("phone", "tablet"):
        home.hass.services.async_register("notify", f"mobile_app_{name}", notify)
    monkeypatch.setattr(alerts, "push_targets", lambda hass, user: {"d-phone": "mobile_app_phone", "d-tablet": "mobile_app_tablet"} if user == "user-alex" else {})
    home.hass.states.async_set("person.alex", "home", {"user_id": "user-alex"})
    lines(home, (HALL, "1040", "user-alex", "Alex, iPhone"))
    await act(home, "test_user_notification", user="person.alex")
    assert [item[0] for item in sent] == ["mobile_app_phone", "mobile_app_tablet"]
    with pytest.raises(ServiceValidationError):
        await act(home, "set_user_notification", user="person.alex", devices=["mobile_app_watch"])
    await act(home, "set_user_notification", user="person.alex", devices=["notify.mobile_app_tablet"], dashboard_path="/dashboard-home/calls")
    route = home.entry.options["routes"][HALL]
    assert route["devices"] == ["d-tablet"] and route["dashboard_path"] == "/dashboard-home/calls" and route["user_id"] == "user-alex"
    sent.clear()
    await act(home, "test_user_notification", user="person.alex")
    assert [item[0] for item in sent] == ["mobile_app_tablet"] and sent[0][1]["data"]["url"] == "/dashboard-home/calls"


async def test_rooms_are_managed_by_automations_and_admins_only(home, monkeypatch):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized

    rooms, done = home.runtime.rooms, []
    room = SimpleNamespace(id="room-1", settings=SimpleNamespace(name="Hall", extension="1500"),
                           describe=lambda: {"id": "room-1", "name": "Hall", "extension": "1500"})

    async def create(changes):
        done.append(("create", changes))
        rooms.rooms["room-1"] = room
        return room

    async def update(target, changes):
        done.append(("update", changes))

    async def remove(target):
        done.append(("remove", target.id))
        rooms.rooms.clear()

    monkeypatch.setattr(rooms, "async_create", create)
    monkeypatch.setattr(rooms, "async_update", update)
    monkeypatch.setattr(rooms, "async_remove", remove)
    await act(home, "configure_room", name="Hall", camera="camera.hall", speaker="1040", auto_answer=True, ring_time=40)
    assert done[-1] == ("create", {"name": "Hall", "camera": "camera.hall", "speaker": "phone:1040", "auto_answer": True, "ring_time": 40})
    await act(home, "configure_room", room="Hall", screen="media_player.hall")
    assert done[-1] == ("update", {"screen": "media_player.hall"})
    listed = await home.hass.services.async_call("simson", "get_rooms", {}, blocking=True, return_response=True)
    assert listed["rooms"][0]["name"] == "Hall"

    class Auth:
        async def async_get_user(self, user_id):
            return SimpleNamespace(id=user_id, is_admin=False, name="Guest")

    home.hass.auth = Auth()
    for action, data in (("remove_room", {"room": "Hall"}), ("configure_room", {"name": "Den"}), ("set_door_phone", {"phone": "1041", "remove": True})):
        with pytest.raises(Unauthorized):
            await home.hass.services.async_call("simson", action, data, blocking=True, context=Context(user_id="guest"))
    del home.hass.auth
    await act(home, "remove_room", room="Hall")
    assert done[-1] == ("remove", "room-1")


async def test_phone_buttons_act_only_while_they_can(home):
    answer, decline = home.entity("button", f"{HALL}_answer"), home.entity("button", f"{HALL}_decline")
    assert not answer.available and not decline.available
    await ring(home)
    assert answer.available and decline.available
    await answer.async_press()
    await decline.async_press()
    assert [item[1]["action"] for item in home.server.commands] == ["answer", "decline"]
    for suffix in ("silence", "hold", "resume"):
        assert home.entity("button", f"{HALL}_{suffix}").entity_registry_enabled_default is False
    speak = home.entity("text", f"{HALL}_say")
    speak.async_write_ha_state = lambda: None
    await speak.async_set_value("Door is open")
    assert home.server.commands[-1] == (HALL, {"action": "say", "message": "Door is open", "voice": "slt", "auto_answer": True})


async def test_stuck_calls_are_cleared_with_one_button(home):
    from homeassistant.exceptions import HomeAssistantError

    clear = home.entity("button", "workspace:office_clear_stuck_calls")
    await clear.async_press()
    assert {endpoint for endpoint, request in home.server.commands if request["action"] == "release"} == {HALL, GATE, TRUNK}
    home.server.refusals["release"] = "nothing_to_end"
    await clear.async_press()  # nothing was stuck, which is fine
    home.server.refusals["release"] = "failed"
    with pytest.raises(HomeAssistantError, match="1040, 1041, 1700"):
        await clear.async_press()


async def test_an_outside_line_can_be_hung_up_from_its_own_device(home):
    await home.entity("button", f"{TRUNK}_hang_up").async_press()
    assert home.server.commands == [(TRUNK, {"action": "release"})]
    for suffix in ("answer", "decline", "call_speaker"):  # a line does not ring by itself
        assert not [item for item in home.entities("button") if item.unique_id == f"{TRUNK}_{suffix}"]


async def test_a_call_time_limit_is_only_used_when_somebody_sets_one(home, monkeypatch):
    calls, limits = home.runtime.calls, []

    async def remember(seconds, call_id):
        limits.append((seconds, call_id))

    monkeypatch.setattr(calls, "_end_after", remember)
    limit = home.entity("number", "workspace:office_call_time_limit")
    assert limit.native_value == 0 and limit.native_min_value == 0
    await calls.place("1041", caller="1040")
    await home.hass.async_block_till_done()
    assert limits == [], "calls have no limit unless one is chosen"
    await limit.async_set_native_value(5)
    assert limit.native_value == 5
    await calls.place("1041", caller="1040")
    await calls.place("1041", caller="1040", max_duration=30)
    await until(lambda: len(limits) == 2)
    assert limits == [(300, "new-call"), (30, "new-call")], "an action's own limit wins"
    await limit.async_set_native_value(0)
    await calls.place("1041", caller="1040")
    await home.hass.async_block_till_done()
    assert len(limits) == 2


async def test_phones_are_freed_even_when_a_call_cannot_be_ended(home, monkeypatch):
    from homeassistant.exceptions import HomeAssistantError

    async def fails():
        raise HomeAssistantError("Simson did not complete the request")

    monkeypatch.setattr(home.runtime.calls, "end_all", fails)
    await act(home, "clear_stuck_calls")
    assert {endpoint for endpoint, request in home.server.commands if request["action"] == "release"} == {HALL, GATE, TRUNK}
