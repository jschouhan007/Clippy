import { NextResponse } from "next/server";
import { getSendToPhoneConfig } from "@/lib/sendToPhoneServer";

export const dynamic = "force-dynamic";

export async function GET() {
  const cfg = getSendToPhoneConfig();
  return NextResponse.json({
    configured: cfg.configured,
    pwaUrl: cfg.pwaUrl || null,
  });
}
