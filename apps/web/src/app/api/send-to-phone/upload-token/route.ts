import { NextResponse } from "next/server";
import { getSendToPhoneConfig } from "@/lib/sendToPhoneServer";

export async function POST(req: Request) {
  const cfg = getSendToPhoneConfig();
  if (!cfg.configured) {
    return NextResponse.json(
      { error: "SEND_TO_PHONE_PWA_URL / SEND_TO_PHONE_SECRET not configured." },
      { status: 503 }
    );
  }

  try {
    const body = await req.text();
    const origin = req.headers.get("origin") || "http://localhost:3000";
    const res = await fetch(`${cfg.pwaUrl}/api/upload-token`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-upload-secret": cfg.secret,
        Origin: origin,
      },
      body,
    });
    const text = await res.text();
    return new NextResponse(text, {
      status: res.status,
      headers: { "Content-Type": "application/json" },
    });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Token exchange failed" },
      { status: 502 }
    );
  }
}
