import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { del, list, put } from "@vercel/blob";
import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";

interface SyncState {
  url?: string;
  token?: string;
  notebooks?: {
    colab?: string;
    kaggle?: string;
    colabCpu?: string;
    kaggleCpu?: string;
  };
  youtubeClientId?: string;
  youtubeHistory?: Array<{
    id: string;
    title: string;
    url: string;
    uploadedAt: string;
    publishAt?: string | null;
  }>;
  youtubeQuota?: {
    dayKey: string;
    unitsUsed: number;
  };
  brandKit?: Record<string, unknown>;
  seriesGlossaries?: Record<string, string>;
  a11yPrefs?: {
    highContrast?: boolean;
    reduceMotion?: boolean;
  };
  updatedAt: string;
  updatedBy?: string;
}

interface EncryptedEnvelope {
  v: 1;
  alg: "aes-256-gcm";
  iv: string;
  tag: string;
  data: string;
}

function readEnvFileVar(filePath: string, key: string): string {
  try {
    if (!fs.existsSync(filePath)) return "";
    const raw = fs.readFileSync(filePath, "utf8");
    for (const line of raw.split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#")) continue;
      const eq = trimmed.indexOf("=");
      if (eq === -1) continue;
      if (trimmed.slice(0, eq).trim() !== key) continue;
      let val = trimmed.slice(eq + 1).trim();
      if (
        (val.startsWith('"') && val.endsWith('"')) ||
        (val.startsWith("'") && val.endsWith("'"))
      ) {
        val = val.slice(1, -1);
      }
      return val.trim();
    }
  } catch {
    return "";
  }
  return "";
}

function resolveEnv(key: string): string {
  const fromProc = (process.env[key] || "").trim();
  if (fromProc) return fromProc;
  const cwd = process.cwd();
  for (const cand of [
    path.join(cwd, ".env.local"),
    path.join(cwd, ".env"),
    path.resolve(cwd, "..", ".env"),
    path.resolve(cwd, "..", "..", ".env"),
  ]) {
    const val = readEnvFileVar(cand, key);
    if (val) return val;
  }
  return "";
}

function getSyncConfig(): {
  secret: string;
  blobToken: string;
  secretConfigured: boolean;
  blobConfigured: boolean;
} {
  const secret =
    resolveEnv("CLIPCAT_SYNC_SECRET") ||
    resolveEnv("SEND_TO_PHONE_SECRET") ||
    resolveEnv("UPLOAD_SECRET");
  const blobToken = resolveEnv("BLOB_READ_WRITE_TOKEN");
  return {
    secret,
    blobToken,
    secretConfigured: Boolean(secret),
    blobConfigured: Boolean(blobToken),
  };
}

function verifySecret(req: Request, expected: string): boolean {
  const presented =
    req.headers.get("x-clipcat-sync-secret")?.trim() ||
    req.headers.get("authorization")?.replace(/^bearer\s+/i, "").trim() ||
    "";
  if (!presented || !expected) return false;
  const a = Buffer.from(presented, "utf8");
  const b = Buffer.from(expected, "utf8");
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

function deriveKey(secret: string): Buffer {
  return crypto.createHash("sha256").update(`clipcat-tunnel-sync:${secret}`).digest();
}

function blobPrefixForSecret(secret: string): string {
  const slot = crypto.createHash("sha256").update(secret).digest("hex").slice(0, 16);
  return `clipcat-sync/${slot}/`;
}

function legacyBlobPathForSecret(secret: string): string {
  const slot = crypto.createHash("sha256").update(secret).digest("hex").slice(0, 16);
  return `clipcat-sync/${slot}.enc.json`;
}

function encryptState(state: SyncState, secret: string): EncryptedEnvelope {
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv("aes-256-gcm", deriveKey(secret), iv);
  const plaintext = Buffer.from(JSON.stringify(state), "utf8");
  const enc = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  const tag = cipher.getAuthTag();
  return {
    v: 1,
    alg: "aes-256-gcm",
    iv: iv.toString("base64"),
    tag: tag.toString("base64"),
    data: enc.toString("base64"),
  };
}

function decryptState(env: EncryptedEnvelope, secret: string): SyncState | null {
  try {
    const decipher = crypto.createDecipheriv(
      "aes-256-gcm",
      deriveKey(secret),
      Buffer.from(env.iv, "base64")
    );
    decipher.setAuthTag(Buffer.from(env.tag, "base64"));
    const dec = Buffer.concat([
      decipher.update(Buffer.from(env.data, "base64")),
      decipher.final(),
    ]);
    const parsed = JSON.parse(dec.toString("utf8")) as SyncState;
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

async function readCurrentState(secret: string, blobToken: string): Promise<SyncState | null> {
  const prefix = blobPrefixForSecret(secret);
  const listed = await list({ prefix, limit: 20, token: blobToken });
  let match = listed.blobs
    .slice()
    .sort((a, b) => b.pathname.localeCompare(a.pathname))[0];

  // Fallback to legacy single-path blob so existing synced state keeps working seamlessly
  if (!match?.url) {
    const legacyPath = legacyBlobPathForSecret(secret);
    const legacy = await list({ prefix: legacyPath, limit: 5, token: blobToken });
    match = legacy.blobs.find((b) => b.pathname === legacyPath) || legacy.blobs[0];
  }
  if (!match?.url) return null;

  const sep = match.url.includes("?") ? "&" : "?";
  const res = await fetch(`${match.url}${sep}t=${Date.now()}`, {
    cache: "no-store",
    headers: { "Cache-Control": "no-cache" },
  });
  if (!res.ok) return null;
  const envelope = (await res.json()) as EncryptedEnvelope;
  if (envelope?.v !== 1 || envelope?.alg !== "aes-256-gcm") return null;
  return decryptState(envelope, secret);
}

function cleanOrigin(raw: string): string {
  let clean = raw.trim().replace(/\/+$/, "");
  if (clean.toLowerCase().endsWith("/api/v1")) {
    clean = clean.slice(0, -"/api/v1".length).replace(/\/+$/, "");
  }
  return clean;
}

export async function GET(req: Request) {
  const { secret, blobToken, secretConfigured, blobConfigured } = getSyncConfig();
  const reqUrl = new URL(req.url);

  // Safe unauthenticated capability probe so the UI can show setup status
  if (reqUrl.searchParams.get("probe") === "1") {
    return NextResponse.json({
      ok: true,
      secretConfigured,
      blobConfigured,
      configured: secretConfigured && blobConfigured,
    });
  }

  if (!secretConfigured) {
    return NextResponse.json(
      {
        error:
          "Set CLIPCAT_SYNC_SECRET (or SEND_TO_PHONE_SECRET) in Vercel Environment Variables first.",
      },
      { status: 503 }
    );
  }
  if (!verifySecret(req, secret)) {
    return NextResponse.json({ error: "Invalid sync passcode." }, { status: 401 });
  }
  if (!blobConfigured) {
    return NextResponse.json(
      {
        error:
          "Connect a free Vercel Blob store to this project (Vercel → Storage → Blob → Connect) so BLOB_READ_WRITE_TOKEN is available.",
      },
      { status: 503 }
    );
  }

  try {
    const state = await readCurrentState(secret, blobToken);
    return NextResponse.json({ ok: true, state });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to read synced state." },
      { status: 500 }
    );
  }
}

export async function POST(req: Request) {
  const { secret, blobToken, secretConfigured, blobConfigured } = getSyncConfig();

  if (!secretConfigured) {
    return NextResponse.json(
      {
        error:
          "Set CLIPCAT_SYNC_SECRET (or SEND_TO_PHONE_SECRET) in Vercel Environment Variables first.",
      },
      { status: 503 }
    );
  }
  if (!verifySecret(req, secret)) {
    return NextResponse.json({ error: "Invalid sync passcode." }, { status: 401 });
  }
  if (!blobConfigured) {
    return NextResponse.json(
      {
        error:
          "Connect a free Vercel Blob store to this project (Vercel → Storage → Blob → Connect) so BLOB_READ_WRITE_TOKEN is available.",
      },
      { status: 503 }
    );
  }

  try {
    const body = (await req.json()) as Partial<SyncState>;
    const existing = await readCurrentState(secret, blobToken).catch(() => null);

    const nextUrl =
      typeof body.url === "string" && body.url.trim()
        ? cleanOrigin(body.url)
        : existing?.url || "";
    const nextToken =
      typeof body.token === "string" && body.token.trim()
        ? body.token.trim()
        : existing?.token || "";

    if (nextUrl && !/^https?:\/\//i.test(nextUrl)) {
      return NextResponse.json({ error: "Invalid tunnel URL." }, { status: 400 });
    }

    const nextNotebooks = {
      colab:
        body.notebooks?.colab !== undefined
          ? String(body.notebooks.colab || "").trim()
          : existing?.notebooks?.colab || "",
      kaggle:
        body.notebooks?.kaggle !== undefined
          ? String(body.notebooks.kaggle || "").trim()
          : existing?.notebooks?.kaggle || "",
      colabCpu:
        body.notebooks?.colabCpu !== undefined
          ? String(body.notebooks.colabCpu || "").trim()
          : existing?.notebooks?.colabCpu || "",
      kaggleCpu:
        body.notebooks?.kaggleCpu !== undefined
          ? String(body.notebooks.kaggleCpu || "").trim()
          : existing?.notebooks?.kaggleCpu || "",
    };

    const nextYoutubeClientId =
      body.youtubeClientId !== undefined
        ? String(body.youtubeClientId || "").trim()
        : existing?.youtubeClientId || "";

    // Merge YouTube history by video id (newest first, capped at 100)
    let nextYoutubeHistory = existing?.youtubeHistory || [];
    if (Array.isArray(body.youtubeHistory)) {
      const byId = new Map<string, NonNullable<SyncState["youtubeHistory"]>[number]>();
      for (const item of [...body.youtubeHistory, ...nextYoutubeHistory]) {
        if (item && typeof item.id === "string" && item.id) {
          if (!byId.has(item.id)) byId.set(item.id, item);
        }
      }
      nextYoutubeHistory = Array.from(byId.values())
        .sort((a, b) => (b.uploadedAt || "").localeCompare(a.uploadedAt || ""))
        .slice(0, 100);
    }

    // Keep highest quota count for the current Pacific day
    let nextYoutubeQuota = existing?.youtubeQuota;
    if (body.youtubeQuota && typeof body.youtubeQuota.dayKey === "string") {
      const inc = body.youtubeQuota;
      if (!nextYoutubeQuota || inc.dayKey > nextYoutubeQuota.dayKey) {
        nextYoutubeQuota = { dayKey: inc.dayKey, unitsUsed: Math.max(0, Number(inc.unitsUsed || 0)) };
      } else if (inc.dayKey === nextYoutubeQuota.dayKey) {
        nextYoutubeQuota = {
          dayKey: inc.dayKey,
          unitsUsed: Math.max(Number(nextYoutubeQuota.unitsUsed || 0), Number(inc.unitsUsed || 0)),
        };
      }
    }

    const nextBrandKit =
      body.brandKit && typeof body.brandKit === "object"
        ? { ...(existing?.brandKit || {}), ...body.brandKit }
        : existing?.brandKit;

    const nextGlossaries =
      body.seriesGlossaries && typeof body.seriesGlossaries === "object"
        ? { ...(existing?.seriesGlossaries || {}), ...body.seriesGlossaries }
        : existing?.seriesGlossaries;

    const nextA11yPrefs =
      body.a11yPrefs && typeof body.a11yPrefs === "object"
        ? { ...(existing?.a11yPrefs || {}), ...body.a11yPrefs }
        : existing?.a11yPrefs;

    const nextState: SyncState = {
      ...(nextUrl ? { url: nextUrl } : {}),
      ...(nextToken ? { token: nextToken } : {}),
      ...(nextNotebooks.colab || nextNotebooks.kaggle || nextNotebooks.colabCpu || nextNotebooks.kaggleCpu
        ? { notebooks: nextNotebooks }
        : {}),
      ...(nextYoutubeClientId ? { youtubeClientId: nextYoutubeClientId } : {}),
      ...(nextYoutubeHistory.length > 0 ? { youtubeHistory: nextYoutubeHistory } : {}),
      ...(nextYoutubeQuota ? { youtubeQuota: nextYoutubeQuota } : {}),
      ...(nextBrandKit ? { brandKit: nextBrandKit } : {}),
      ...(nextGlossaries && Object.keys(nextGlossaries).length > 0
        ? { seriesGlossaries: nextGlossaries }
        : {}),
      ...(nextA11yPrefs ? { a11yPrefs: nextA11yPrefs } : {}),
      updatedAt: new Date().toISOString(),
      updatedBy: String(body.updatedBy || "web").slice(0, 32),
    };

    const envelope = encryptState(nextState, secret);
    const prefix = blobPrefixForSecret(secret);
    const stamp = String(Date.now()).padStart(15, "0");
    const pathname = `${prefix}${stamp}.enc.json`;
    await put(pathname, JSON.stringify(envelope), {
      access: "public",
      addRandomSuffix: false,
      allowOverwrite: true,
      contentType: "application/json",
      cacheControlMaxAge: 60,
      token: blobToken,
    });

    // Best-effort cleanup of older versioned blobs + legacy blob so only 1 tiny JSON remains
    try {
      const [oldVersioned, oldLegacy] = await Promise.all([
        list({ prefix, limit: 50, token: blobToken }),
        list({ prefix: legacyBlobPathForSecret(secret), limit: 5, token: blobToken }),
      ]);
      const toDelete = [
        ...oldVersioned.blobs.filter((b) => b.pathname !== pathname).map((b) => b.url),
        ...oldLegacy.blobs.map((b) => b.url),
      ];
      if (toDelete.length > 0) {
        await del(toDelete, { token: blobToken });
      }
    } catch {
      // Non-fatal cleanup
    }

    return NextResponse.json({ ok: true, state: nextState });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Failed to save synced state." },
      { status: 500 }
    );
  }
}
