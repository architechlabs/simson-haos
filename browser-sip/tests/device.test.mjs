import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import test from "node:test";

globalThis.localStorage ??= undefined;
const stored = new Map();
Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
  getItem: (key) => stored.get(key) ?? null, setItem: (key, value) => stored.set(key, String(value)), removeItem: (key) => stored.delete(key),
} });
globalThis.location = { pathname: "/lovelace/home", origin: "https://home.fixture.invalid" };
const device = await import("../../custom_components/simson/www/device.js");

const encode = (bytes) => Buffer.from(bytes).toString("base64url");
async function seal(publicKey, password, context, revision = 3) {
  const { subtle } = webcrypto;
  const associated = new TextEncoder().encode(`${context}:${revision}`);
  const sender = await subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]);
  const receiver = await subtle.importKey("raw", Buffer.from(publicKey, "base64url"), { name: "ECDH", namedCurve: "P-256" }, false, []);
  const shared = await subtle.deriveBits({ name: "ECDH", public: receiver }, sender.privateKey, 256);
  const material = await subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
  const key = await subtle.deriveKey({ name: "HKDF", hash: "SHA-256", salt: await subtle.digest("SHA-256", associated),
    info: new TextEncoder().encode("simson/sip-credential/one-time/v1") }, material, { name: "AES-GCM", length: 256 }, false, ["encrypt"]);
  const nonce = webcrypto.getRandomValues(new Uint8Array(12));
  return { revision, credential_envelope: { algorithm: "P256-HKDF-SHA256-AES256GCM", associated_data: `${context}:${revision}`,
    ephemeral_public_key: encode(await subtle.exportKey("raw", sender.publicKey)), nonce: encode(nonce),
    ciphertext: encode(await subtle.encrypt({ name: "AES-GCM", iv: nonce, additionalData: associated }, key, new TextEncoder().encode(password))) } };
}

test("one tap gives this device its own line and a password only it can read", async () => {
  const sent = [];
  const connection = { async sendMessagePromise(message) {
    sent.push(message);
    const context = "simson:sip-credential:v1:tenant:site:endpoint";
    return { tenant_id: "tenant", site_id: "site", line: { endpoint_id: "endpoint", extension: "2005" }, credential: await seal(message.public_key, "a long password", context) };
  } };
  const first = await device.connectDevice(connection, "entry", "anna");
  assert.deepEqual(first, { extension: "2005", password: "a long password" });
  await device.connectDevice(connection, "entry", "anna");
  await device.connectDevice(connection, "entry", "ben");
  assert.equal(sent[0].type, "simson/connect_line");
  assert.equal(sent[0].path, "/lovelace/home");
  assert.equal(sent[0].public_key.length, 87);
  assert.equal(sent[0].device_id, sent[1].device_id, "a device keeps its line");
  assert.notEqual(sent[0].public_key, sent[1].public_key);
  assert.notEqual(sent[0].device_id, sent[2].device_id, "another person on this device gets another line");
});

test("a password sealed for another line is refused", async () => {
  const connection = { sendMessagePromise: async (message) => ({ tenant_id: "tenant", site_id: "site", line: { endpoint_id: "mine", extension: "2005" },
    credential: await seal(message.public_key, "a long password", "simson:sip-credential:v1:tenant:site:other") }) };
  await assert.rejects(device.connectDevice(connection, "entry", "anna"), /another device/);
});

test("devices get names that people recognize", () => {
  assert.equal(device.deviceName("Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) Home Assistant/2026.12", 5), "iPhone");
  assert.equal(device.deviceName("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/18.0 Safari/605.1", 5), "iPad, Safari");
  assert.equal(device.deviceName("Mozilla/5.0 (Linux; Android 15; SM-X200) Chrome/140.0 Safari/537.36", 5), "Android tablet, Chrome");
  assert.equal(device.deviceName("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0 Safari/537.36 Edg/140.0", 0), "Windows computer, Edge");
});

function media(handler) {
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { userAgent: "", mediaDevices: { getUserMedia: handler } } });
}

test("permissions are asked together, and a missing camera still allows calls", async () => {
  const asked = [];
  let stopped = 0;
  const stream = { getTracks: () => [{ stop: () => { stopped += 1; } }] };
  globalThis.Notification = { permission: "default", requestPermission: async () => { asked.push("notifications"); return "granted"; } };
  media(async (constraints) => { asked.push(constraints); if (constraints.video) throw Object.assign(new Error(), { name: "NotFoundError" }); return stream; });
  assert.deepEqual(await device.askPermissions(), { microphone: "granted", camera: "denied", notifications: "granted" });
  assert.equal(asked[0], "notifications", "the notification question belongs to the same tap");
  assert.equal(stopped, 1, "the microphone is released again");
  media(async () => { throw Object.assign(new Error(), { name: "NotAllowedError" }); });
  assert.equal((await device.askPermissions()).microphone, "denied");
  delete globalThis.Notification;
});

test("a broken line repairs itself at most every ten minutes", () => {
  assert.equal(device.mayRepair("anna", 1_000_000), true);
  assert.equal(device.mayRepair("anna", 1_500_000), false);
  assert.equal(device.mayRepair("anna", 1_700_000), true);
});

test("the quick start never keeps a password and survives damaged storage", () => {
  device.rememberStart("anna", { extension: "2005", realm: "voice.fixture.invalid" });
  assert.equal(device.savedStart().config.extension, "2005");
  assert.ok(![...stored.values()].some((value) => value.includes("password")));
  stored.set("simson.start", "{broken");
  assert.equal(device.savedStart(), null);
});
