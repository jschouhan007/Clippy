/**
 * Zero-cost persistent browser cache backed by IndexedDB (works on PC & Android Chrome).
 * Preserves projects, Studio 3 jobs, panel metadata, and narration/selection drafts
 * across GPU tunnel disconnects, restarts, and page reloads without size-crunch limits.
 */

const DB_NAME = "clipcat_workspace_cache_v1";
const STORE_NAME = "snapshots";

interface CacheEnvelope<T> {
  key: string;
  value: T;
  updatedAt: string;
}

function openCacheDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("IndexedDB unavailable"));
      return;
    }
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      if (!req.result.objectStoreNames.contains(STORE_NAME)) {
        req.result.createObjectStore(STORE_NAME, { keyPath: "key" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error("Failed to open cache DB"));
  });
}

export async function cacheSet<T>(key: string, value: T): Promise<void> {
  try {
    const db = await openCacheDb();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readwrite");
      const entry: CacheEnvelope<T> = {
        key,
        value,
        updatedAt: new Date().toISOString(),
      };
      tx.objectStore(STORE_NAME).put(entry);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
    db.close();
  } catch {
    // Best-effort offline cache; never break primary flow
  }
}

export async function cacheGet<T>(key: string): Promise<{ value: T; updatedAt: string } | null> {
  try {
    const db = await openCacheDb();
    const res = await new Promise<CacheEnvelope<T> | null>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readonly");
      const req = tx.objectStore(STORE_NAME).get(key);
      req.onsuccess = () => resolve((req.result as CacheEnvelope<T>) || null);
      req.onerror = () => reject(req.error);
    });
    db.close();
    if (!res) return null;
    return { value: res.value, updatedAt: res.updatedAt };
  } catch {
    return null;
  }
}

export async function cacheDelete(key: string): Promise<void> {
  try {
    const db = await openCacheDb();
    await new Promise<void>((resolve) => {
      const tx = db.transaction(STORE_NAME, "readwrite");
      tx.objectStore(STORE_NAME).delete(key);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    });
    db.close();
  } catch {
    // Ignore cleanup errors
  }
}

export async function getWorkspaceCacheSummary(): Promise<{ entries: number }> {
  try {
    const db = await openCacheDb();
    const count = await new Promise<number>((resolve) => {
      const tx = db.transaction(STORE_NAME, "readonly");
      const req = tx.objectStore(STORE_NAME).count();
      req.onsuccess = () => resolve(Number(req.result || 0));
      req.onerror = () => resolve(0);
    });
    db.close();
    return { entries: count };
  } catch {
    return { entries: 0 };
  }
}

export const CACHE_KEYS = {
  studio1Projects: "studio1:projects",
  studio1Project: (id: string) => `studio1:project:${id}`,
  studio3Jobs: "studio3:jobs",
  studio3Job: (id: string) => `studio3:job:${id}`,
  studio3Panels: (id: string) => `studio3:panels:${id}`,
  studio3Selection: (id: string) => `studio3:selection:${id}`,
};
