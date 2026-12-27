from aiohttp import web
from aiohttp.test_utils import TestServer
import aiohttp

from conftest import pure

answering = pure("answering")
api = pure("api")
model = pure("model")

GATE = "33333333-3333-4333-8333-333333333333"


def test_an_untouched_phone_has_every_control_at_its_normal_value():
    assert answering.mode(None) == "off" and not answering.do_not_disturb(None)
    assert not answering.app_calls(None) and answering.delay(None) == 0 and answering.remote_allowed(None)
    assert answering.tidy({"ring_from": {"anyone": True}, "no_remote_auto": False}) is None


def test_auto_answer_choices_keep_the_rest_of_the_rules():
    rules = {"ring_from": {"endpoint_ids": [GATE]}, "no_remote_auto": True}
    anyone = answering.with_mode(rules, "everyone")
    assert anyone == {**rules, "auto": {"from": {"anyone": True}, "delay_seconds": 0, "app_calls": False}}
    assert answering.mode(anyone) == "everyone"
    outside = answering.with_mode(answering.with_delay(anyone, 4), "outside")
    assert outside["auto"] == {"from": {"outside_lines": True}, "delay_seconds": 4, "app_calls": False}
    assert answering.with_mode(outside, "off") == rules
    assert answering.mode({"auto": {"from": {"endpoint_ids": [GATE]}}}) == "custom"
    custom = {"auto": {"from": {"endpoint_ids": [GATE]}}}
    assert answering.with_mode(custom, "custom") == custom, "choosing custom again changes nothing"


def test_app_calls_can_be_answered_without_answering_people():
    rules = answering.with_app_calls(None, True)
    assert rules == {"auto": {"from": {}, "delay_seconds": 0, "app_calls": True}}
    assert answering.mode(rules) == "off" and answering.app_calls(rules)
    assert answering.with_app_calls(rules, False) is None
    both = answering.with_app_calls(answering.with_mode(None, "everyone"), True)
    assert answering.with_mode(both, "off") == rules, "turning auto answer off keeps the app setting"


def test_do_not_disturb_puts_back_the_allow_list_it_replaced():
    allowed = {"ring_from": {"endpoint_ids": [GATE]}, "no_remote_auto": True}
    busy = answering.with_dnd(allowed, True)
    assert answering.do_not_disturb(busy) and busy["no_remote_auto"]
    assert answering.with_dnd(busy, False, restore=allowed["ring_from"]) == allowed
    assert answering.with_dnd(busy, False) == {"no_remote_auto": True}
    assert answering.with_dnd({"ring_from": {}}, False) is None


def test_remote_auto_answer_can_be_refused():
    assert answering.with_remote(None, False) == {"no_remote_auto": True}
    assert answering.with_remote({"no_remote_auto": True}, True) is None


def test_incoming_lines_are_named_by_route():
    gateway = model.Extension(id="g", name="Airtel trunk", extension="1700", node_id="n", enabled=True, revision=1, credential_revision=1, gateway=True, online=True)
    wa = model.Extension(id="w", name="WA gateway", extension="1701", node_id="n", enabled=True, revision=1, credential_revision=1, gateway=True, online=True)
    snapshot = {"gateway_route_sets": [{"routes": [
        {"id": "r1", "gateway_endpoint_id": "g", "enabled": True, "inbound": {"number": "+911140000000"}},
        {"id": "r2", "gateway_endpoint_id": "w", "enabled": True, "inbound": {"number": "200"}},
        {"id": "r3", "gateway_endpoint_id": "g", "enabled": True},
    ]}]}
    numbers = [model.WhatsAppNumber(id="1", number="+919000000000", name="Shop", calling_enabled=True, gateway_id="w")]
    assert model.incoming_lines(snapshot, {"g": gateway, "w": wa}, numbers) == {
        "r1": {"name": "Airtel trunk", "number": "+911140000000", "kind": "trunk"},
        "r2": {"name": "WhatsApp Shop", "number": "+919000000000", "kind": "whatsapp"},
    }


async def test_rules_and_auto_answer_requests_reach_simson():
    seen = []

    async def handler(request: web.Request):
        seen.append((request.method, request.path, await request.json()))
        return web.json_response({"id": "x"})

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    server = TestServer(app)
    await server.start_server()
    async with aiohttp.ClientSession() as session:
        async def token():
            return "simson_at_x"

        client = api.SimsonApi(session, str(server.make_url("")), token)
        await client.set_answering("t", "s", "e", {"no_remote_auto": True}, 4)
        await client.set_answering("t", "s", "e", None, 5)
        await client.start_call("t", "s", "n", "a", "b", source_auto=True, target_auto=True)
        await client.start_call("t", "s", "n", "a", "b")
    await server.close()
    path = "/integration/v1/tenants/t/sites/s/sip-endpoints/e/answering"
    assert seen[0] == ("PUT", path, {"answering": {"no_remote_auto": True}, "expected_revision": 4})
    assert seen[1] == ("PUT", path, {"answering": None, "expected_revision": 5})
    assert seen[2][2]["source_auto_answer"] is True and seen[2][2]["target_auto_answer"] is True
    assert "source_auto_answer" not in seen[3][2] and "target_auto_answer" not in seen[3][2]
