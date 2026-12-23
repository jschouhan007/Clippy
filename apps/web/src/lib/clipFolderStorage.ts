import { FOLDER_PREFS_STORAGE_KEY } from "@/lib/smartConnect";

export type ClipStudioKey = "studio1" | "studio2" | "studio3";

export const DEFAULT_ROOT_FOLDER_NAME = "ClipCat Clips";

export const STUDIO_SUBFOLDER_NAMES: Record<ClipStudioKey, string> = {
  studio1: "Studio 1",
  studio2: "Studio 2",
  studio3: "Studio 3",
};

export const STUDIO_FILE_PREFIX: Record<ClipStudioKey, string> = {
  studio1: "ClipCat_Studio1",
  studio2: "ClipCat_Studio2",
  studio3: "ClipCat_Studio3",
};

export interface DownloadFolderPrefs {
  configured: boolean;
  rootFolderName: string;
  mode: "fs_api" | "organized_downloads";
  subfolders: {
    studio1: string;
    studio2: string;
    studio3: string;
  };
  updatedAt: string;
}

const IDB_NAME = "clipcat_fs_v1";
const IDB_STORE = "handles";
const ROOT_HANDLE_KEY = "clip_root_dir";

type DirectoryPickerWindow = Window & {
  showDirectoryPicker?: (opts?: {
    id?: string;
    mode?: "read" | "readwrite";
    startIn?: "downloads" | "videos" | "documents" | "desktop";
  }) => Promise<FileSystemDirectoryHandle>;
};

export function supportsDirectoryPicker(): boolean {
  if (typeof window === "undefined") return false;
  return typeof (window as DirectoryPickerWindow).showDirectoryPicker === "function";
}

export function getDownloadFolderPrefs(): DownloadFolderPrefs | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(FOLDER_PREFS_STORAGE_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as DownloadFolderPrefs;
  } catch {
    return null;
  }
}

export function saveDownloadFolderPrefs(prefs: DownloadFolderPrefs): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(FOLDER_PREFS_STORAGE_KEY, JSON.stringify(prefs));
  window.dispatchEvent(new CustomEvent("clipcat:folder-prefs-changed", { detail: prefs }));
}

function openHandleDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(IDB_NAME, 1);
    req.onupgradeneeded = () => {
      if (!req.result.objectStoreNames.contains(IDB_STORE)) {
        req.result.createObjectStore(IDB_STORE);
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error("IndexedDB unavailable"));
  });
}

async function storeRootHandle(handle: FileSystemDirectoryHandle): Promise<void> {
  const db = await openHandleDb();
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(IDB_STORE, "readwrite");
    tx.objectStore(IDB_STORE).put(handle, ROOT_HANDLE_KEY);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error || new Error("Failed to save folder permission"));
  });
  db.close();
}

async function loadRootHandle(): Promise<FileSystemDirectoryHandle | null> {
  if (typeof indexedDB === "undefined") return null;
  try {
    const db = await openHandleDb();
    const handle = await new Promise<FileSystemDirectoryHandle | null>((resolve, reject) => {
      const tx = db.transaction(IDB_STORE, "readonly");
      const req = tx.objectStore(IDB_STORE).get(ROOT_HANDLE_KEY);
      req.onsuccess = () => resolve((req.result as FileSystemDirectoryHandle) || null);
      req.onerror = () => reject(req.error);
    });
    db.close();
    return handle;
  } catch {
    return null;
  }
}

export async function clearStoredFolderHandle(): Promise<void> {
  if (typeof indexedDB !== "undefined") {
    try {
      const db = await openHandleDb();
      await new Promise<void>((resolve) => {
        const tx = db.transaction(IDB_STORE, "readwrite");
        tx.objectStore(IDB_STORE).delete(ROOT_HANDLE_KEY);
        tx.oncomplete = () => resolve();
        tx.onerror = () => resolve();
      });
      db.close();
    } catch {
      // Ignore cleanup errors
    }
  }
  if (typeof window !== "undefined") {
    window.localStorage.removeItem(FOLDER_PREFS_STORAGE_KEY);
    window.dispatchEvent(new CustomEvent("clipcat:folder-prefs-changed", { detail: null }));
  }
}

async function ensureWritePermission(handle: FileSystemDirectoryHandle): Promise<boolean> {
  const permHandle = handle as FileSystemDirectoryHandle & {
    queryPermission?: (opts: { mode: "readwrite" }) => Promise<PermissionState>;
    requestPermission?: (opts: { mode: "readwrite" }) => Promise<PermissionState>;
  };
  if (typeof permHandle.queryPermission === "function") {
    const current = await permHandle.queryPermission({ mode: "readwrite" });
    if (current === "granted") return true;
  }
  if (typeof permHandle.requestPermission === "function") {
    const requested = await permHandle.requestPermission({ mode: "readwrite" });
    return requested === "granted";
  }
  return true;
}

/**
 * Ask the user to select/approve the default parent folder and immediately create
 * the ClipCat Clips folder with Studio 1, Studio 2, and Studio 3 subfolders inside it.
 */
export async function setupDefaultClipFolders(): Promise<DownloadFolderPrefs> {
  if (!supportsDirectoryPicker()) {
    const fallback: DownloadFolderPrefs = {
      configured: true,
      rootFolderName: DEFAULT_ROOT_FOLDER_NAME,
      mode: "organized_downloads",
      subfolders: { ...STUDIO_SUBFOLDER_NAMES },
      updatedAt: new Date().toISOString(),
    };
    saveDownloadFolderPrefs(fallback);
    return fallback;
  }

  const picker = (window as DirectoryPickerWindow).showDirectoryPicker!;
  const chosenParent = await picker({
    id: "clipcat-clips-root",
    mode: "readwrite",
    startIn: "downloads",
  });

  // If user already picked a folder literally named "ClipCat Clips", use it directly;
  // otherwise auto-create "ClipCat Clips" inside their chosen folder.
  const rootDir =
    chosenParent.name.trim().toLowerCase() === DEFAULT_ROOT_FOLDER_NAME.toLowerCase()
      ? chosenParent
      : await chosenParent.getDirectoryHandle(DEFAULT_ROOT_FOLDER_NAME, { create: true });

  await Promise.all([
    rootDir.getDirectoryHandle(STUDIO_SUBFOLDER_NAMES.studio1, { create: true }),
    rootDir.getDirectoryHandle(STUDIO_SUBFOLDER_NAMES.studio2, { create: true }),
    rootDir.getDirectoryHandle(STUDIO_SUBFOLDER_NAMES.studio3, { create: true }),
  ]);

  await storeRootHandle(rootDir);

  const prefs: DownloadFolderPrefs = {
    configured: true,
    rootFolderName: rootDir.name || DEFAULT_ROOT_FOLDER_NAME,
    mode: "fs_api",
    subfolders: { ...STUDIO_SUBFOLDER_NAMES },
    updatedAt: new Date().toISOString(),
  };
  saveDownloadFolderPrefs(prefs);
  return prefs;
}

export function sanitizeClipFileName(rawName: string, studio: ClipStudioKey): string {
  const base = rawName
    .replace(/\.mp4$/i, "")
    .replace(/[^a-zA-Z0-9._-]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 64) || "clip";
  const prefix = STUDIO_FILE_PREFIX[studio];
  const alreadyPrefixed = base.toLowerCase().startsWith(prefix.toLowerCase());
  return `${alreadyPrefixed ? base : `${prefix}_${base}`}.mp4`;
}

export interface SaveClipResult {
  savedVia: "fs_api" | "download_fallback";
  displayPath: string;
  fileName: string;
}

function triggerBrowserDownload(blob: Blob, fileName: string): void {
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objUrl;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(objUrl), 2500);
}

/**
 * Save a rendered clip URL or Blob into `<ClipCat Clips>/<Studio 1|2|3>/` when folder
 * permission exists, or fall back cleanly to organized Downloads naming.
 */
export async function saveClipToStudioFolder(params: {
  sourceUrl?: string;
  blob?: Blob;
  fileName: string;
  studio: ClipStudioKey;
}): Promise<SaveClipResult> {
  const fileName = sanitizeClipFileName(params.fileName, params.studio);
  const subName = STUDIO_SUBFOLDER_NAMES[params.studio];

  let blob = params.blob || null;
  if (!blob) {
    if (!params.sourceUrl) {
      throw new Error("No video URL or blob provided.");
    }
    const res = await fetch(params.sourceUrl, { cache: "no-store" });
    if (!res.ok) {
      throw new Error(`Could not download MP4 (${res.status}).`);
    }
    blob = await res.blob();
  }

  const prefs = getDownloadFolderPrefs();
  if (prefs?.mode === "fs_api" && supportsDirectoryPicker()) {
    try {
      const rootHandle = await loadRootHandle();
      if (rootHandle && (await ensureWritePermission(rootHandle))) {
        const subDir = await rootHandle.getDirectoryHandle(subName, { create: true });
        const fileHandle = await subDir.getFileHandle(fileName, { create: true });
        const writable = await fileHandle.createWritable();
        await writable.write(blob);
        await writable.close();
        return {
          savedVia: "fs_api",
          displayPath: `${rootHandle.name}/${subName}/${fileName}`,
          fileName,
        };
      }
    } catch {
      // Fall through cleanly to normal browser download
    }
  }

  triggerBrowserDownload(blob, fileName);
  return {
    savedVia: "download_fallback",
    displayPath: `Downloads/${fileName}`,
    fileName,
  };
}
