import { NextRequest, NextResponse } from "next/server";
import { openrouter, NEMOTRON_MODEL } from "@/lib/openrouter";

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const prompt = body.prompt || "How can I maximize retention for this short-form video clip?";
    const clipText = body.clipText || "";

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
