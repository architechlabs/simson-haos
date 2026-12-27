"""Per-phone controls, the ringing feed and announcements inside Home Assistant Core."""

import asyncio
from datetime import datetime, timedelta, timezone
from importlib import import_module
import json
from time import time
from types import MappingProxyType

import pytest

HALL = "aaaaaaaa-1111-4111-8111-111111111111"
GATE = "bbbbbbbb-2222-4222-8222-222222222222"
TRUNK = "cccccccc-3333-4333-8333-333333333333"
ROUTE = "dddddddd-4444-4444-8444-444444444444"


class Simson:
    """A stand-in server that keeps answering rules like the real one."""

    def __init__(self):
        self.answering = {HALL: None, GATE: None}
        self.revision = {HALL: 3, GATE: 3}
        self.sent: list[tuple] = []
        self.calls: list[dict] = []
        self.commands: list[tuple] = []
        self.refusals: dict[str, str] = {}
        self.slow = False
        self.queue: asyncio.Queue = asyncio.Queue()
        self.seq = 1

    def ring(self, kind, phone=HALL, leg="leg-1", *, age=0, caller=None, source=None, auto=False, call="call-1"):
        self.seq += 1
        number, name = ("1041", "Kitchen") if phone == GATE else ("1040", "Hall")
        self.queue.put_nowait({
            "seq": self.seq, "kind": kind, "call_id": call, "offer_id": leg, "site_id": "office", "revision": 1,
            "occurred_at": (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(),
            "from": source, "to": {"id": phone, "extension": number, "name": name}, "auto_answer": auto,
            "caller": caller or {"kind": "line", "line_id": ROUTE, "number": "+919812345678", "name": "Front Gate"},
        })

    def api(self):
        server = self

        class Api:
            def __init__(self, session, url, token):
                pass

            async def snapshot(self, tenant, site):
                phones = [{"id": key, "extension": number, "display_name": name, "node_id": "node", "desired_enabled": True,
                           "revision": server.revision[key], "answering": server.answering[key]}
                          for key, number, name in ((HALL, "1040", "Hall"), (GATE, "1041", "Kitchen"))]
                trunk = {"id": TRUNK, "extension": "1700", "display_name": "Airtel trunk", "node_id": "node", "desired_enabled": True, "gateway": True, "revision": 1}
                return {"nodes": [{"id": "node", "display_name": "Home"}], "endpoints": [*phones, trunk],
                        "gateway_route_sets": [{"node_id": "node", "routes": [{"id": ROUTE, "gateway_endpoint_id": TRUNK, "enabled": True,
                                                                                "inbound": {"number": "+911140000000", "stages": []},
                                                                                "outbound": {"access_prefix": "9", "source_ids": [HALL, GATE]}}]}]}

            async def presence(self, tenant, site):
                return {"state": "fresh", "endpoints": [], "media_runtimes": [{"id": "media", "enabled": True, "configuration_state": "applied"}]}

            async def call_dashboard(self, tenant):
                return {"calls": {"items": []}}

            async def numbers(self, tenant, site):
                return {"items": [], "whatsapp": []}

            async def automations(self, tenant, site, node):
                return {"items": []}

            async def set_answering(self, tenant, site, endpoint, rules, revision):
                assert revision == server.revision[endpoint]
                server.sent.append((endpoint, rules))
                server.answering[endpoint] = rules
                server.revision[endpoint] += 1
                return {"id": endpoint}

            async def phone_command(self, tenant, site, endpoint, request):
                server.commands.append((endpoint, request))
                if server.slow:
                    return {"id": "command", "action": request["action"], "state": "pending"}
                return self._outcome(request["action"])

            async def phone_command_status(self, tenant, site, command):
                return self._outcome(server.commands[-1][1]["action"])

            def _outcome(self, action):
                reason = server.refusals.get(action)
                return {"id": "command", "action": action, "state": "failed" if reason else "done", **({"reason": reason} if reason else {})}

            async def start_call(self, tenant, site, node, source, target, **options):
                server.calls.append({"source": source, "target": target, **options})
                return {"id": "new-call", "state": "queued"}

            async def events(self, tenant, last_event_id):
                sse = import_module("custom_components.simson.sse")
                yield sse.SseMessage("ready", "1", "{}")
                while True:
                    event = await server.queue.get()
                    yield sse.SseMessage("call", str(event["seq"]), json.dumps(event))

        return Api


async def until(condition, timeout=3):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.fixture
async def home(tmp_path, monkeypatch):
    pytest.importorskip("homeassistant")
    from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import device_registry, entity_registry

    from custom_components import simson
    from custom_components.simson import announcer
    from custom_components.simson.const import DOMAIN

    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    if hasattr(device_registry, "async_setup"):
        device_registry.async_setup(hass)
    await device_registry.async_load(hass, load_empty=True)
    await entity_registry.async_load(hass, load_empty=True)
    await simson.async_register_services(hass)

    spoken: list[dict] = []
    volumes: list[tuple] = []

    async def speak(call):
        spoken.append(dict(call.data))

    async def volume(call):
        volumes.append((call.data["entity_id"], call.data["volume_level"]))
        hass.states.async_set(call.data["entity_id"], "idle", {"volume_level": call.data["volume_level"]})

    hass.services.async_register("tts", "speak", speak)
    hass.services.async_register("media_player", "volume_set", volume)
    hass.states.async_set("media_player.hall", "idle", {"volume_level": 0.2})
    hass.states.async_set("tts.voice", "idle")
    monkeypatch.setattr(announcer, "GATHER_SECONDS", 0.05)
    monkeypatch.setattr(announcer, "SETTLE_SECONDS", 0.05)
    monkeypatch.setattr(announcer, "SPEECH_SECONDS_PER_CHARACTER", 0)
    monkeypatch.setattr(announcer, "SPEECH_LEAD_SECONDS", 0)

    def rule(title, **data):
        return {"subentry_type": "announcement", "title": title, "unique_id": None,
                "data": MappingProxyType({"speakers": ["media_player.hall"], **data})}

    entry = ConfigEntry(
        domain=DOMAIN, title="Home", version=1, minor_version=1,
        data={"auth_implementation": DOMAIN, "token": {"access_token": "t", "expires_at": time() + 3600}, "tenant_id": "workspace", "site_id": "office"},
        options={"contacts": "9812345678 = Grandma"}, source="user", discovery_keys=MappingProxyType({}), unique_id="workspace:office",
        subentries_data=[
            rule("Who is calling", events=["ringing"], message="{{ caller }} on {{ line }} for {{ phones }}", volume=60),
            rule("Nobody answered", events=["missed"], message="You missed {{ caller }}"),
            rule("Picked up", events=["answered"], message="{{ phone }} answered", condition="{{ false }}"),
        ],
        state=ConfigEntryState.SETUP_IN_PROGRESS)
    hass.config_entries._entries[entry.entry_id] = entry
    server, entities = Simson(), {}

    async def forward_platforms(config_entries, config_entry, platforms):
        for platform in platforms:
            module = import_module(f"custom_components.simson.{platform}")
            await module.async_setup_entry(hass, config_entry, entities.setdefault(platform, []).extend)

    monkeypatch.setattr(simson, "SimsonApi", server.api())
    monkeypatch.setattr(simson, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(ConfigEntries, "async_forward_entry_setups", forward_platforms)
    assert await simson.async_setup_entry(hass, entry)
    coordinator = entry.runtime_data.coordinator
    await until(lambda: coordinator.live)

    def entity(platform, unique_id):
        found = next(item for item in entities[platform] if item.unique_id == unique_id)
        found.hass = hass
        return found

    yield type("Home", (), {"hass": hass, "entry": entry, "server": server, "coordinator": coordinator, "entity": staticmethod(entity),
                            "spoken": spoken, "volumes": volumes, "runtime": entry.runtime_data,
                            "entities": staticmethod(lambda platform: list(entities.get(platform, [])))})
    await coordinator.streamer.stop()
    await coordinator.async_shutdown()


async def test_every_phone_gets_its_own_controls(home):
    for platform, suffix in (("switch", "dnd"), ("switch", "answer_app_calls"), ("switch", "allow_auto_requests"), ("select", "auto_answer"),
                             ("number", "auto_answer_delay"), ("event", "ringing"), ("sensor", "last_caller"), ("button", "call_speaker"), ("button", "hang_up")):
        for phone in (HALL, GATE):
            assert home.entity(platform, f"{phone}_{suffix}")


async def test_do_not_disturb_and_auto_answer_change_only_what_was_asked(home):
    home.server.answering[HALL] = {"ring_from": {"endpoint_ids": [GATE]}}
    await home.coordinator.async_refresh()
    dnd = home.entity("switch", f"{HALL}_dnd")
    assert dnd.is_on is False
    await dnd.async_turn_on()
    assert home.server.sent[-1] == (HALL, {"ring_from": {}}) and dnd.is_on is True
    await dnd.async_turn_off()
    assert home.server.sent[-1] == (HALL, {"ring_from": {"endpoint_ids": [GATE]}}), "the allow list comes back"

    auto = home.entity("select", f"{HALL}_auto_answer")
    assert auto.current_option == "off" and auto.options == ["off", "everyone", "outside"]
    await auto.async_select_option("everyone")
    assert home.server.sent[-1][1]["auto"] == {"from": {"anyone": True}, "delay_seconds": 0, "app_calls": False}
    assert auto.current_option == "everyone"
    await home.entity("number", f"{HALL}_auto_answer_delay").async_set_native_value(5)
    assert home.server.answering[HALL]["auto"]["delay_seconds"] == 5
    home.server.answering[HALL] = {"auto": {"from": {"endpoint_ids": [GATE]}, "delay_seconds": 0, "app_calls": False}}
    await home.coordinator.async_refresh()
    assert auto.current_option == "custom" and "custom" in auto.options


async def test_an_incoming_trunk_call_reaches_automations_and_the_phone_sensor(home):
    from custom_components.simson.const import BUS_PHONE_EVENT

    seen = []
    home.hass.bus.async_listen(BUS_PHONE_EVENT, lambda event: seen.append(event.data))
    home.server.ring("phone_ringing")
    await until(lambda: seen)
    assert seen[0] | {"call_id": "call-1"} == seen[0]
    assert (seen[0]["event"], seen[0]["phone_extension"], seen[0]["caller_name"], seen[0]["caller_number"], seen[0]["line_name"], seen[0]["line_number"]) == (
        "ringing", "1040", "Grandma", "+919812345678", "Airtel trunk", "+911140000000")
    assert home.coordinator.phone_state("1040") == "ringing" and home.coordinator.call_state == "ringing"
    assert home.entity("sensor", f"{HALL}_last_caller").native_value == "Grandma"
    home.server.ring("phone_answered")
    await until(lambda: home.coordinator.phone_state("1040") == "in_call")
    home.server.ring("phone_ended")
    await until(lambda: home.coordinator.phone_state("1040") == "idle")


async def test_a_replayed_old_ring_does_not_trigger_anything(home):
    from custom_components.simson.const import BUS_PHONE_EVENT

    seen = []
    home.hass.bus.async_listen(BUS_PHONE_EVENT, lambda event: seen.append(event.data))
    home.server.ring("phone_ringing", age=300)
    home.server.ring("phone_missed", age=299)
    home.server.ring("phone_ringing", GATE, "leg-2", call="call-2")
    await until(lambda: seen)
    assert [item["phone_extension"] for item in seen] == ["1041"]


async def test_announcements_speak_once_for_a_group_and_restore_the_volume(home):
    home.server.ring("phone_ringing", HALL, "a")
    home.server.ring("phone_ringing", GATE, "b")
    await until(lambda: home.spoken)
    await until(lambda: len(home.volumes) == 2)
    assert [item["message"] for item in home.spoken] == ["Grandma on Airtel trunk for Hall and Kitchen"]
    assert home.spoken[0]["entity_id"] == "tts.voice" and home.spoken[0]["media_player_entity_id"] == ["media_player.hall"]
    assert home.volumes == [("media_player.hall", 0.6), ("media_player.hall", 0.2)]
    home.server.ring("phone_missed", HALL, "a")
    home.server.ring("phone_missed", GATE, "b")
    await until(lambda: len(home.spoken) == 2)
    assert home.spoken[1]["message"] == "You missed Grandma"


async def test_an_answered_call_is_not_missed_and_a_false_condition_stays_silent(home):
    home.server.ring("phone_ringing", HALL, "a")
    await until(lambda: home.spoken)
    home.server.ring("phone_answered", HALL, "a")
    home.server.ring("phone_ended", HALL, "a")
    await asyncio.sleep(0.4)
    assert len(home.spoken) == 1


async def test_services_cover_connecting_answering_and_releasing(home):
    hass = home.hass
    for service in ("run_call_preset", "set_answering", "release_phone", "announce"):
        assert hass.services.has_service("simson", service), service
    await hass.services.async_call("simson", "call_extension", {"to_extension": "1041", "from_extension": "1040", "answer_automatically": "called"}, blocking=True)
    assert home.server.calls[-1]["target_auto"] is True and home.server.calls[-1]["source_auto"] is False
    await hass.services.async_call("simson", "call_number", {"number": "+919900000000", "from_extension": "1040", "answer_automatically": "both"}, blocking=True)
    assert home.server.calls[-1]["source_auto"] is True
    await hass.services.async_call("simson", "set_answering", {"phone": "1041", "ring_from": ["1040", "outside"], "answer_from": ["1040"], "delay": 2, "answer_app_calls": True}, blocking=True)
    assert home.server.sent[-1] == (GATE, {"ring_from": {"endpoint_ids": [HALL], "outside_lines": True},
                                          "auto": {"from": {"endpoint_ids": [HALL]}, "delay_seconds": 2, "app_calls": True}})
    await hass.services.async_call("simson", "set_answering", {"phone": "1041", "ring_from": ["anyone"], "answer_from": [], "answer_app_calls": False}, blocking=True)
    assert home.server.sent[-1] == (GATE, None)
    await hass.services.async_call("simson", "announce", {"message": "Dinner in {{ 5 }} minutes", "speakers": ["media_player.hall"]}, blocking=True)
    await until(lambda: home.spoken and home.spoken[-1]["message"] == "Dinner in 5 minutes")


async def test_the_announcement_form_adds_and_edits_without_losing_settings(home):
    from custom_components.simson.config_flow import SimsonFlowHandler, announcement_schema, announcement_values

    assert set(SimsonFlowHandler.async_get_supported_subentry_types(home.entry)) == {"announcement"}
    schema = announcement_schema(home.coordinator, {})
    filled = schema({"name": "Door", "speakers": ["media_player.hall"], "more": {}})
    title, data = announcement_values(filled)
    assert title == "Door" and data["events"] == ["ringing"] and data["message"] == "{{ caller }} is calling {{ phone }}"
    assert "more" not in data and data["enabled"] is True

    edited = schema({"name": "Door", "speakers": ["media_player.hall"], "events": ["missed"], "message": "Missed {{ caller }}",
                     "more": {"volume": 40, "callers": [f"line:{ROUTE}", "phones"], "phones": [HALL], "quiet_start": "22:00:00", "quiet_end": "07:00:00"}})
    title, data = announcement_values(edited)
    assert (data["volume"], data["callers"], data["phones"], data["quiet_start"]) == (40, [f"line:{ROUTE}", "phones"], [HALL], "22:00:00")
    # Opening it again shows what was saved.
    reopened = announcement_schema(home.coordinator, {"name": title, **data})
    assert announcement_values(reopened({"name": title, "speakers": data["speakers"], "events": data["events"], "message": data["message"], "more": {}}))[0] == "Door"

    with pytest.raises(Exception):
        schema({"name": "Bad", "speakers": ["media_player.hall"], "message": "{{ broken", "more": {}})


async def test_every_control_action_and_form_field_has_words(home):
    """A missing label shows the user a raw key such as phone_dnd or answer_automatically."""
    from pathlib import Path

    import yaml

    from custom_components.simson import answering
    from custom_components.simson.announce_rules import EVENTS
    from custom_components.simson.config_flow import announcement_schema

    root = Path(__file__).parent.parent / "custom_components" / "simson"
    words = json.loads((root / "strings.json").read_text(encoding="utf-8"))
    assert words == json.loads((root / "translations" / "en.json").read_text(encoding="utf-8")), "en.json must match strings.json"

    missing = []
    for platform, suffix in (("switch", "dnd"), ("switch", "answer_app_calls"), ("switch", "allow_auto_requests"), ("select", "auto_answer"),
                             ("number", "auto_answer_delay"), ("event", "ringing"), ("sensor", "last_caller"), ("button", "call_speaker"), ("button", "hang_up")):
        key = home.entity(platform, f"{HALL}_{suffix}").translation_key
        if "name" not in words["entity"].get(platform, {}).get(key, {}):
            missing.append(f"{platform}.{key}")
    assert set(answering.MODES) <= set(words["entity"]["select"].get("phone_auto_answer", {}).get("state", {}))

    described = yaml.safe_load((root / "services.yaml").read_text(encoding="utf-8"))
    for name, service in home.hass.services.async_services_for_domain("simson").items():
        fields = {str(field) for field in service.schema.schema}
        listed = set((described.get(name) or {}).get("fields", {}))
        worded = set(words["services"].get(name, {}).get("fields", {}))
        missing += [f"services.yaml {name}.{field}" for field in fields - listed]
        missing += [f"strings {name}.{field}" for field in fields - worded]

    from homeassistant.helpers.selector import validate_selector

    for service in described.values():
        for spec in (service.get("fields") or {}).values():
            if selector := (spec or {}).get("selector"):
                validate_selector(selector)
                if key := (selector.get("select") or {}).get("translation_key"):
                    assert set(selector["select"]["options"]) <= set(words["selector"][key]["options"])

    schema = announcement_schema(home.coordinator, {})
    main = {str(field) for field in schema.schema} - {"more"}
    more = {str(field) for field in next(value for field, value in schema.schema.items() if str(field) == "more").schema.schema}
    flow = words.get("config_subentries", {}).get("announcement", {})
    for step in ("user", "reconfigure"):
        form = flow.get("step", {}).get(step, {})
        missing += [f"{step}.{field}" for field in main - set(form.get("data", {}))]
        missing += [f"{step}.more.{field}" for field in more - set(form.get("sections", {}).get("more", {}).get("data", {}))]
    assert set(EVENTS) == set(words.get("selector", {}).get("announce_events", {}).get("options", {}))
    assert "contacts" in words["options"]["step"]["init"]["data"]
    assert not missing, sorted(missing)
