// Simson card interface. Loaded lazily by simson-card.js.
//
// The card is a controller: calls, microphone permission and the live-call view
// belong to the global runtime (window.simson), so they keep working on any
// dashboard, panel or custom page. The card only asks for them.

import { askPermissions, connectDevice, deviceId, forgetStart, mayRepair, rememberStart, savedStart } from "./device.js";

const STYLE = `
:host{display:block}
*{box-sizing:border-box}
.card{display:grid;gap:16px;padding:18px;border-radius:var(--ha-card-border-radius,16px);background:var(--ha-card-background,var(--card-background-color,#fff));color:var(--primary-text-color);box-shadow:var(--ha-card-box-shadow,none);font-family:var(--paper-font-body1_-_font-family,system-ui)}
.top{display:flex;align-items:center;justify-content:space-between;gap:10px}
.identity{display:flex;align-items:center;gap:8px;min-width:0}
.simson-mark{display:block;flex:none;width:32px;height:32px;border-radius:8px}
.simson-wordmark{display:block;box-sizing:content-box;width:132px;max-width:100%;height:auto;padding:6px 8px;border-radius:8px;background:#f6f5f1}
h2{margin:0;font-size:19px;font-weight:650;letter-spacing:-.01em}
h3{margin:0 0 8px;font-size:12px;font-weight:650;color:var(--secondary-text-color);text-transform:uppercase;letter-spacing:.06em}
.pill{padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;background:color-mix(in srgb,var(--success-color,#2e7d32) 16%,transparent);color:var(--primary-text-color)}
.row{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap}
.actions{display:flex;gap:10px;flex:1 1 100%}.actions button{flex:1}
label{display:grid;gap:4px;font-size:12px;font-weight:600;color:var(--secondary-text-color)}
.grow{flex:1;min-width:130px}
select,input{width:100%;min-height:46px;padding:0 14px;border:1px solid var(--divider-color);border-radius:14px;background:var(--secondary-background-color);color:var(--primary-text-color);font:inherit;font-size:15px}
input.num{font-size:18px;letter-spacing:.06em;font-variant-numeric:tabular-nums}
button{min-height:46px;padding:0 20px;border:0;border-radius:999px;background:var(--primary-color);color:var(--text-primary-color,#fff);font:inherit;font-weight:650;cursor:pointer;transition:transform .12s ease,filter .12s ease}
button:hover:not(:disabled){filter:brightness(1.07)}button:active:not(:disabled){transform:scale(.97)}
button.quiet{background:transparent;color:var(--primary-text-color);border:1px solid var(--divider-color)}
button.video{background:color-mix(in srgb,var(--primary-color) 14%,transparent);color:var(--primary-text-color)}
button:disabled{opacity:.45;cursor:not-allowed}
button:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid color-mix(in srgb,var(--primary-color) 55%,transparent);outline-offset:2px}
.phones{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px}
.phone{display:flex;align-items:center;gap:12px;min-height:60px;padding:10px 14px;border-radius:16px;text-align:left;background:var(--secondary-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);font-weight:600}
.phone.sel{border-color:var(--primary-color);box-shadow:0 0 0 1px var(--primary-color) inset}
.phone small{display:block;font-weight:400;color:var(--secondary-text-color)}
.dot{flex:none;width:11px;height:11px;border-radius:50%;background:var(--disabled-text-color,#9e9e9e)}
.dot.on{background:var(--success-color,#2e7d32);box-shadow:0 0 0 4px color-mix(in srgb,var(--success-color,#2e7d32) 22%,transparent)}.dot.off{background:var(--error-color,#c0392b)}
.empty{margin:0;padding:18px;border-radius:14px;text-align:center;color:var(--secondary-text-color);background:var(--secondary-background-color)}
.note{margin:0;font-size:13px;color:var(--secondary-text-color)}
.setup{display:grid;gap:8px}.setup a{justify-self:start;color:var(--primary-color);font-weight:600;padding-block:8px}
.setup button.go{justify-self:stretch;min-height:52px;font-size:16px}
.setup button.other{justify-self:start;min-height:40px;padding:0 4px;background:none;color:var(--primary-color);font-size:14px}
.setup .line{font-size:12px;color:var(--secondary-text-color)}.setup .settings{display:flex;flex-wrap:wrap;gap:0 16px}
.history{margin:0;padding:0;list-style:none}.history li{display:flex;justify-content:space-between;gap:8px;padding:10px 0;border-block-end:1px solid var(--divider-color)}
.error,.ok{padding:10px 14px;border-radius:12px;font-size:13px}
.error{background:color-mix(in srgb,var(--error-color,#c0392b) 14%,transparent)}.ok{background:color-mix(in srgb,var(--success-color,#2e7d32) 16%,transparent)}
`;

const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, "");
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((child) => child != null && child !== false));
  return node;
};

const inventories = new WeakMap();
const extensionPattern = /^[1-9][0-9]{1,7}$/;
// Each visible card and the global incoming popup share a single in-flight
// permission check. Never carry an assignment across HA connections or users.
const lineRequests = new WeakMap();
function requestLines(connection,key,siteId,entryId){
  let requests=lineRequests.get(connection);
  if(!requests){requests=new Map();lineRequests.set(connection,requests)}
  if(requests.has(key))return requests.get(key);
  // The device's own line, and the lines that the optional companion assigned.
  const own=entryId?Promise.race([connection.sendMessagePromise({type:"simson/my_lines",config_entry_id:entryId}).catch(()=>null),
    new Promise(resolve=>setTimeout(resolve,1500,null))]):Promise.resolve(null);
  const assigned=connection.sendMessagePromise({type:"simson_v2/my_calls",site_id:siteId}).then(value=>({...value,companion:true}),error=>{
    if(["unknown_command","not_found"].includes(error?.code))return {calls:[],extensions:null,companion:false};
    throw error;
  });
  const promise=Promise.all([assigned,own]).then(([value,mine])=>({...value,mine}));
  requests.set(key,promise);
  const finish=()=>{if(requests.get(key)===promise)requests.delete(key)};
  promise.then(finish,finish);
  setTimeout(finish,2500);
  return promise;
}
const linePreferenceEvent = "simson-browser-line-changed";
const browserBundle = new URL("./browser-sip/simson-call-card.js", import.meta.url);
const release = new URL(import.meta.url).searchParams.get("v");
if (release) browserBundle.searchParams.set("v", release);

export async function warmBrowserPhone() {
  (await import(browserBundle.href)).preparePhone?.();
}

// Called while the page loads. The phone registers at the same time as Home
// Assistant connects, and closes again if someone else is signed in.
export async function startEarlyPhone() {
  const saved = savedStart();
  if (!saved || !window.isSecureContext) return;
  const phone = (await import(browserBundle.href)).startPhone?.(saved);
  if (!phone) return;
  const begin = Date.now();
  const check = () => {
    const user = document.querySelector("home-assistant")?.hass?.user?.id;
    const waited = Date.now() - begin;
    if (phone.group.listeners.size) return;
    if (user && user !== saved.user || waited > (user ? 30_000 : 20_000)) phone.drop();
    else setTimeout(check, 500);
  };
  setTimeout(check, 500);
}

export async function browserCallAction(action, options) {
  const bundle = await import(browserBundle.href);
  const invoke = customElements.get("simson-v2-call-card")?.browserCallAction ?? bundle.browserCallAction;
  return invoke(action, options, document.querySelector("home-assistant")?.hass?.user?.id);
}

function savedBrowserLine(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function saveBrowserLine(key, extension) {
  try {
    if (localStorage.getItem(key) === extension) return;
    localStorage.setItem(key, extension);
    window.dispatchEvent(new CustomEvent(linePreferenceEvent, { detail: key }));
  } catch { /* The phone can still connect if this browser blocks storage. */ }
}
function secureDashboard(url) {
  if (!url) return null;
  try {
    const origin = new URL(url);
    if (origin.protocol !== "https:" || origin.username || origin.password) return null;
    const current = new URL(window.location.href);
    origin.pathname = current.pathname;
    origin.search = "";
    origin.hash = current.hash;
    return origin.href;
  } catch {
    return null;
  }
}

function inventory(states) {
  if (!states) return { locations: [], phones: [] };
  if (!inventories.has(states)) {
    const locations = [];
    const phones = [];
    for (const [entity, state] of Object.entries(states)) {
      const attrs = state.attributes;
      if (entity.startsWith("sensor.") && attrs?.simson_voice && attrs.config_entry_id) locations.push(attrs);
      if (entity.startsWith("binary_sensor.") && attrs?.simson_extension) {
        phones.push({ entryID: attrs.config_entry_id, number: String(attrs.simson_extension), name: attrs.name || "",
          gateway: !!attrs.gateway, enabled: attrs.enabled !== false, video: attrs.video === true, registrationRealm: attrs.registration_realm,
          routes: attrs.outbound_routes,
          online: state.state === "on" ? true : state.state === "off" ? false : null });
      }
    }
    phones.sort((a, b) => a.number.localeCompare(b.number, undefined, { numeric: true }));
    inventories.set(states, { locations, phones });
  }
  return inventories.get(states);
}

class SimsonCardImpl extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._view = "combined";
    this._hass = null;
    this._busy = false;
    this._message = null;
    try { this._from = localStorage.getItem("simson.from") || ""; } catch { this._from = ""; }
    this._to = "";
    this._unmount = null;
    this._slot = null;
    this._syncBrowserLine = (event) => {
      if (this._choosing || !this._linePreference || (event.detail ?? event.key) !== this._linePreference) return;
      if (!this._settingUp) this._lineLookup = null; // Another card may just have made this device's line.
      this._scheduleInventoryRefresh();
    };
  }

  setConfig(config) {
    const next = config || {};
    if (next.browser !== this._config.browser || next.view !== this._config.view ||
        next.mode !== this._config.mode || next.config_entry_id !== this._config.config_entry_id) {
      this._browserCard = null;
      this._browserFailed = false;
      this._browserKey = null;
      this._selectedEntry = "";
    }
    this._config = next;
    this._view = next.view || "combined";
    this._render();
  }
  set hass(value) {
    const first = !this._hass;
    const previousStates = this._hass?.states;
    const userChanged = this._hass?.user?.id !== value?.user?.id;
    const sessionChanged = this._hass?.connection !== value?.connection || userChanged;
    if (userChanged && !this._config.browser) {
      this._browserCard?.releaseLine();
      this._browserCard?.remove();
      this._browserCard = null;
      this._browserKey = null;
    }
    this._hass = value;
    if (this._browserCard) {
      this._browserCard.hass = value;
      if (sessionChanged || value?.states !== previousStates) this._scheduleInventoryRefresh();
    } else if (first) {
      this._render();
    } else if ((sessionChanged || value?.states !== previousStates) && (this._hasPhoneControls() || this._usesBrowser())) {
      this._scheduleInventoryRefresh();
    }
  }

  _scheduleInventoryRefresh() {
    if (this._inventoryRefreshQueued) return;
    this._inventoryRefreshQueued = true;
    queueMicrotask(() => {
      this._inventoryRefreshQueued = false;
      if (!this.isConnected) return;
      if (this._usesBrowser()) this._renderBrowserPhone();
      else this._refreshPhoneInventory();
    });
  }

  _hasPhoneControls() { return ["combined", "dialer", "phones"].includes(this._view); }
  releasePhone() { this._browserCard?.releaseLine(); forgetStart(); }
  _usesBrowser() {
    if (this._view === "live") {
      const locations = inventory(this._hass?.states).locations;
      return this._config.mode !== "relay" && Boolean(this._browserCard || this._config.browser || locations.some((site) =>
        site.sip_wss_port && site.browser_endpoint_ready &&
        (!this._config.config_entry_id || site.config_entry_id === this._config.config_entry_id)));
    }
    return ["browser", "controls", "video", "popup"].includes(this._view) || ["combined", "dialer"].includes(this._view) &&
      (this._config.browser || this._config.mode !== "relay");
  }

  _refreshPhoneInventory() {
    const phones = this._phones();
    const changes = JSON.stringify(phones);
    if (changes !== this._phoneInventory) this._render(phones);
  }
  connectedCallback() {
    window.addEventListener(linePreferenceEvent, this._syncBrowserLine);
    window.addEventListener("storage", this._syncBrowserLine);
    this._render();
  }
  disconnectedCallback() {
    window.removeEventListener(linePreferenceEvent, this._syncBrowserLine);
    window.removeEventListener("storage", this._syncBrowserLine);
    this._unmount?.();
    this._unmount = null;
    this._slot = null;
  }

  // ---- discovery ----------------------------------------------------------

  _phones(entryID = this._config.config_entry_id) {
    return inventory(this._hass?.states).phones.filter((phone) => !entryID || phone.entryID === entryID);
  }

  // ---- actions ------------------------------------------------------------

  async _run(task) {
    if (this._busy) return;
    this._busy = true;
    this._message = null;
    this._render();
    try { await task(); } catch (error) { this._message = { kind: "error", text: error?.message || "Simson could not do that." }; }
    finally { this._busy = false; this._render(); }
  }

  // Placing a call goes through the global runtime, which asks for the microphone
  // (and camera for video) right now, at the same time as the call starts.
  _placeCall(video) {
    return this._run(async () => {
      await window.simson.call(this._from, this._to, { video, config_entry_id: this._config.config_entry_id });
      this._message = { kind: "ok", text: `Calling ${this._to}. Both phones will ring.` };
    });
  }

  // ---- rendering ----------------------------------------------------------

  _render(knownPhones) {
    if (!this._hass) return;
    if (this._usesBrowser()) {
      this._renderBrowserPhone();
      return;
    }
    const phones = knownPhones ?? (this._hasPhoneControls() ? this._phones() : []);
    this._phoneInventory = JSON.stringify(phones);
    const callable = phones.filter((phone) => !phone.gateway && phone.enabled);
    if (!this._from || !callable.some((phone) => phone.number === this._from)) this._from = callable.find((phone) => phone.online === true)?.number || callable[0]?.number || "";
    const view = this._view;
    const parts = [];
    const headings = { dialer: "Dialer", phones: "Phones", live: "Live call", add: "Phone setup", history: "Call history" };
    if (headings[view]) parts.push(el("div", { class: "identity" }, this.brandImage?.(), el("h2", {}, this._config.title || headings[view])));
    if (view === "combined") parts.push(this._header(phones), this._dialer(callable), this._phoneGrid(phones), this._live(), this._status());
    else if (view === "dialer") parts.push(this._dialer(callable), this._status());
    else if (view === "phones") parts.push(this._phoneGrid(callable), this._status());
    else if (view === "live") parts.push(this._live());
    else if (view === "history") parts.push(this._history(), this._status());
    else if (view === "add") parts.push(el("p", { class: "note" }, "Manage SIP extensions in the Simson portal."));
    else parts.push(el("p", { class: "empty" }, `Unsupported Simson card view “${view}”.`));
    this.shadowRoot.replaceChildren(el("style", {}, STYLE), el("div", { class: "card" }, parts.filter(Boolean)));
  }

  _renderBrowserPhone() {
    const entryID = this._config.config_entry_id || this._selectedEntry;
    const locations = inventory(this._hass.states).locations.filter((site) => !entryID || site.config_entry_id === entryID);
    const site = locations.length === 1 ? locations[0] : null;
    const phones = site ? this._phones(site.config_entry_id).filter(phone => phone.enabled && !phone.gateway && extensionPattern.test(phone.number)) : [];
    let config = this._config.browser;
    this._lineSelection = null;
    this._linePreference = null;
    if (!config) {
      if (locations.length > 1) {
        const select = el("select", { "aria-label": "Simson location", onchange: (event) => {
          this._selectedEntry = event.target.value;
          this._renderBrowserPhone();
        } }, el("option", { value: "" }, "Choose a location"),
        locations.map((item) => el("option", { value: item.config_entry_id }, item.site_name || item.sip_realm || "Simson location")));
        this._browserSetup("Choose the location this Home Assistant screen should call from.", { selector: select });
        return;
      }
      if (!site) {
        this._browserSetup("Connect a Simson location in Home Assistant to set up this phone.", { needsSettings: true });
        return;
      }
      const connection = this._hass.connection;
      if (connection?.sendMessagePromise && !this._hass.user?.id) {
        this._browserSetup("Waiting for your Home Assistant account…");
        return;
      }
      const key = JSON.stringify([site.site_id, this._hass.user?.id, location.search]);
      if (connection?.sendMessagePromise && (this._lineLookup?.key !== key || this._lineLookup.connection !== connection)) {
        this._lookupBrowserLines(site, key, connection);
      }
      const lookup = connection?.sendMessagePromise && this._lineLookup?.key === key ? this._lineLookup : null;
      const start = savedStart();
      if (lookup && !lookup.done && !this._browserCard && !this._config.incoming_only && start?.user === this._hass.user?.id && start.config.site_id === site.site_id) {
        // Show the phone this browser used last while the assignment is checked.
        config = { ...start.config, title: this._config.title || start.config.title };
      } else if (lookup && !lookup.done) {
        if (!this._browserCard) this._browserSetup("Finding your Simson extension…");
        return;
      }
      config ??= this._assignedLine({ site, phones, connection, key, lookup });
      if (!config) return;
    }
    if (!window.isSecureContext) {
      const href = secureDashboard(site?.home_assistant_https_url);
      this._browserSetup(href ? "Use this dashboard’s secure address for microphone and video access." :
        "This Home Assistant address blocks microphone and video access. An administrator needs to set an HTTPS address for this instance.",
      { extension: config.extension, href, needsSettings: !href, networkSettings: true });
      return;
    }
    const line = String(config.extension);
    const directory = { phones: phones.filter(phone => phone.number !== line),
      routes: phones.find(phone => phone.number === line)?.routes ?? (line === site?.browser_extension ? site.outbound_routes || [] : []) };
    const key = JSON.stringify(config);
    if (this._browserCard) {
      if (key !== this._browserKey) {
        this._browserCard.setConfig({ ...config, type: `custom:${this._browserCard.localName}` });
        this._browserKey = key;
      }
      this._browserCard.hass = this._hass;
      this._browserCard.directoryData = directory;
      this._browserCard.lineSelection = this._lineSelection;
      this._attachPhone();
      return;
    }
    if (this._browserKey !== key) this._browserFailed = false;
    this._browserKey = key;
    if (!this._browserLoading && !this._browserFailed) void this._loadBrowserPhone(config, key, directory);
  }

  // Decide which line this browser uses. Shows what is missing and returns nothing when there is none.
  _assignedLine({ site, phones, connection, key, lookup }) {
    if (lookup?.error) {
      if (!this._browserCard) this._browserSetup("Couldn’t load your Simson extensions.", {
        retry: () => { this._lookupBrowserLines(site, key, connection); this._renderBrowserPhone(); },
      });
      return;
    }
    const user = this._hass.user;
    const admin = user?.is_admin === true;
    const screenLine = site.browser_extension;
    const available = new Set(phones.map(phone => phone.number));
    if (site.browser_endpoint_ready && extensionPattern.test(screenLine)) available.add(screenLine);
    const assigned = lookup?.extensions?.filter(number => available.has(number));
    const params = new URLSearchParams(location.search);
    const mine = lookup?.mine;
    const device = this._hass.user?.id && deviceId(this._hass.user.id);
    const own = mine?.lines?.find(item => item.device_id === device)?.extension;
    if (own) available.add(own);
    const incoming = assigned?.includes(lookup.incomingExtension) ? lookup.incomingExtension :
      own && params.get("simson_site") === site.site_id && params.get("simson_extension") === own ? own : null;
    if (this._config.incoming_only && !incoming) {
      this._browserSetup("");
      return;
    }
    const lines = incoming ? [incoming] : admin ? [...available] : assigned;
    const allowed = own && lines && !lines.includes(own) && !incoming ? [own, ...lines] : own && !lines ? [own] : lines;
    const preference = user?.id && `simson.extension:${JSON.stringify([site.site_id || site.config_entry_id, user.id])}`;
    this._linePreference = preference;
    const saved = preference && (savedBrowserLine(preference) || (this._localLine?.[0] === preference ? this._localLine[1] : null));
    const select = (number) => {
      if (!allowed?.includes(number) || this._linePreference !== preference) return false;
      this._localLine = [preference, number];
      this._choosing = true;  // This card already knows. The others look again.
      try { if (preference) saveBrowserLine(preference, number); } finally { this._choosing = false; }
      this._renderBrowserPhone();
      return this._browserCard?.config?.extension === number;
    };
    let extension = incoming || (allowed?.includes(saved) ? saved : null);
    if (!extension && !incoming && own && !this._existing) extension = own;
    const fresh = this._fresh?.extension;
    if (fresh) extension = fresh;
    this._setupContext = { site, connection, preference };
    if (!extension && mine?.allowed && (mine.can_connect || admin) && !this._existing && window.isSecureContext) {
      this._deviceSetup(allowed ? allowed.length > 0 : site.browser_endpoint_ready);
      return;
    }
    if (!extension && assigned?.length === 1) extension = assigned[0];
    if (!extension && admin) extension = available.has(screenLine) ? screenLine : allowed[0];
    if (!extension && !allowed) extension = screenLine;
    if (!extension && allowed) {
      this._browserCard?.releaseLine?.();
      if (allowed.length) {
        const selector = el("select", { "aria-label": "Your Simson extension", onchange: (event) => select(event.target.value) },
          el("option", { value: "" }, "Choose your extension"), allowed.map(number => el("option", { value: number }, `Extension ${number}`)));
        this._browserSetup("Choose which of your assigned lines to use on this device.", { selector });
      } else if (admin && screenLine) {
        this._browserSetup(`Extension ${screenLine} is waiting for an administrator to assign this screen a line.`, {
          extension: screenLine, needsSettings: true, href: window.isSecureContext ? null : secureDashboard(site.home_assistant_https_url),
        });
      } else {
        this._browserSetup(admin ? "Add a SIP extension for this location to connect this device." :
          "Ask your Simson administrator to assign a line to your Home Assistant account.", { needsSettings: admin });
      }
      return;
    }
    if (!extension) {
      this._browserSetup("Set the extension for this screen in Simson integration settings.", { needsSettings: true });
      return;
    }
    const phone = phones.find(item => item.number === extension);
    if (!phone && extension === own || !phone && extension === fresh) {
      // Home Assistant learns about a new line a moment after Simson made it.
      if (!this._browserCard) this._browserSetup("Preparing your new line…", { extension });
      return;
    }
    const endpointReady = phone || extension === site.browser_extension && site.browser_endpoint_ready;
    const realm = site.browser_realm || site.sip_realm;
    if (!endpointReady || !site.sip_wss_port || !realm) {
      const unassigned = !endpointReady;
      if (!unassigned && this._browserCard) return;
      const message = unassigned
        ? `Extension ${extension} is waiting for an administrator to assign this screen a line.`
        : "The Simson voice service hasn’t announced a secure browser connection for this location.";
      const href = window.isSecureContext ? null : secureDashboard(site.home_assistant_https_url);
      this._browserSetup(message, { extension, href, needsSettings: unassigned });
      return;
    }
    const config = { extension, realm, registration_realm: phone?.registrationRealm || (extension === site.browser_extension ? site.browser_registration_realm : null) || realm,
      websocket: `wss://${realm}:${site.sip_wss_port}`,
      site_id: site.site_id, config_entry_id: site.config_entry_id, keep_connected: true, video_enabled: phone ? phone.video : site.browser_video === true,
      transfer_code: site.browser_transfer_code || "", title: this._config.title || "Simson phone" };
    this._lineSelection = allowed?.length ? { allowed, select, remember: number => {
      if (number === extension && preference && !incoming && !savedBrowserLine(preference)) saveBrowserLine(preference, number);
    } } : null;
    this._rememberStart = incoming ? null : () => rememberStart(user?.id, config);
    this._companion = lookup ? lookup.companion : undefined;
    this._ownLine = own === extension || fresh === extension;
    return config;
  }

  // Give a new line its password, and keep an existing one working by itself.
  _attachPhone() {
    const card = this._browserCard;
    if (!card) return;
    card.companion = this._companion;
    card.onready = this._rememberStart;
    card.onrejected = this._ownLine ? () => void this._repair() : null;
    card.onsetup = this._ownLine ? () => void this._setUpDevice() : null;
    if (this._fresh && card.config?.extension === this._fresh.extension) {
      const { password } = this._fresh;
      this._fresh = null;
      void card.connectFresh?.(password);
    }
  }

  async _repair() {
    const { site, connection } = this._setupContext ?? {};
    const user = this._hass?.user?.id;
    if (!site || !user || !mayRepair(user)) return;
    try {
      const { extension, password } = await connectDevice(connection, site.config_entry_id, user);
      if (this._browserCard?.config?.extension === extension) await this._browserCard.connectFresh(password);
    } catch (error) {
      console.warn("[Simson] This device could not renew its line", error?.message);
    }
  }

  // One tap: allow the microphone, camera and notifications, get a line, connect.
  async _setUpDevice() {
    const { site, connection, preference } = this._setupContext;
    if (this._settingUp) return;
    // A sign-in from before this feature gets its explanation first, not permission questions.
    const permissions = this._lineLookup?.mine?.can_connect === false ? null : askPermissions({ camera: true });
    const show = (state) => {
      this._settingUp = state;
      this._browserCard?.report?.(state || this._setupError);
      this._renderBrowserPhone();
    };
    show("Allow the microphone, camera and notifications when asked.");
    try {
      const granted = await permissions;
      if (granted && granted.microphone !== "granted") {
        throw new Error(granted.microphone === "missing" ? "This device has no microphone. Connect one and try again." :
          "The microphone is blocked. Allow it for Home Assistant in the settings of this browser or app, then try again.");
      }
      show("Getting a line for this device…");
      const { extension, password } = await connectDevice(connection, site.config_entry_id, this._hass.user.id);
      this._fresh = { extension, password };
      this._localLine = [preference, extension];
      saveBrowserLine(preference, extension);
      this._setupError = "";
      this._lineLookup = null;
    } catch (error) {
      this._setupError = error?.message || "This device could not be set up. Try again.";
      this._setupSignIn = error?.code === "sign_in";
    }
    show("");
  }

  _deviceSetup(hasLines) {
    if (this._view === "popup") { this._browserSetup(""); return; }
    void warmBrowserPhone().catch(() => {});
    const key = JSON.stringify(["device", this._settingUp, this._setupError, hasLines]);
    if (this._setupMessage === key && this.shadowRoot.querySelector(".setup")) return;
    this._browserCard = null;
    this._browserKey = null;
    this._setupMessage = key;
    this.shadowRoot.replaceChildren(el("style", {}, STYLE), el("ha-card", { class: "card setup" },
      el("div", { class: "identity" }, this.brandImage?.(), el("h2", {}, this._config.title || "Use this device as a phone")),
      el("p", { class: "note" }, "Allow the microphone, camera and notifications when asked. There is no password to type."),
      this._setupError && el("div", { class: "error", role: "alert" }, this._setupError),
      this._setupError && this._setupSignIn && this._hass.user?.is_admin && el("a", { href: "/config/integrations/integration/simson" }, "Open the Simson integration"),
      el("button", { class: "go", type: "button", disabled: Boolean(this._settingUp), onclick: () => void this._setUpDevice() },
        this._settingUp ? "Setting up…" : this._setupError ? "Try again" : "Set up this device"),
      this._settingUp ? el("p", { class: "note", role: "status" }, this._settingUp) :
        hasLines && el("button", { class: "other", type: "button", onclick: () => { this._existing = true; this._renderBrowserPhone(); } }, "Use an existing extension instead")));
  }

  _lookupBrowserLines(site, key, connection) {
    clearTimeout(this._lineLookup?.timer);
    const lookup = { key, connection };
    this._lineLookup = lookup;
    const render = () => {
      if (this._lineLookup === lookup && this.isConnected) this._renderBrowserPhone();
    };
    lookup.timer = setTimeout(() => { lookup.done = true; lookup.error = true; render(); }, 2_500);
    requestLines(connection,key,site.site_id,site.config_entry_id).then(({ calls, extensions, companion, mine }) => {
      lookup.companion = companion;
      lookup.mine = mine;
      if (!companion && extensions === null) { lookup.error = false; return; }
      if (!Array.isArray(extensions)) throw new Error("Invalid Simson assignment response");
      const assigned = [...new Set(extensions.filter(number => typeof number === "string" && extensionPattern.test(number)))];
      const params = new URLSearchParams(location.search);
      const match = params.get("simson_site") === site.site_id && calls?.find(call => call.state === "ringing" &&
        call.call_id === params.get("simson_call") && call.extension === params.get("simson_extension"));
      lookup.extensions = assigned;
      lookup.incomingExtension = assigned.find(number => number === match?.extension);
      lookup.error = false;
    }).catch(() => {
      lookup.error = true;
    }).finally(() => {
      clearTimeout(lookup.timer);
      lookup.done = true;
      render();
    });
  }

  _browserSetup(message, { selector, extension, href, needsSettings = false, networkSettings = false, retry } = {}) {
    if (this._view === "popup") {
      this._browserCard?.remove();
      this._browserCard = null;
      this._browserKey = null;
      return;
    }
    const admin = needsSettings && this._hass.user?.is_admin;
    const options = selector ? [...selector.options].map(option => [option.value, option.textContent]) : null;
    const key = JSON.stringify([message, extension, href, admin, networkSettings, options, !!retry]);
    if (this._setupMessage === key && this.shadowRoot.querySelector(".setup")) return;
    if (extension && this._browserCard?.config?.extension !== extension) this._browserCard?.releaseLine?.();
    this._browserCard = null;
    this._browserKey = null;
    this._browserFailed = false;
    this._setupMessage = key;
    this.shadowRoot.replaceChildren(el("style", {}, STYLE), el("ha-card", { class: "card setup" },
      el("div", { class: "identity" }, this.brandImage?.(), el("div", {},
        el("h2", {}, this._config.title || "Simson phone"), extension && el("span", { class: "line" }, `Extension ${extension}`))),
      el("p", { class: "note", role: "status" }, message), selector,
      retry && el("button", { class: "quiet", type: "button", onclick: retry }, "Retry"),
      el("div", { class: "settings" },
        href && el("a", { href }, "Open this dashboard securely"),
        admin && (networkSettings ?
          el("a", { href: "/config/network" }, "Home Assistant network settings") :
          el("a", { href: "/config/integrations/integration/simson" }, "Simson integration settings")))));
  }

  async _loadBrowserPhone(config, key, directory) {
    const path = new URL(browserBundle);
    if (this._browserFailures) path.searchParams.set("retry", Date.now());
    this._browserLoading = true;
    if (this._view !== "popup") {
      this.shadowRoot.replaceChildren(el("style", {}, STYLE), el("p", { class: "empty", role: "status" }, "Opening browser phone…"));
    }
    try {
      if (!customElements.get("simson-v2-call-card") || this._view === "popup") await import(path.href);
      if (key !== this._browserKey || !this.isConnected) return;
      const view = this._view === "live" ? "controls" : this._view;
      const variant = view === "popup" ? "simson-v2-call-popup" :
        ["dialer", "controls", "video"].includes(view) ? `simson-v2-${view}-card` : "simson-v2-call-card";
      const tag = customElements.get(variant) ? variant : "simson-v2-call-card";
      const card = document.createElement(tag);
      card.setConfig({ ...config, type: `custom:${tag}` });
      card.hass = this._hass;
      card.directoryData = directory;
      card.lineSelection = this._lineSelection;
      this._browserCard = card;
      this.shadowRoot.replaceChildren(card);
      this._attachPhone();
    } catch (error) {
      if (key !== this._browserKey) return;
      this._browserFailed = true;
      this._browserFailures = (this._browserFailures || 0) + 1;
      if (this._view === "popup") return;
      const message = customElements.get("simson-v2-call-card") ? error.message :
        "The browser phone did not load. Retry to download its files.";
      this.shadowRoot.replaceChildren(el("style", {}, STYLE),
        el("div", { class: "card" }, el("p", { role: "alert", class: "note" }, message),
          el("button", { type: "button", class: "quiet", onclick: () => { this._browserFailed = false; this._renderBrowserPhone(); } }, "Retry")));
    } finally {
      this._browserLoading = false;
      if (key !== this._browserKey && this.isConnected) this._render();
    }
  }

  _header(phones) {
    const online = phones.filter((phone) => phone.online).length;
    const identity = this._config.title ? el("div", { class: "identity" }, this.brandImage?.(), el("h2", {}, this._config.title)) : this.brandImage?.("wordmark") ?? el("h2", {}, "Simson");
    return el("div", { class: "top" }, identity, phones.length > 0 && el("span", { class: "pill" }, `${online} online`));
  }

  _status() {
    return this._message && el("div", { class: this._message.kind, role: this._message.kind === "error" ? "alert" : "status" }, this._message.text);
  }

  _history() {
    const refresh = () => this._run(async () => {
      const { config_entry_id } = this._config;
      const { response } = await this._hass.callWS({ type: "call_service", domain: "simson", service: "get_call_history",
        service_data: { limit: 25, ...(config_entry_id ? { config_entry_id } : {}) }, return_response: true });
      if (!Array.isArray(response?.calls)) throw new Error("Call history is temporarily unavailable.");
      this._historyRows = response.calls;
    });
    const rows = this._historyRows;
    return el("div", {}, el("button", { class: "quiet", disabled: this._busy, onclick: refresh },
      this._busy ? "Loading…" : rows ? "Refresh history" : "Load recent calls"),
    rows?.length ? el("ul", { class: "history" }, rows.map((call) => {
      const timestamp = Date.parse(call.started_at);
      const time = Number.isFinite(timestamp) ? new Date(timestamp).toLocaleString() : "Time unavailable";
      const duration = Math.max(0, Number(call.duration_seconds) || 0);
      const status = call.phase === "ended" ? (call.answered ? "Answered" : "Missed") : call.phase === "active" ? "In call" : "Ringing";
      return el("li", {}, el("span", {}, time), el("span", {}, `${status} · ${duration}s`));
    })) : rows ? el("p", { class: "note" }, "No recent calls.") : null);
  }

  _dialer(callable) {
    if (!callable.length) return el("p", { class: "empty" }, "No enabled phones for phone-to-phone calling. Manage phones in the Simson portal.");
    const disabled = () => this._busy || !this._from || !/^[1-9][0-9]{1,7}$/.test(this._to) || this._from === this._to;
    return el("form", { class: "row", onsubmit: (event) => { event.preventDefault(); if (!disabled()) void this._placeCall(false); } },
      el("label", { class: "grow" }, "Ring this phone first", el("select", { "aria-label": "Call from", onchange: (e) => { this._from = e.target.value; try { localStorage.setItem("simson.from", this._from); } catch {} this._render(); } },
        callable.map((phone) => el("option", { value: phone.number, selected: phone.number === this._from }, `${phone.number} ${phone.name}`.trim())))),
      el("label", { class: "grow" }, "To extension", el("input", { class: "num", value: this._to, inputmode: "numeric", maxlength: 8, placeholder: "1202", "aria-label": "Extension to call", oninput: (e) => { this._to = e.target.value.replace(/\D/g, "");
        e.target.value = this._to;
        for (const button of this.shadowRoot.querySelectorAll(".actions button")) button.disabled = disabled(); } })),
      el("div", { class: "actions" },
        el("button", { type: "submit", disabled: disabled() }, this._busy ? "Calling…" : "Ring phones"),
        this._config.video !== false && el("button", { type: "button", class: "video", disabled: disabled(), onclick: () => this._placeCall(true), "aria-label": "Start a video call" }, "Video")),
      el("p", { class: "note" }, "Pick up the first phone to ring the destination."),
    );
  }

  _phoneGrid(phones) {
    if (!phones.length) return null;
    return el("div", {}, el("h3", {}, "Phones"), el("div", { class: "phones" }, phones.map((phone) => el("button", { class: `phone${phone.number === this._to ? " sel" : ""}`, disabled: phone.gateway || !phone.enabled || this._busy, onclick: () => { this._to = phone.number; this._render(); }, title: phone.online === null ? "Status unknown" : phone.online ? "Online" : "Offline" },
      el("span", { class: `dot ${phone.online === true ? "on" : phone.online === false ? "off" : ""}` }),
      el("span", {}, phone.number, el("small", {}, phone.gateway ? "Carrier gateway" : phone.name || " "))))));
  }

  // One persistent slot, so the live-call view is mounted once and never flickers
  // when Home Assistant pushes a state update.
  _live() {
    if (!window.simson) return null;
    if (!this._slot) {
      const slot = (this._slot = el("div", { class: "live-slot" }));
      Promise.resolve(window.simson.mount(slot, { hideWhenIdle: this._view === "combined" })).then((unmount) => { if (this._slot === slot) this._unmount = unmount; else unmount?.(); });
    }
    return this._slot;
  }


}

if (!customElements.get("simson-card-impl")) customElements.define("simson-card-impl", SimsonCardImpl);
export const createCard = (brandImage) => {
  const card = document.createElement("simson-card-impl");
  card.brandImage = brandImage;
  return card;
};
