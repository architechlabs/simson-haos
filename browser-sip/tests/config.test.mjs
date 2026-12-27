import assert from "node:assert/strict";
import test from "node:test";
import { dialDestination, extension, readConfig, sipDestination } from "../src/config.js";
import { BrowserPhone, browserIceServers, hasRoutedAudioCandidate, sipVideoCodecs, supportsVideo } from "../src/browser-phone.js";

const config = {
  realm: "office.sip.example.net",
  websocket: "wss://office.sip.example.net:7443",
  extension: 203,
  contacts: [
    { name: "Reception", extension: 201 },
    { name: "Door", extension: "202", video: true },
  ],
};

test("transfer sends only a configured shortcode and extension on an active call", () => {
  assert.equal(readConfig({ ...config, transfer_code: "*84" }).transferCode, "*84");
  assert.throws(() => readConfig({ ...config, transfer_code: "sip:84@elsewhere.example" }));
  const phone = new BrowserPhone(readConfig(config), () => {});
  let tones;
  assert.equal(phone.transferTo("*84", "201"), false);
  phone.call = {phase: "active", outgoing: true, session: { sessionDescriptionHandler: {sendDtmf: (input) => { tones = input; return true; }} }};
  assert.equal(phone.transferTo("*84", "203"), false);
  assert.equal(phone.transferTo("*84", "201"), true);
  assert.equal(tones, "*84201");
});

test("reads non-secret SIP settings and keeps contact destinations scoped to the realm", () => {
  const settings = readConfig(config);
  assert.equal(settings.websocket, "wss://office.sip.example.net:7443/");
  assert.equal(settings.extension, "203");
  assert.deepEqual(settings.contacts, [
    { name: "Reception", extension: "201", video: false },
    { name: "Door", extension: "202", video: true },
  ]);
});

test("only a managed site can use Simson's fixed fallback without changing its SIP realm", () => {
  const site_id = "33333333-3333-4333-8333-333333333333";
  const realm = `${site_id}.sip.simson.architechlabs.in`;
  const managed = { ...config, site_id, realm, websocket: `wss://${realm}:7443` };
  assert.equal(readConfig(managed).websocketFallback, "wss://api-simson.architechlabs.in/sip/browser");
  assert.equal(readConfig(managed).registrationRealm, realm);
  assert.equal(readConfig({ ...config, site_id }).websocketFallback, "");
  assert.equal(readConfig({ ...managed, site_id: "" }).websocketFallback, "");
  assert.throws(() => readConfig({ ...managed, websocket: "wss://another.example.net:7443" }));
});

test("rejects plaintext signaling, mismatched realms, injected SIP URIs and saved secrets", () => {
  for (const websocket of [
    "ws://office.sip.example.net:7443",
    "wss://another.example.net:7443",
    "wss://user:secret@office.sip.example.net",
    "wss://office.sip.example.net?credential=x",
    "wss://office.sip.example.net/#session",
  ]) assert.throws(() => readConfig({ ...config, websocket }));

  for (const number of ["sip:201@elsewhere.example.net", "+15551234567", "201;transport=tcp", 1.5, "0201"]) {
    assert.throws(() => extension(number));
  }
  for (const field of ["password", "sip_password", "ice_servers"]) {
    assert.throws(() => readConfig({ ...config, [field]: "fixture" }));
  }
  assert.throws(() => readConfig({ ...config, contacts: [{ extension: 203 }] }));
});

test("only a negotiated nonzero video m-line enables the incoming video controls", () => {
  assert.ok(supportsVideo("v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"));
  assert.equal(supportsVideo("v=0\r\nm=video 0 UDP/TLS/RTP/SAVPF 96\r\n"), false);
  assert.equal(supportsVideo(undefined), false);
});

test("offers packetization mode 1 constrained baseline before Safari's high-profile H.264", () => {
  const codec = (profile, mode) => ({
    mimeType: "video/H264", clockRate: 90_000, sdpFmtpLine: `level-asymmetry-allowed=1;packetization-mode=${mode};profile-level-id=${profile}`,
  });
  const high = codec("640c1f", 1);
  const baseline = codec("42e01f", 1);
  const baselineModeZero = codec("42e01f", 0);
  const rtx = { mimeType: "video/rtx", clockRate: 90_000 };
  const vp8 = { mimeType: "video/VP8", clockRate: 90_000 };
  assert.deepEqual(sipVideoCodecs([high, baselineModeZero, baseline, rtx, vp8]), [baseline, high, baselineModeZero, rtx]);
  assert.deepEqual(sipVideoCodecs([high, rtx]), [high, rtx]);
  assert.deepEqual(sipVideoCodecs([vp8, rtx]), []);
});

test("the managed browser sends a routable audio candidate on the first SIP offer", () => {
  const relay = { urls: "turns:relay.example.net:5349", username: "fixture", credential: "fixture" };
  assert.deepEqual(browserIceServers("site", [relay]), [{ urls: "stun:stun.cloudflare.com:3478" }, relay]);
  assert.deepEqual(browserIceServers("", [relay]), [relay]);
  const audio = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\n";
  const mdns = "a=candidate:1 1 udp 2130706431 browser.local 50000 typ host\r\n";
  assert.equal(hasRoutedAudioCandidate(audio + mdns), false);
  assert.equal(hasRoutedAudioCandidate(audio + "a=candidate:1 1 udp 2130706431 192.168.4.1 50000 typ host\r\n"), false);
  for (const type of ["host", "srflx", "relay"]) {
    const publicCandidate = `a=candidate:2 1 UDP 1694498815 203.0.113.1 50000 typ ${type}\r\n`;
    assert.equal(hasRoutedAudioCandidate(audio + mdns + publicCandidate), true);
    assert.equal(hasRoutedAudioCandidate(audio + mdns + "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n" + publicCandidate), false);
  }
});

test("routes local dial codes and prefixed outside calls without accepting injected SIP addresses", () => {
  assert.equal(dialDestination("201", "extension"), "201");
  assert.equal(dialDestination("*81", "route"), "*81");
  assert.equal(sipDestination(dialDestination("+15551234567", "outside", "*9")), "*9+15551234567");
  assert.equal(sipDestination(dialDestination("+919123456789", "outside", "*869250")), "*869250+919123456789");
  assert.equal(readConfig({ ...config, registration_realm: "s-pin.vipsy.in" }).registrationRealm, "s-pin.vipsy.in");
  assert.throws(() => readConfig({ ...config, registration_realm: "different.example.test" }));
  assert.deepEqual(readConfig({ ...config, outbound_routes: [
    { prefix: "*833", name: "WhatsApp" }, { prefix: "*859", name: "Airtel" },
  ] }).routes.map(({prefix}) => prefix), ["*833", "*859"]);
  assert.equal(sipDestination(dialDestination("00915551234567", "outside", "9")), "900915551234567");
  for (const text of ["+15551234567", "201@example.test", "201;user=phone", "201?x=y", "201\r\n", "#100"]) {
    assert.throws(() => sipDestination(text));
  }
  assert.throws(() => dialDestination("+15551234567", "outside"));
  assert.throws(() => dialDestination("*81", "extension"));
  assert.throws(() => dialDestination("+15551234567", "auto"));
  const contacts = [{ name: "Delivery", extension: "+15551234567", mode: "outside" }];
  assert.equal(readConfig({ ...config, gateway_prefix: "*9", contacts }).contacts[0].extension, "*9+15551234567");
  assert.throws(() => readConfig({ ...config, gateway_prefix: "*9", contacts: [{ ...contacts[0], video: true }] }));
});

test("people type names, extensions, codes and phone numbers in one field", async () => {
  const { planDial } = await import("../src/config.js");
  const phones = [{ number: "1201", name: "Front door" }, { number: "57654321", name: "Reception" }];
  const lines = [{ prefix: "9", name: "Office" }];
  for (const [typed, routes, kind, number] of [
    ["", lines, "empty", undefined], ["front DOOR", lines, "inside", "1201"], ["fro", lines, "name", undefined], ["1202", lines, "inside", "1202"],
    ["*81", lines, "inside", "*81"], ["+91 98765-43210", lines, "outside", "+919876543210"], ["0091 9876543210", lines, "outside", "+919876543210"],
    ["5765 4329", lines, "outside", "57654329"], ["57654321", lines, "inside", "57654321"], ["5765432", [], "inside", "5765432"],
  ]) {
    const plan = planDial(typed, phones, routes);
    assert.equal(plan.kind, kind, typed);
    assert.equal(plan.number, number, typed);
  }
});
