import assert from "node:assert/strict";
import test from "node:test";
import { BrowserPhone, iceReady, iceGrace } from "../src/browser-phone.js";

const site = "33333333-3333-4333-8333-333333333333";
const direct = `wss://${site}.sip.simson.architechlabs.in:7443/`;
const secure = "wss://api-simson.architechlabs.in/sip/browser";
const line = { siteId: site, realm: `${site}.sip.simson.architechlabs.in`, registrationRealm: `${site}.sip.simson.architechlabs.in`,
  extension: "201", websocket: direct, websocketFallback: secure, relay: "" };

const host = "a=candidate:1 1 udp 2130706431 192.168.4.1 50000 typ host\r\n";
const routed = "a=candidate:2 1 udp 1694498815 203.0.113.1 50000 typ srflx raddr 0.0.0.0 rport 0\r\n";
const relay = "a=candidate:3 1 udp 41885439 203.0.113.9 50000 typ relay raddr 0.0.0.0 rport 0\r\n";
const audio = "m=audio 9 UDP/TLS/RTP/SAVPF 0\r\n";
const video = "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n";

function memoryStorage(t, values = {}) {
  const data = new Map(Object.entries(values));
  globalThis.localStorage = { getItem: (key) => data.get(key) ?? null, setItem: (key, value) => data.set(key, value) };
  t.after(() => { delete globalThis.localStorage; });
  return data;
}

test("a call is sent as soon as every media line has a public route", () => {
  assert.equal(iceReady("v=0\r\n" + audio + host), false);
  assert.equal(iceReady("v=0\r\n" + audio + host + routed), true);
  assert.equal(iceReady("v=0\r\n" + audio + routed + video + host), false, "video still needs its own route");
  assert.equal(iceReady("v=0\r\n" + audio + routed + video + routed), true);
  assert.equal(iceReady("v=0\r\n" + audio + routed + "m=video 0 UDP/TLS/RTP/SAVPF 96\r\n"), true, "a refused line is ignored");
  assert.equal(iceReady("v=0\r\n" + audio + routed + "a=group:BUNDLE 0 1\r\n" + "m=video 9 UDP/TLS/RTP/SAVPF 96\r\na=bundle-only\r\n"), true);
  assert.equal(iceReady("v=0\r\n"), false);
});

test("a configured relay gets a short head start before the call is sent", () => {
  const servers = [{ urls: ["turn:turn.example.net:3478"] }];
  assert.ok(iceGrace(audio + routed, servers) > iceGrace(audio + routed + relay, servers));
  assert.equal(iceGrace(audio + routed, []), iceGrace(audio + routed + relay, servers));
  assert.ok(iceGrace(audio + routed, servers) <= 800);
});

test("the last route that worked is tried first the next time", (t) => {
  memoryStorage(t);
  const first = new BrowserPhone(line, () => {});
  assert.equal(first.websocket, secure);
  first.websocket = direct;
  first.ua = { isConnected: () => true };
  first.registrationAccepted();
  assert.equal(new BrowserPhone(line, () => {}).websocket, direct);
  assert.equal(new BrowserPhone({ ...line, siteId: "44444444-4444-4444-8444-444444444444", realm: "other.example.net" }, () => {}).websocket, secure);
});

test("an unknown remembered route is ignored", (t) => {
  memoryStorage(t, { [`simson.route:${line.realm}`]: "wss://attacker.example.net/" });
  assert.equal(new BrowserPhone(line, () => {}).websocket, secure);
});

test("reopening the app replaces a silent socket within three seconds", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1_000_000 });
  const phone = new BrowserPhone(line, () => {});
  phone.connection = "ready";
  phone.lastAccepted = Date.now();
  phone.ua = { isConnected: () => true };
  let registers = 0;
  phone.registerer = { waiting: false, register: async () => { registers += 1; phone.registerer.waiting = true; } };
  const reconnects = [];
  phone.reconnect = (immediate) => reconnects.push({ immediate, replace: phone.replaceAgent });
  phone.wentHidden();
  t.mock.timers.tick(4_000);
  phone.resumeNetwork();
  assert.equal(registers, 0, "a glance away does not cost a request");
  phone.wentHidden();
  t.mock.timers.tick(15_000);
  phone.resumeNetwork();
  assert.equal(registers, 1);
  await Promise.resolve();
  t.mock.timers.tick(3_000);
  assert.deepEqual(reconnects, [{ immediate: true, replace: true }]);
});

test("a healthy socket survives the reopen check, and a live call is never replaced", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1_000_000 });
  const phone = new BrowserPhone(line, () => {});
  phone.connection = "ready";
  phone.lastAccepted = Date.now();
  phone.ua = { isConnected: () => true };
  phone.registerer = { waiting: false, register: async () => {} };
  let reconnects = 0;
  phone.reconnect = () => { reconnects += 1; };
  phone.wentHidden();
  t.mock.timers.tick(15_000);
  phone.resumeNetwork();
  phone.registrationAccepted();
  t.mock.timers.tick(5_000);
  assert.equal(reconnects, 0);
  phone.wentHidden();
  t.mock.timers.tick(15_000);
  phone.call = { phase: "active", session: {} };
  phone.resumeNetwork();
  t.mock.timers.tick(5_000);
  assert.equal(reconnects, 0);
});

test("the first retry is quick and reopening clears the backoff", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1_000_000 });
  t.mock.method(Math, "random", () => 0);
  const phone = new BrowserPhone({ ...line, websocketFallback: "" }, () => {});
  let attempts = 0;
  phone.ua = { isConnected: () => false, reconnect: async () => { attempts += 1; } };
  phone.reconnect();
  t.mock.timers.tick(300);
  assert.equal(attempts, 1);
  phone.retry = 5;
  phone.reconnectRunning = false;
  phone.reconnect();
  phone.resumeNetwork();
  t.mock.timers.tick(1);
  assert.equal(attempts, 2);
  assert.equal(phone.retry, 1);
});

test("a call that arrives while the line is still settling rings", () => {
  const phone = new BrowserPhone(line, () => {});
  phone.connection = "reconnecting";
  let rejected = 0;
  let bound = 0;
  phone.bind = () => { bound += 1; };
  const invitation = { body: "v=0\r\n" + audio, remoteIdentity: { uri: { user: "202" }, displayName: "Door" }, reject: async () => { rejected += 1; } };
  phone.incoming(invitation);
  assert.deepEqual([bound, rejected], [1, 0]);
  phone.call = {};
  phone.incoming(invitation);
  assert.deepEqual([bound, rejected], [1, 1]);
});

test("a line made a moment ago waits for the voice server instead of asking for a password", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1_000 });
  memoryStorage(t);
  const seen = [];
  const phone = new BrowserPhone(line, (snapshot) => seen.push(snapshot), [], false, true);
  phone.ua = { isConnected: () => true };
  phone.registerer = {};
  phone.close = (message) => { phone.closed = true; seen.push({ closed: message }); };
  for (let i = 0; i < 5; i += 1) {
    phone.registrationRejected(403);
    clearTimeout(phone.timer);
    phone.timer = undefined;
  }
  assert.equal(phone.closed, false);
  assert.equal(seen.at(-1).connection, "connecting");
  assert.match(seen.at(-1).message, /Preparing your new line/);
  t.mock.timers.tick(91_000);
  phone.registrationRejected(403);
  assert.equal(phone.closed, true, "after the grace period a refusal is real");
  assert.equal(phone.rejected, true);
});

test("each call uses the newest relay, and STUN is not asked twice", () => {
  const phone = new BrowserPhone(line, () => {});
  assert.equal(phone.iceServers.length, 1);
  phone.setIceServers([{ urls: ["stun:stun.fixture.invalid:3478"] }, { urls: ["turn:turn.fixture.invalid:3478"], username: "u", credential: "c" }]);
  assert.deepEqual(phone.iceServers.map(({ urls }) => urls[0]), ["stun:stun.fixture.invalid:3478", "turn:turn.fixture.invalid:3478"]);
});

test("the media report tells a relay from a direct route and counts losses", async () => {
  const phone = new BrowserPhone(line, () => {});
  assert.equal(await phone.mediaReport(), null);
  const reports = new Map([
    ["p", { type: "candidate-pair", nominated: true, state: "succeeded", localCandidateId: "l", currentRoundTripTime: 0.231 }],
    ["l", { id: "l", type: "local-candidate", candidateType: "relay" }],
    ["v", { type: "inbound-rtp", kind: "video", packetsReceived: 90, packetsLost: 10, frameWidth: 1280, frameHeight: 720 }],
  ]);
  phone.call = { session: { sessionDescriptionHandler: { peerConnection: { getStats: async () => reports } } } };
  assert.deepEqual(await phone.mediaReport(), { route: "relay", delay: 231, video: "1280 × 720", videoPackets: 90, videoLoss: 10, audioLoss: 0 });
});

test("a lost first reply is retried after five seconds, a slow server gets longer", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1_000_000 });
  const phone = new BrowserPhone(line, () => {});
  const registerer = { waiting: true, state: "Initial" };
  phone.registerer = registerer;
  let reconnects = 0;
  phone.reconnect = () => { reconnects += 1; phone.retry += 1; };
  phone.awaitReply(registerer, true);
  t.mock.timers.tick(4_900);
  assert.equal(reconnects, 0);
  t.mock.timers.tick(200);
  assert.equal(reconnects, 1);
  assert.equal(phone.replaceAgent, true, "the silent socket is replaced");
  phone.awaitReply(registerer, true);
  t.mock.timers.tick(11_000);
  assert.equal(reconnects, 1);
  t.mock.timers.tick(1_500);
  assert.equal(reconnects, 2);
});

test("an answered registration is not retried", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1_000_000 });
  const phone = new BrowserPhone(line, () => {});
  const registerer = { waiting: true, state: "Initial" };
  phone.registerer = registerer;
  let reconnects = 0;
  phone.reconnect = () => { reconnects += 1; };
  phone.awaitReply(registerer, true);
  Object.assign(registerer, { waiting: false, state: "Registered" });
  phone.awaitReply(registerer, false);
  await Promise.resolve();
  t.mock.timers.tick(30_000);
  assert.equal(reconnects, 0);
});
