import assert from "node:assert/strict";
import test from "node:test";
import { joinSession } from "../src/session.js";
import { BrowserPhone } from "../src/browser-phone.js";

globalThis.location = { origin: "https://home.fixture.invalid" };
const line = { realm: "voice.fixture.invalid", extension: "201", websocket: "wss://voice.fixture.invalid:7443/", relay: "" };

test("managed lines start on HTTPS port 443 and fall back to the direct listener", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  t.mock.method(Math, "random", () => 0);
  const managed = { ...line, websocketFallback: "wss://api-simson.architechlabs.in/sip/browser" };
  const phone = new BrowserPhone(managed, () => {});
  assert.equal(phone.websocket, managed.websocketFallback);
  assert.equal(new BrowserPhone(line, () => {}).websocket, line.websocket);
  phone.transportFailed = true;
  const attempted = [];
  phone.startAgent = async () => { attempted.push(phone.websocket); };
  phone.reconnect();
  t.mock.timers.tick(1_000);
  await Promise.resolve();
  assert.deepEqual(attempted, [line.websocket]);
});

test("incoming video distinguishes negotiation, packet delivery, and decoding", async () => {
  const phone = new BrowserPhone(line, () => {});
  const video = { receiver: { track: { kind: "video" } }, currentDirection: "sendonly" };
  const stats = new Map([["audio", { type: "inbound-rtp", kind: "audio", packetsReceived: 20 }]]);
  const peerConnection = { getTransceivers: () => [video], getStats: async () => stats };
  phone.call = { session: { sessionDescriptionHandler: { peerConnection } } };
  assert.equal(await phone.incomingVideoState(), "unnegotiated");
  video.currentDirection = "recvonly";
  assert.equal(await phone.incomingVideoState(), "no-packets");
  const inbound = { type: "inbound-rtp", kind: "video", packetsReceived: 10, framesDecoded: 0 };
  stats.set("video", inbound);
  assert.equal(await phone.incomingVideoState(), "no-frames");
  inbound.framesDecoded = 1;
  assert.equal(await phone.incomingVideoState(), "decoded");
});

test("a rejected renewal gets one fresh-transport retry before asking for credentials", () => {
  const phone = new BrowserPhone(line, () => {});
  phone.ua = { isConnected: () => true };
  phone.registerer = {};
  let retries = 0;
  let message;
  phone.reconnect = () => { retries += 1; };
  phone.close = (reason) => { message = reason; };
  phone.registrationAccepted();
  phone.registrationRejected(403);
  assert.equal(retries, 1);
  assert.equal(phone.replaceTransport, true);
  assert.equal(message, undefined);
  phone.registrationRejected(403);
  assert.equal(retries, 1);
  assert.match(message, /Try your current SIP password first/);
});

test("a stalled registration replaces its agent and continues despite a stale WebView network flag", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  t.mock.method(Math, "random", () => 0);
  Object.defineProperty(navigator, "onLine", { value: false, configurable: true });
  t.after(() => { delete navigator.onLine; });
  const phone = new BrowserPhone(line, () => {});
  const steps = [];
  phone.ua = {
    transport: { disconnect: async () => { steps.push("disconnect"); } },
    stop: async () => { steps.push("stop"); },
  };
  phone.startAgent = async () => { steps.push("start"); };
  phone.replaceAgent = true;
  phone.reconnect();
  assert.equal(phone.connection, "reconnecting");
  t.mock.timers.tick(1_000);
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
  assert.deepEqual(steps, ["disconnect", "stop", "start"]);
  assert.equal(phone.replaceAgent, false);
});

test("a failed direct socket retries on the managed HTTPS signaling listener", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  t.mock.method(Math, "random", () => 0);
  const websocketFallback = "wss://api-simson.architechlabs.in/sip/browser";
  const phone = new BrowserPhone({ ...line, websocketFallback }, () => {});
  phone.websocket = line.websocket;
  phone.ua = { transport: { disconnect: async () => {} }, stop: async () => {} };
  phone.transportFailed = true;
  const attempted = [];
  phone.startAgent = async () => { attempted.push(phone.websocket); };
  phone.reconnect();
  t.mock.timers.tick(1_000);
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
  assert.deepEqual(attempted, [websocketFallback]);
  assert.equal(phone.config.websocket, line.websocket);
});

test("split cards share one call, with one controller and one media player", (t) => {
  const dock = new Map();
  const joins = [];
  t.after(() => { for (const join of joins) join.leave(); });
  for (const view of ["dialer", "contacts", "controls", "video"]) {
    const join = joinSession({ ...line, title: view }, view,
      (snapshot, layout) => dock.set(view, { snapshot, ...layout }));
    joins.push(join);
  }
  const group = joins[0].group;
  assert.ok(joins.every((join) => join.group === group));
  assert.ok(dock.get("controls").primary);
  assert.ok(dock.get("video").media);
  assert.equal([...dock.values()].filter((view) => view.primary || view.media).length, 2);
  group.camera(true);
  group.report("Shared call state");
  assert.ok([...dock.values()].every((view) => view.shareCamera && view.snapshot.message === "Shared call state"));
  joins.pop().leave();
  assert.ok(dock.get("controls").media, "call controls take over playback when the video card is removed");
  assert.throws(() => joinSession({ ...line, websocket: "wss://voice.fixture.invalid:7444/" }, "combined", () => {}));
});

test("navigation keeps an opted-in SIP session scoped to its location", async () => {
  const retained = { ...line, extension: "202", keepConnected: true };
  const first = joinSession(retained, "combined", () => {});
  let closed = 0;
  first.group.phone = { close: () => { closed += 1; } };
  first.leave();
  await new Promise((resolve) => setTimeout(resolve, 400));

  const next = joinSession(retained, "combined", () => {});
  const regular = joinSession({ ...retained, keepConnected: false }, "dialer", () => {});
  const other = joinSession({ ...retained, realm: "other.fixture.invalid" }, "combined", () => {});
  assert.equal(next.group, first.group);
  assert.notEqual(next.group, other.group);
  assert.equal(closed, 0);

  next.leave();
  regular.leave();
  other.leave();
  await new Promise((resolve) => setTimeout(resolve, 400));
  assert.equal(closed, 1);
});

test("the dashboard popup takes over call controls and playback after navigation", (t) => {
  const layout = new Map();
  const joins = ["popup", "combined", "video"].map(view =>
    joinSession({ ...line, extension: "207" }, view, (_state, access) => layout.set(view, access)));
  t.after(() => joins.forEach(join => join.leave()));
  assert.equal(layout.get("popup").primary, false);
  assert.equal(layout.get("combined").primary, true);
  assert.equal(layout.get("video").media, true);
  joins[2].leave();
  joins[1].leave();
  assert.equal(layout.get("popup").primary, true);
  assert.equal(layout.get("popup").media, true);
});

test("the remembered phone starts before any card and the first card takes it over", async () => {
  const { startEarly } = await import("../src/session.js");
  const early = startEarly({ ...line, extension: "209", keepConnected: true }, JSON.stringify(["anna"]));
  let closed = 0;
  early.group.phone = { close: () => { closed += 1; } };
  const card = joinSession({ ...line, extension: "209", keepConnected: true }, "popup", () => {}, JSON.stringify(["anna"]));
  assert.equal(card.group, early.group);
  assert.equal(card.group.held, false);
  early.drop();
  await new Promise((resolve) => setTimeout(resolve, 400));
  assert.equal(closed, 0, "a card is using it");
  card.leave();
  await card.group.disconnect();

  const stranger = startEarly({ ...line, extension: "210", keepConnected: true }, JSON.stringify(["ben"]));
  stranger.group.phone = { close: () => { closed += 1; } };
  stranger.drop();
  await new Promise((resolve) => setTimeout(resolve, 400));
  assert.equal(closed, 2, "a phone nobody confirmed is closed");
});

test("relay addresses reach a running phone and a failed lookup changes nothing", async () => {
  const joined = joinSession({ ...line, extension: "211" }, "combined", () => {});
  const given = [];
  joined.group.phone = { close() {}, setIceServers: (servers) => given.push(servers) };
  joined.group.useIce(async () => { throw new Error("offline"); });
  await new Promise((resolve) => setTimeout(resolve, 5));
  assert.equal(given.length, 0);
  joined.group.useIce(async () => ({ ice_servers: [{ urls: ["turn:relay"] }] }));
  await new Promise((resolve) => setTimeout(resolve, 5));
  assert.deepEqual(given, [[{ urls: ["turn:relay"] }]]);
  joined.group.useIce(async () => { given.push("again"); return {}; });
  assert.equal(given.length, 1, "fresh addresses are not asked for again");
  joined.leave();
  await joined.group.disconnect();
});
