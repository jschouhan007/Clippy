import { NextRequest, NextResponse } from "next/server";
import { openrouter, NEMOTRON_MODEL } from "@/lib/openrouter";

const RAW_ORIGIN = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000")
  .trim()
  .replace(/\/+$/, "");
const BACKEND_BASE = RAW_ORIGIN.endsWith("/api/v1") ? RAW_ORIGIN : `${RAW_ORIGIN}/api/v1`;

function isLocalOnlyBlocked(req: NextRequest): boolean {
  const envFlag = (process.env.VIRALCUT_LOCAL_ONLY || process.env.NEXT_PUBLIC_LOCAL_ONLY || "")
    .trim()
    .toLowerCase();
  if (["1", "true", "yes", "on"].includes(envFlag)) {
    return true;
  }
  const cookieVal = (
    req.cookies.get("viralcut_local_only")?.value ||
    req.cookies.get("clipcat_local_only")?.value ||
    ""
  )
    .trim()
    .toLowerCase();
  return ["1", "true", "yes", "on"].includes(cookieVal);
}

export async function POST(req: NextRequest) {
  try {
    if (isLocalOnlyBlocked(req)) {
      return NextResponse.json(
        {
          error: "Remote AI transmission is hard-blocked while VIRALCUT_LOCAL_ONLY is enabled.",
          code: "LOCAL_ONLY_BLOCKED",
        },
        { status: 409 }
      );
    }

    // Verify authenticated & entitled session strictly server-side before invoking AI
    const cookieHeader = req.headers.get("cookie") || "";
    const authRes = await fetch(`${BACKEND_BASE}/auth/me`, {
      headers: cookieHeader ? { cookie: cookieHeader } : {},
      cache: "no-store",
    });
    if (!authRes.ok) {
      return NextResponse.json({ error: "Authentication check failed" }, { status: 401 });
    }
    const authJson = await authRes.json();
    if (!authJson?.authenticated || !authJson?.user) {
      return NextResponse.json({ error: "Authentication required" }, { status: 401 });
    }
    if (!authJson.user.is_admin && !authJson.user.entitlement?.has_access) {
      return NextResponse.json(
        { error: "Active subscription required to use AI Script Coach" },
        { status: 402 }
      );
    }

    const body = await req.json();
    const prompt = String(body.prompt || "How can I maximize retention for this short-form video clip?").slice(0, 1000);
    const clipText = String(body.clipText || "").slice(0, 8000);

    const userMessage = `You are an expert short-form video editor.\nClip Transcript: "${clipText}"\nTask: ${prompt}`;

    const stream = await openrouter.chat.send({
      chatRequest: {
        model: NEMOTRON_MODEL,
        messages: [{ role: "user", content: userMessage }],
        stream: true,
      },
    });

    let fullResponse = "";
    let reasoningTokens = 0;

    for await (const chunk of stream) {
      const delta = chunk.choices[0]?.delta?.content;
      if (delta) {
        fullResponse += delta;
      }
      if (chunk.usage?.completionTokensDetails?.reasoningTokens) {
        reasoningTokens = chunk.usage.completionTokensDetails.reasoningTokens;
      }
    }

    return NextResponse.json({
      model: NEMOTRON_MODEL,
      response: fullResponse,
      reasoningTokens,
    });
  } catch (err: unknown) {
    const errorMsg = err instanceof Error ? err.message : "OpenRouter Nemotron stream error";
    return NextResponse.json({ error: errorMsg }, { status: 500 });
  }
}
