// This phone, tablet or browser as a Simson line of its own.
//
// Home Assistant asks Simson for an extension that belongs to this device and
// passes on a password that only this browser can open. Nobody types anything.

const encoder = new TextEncoder();
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const startKey = "simson.start";
const memory = new Map();

function read(key) {
  try { return localStorage.getItem(key) ?? memory.get(key) ?? null; } catch { return memory.get(key) ?? null; }
}
function write(key, value) {
  memory.set(key, value);
  try { localStorage.setItem(key, value); } catch { /* The choice lasts until the page closes. */ }
}
function forget(key) {
  memory.delete(key);
  try { localStorage.removeItem(key); } catch { /* Nothing was stored. */ }
}

// One id per Home Assistant user, so two people who share a tablet keep their own lines.
export function deviceId(userId, create = false) {
  const key = `simson.device:${userId}`;
  const known = read(key);
  if (known && uuid.test(known)) return known;
  if (!create) return null;
  const made = crypto.randomUUID();
  write(key, made);
  return made;
}

export function deviceName(agent = navigator.userAgent, touch = navigator.maxTouchPoints ?? 0) {
  const device = /iPhone/.test(agent) ? "iPhone" : /iPad/.test(agent) || /Macintosh/.test(agent) && touch > 1 ? "iPad" :
    /Android/.test(agent) ? (/Mobile/.test(agent) ? "Android phone" : "Android tablet") :
    /Windows/.test(agent) ? "Windows computer" : /Macintosh/.test(agent) ? "Mac" : /CrOS/.test(agent) ? "Chromebook" : /Linux/.test(agent) ? "Linux computer" : "Browser";
  const app = /Home Assistant|HomeAssistant/.test(agent) ? "" : /Edg\//.test(agent) ? "Edge" : /Firefox\//.test(agent) ? "Firefox" :
    /Chrome\/|CriOS\//.test(agent) ? "Chrome" : /Safari\//.test(agent) ? "Safari" : "";
  return app ? `${device}, ${app}` : device;
}

// Ask for everything a call needs in one tap, so no question interrupts a call.
// Call this straight from the tap: browsers ignore requests that come later.
export async function askPermissions({ camera = true } = {}) {
  const notifications = globalThis.Notification?.permission === "default"
    ? Promise.resolve(Notification.requestPermission()).catch(() => "default")
    : Promise.resolve(globalThis.Notification?.permission ?? "unsupported");
  const open = async (constraints) => {
    const stream = await navigator.mediaDevices.getUserMedia(constraints);
    stream.getTracks().forEach((track) => track.stop());
  };
  const result = { microphone: "granted", camera: camera ? "granted" : "unused", notifications: "default" };
  if (!navigator.mediaDevices?.getUserMedia) return { ...result, microphone: "unsupported", camera: "unsupported", notifications: await notifications };
  try {
    await open({ audio: true, video: camera });
  } catch {
    // Refused or missing. Find out about the microphone alone, because calls work without a camera.
    if (camera) result.camera = "denied";
    try { await open({ audio: true, video: false }); }
    catch (error) { result.microphone = error?.name === "NotFoundError" ? "missing" : "denied"; }
  }
  result.notifications = await notifications;
  return result;
}

const encode = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

function decode(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9_-]+$/.test(value) || value.length > 2048) throw new Error("Simson sent an unreadable password.");
  return Uint8Array.from(atob(value.replace(/-/g, "+").replace(/_/g, "/")), (character) => character.charCodeAt(0));
}

export async function openCredential(privateKey, credential, context) {
  const envelope = credential?.credential_envelope;
  if (envelope?.algorithm !== "P256-HKDF-SHA256-AES256GCM" || envelope.associated_data !== `${context}:${credential.revision}`) {
    throw new Error("Simson sent a password for another device. Try again.");
  }
  const associated = encoder.encode(envelope.associated_data);
  const publicKey = await crypto.subtle.importKey("raw", decode(envelope.ephemeral_public_key), { name: "ECDH", namedCurve: "P-256" }, false, []);
  const shared = await crypto.subtle.deriveBits({ name: "ECDH", public: publicKey }, privateKey, 256);
  const material = await crypto.subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey({ name: "HKDF", hash: "SHA-256", salt: await crypto.subtle.digest("SHA-256", associated),
    info: encoder.encode("simson/sip-credential/one-time/v1") }, material, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  const clear = await crypto.subtle.decrypt({ name: "AES-GCM", iv: decode(envelope.nonce), additionalData: associated }, key, decode(envelope.ciphertext));
  return new TextDecoder("utf-8", { fatal: true }).decode(clear);
}

// Get this device's extension and a new password. Safe to repeat.
export async function connectDevice(connection, entryId, userId, path = location.pathname) {
  const keys = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, false, ["deriveBits"]);
  const device = deviceId(userId, true);
  const result = await connection.sendMessagePromise({ type: "simson/connect_line", config_entry_id: entryId, device_id: device, name: deviceName(),
    public_key: encode(await crypto.subtle.exportKey("raw", keys.publicKey)), path });
  const context = `simson:sip-credential:v1:${result.tenant_id}:${result.site_id}:${result.line.endpoint_id}`;
  return { extension: result.line.extension, password: await openCredential(keys.privateKey, result.credential, context) };
}

export async function releaseDevice(connection, entryId, userId) {
  const device = deviceId(userId);
  if (device) await connection.sendMessagePromise({ type: "simson/release_line", config_entry_id: entryId, device_id: device });
}

// The last working phone of this browser, without its password. It lets the phone
// connect and appear while Home Assistant is still loading.
export function rememberStart(userId, config) {
  if (!userId || !config) return;
  const value = JSON.stringify({ user: userId, config });
  if (read(startKey) !== value) write(startKey, value);
}
export function savedStart() {
  try {
    const value = JSON.parse(read(startKey) || "null");
    return value?.user && value.config?.extension ? value : null;
  } catch { return null; }
}
export function forgetStart() { forget(startKey); }

// A device line repairs itself after its password stopped working, but not in a loop.
export function mayRepair(userId, now = Date.now()) {
  const key = `simson.repaired:${userId}`;
  if (now - Number(read(key) || 0) < 600_000) return false;
  write(key, String(now));
  return true;
}
