import { Invitation, Inviter, Registerer, RegistererState, SessionState, UserAgent, Web } from "sip.js";
import { RoomMedia } from "./room-media.js";
import { sipDestination } from "./config.js";

const retryDelays = [250, 1_000, 2_000, 4_000, 8_000, 15_000];
const foregroundRefreshAge = 60_000;
// A phone or tablet that slept this long may hold a socket the network dropped.
const sleepCheckAge = 10_000;
const probeDeadline = 2_500;
// A line that was just made needs a moment to reach the voice server.
const settleTime = 90_000;
const audioConstraints = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };
const videoConstraints = { width: { ideal: 640 }, height: { ideal: 360 }, frameRate: { ideal: 20, max: 24 } };
const managedStun = "stun:stun.cloudflare.com:3478";

export function browserIceServers(siteId, relayServers) {
  const known = relayServers.some(({ urls }) => [urls].flat().some((url) => /^stuns?:/.test(url)));
  return siteId && !known ? [{ urls: managedStun }, ...relayServers] : relayServers;
}

function hasRoutedCandidate(section) {
  const candidates = section.matchAll(/^a=candidate:\S+ 1 udp \d+ ((?:\d{1,3}\.){3}\d{1,3}) ([1-9]\d{0,4}) typ (?:host|srflx|relay)(?=\s|$)/gim);
  for (const [, address, port] of candidates) {
    const [a, b, c, d] = address.split(".").map(Number);
    if (Number(port) > 65_535 || ![a, b, c, d].every((part) => part <= 255)) continue;
    if (a === 0 || a === 10 || a === 127 || a >= 224 || a === 100 && b >= 64 && b <= 127 ||
        a === 169 && b === 254 || a === 172 && b >= 16 && b <= 31 || a === 192 && b === 168) continue;
    return true;
  }
  return false;
}

const mediaSections = (sdp) => sdp.split(/^m=/m).slice(1);

export function hasRoutedAudioCandidate(sdp) {
  const audio = mediaSections(sdp).find((section) => section.startsWith("audio "));
  return Boolean(audio && hasRoutedCandidate(audio));
}

// SIP sends one complete offer, so every line that carries its own media needs a
// public route in it. Slower candidates add nothing once each line has one.
export function iceReady(sdp) {
  const lines = mediaSections(sdp).filter((section) => !/^\w+ 0 /.test(section) && !/^a=bundle-only/m.test(section));
  return lines.length > 0 && lines.every(hasRoutedCandidate);
}

export function iceGrace(sdp, iceServers) {
  const relay = iceServers.some(({ urls }) => [urls].flat().some((url) => /^turns?:/.test(url)));
  return relay && !/ typ relay(?=\s|$)/m.test(sdp) ? 700 : 100;
}

// The voice server asks a phone to pick up by itself, after this many seconds,
// when the phone's rules or an allowed person say so. null means ring as usual.
export function answerDelay(request) {
  const found = /;\s*answer-after\s*=\s*(\d{1,2})\s*(?:;|$)/i.exec(request?.getHeader?.("Call-Info") ?? "");
  return found ? Number(found[1]) : null;
}

// "Pick up now" for a call that already rings arrives as NOTIFY with Event: talk.
export function asksToTalk(message, callId) {
  if (!callId || typeof message !== "string" || !message.startsWith("NOTIFY ")) return false;
  const head = message.split("\r\n\r\n", 1)[0];
  const header = (names) => new RegExp(`^(?:${names})[ \\t]*:[ \\t]*(.*)$`, "im").exec(head)?.[1]?.trim();
  return /^talk(?:;|$)/i.test(header("Event|o") ?? "") && header("Call-ID|i") === callId;
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

class MediaRouteUnavailable extends Error {
  constructor() {
    super("This network could not establish a route for browser audio. Check UDP access or configure a TURN relay.");
  }
}

export function supportsVideo(sdp) {
  return typeof sdp === "string" && /^m=video [1-9][0-9]*(?:\/\d+)? /m.test(sdp);
}

function browserHasH264() {
  return RTCRtpReceiver.getCapabilities("video")?.codecs.some((codec) => codec.mimeType.toLowerCase() === "video/h264");
}

export function sipVideoCodecs(capabilities) {
  const h264 = capabilities.filter(({ mimeType }) => mimeType.toLowerCase() === "video/h264");
  if (!h264.length) return [];
  const modeOneBaseline = ({ sdpFmtpLine = "" }) =>
    /(?:^|;)\s*packetization-mode=1\s*(?:;|$)/i.test(sdpFmtpLine) &&
    /(?:^|;)\s*profile-level-id=(?:42[4-7c-f]0|4d[89a-f]0|58[c-f]0)[0-9a-f]{2}\s*(?:;|$)/i.test(sdpFmtpLine);
  // The SIP bridge can select the first H.264 offer by codec name before it
  // sees the handset's answer. Lead with WebRTC's common profile and mode.
  return [
    ...h264.filter(modeOneBaseline),
    ...h264.filter(codec => !modeOneBaseline(codec)),
    ...capabilities.filter(({ mimeType }) => mimeType.toLowerCase() === "video/rtx"),
  ];
}

function mediaOptions(video, camera) {
  return { constraints: { audio: audioConstraints, video: camera ? videoConstraints : false }, receiveVideo: video };
}

// Add a receive-only video line after SIP.js has added the microphone. This
// allows a screen without a camera to receive a video doorphone's native SIP video.
class PhoneMedia extends Web.SessionDescriptionHandler {
  constructor(logger, factory, configuration, requireRoutedAudio) {
    super(logger, factory, configuration);
    this.requireRoutedAudio = requireRoutedAudio;
    this.iceServers = configuration.peerConnectionConfiguration.iceServers;
  }

  // SIP.js waits for every candidate, up to its timeout, before each call and
  // each answer. Send as soon as the offer can work from another network.
  waitForIceGatheringComplete(restart, timeout) {
    const complete = super.waitForIceGatheringComplete(restart, timeout);
    const peer = this.peerConnection;
    if (!peer || peer.iceGatheringState === "complete") return complete;
    let timer;
    const check = () => {
      const sdp = peer.localDescription?.sdp ?? "";
      if (!iceReady(sdp)) return;
      clearTimeout(timer);
      timer = setTimeout(() => this.iceGatheringComplete(), iceGrace(sdp, this.iceServers));
    };
    const stop = () => {
      clearTimeout(timer);
      peer.removeEventListener("icecandidate", check);
    };
    peer.addEventListener("icecandidate", check);
    check();
    return complete.finally(stop);
  }

  async getDescription(options, modifiers) {
    const description = await super.getDescription(options, modifiers);
    if (this.requireRoutedAudio && !hasRoutedAudioCandidate(description.body)) throw new MediaRouteUnavailable();
    return description;
  }

  async updateDirection(options) {
    await super.updateDirection(options);
    const peer = this.peerConnection;
    const videos = peer.getTransceivers().filter((item) => item.receiver.track.kind === "video");
    if (options?.receiveVideo && videos.length === 0 && peer.signalingState === "stable") {
      videos.push(peer.addTransceiver("video", { direction: "recvonly" }));
    }
    for (const item of videos) {
      if (!options?.receiveVideo) item.direction = "inactive";
      else if (!item.sender.track && item.direction !== "inactive") item.direction = "recvonly";
      const codecs = sipVideoCodecs(RTCRtpReceiver.getCapabilities("video")?.codecs ?? []);
      if (codecs.length) item.setCodecPreferences?.(codecs);
    }
  }
}

const messages = {
  403: "This extension cannot place that call.",
  404: "That extension is unavailable.",
  408: "The call timed out.",
  480: "That extension is unavailable.",
  486: "That extension is busy.",
  488: "The devices could not agree on media. Try an audio call.",
  603: "The call was declined.",
};

// SIP.js invokes register() itself for renewals and retries after Min-Expires.
// Observe those responses as well as explicit registration after a reconnect.
export class PhoneRegisterer extends Registerer {
  constructor(ua, requestDelegate) {
    super(ua, { expires: 180, refreshFrequency: 65 });
    this.phoneDelegate = requestDelegate;
  }

  register(options) {
    return super.register({ ...options, requestDelegate: this.phoneDelegate });
  }
}

export class BrowserPhone {
  constructor(config, publish, iceServers = [], restoredLogin = false, fresh = false) {
    this.settleUntil = fresh ? Date.now() + settleTime : 0;
    this.roomSources = new WeakMap();
    this.config = config;
    // Managed lines have a public 443 route that works on more networks.
    // The direct SIP listener remains available if that route is down.
    this.websocket = config.websocketFallback || config.websocket;
    this.routeKey = `simson.route:${config.realm}`;
    try {
      const known = globalThis.localStorage?.getItem(this.routeKey);
      if (known && config.websocketFallback && known === config.websocket) this.websocket = known;
    } catch { /* Browser storage may be restricted. */ }
    this.publish = publish;
    this.iceServers = browserIceServers(config.siteId, iceServers);
    this.restoredLogin = restoredLogin;
    this.connection = "offline";
    this.call = null;
    this.retry = 0;
    this.closed = false;
    this.wentHidden = () => { this.hiddenAt = Date.now(); };
    this.resumeNetwork = () => {
      if (this.closed || this.reconnectRunning) return;
      const slept = this.hiddenAt !== undefined && Date.now() - this.hiddenAt >= sleepCheckAge;
      this.hiddenAt = undefined;
      if (this.connection === "reconnecting" && Date.now() >= (this.retryNotBefore ?? 0)) {
        clearTimeout(this.timer);
        this.timer = undefined;
        this.retry = 0;
        this.reconnect(true);
      } else if (this.connection === "ready" && !this.ua?.isConnected()) {
        this.transportFailed = true;
        this.reconnect(true);
      } else if (this.connection === "ready" && (slept || Date.now() - Math.max(this.lastAccepted ?? 0, this.lastProbe ?? 0) >= foregroundRefreshAge)) {
        this.lastProbe = Date.now();
        void this.register();
        // Mobile systems can keep a socket "open" long after the network dropped
        // it. A healthy line answers well inside this deadline.
        clearTimeout(this.probeTimer);
        if (!this.call) this.probeTimer = setTimeout(() => {
          if (this.closed || this.call || this.connection !== "ready") return;
          this.replaceAgent = true;
          this.reconnect(true);
        }, probeDeadline);
      }
    };
    this.resumeVisible = () => {
      if (document.visibilityState === "visible") this.resumeNetwork();
      else this.wentHidden();
    };
  }

  // Relay passes expire, so each call uses the newest ones.
  setIceServers(iceServers) { this.iceServers = browserIceServers(this.config.siteId, iceServers); }

  update(values) {
    if(values.call===null)this.call?.room?.close();
    Object.assign(this, values);
    const call = this.call;
    const handler = call?.session.sessionDescriptionHandler;
    const camera = handler?.localMediaStream?.getVideoTracks().some(track => track.enabled && track.readyState === "live");
    this.publish({
      connection: this.connection,
      message: this.message ?? "",
      rejected: Boolean(this.rejected),
      call: call ? { phase: call.phase, peer: call.peer, callerName: call.callerName, video: call.video, muted: call.muted,
        speakerMuted: Boolean(call.speakerMuted), camera: Boolean(camera), cameraChanging: Boolean(call.cameraChanging), room: Boolean(call.room), roomOutput: call.room?.speaker,
        mediaConnection: handler?.peerConnection?.connectionState, outgoing: call.outgoing } : null,
      local: handler?.localMediaStream,
      remote: handler?.remoteMediaStream,
    });
  }

  // Facts about the running call, in words for the person and for support.
  async mediaReport() {
    const peer = this.call?.session.sessionDescriptionHandler?.peerConnection;
    if (!peer) return null;
    const stats = [...(await peer.getStats()).values()];
    const of = (type, kind) => stats.find((report) => report.type === type && (report.kind ?? report.mediaType) === kind);
    const pair = stats.find((report) => report.type === "candidate-pair" && report.nominated && report.state === "succeeded");
    const local = pair && stats.find((report) => report.id === pair.localCandidateId);
    const video = of("inbound-rtp", "video");
    const audio = of("inbound-rtp", "audio");
    const lost = (report) => {
      const total = (report?.packetsReceived ?? 0) + Math.max(0, report?.packetsLost ?? 0);
      return total ? Math.round(100 * Math.max(0, report.packetsLost ?? 0) / total) : 0;
    };
    return { route: local ? (local.candidateType === "relay" ? "relay" : "direct") : "none", delay: pair?.currentRoundTripTime ? Math.round(pair.currentRoundTripTime * 1000) : null,
      video: video?.frameWidth ? `${video.frameWidth} × ${video.frameHeight}` : null, videoPackets: video?.packetsReceived ?? 0, videoLoss: lost(video), audioLoss: lost(audio) };
  }

  async incomingVideoState() {
    const peer = this.call?.session.sessionDescriptionHandler?.peerConnection;
    if (!peer) return;
    const receivesVideo = peer.getTransceivers().some(({ receiver, currentDirection }) =>
      receiver.track.kind === "video" && (currentDirection === "recvonly" || currentDirection === "sendrecv"));
    if (!receivesVideo) return "unnegotiated";
    const stats = await peer.getStats();
    const inbound = [...stats.values()].filter((report) =>
      report.type === "inbound-rtp" && (report.kind ?? report.mediaType) === "video");
    if (inbound.some((report) => report.framesDecoded > 0)) return "decoded";
    if (!inbound.some((report) => report.packetsReceived > 0)) return "no-packets";
    if (inbound.some((report) => report.framesDecoded === 0)) return "no-frames";
  }

  async connect(password) {
    const rawPassword = String(password);
    if (rawPassword.length < 8 || rawPassword.length > 256 || /[\u0000-\u001f\u007f]/.test(rawPassword)) {
      throw new Error("Enter the SIP password for this extension.");
    }
    this.password = rawPassword;
    this.update({ connection: "connecting", message: "" });
    globalThis.addEventListener("online", this.resumeNetwork);
    globalThis.addEventListener("focus", this.resumeNetwork);
    globalThis.addEventListener("pageshow", this.resumeNetwork);
    document.addEventListener("visibilitychange", this.resumeVisible);
    try {
      await this.startAgent();
    } catch {
      this.transportFailed = true;
      this.reconnect();
    }
  }

  async startAgent() {
    const uri = UserAgent.makeURI(`sip:${this.config.extension}@${this.config.registrationRealm}`);
    const factory = Web.defaultMediaStreamFactory();
    const ua = new UserAgent({
      uri,
      authorizationUsername: this.config.extension,
      authorizationPassword: this.password,
      logConfiguration: false,
      logBuiltinEnabled: false,
      noAnswerTimeout: 45,
      transportOptions: { server: this.websocket, traceSip: false, connectionTimeout: 4, keepAliveInterval: 25 },
      sessionDescriptionHandlerFactory: (session) => new PhoneMedia(session.userAgent.getLogger("media"), (...args) => this.roomSources.has(session) ? Promise.resolve(this.roomSources.get(session)) : factory(...args), {
        iceGatheringTimeout: this.iceServers.length ? 4_000 : 1_200,
        // Gather while the microphone opens, so the call can leave straight after it.
        peerConnectionConfiguration: { iceServers: this.iceServers, iceCandidatePoolSize: 2, bundlePolicy: "balanced", rtcpMuxPolicy: "require" },
      }, Boolean(this.config.siteId)),
      delegate: {
        onConnect: () => {
          if (!current()) return;
          this.transportFailed = false;
          void this.register();
        },
        onDisconnect: () => {
          if (!current() || this.reconnectRunning) return;
          this.transportFailed = true;
          this.reconnect(this.connection === "ready" && document.visibilityState === "visible" && navigator.onLine !== false);
        },
        onInvite: (invite) => { if (current()) this.incoming(invite); },
      },
    });
    this.ua = ua;
    this.listenForAnswer(ua.transport);
    const current = () => !this.closed && this.ua === ua;
    const registerer = new PhoneRegisterer(ua, {
      onAccept: () => { if (current()) this.registrationAccepted(); },
      onReject: ({ message }) => { if (current()) this.registrationRejected(message.statusCode); },
      onRedirect: () => { if (current()) this.reconnect(); },
    });
    this.registerer = registerer;
    registerer.stateChange.addListener((state) => {
      if (!current()) return;
      if (state === RegistererState.Unregistered && this.connection === "ready") {
        this.reconnect();
      }
    });
    registerer.waitingChange.addListener((waiting) => {
      if (current()) this.awaitReply(registerer, waiting);
    });
    await ua.start();
  }

  awaitReply(registerer, waiting) {
    const current = () => !this.closed && this.ua !== null && this.registerer === registerer;
    clearTimeout(this.registrationTimer);
    if (waiting) {
      // A WebView can retain an open socket without delivering the SIP reply.
      this.registrationTimer = setTimeout(() => {
        if (!current() || !registerer.waiting) return;
        this.replaceAgent = true;
        this.reconnect();
      }, this.retry ? 12_000 : 5_000);
    } else {
      // SIP.js drops a reply with no matching Contact without calling onReject.
      queueMicrotask(() => {
        if (current() && !registerer.waiting && registerer.state !== RegistererState.Registered) this.reconnect();
      });
    }
  }

  async register() {
    if (this.closed || this.registerPending || !this.registerer || this.registerer.waiting) return;
    this.registerPending = true;
    try {
      await this.registerer.register();
    } catch {
      if (!this.closed) this.reconnect();
    } finally {
      this.registerPending = false;
    }
  }

  registrationAccepted() {
    if (this.closed || !this.ua.isConnected()) return;
    clearTimeout(this.timer);
    clearTimeout(this.probeTimer);
    this.timer = undefined;
    this.retry = 0;
    this.retryNotBefore = 0;
    this.retriedRejectedRenewal = false;
    this.replaceTransport = false;
    this.replaceAgent = false;
    this.lastAccepted = Date.now();
    if (this.config.websocketFallback) {
      try { globalThis.localStorage?.setItem(this.routeKey, this.websocket); }
      catch { /* The next visit starts on the secure route. */ }
    }
    this.update({ connection: "ready", message: "" });
  }

  registrationRejected(status) {
    if (this.closed) return;
    if ([401, 403, 407].includes(status) && !this.lastAccepted && Date.now() < this.settleUntil) {
      this.replaceTransport = true;
      this.retryNotBefore = Date.now() + 1_500;
    } else if ([401, 403, 407].includes(status)) {
      if ((!this.lastAccepted && !this.restoredLogin) || this.retriedRejectedRenewal) {
        this.rejected = true;
        void this.close("The SIP server rejected this login. Try your current SIP password first. Ask your administrator to check access if it still fails.");
        return;
      }
      this.retriedRejectedRenewal = true;
      this.replaceTransport = true;
      this.retryNotBefore = Date.now() + 5_000;
    }
    const retryAfter = this.registerer.retryAfter;
    if (retryAfter > 0) this.retryNotBefore = Date.now() + Math.min(retryAfter, 86_400) * 1_000;
    if (status === 408) this.replaceTransport = true;
    // SIP.js announces Unregistered before delivering the final response.
    clearTimeout(this.timer);
    this.timer = undefined;
    this.reconnect();
  }

  reconnect(immediate = false) {
    if (this.closed || this.timer) return;
    const attempt = Math.min(this.retry++, retryDelays.length - 1);
    const settling = !this.lastAccepted && Date.now() < this.settleUntil;
    this.update({ connection: settling ? "connecting" : "reconnecting", message: settling ? "Preparing your new line. This takes a few seconds." : navigator.onLine === false ?
      "Waiting for this device to reconnect to the network." : attempt >= 3 ?
        "The SIP server isn’t responding. Check that the app can reach the secure Home Assistant address and try Wi-Fi or mobile data." :
        "Trying to restore the secure SIP connection." });
    this.timer = setTimeout(async () => {
      this.timer = undefined;
      if (this.closed) return;
      this.reconnectRunning = true;
      try {
        const switchTransport = this.transportFailed && this.config.websocketFallback;
        if (this.replaceAgent || switchTransport) {
          if (this.call) { this.reconnect(); return; }
          const old = this.ua;
          this.ua = null;
          clearTimeout(this.registrationTimer);
          if (old) {
            // A dead socket can take seconds to close. Do not wait for it.
            await Promise.race([old.transport.disconnect().catch(() => {}), pause(250)]);
            void old.stop().catch(() => {});
          }
          if (this.closed) return;
          this.replaceAgent = false;
          if (switchTransport) {
            this.websocket = this.websocket === this.config.websocket ? this.config.websocketFallback : this.config.websocket;
            this.transportFailed = false;
          }
          await this.startAgent();
          return;
        }
        if (this.replaceTransport && !this.call && this.ua.isConnected()) {
          this.replaceTransport = false;
          await this.ua.transport.disconnect();
        }
        if (this.closed) return;
        if (!this.ua.isConnected()) await this.ua.reconnect();
        else await this.register();
      } catch {
        if (!this.ua?.isConnected()) this.transportFailed = true;
        this.reconnect();
      } finally {
        this.reconnectRunning = false;
      }
    }, Math.max((this.retryNotBefore ?? 0) - Date.now(), immediate ? 0 : (settling ? 1_000 : retryDelays[attempt]) * (1 + Math.random() * .2)));
  }

  bind(session, phase, peer, video, options, callerName = "") {
    const call = { session, phase, peer, callerName, video, muted: false, outgoing: phase === "dialing" };
    this.call = call;
    session.sessionDescriptionHandlerOptionsReInvite = options;
    session.delegate = { onSessionDescriptionHandler: (handler) => {
      handler.remoteMediaStream.addEventListener("addtrack", ({ track }) => {
        const refresh = () => { if (this.call === call) this.update({}); };
        track.addEventListener("unmute", refresh);
        track.addEventListener("mute", refresh);
        refresh();
      });
      handler.localMediaStream.addEventListener("addtrack", () => { if (this.call === call) this.update({}); });
      handler.peerConnection.addEventListener("connectionstatechange", () => {
        if (this.call !== call) return;
        if (handler.peerConnection?.connectionState === "failed") {
          void this.end("The media connection failed. Check network or relay access.");
        } else {
          this.update({});
        }
      });
      this.update({});
    } };
    session.stateChange.addListener((state) => {
      if (this.call !== call) return;
      if (state === SessionState.Established) {
        call.phase = "active";
        if (call.room) void call.room.connect(this,call).catch(()=>{if(this.call===call)void this.end("Room audio is unavailable.")});
      } else if (state === SessionState.Terminated) {
        call.room?.close();
        this.call = null;
      }
      this.update({});
    });
    this.update({ message: "" });
    return call;
  }

  incoming(invitation) {
    // An invitation proves the server can reach this line, even mid-renewal.
    if (this.closed || this.call) {
      void invitation.reject({ statusCode: 486 }).catch(() => {});
      return;
    }
    const peer = invitation.remoteIdentity.uri.user ?? "";
    const video = supportsVideo(invitation.body) && browserHasH264();
    this.bind(invitation, "incoming", peer, video, mediaOptions(video, false), invitation.remoteIdentity.displayName);
    const delay = answerDelay(invitation.request);
    // The camera stays off: nobody at this screen chose to be seen.
    if (delay !== null) setTimeout(() => { if (this.call?.session === invitation) void this.answer(false); }, delay * 1_000);
  }

  // Read the notice from the connection, where it is visible while a call still
  // rings, then let the SIP stack handle the message as usual.
  listenForAnswer(transport) {
    if (!transport) return;
    const handle = transport.onMessage;
    transport.onMessage = (message) => {
      handle?.call(transport, message);
      if (asksToTalk(message, this.call?.session?.request?.callId)) void this.answer(false);
    };
  }

  async dial(number, video, camera) {
    if (this.connection !== "ready" || this.call) return;
    const destination = sipDestination(number);
    if (destination === this.config.extension) throw new Error("Choose a different extension.");
    if (video && !browserHasH264()) throw new Error("This browser does not offer H.264 video. Try an audio call.");
    const target = UserAgent.makeURI(`sip:${destination}@${this.config.registrationRealm}`);
    const options = mediaOptions(video, video && camera);
    const session = new Inviter(this.ua, target, { sessionDescriptionHandlerOptions: options });
    const call = this.bind(session, "dialing", destination, video, options);
    try {
      await session.invite({ requestDelegate: {
        onProgress: ({ message }) => {
          if (this.call === call && call.phase === "dialing" && (message.statusCode === 180 || message.statusCode === 183)) {
            call.phase = "ringing";
            this.update({});
          }
        },
        onReject: ({ message }) => {
          if (this.call === call || !this.call) this.update({ message: messages[message.statusCode] ?? "The call could not connect." });
        },
      } });
    } catch (error) {
      if (this.call === call || !this.call) {
        await session.dispose().catch(() => {});
        if (this.call === call || !this.call) this.update({ call: null, message: error instanceof MediaRouteUnavailable
          ? error.message : "Could not start the call. Check microphone and camera permissions." });
      }
    }
  }

  async answerRoom(hass,settings) {
    const call=this.call;
    if(call?.phase!=="incoming")return;
    call.phase="connecting";
    this.update({});
    const room=call.room=new RoomMedia(hass,this.config.siteId,settings,message=>{if(this.call===call)this.update({message})});
    try{
      const fresh=await hass.callWS({type:"simson_v2/rooms",op:"resolve",site_id:this.config.siteId,extension:this.config.extension});
      if(this.call!==call||Object.keys({...fresh,...settings}).some(key=>fresh[key]!==settings[key]))throw new Error("Room changed");
      const stream=await room.prepare(call.video);
      if(this.call!==call||call.phase!=="connecting")throw new Error("Call changed");
      this.roomSources.set(call.session,stream);
      const options=mediaOptions(call.video,Boolean(stream.getVideoTracks().length));
      call.session.sessionDescriptionHandlerOptionsReInvite=options;
      await call.session.accept({sessionDescriptionHandlerOptions:options});
    }catch{
      room.close();
      if(this.call===call)await this.end("Room unavailable. Check the live camera, microphone and room devices.");
    }
  }

  async answer(camera) {
    const call = this.call;
    if (call?.phase !== "incoming") return;
    call.phase = "connecting";
    this.update({});
    const options = mediaOptions(call.video, call.video && camera);
    call.session.sessionDescriptionHandlerOptionsReInvite = options;
    try {
      await call.session.accept({ sessionDescriptionHandlerOptions: options });
    } catch (error) {
      if (this.call === call || !this.call) {
        await call.session.dispose().catch(() => {});
        if (this.call === call || !this.call) this.update({ call: null, message: error instanceof MediaRouteUnavailable
          ? error.message : "Could not answer. Check microphone and camera permissions." });
      }
    }
  }

  async end(message = "") {
    const call = this.call;
    if (!call || call.phase === "ending") return;
    call.room?.close();
    call.phase = "ending";
    this.update({ message });
    try {
      const { session } = call;
      if (session.state === SessionState.Established) await session.bye();
      else if (session instanceof Inviter) await session.cancel();
      else if (session instanceof Invitation) await session.reject({ statusCode: 603 });
    } catch {
      await call.session.dispose().catch(() => {});
      if (this.call === call) this.update({ call: null, message: message || "The call connection closed." });
    }
  }

  toggleMute() {
    const call = this.call;
    if (call?.phase !== "active") return;
    call.muted = !call.muted;
    if(call.room?.input)call.room.input.enabled=!call.muted;
    for (const track of call.session.sessionDescriptionHandler.localMediaStream.getAudioTracks()) track.enabled = !call.muted;
    this.update({});
  }

  toggleSpeaker() {
    if (this.call?.phase !== "active") return;
    this.call.speakerMuted = !this.call.speakerMuted;
    this.call.room?.setSpeaker(!this.call.speakerMuted);
    this.update({});
  }

  async toggleCamera() {
    const call = this.call;
    if (call?.phase !== "active" || !call.video || call.cameraChanging) return;
    if(call.room){
      const track=call.room.stream?.getVideoTracks()[0];
      if(track){track.enabled=!track.enabled;this.update({})}
      return;
    }
    const handler = call.session.sessionDescriptionHandler;
    const video = handler?.peerConnection?.getTransceivers().find(item => item.receiver.track.kind === "video");
    if (!video || !["sendrecv", "sendonly", "recvonly"].includes(video.currentDirection)) {
      this.update({ message: "This call did not negotiate a usable video connection." });
      return;
    }
    const previous = video.sender.track;
    if (previous?.readyState === "live") {
      // Mute immediately. Reuse the negotiated sender when starting a camera again.
      previous.enabled = false;
      previous.stop();
      handler.localMediaStream.removeTrack(previous);
      await video.sender.replaceTrack(null).catch(() => {});
      if (this.call === call) this.update({});
      return;
    }
    call.cameraChanging = true;
    this.update({ message: "" });
    let track;
    let changedDirection = false;
    const oldDirection = video.direction;
    const discard = async () => {
      if (!track) return;
      track.stop();
      handler.localMediaStream.removeTrack(track);
      if (video.sender.track === track) await video.sender.replaceTrack(null).catch(() => {});
      if (changedDirection && !video.stopped && handler.peerConnection?.signalingState !== "closed") video.direction = oldDirection;
    };
    try {
      const camera = await navigator.mediaDevices.getUserMedia({ video: videoConstraints });
      [track] = camera.getVideoTracks();
      if (!track) throw new Error("No camera track");
      if (this.call !== call) { await discard(); return; }
      await video.sender.replaceTrack(track);
      if (this.call !== call) { await discard(); return; }
      handler.localMediaStream.addTrack(track);
      if (video.currentDirection === "recvonly") {
        changedDirection = true;
        video.direction = "sendrecv";
        let timeout;
        const accepted = await new Promise(resolve => {
          timeout = setTimeout(() => resolve(false), 12_000);
          void call.session.invite({ requestDelegate: {
            onAccept: () => resolve(["sendrecv", "sendonly"].includes(video.currentDirection)),
            onReject: () => resolve(false), onRedirect: () => resolve(false),
          } }).catch(() => resolve(false));
        }).finally(() => clearTimeout(timeout));
        if (!accepted) {
          await discard();
          if (this.call === call) this.update({ message: "The other device didn’t accept camera sharing." });
        }
      }
    } catch {
      await discard();
      if (this.call === call) this.update({ message: "Couldn’t share the camera. Check camera access and try again." });
    } finally {
      call.cameraChanging = false;
      if (this.call === call) this.update({});
    }
  }

  dtmf(tone) {
    if (this.call?.phase !== "active" || !/^[0-9*#]$/.test(tone)) return;
    if (!this.call.session.sessionDescriptionHandler.sendDtmf(tone, { duration: 160, interToneGap: 90 })) {
      this.update({ message: "The active call did not negotiate keypad tones." });
    }
  }

  transferTo(code, destination) {
    if (this.call?.phase !== "active" || !this.call.outgoing || !/^\*[0-9]{1,4}$/.test(code) || !/^[1-9][0-9]{1,7}$/.test(destination) || destination === this.config.extension) return false;
    const handler = this.call.session.sessionDescriptionHandler;
    return handler?.sendDtmf(code + destination, { duration: 160, interToneGap: 90 }) === true;
  }

  async close(message = "") {
    if (this.closed) return;
    this.closed = true;
    this.call?.room?.close();
    this.password = null;
    clearTimeout(this.timer);
    clearTimeout(this.registrationTimer);
    clearTimeout(this.probeTimer);
    globalThis.removeEventListener("online", this.resumeNetwork);
    globalThis.removeEventListener("focus", this.resumeNetwork);
    globalThis.removeEventListener("pageshow", this.resumeNetwork);
    document.removeEventListener("visibilitychange", this.resumeVisible);
    const ua = this.ua;
    if (ua) {
      let closeTimer;
      await Promise.race([ua.stop().catch(() => {}), new Promise((resolve) => {
        closeTimer = setTimeout(() => {
          void ua.transport.disconnect().catch(() => {});
          resolve();
        }, 2_500);
      })]);
      clearTimeout(closeTimer);
    }
    this.update({ call: null, connection: "offline", message });
  }
}
