import { forgetCredential, loadCredential, saveCredential } from "./browser-credential.js";

const sessions = new Map();
const cameraPreference = (scope) => `simson.camera:${scope}`;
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

export function browserLine(siteId, extension, userId) {
  const matches = [...sessions.values()].filter(group => group.phone &&
    (!group.scope || JSON.parse(group.scope)[0] === userId) &&
    (!siteId || group.config.siteId === siteId) &&
    (!extension || group.config.extension === String(extension)));
  if (matches.length !== 1) throw new Error("Choose one connected Simson browser line.");
  return matches[0];
}

function lineKey(config) {
  return JSON.stringify([location.origin, config.registrationRealm ?? config.realm, config.extension]);
}

// Connect the remembered phone before Home Assistant has loaded. It has no view
// yet, so the caller confirms the person and then hands it to the first card.
export function startEarly(config, scope) {
  const key = JSON.stringify([lineKey(config), scope]);
  if (!scope || sessions.has(key)) return null;
  const group = new SessionGroup(config, scope, () => { if (sessions.get(key) === group) sessions.delete(key); });
  sessions.set(key, group);
  group.held = group.keepConnected = true;
  void group.restore();
  return {
    group,
    drop() {
      group.held = group.keepConnected = false;
      if (!group.listeners.size) group.releaseWhenIdle();
    },
  };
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
  group.held = false;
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
    this.tones = new Set();
    this.ice = [];
    this.iceTime = 0;
    this.freshIce = () => { if (document.visibilityState !== "hidden") this.refreshIce(); };
    if (scope) {
      try { this.shareCamera = globalThis.localStorage?.getItem(cameraPreference(scope)) === "true"; }
      catch { /* Browser storage may be restricted. */ }
    }
  }

  releaseWhenIdle() {
    clearTimeout(this.releaseTimer);
    this.releaseTimer = setTimeout(() => {
      if (this.listeners.size || this.held) return;
      if (this.keepConnected && (this.phone || this.connectAttempt)) return;
      this.tabChannel?.close();
      this.disconnect();
      this.remove();
    }, 350);
  }

  publish(snapshot = this.snapshot) {
    const previous = this.snapshot;
    snapshot = { ...snapshot, remembered: Boolean(this.remembered) };
    this.snapshot = snapshot;
    if (previous.connection !== snapshot.connection || previous.call?.phase !== snapshot.call?.phase ||
        ["muted", "camera", "speakerMuted", "peer", "mediaConnection"].some(key => previous.call?.[key] !== snapshot.call?.[key])) {
      globalThis.window?.dispatchEvent(new CustomEvent("simson:browser_call", { detail: Object.freeze({
        extension: this.config.extension, site_id: this.config.siteId || null,
        connection: snapshot.connection, phase: snapshot.call?.phase ?? null,
        video: snapshot.call?.video === true, muted: snapshot.call?.muted === true,
        speaker_muted: snapshot.call?.speakerMuted === true, camera: snapshot.call?.camera === true,
        peer: snapshot.call?.peer ?? null, caller_name: snapshot.call?.callerName ?? null, media_connection: snapshot.call?.mediaConnection ?? null,
      }) }));
    }
    const phase = snapshot.call?.phase;
    if (globalThis.document && previous.call?.phase !== phase) this.notify(phase, snapshot.call);
    this.setTone(phase === "incoming" && this.ringEnabled ? "incoming" :
      snapshot.call?.outgoing && (phase === "dialing" || phase === "ringing") && !snapshot.remote?.getAudioTracks?.().some(track => !track.muted) ? "outgoing" : "");
    const participants = [...this.listeners];
    const dashboard = participants.filter(([, participant]) => participant.view !== "popup");
    const primary = dashboard.find(([, participant]) => participant.view === "controls") ??
      dashboard.find(([, participant]) => participant.view === "combined") ?? dashboard[0] ?? participants[0];
    const media = dashboard.find(([, participant]) => participant.view === "video") ?? primary;
    for (const [listener] of participants) {
      listener(snapshot, { primary: listener === primary?.[0], media: listener === media?.[0], shareCamera: this.shareCamera });
    }
  }

  // Home Assistant hands out relay addresses for networks that block direct media.
  useIce(load) {
    this.loadIce = load;
    clearInterval(this.iceTimer);
    this.iceTimer = setInterval(this.freshIce, 1_200_000);
    this.iceTimer.unref?.();
    this.refreshIce();
  }

  refreshIce() {
    if (!this.loadIce || this.iceLoading || Date.now() - this.iceTime < 1_200_000) return;
    this.iceLoading = true;
    this.loadIce().then(({ ice_servers }) => {
      if (!Array.isArray(ice_servers)) return;
      this.ice = ice_servers;
      this.iceTime = Date.now();
      this.phone?.setIceServers([...this.ownIce ?? [], ...this.ice]);
    }).catch(() => {}).finally(() => { this.iceLoading = false; });
  }

  // A ringing call in a tab nobody looks at deserves more than a sound.
  notify(phase, call) {
    if (phase === "incoming" && document.visibilityState === "hidden" && globalThis.Notification?.permission === "granted") {
      const options = { body: "Incoming call. Open to answer.", tag: "simson-call", requireInteraction: true, icon: new URL("brand/icon.png", import.meta.url).href, data: { url: location.href } };
      const title = call.callerName || `Extension ${call.peer}`;
      try {
        const note = this.note = new Notification(title, options);
        note.onclick = () => { window.focus(); note.close(); };
      } catch {
        // Android shows notifications only through the page's service worker.
        void navigator.serviceWorker?.ready.then((worker) => worker.showNotification(title, options)).catch(() => {});
        this.note = { close: () => void navigator.serviceWorker?.ready.then((worker) => worker.getNotifications({ tag: "simson-call" })).then((notes) => notes.forEach((note) => note.close())).catch(() => {}) };
      }
    } else if (phase !== "incoming" && this.note) {
      this.note.close();
      this.note = null;
    }
  }

  report(message) { this.publish({ ...this.snapshot, message }); }

  camera(enabled) {
    if (this.shareCamera === enabled) return;
    this.shareCamera = enabled;
    if (this.scope) {
      try { globalThis.localStorage?.setItem(cameraPreference(this.scope), String(enabled)); }
      catch { /* Keep the choice for this session. */ }
    }
    this.publish();
  }

  async restore() {
    if (!this.scope || this.restoreAttempted || this.restorePending) return;
    this.restorePending = true;
    try {
      const saved = await loadCredential(this.scope);
      if (!this.listeners.size && !this.held || this.stopping || this.phone || this.connectAttempt) return;
      this.restoreAttempted = true;
      if (!saved) return;
      this.remembered = true;
      preparePhone();
      await this.start((waited) => waited ? loadCredential(this.scope) : saved, { restored: true });
    } catch {
      this.restoreAttempted = true;
      this.report("The saved SIP login couldn’t be opened. Enter your current SIP password to reconnect.");
    } finally {
      this.restorePending = false;
    }
  }

  // A line made a moment ago is saved at once and may be refused for some seconds.
  connectFresh(password) {
    if (this.phone || this.connectAttempt || this.stopping) return Promise.resolve();
    this.enableRing();
    return this.start(async () => ({ password, iceServers: [], ring: true }), { remember: true, fresh: true });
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
    let waited = false;
    const run = async () => {
      if (this.connectAttempt !== attempt) return;
      try {
        const credential = await getCredential(waited);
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
    if (this.scope && !this.tabChannel && globalThis.BroadcastChannel) {
      this.tabChannel = new BroadcastChannel(`${name}:${this.scope}`);
      this.tabChannel.onmessage = ({ data }) => {
        if (data === "takeover" && this.phone && !this.snapshot.call) void this.disconnect();
      };
    }
    const hold = async () => {
      const released = new Promise((resolve) => { attempt.release = resolve; });
      await run();
      if (this.activeAttempt === attempt || attempt.closing) await released;
    };
    try {
      await navigator.locks.request(name, { ifAvailable: true }, async (lock) => {
        if (lock) return hold();
        waited = true;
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

  takeOver() {
    if (this.snapshot.connection === "waiting") this.tabChannel?.postMessage("takeover");
  }

  async openPhone(attempt, credential, { remember, restored, fresh }) {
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
    this.ownIce = credential.iceServers ?? [];
    if (fresh && pending) {
      pending = null;
      this.storageWrite = saveCredential(this.scope, credential).then(() => { this.remembered = true; }).catch(() => {});
    }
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
    }, [...this.ownIce, ...this.ice], restored, fresh);
    this.refreshIce();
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
    clearInterval(this.iceTimer);
    this.notify("");
    this.stopping = true;
    this.connectAttempt?.controller.abort();
    this.connectAttempt = null;
    const attempt = this.activeAttempt;
    if (attempt) attempt.closing = true;
    this.activeAttempt = null;
    const phone = this.phone;
    this.phone = null;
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
    this.setTone("");
    if (this.audio) void this.audio.close().catch(() => {});
    this.audio = null;
  }

  setTone(tone) {
    if (this.tone === tone && this.ringer) return;
    clearInterval(this.ringer);
    this.ringer = undefined;
    for (const oscillator of this.tones) oscillator.stop();
    this.tones.clear();
    this.tone = tone;
    if (!tone || !this.audio) return;
    const incoming = tone === "incoming";
    const play = () => {
      if (this.audio?.state !== "running") return;
      const begin = this.audio.currentTime;
      const durations = incoming ? [[520, 0, .18], [520, .23, .18]] : [[440, 0, 1], [480, 0, 1]];
      for (const [frequency, offset, duration] of durations) {
        const oscillator = this.audio.createOscillator();
        const gain = this.audio.createGain();
        oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(0.0001, begin + offset);
        gain.gain.exponentialRampToValueAtTime(incoming ? 0.08 : 0.027, begin + offset + 0.03);
        gain.gain.exponentialRampToValueAtTime(0.0001, begin + offset + duration - .01);
        oscillator.connect(gain).connect(this.audio.destination);
        this.tones.add(oscillator);
        oscillator.start(begin + offset);
        oscillator.stop(begin + offset + duration);
        oscillator.onended = () => { this.tones.delete(oscillator); oscillator.disconnect(); gain.disconnect(); };
      }
    };
    play();
    this.ringer = setInterval(play, incoming ? 3_000 : 4_000);
  }
}
