"""A sign-in that cannot make rooms yet: the card says where to go, before anything is typed."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

from playwright.sync_api import expect, sync_playwright

WWW = Path(__file__).resolve().parents[2] / "custom_components" / "simson" / "www"
MOUNT = """async ({admin, approved, rooms}) => {
  await import("/simson-rooms.js");
  document.body.replaceChildren();
  const site = {entity_id: "sensor.site", state: "ok", attributes: {simson_voice: true, config_entry_id: "entry"}};
  const connection = {subscribeMessage: async (send) => { send({rooms, can_connect: approved}); return () => {}; }};
  const card = document.createElement("simson-room-impl");
  card.setConfig({});
  card.hass = {user: {id: "u", is_admin: admin}, states: {"sensor.site": site}, connection};
  document.body.append(card);
}"""
ROOM = {"id": "r", "name": "Hall", "extension": "2001", "call": "idle", "line": "connecting", "problem": "", "settings": {}}


class Quiet(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}

    def log_message(self, *args):
        pass


def test_the_card_leads_to_the_sign_in():
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(WWW))) as server, sync_playwright() as playwright:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            link = page.get_by_role("link", name="Open Simson settings")

            page.evaluate(MOUNT, {"admin": True, "approved": False, "rooms": []})
            expect(link).to_have_attribute("href", "/config/integrations/integration/simson")
            expect(page.get_by_text("press Reconfigure", exact=False)).to_be_visible()
            expect(page.get_by_role("button", name="Add room")).to_have_count(0)

            page.evaluate(MOUNT, {"admin": False, "approved": False, "rooms": []})
            expect(page.get_by_text("Settings, Devices & services, Simson, Reconfigure", exact=False)).to_be_visible()
            expect(link).to_have_count(0)

            page.evaluate(MOUNT, {"admin": True, "approved": False, "rooms": [ROOM]})
            expect(link).to_be_visible()
            expect(page.get_by_role("button", name="Room settings")).to_be_visible()

            page.evaluate(MOUNT, {"admin": True, "approved": True, "rooms": []})
            expect(page.get_by_role("button", name="Add room")).to_be_visible()
            expect(link).to_have_count(0)
        finally:
            browser.close()
            server.shutdown()


if __name__ == "__main__":
    test_the_card_leads_to_the_sign_in()
    print("passed")
