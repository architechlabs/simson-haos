import { forgetCredential, hasCredential, loadCredential, saveCredential } from "./browser-credential.js";

const sessions = new Map();
export const idleSnapshot = Object.freeze({ connection: "offline", call: null, message: "" });
let phoneModule;
let moduleFailures = 0;

function loadPhone() {
  if (!phoneModule) {
    const url = new URL("./chunks/browser-phone.js", import.meta.url);
    phoneModule = (moduleFailures ? import(url.href + "?retry=" + moduleFailures) : import("./browser-phone.js"))
      .catch((error) => {
        moduleFailures += 1;
        phoneModule = undefined;
        throw error;
      });
  }
  return phoneModule;
}

export function preparePhone() { void loadPhone().catch(() => {}); }

function lineKey(config) {
  return JSON.stringify([location.origin, config.registrationRealm ?? config.realm, config.extension]);
}

export function joinSession(config, view, listener, scope = "") {
  const key = JSON.stringify([lineKey(config), scope]);
  let group = sessions.get(key);
  if (group && (group.config.websocket !== config.websocket || group.config.relay !== config.relay)) {
    if (group.listeners.size) throw new Error("Use the same WebSocket and relay settings on cards that share an extension.");
    clearTimeout(group.releaseTimer);
    group.disconnect();
    group = null;
  }
  if (!group) {
    group = new SessionGroup(config, scope, () => { if (sessions.get(key) === group) sessions.delete(key); });
    sessions.set(key, group);
  }
  clearTimeout(group.releaseTimer);
  group.listeners.set(listener, { view, keepConnected: config.keepConnected === true });
  group.keepConnected = [...group.listeners.values()].some((participant) => participant.keepConnected);
  group.publish();
  void group.restore();
  return {
    group,
    leave() {
      group.listeners.delete(listener);
      if (group.listeners.size) {
        group.keepConnected = [...group.listeners.values()].some((participant) => participant.keepConnected);
        group.publish();
      } else group.releaseWhenIdle();
    },
  };
}

class SessionGroup {
  constructor(config, scope, remove) {
    this.config = config;
    this.scope = scope;
    this.remove = remove;
    this.listeners = new Map();
    this.snapshot = idleSnapshot;
    this.shareCamera = false;
    this.keepConnected = false;
  }

  releaseWhenIdle() {
    clearTimeout(this.releaseTimer);
    this.releaseTimer = setTimeout(() => {
      if (this.listeners.size) return;
      if (this.keepConnected && (this.phone || this.connectAttempt)) return;
      this.disconnect();
      this.remove();
    }, 350);
  }

  publish(snapshot = this.snapshot) {
    const previous = this.snapshot;
    snapshot = { ...snapshot, remembered: Boolean(this.remembered) };
    this.snapshot = snapshot;
    if (previous.connection !== snapshot.connection || previous.call?.phase !== snapshot.call?.phase ||
        previous.call?.muted !== snapshot.call?.muted) {
      globalThis.window?.dispatchEvent(new CustomEvent("simson:browser_call", { detail: Object.freeze({
        extension: this.config.extension, site_id: this.config.siteId || null,
        connection: snapshot.connection, phase: snapshot.call?.phase ?? null,
        video: snapshot.call?.video === true, muted: snapshot.call?.muted === true,
      }) }));
    }
    this.setRinging(snapshot.call?.phase === "incoming");
    const participants = [...this.listeners];
    const primary = participants.find(([, participant]) => participant.view === "controls") ??
      participants.find(([, participant]) => participant.view === "combined") ?? participants[0];
    const media = participants.find(([, participant]) => participant.view === "video") ?? primary;
    for (const [listener] of participants) {
      listener(snapshot, { primary: listener === primary?.[0], media: listener === media?.[0], shareCamera: this.shareCamera });
    }
  }

  report(message) { this.publish({ ...this.snapshot, message }); }

  camera(enabled) {
    if (this.shareCamera === enabled) return;
    this.shareCamera = enabled;
    this.publish();
  }

  async restore() {
    if (!this.scope || this.restoreAttempted || this.restorePending) return;
    this.restorePending = true;
    try {
      const saved = await hasCredential(this.scope);
      if (!this.listeners.size || this.stopping || this.phone || this.connectAttempt) return;
      this.restoreAttempted = true;
      if (!saved) return;
      this.remembered = true;
      preparePhone();
      await this.start(() => loadCredential(this.scope), { restored: true });
    } catch {
      this.restoreAttempted = true;
      this.report("The saved SIP login couldn’t be opened. Enter your current SIP password to reconnect.");
    } finally {
      this.restorePending = false;
    }
  }

  connect(password, iceServers, ring, remember = false) {
    if (!this.phone && !this.connectAttempt && !this.stopping && ring) this.enableRing();
    return this.start(async () => ({ password, iceServers, ring }), { remember });
  }

  async start(getCredential, options) {
    if (this.phone || this.connectAttempt || this.stopping) return;
    if (!globalThis.isSecureContext || !navigator.mediaDevices?.getUserMedia || !globalThis.RTCPeerConnection) {
      this.report("Open Home Assistant over HTTPS to use microphone and video.");
      return;
    }
    const attempt = { controller: new AbortController() };
    this.connectAttempt = attempt;
    this.publish({ ...idleSnapshot, connection: "connecting" });
    const run = async () => {
      if (this.connectAttempt !== attempt) return;
      try {
        const credential = await getCredential();
        if (this.connectAttempt !== attempt) return;
        if (!credential) {
          this.remembered = false;
          this.publish(idleSnapshot);
          return;
        }
        await this.openPhone(attempt, credential, options);
      } catch {
        if (this.connectAttempt === attempt) this.publish({ ...idleSnapshot, message: "The saved SIP login couldn’t be opened. Enter your current SIP password to reconnect." });
      } finally {
        if (this.connectAttempt === attempt) this.connectAttempt = null;
      }
    };
    // A Simson line has one registrar binding. Another tab must wait rather
    // than replace that binding with a different WebSocket contact.
    if (!this.config.keepConnected || !navigator.locks) return run();
    const name = `simson:phone:${lineKey(this.config)}`;
    const hold = async () => {
      const released = new Promise((resolve) => { attempt.release = resolve; });
      await run();
      if (this.activeAttempt === attempt || attempt.closing) await released;
    };
    try {
      await navigator.locks.request(name, { ifAvailable: true }, async (lock) => {
        if (lock) return hold();
        if (this.connectAttempt === attempt) this.publish({ ...idleSnapshot, connection: "waiting" });
      });
      if (this.connectAttempt === attempt) await navigator.locks.request(name, { signal: attempt.controller.signal }, hold);
    } catch {
      if (this.connectAttempt === attempt) {
        this.connectAttempt = null;
        this.publish({ ...idleSnapshot, message: "Couldn’t open this phone. Try connecting again." });
      }
    }
  }

  async openPhone(attempt, credential, { remember, restored }) {
    let BrowserPhone;
    try {
      ({ BrowserPhone } = await loadPhone());
    } catch {
      if (this.connectAttempt !== attempt) return;
      this.connectAttempt = null;
      this.releaseAudio();
      this.publish({ ...idleSnapshot, message: "The phone module could not load. Connect again to retry." });
      if (!this.listeners.size) this.releaseWhenIdle();
      return;
    }
    if (this.connectAttempt !== attempt) return;
    this.connectAttempt = null;
    this.activeAttempt = attempt;
    let pending = remember && this.scope ? credential : null;
    const phone = new BrowserPhone(this.config, (snapshot) => {
      if (this.phone !== phone) return;
      if (phone.closed) {
        this.phone = null;
        this.activeAttempt = null;
        attempt.release?.();
        pending = null;
        this.releaseAudio();
        if (!this.listeners.size) this.releaseWhenIdle();
      }
      this.publish(snapshot);
      if (snapshot.connection === "ready" && pending) {
        const accepted = pending;
        pending = null;
        this.storageWrite = saveCredential(this.scope, accepted).then(() => {
          this.remembered = true;
          if (!this.stopping) this.publish();
        }).catch(() => {
          if (this.phone === phone && !this.stopping) this.report("Connected for now. This browser couldn’t save the SIP login.");
        });
      }
    }, credential.iceServers, restored);
    this.ringEnabled = Boolean(credential.ring);
    this.phone = phone;
    try {
      await phone.connect(credential.password);
    } catch {
      await phone.close("Check the SIP password and try connecting again.");
    }
  }

  async disconnect(forget = false) {
    if (this.stopping) return;
    this.stopping = true;
    this.connectAttempt?.controller.abort();
    this.connectAttempt = null;
    const attempt = this.activeAttempt;
    if (attempt) attempt.closing = true;
    this.activeAttempt = null;
    const phone = this.phone;
    this.phone = null;
    this.shareCamera = false;
    this.releaseAudio();
    let message = "";
    try {
      if (forget && this.scope && (this.remembered || this.storageWrite)) {
        await this.storageWrite;
        await forgetCredential(this.scope);
        this.remembered = false;
      }
    } catch {
      message = "This browser couldn’t remove the saved SIP login. Clear this site’s browser data to remove it.";
    } finally {
      await Promise.resolve(phone?.close()).catch(() => {});
      attempt?.release?.();
      this.stopping = false;
      this.publish({ ...idleSnapshot, message });
    }
  }

  enableRing() {
    if (!globalThis.AudioContext) return;
    try {
      const audio = this.audio ?? new AudioContext();
      this.audio = audio;
      void audio.resume().catch(() => {}).then(() => { if (this.audio === audio) this.publish(); });
    } catch { /* Calling remains available if the browser blocks ringing audio. */ }
  }

  releaseAudio() {
    this.setRinging(false);
    if (this.audio) void this.audio.close().catch(() => {});
    this.audio = null;
  }

  setRinging(ringing) {
    if (!ringing) {
      clearInterval(this.ringer);
      this.ringer = undefined;
      return;
    }
    if (this.ringer || !this.audio) return;
    const play = () => {
      if (this.audio?.state !== "running") return;
      const begin = this.audio.currentTime;
      for (const offset of [0, 0.23]) {
        const oscillator = this.audio.createOscillator();
        const gain = this.audio.createGain();
        oscillator.frequency.value = 520;
        gain.gain.setValueAtTime(0.0001, begin + offset);
        gain.gain.exponentialRampToValueAtTime(0.08, begin + offset + 0.03);
        gain.gain.exponentialRampToValueAtTime(0.0001, begin + offset + 0.17);
        oscillator.connect(gain).connect(this.audio.destination);
        oscillator.start(begin + offset);
        oscillator.stop(begin + offset + 0.18);
        oscillator.onended = () => { oscillator.disconnect(); gain.disconnect(); };
      }
    };
    play();
    this.ringer = setInterval(play, 3_000);
  }
}
