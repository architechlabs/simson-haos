"""Exercise the card's media players without registering phones or making SIP calls."""

from functools import partial
from http.server import ThreadingHTTPServer
import threading

import pytest
from playwright.sync_api import expect, sync_playwright

from browser_native import BUNDLE, Handler


@pytest.mark.parametrize("blocked_direct_listener", [False, True])
def test_phone_recovers_when_its_first_websocket_cannot_register(blocked_direct_listener):
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(BUNDLE))) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 375, "height": 720})
                page_errors = []
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                connections = []
                site = "33333333-3333-4333-8333-333333333333"
                realm = f"{site}.sip.simson.architechlabs.in" if blocked_direct_listener else "voice.fixture.invalid"
                direct = f"wss://{realm}:{7443 if blocked_direct_listener else 17443}/"
                fallback = "wss://api-simson.architechlabs.in/sip/browser"

                def sip(socket):
                    connections.append(socket.url)
                    if not blocked_direct_listener and len(connections) == 1:
                        return

                    def register(request):
                        if not isinstance(request, str) or not request.startswith("REGISTER "):
                            return
                        headers = dict(line.split(": ", 1) for line in request.split("\r\n")[1:] if ": " in line)
                        contact = headers["Contact"].split(">", 1)[0] + ">"
                        socket.send("\r\n".join([
                            "SIP/2.0 200 OK", f"Via: {headers['Via']}", f"From: {headers['From']}",
                            f"To: {headers['To']};tag=fixture", f"Call-ID: {headers['Call-ID']}",
                            f"CSeq: {headers['CSeq']}", f"Contact: {contact};expires=180", "Content-Length: 0", "", "",
                        ]))

                    socket.on_message(register)

                if blocked_direct_listener:
                    # Send the fixture's first TLS attempt to its local plain HTTP server.
                    # The WebSocket fails before it can send REGISTER.
                    page.add_init_script(f"""{{
                        const NativeWebSocket = window.WebSocket;
                        window.WebSocket = new Proxy(NativeWebSocket, {{ construct(target, [url, protocols]) {{
                            const match = url === '{direct}';
                            if (match) window.blockedDirectAttempts = (window.blockedDirectAttempts || 0) + 1;
                            return new target(match ? 'wss://127.0.0.1:{server.server_port}/' : url, protocols);
                        }} }});
                    }}""")
                    page.route_web_socket(fallback, sip)
                else:
                    page.route_web_socket(direct, sip)
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.evaluate("""async (config) => {
                    await customElements.whenDefined('simson-v2-call-card');
                    const card = document.createElement('simson-v2-call-card');
                    card.setConfig(config);
                    document.querySelector('main').append(card);
                }""", {"realm": realm, "websocket": direct, "extension": "1040", "site_id": site if blocked_direct_listener else ""})
                page.get_by_label("SIP password").fill("fixture_only_long_sip_password_1234567890")
                page.get_by_role("button", name="Connect", exact=True).click()
                expect(page.locator("#state")).to_have_text("Ready", timeout=20_000)
                assert connections == ([fallback] if blocked_direct_listener else [direct, direct])
                if blocked_direct_listener:
                    assert page.evaluate("window.blockedDirectAttempts") == 1
                assert not page_errors
                browser.close()
        finally:
            server.shutdown()


def test_late_video_plays_while_audio_waits_for_user_interaction():
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(BUNDLE))) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 375, "height": 720})
                page_errors = []
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.evaluate("""async () => {
                    await customElements.whenDefined('simson-v2-call-card');
                    const card = document.createElement('simson-v2-call-card');
                    card.setConfig({realm: 'voice.fixture.invalid', websocket: 'wss://voice.fixture.invalid:17443',
                        extension: '1040'});
                    document.querySelector('main').append(card);
                    const canvas = document.createElement('canvas');
                    canvas.width = 320;
                    canvas.height = 180;
                    const context = canvas.getContext('2d');
                    const camera = canvas.captureStream(15).getVideoTracks()[0];
                    const audioContext = new AudioContext();
                    const remote = audioContext.createMediaStreamDestination().stream;
                    const nativePlay = HTMLMediaElement.prototype.play;
                    let audioAllowed = false;
                    HTMLMediaElement.prototype.play = function () {
                        if (!this.muted && !audioAllowed) {
                            return Promise.reject(new DOMException('User gesture required', 'NotAllowedError'));
                        }
                        return nativePlay.call(this);
                    };
                    const snapshot = {connection: 'ready', call: {phase: 'active', peer: '1042', video: true}, remote};
                    card.binding.group.phone = {incomingVideoState: async () => 'no-frames'};
                    card.render(snapshot);
                    window.fixture = {
                        startVideo() {
                            let frame = 0;
                            setInterval(() => {
                                context.fillStyle = ++frame % 2 ? 'red' : 'blue';
                                context.fillRect(0, 0, 320, 180);
                            }, 60);
                            remote.addTrack(camera);
                            card.render(snapshot);
                            card.shadowRoot.querySelector('#remote').requestVideoFrameCallback(() => {
                                window.remoteFrameRendered = true;
                            });
                        },
                        allowAudio() { audioAllowed = true; },
                        end() { card.render({connection: 'ready', call: null}); },
                    };
                }""")
                wait = page.locator("#video-wait")
                expect(wait).to_have_text("Video packets are arriving, but this browser hasn’t decoded a frame.", timeout=12_000)
                play = page.get_by_role("button", name="Play call media")
                expect(play).to_be_visible()
                page.evaluate("window.fixture.startVideo()")
                page.wait_for_function("window.remoteFrameRendered === true")
                expect(wait).to_be_hidden()
                expect(play).to_be_visible()
                page.evaluate("window.fixture.allowAudio()")
                play.click()
                expect(play).to_be_hidden()
                page.evaluate("window.fixture.end()")
                expect(page.locator("#media")).to_be_hidden()
                assert page.locator("#remote, #remote-audio").evaluate_all("players => players.every(p => p.srcObject === null)")
                assert not page_errors
                browser.close()
        finally:
            server.shutdown()
