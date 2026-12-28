// Simson room card: join any camera, microphone, speaker and screen into one phone.
//
// Home Assistant runs the call, so it goes on when this page closes. The card
// shows the devices from the point of view of the people in the call: what they
// see and hear, and what you see and hear.

import { canPlayLive, livePicture } from "./live-picture.js";

const STYLE = `
:host{display:block;--line:var(--divider-color,#dfe3e6);--quiet:var(--secondary-text-color,#535a60);--accent:var(--primary-color,#174cc2);--good:var(--success-color,#287d45);--bad:var(--error-color,#b42318);--field:var(--secondary-background-color,#f4f5f7);color:var(--primary-text-color);font:14px/1.5 var(--paper-font-body1_-_font-family,system-ui)}
*{box-sizing:border-box}[hidden]{display:none!important}
ha-card{display:grid;gap:16px;padding:16px;background:var(--ha-card-background,var(--card-background-color,#fff));container-type:inline-size}
header{display:flex;align-items:center;gap:12px}
.simson-mark{display:block;flex:none;width:36px;height:36px;border-radius:9px}
.who{flex:1;min-width:0}h2{margin:0;font-size:18px;font-weight:600;line-height:1.35;overflow-wrap:anywhere}
p{margin:0}.quiet{color:var(--quiet);font-size:13px}
.state{display:flex;align-items:center;gap:6px;color:var(--quiet);font-size:13px}
.state::before{content:"";flex:none;width:8px;height:8px;border-radius:50%;background:var(--warning-color,#c77700)}
.state[data-ready=true]::before{background:var(--good)}
.rooms{display:flex;gap:4px;margin:0 -4px;overflow-x:auto;scrollbar-width:none}
.rooms button{flex:none;min-height:40px;padding:6px 12px;border-color:transparent;font-weight:500;color:var(--quiet)}
.rooms button[aria-pressed=true]{color:var(--primary-text-color);background:var(--field)}
.path{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.device{position:relative;display:grid;grid-template-columns:24px minmax(0,1fr);gap:2px 10px;align-items:center;min-height:76px;padding:12px 14px;border:1px solid var(--line);border-radius:14px}
.device ha-icon{grid-row:1/3;color:var(--quiet);--mdc-icon-size:24px}
.device.live{border-color:var(--good)}.device.live ha-icon{color:var(--good)}
.device .label{color:var(--quiet);font-size:13px;line-height:1.4}
.device .value{overflow:hidden;font-size:15px;font-weight:500;line-height:1.45;text-overflow:ellipsis;white-space:nowrap}
.device select{position:absolute;inset:0;width:100%;height:100%;min-height:0;opacity:0;cursor:pointer}
.device:focus-within{outline:2px solid var(--accent);outline-offset:2px}
.device:has(select:not(:disabled)):hover{background:var(--field)}
@container(max-width:340px){.path{grid-template-columns:1fr}}
.call{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end}.call label{flex:1 1 180px}.call .main{flex:1 1 130px}
label{display:grid;gap:6px;font-size:13px;font-weight:500}
input:not([type=checkbox]),label select{width:100%;min-width:0;min-height:48px;padding:10px 14px;border:1px solid var(--line);border-radius:12px;background:var(--field);color:inherit;font:inherit;font-size:16px}
button{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:44px;padding:8px 16px;border:1px solid var(--line);border-radius:12px;background:transparent;color:inherit;font:inherit;font-weight:600;line-height:1.4;cursor:pointer;touch-action:manipulation}
button ha-icon{--mdc-icon-size:20px}button.icon{flex:none;width:44px;padding:0;border-color:transparent;color:var(--quiet)}
button:hover:not(:disabled,.main,.good,.bad){background-color:color-mix(in srgb,currentColor 8%,transparent)}button:disabled{opacity:.45;cursor:default}
button.main{min-height:48px;padding-inline:22px;border-color:transparent;background:var(--accent);color:var(--text-primary-color,#fff)}
button.big{width:100%;min-height:60px;border-radius:16px;font-size:17px}button.big span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.one{display:grid;gap:6px;justify-items:center}button.text{border-color:transparent;color:var(--quiet);font-weight:500}
.people{display:grid;gap:8px}.people button{justify-content:flex-start;min-height:52px;padding-inline:16px;font-size:16px;text-align:start}.people .quiet{font-weight:500}
.row{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px}.row span{flex:1 1 160px}
button.good{min-height:48px;border-color:transparent;background:var(--good);color:#fff}button.bad{min-height:48px;border-color:transparent;background:var(--bad);color:#fff}
button.main:hover:not(:disabled),button.good:hover,button.bad:hover{filter:brightness(.92)}
:is(button,input,label select):focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.live-call{display:grid;gap:12px;text-align:center}.live-call strong{font-size:24px;font-weight:600;line-height:1.3;overflow-wrap:anywhere}
.live-call .buttons{display:flex;gap:10px}.live-call .buttons button{flex:1}
.picture{overflow:hidden;border-radius:14px;background:#11151b}.picture video{display:block;width:100%;max-height:70vh;min-height:140px;object-fit:contain}
time{font-variant-numeric:tabular-nums}
.notice{padding:10px 12px;border-radius:10px;background:color-mix(in srgb,var(--warning-color,#c77700) 12%,transparent);font-size:14px}
.error{background:color-mix(in srgb,var(--bad) 12%,transparent)}
.approve{display:grid;gap:12px}
a.main{display:flex;align-items:center;justify-content:center;min-height:48px;padding:8px 22px;border-radius:12px;background:var(--accent);color:var(--text-primary-color,#fff);font-weight:600;text-decoration:none}
a.main:hover{filter:brightness(.92)}a.main:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.settings{display:grid;gap:16px}
.check{display:flex;align-items:center;gap:10px;min-height:36px;font-size:14px;font-weight:400}.check input{flex:none;width:18px;height:18px;margin:0;accent-color:var(--accent)}
fieldset{display:grid;margin:0;padding:0;border:0}legend{padding:0;font-size:13px;font-weight:500}
.remove{justify-self:start;padding-inline:4px;border-color:transparent;color:var(--bad)}
a{color:var(--accent)}
`;

const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (value === true) node.setAttribute(key, "");
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  node.append(...children.flat(Infinity).filter((child) => child != null && child !== false));
  return node;
};
const icon = (name) => el("ha-icon", { icon: `mdi:${name}`, "aria-hidden": "true" });
const PLAY_MEDIA = 512;
const lineWords = { ready: "Ready", connecting: "Connecting", reconnecting: "Reconnecting", login_rejected: "Connecting" };
const callWords = { calling: "Calling", ringing: "is calling this room", connecting: "Connecting", active: "In call" };

// Everything a room can use, in the words of the person who set up the house.
export function devices(states, entryId, room, rooms = [room]) {
  const pictures = new Set(rooms.map((item) => item?.picture));
  const list = (domain, accept = () => true) => Object.entries(states)
    .filter(([id, state]) => id.startsWith(`${domain}.`) && accept(state.attributes ?? {}, id))
    .map(([id, state]) => [id, state.attributes?.friendly_name || id]).sort((a, b) => a[1].localeCompare(b[1]));
  const plays = (attributes) => (attributes.supported_features & PLAY_MEDIA) > 0;
  const phones = Object.values(states).map(({ attributes }) => attributes)
    .filter((phone) => phone?.simson_extension && phone.config_entry_id === entryId && !phone.gateway && phone.enabled !== false && phone.simson_extension !== room?.extension)
    .map((phone) => ({ id: phone.endpoint_id, number: String(phone.simson_extension), name: phone.name || "" }))
    .sort((a, b) => a.number.localeCompare(b.number, undefined, { numeric: true }));
  return { cameras: list("camera", (_, id) => !pictures.has(id)), players: list("media_player", plays), screens: list("media_player", (attributes) => plays(attributes) && attributes.device_class !== "speaker"), phones };
}

class SimsonRoomCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._data = null;
    this._chosen = "";
    this._open = false;
    this._message = "";
    this._other = false;
    try { this._chosen = localStorage.getItem("simson.room") || ""; } catch { /* Start with the first room. */ }
    // A finger on a button, or an open list, must not lose what is under it.
    this.shadowRoot.addEventListener("pointerdown", (event) => { this._pressed = true; this._listOpen = event.target.matches("select"); });
    this.shadowRoot.addEventListener("change", () => { this._listOpen = false; });
    this.shadowRoot.addEventListener("focusout", (event) => { if (event.target.matches("select")) { this._listOpen = false; setTimeout(() => this._draw()); } });
    this._released = () => { if (this._pressed) setTimeout(() => { this._pressed = false; this._draw(); }); };
  }

  setConfig(config) { this._config = config || {}; this._drawn = ""; this._draw(); }
  set hass(value) {
    const connection = this._hass?.connection;
    this._hass = value;
    if (this._picture?.card) this._picture.card.hass = value;
    if (connection !== value?.connection) this._watch();
    this._draw();
  }
  connectedCallback() { for (const name of ["pointerup", "pointercancel"]) window.addEventListener(name, this._released, true); this._watch(); this._draw(); this._clock = setInterval(() => this._tick(), 1_000); }
  disconnectedCallback() { for (const name of ["pointerup", "pointercancel"]) window.removeEventListener(name, this._released, true); this._pressed = this._listOpen = false; this._leave(); clearInterval(this._clock); clearTimeout(this._retry); this._hidePicture(); this._drawn = ""; }

  get _site() {
    return Object.values(this._hass?.states ?? {}).map(({ attributes }) => attributes)
      .find((site) => site?.simson_voice && site.config_entry_id && (!this._config.config_entry_id || site.config_entry_id === this._config.config_entry_id));
  }
  get _room() {
    const rooms = this._data?.rooms ?? [];
    const wanted = this._config.room;
    if (wanted) return rooms.find((room) => room.id === wanted || room.name.toLowerCase() === String(wanted).toLowerCase());
    return rooms.find((room) => room.id === this._chosen) ?? rooms[0];
  }

  _leave() {
    const stop = this._stop;
    this._stop = this._watching = null;
    if (stop) void Promise.resolve(stop()).catch(() => {});
  }

  _watch() {
    const entry = this._site?.config_entry_id;
    const connection = this._hass?.connection;
    if (!this.isConnected || !entry || !connection?.subscribeMessage || this._watching?.entry === entry && this._watching.connection === connection) return;
    this._leave();
    const watching = this._watching = { entry, connection };
    connection.subscribeMessage((data) => {
      if (this._watching !== watching) return;
      this._data = data;
      this._draw();
    }, { type: "simson/rooms", config_entry_id: entry }).then((stop) => {
      if (this._watching === watching) this._stop = stop;
      else void Promise.resolve(stop()).catch(() => {});
    }).catch((error) => {
      if (this._watching !== watching) return;
      this._watching = null;
      this._message = error?.message || "Rooms are not available yet.";
      this._draw();
      this._retry = setTimeout(() => this._watch(), 5_000);
    });
  }

  async _do(work) {
    if (this._busy) return;
    this._busy = true;
    this._message = "";
    this._draw();
    try { await work(); } catch (error) { this._message = error?.message || "That did not work. Try again."; }
    this._busy = false;
    this._draw();
  }
  _service(service, data = {}) { return this._do(() => this._hass.callService("simson", service, { room: this._room.id, ...data })); }
  _save(settings, room = this._room) {
    return this._do(async () => {
      const { room: saved } = await this._hass.callWS({ type: "simson/save_room", config_entry_id: this._site.config_entry_id, ...(room ? { room_id: room.id } : {}), settings });
      if (!room) { this._choose(saved.id); this._open = true; }
    });
  }
  _choose(id) {
    this._chosen = id;
    this._other = this._picking = false;
    this._message = "";
    try { localStorage.setItem("simson.room", id); } catch { /* Choose again next time. */ }
    this._draw();
  }

  _tick() {
    const time = this.shadowRoot.querySelector("time");
    const room = this._room;
    if (!time || !room?.since) return;
    const seconds = Math.max(0, Math.floor(Date.now() / 1000 - room.since));
    time.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  }

  // Home Assistant sends many updates. Draw only when something here changed,
  // and keep what someone is typing, pressing or choosing.
  _draw() {
    if (!this._hass || !this.isConnected) return;
    if (!this._watching && this._site) this._watch();
    const site = this._site;
    const room = this._room;
    const found = site ? devices(this._hass.states, site.config_entry_id, room, this._data?.rooms) : { cameras: [], players: [], screens: [], phones: [] };
    const key = JSON.stringify([!!site, this._data, room?.id, found, this._open, this._message, this._busy, this._other, this._target, this._picking, this._adding, this._hass.user?.is_admin]);
    if (key === this._drawn) return;
    if (this._drawn && (this._pressed || this._listOpen && !this._busy && room?.call === this._call)) return;
    const active = this.shadowRoot.activeElement;
    const typed = [...this.shadowRoot.querySelectorAll("input:not([type=checkbox])")].filter((input) => input.id && input.value !== input.defaultValue)
      .map((input) => [input.id, input.value, input === active ? input.selectionStart : null]);
    this._drawn = key;
    this._call = room?.call;
    const focus = active?.id;
    this._admin = this._hass.user?.is_admin === true;
    this.shadowRoot.replaceChildren(el("style", {}, STYLE), el("ha-card", {}, this._content(site, room, found)));
    if (focus) this.shadowRoot.getElementById(focus)?.focus({ preventScroll: true });
    for (const [id, value, at] of typed) {
      const input = this.shadowRoot.getElementById(id);
      if (!input) continue;
      input.value = value;
      if (at !== null) input.setSelectionRange(at, at);
    }
    this._tick();
  }

  _content(site, room, found) {
    const title = this._config.title || room?.name || "Rooms";
    const approve = this._approve();
    // The sign-in notice already explains why a room cannot connect.
    const problem = this._message || !approve && room?.problem;
    const head = (state, ready) => el("header", {}, this.brandImage?.(), el("div", { class: "who" }, el("h2", {}, title), state && el("p", { class: "state", role: "status", "data-ready": String(ready) }, state)),
      room && this._admin && !this._adding && room.call === "idle" && el("button", { class: "icon", id: "settings", type: "button", "aria-label": this._open ? "Close settings" : "Room settings", "aria-expanded": String(this._open), onclick: () => { this._open = !this._open; this._draw(); } }, icon(this._open ? "close" : "cog-outline")));
    const notice = problem && el("p", { class: `notice${this._message ? " error" : ""}`, role: "alert" }, problem);
    if (!site) return [head(), el("p", { class: "quiet" }, "Connect a Simson location in Home Assistant first.")];
    if (!this._data) return [head("Loading", false), notice];
    if (this._adding || !room) return [head(), approve ?? this._first(notice)];
    const idle = room.call === "idle";
    if (idle) this._hidePicture();
    return [
      this._tabs(room),
      head(idle ? (this._open ? `Extension ${room.extension}` : lineWords[room.line] ?? "Connecting") : null, room.line === "ready"),
      idle ? null : this._live(room, found),
      approve,
      notice,
      idle && (this._open && this._admin ? this._settings(room, found) : [this._unfinished(room), this._dial(room, found)]),
    ];
  }

  // Older sign-ins cannot make rooms. Say where to go before anything is typed.
  _approve() {
    if (this._data?.can_connect !== false) return null;
    if (!this._admin) return el("p", { class: "notice", role: "alert" }, "Rooms need one more sign-in. Ask whoever manages your Home Assistant to open Settings, Devices & services, Simson, Reconfigure.");
    return el("div", { class: "approve" },
      el("p", { class: "notice", role: "alert" }, "Rooms need you to sign in to Simson once more. Open Simson settings, press Reconfigure next to Simson, and sign in."),
      el("a", { class: "main", href: "/config/integrations/integration/simson" }, "Open Simson settings"));
  }

  _tabs(room) {
    const rooms = this._data.rooms;
    if (this._config.room || rooms.length < 2) return null;
    return el("div", { class: "rooms", role: "group", "aria-label": "Rooms" }, rooms.map((item) =>
      el("button", { type: "button", "aria-pressed": String(item.id === room.id), onclick: () => this._choose(item.id) }, item.name)));
  }

  _first(notice) {
    const adding = this._data.rooms.length > 0;
    if (!this._admin) return el("p", { class: "quiet" }, "Ask your Home Assistant administrator to add a room.");
    const name = el("input", { id: "name", maxlength: 60, placeholder: "Living room", autocomplete: "off", required: true });
    return el("form", { class: "settings", onsubmit: (event) => {
      event.preventDefault();
      const value = name.value.trim();
      if (value) void this._save({ name: value }, null).then(() => { if (!this._message) { this._adding = false; this._draw(); } });
    } },
    el("p", { class: "quiet" }, "A room is a phone made of your own devices. Pick any camera, microphone, speaker and TV, then call from it or let it answer."),
    notice, el("label", {}, "Room name", name),
    el("div", { class: "call" }, el("button", { class: "main", type: "submit", disabled: this._busy }, this._busy ? "Adding…" : "Add room"),
      adding && el("button", { type: "button", onclick: () => { this._adding = false; this._message = ""; this._draw(); } }, "Cancel")));
  }

  _device({ label, glyph, live, value, options, change }) {
    const current = options.find(([id]) => id === value);
    const rows = current ? options : [[value, "Not available"], ...options];
    const select = el("select", { id: `pick-${label.replace(/ /g, "-")}`, "aria-label": label, disabled: !this._admin || this._busy || this._room.call !== "idle", onchange: (event) => change(event.target.value) },
      rows.map(([id, name]) => el("option", { value: id, selected: id === value }, name)));
    return el("div", { class: `device${live ? " live" : ""}` }, icon(glyph), el("span", { class: "label" }, label), el("span", { class: "value" }, (current ?? rows[0])[1]), select);
  }

  _unfinished(room) {
    if (!this._admin || room.microphone !== "none" || room.camera && room.send_video) return null;
    return el("div", { class: "notice row" }, el("span", {}, "This room has no camera or microphone yet."),
      el("button", { type: "button", onclick: () => { this._open = true; this._draw(); } }, "Choose devices"));
  }

  _path(room, { cameras, players, screens, phones }) {
    const active = room.call === "active";
    const phoneRows = phones.map((phone) => [`phone:${phone.id}`, phone.name ? `Phone: ${phone.name}` : `Phone ${phone.number}`]);
    const sees = room.send_video && room.camera ? room.camera : "";
    return el("div", { class: "path" },
      this._device({ label: "They see", glyph: "cctv", live: active && room.sending_video, value: sees, options: [["", "Nothing"], ...cameras],
        change: (id) => this._save({ camera: id || (room.microphone === "camera" ? room.camera : ""), send_video: Boolean(id) }) }),
      this._device({ label: "You see", glyph: "television", live: active && room.receiving_video, value: room.screen, options: [["none", "This dashboard"], ...screens],
        change: (id) => this._save({ screen: id }) }),
      this._device({ label: "They hear", glyph: "microphone-outline", live: active && room.microphone !== "none", value: room.microphone,
        options: [["none", "Nothing"], ...(room.camera ? [["camera", "Camera’s mic"]] : []), ...phoneRows, ...cameras.filter(([id]) => id !== room.camera).map(([id, name]) => [id, `${name} microphone`])],
        change: (id) => this._save({ microphone: id }) }),
      this._device({ label: "You hear", glyph: "volume-high", live: active && room.speaker !== "none", value: room.speaker,
        options: [["none", "Nothing"], ...(room.screen !== "none" ? [["screen", "TV, with picture"]] : []), ...phoneRows, ...players],
        change: (id) => this._save({ speaker: id }) }));
  }

  // Most rooms always call the same place, so that is one button.
  _dial(room, { phones }) {
    const target = this._target?.room === room.id ? this._target.number : room.target;
    const person = phones.find((phone) => phone.number === target);
    const ready = !this._busy && room.line === "ready";
    if (target && !this._picking) {
      return el("div", { class: "one" },
        el("button", { class: "main big", id: "start", type: "button", disabled: !ready, onclick: () => void this._service("start_room_call", { to: target }) }, icon("phone"),
          el("span", {}, this._busy ? "One moment…" : `Call ${person?.name || target}`)),
        el("button", { class: "text", id: "other", type: "button", onclick: () => { this._picking = true; this._draw(); } }, "Call someone else"));
    }
    const pick = (number) => {
      this._picking = this._other = false;
      this._target = { room: room.id, number };
      if (this._admin && !room.target) void this._save({ target: number }); else this._draw();
    };
    if (this._other) {
      const number = el("input", { id: "number", inputmode: "tel", maxlength: 24, autocomplete: "off", placeholder: "+230 5123 4567", required: true });
      return el("form", { class: "call", onsubmit: (event) => {
        event.preventDefault();
        void this._service("start_room_call", { to: number.value.trim() }).then(() => { if (!this._message) { this._other = this._picking = false; this._draw(); } });
      } }, el("label", {}, "Number with country code", number), el("button", { class: "main", type: "submit", disabled: !ready }, icon("phone"), this._busy ? "One moment…" : "Call"),
      el("button", { class: "text", type: "button", onclick: () => { this._other = false; this._draw(); } }, "Back"));
    }
    return el("div", { class: "people", role: "group", "aria-label": "Who to call" },
      phones.map((phone) => el("button", { type: "button", onclick: () => pick(phone.number) }, phone.name || phone.number)),
      el("button", { type: "button", class: "quiet", onclick: () => { this._other = true; this._draw(); } }, "Another number"));
  }

  _live(room, { phones }) {
    const ringing = room.call === "ringing";
    const called = room.peer_name === room.peer ? "" : room.peer_name;
    const name = phones.find((phone) => phone.number === room.peer)?.name || called || (room.peer ? `Extension ${room.peer}` : "Unknown caller");
    let picture = null;
    if (room.receiving_video && room.picture) picture = this._showPicture(room);
    else this._hidePicture();
    return el("section", { class: "live-call", "aria-live": "polite" }, picture, el("div", {}, el("strong", {}, name),
      el("p", { class: "quiet" }, callWords[room.call], room.call === "active" && room.since ? [" ", el("time", {})] : null)),
    el("div", { class: "buttons" },
      ringing && el("button", { class: "good", type: "button", disabled: this._busy, onclick: () => void this._service("answer_room_call") }, icon("phone"), "Answer"),
      el("button", { class: "bad", type: "button", disabled: this._busy, onclick: () => void this._service("end_room_call") }, icon("phone-hangup"), ringing ? "Decline" : room.call === "active" ? "End call" : "Cancel")));
  }

  _hidePicture() {
    this._picture?.stop?.();
    this._picture = null;
  }

  // The same frame stays in use while the card is drawn again, so the picture never restarts.
  _showPicture(room) {
    const known = this._picture;
    if (known?.room === room.id && known.since === room.since) {
      if (known.video) queueMicrotask(() => known.video.play().catch(() => {}));
      return known.frame;
    }
    this._hidePicture();
    const picture = this._picture = { room: room.id, since: room.since, frame: el("div", { class: "picture" }) };
    if (canPlayLive()) {
      const { video, stop } = livePicture(() => this._hass, room.id);
      Object.assign(picture, { video, stop });
      picture.frame.append(video);
    } else void this._loadPicture(room.picture, picture);
    return picture.frame;
  }

  // For browsers without media source support. It is a few seconds behind.
  async _loadPicture(entity, picture) {
    try {
      const helpers = await window.loadCardHelpers();
      picture.card = helpers.createCardElement({ type: "picture-entity", entity, camera_view: "live", show_name: false, show_state: false });
      picture.card.hass = this._hass;
      picture.frame.replaceChildren(picture.card);
    } catch { /* The TV and the camera entity still show it. */ }
  }

  _settings(room, found) {
    const { phones } = found;
    const allowed = new Set(room.allowed);
    const echo = room.microphone !== "none" && (room.speaker === "screen" || room.speaker.startsWith("media_player."));
    const known = !room.target || phones.some((phone) => phone.number === room.target);
    return el("div", { class: "settings" },
      this._path(room, found),
      echo && el("p", { class: "quiet" }, "TVs and speakers play sound a few seconds late. For a quick conversation, choose a phone under They hear and You hear."),
      el("label", {}, "The call button calls", el("select", { id: "target", "aria-label": "The call button calls", disabled: this._busy, onchange: (event) => { this._target = null; void this._save({ target: event.target.value }); } },
        el("option", { value: "", selected: !room.target }, "Ask each time"), !known && el("option", { value: room.target, selected: true }, room.target),
        phones.map((phone) => el("option", { value: phone.number, selected: phone.number === room.target }, phone.name ? `${phone.name}, ${phone.number}` : phone.number)))),
      el("label", {}, "Room name", el("input", { id: "rename", value: room.name, maxlength: 60, onchange: (event) => void this._save({ name: event.target.value }) })),
      el("label", { class: "check" }, el("input", { id: "auto", type: "checkbox", checked: room.auto_answer, onchange: (event) => void this._save({ auto_answer: event.target.checked }) }), "Answer calls by itself"),
      room.auto_answer && el("fieldset", {}, el("legend", {}, allowed.size ? "Only from these phones" : "From everyone. Choose phones to limit it."), phones.map((phone) =>
        el("label", { class: "check" }, el("input", { type: "checkbox", id: `allow-${phone.number}`, checked: allowed.has(phone.number), onchange: (event) => {
          if (event.target.checked) allowed.add(phone.number); else allowed.delete(phone.number);
          void this._save({ allowed: [...allowed] });
        } }), phone.name ? `${phone.name}, ${phone.number}` : phone.number))),
      el("p", { class: "quiet" }, "To call from a button or sensor, use the action “Simson: Start room call” in an automation."),
      el("div", { class: "call" }, el("button", { type: "button", onclick: () => { this._adding = true; this._open = false; this._draw(); } }, "Add another room"),
        el("button", { class: "remove", type: "button", onclick: () => {
          if (window.confirm(`Remove ${room.name}? Its extension is given back to Simson.`)) void this._do(() => this._hass.callWS({ type: "simson/remove_room", config_entry_id: this._site.config_entry_id, room_id: room.id })).then(() => { this._open = false; this._draw(); });
        } }, "Remove this room")));
  }

  getCardSize() { return 6; }
}

if (!customElements.get("simson-room-impl")) customElements.define("simson-room-impl", SimsonRoomCard);
export const createRoomCard = (brandImage) => {
  const card = document.createElement("simson-room-impl");
  card.brandImage = brandImage;
  return card;
};
