import { dialDestination, outboundRoutes, readConfig } from "./config.js";
import { browserLine, idleSnapshot, joinSession, preparePhone } from "./session.js";
import { credentialScope } from "./browser-credential.js";
import styles from "./call-card.css";

const waitingForVideo = "Waiting for video from the other device…";
const videoStatus = {
  unnegotiated: "Audio is connected. This call did not negotiate incoming video.",
  "no-packets": "Audio is connected. This browser hasn’t received any video packets.",
  "no-frames": "Video packets are arriving, but this browser hasn’t decoded a frame.",
  decoded: "Video was decoded. If it stays blank, select Play call media.",
};

const template = document.createElement("template");
template.innerHTML = `
  <style>${styles}</style>
  <ha-card>
    <header>
      <div class="heading"><img class="brand-mark" src="${new URL("brand/icon.png", import.meta.url).href}" alt="" width="36" height="36"><div><h2 id="title"></h2><p id="identity"></p></div></div>
      <div class="header-actions"><span id="state" class="state" role="status" hidden></span><button id="line-choice" type="button" hidden>Change extension</button></div>
    </header>
    <section class="card-preview" id="card-preview" hidden>
      <span class="card-icon"><ha-icon id="view-icon" aria-hidden="true"></ha-icon></span>
      <p class="hint" id="preview-description"></p>
    </section>
    <section id="live-controls" hidden>
      <p class="notice" id="notice" role="status" hidden></p>
      <div class="pickup" id="pickup" role="status" hidden><ha-icon icon="mdi:phone-incoming-outline" aria-hidden="true"></ha-icon><div><strong id="pickup-title"></strong><p id="pickup-detail"></p></div></div>
      <p class="hint" id="idle-view" hidden></p>
      <button id="take-over" type="button" hidden>Use this tab</button>
      <form id="login">
        <p class="hint" id="registration-hint"></p>
        <label id="extension-choice" hidden>SIP extension<input id="extension" inputmode="numeric" pattern="[1-9][0-9]{1,7}" maxlength="8" autocomplete="off" required disabled></label>
        <label>SIP password<input id="password" type="password" required maxlength="256" autocomplete="off"></label>
        <details id="relay-settings" hidden>
          <summary>Network relay</summary>
          <label>TURN username<input id="relay-user" autocomplete="off" maxlength="256"></label>
          <label>TURN password<input id="relay-password" type="password" autocomplete="off" maxlength="256"></label>
        </details>
        <label class="choice"><input id="ring" type="checkbox" checked> Ring for incoming calls</label>
        <label class="choice" id="remember-choice" hidden><input id="remember" type="checkbox" aria-describedby="remember-hint"> Remember on this browser</label>
        <p class="hint" id="remember-hint" hidden>Use this on a trusted device to reconnect without re-entering your SIP password.</p>
        <button class="primary" type="submit"><ha-icon icon="mdi:phone-check-outline"></ha-icon><span id="connect-label">Connect</span></button>
      </form>
      <form id="dial" hidden>
        <div class="dial-fields">
          <label>Call through<select id="dial-mode">
            <option value="auto">Simson extension or dial code</option><option id="outside-mode" value="outside">Outside number</option>
          </select></label>
          <label id="route-choice" hidden>Outbound route<select id="outbound-route"></select></label>
          <label class="destination"><span id="dial-label">Extension or dial code</span><input id="number" inputmode="tel" maxlength="18" required autocomplete="off" list="destinations" placeholder="e.g. 1002"><datalist id="destinations"></datalist></label>
        </div>
        <div class="actions">
          <button class="primary" type="submit"><ha-icon icon="mdi:phone"></ha-icon>Audio call</button>
          <button id="video" type="button"><ha-icon icon="mdi:video-outline"></ha-icon>Video call</button>
        </div>
      </form>
      <details id="people" hidden>
        <summary>People</summary>
        <p id="people-status" class="hint" role="status"></p>
        <div id="people-list" class="directory"></div>
        <button id="people-refresh" type="button">Refresh people</button>
      </details>
      <div id="directory">
        <h3 id="contacts-title">Contacts</h3>
        <div class="directory" id="contacts" aria-label="Contacts"></div>
        <p class="hint" id="no-contacts">Add contacts in the card configuration.</p>
      </div>
      <label class="choice" id="camera-choice" hidden><input id="camera" type="checkbox"> Share my camera on video calls</label>
      <div class="call-meta" id="call-meta" hidden>
        <span class="hint" id="call-phase" role="status"></span>
        <strong id="peer"></strong>
      </div>
      <div class="media" id="media" hidden>
        <video id="remote" class="remote" autoplay muted playsinline aria-label="Remote video"></video>
        <p id="video-wait" role="status">${waitingForVideo}</p>
        <video id="local" class="local" autoplay muted playsinline aria-label="Local camera preview" hidden></video>
      </div>
      <audio id="remote-audio" autoplay></audio>
      <div class="external-media" id="external-media" hidden>
        <button id="preview" type="button" hidden>Show camera</button>
        <div id="camera-entity" hidden></div>
        <div id="player-entity" hidden></div>
        <p id="media-error" class="notice" role="status" hidden></p>
      </div>
      <button id="play" type="button" hidden><ha-icon icon="mdi:volume-high"></ha-icon>Play call media</button>
      <div class="actions" id="controls" hidden>
        <button id="answer" type="button" class="primary"><ha-icon icon="mdi:phone-incoming"></ha-icon>Answer</button>
        <button id="answer-room" type="button" hidden>Answer in room</button>
        <button id="answer-camera" type="button"><ha-icon icon="mdi:video-outline"></ha-icon>Answer with camera</button>
        <button id="mute" type="button" aria-pressed="false">Mute</button>
        <button id="speaker" type="button" aria-pressed="false"><ha-icon icon="mdi:volume-off"></ha-icon><span>Mute speaker</span></button>
        <button id="toggle-camera" type="button" aria-pressed="false"><ha-icon icon="mdi:video-outline"></ha-icon><span>Turn camera on</span></button>
        <button id="end" type="button" class="danger"><ha-icon icon="mdi:phone-hangup"></ha-icon><span>End call</span></button>
      </div>
      <form id="transfer" hidden>
        <label>Transfer to extension<input id="transfer-target" inputmode="numeric" pattern="[1-9][0-9]{1,7}" maxlength="8" required></label>
        <button type="submit">Send transfer request</button>
      </form>
      <details id="tones" hidden><summary>Keypad tones</summary><div class="keypad" id="keypad"></div></details>
      <button id="enable-ring" type="button" hidden>Enable ringing sound</button>
      <details id="alerts" hidden>
        <summary>Background call alerts</summary>
        <p id="alert-status" role="status"></p>
        <p class="hint">In the Companion app, allow notifications and sound. On Android, check the Simson incoming calls channel. On iPhone and iPad, allow time-sensitive alerts. Tap Open to answer to join using this device.</p>
        <button type="button" id="refresh-alerts">Check again</button>
      </details>
      <button id="disconnect" type="button" hidden>Disconnect</button>
    </section>
  </ha-card>`;

const connectionLabels = { offline: "Disconnected", connecting: "Connecting", reconnecting: "Reconnecting", waiting: "Open in another tab", ready: "Ready" };
const callLabels = { dialing: "Dialing", ringing: "Ringing", incoming: "Incoming call", connecting: "Answering", active: "In call", ending: "Ending call" };
const views = {
  combined: { name: "Simson calls", icon: "mdi:phone-in-talk-outline", description: "Dial, answer and see video in one card." },
  dialer: { name: "Dialer", icon: "mdi:dialpad", description: "Dial SIP extensions for audio or video calls." },
  contacts: { name: "Contacts", icon: "mdi:account-box-multiple-outline", description: "Call frequently used extensions with one tap." },
  people: { name: "People", icon: "mdi:account-group-outline", description: "Call people assigned to this Simson location." },
  controls: { name: "Call controls", icon: "mdi:phone-outline", description: "Answer, mute and end calls from a separate card." },
  popup: { name: "Simson phone", icon: "mdi:phone-outline", description: "Answer incoming calls on any dashboard." },
  video: { name: "Call video", icon: "mdi:video-outline", description: "Display video from SIP phones and door stations." },
  media: { name: "Door and room media", icon: "mdi:cctv", description: "Preview a Home Assistant camera or control a room media player." },
};

class SimsonCallCard extends HTMLElement {
  static browserCallAction(action, options, userId) { return browserCallAction(action, options, userId); }
  constructor() {
    super();
    this.attachShadow({ mode: "open" }).append(template.content.cloneNode(true));
    this.el = Object.fromEntries([...this.shadowRoot.querySelectorAll("[id]")].map((element) => [element.id, element]));
    this.snapshot = idleSnapshot;
    this.viewAccess = { primary: true, media: true, shareCamera: false };
    this.blockedPlayers = new Set();
    this.playAttempts = new WeakMap();
    this.el.remote.muted = true;
    this.el.remote.playsInline = true;
    this.resumeMedia = () => {
      if (document.visibilityState !== "hidden" && this.snapshot.call) this.playMedia();
    };
    this.receive = (snapshot, shared) => this.render(snapshot, shared);
    this.el.login.addEventListener("submit", (event) => { event.preventDefault(); void this.connect(); });
    this.el.password.addEventListener("focus", preparePhone, { once: true });
    this.el["dial-mode"].addEventListener("change", () => this.renderDialMode());
    this.el.dial.addEventListener("submit", (event) => { event.preventDefault(); void this.call(false); });
    this.el.transfer.addEventListener("submit", (event) => {
      event.preventDefault();
      const target = this.el["transfer-target"].value;
      this.binding?.group.report(this.phone?.transferTo(this.config.transferCode, target) ? "Transfer request sent. Waiting for Simson to switch the call." :
        "Couldn’t send the transfer request. Check the destination and the active call.");
    });
    this.el.video.addEventListener("click", () => void this.call(true));
    this.el["answer-room"].addEventListener("click",()=>{
      if(this.roomSettings && this.roomCall===this.phone?.call)void this.phone.answerRoom(this.ha,this.roomSettings);
    });
    this.el.answer.addEventListener("click", () => void this.phone?.answer(false));
    this.el["answer-camera"].addEventListener("click", () => void this.phone?.answer(true));
    this.el.mute.addEventListener("click", () => this.phone?.toggleMute());
    this.el.speaker.addEventListener("click", () => this.phone?.toggleSpeaker());
    this.el["toggle-camera"].addEventListener("click", () => void this.phone?.toggleCamera());
    this.el.end.addEventListener("click", () => void this.phone?.end());
    this.el["line-choice"].addEventListener("click", () => {
      this.editingLine = !this.editingLine;
      this.el.extension.value = this.config.extension;
      this.el.extension.setCustomValidity("");
      this.el.password.value = "";
      this.render();
      if (this.editingLine) this.el.extension.focus();
    });
    this.el["take-over"].addEventListener("click", () => this.binding?.group.takeOver());
    this.el.extension.addEventListener("input", () => this.el.extension.setCustomValidity(""));
    this.el.alerts.addEventListener("toggle", () => {
      if (this.el.alerts.open) void this.checkAlerts();
    });
    this.el["refresh-alerts"].addEventListener("click", () => void this.checkAlerts());
    this.el.disconnect.addEventListener("click", () => void this.binding?.group.disconnect(this.snapshot.connection !== "waiting"));
    this.el["enable-ring"].addEventListener("click", () => this.binding?.group.enableRing());
    this.el.people.addEventListener("toggle", () => { if (this.el.people.open) void this.loadPeople(); });
    this.el["people-refresh"].addEventListener("click", () => void this.loadPeople());
    this.el.camera.addEventListener("change", () => this.binding?.group.camera(this.el.camera.checked));
    this.el.play.addEventListener("click", () => void this.playMedia());
    this.el.remote.addEventListener("loadeddata", () => this.showFrame());
    this.el.remote.addEventListener("playing", () => this.showFrame());
    this.el.remote.addEventListener("resize", () => this.showFrame());
    this.el.preview.addEventListener("click", () => {
      this.preview = !this.preview;
      this.renderExternalMedia();
    });
  }

  set hass(value) {
    const changed = this.ha?.connection !== value?.connection;
    const changedUser = this.ha?.user?.id !== value?.user?.id;
    this.ha = value;
    if (changed || changedUser) {
      this.resetPeople();
      this.resetAlerts();
    }
    if (changedUser && this.config?.siteId) {
      const group = this.binding?.group;
      this.leaveSession();
      if (group && group.listeners.size === 0) void group.disconnect();
      this.attachSession();
    }
    for (const id of ["camera-entity", "player-entity"]) {
      const card = this.el[id].firstElementChild;
      if (card) card.hass = value;
    }
    if (changed) this.watchPickup();
    this.renderLineChoice();
  }

  set lineSelection(value) {
    this.lines = value;
    this.renderLineChoice();
    if (this.snapshot.connection === "ready") this.lines?.remember(this.config.extension);
  }

  renderLineChoice() {
    const available = Boolean(this.lines && this.viewAccess.primary && !this.snapshot.call);
    this.el["line-choice"].hidden = !available || this.lines.allowed.length < 2 || this.snapshot.connection !== "ready";
    this.el["line-choice"].textContent = this.editingLine ? "Cancel change" : "Change extension";
    this.el["extension-choice"].hidden = !available;
    this.el.extension.disabled = !available;
    this.el.extension.readOnly = this.lines?.allowed.length === 1;
  }

  set directoryData(value) {
    const fingerprint = JSON.stringify(value);
    if (fingerprint === this.directoryFingerprint) return;
    this.directoryFingerprint = fingerprint;
    this.discovered = value;
    this.renderDirectory();
  }

  renderDirectory() {
    if (!this.config) return;
    const phones = (this.discovered?.phones || []).filter((phone) => /^[1-9][0-9]{1,7}$/.test(phone.number));
    const options = phones.map((phone) => {
      const option = new Option(phone.name || phone.number, phone.number);
      if (phone.video) option.label += " · Video";
      return option;
    });
    this.el.destinations.replaceChildren(...options);
    const selection = this.el["outbound-route"].value;
    const routes = outboundRoutes([...(this.discovered?.routes ?? []), ...this.config.routes]);
    const providers = routes.map((route) => new Option(`${route.name} · ${route.prefix}`, route.prefix));
    if (providers.length > 1) providers.unshift(new Option("Choose a route", ""));
    this.el["outbound-route"].replaceChildren(...providers);
    if (routes.some((route) => route.prefix === selection)) this.el["outbound-route"].value = selection;
    this.el["outside-mode"].disabled = routes.length === 0;
    if (this.el["dial-mode"].value === "outside" && !routes.length) this.el["dial-mode"].value = "auto";
    this.renderDialMode();
  }

  get phone() { return this.binding?.group.phone; }

  resetPeople() {
    this.peopleRequest = null;
    this.el["people-list"].replaceChildren();
    this.el["people-status"].textContent = "";
    if (this.el.people.open && this.isConnected) void this.loadPeople();
  }

  async loadPeople() {
    const { siteId, extension } = this.config ?? {};
    const connection = this.ha?.connection;
    if (!siteId || !connection?.sendMessagePromise || this.el.people.hidden) return;
    const request = {};
    this.peopleRequest = request;
    const status = this.el["people-status"];
    const list = this.el["people-list"];
    list.replaceChildren();
    status.textContent = "Loading people…";
    try {
      const { people } = await connection.sendMessagePromise({ type: "simson_v2/people", site_id: siteId, extension });
      if (this.peopleRequest !== request) return;
      status.textContent = people.length ? "" : "No other people have an assigned phone at this location.";
      for (const person of people) {
        const row = document.createElement("div");
        row.className = "person-contact";
        const label = document.createElement("strong");
        label.textContent = `${person.name} · ${person.extension}`;
        row.append(label);
        for (const video of person.video ? [false, true] : [false]) {
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = video ? "Video" : "Audio";
          button.setAttribute("aria-label", `Call ${person.name}, extension ${person.extension}, with ${video ? "video" : "audio"}`);
          button.addEventListener("click", () => void this.call(video, person.extension, true));
          row.append(button);
        }
        list.append(row);
      }
    } catch (error) {
      if (this.peopleRequest !== request) return;
      status.textContent = error?.code === "line_not_assigned" ?
        "Ask an administrator to assign this extension to your Home Assistant account." :
        "People are unavailable. Check the Simson V2 companion is linked to this location and retry.";
    }
  }

  addKeypad() {
    if (this.el.keypad.childElementCount) return;
    for (const tone of "123456789*0#") {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = tone;
      button.setAttribute("aria-label", `Send ${tone}`);
      button.addEventListener("click", () => this.phone?.dtmf(tone));
      this.el.keypad.append(button);
    }
  }

  setConfig(input) {
    const view = views[this.constructor.view];
    if (input && typeof input === "object" && !Array.isArray(input) && Object.keys(input).every((key) => key === "type")) {
      this.leaveSession();
      this.config = undefined;
      this.renderLineChoice();
      this.preview = false;
      this.updateNotificationLink();
      this.el.title.textContent = view.name;
      this.el.identity.textContent = "Simson by Architech Labs";
      this.el["view-icon"].setAttribute("icon", view.icon);
      this.el["preview-description"].textContent = view.description;
      this.el["card-preview"].hidden = false;
      this.el["live-controls"].hidden = true;
      this.el.state.hidden = true;
      void this.renderMediaEntity("camera-entity", "");
      void this.renderMediaEntity("player-entity", "");
      return;
    }
    const config = readConfig(input, view.name);
    if (JSON.stringify(this.config) === JSON.stringify(config)) return;
    const lineChanged = this.config && ["siteId", "extension", "registrationRealm", "websocket", "relay"].some((key) => this.config[key] !== config[key]);
    if (lineChanged) this.releaseLine();
    else this.leaveSession();
    this.config = config;
    this.editingLine = false;
    this.el.extension.value = config.extension;
    this.el.extension.setCustomValidity("");
    this.preview = false;
    this.updateNotificationLink();
    this.el.title.textContent = config.title;
    this.el.identity.textContent = `Extension ${config.extension}`;
    this.el["registration-hint"].textContent = `Dial ${config.extension} from another Simson phone to reach this screen while it is connected.`;
    this.el["card-preview"].hidden = true;
    this.el["live-controls"].hidden = false;
    this.el.state.hidden = false;
    this.renderLineChoice();
    this.el["contacts-title"].hidden = this.constructor.view === "contacts";
    this.el["relay-settings"].hidden = !config.relay;
    this.renderDirectory();
    const cards = config.contacts.map((contact) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "contact";
      const name = document.createElement("span");
      const detail = document.createElement("small");
      name.textContent = contact.name;
      detail.textContent = `${contact.extension} · ${contact.video ? "Video" : "Audio"}`;
      button.append(name, detail);
      button.addEventListener("click", () => void this.call(contact.video, contact.extension, true));
      return button;
    });
    this.el.contacts.replaceChildren(...cards);
    this.el.contacts.hidden = cards.length === 0;
    this.el["no-contacts"].hidden = cards.length > 0;
    this.attachSession();
    this.render();
    this.resetPeople();
  }

  getCardSize() { return this.config ? (this.constructor.view === "combined" ? 5 : 3) : 2; }

  static getStubConfig() { return {}; }

  static async getConfigElement() {
    if (!customElements.get("simson-v2-card-editor")) {
      const { SimsonCardEditor } = await import("./card-editor.js");
      if (!customElements.get("simson-v2-card-editor")) customElements.define("simson-v2-card-editor", SimsonCardEditor);
    }
    const editor = document.createElement("simson-v2-card-editor");
    editor.logoSrc = new URL("brand/logo.png", import.meta.url).href;
    return editor;
  }

  connectedCallback() {
    this.attachSession();
    this.updateNotificationLink();
    document.addEventListener("visibilitychange", this.resumeMedia);
    window.addEventListener("pageshow", this.resumeMedia);
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this.resumeMedia);
    window.removeEventListener("pageshow", this.resumeMedia);
    this.preview = false;
    this.stopPickupWatch();
    this.leaveSession();
    this.resetPeople();
    this.renderExternalMedia();
  }

  updateNotificationLink() {
    const params = new URLSearchParams(location.search);
    this.notificationLink = Boolean(this.config?.siteId && params.get("simson_site") === this.config.siteId &&
      params.get("simson_extension") === this.config.extension);
    const call = params.get("simson_call") ?? "";
    this.pickupID = this.notificationLink && /^[a-f0-9-]{36}$/.test(call) ? call : "";
    this.watchPickup();
  }

  stopPickupWatch() {
    const pending = this.pickupWatch;
    this.pickupWatch = null;
    this.pickupState = undefined;
    if (pending?.stop) void Promise.resolve(pending.stop()).catch(() => {});
  }

  watchPickup() {
    const connection = this.ha?.connection;
    if (!this.isConnected || !connection?.subscribeMessage || !this.pickupID || !this.viewAccess.primary) {
      if (this.pickupWatch) this.stopPickupWatch();
      return;
    }
    if (this.pickupWatch?.id === this.pickupID && this.pickupWatch.connection === connection) return;
    this.stopPickupWatch();
    const subscription = { id: this.pickupID, connection };
    this.pickupWatch = subscription;
    connection.subscribeMessage(({ call }) => {
      if (this.pickupWatch !== subscription) return;
      this.pickupState = call?.extension === this.config.extension ? call : null;
      if (this.pickupState) preparePhone();
      this.renderPickup();
    }, { type: "simson_v2/watch_pickup", site_id: this.config.siteId, call_id: subscription.id }).then((stop) => {
      if (this.pickupWatch === subscription) subscription.stop = stop;
      else void Promise.resolve(stop()).catch(() => {});
    }).catch(() => {
      if (this.pickupWatch !== subscription) return;
      this.pickupState = null;
      this.renderPickup();
    });
  }

  resetAlerts() {
    this.alertRequest = null;
    this.el.alerts.open = false;
    this.el["alert-status"].textContent = "";
    this.el["refresh-alerts"].disabled = false;
  }

  async checkAlerts() {
    const { siteId, extension } = this.config || {};
    if (!siteId || !this.ha?.callWS) return;
    const request = this.alertRequest = Symbol();
    const status = this.el["alert-status"];
    status.textContent = "Checking the Home Assistant listener and your devices…";
    this.el["refresh-alerts"].disabled = true;
    try {
      const { alerts } = await this.ha.callWS({ type: "simson_v2/my_calls", site_id: siteId, alert_status: true });
      if (this.alertRequest !== request) return;
      const target = alerts.targets[extension];
      const messages = [];
      if (!alerts.enabled) messages.push("Call notifications are disabled in the Simson integration.");
      if (alerts.listener !== "connected") messages.push(alerts.listener === "sign_in_required"
        ? "Sign in again under Home Assistant → Devices & services → Simson."
        : "The background listener is reconnecting. Calls may not alert you yet.");
      if (!target) messages.push("Ask your administrator to assign this line to your Home Assistant account.");
      else {
        if (target.names.length) messages.push("Calls to " + extension + " are mapped to " + target.names.join(", ") + ".");
        else messages.push("No push device is available. Sign into the Companion app with this account and enable notifications.");
        if (target.missing) messages.push("A selected device is missing. Update Call notifications in Simson → Integrations → Home Assistant.");
        if (alerts.enabled && alerts.listener === "connected" && target.names.length)
          messages.push("Home Assistant listens while the app is closed. This check cannot confirm delivery on the device.");
      }
      status.textContent = messages.join(" ");
    } catch {
      if (this.alertRequest === request) status.textContent = "Couldn’t check alerts. Check the Simson companion version and connection.";
    } finally {
      if (this.alertRequest === request) this.el["refresh-alerts"].disabled = false;
    }
  }

  renderPickup() {
    const visible = this.viewAccess.primary && this.pickupID && !this.snapshot.call;
    const ringing = visible && this.pickupState;
    if (this.constructor.view === "popup") this.hidden = !this.viewAccess.primary || !(this.snapshot.call || ringing);
    this.el.pickup.hidden = !visible;
    if (!visible) {
      this.el["connect-label"].textContent = "Connect";
      return;
    }
    this.el["pickup-title"].textContent = ringing ? ringing.caller : this.pickupState === null ? "Call no longer ringing" : "Checking incoming call";
    this.el["pickup-detail"].textContent = ringing ?
      this.snapshot.connection === "ready" ? "Waiting for the invitation…" : "Connect your extension to answer." : "";
    this.el["connect-label"].textContent = ringing ? "Connect for this call" : "Connect";
  }

  renderExternalMedia() {
    const config = this.config;
    if (!config || !["combined", "video", "media"].includes(this.constructor.view)) return;
    const { call } = this.snapshot;
    const onCall = Boolean(call && config.mediaPeer && call.peer === config.mediaPeer && call.phase !== "ending");
    const showCamera = this.isConnected && config.camera && (onCall || this.preview);
    this.el["external-media"].hidden = !config.camera && !config.player;
    this.el.preview.hidden = !config.camera || onCall;
    this.el.preview.textContent = this.preview ? "Hide camera" : "Show camera";
    this.el.preview.setAttribute("aria-expanded", String(Boolean(showCamera)));
    this.renderMediaEntity("camera-entity", showCamera ? config.camera : "");
    this.renderMediaEntity("player-entity", this.isConnected ? config.player : "");
  }

  async renderMediaEntity(id, entity) {
    const target = this.el[id];
    if ((target.dataset.entity ?? "") === entity) return;
    target.dataset.entity = entity;
    target.hidden = true;
    target.replaceChildren();
    if (!entity) return;
    try {
      const helpers = await window.loadCardHelpers();
      if (target.dataset.entity !== entity || !this.isConnected) return;
      const card = helpers.createCardElement(id === "camera-entity" ?
        { type: "picture-entity", entity, camera_view: "live", show_name: false, show_state: false } :
        { type: "media-control", entity });
      card.hass = this.ha;
      target.replaceChildren(card);
      target.hidden = false;
      this.el["media-error"].hidden = true;
    } catch {
      if (target.dataset.entity !== entity) return;
      delete target.dataset.entity;
      this.el["media-error"].textContent = "Home Assistant media could not load. Check that the entity is available.";
      this.el["media-error"].hidden = false;
    }
  }

  attachSession() {
    if (this.isConnected && this.config && !this.binding) {
      try {
        this.scope = credentialScope(this.config, this.ha?.user?.id);
        this.binding = joinSession(this.config, this.constructor.view, this.receive, this.scope);
        this.render();
      } catch (error) {
        this.render({ ...idleSnapshot, message: error.message }, { primary: true, media: false, shareCamera: false });
        this.el.login.hidden = true;
      }
    }
  }

  leaveSession() {
    this.resetAlerts();
    const binding = this.binding;
    this.binding = null;
    for (const id of ["password", "relay-user", "relay-password"]) this.el[id].value = "";
    this.el.remember.checked = false;
    this.render(idleSnapshot);
    binding?.leave();
  }

  releaseLine() {
    const group = this.binding?.group;
    this.leaveSession();
    if (group?.config.siteId && group.listeners.size === 0) void group.disconnect();
  }

  async connect() {
    if (!this.config || !this.binding || this.snapshot.call) return;
    const relayUser = this.el["relay-user"].value.trim();
    const relayPassword = this.el["relay-password"].value;
    const useRelay = this.config.relay && (relayUser || relayPassword);
    if (useRelay && (!relayUser || !relayPassword)) {
      this.binding.group.report("Enter both TURN credentials to use the relay.");
      return;
    }
    const iceServers = useRelay ? [{ urls: this.config.relay, username: relayUser, credential: relayPassword }] : [];
    const password = this.el.password.value;
    const remember = this.el.remember.checked;
    const ring = this.el.ring.checked;
    const extension = this.lines ? this.el.extension.value : this.config.extension;
    if (extension !== this.config.extension && !this.lines?.select(extension)) {
      this.el.extension.setCustomValidity("Choose an enabled SIP extension available to your Home Assistant account.");
      this.el.extension.reportValidity();
      return;
    }
    if (this.phone) {
      this.editingLine = false;
      this.el.password.value = "";
      this.render();
      return;
    }
    this.el.password.value = "";
    this.el["relay-user"].value = "";
    this.el["relay-password"].value = "";
    await this.binding?.group.connect(password, iceServers, ring, remember);
  }

  renderDialMode() {
    const mode = this.el["dial-mode"].value;
    const [label, placeholder] = {
      auto: ["Extension or dial code", "e.g. 1002"],
      extension: ["SIP extension", "e.g. 201"],
      route: ["Configured dial code", "e.g. *81"],
      outside: ["Phone number", "Include country code if needed"],
    }[mode];
    this.el["dial-label"].textContent = label;
    this.el.number.placeholder = placeholder;
    this.el["route-choice"].hidden = mode !== "outside";
    this.el["outbound-route"].required = mode === "outside";
    if (mode === "outside") this.el.number.removeAttribute("list");
    else this.el.number.setAttribute("list", "destinations");
    this.el.video.hidden = mode === "outside" || this.config?.videoEnabled === false;
    this.renderCameraChoice();
  }

  renderCameraChoice() {
    const view = this.constructor.view;
    this.el["camera-choice"].hidden = this.snapshot.connection !== "ready" || !!this.snapshot.call ||
      this.el["dial-mode"].value === "outside" || this.config?.videoEnabled === false ||
      !(view === "combined" || view === "dialer" || view === "contacts" && this.viewAccess.primary);
  }

  async call(video, destination = this.el.number.value.trim(), contact = false) {
    try {
      if (!this.phone) return;
      this.binding.group.enableRing();
      const mode = this.el["dial-mode"].value;
      const number = contact ? destination : dialDestination(destination, mode, this.el["outbound-route"].value);
      if (number === this.config.extension) throw new Error("Choose a different extension to call.");
      await this.phone.dial(number, video && this.config.videoEnabled && (contact || mode !== "outside"), this.binding.group.shareCamera);
    } catch (error) {
      this.binding?.group.report(error instanceof Error ? error.message : "Could not start the call.");
    }
  }

  setPlayerTracks(player, tracks) {
    const current = player.srcObject?.getTracks() ?? [];
    if (current.length === tracks.length && tracks.every((track) => current.includes(track))) return false;
    player.srcObject = tracks.length ? new MediaStream(tracks) : null;
    this.blockedPlayers.delete(player);
    return true;
  }

  playMedia(players = [this.el["remote-audio"], this.el.remote]) {
    for (const player of players) {
      const stream = player.srcObject;
      if (!stream) continue;
      const attempt = player.play();
      this.playAttempts.set(player, attempt);
      const update = (blocked) => {
        if (player.srcObject !== stream || this.playAttempts.get(player) !== attempt) return;
        if (blocked) this.blockedPlayers.add(player);
        else this.blockedPlayers.delete(player);
        this.el.play.hidden = this.blockedPlayers.size === 0;
      };
      void attempt.then(() => update(false), () => update(true));
    }
  }

  showFrame() {
    const video = this.el.remote;
    if (!this.snapshot.call?.video || !video.srcObject || video.paused || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || !video.videoWidth) return;
    this.el["video-wait"].hidden = true;
    this.stopVideoCheck();
  }

  stopVideoCheck() {
    clearTimeout(this.videoCheck?.timer);
    this.videoCheck = undefined;
  }

  checkVideo() {
    if (this.videoCheck || !this.phone) return;
    const check = {};
    this.videoCheck = check;
    const sample = async () => {
      const state = await this.phone?.incomingVideoState().catch(() => undefined);
      if (this.videoCheck !== check) return;
      const message = videoStatus[state] ?? waitingForVideo;
      if (this.el["video-wait"].textContent !== message) this.el["video-wait"].textContent = message;
      if (state === "decoded" || this.el.remote.srcObject && this.el.remote.paused && state !== "unnegotiated") {
        this.blockedPlayers.add(this.el.remote);
        this.el.play.hidden = false;
      }
      check.timer = setTimeout(sample, 4_000);
    };
    check.timer = setTimeout(sample, 8_000);
  }

  render(snapshot = this.snapshot, access = this.viewAccess) {
    const previous = this.snapshot.call?.phase;
    const wasRemembered = this.snapshot.remembered;
    if (snapshot.remembered !== wasRemembered) this.el.remember.checked = Boolean(snapshot.remembered);
    this.snapshot = snapshot;
    this.viewAccess = access;
    if (this.config?.siteId && this.config.keepConnected && this.ha?.user?.id && this.constructor.view !== "popup" &&
        (snapshot.connection === "ready" || wasRemembered && !snapshot.remembered)) {
      this.updateDashboardPhone(snapshot, wasRemembered);
    }
    if (snapshot.connection === "ready") this.lines?.remember(this.config?.extension);
    this.renderLineChoice();
    const { call, connection, message, local, remote } = snapshot;
    const view = this.constructor.view;
    const { primary, media, shareCamera } = access;
    const ready = connection === "ready";
    const secure = window.isSecureContext && Boolean(navigator.mediaDevices?.getUserMedia);
    const incoming = call?.phase === "incoming";
    const active = call?.phase === "active";
    if (view === "popup") {
      this.hidden = !primary || !(call || this.pickupState);
      this.el["line-choice"].hidden = true;
    }
    this.el.state.textContent = connectionLabels[connection];
    this.el.state.dataset.ready = String(ready);
    this.el["take-over"].hidden = !primary || connection !== "waiting" || !this.binding?.group.tabChannel;
    const notification = connection === "waiting" ? "This extension is connected in another tab. An active call stays in the tab that answered it." :
      this.notificationLink && !this.pickupID && primary && !call && connection === "offline" ? "Connect your extension to check for a call." : "";
    this.el.notice.hidden = !primary || !(message || notification);
    this.el.notice.textContent = primary ? message || notification : "";
    this.el.login.hidden = !primary || !!call || connection !== "offline" && !this.editingLine;
    this.el["remember-choice"].hidden = !this.scope;
    this.el["remember-hint"].hidden = !this.scope;
    this.el.login.querySelector("button[type=submit]").disabled = !secure;
    this.el["registration-hint"].textContent = !secure ? "Open Home Assistant over HTTPS to use this screen’s microphone and camera." :
      this.lines?.allowed.length > 1 ? "Use a different extension on each device." :
      `Dial ${this.config?.extension} from another Simson phone to reach this screen while it is connected.`;
    this.el.dial.hidden = !ready || this.editingLine || !!call || !["combined", "dialer"].includes(view);
    const showPeople = Boolean(ready && !call && this.config?.siteId && ["combined", "people"].includes(view));
    const openingPeople = showPeople && this.el.people.hidden;
    this.el.people.hidden = !showPeople;
    if (openingPeople && view === "people" && !this.el.people.open) this.el.people.open = true;
    else if (openingPeople && this.el.people.open) void this.loadPeople();
    this.el.camera.checked = shareCamera;
    this.renderCameraChoice();
    this.el.directory.hidden = !ready || !!call || view !== "contacts" && (view !== "combined" || this.config?.contacts.length === 0);
    this.el.alerts.hidden = !primary || !!call || !this.config?.siteId || !["combined", "dialer", "controls"].includes(view);
    this.el.disconnect.hidden = !primary || connection === "offline" && !snapshot.remembered || !!call;
    this.el.disconnect.textContent = connection === "waiting" ? "Cancel waiting" : snapshot.remembered ? "Disconnect and forget" : "Disconnect";
    const group = this.binding?.group;
    this.el["enable-ring"].hidden = !primary || !ready || !!call || !group?.ringEnabled || group.audio?.state === "running" || !globalThis.AudioContext;
    this.el["call-meta"].hidden = !call || !primary && !media;
    const idleMessage = connection !== "ready" && !primary ? "Connect this extension from its call controls." :
      !call && ready && view === "video" ? "Video appears here during a video call." :
      !call && ready && view === "controls" ? "Ready for incoming calls." : "";
    this.el["idle-view"].hidden = !idleMessage;
    this.el["idle-view"].textContent = idleMessage;
    this.el["call-phase"].textContent = active && call.mediaConnection && call.mediaConnection !== "connected" ?
      "Connecting media" : call ? callLabels[call.phase] : "";
    this.el["call-phase"].setAttribute("aria-live", primary ? "polite" : "off");
    const knownPeer = this.config?.contacts.find((entry) => entry.extension === call?.peer) ??
      this.discovered?.phones?.find((entry) => entry.number === call?.peer);
    this.el.peer.textContent = knownPeer?.name || call?.callerName || (call?.peer ? `Extension ${call.peer}` : "Private caller");
    this.el.controls.hidden = !call || !primary;
    this.el.answer.hidden = !incoming;
    if(!incoming){
      this.roomCall=null;this.roomSettings=null;this.el["answer-room"].hidden=true;
    }else if(primary&&this.phone?.call&&this.roomCall!==this.phone.call&&this.ha?.callWS&&this.config.siteId){
      const invitation=this.roomCall=this.phone.call;
      this.ha.callWS({type:"simson_v2/rooms",op:"resolve",site_id:this.config.siteId,extension:this.config.extension}).then(room=>{
        if(!room.endpoint||this.roomCall!==invitation||this.phone?.call!==invitation)return;
        this.roomSettings=room;
        const button=this.el["answer-room"];
        const source=room.microphone==="camera"?"Camera mic":room.microphone==="sip"?"Mic "+room.number:"This mic";
        const output=room.speaker==="display"?"TV audio":room.speaker==="sip"?"Speaker "+(room.output_number||room.number):"This speaker";
        button.textContent=["Answer in room",source,output,(call.video||room.microphone==="camera")&&room.camera,room.display].filter(Boolean).join(" · ");
        button.hidden=false;
      }).catch(()=>{});
    }
    this.el["answer-camera"].hidden = !incoming || !call.video;
    this.el.end.disabled = call?.phase === "ending";
    this.el.end.querySelector("span").textContent = incoming ? "Decline" : active ? "End call" : "Cancel call";
    this.el.mute.hidden = !active;
    this.el.mute.setAttribute("aria-pressed", String(call?.muted ?? false));
    this.el.mute.textContent = call?.muted ? "Unmute" : "Mute";
    this.el.speaker.hidden = !active;
    this.el.speaker.setAttribute("aria-pressed", String(Boolean(call?.speakerMuted)));
    this.el.speaker.querySelector("span").textContent = call?.speakerMuted ? "Unmute speaker" : "Mute speaker";
    const cameraToggle = this.el["toggle-camera"];
    cameraToggle.hidden = !active || !call.video || Boolean(call.room && !local?.getVideoTracks().length);
    cameraToggle.disabled = Boolean(call?.cameraChanging);
    cameraToggle.setAttribute("aria-pressed", String(Boolean(call?.camera)));
    cameraToggle.querySelector("span").textContent = call?.cameraChanging ? "Starting camera…" :
      call?.camera ? "Turn camera off" : "Turn camera on";
    this.el.tones.hidden = !active || !primary;
    this.el.transfer.hidden = !active || !call.outgoing || !primary || !this.config?.transferCode;
    if (!active) this.el["transfer-target"].value = "";
    if (active && primary) this.addKeypad();
    if (!active) this.el.tones.open = false;
    const visibleLocal = media && local?.getVideoTracks().some(track => track.enabled && track.readyState === "live");
    this.el.local.hidden = !visibleLocal;
    if (this.el.local.srcObject !== (visibleLocal ? local : null)) this.el.local.srcObject = visibleLocal ? local : null;
    const playback = media && call && !incoming ? remote : null;
    const videoTracks = (call?.video && playback?.getVideoTracks()) || [];
    const audioPlayer = this.el["remote-audio"];
    audioPlayer.muted = Boolean(call?.speakerMuted || (call?.room && call.roomOutput!=="browser"));
    // Keep the muted inline player independent of audio playback permission.
    this.el.media.hidden = !media || !call?.video || incoming;
    const audioChanged = this.setPlayerTracks(audioPlayer, playback?.getAudioTracks() ?? []);
    const videoChanged = this.setPlayerTracks(this.el.remote, videoTracks);
    if (videoChanged) {
      this.el["video-wait"].textContent = waitingForVideo;
      this.stopVideoCheck();
      this.videoTrackEvents?.abort();
      this.videoTrackEvents = videoTracks.length ? new AbortController() : undefined;
      for (const track of videoTracks) {
        track.addEventListener("unmute", () => this.playMedia([this.el.remote]), { signal: this.videoTrackEvents.signal });
      }
    }
    if (audioChanged || videoChanged || active && previous !== "active") {
      this.el.play.hidden = this.blockedPlayers.size === 0;
      const activated = active && previous !== "active";
      this.playMedia([
        ...(audioChanged || activated ? [audioPlayer] : []),
        ...(videoChanged || activated ? [this.el.remote] : []),
      ]);
    }
    this.el["video-wait"].hidden = this.el.media.hidden;
    this.showFrame();
    if (!this.el["video-wait"].hidden && active) this.checkVideo();
    else if (this.el.media.hidden || !active) {
      this.stopVideoCheck();
      this.el["video-wait"].textContent = waitingForVideo;
    }
    if (primary && incoming && previous !== "incoming") this.el.answer.focus({ preventScroll: true });
    this.watchPickup();
    this.renderPickup();
    this.renderExternalMedia();
  }

  updateDashboardPhone(snapshot, wasRemembered) {
    const user = this.ha?.user?.id;
    if (!user || !this.config.siteId) return;
    const key = `simson.phone.dashboard:${user}`;
    try {
      const site = localStorage.getItem(key);
      if (snapshot.connection === "ready" && site !== this.config.siteId) {
        localStorage.setItem(key, this.config.siteId);
      } else if (wasRemembered && !snapshot.remembered && site === this.config.siteId && this.binding?.group && snapshot.connection === "offline") {
        localStorage.removeItem(key);
      } else {
        return;
      }
      window.dispatchEvent(new Event("simson:dashboard_phone"));
    } catch { /* The phone still works on this screen. */ }
  }
}

export { preparePhone } from "./session.js";

export function browserCallAction(action, options = {}, userId) {
  const { site_id, extension, destination, video = false, camera, mode = "auto", prefix, tone } = options;
  const group = browserLine(site_id, extension, userId);
  const phone = group.phone;
  const state = group.snapshot;
  switch (action) {
    case "state":
      return Object.freeze({ site_id: group.config.siteId, extension: group.config.extension, connection: state.connection, call: state.call ? { ...state.call } : null });
    case "dial":
      if (state.connection !== "ready" || state.call) throw new Error("This Simson line is busy or reconnecting.");
      group.enableRing();
      return phone.dial(dialDestination(destination, mode, prefix), video && mode !== "outside" && group.config.videoEnabled, camera ?? group.shareCamera);
    case "answer": return phone.answer(camera ?? false);
    case "decline":
      if (state.call?.phase === "incoming") return phone.end();
      return;
    case "hangup": return phone.end();
    case "mute": return phone.toggleMute();
    case "speaker": return phone.toggleSpeaker();
    case "camera": return phone.toggleCamera();
    case "dtmf": return phone.dtmf(tone);
    default: throw new Error("Choose a supported Simson browser call action.");
  }
}

window.customCards ??= [];
if (!customElements.get("simson-v2-call-popup")) {
  customElements.define("simson-v2-call-popup", class extends SimsonCallCard { static view = "popup"; });
}
for (const [type, view] of [
  ["simson-v2-call-card", "combined"],
  ["simson-v2-dialer-card", "dialer"],
  ["simson-v2-contacts-card", "contacts"],
  ["simson-v2-people-card", "people"],
  ["simson-v2-controls-card", "controls"],
  ["simson-v2-video-card", "video"],
  ["simson-v2-media-card", "media"],
]) {
  if (!customElements.get(type)) customElements.define(type, class extends SimsonCallCard { static view = view; });
  if (!window.customCards.some((card) => card.type === type)) {
    const { name, description } = views[view];
    window.customCards.push({ type, name: view === "combined" ? name : `Simson · ${name}`, description, preview: true });
  }
}
