import { NextResponse } from "next/server";
import { getSendToPhoneConfig } from "@/lib/sendToPhoneServer";

export async function POST(req: Request) {
  const cfg = getSendToPhoneConfig();
  if (!cfg.configured) {
    return NextResponse.json(
      { error: "SendToPhone is not configured." },
      { status: 503 }
    );
  }

  try {
    const body = await req.text();
    const origin = req.headers.get("origin") || "http://localhost:3000";
    const res = await fetch(`${cfg.pwaUrl}/api/clips/register`, {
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
      { error: err instanceof Error ? err.message : "Manifest registration failed" },
      { status: 502 }
    );
  }
}
