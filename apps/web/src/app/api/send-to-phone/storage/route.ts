import { NextResponse } from "next/server";
import { getSendToPhoneConfig } from "@/lib/sendToPhoneServer";

export const dynamic = "force-dynamic";

export async function GET() {
  const cfg = getSendToPhoneConfig();
  if (!cfg.configured) {
    return NextResponse.json(
      { error: "Configure SEND_TO_PHONE_PWA_URL and SEND_TO_PHONE_SECRET in .env.local first." },
      { status: 503 }
    );
  }

  try {
    const res = await fetch(`${cfg.pwaUrl}/api/storage`, {
      headers: { "x-upload-secret": cfg.secret },
      cache: "no-store",
    });
    const text = await res.text();
    return new NextResponse(text, {
      status: res.status,
      headers: { "Content-Type": "application/json" },
    });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Could not reach SendToPhone PWA" },
      { status: 502 }
    );
  }
}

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
    const res = await fetch(`${cfg.pwaUrl}/api/storage`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-upload-secret": cfg.secret,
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
      { error: err instanceof Error ? err.message : "Failed to free cloud storage" },
      { status: 502 }
    );
  }
}
