import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";

interface TunnelCheckResult {
  ok: boolean;
  reachable: boolean;
  status: number | null;
  errorCode: string | null;
  reason: string;
}

function cleanOrigin(raw: string): string {
  let clean = raw.trim().replace(/\/+$/, "");
  if (clean.toLowerCase().endsWith("/api/v1")) {
    clean = clean.slice(0, -"/api/v1".length).replace(/\/+$/, "");
  }
  return clean;
}

export async function POST(req: Request) {
  try {
    const body = (await req.json()) as { url?: string; token?: string };
    const origin = cleanOrigin(String(body.url || ""));
    const token = String(body.token || "").trim();
    if (!origin || !/^https?:\/\//i.test(origin)) {
      return NextResponse.json<TunnelCheckResult>(
        {
          ok: false,
          reachable: false,
          status: null,
          errorCode: "INVALID_URL",
          reason: "Tunnel URL must start with http:// or https://.",
        },
        { status: 400 }
      );
    }

    const headers: Record<string, string> = { Accept: "application/json" };
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const low = origin.toLowerCase();
    if (low.includes("ngrok")) headers["ngrok-skip-browser-warning"] = "true";
    if (low.includes("pinggy")) headers["X-Pinggy-No-Screen"] = "true";

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 9000);
    try {
      const res = await fetch(`${origin}/api/v1/health`, {
        method: "GET",
        headers,
        cache: "no-store",
        signal: controller.signal,
      });
      const ngrokErr = res.headers.get("ngrok-error-code") || "";
      const ct = (res.headers.get("content-type") || "").toLowerCase();
      const text = await res.text().catch(() => "");

      if (res.ok && ct.includes("application/json")) {
        return NextResponse.json<TunnelCheckResult>({
          ok: true,
          reachable: true,
          status: res.status,
          errorCode: null,
          reason: "Tunnel and backend API are live (HTTP 200).",
        });
      }

      if (ngrokErr === "ERR_NGROK_3200" || text.includes("ERR_NGROK_3200")) {
        return NextResponse.json<TunnelCheckResult>({
          ok: false,
          reachable: false,
          status: res.status,
          errorCode: "ERR_NGROK_3200",
          reason:
            "Tunnel is offline (ERR_NGROK_3200). Re-run Cell 5 in your Kaggle or Colab notebook.",
        });
      }

      if (res.status === 401 || res.status === 403) {
        return NextResponse.json<TunnelCheckResult>({
          ok: false,
          reachable: true,
          status: res.status,
          errorCode: `HTTP_${res.status}`,
          reason:
            "Tunnel is LIVE, but the Access Token was rejected (401/403). Paste the latest token or tap Pull Latest.",
        });
      }

      if (ct.includes("text/html")) {
        return NextResponse.json<TunnelCheckResult>({
          ok: false,
          reachable: true,
          status: res.status,
          errorCode: "TUNNEL_INTERSTITIAL",
          reason:
            "Tunnel returned an HTML warning page instead of API JSON. Check ngrok/Pinggy status or re-run Cell 5.",
        });
      }

      return NextResponse.json<TunnelCheckResult>({
        ok: false,
        reachable: true,
        status: res.status,
        errorCode: ngrokErr || `HTTP_${res.status}`,
        reason: `Tunnel responded with HTTP ${res.status}${ngrokErr ? ` (${ngrokErr})` : ""}.`,
      });
    } catch (err) {
      const isTimeout = err instanceof Error && err.name === "AbortError";
      return NextResponse.json<TunnelCheckResult>({
        ok: false,
        reachable: false,
        status: null,
        errorCode: isTimeout ? "TIMEOUT" : "UNREACHABLE",
        reason: isTimeout
          ? "Tunnel timed out (GPU backend may be busy or notebook stopped)."
          : "Tunnel host is unreachable (DNS/offline). Re-run Cell 5 in Colab/Kaggle.",
      });
    } finally {
      clearTimeout(timer);
    }
  } catch {
    return NextResponse.json<TunnelCheckResult>(
      {
        ok: false,
        reachable: false,
        status: null,
        errorCode: "BAD_REQUEST",
        reason: "Could not parse tunnel check request.",
      },
      { status: 400 }
    );
  }
}
