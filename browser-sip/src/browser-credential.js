const databaseName = "simson-browser-phone";
const storeName = "lines";

export function credentialScope(config, userId) {
  if (!config.siteId || !userId || !globalThis.isSecureContext || !globalThis.crypto?.subtle || !globalThis.indexedDB) return "";
  return JSON.stringify([userId, config.siteId, config.registrationRealm, config.extension, config.websocket, config.relay]);
}

async function withStore(mode, action) {
  const db = await new Promise((resolve, reject) => {
    const request = indexedDB.open(databaseName, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(storeName);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, mode);
      const request = action(tx.objectStore(storeName));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

export async function saveCredential(scope, credential) {
  const key = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const additionalData = new TextEncoder().encode(scope);
  const plaintext = new TextEncoder().encode(JSON.stringify(credential));
  try {
    const ciphertext = await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData }, key, plaintext);
    await withStore("readwrite", (store) => store.put({ key, iv, ciphertext }, scope));
  } finally {
    plaintext.fill(0);
  }
}

export async function loadCredential(scope) {
  const record = await withStore("readonly", (store) => store.get(scope));
  if (!record) return null;
  const additionalData = new TextEncoder().encode(scope);
  const plaintext = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: record.iv, additionalData }, record.key, record.ciphertext));
  try {
    return JSON.parse(new TextDecoder().decode(plaintext));
  } finally {
    plaintext.fill(0);
  }
}

export function hasCredential(scope) {
  return withStore("readonly", (store) => store.getKey(scope));
}

export function forgetCredential(scope) {
  return withStore("readwrite", (store) => store.delete(scope));
}
