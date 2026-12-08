"""Exercise the card's media players without registering phones or making SIP calls."""

from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading

import pytest
from playwright.sync_api import expect, sync_playwright

from browser_native import BUNDLE, Handler


def test_popup_stays_hidden_until_a_call_needs_controls():
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(BUNDLE))) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.evaluate("""async () => {
                    await customElements.whenDefined('simson-v2-call-popup');
                    const popup = document.createElement('simson-v2-call-popup');
                    popup.setConfig({realm: 'voice.fixture.invalid', websocket: 'wss://voice.fixture.invalid:17443',
                        extension: '1040'});
                    document.querySelector('main').append(popup);
                }""")
                expect(page.locator("simson-v2-call-popup")).to_be_hidden()
                page.locator("simson-v2-call-popup").evaluate("""card => card.render({
                    connection: "ready", call: {phase: "incoming", peer: "1042", callerName: "Reception"},
                })""")
                expect(page.get_by_text("Reception", exact=True)).to_be_visible()
                expect(page.get_by_role("button", name="Answer", exact=True)).to_be_visible()
                page.locator("simson-v2-call-popup").evaluate("""card => card.render({connection: "ready", call: null})""")
                expect(page.locator("simson-v2-call-popup")).to_be_hidden()
                browser.close()
        finally:
            server.shutdown()


@pytest.mark.parametrize("managed_line", [False, True])
def test_phone_recovers_when_its_first_websocket_cannot_register(managed_line):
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
                realm = f"{site}.sip.simson.architechlabs.in" if managed_line else "voice.fixture.invalid"
                direct = f"wss://{realm}:{7443 if managed_line else 17443}/"
                proxy = "wss://api-simson.architechlabs.in/sip/browser"

                def sip(socket):
                    connections.append(socket.url)
                    if not managed_line and len(connections) == 1:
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

                if managed_line:
                    # Managed lines try the HTTPS proxy first. Fail its TLS
                    # handshake locally to exercise the direct listener fallback.
                    page.add_init_script(f"""{{
                        const NativeWebSocket = window.WebSocket;
                        window.WebSocket = new Proxy(NativeWebSocket, {{ construct(target, [url, protocols]) {{
                            const match = url === '{proxy}';
                            if (match) window.blockedProxyAttempts = (window.blockedProxyAttempts || 0) + 1;
                            return new target(match ? 'wss://127.0.0.1:{server.server_port}/' : url, protocols);
                        }} }});
                    }}""")
                page.route_web_socket(direct, sip)
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.evaluate("""async (config) => {
                    await customElements.whenDefined('simson-v2-call-card');
                    const card = document.createElement('simson-v2-call-card');
                    card.setConfig(config);
                    document.querySelector('main').append(card);
                }""", {"realm": realm, "websocket": direct, "extension": "1040", "site_id": site if managed_line else ""})
                page.get_by_label("SIP password").fill("fixture_only_long_sip_password_1234567890")
                page.get_by_role("button", name="Connect", exact=True).click()
                expect(page.locator("#state")).to_have_text("Ready", timeout=20_000)
                assert connections == ([direct] if managed_line else [direct, direct])
                if managed_line:
                    assert page.evaluate("window.blockedProxyAttempts") == 1
                assert not page_errors
                browser.close()
        finally:
            server.shutdown()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_late_video_plays_while_audio_waits_for_user_interaction(engine):
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(BUNDLE))) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser_type = getattr(playwright, engine)
                if engine == "webkit" and not Path(browser_type.executable_path).exists():
                    pytest.skip("Playwright WebKit is not installed")
                browser = browser_type.launch()
                page = browser.new_page(viewport={"width": 375, "height": 720})
                page_errors = []
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}")
                if not page.evaluate("typeof HTMLCanvasElement.prototype.captureStream === 'function' && typeof AudioContext === 'function'"):
                    pytest.skip(f"{engine} runtime has no capture support for this fixture")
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
                    let videoAllowed = false;
                    HTMLMediaElement.prototype.play = function () {
                        if ((this.id === 'remote' && !videoAllowed) || (!this.muted && !audioAllowed)) {
                            return Promise.reject(new DOMException('User gesture required', 'NotAllowedError'));
                        }
                        return nativePlay.call(this);
                    };
                    const snapshot = {connection: 'ready', call: {phase: 'active', peer: '1042', video: true}, remote};
                    card.binding.group.phone = {incomingVideoState: async () => 'no-frames'};
                    card.render(snapshot);
                    const audio = card.el['remote-audio'].srcObject;
                    window.fixture = {
                        startVideo() {
                            let frame = 0;
                            setInterval(() => {
                                context.fillStyle = ++frame % 2 ? 'red' : 'blue';
                                context.fillRect(0, 0, 320, 180);
                            }, 60);
                            remote.addTrack(camera);
                            card.render(snapshot);
                            if (card.el.remote.srcObject.getAudioTracks().length || audio !== card.el['remote-audio'].srcObject ||
                                audio.getVideoTracks().length) throw new Error('Players must retain independent media tracks');
                            card.shadowRoot.querySelector('#remote').requestVideoFrameCallback(() => {
                                window.remoteFrameRendered = true;
                            });
                        },
                        unmuteVideo() { videoAllowed = true; camera.dispatchEvent(new Event('unmute')); },
                        allowAudio() { audioAllowed = true; },
                        end() { card.render({connection: 'ready', call: null}); },
                    };
                }""")
                wait = page.locator("#video-wait")
                expect(wait).to_have_text("Video packets are arriving, but this browser hasn’t decoded a frame.", timeout=12_000)
                play = page.get_by_role("button", name="Play call media")
                expect(play).to_be_visible()
                page.evaluate("window.fixture.startVideo()")
                page.evaluate("window.fixture.unmuteVideo()")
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
