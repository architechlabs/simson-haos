import test from "node:test";
import assert from "node:assert/strict";
import { getEventListeners } from "node:events";

const { catchUp, codecOf, once, readHeader } = await import("../../custom_components/simson/www/live-picture.js");

test("the codec is read from the header, and data without one gives nothing", () => {
  assert.equal(codecOf(Uint8Array.from([0, 0, 0, 40, 0x61, 0x76, 0x63, 0x43, 1, 0x42, 0xc0, 0x0c, 0xff])), "avc1.42c00c");
  assert.equal(codecOf(new Uint8Array(64)), "");
  assert.equal(codecOf(new Uint8Array(0)), "");
});

test("the picture stays close to now", () => {
  assert.equal(catchUp(10, 5, 10.5), null, "close enough");
  assert.equal(catchUp(0, 40, 40.05), 40, "someone who joins later starts at the first frame");
  assert.ok(Math.abs(catchUp(10, 5, 13) - 12.88) < 1e-9, "after a pause it jumps to the newest frame");
});

test("a header that arrives in pieces is put together, nothing is lost", async () => {
  const header = new Uint8Array([0, 0, 0, 20, 0x61, 0x76, 0x63, 0x43, 1, 0x42, 0xe0, 0x1f, 9, 9]);
  const pieces = [header.subarray(0, 6), header.subarray(6, 9), header.subarray(9)];
  const reader = { read: async () => (pieces.length ? { value: pieces.shift(), done: false } : { done: true }) };
  assert.deepEqual(await readHeader(reader), { codec: "avc1.42e01f", bytes: header });
  assert.equal(await readHeader(reader), null);
});

test("waiting for a frame leaves no listeners behind", async () => {
  const buffer = new EventTarget();
  const { signal } = new AbortController();
  for (let i = 0; i < 5; i++) {
    const added = once(buffer, "updateend", signal);
    buffer.dispatchEvent(new Event("updateend"));
    await added;
  }
  assert.equal(getEventListeners(signal, "abort").length, 0);
  assert.equal(getEventListeners(buffer, "error").length, 0);
});

test("waiting ends when the picture is closed", async () => {
  const closing = new AbortController();
  const added = once(new EventTarget(), "updateend", closing.signal);
  closing.abort();
  await assert.rejects(added);
});
