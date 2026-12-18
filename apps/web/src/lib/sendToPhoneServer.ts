import fs from "node:fs";
import path from "node:path";

export interface SendToPhoneConfig {
  configured: boolean;
  pwaUrl: string;
  secret: string;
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
      const k = trimmed.slice(0, eq).trim();
      if (k !== key) continue;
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

function resolveEnvVar(key: string): string {
  const fromProc = (process.env[key] || "").trim();
  if (fromProc) return fromProc;

  const cwd = process.cwd();
  const candidates = [
    path.join(cwd, ".env.local"),
    path.join(cwd, ".env"),
    path.resolve(cwd, "..", ".env"),
    path.resolve(cwd, "..", "..", ".env"),
  ];
  for (const cand of candidates) {
    const val = readEnvFileVar(cand, key);
    if (val) return val;
  }
  return "";
}

export function getSendToPhoneConfig(): SendToPhoneConfig {
  const pwaUrl = resolveEnvVar("SEND_TO_PHONE_PWA_URL").replace(/\/+$/, "");
  const secret = resolveEnvVar("SEND_TO_PHONE_SECRET") || resolveEnvVar("UPLOAD_SECRET");
  return {
    configured: Boolean(pwaUrl && secret),
    pwaUrl,
    secret,
  };
}
