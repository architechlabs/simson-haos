// Plays the picture of a room's call with hardly any delay.
//
// Home Assistant sends one MP4 fragment per frame. The page feeds them to a
// video element and stays at the newest frame.

const LIVE_EDGE = 0.12; // seconds behind the newest frame after a jump
const TOO_LATE = 0.8;
const KEEP = 10;
const HEADER_LIMIT = 65536;

const mediaSource = () => globalThis.ManagedMediaSource ?? globalThis.MediaSource;
export const canPlayLive = () => typeof mediaSource() === "function";

// The codec as browsers write it, from the avcC box of the MP4 header.
export function codecOf(bytes) {
  for (let at = 0; at + 8 <= bytes.length; at++) {
    if (bytes[at] === 0x61 && bytes[at + 1] === 0x76 && bytes[at + 2] === 0x63 && bytes[at + 3] === 0x43) {
      return `avc1.${[...bytes.subarray(at + 5, at + 8)].map((value) => value.toString(16).padStart(2, "0")).join("")}`;
    }
  }
  return "";
}

// Where to continue, or null when the video is close enough to now.
export function catchUp(current, start, end) {
  if (current >= start && end - current <= TOO_LATE) return null;
  return Math.max(start, end - LIVE_EDGE);
}

// Runs for every frame of a call, so it removes its own listeners.
export const once = (target, name, signal) => new Promise((resolve, reject) => {
  const settled = new AbortController();
  const on = (source, event, then) => source.addEventListener(event, () => { settled.abort(); then(); }, { signal: settled.signal });
  on(target, name, resolve);
  on(target, "error", () => reject(new Error("The picture could not be shown.")));
  on(signal, "abort", () => reject(new Error("Stopped")));
});

// The network may cut the MP4 header into pieces. Null when the stream ends before the codec is known.
export async function readHeader(reader) {
  let bytes = new Uint8Array(0);
  for (;;) {
    const { value, done } = await reader.read();
    if (done || bytes.length > HEADER_LIMIT) return null;
    const joined = new Uint8Array(bytes.length + value.length);
    joined.set(bytes);
    joined.set(value, bytes.length);
    bytes = joined;
    const codec = codecOf(bytes);
    if (codec) return { codec, bytes };
  }
}

async function play(video, open, signal) {
  const Source = mediaSource();
  const source = new Source();
  const address = URL.createObjectURL(source);
  const attempt = new AbortController();
  const stop = AbortSignal.any ? AbortSignal.any([signal, attempt.signal]) : signal;
  try {
    const opened = once(source, "sourceopen", stop);
    video.src = address;
    const [response] = await Promise.all([open(stop), opened]);
    if (!response.ok || !response.body) throw new Error("The picture is not ready.");
    const reader = response.body.getReader();
    const header = await readHeader(reader);
    if (!header) throw new Error("The picture is not ready.");
    const buffer = source.addSourceBuffer(`video/mp4; codecs="${header.codec}"`);
    let { bytes } = header;
    for (;;) {
      const added = once(buffer, "updateend", stop);
      buffer.appendBuffer(bytes);
      await added;
      const ranges = buffer.buffered;
      if (ranges.length) {
        const next = catchUp(video.currentTime, ranges.start(ranges.length - 1), ranges.end(ranges.length - 1));
        if (next !== null) video.currentTime = next;
        if (video.paused) video.play().catch(() => {});
        if (video.currentTime - ranges.start(0) > KEEP * 2) {
          const removed = once(buffer, "updateend", stop);
          buffer.remove(0, video.currentTime - KEEP);
          await removed;
        }
      }
      const { value, done } = await reader.read();
      if (done || signal.aborted) return;
      bytes = value;
    }
  } finally {
    attempt.abort();
    URL.revokeObjectURL(address);
  }
}

// A video element that shows the live picture until stop() is called.
export function livePicture(hass, room) {
  const video = document.createElement("video");
  Object.assign(video, { muted: true, autoplay: true, playsInline: true, disableRemotePlayback: true });
  video.setAttribute("aria-label", "Picture from the other side");
  const ending = new AbortController();
  void (async () => {
    while (!ending.signal.aborted) {
      try {
        await play(video, (signal) => hass().fetchWithAuth(`/api/simson/rooms/${encodeURIComponent(room)}/live`, { signal }), ending.signal);
      } catch { /* The network changed or the call is just starting. Try again. */ }
      if (!ending.signal.aborted) await new Promise((resolve) => setTimeout(resolve, 400));
    }
    video.removeAttribute("src");
    video.load();
  })();
  return { video, stop: () => ending.abort() };
}
