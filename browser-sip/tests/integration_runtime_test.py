"""Local protocol and notification tests without a Home Assistant instance."""
import asyncio
from datetime import datetime, timedelta, timezone
import importlib
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

PACKAGE = "_simson_integration_fixture"
component = Path(__file__).resolve().parents[1] / "custom_components" / "simson_v2"
package = ModuleType(PACKAGE)
package.__path__ = [str(component)]
sys.modules[PACKAGE] = package
protocol = importlib.import_module(f"{PACKAGE}.protocol")
journal = importlib.import_module(f"{PACKAGE}.journal")
people = importlib.import_module(f"{PACKAGE}.people")
companion_devices = importlib.import_module(f"{PACKAGE}.companion").companion_devices

SITE = "11111111-1111-4111-8111-111111111111"
TENANT = "99999999-9999-4999-8999-999999999999"
CALL = "22222222-2222-4222-8222-222222222222"
ENDPOINT = "33333333-3333-4333-8333-333333333333"
USER = "a" * 32
OTHER = "b" * 32


def event(**overrides):
    return {
        "site_id": SITE, "call_id": CALL, "endpoint_id": ENDPOINT, "revision": 1,
        "state": "ringing", "extension": "1200", "caller": "Reception",
        "occurred_at": datetime.now(timezone.utc).isoformat(), **overrides,
    }


class ProtocolTest(unittest.TestCase):
    def test_ipados_uses_its_owned_companion_push_service(self):
        utility = ModuleType("homeassistant.components.mobile_app.util")
        utility.supports_push = lambda _hass, target: target != "push-disabled"
        utility.get_notify_service = lambda _hass, target: f"mobile_app_{target}"
        entries = {}
        for device, os, owner in (
            ("ipad", "iPadOS", USER), ("iphone", "iOS", USER), ("android", "Android", OTHER),
            ("unsupported", "Windows", USER), ("push-disabled", "iPadOS", USER),
        ):
            entries[device] = SimpleNamespace(disabled_by=None, entry_id=device, data={
                "os_name": os, "user_id": owner, "device_id": device, "device_name": device,
            })
        hass = SimpleNamespace(data={"mobile_app": {"config_entries": entries}},
                               services=SimpleNamespace(has_service=lambda *_: True))
        with patch.dict(sys.modules, {utility.__name__: utility}):
            target = companion_devices(hass)
            helpers = ModuleType("homeassistant.helpers")
            helpers.entity_registry = SimpleNamespace(
                async_get=lambda h: h,
                async_entries_for_config_entry=lambda _, eid: [
                    SimpleNamespace(entity_id=f"device_tracker.{eid}", disabled_by=None),
                    SimpleNamespace(entity_id="sensor.battery", disabled_by=None)])
            with patch.dict(sys.modules, {helpers.__name__: helpers}):
                users = importlib.import_module(f"{PACKAGE}.companion").directory_devices(hass)
                self.assertEqual(users[OTHER], [{"entity_id": "device_tracker.android",
                    "name": "android", "id": "android", "notify_service": "notify.mobile_app_android"}])
                self.assertEqual([item["id"] for item in users[USER]], ["ipad", "iphone"])
        self.assertEqual(set(target[USER]), {"ipad", "iphone"})
        self.assertEqual(set(target[OTHER]), {"android"})


    def test_people_requires_ownership_and_live_site_assignments(self):
        caller = SimpleNamespace(extension="100", enabled=True, gateway=False, video=True)
        recipient = SimpleNamespace(extension="101", enabled=True, gateway=False, video=True)
        stale = SimpleNamespace(extension="102", enabled=False, gateway=False, video=True)
        site = SimpleNamespace(inventory={"phones": {"caller": caller, "recipient": recipient, "stale": stale}}, routes={
            "caller": {"user_id": USER, "extension": "100"}, "recipient": {"user_id": OTHER, "extension": "101"},
            "stale": {"user_id": OTHER, "extension": "102"},
        })
        users = {USER: SimpleNamespace(name="Caller"), OTHER: SimpleNamespace(name="Recipient")}
        self.assertIsNone(people.people_directory(site, users, USER, "101"))
        self.assertIsNone(people.people_directory(site, users, "foreign", "100"))
        self.assertEqual(people.people_directory(site, users, USER, "100"), [
            {"name": "Recipient", "extension": "101", "video": True},
        ])
        self.assertEqual(people.people_directory(site, {USER: users[USER]}, USER, "100"), [])

    def test_scope_age_and_payload(self):
        self.assertEqual(protocol.parse_event(event(), SITE)["endpoint_id"], ENDPOINT)
        for invalid in (
            event(site_id=CALL), event(revision=True), event(state="disconnect"),
            event(extension="+15550002222"), event(extra="unknown field"),
            event(occurred_at=(datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()),
        ):
            with self.assertRaises(ValueError):
                protocol.parse_event(invalid, SITE)
        for invalid in ("//outside.example", "/local?site=wrong", "/../redirect", "https://outside.example"):
            with self.assertRaises(ValueError):
                protocol.dashboard_path(invalid)

    def test_checkpoint_restores_late_cursor_ids_and_deduplicates(self):
        old = journal.Journal(TENANT, SITE)
        self.assertTrue(old.advance(100, ready=True))
        self.assertFalse(old.advance(99))
        self.assertTrue(old.advance(104))
        self.assertTrue(old.record(event()))
        state = old.data()
        self.assertNotIn("caller", state["calls"][0])
        resumed = journal.Journal(TENANT, SITE, state)
        self.assertEqual(resumed.cursor, 104)
        self.assertFalse(resumed.advance(104))
        self.assertTrue(resumed.advance(103))
        self.assertFalse(resumed.record(event()))
        self.assertEqual(resumed.totals["ringing"], 1)
        other = journal.Journal(TENANT, CALL, state)
        self.assertIsNone(other.cursor)
        self.assertEqual(other.calls, {})


class CompanionDeliveryTest(unittest.IsolatedAsyncioTestCase):
    async def test_official_cloud_push_does_not_wait_for_a_local_connection(self):
        notify = ModuleType("homeassistant.components.mobile_app.notify")
        aiohttp = ModuleType("homeassistant.helpers.aiohttp_client")
        session = object()
        aiohttp.async_get_clientsession = lambda _: session
        entry = SimpleNamespace(title="Fixture", data={"app_data": {
            "push_url": "https://mobile-apps.home-assistant.io/api/sendPush/android",
            "push_token": "fixture",
        }})
        delivered = []

        async def remote(client, title, registration, body):
            delivered.append((client, title, registration, body))

        notify._send_message = remote
        send = importlib.import_module(f"{PACKAGE}.companion").send_call_notification
        body = {"message": "Incoming call", "data": {"tag": "fixture", "ttl": 20}}
        with patch.dict(sys.modules, {notify.__name__: notify, aiohttp.__name__: aiohttp}):
            await send(SimpleNamespace(), ("Fixture", "mobile_app_fixture", entry), body)
        self.assertEqual(delivered, [(session, entry.title, entry.data, body)])

class CallDeliveryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        exceptions = ModuleType("homeassistant.exceptions")
        exceptions.HomeAssistantError = type("HomeAssistantError", (Exception,), {})
        dispatch = ModuleType("homeassistant.helpers.dispatcher")
        dispatch.async_dispatcher_send = lambda *_: None
        companion = ModuleType(f"{PACKAGE}.companion")
        companion.companion_targets = lambda _: {
            USER: {"my-phone": ("My phone", "private-destination-one", None)},
            OTHER: {"other-phone": ("Other phone", "private-destination-two", None)},
        }

        async def active(_):
            return {USER: object(), OTHER: object()}
        companion.active_users = active

        async def push(hass, target, body):
            await hass.services.async_call("notify", target[1], body, blocking=True)

        companion.send_call_notification = push
        with patch.dict(sys.modules, {
            exceptions.__name__: exceptions, dispatch.__name__: dispatch, companion.__name__: companion,
        }):
            self.runtime = importlib.import_module(f"{PACKAGE}.runtime")
        self.mobile = []
        self.emitted = []
        self.pending = []

        async def call(domain, service, data, **_):
            self.mobile.append((domain, service, data))

        def task(_hass, coro, _name):
            self.pending.append(asyncio.create_task(coro))
            return self.pending[-1]

        self.site = self.runtime.Site(
            SimpleNamespace(
                bus=SimpleNamespace(async_fire=lambda kind, value: self.emitted.append((kind, value))),
                services=SimpleNamespace(async_call=call),
                loop=asyncio.get_event_loop(),
            ),
            SimpleNamespace(
                data={"site_id": SITE, "tenant_id": TENANT},
                options={"routes": {ENDPOINT: {
                    "extension": "1200", "user_id": USER, "devices": ["my-phone", "other-phone"], "dashboard_path": "/lovelace/calls",
                }}},
                async_create_background_task=task,
            ),
        )
        self.addCleanup(self.site.stop_expiry)

    async def settle(self):
        await asyncio.gather(*self.pending)
        self.pending.clear()

    async def test_room_permissions_signaling_and_events(self):
        rooms = importlib.import_module(f"{PACKAGE}.rooms")
        self.site.inventory = {"phones": {ENDPOINT: SimpleNamespace(id=ENDPOINT, extension="1200", enabled=True, gateway=False, video=True)}}
        self.site.hass.states = SimpleNamespace(get=lambda entity: True)
        draft = {"camera":"camera.door","microphone":"browser","speaker":"display","phone":"",
                 "display":"media_player.kitchen","dashboard":"lovelace","view":"call-screen",
                 "viewer":OTHER,"actions":{"ringing":["script.chime"]},"layout":{},"revision":0}
        for bad in [{"actions":{"ended":["lock.open"]}},{"microphone":"sip","phone":ENDPOINT},
                    {"viewer":"unassigned"},{"camera":"rtsp://invalid"},{"layout":{"node":[-1,0]}}]:
            with self.assertRaises(ValueError):
                rooms.validate(self.site,ENDPOINT,{**draft,**bad},{USER,OTHER})
        room = rooms.validate(self.site,ENDPOINT,draft,{USER,OTHER})
        self.site.entry.options["rooms"] = {ENDPOINT:room}
        actions=[]
        async def dispatch(domain,action,data,blocking):
            actions.append((domain,action,data["entity_id"]))
        self.site.hass.services.async_call=dispatch
        self.site.entry.options["notifications_enabled"]=False
        self.assertTrue(await self.site.ingest(protocol.parse_event(event(),SITE)))
        await self.settle()
        self.assertEqual(actions,[("script","turn_on","script.chime")])
        client,viewer=object(),object()
        def send(user,op,conn,body=""):
            return rooms.signal(self.site,ENDPOINT,user,op,CALL,body,conn)
        send(USER,"offer",client,"v=0 offer")
        with self.assertRaises(ValueError):
            send(USER,"poll",viewer)
        self.assertEqual(send(OTHER,"poll",viewer)["offer"],"v=0 offer")
        send(OTHER,"answer",viewer,"v=0 answer")
        self.assertEqual(send(USER,"check",client)["answer"],"v=0 answer")
        with self.assertRaises(ValueError):
            send(OTHER,"answer",object(),"v=0 replacement")
        self.assertEqual(send(OTHER,"poll",object()),{})
        send(USER,"stop",client)
        self.assertEqual(send(OTHER,"poll",viewer),{})
        self.site.routes[ENDPOINT]["user_id"]=OTHER
        self.assertIsNone(rooms.current(self.site,ENDPOINT))

    async def test_only_owned_selected_device_and_clear(self):
        normal = protocol.parse_event(event(), SITE)
        self.assertTrue(await self.site.ingest(normal))
        self.assertFalse(await self.site.ingest(normal))
        await self.settle()
        self.assertEqual(len(self.mobile), 1)
        body = self.mobile[0][2]
        self.assertEqual(self.mobile[0][:2], ("notify", "private-destination-one"))
        self.assertNotIn("target", body)
        self.assertIn("/lovelace/calls?", body["data"]["url"])
        self.assertTrue(body["data"]["persistent"])
        self.assertTrue(body["data"]["sticky"])
        self.assertEqual(body["data"]["actions"][0]["uri"], body["data"]["url"])
        self.assertNotIn("caller", self.emitted[0][1])
        self.assertEqual(self.emitted[1][1]["status"], "requested")
        self.assertNotIn("private-destination-one", repr(self.emitted))
        self.assertTrue(await self.site.ingest(protocol.parse_event(event(state="answered", revision=2), SITE)))
        await self.settle()
        self.assertEqual(self.mobile[-1][2]["message"], "clear_notification")
        self.assertEqual(self.mobile[-1][2]["data"]["tag"], body["data"]["tag"])

    async def test_automatic_phone_selection_uses_only_currently_owned_devices(self):
        self.site.entry.options["routes"][ENDPOINT]["devices"] = []
        await self.site.ingest(protocol.parse_event(event(), SITE))
        await self.settle()
        self.assertEqual(self.mobile[0][:2], ("notify", "private-destination-one"))

    async def test_a_renumbered_extension_cannot_use_an_old_assignment(self):
        self.site.entry.options["routes"][ENDPOINT]["extension"] = "1201"
        await self.site.ingest(protocol.parse_event(event(), SITE))
        await self.settle()
        self.assertEqual(self.mobile, [])

    async def test_current_inventory_preserves_assignment_on_renumber_and_suppresses_stale_ring(self):
        self.site.inventory = {"phones": {ENDPOINT: SimpleNamespace(extension="7391", enabled=True, gateway=False)}}
        await self.site.ingest(protocol.parse_event(event(), SITE))
        await self.settle()
        self.assertEqual(self.mobile, [])
        current = {**event(revision=2), "extension": "7391"}
        await self.site.ingest(protocol.parse_event(current, SITE))
        await self.settle()
        self.assertEqual(len(self.mobile), 1)
        self.assertIn("simson_extension=7391", self.mobile[0][2]["data"]["url"])

    async def test_replayed_ringing_is_suppressed_when_call_has_ended(self):
        await self.site.ingest(protocol.parse_event(event(), SITE), replayed=True)
        await self.site.ingest(protocol.parse_event(event(state="missed", revision=2), SITE), replayed=True)
        self.site.finish_replay()
        await self.settle()
        self.assertEqual(self.mobile, [])
        self.assertFalse(await self.site.ingest(protocol.parse_event(event(revision=3), SITE)))
        self.assertEqual([value["state"] for _, value in self.emitted], ["missed"])

    async def test_unanswered_ring_can_be_recovered_once_after_catchup(self):
        await self.site.ingest(protocol.parse_event(event(), SITE), replayed=True)
        self.assertEqual(self.emitted, [])
        self.site.finish_replay()
        self.site.finish_replay()
        await self.settle()
        self.assertEqual(len(self.mobile), 1)
        self.assertTrue(self.emitted[0][1]["replayed"])

    async def test_notification_switch_does_not_disable_event_automations(self):
        self.site.entry.options["notifications_enabled"] = False
        await self.site.ingest(protocol.parse_event(event(), SITE))
        await self.settle()
        self.assertEqual(self.mobile, [])
        self.assertEqual(self.emitted[0][1]["state"], "ringing")


class InventoryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dispatch = ModuleType("homeassistant.helpers.dispatcher")
        dispatch.async_dispatcher_send = lambda *_: None
        cloud = ModuleType(f"{PACKAGE}.cloud")
        cloud.CloudUnavailable = type("CloudUnavailable", (Exception,), {})
        cloud.Reauthorize = type("Reauthorize", (Exception,), {})
        cloud.api_path = lambda tenant, site: f"/v1/tenants/{tenant}/sites/{site}"
        cloud.cloud_get = None
        with patch.dict(sys.modules, {dispatch.__name__: dispatch, cloud.__name__: cloud}):
            self.inventory = importlib.import_module(f"{PACKAGE}.inventory")
        self.catalog = {
            "site": {"id": SITE, "tenant_id": TENANT}, "nodes": [{"desired_enabled": True}],
            "endpoints": [{"id": ENDPOINT, "tenant_id": TENANT, "site_id": SITE, "display_name": "Entrance",
                           "extension": "1200", "codecs": ["PCMU", "H264"], "desired_enabled": True,
                           "provisioning_state": "unassigned", "credential_configured": True}],
        }

    def test_scopes_catalog_and_removes_sensitive_fields(self):
        self.catalog["endpoints"][0]["fixture_secret"] = "never-project"
        phones, groups = self.inventory.project_catalog(self.catalog, TENANT, SITE)
        self.assertEqual(groups, 1)
        self.assertTrue(phones[ENDPOINT].video)
        self.assertEqual(phones[ENDPOINT].configuration, "unassigned")
        self.assertNotIn("never-project", repr(phones))
        self.catalog["endpoints"][0]["site_id"] = CALL
        with self.assertRaises(ValueError):
            self.inventory.project_catalog(self.catalog, TENANT, SITE)

    async def test_stale_presence_does_not_emit_a_device_drop(self):
        async def access():
            return "fixture-access"

        async def sample(_hass, url, _access, _limit):
            if url.endswith("/snapshot"):
                return self.catalog
            quality, state = next(samples)
            if quality == "unavailable":
                raise self.inventory.CloudUnavailable
            return {"state": quality, "endpoints": [{"endpoint_id": ENDPOINT, "state": state}],
                    "total_nodes": 1, "expected_nodes": 1, "fresh_nodes": 1}

        events = []
        samples = iter([("fresh", "online"), ("unavailable", "offline"), ("fresh", "online"), ("fresh", "offline")])
        site = SimpleNamespace(
            entry=SimpleNamespace(data={"tenant_id": TENANT}), site_id=SITE, inventory=None,
            hass=SimpleNamespace(bus=SimpleNamespace(async_fire=lambda name, payload: events.append((name, payload)))),
            inventory_signal="inventory", registration_signal="registration",
        )
        feed = self.inventory.InventoryFeed(site, SimpleNamespace(access=access))
        with patch.object(self.inventory, "cloud_get", sample):
            await feed.sample()
            last_check = site.inventory_updated_at
            await feed.sample()
            self.assertEqual(site.inventory_state, "unavailable")
            self.assertEqual(site.inventory_updated_at, last_check)
            self.assertEqual(events, [])
            await feed.sample()
            await feed.sample()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][1]["previous_state"], "online")
        self.assertEqual(events[0][1]["state"], "offline")


if __name__ == "__main__":
    unittest.main()
