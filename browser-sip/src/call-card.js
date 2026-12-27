import { dialDestination, outboundRoutes, planDial, readConfig } from "./config.js";
import { browserLine, idleSnapshot, joinSession, preparePhone, startEarly } from "./session.js";
import { credentialScope } from "./browser-credential.js";
import { askPermissions, forgetStart } from "../../custom_components/simson/www/device.js";
import styles from "./call-card.css";

const waitingForVideo = "Waiting for video from the other device…";
const videoStatus = {
  unnegotiated: "This call has sound only. For a picture, turn on video for both phones in Simson.",
  "no-packets": "Sound works, but this network is not letting the picture through. Try other Wi-Fi or mobile data.",
  "no-frames": "The picture is arriving in pieces. Waiting for a complete one…",
  decoded: "Tap Play to show the picture.",
};
const icon = (name) => `<ha-icon icon="mdi:${name}" aria-hidden="true"></ha-icon>`;

const template = document.createElement("template");
template.innerHTML = `
  <style>${styles}</style>
  <ha-card>
    <header>
      <img class="brand-mark" src="${new URL("brand/icon.png", import.meta.url).href}" alt="" width="36" height="36">
      <div class="heading"><h2 id="title"></h2><p><span id="identity"></span><span id="state" class="state" role="status" hidden></span></p></div>
      <button id="settings-toggle" class="icon" type="button" aria-label="Phone settings" aria-expanded="false" hidden>${icon("cog-outline")}</button>
    </header>
    <section class="card-preview" id="card-preview" hidden>
      <span class="card-icon"><ha-icon id="view-icon" aria-hidden="true"></ha-icon></span>
      <p class="hint" id="preview-description"></p>
    </section>
    <section id="live-controls" hidden>
      <p class="notice" id="notice" role="status" hidden></p>
      <div class="pickup" id="pickup" role="status" hidden>${icon("phone-incoming-outline")}<div><strong id="pickup-title"></strong><p id="pickup-detail"></p></div></div>
      <div class="ask" id="permissions" hidden><p id="permissions-text"></p><button id="allow" type="button">Allow now</button></div>
      <p class="hint" id="idle-view" hidden></p>
      <button id="take-over" type="button" hidden>Use this tab</button>
      <button id="setup" class="primary" type="button" hidden>Set up this device</button>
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
        <button class="primary" type="submit">${icon("phone-check-outline")}<span id="connect-label">Connect</span></button>
      </form>
      <form id="dial" hidden>
        <input id="number" aria-label="Name or number" maxlength="60" autocomplete="off" enterkeyhint="go" placeholder="Name or number">
        <label id="route-choice" hidden>Call with<select id="outbound-route"></select></label>
        <p class="hint" id="route-hint" hidden></p>
        <div class="actions" id="actions" hidden>
          <button class="primary" type="submit" aria-label="Audio call">${icon("phone")}Call</button>
          <button id="video" type="button" aria-label="Video call">${icon("video-outline")}Video</button>
        </div>
      </form>
      <details id="people" hidden>
        <summary>People</summary>
        <p id="people-status" class="hint" role="status"></p>
        <div id="people-list" class="directory"></div>
        <button id="people-refresh" type="button">Refresh people</button>
      </details>
      <div id="directory">
        <ul class="contacts" id="contacts" aria-label="People and phones"></ul>
        <button id="more" class="plain" type="button" hidden></button>
        <p class="hint" id="no-contacts">No other phones here yet.</p>
      </div>
      <div class="call-meta" id="call-meta" hidden>
        <strong id="peer"></strong>
        <span class="hint"><span id="call-phase" role="status"></span><time id="timer" hidden></time></span>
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
      <button id="play" class="primary" type="button" aria-label="Play call media" hidden>${icon("play")}Play</button>
      <div class="controls" id="controls" hidden>
        <button id="mute" type="button" aria-pressed="false">${icon("microphone")}<span>Mute</span></button>
        <button id="toggle-camera" type="button" aria-pressed="false" aria-label="Turn camera on">${icon("video-outline")}<span>Camera</span></button>
        <button id="show-extras" type="button" aria-expanded="false" aria-controls="extras">${icon("dots-horizontal")}<span>More</span></button>
        <button id="end" type="button" class="danger" aria-label="End call">${icon("phone-hangup")}<span>End</span></button>
        <button id="answer-camera" type="button" aria-label="Answer with camera">${icon("video-outline")}<span>Video</span></button>
        <button id="answer" type="button" class="good">${icon("phone")}<span>Answer</span></button>
      </div>
      <div class="controls" id="extras" hidden>
        <button id="speaker" type="button" aria-pressed="false" aria-label="Mute speaker">${icon("volume-high")}<span>Sound</span></button>
        <button id="show-tones" type="button" aria-expanded="false" aria-controls="tones">${icon("dialpad")}<span>Keypad</span></button>
      </div>
      <button id="answer-room" type="button" hidden>Answer in room</button>
      <div class="keypad" id="tones" role="group" aria-label="Keypad tones" hidden></div>
      <form id="transfer" hidden>
        <label>Transfer to extension<input id="transfer-target" inputmode="numeric" pattern="[1-9][0-9]{1,7}" maxlength="8" required></label>
        <button type="submit">Send transfer request</button>
      </form>
      <details id="report" hidden><summary>Connection details</summary><p class="hint" id="report-text"></p></details>
      <div class="settings" id="settings" hidden>
        <label class="choice" id="camera-choice"><input id="camera" type="checkbox"> Send my camera on video calls</label>
        <button id="enable-ring" type="button" hidden>${icon("bell-ring-outline")}Turn on ringing sound</button>
        <button id="line-choice" type="button" hidden>Change extension</button>
        <details id="alerts" hidden>
          <summary>Background call alerts</summary>
          <p id="alert-status" role="status"></p>
          <p class="hint">In the Companion app, allow notifications and sound. On Android, check the Simson incoming calls channel. On iPhone and iPad, allow time-sensitive alerts. Tap Open to answer to join using this device.</p>
          <button type="button" id="refresh-alerts">Check again</button>
        </details>
        <button id="disconnect" type="button">Disconnect</button>
      </div>
    </section>
  </ha-card>`;

const connectionLabels = { offline: "Disconnected", connecting: "Connecting", reconnecting: "Reconnecting", waiting: "Open in another tab", ready: "Ready" };
const callLabels = { dialing: "Calling", ringing: "Ringing", incoming: "Incoming call", connecting: "Answering", active: "In call", ending: "Ending call" };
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
    this.el.number.addEventListener("input", () => { this.renderDial(); this.renderContacts(); });
    this.el["settings-toggle"].addEventListener("click", () => {
      this.settingsOpen = !this.settingsOpen;
      this.render();
    });
    this.el.more.addEventListener("click", () => { this.showAll = !this.showAll; this.renderContacts(); });
    this.el.allow.addEventListener("click", () => void this.allow());
    this.el["show-extras"].addEventListener("click", () => { this.extrasOpen = !this.extrasOpen; this.render(); });
    this.el["show-tones"].addEventListener("click", () => {
      this.tonesOpen = !this.tonesOpen;
      this.render();
    });
    this.el.report.addEventListener("toggle", () => this.watchReport());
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
    this.el.setup.addEventListener("click", () => this.onsetup?.());
    this.el.disconnect.addEventListener("click", () => forgetStart());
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
    if (this.pickupLocal) this.checkPickup();
    this.renderLineChoice();
  }

  set lineSelection(value) {
    this.lines = value;
    this.renderLineChoice();
    if (this.snapshot.connection === "ready") this.lines?.remember(this.config.extension);
  }

  // Without the companion integration there is no people list and no alert check.
  set companion(value) {
    if (this.hasCompanion === value) return;
    this.hasCompanion = value;
    if (this.config) this.render();
  }

  // A device line repairs itself. The card around this one knows how.
  get onsetup() { return this.setUp; }
  set onsetup(value) {
    const changed = Boolean(this.setUp) !== Boolean(value);
    this.setUp = value;
    if (changed && this.config) this.render();
  }

  report(message) { this.binding?.group.report(message); }

  connectFresh(password) { return this.binding?.group.connectFresh(password); }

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

  get phones() {
    return (this.discovered?.phones || []).filter((phone) => /^[1-9][0-9]{1,7}$/.test(phone.number));
  }

  get routes() { return outboundRoutes([...(this.discovered?.routes ?? []), ...this.config.routes]); }

  renderDirectory() {
    if (!this.config) return;
    const selection = this.el["outbound-route"].value;
    const routes = this.routes;
    const options = routes.map((route) => new Option(route.name, route.prefix));
    if (options.length > 1) options.unshift(new Option("Choose a line", ""));
    this.el["outbound-route"].replaceChildren(...options);
    let known = selection;
    try { known ||= localStorage.getItem(`simson.outgoing:${this.scope}`) ?? ""; } catch { /* Ask again next time. */ }
    if (routes.some((route) => route.prefix === known)) this.el["outbound-route"].value = known;
    this.renderDial();
    this.renderContacts();
  }

  // One list: the contacts from the card first, then the phones of this location.
  renderContacts() {
    if (!this.config) return;
    const chosen = this.config.contacts.map((contact) => ({ number: contact.extension, name: contact.name, video: contact.video, chosen: true }));
    const everyone = this.constructor.view === "contacts" && chosen.length ? chosen :
      [...chosen, ...this.phones.filter((phone) => !chosen.some((contact) => contact.number === phone.number))
        .sort((a, b) => (b.online === true) - (a.online === true))];
    const typed = this.constructor.view === "contacts" ? "" : this.el.number.value.trim().toLowerCase();
    const matches = everyone.filter((phone) => !typed || phone.name?.toLowerCase().includes(typed) || phone.number.startsWith(typed));
    const shown = this.showAll || typed ? matches : matches.slice(0, 5);
    const key = JSON.stringify([shown, everyone.length, matches.length, this.showAll, this.config.videoEnabled]);
    if (key === this.contactsKey) return;
    this.contactsKey = key;
    this.el.contacts.replaceChildren(...shown.map((phone) => {
      const row = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "contact";
      const name = document.createElement("span");
      const detail = document.createElement("small");
      name.textContent = phone.name || phone.number;
      detail.textContent = [phone.name && phone.number, phone.online === true ? "Available" : phone.online === false ? "Offline" : ""].filter(Boolean).join(", ");
      const initial = document.createElement("i");
      initial.textContent = (phone.name || phone.number).trim().charAt(0).toUpperCase();
      initial.dataset.online = String(phone.online ?? "");
      initial.setAttribute("aria-hidden", "true");
      const label = document.createElement("span");
      label.className = "label";
      label.append(name, detail);
      button.append(initial, label);
      button.setAttribute("aria-label", `Call ${phone.name || phone.number}`);
      const prefersVideo = Boolean(phone.chosen && phone.video);
      button.addEventListener("click", () => void this.call(prefersVideo, phone.number, true));
      row.append(button);
      if (phone.video && !prefersVideo && this.config.videoEnabled) {
        const video = document.createElement("button");
        video.type = "button";
        video.className = "icon";
        video.innerHTML = icon("video-outline");
        video.setAttribute("aria-label", `Video call ${phone.name || phone.number}`);
        video.addEventListener("click", () => void this.call(true, phone.number, true));
        row.append(video);
      }
      return row;
    }));
    this.el.contacts.hidden = !shown.length;
    this.el.more.hidden = Boolean(typed) || matches.length <= 5;
    this.el.more.textContent = this.showAll ? "Show fewer" : `Show all ${matches.length}`;
    this.el["no-contacts"].hidden = everyone.length > 0;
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
    if (this.el.tones.childElementCount) return;
    for (const tone of "123456789*0#") {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = tone;
      button.setAttribute("aria-label", `Send ${tone}`);
      button.addEventListener("click", () => this.phone?.dtmf(tone));
      this.el.tones.append(button);
    }
  }

  // Ask for the microphone and camera while nobody is waiting on the line.
  async checkPermissions() {
    if (this.permissionsChecked || !navigator.permissions?.query) return;
    this.permissionsChecked = true;
    const [microphone, camera] = await Promise.all(["microphone", "camera"].map((name) =>
      navigator.permissions.query({ name }).then(({ state }) => state).catch(() => "unknown")));
    this.missing = microphone === "denied" ? "blocked" : microphone === "prompt" ? "microphone" :
      camera === "prompt" && this.config?.videoEnabled !== false && this.viewAccess.shareCamera ? "camera" : "";
    this.renderPermissions();
  }

  renderPermissions() {
    const visible = Boolean(this.missing && this.viewAccess.primary && this.snapshot.connection === "ready" && !this.snapshot.call && this.constructor.view !== "popup");
    this.el.permissions.hidden = !visible;
    this.el.allow.hidden = this.missing === "blocked";
    this.el["permissions-text"].textContent = this.missing === "blocked" ?
      "The microphone is blocked. Allow it for Home Assistant in the settings of this browser or app, then reload." :
      `Allow the ${this.missing === "camera" ? "camera" : "microphone and camera"} now, so your first call starts without questions.`;
  }

  async allow() {
    const result = await askPermissions({ camera: this.config.videoEnabled });
    this.missing = result.microphone === "granted" ? "" : "blocked";
    this.renderPermissions();
  }

  watchReport() {
    clearInterval(this.reportTimer);
    if (!this.el.report.open || this.snapshot.call?.phase !== "active") return;
    const show = async () => {
      const report = await this.phone?.mediaReport().catch(() => null);
      if (!report) return;
      this.el["report-text"].textContent = [
        report.route === "relay" ? "Connected through a relay" : report.route === "direct" ? "Connected directly" : "No connection yet",
        report.delay !== null && `${report.delay} ms delay`,
        `${report.audioLoss}% of sound lost`,
        this.snapshot.call?.video && (report.video ? `picture ${report.video}, ${report.videoLoss}% lost` : `no picture yet, ${report.videoPackets} packets received`),
      ].filter(Boolean).join(", ") + ".";
    };
    void show();
    this.reportTimer = setInterval(show, 3_000);
  }

  tick() {
    const call = this.snapshot.call;
    if (call?.phase !== "active") {
      clearInterval(this.clock);
      this.clock = this.started = undefined;
      this.el.timer.hidden = true;
      return;
    }
    this.started ??= Date.now();
    this.clock ??= setInterval(() => this.tick(), 1_000);
    const seconds = Math.floor((Date.now() - this.started) / 1000);
    this.el.timer.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    this.el.timer.hidden = false;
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
    this.el["relay-settings"].hidden = !config.relay;
    this.contactsKey = undefined;
    this.renderDirectory();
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
    clearInterval(this.reportTimer);
    clearInterval(this.clock);
    this.clock = undefined;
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
    this.pickupLocal = false;
    clearTimeout(this.pickupTimer);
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
    }).catch((error) => {
      if (this.pickupWatch !== subscription) return;
      if (error?.code === "unknown_command") {
        // No companion integration. The live calls sensor knows the call too.
        this.pickupLocal = true;
        this.pickupTimer = setTimeout(() => this.checkPickup(true), 5_000);
        this.checkPickup();
        return;
      }
      this.pickupState = null;
      this.renderPickup();
    });
  }

  checkPickup(late = false) {
    const calls = Object.values(this.ha?.states ?? {}).filter(({ attributes }) => attributes?.simson_calls).flatMap(({ attributes }) => attributes.calls ?? []);
    const ringing = calls.find((call) => call.id === this.pickupID && call.phase === "ringing");
    if (!ringing && !late && !this.pickupState) return;
    this.pickupState = ringing ? { extension: this.config.extension, caller: "Incoming call" } : null;
    if (ringing) preparePhone();
    this.renderPickup();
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
        if (this.config.entryId) this.binding.group.useIce(() => this.ha.callWS({ type: "simson/ice_servers", config_entry_id: this.config.entryId }));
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

  get dialPlan() { return planDial(this.el.number.value, this.phones, this.config ? this.routes : []); }

  renderDial() {
    if (!this.config) return;
    const { kind } = this.dialPlan;
    const routes = this.routes;
    const outside = kind === "outside";
    this.el.actions.hidden = kind === "empty";
    this.el["route-choice"].hidden = !outside || routes.length < 2;
    this.el["outbound-route"].required = outside && routes.length > 1;
    this.el["route-hint"].hidden = !outside || routes.length > 1;
    this.el["route-hint"].textContent = routes.length ? `Uses ${routes[0].name}.` : "This extension has no line for outside calls. Allow it on a line in Simson.";
    this.el.video.hidden = outside || this.config.videoEnabled === false;
    const ready = kind === "inside" || outside && routes.length > 0;
    this.el.video.disabled = this.el.dial.querySelector("[type=submit]").disabled = !ready;
  }

  async call(video, destination, contact = false) {
    try {
      if (!this.phone) return;
      this.binding.group.enableRing();
      let number = destination;
      if (!contact) {
        const plan = this.dialPlan;
        if (plan.kind === "empty") return;
        if (plan.kind === "name") throw new Error("Nobody here has that name. Pick someone from the list or enter a number.");
        const routes = this.routes;
        const prefix = routes.length === 1 ? routes[0].prefix : this.el["outbound-route"].value;
        if (plan.kind === "outside" && !prefix) throw new Error("Choose which line to call with.");
        number = dialDestination(plan.number, plan.kind === "outside" ? "outside" : "auto", prefix);
        if (plan.kind === "outside") {
          video = false;
          try { localStorage.setItem(`simson.outgoing:${this.scope}`, prefix); } catch { /* Ask again next time. */ }
        }
      }
      if (number === this.config.extension) throw new Error("That is this phone. Choose someone else.");
      await this.phone.dial(number, Boolean(video && this.config.videoEnabled), this.binding.group.shareCamera);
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
    const wasRejected = this.snapshot.rejected;
    if (snapshot.remembered !== wasRemembered) this.el.remember.checked = Boolean(snapshot.remembered);
    this.snapshot = snapshot;
    this.viewAccess = access;
    if (this.config?.siteId && this.config.keepConnected && this.ha?.user?.id && this.constructor.view !== "popup" &&
        (snapshot.connection === "ready" || wasRemembered && !snapshot.remembered)) {
      this.updateDashboardPhone(snapshot, wasRemembered);
    }
    if (snapshot.connection === "ready") this.lines?.remember(this.config?.extension);
    if (snapshot.rejected && !wasRejected && access.primary) this.onrejected?.();
    if (snapshot.connection === "ready" && access.primary) {
      this.onready?.();
      void this.checkPermissions();
    }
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
    if (previous === "active" && !active || snapshot.call === null) this.tonesOpen = this.extrasOpen = false;
    this.el["settings-toggle"].hidden = !primary || !!call || view === "popup" || !this.config;
    this.el["settings-toggle"].setAttribute("aria-expanded", String(Boolean(this.settingsOpen)));
    this.el.settings.hidden = !this.settingsOpen || this.el["settings-toggle"].hidden;
    this.el.state.textContent = connectionLabels[connection];
    this.el.state.dataset.ready = String(ready);
    this.el["take-over"].hidden = !primary || connection !== "waiting" || !this.binding?.group.tabChannel;
    const notification = connection === "waiting" ? "This extension is connected in another tab. An active call stays in the tab that answered it." :
      this.notificationLink && !this.pickupID && primary && !call && connection === "offline" ? "Connect your extension to check for a call." : "";
    this.el.notice.hidden = !primary || !(message || notification);
    this.el.notice.textContent = primary ? message || notification : "";
    this.el.login.hidden = !primary || !!call || connection !== "offline" && !this.editingLine;
    // A line that belongs to this device never asks for a password.
    this.el.setup.hidden = this.el.login.hidden || !this.setUp || this.editingLine;
    if (!this.el.setup.hidden) this.el.login.hidden = true;
    this.el["remember-choice"].hidden = !this.scope;
    this.el["remember-hint"].hidden = !this.scope;
    this.el.login.querySelector("button[type=submit]").disabled = !secure;
    this.el["registration-hint"].textContent = !secure ? "Open Home Assistant over HTTPS to use this screen’s microphone and camera." :
      this.lines?.allowed.length > 1 ? "Use a different extension on each device." :
      `Dial ${this.config?.extension} from another Simson phone to reach this screen while it is connected.`;
    this.el.dial.hidden = !ready || this.editingLine || !!call || !["combined", "dialer"].includes(view);
    const showPeople = Boolean(ready && !call && this.config?.siteId && view === "people");
    const openingPeople = showPeople && this.el.people.hidden;
    this.el.people.hidden = !showPeople;
    if (openingPeople && view === "people" && !this.el.people.open) this.el.people.open = true;
    else if (openingPeople && this.el.people.open) void this.loadPeople();
    this.el.camera.checked = shareCamera;
    this.el["camera-choice"].hidden = this.config?.videoEnabled === false;
    this.el.directory.hidden = !ready || !!call || this.editingLine || !["contacts", "combined"].includes(view);
    if (ready && previous && !call && this.el.number.value) { this.el.number.value = ""; this.renderDial(); this.renderContacts(); }
    this.el.alerts.hidden = !this.config?.siteId || this.hasCompanion === false;
    this.renderPermissions();
    this.el.disconnect.hidden = connection === "offline" && !snapshot.remembered;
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
      "Connecting" : call ? callLabels[call.phase] : "";
    this.tick();
    const extras = Boolean(active && primary && this.extrasOpen);
    this.el.report.hidden = !extras;
    if (!extras) this.el.report.open = false;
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
    this.el.end.querySelector("span").textContent = incoming ? "Decline" : active ? "End" : "Cancel";
    this.el.end.setAttribute("aria-label", incoming ? "Decline" : active ? "End call" : "Cancel call");
    this.el.mute.hidden = !active;
    this.el.mute.setAttribute("aria-pressed", String(call?.muted ?? false));
    this.el.mute.querySelector("span").textContent = call?.muted ? "Unmute" : "Mute";
    this.el.mute.firstElementChild.setAttribute("icon", call?.muted ? "mdi:microphone-off" : "mdi:microphone");
    this.el["show-extras"].hidden = !active;
    this.el["show-extras"].setAttribute("aria-expanded", String(extras));
    this.el.extras.hidden = !extras;
    this.el.speaker.setAttribute("aria-pressed", String(Boolean(call?.speakerMuted)));
    this.el.speaker.setAttribute("aria-label", call?.speakerMuted ? "Unmute speaker" : "Mute speaker");
    this.el.speaker.firstElementChild.setAttribute("icon", call?.speakerMuted ? "mdi:volume-off" : "mdi:volume-high");
    const cameraToggle = this.el["toggle-camera"];
    cameraToggle.hidden = !active || !call.video || Boolean(call.room && !local?.getVideoTracks().length);
    cameraToggle.disabled = Boolean(call?.cameraChanging);
    cameraToggle.setAttribute("aria-pressed", String(Boolean(call?.camera)));
    cameraToggle.setAttribute("aria-label", call?.cameraChanging ? "Starting camera…" : call?.camera ? "Turn camera off" : "Turn camera on");
    cameraToggle.querySelector("span").textContent = call?.cameraChanging ? "Starting…" : "Camera";
    cameraToggle.firstElementChild.setAttribute("icon", call?.camera ? "mdi:video" : "mdi:video-off-outline");
    this.el["show-tones"].setAttribute("aria-expanded", String(Boolean(this.tonesOpen)));
    this.el.tones.hidden = !extras || !this.tonesOpen;
    this.el.transfer.hidden = !extras || !call.outgoing || !this.config?.transferCode;
    if (!active) this.el["transfer-target"].value = "";
    if (active && primary) this.addKeypad();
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

// Connect the remembered phone of this browser while Home Assistant still loads.
export function startPhone({ user, config }) {
  const line = readConfig(config);
  return startEarly(line, credentialScope(line, user));
}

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
