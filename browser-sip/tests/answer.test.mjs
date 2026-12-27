import assert from "node:assert/strict";
import test from "node:test";
import { BrowserPhone, answerDelay, asksToTalk } from "../src/browser-phone.js";

globalThis.location = { origin: "https://home.fixture.invalid" };
const line = { realm: "voice.fixture.invalid", extension: "201", websocket: "wss://voice.fixture.invalid:7443/", relay: "" };

const notify = (event, callId) => ["NOTIFY sip:201@df7jal23ls0d.invalid;transport=ws SIP/2.0", `Call-ID: ${callId}`, `Event: ${event}`, "Content-Length: 0", "", ""].join("\r\n");

const invitation = (headers = {}) => {
  const accepted = [];
  return {
    accepted,
    body: "",
    remoteIdentity: { uri: { user: "1040" }, displayName: "Hall" },
    request: { callId: "abc@voice", getHeader: (name) => headers[name] },
    stateChange: { addListener() {} },
    accept: async (options) => { accepted.push(options); },
    reject: async () => {},
  };
};

test("the voice server's auto answer header is understood", () => {
  assert.equal(answerDelay({ getHeader: () => "<sip:simson>;answer-after=0" }), 0);
  assert.equal(answerDelay({ getHeader: () => "<sip:simson>; answer-after = 3" }), 3);
  assert.equal(answerDelay({ getHeader: () => "<sip:simson>;purpose=icon" }), null);
  assert.equal(answerDelay({ getHeader: () => undefined }), null);
  assert.equal(answerDelay(undefined), null);
});

test("only a talk notice for the ringing call picks up", () => {
  assert.equal(asksToTalk(notify("talk", "abc@voice"), "abc@voice"), true);
  assert.equal(asksToTalk(notify("talk", "other"), "abc@voice"), false);
  assert.equal(asksToTalk(notify("hold", "abc@voice"), "abc@voice"), false);
  assert.equal(asksToTalk(notify("talk", "abc@voice"), undefined), false);
  assert.equal(asksToTalk(notify("talk", "abc@voice").replace("NOTIFY", "INFO"), "abc@voice"), false);
});

test("a line asked to answer picks up by itself after the asked delay, without the camera", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const phone = new BrowserPhone(line, () => {});
  const call = invitation({ "Call-Info": "<sip:simson>;answer-after=2" });
  phone.incoming(call);
  assert.equal(phone.call.phase, "incoming");
  t.mock.timers.tick(1_999);
  assert.equal(call.accepted.length, 0);
  t.mock.timers.tick(1);
  await Promise.resolve();
  assert.equal(call.accepted.length, 1);
  assert.equal(call.accepted[0].sessionDescriptionHandlerOptions.constraints.video, false);
});

test("an ordinary call rings until a person answers", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const phone = new BrowserPhone(line, () => {});
  const call = invitation();
  phone.incoming(call);
  t.mock.timers.tick(60_000);
  assert.equal(call.accepted.length, 0);
});

test("a talk notice on the connection picks up the ringing call and still reaches the SIP stack", async () => {
  const phone = new BrowserPhone(line, () => {});
  const seen = [];
  const transport = { onMessage: (message) => seen.push(message) };
  phone.listenForAnswer(transport);
  const call = invitation();
  phone.incoming(call);
  transport.onMessage(notify("talk", "someone-else"));
  assert.equal(call.accepted.length, 0);
  transport.onMessage(notify("talk", "abc@voice"));
  await Promise.resolve();
  assert.equal(call.accepted.length, 1);
  assert.equal(seen.length, 2);
});
