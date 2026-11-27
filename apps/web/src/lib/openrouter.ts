import { OpenRouter } from "@openrouter/sdk";

/**
 * OpenRouter client for the optional hosted "Nemotron" engine.
 *
 * The API key is **never** hardcoded. It is read from the environment at
 * call time so the module can always be imported — when no key is configured
 * the local engine keeps working and only the hosted helpers throw a clear
 * error (graceful degradation, consistent with the "Local Engine" badge).
 */
export const NEMOTRON_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free";

function resolveApiKey(): string | undefined {
  const key =
    process.env.OPENROUTER_API_KEY ||
    process.env.VIRALCUT_OPENROUTER_API_KEY;
  return key && key.trim() ? key.trim() : undefined;
}

/** Whether an OpenRouter API key is present in the environment. */
export function isOpenRouterConfigured(): boolean {
  return resolveApiKey() !== undefined;
}

let cachedClient: OpenRouter | null = null;

/**
 * Return the shared OpenRouter client, constructing it lazily on first use.
 *
 * @throws Error if neither `OPENROUTER_API_KEY` nor
 *   `VIRALCUT_OPENROUTER_API_KEY` is set. The error is raised only when the
 *   client is actually used, so importing this module never fails.
 */
export function getOpenRouterClient(): OpenRouter {
  const apiKey = resolveApiKey();
  if (!apiKey) {
    throw new Error(
      "OpenRouter API key is not configured. Set OPENROUTER_API_KEY (or " +
      "VIRALCUT_OPENROUTER_API_KEY) in your environment to enable the " +
      "hosted Nemotron engine. The local engine works without it."
    );
  }
  if (!cachedClient) {
    cachedClient = new OpenRouter({ apiKey });
  }
  return cachedClient;
}

/**
 * Backwards-compatible lazy handle. Existing call sites keep working
 * (`openrouter.chat.send(...)`) while the underlying client is only created
 * on first property access — so a missing key degrades gracefully instead of
 * breaking the module import.
 */
export const openrouter: OpenRouter = new Proxy({} as OpenRouter, {
  get(_target, property) {
    const client = getOpenRouterClient();
    // Pass the real client as the receiver so any SDK getters resolve `this`
    // correctly, and bind methods so calls run against the real instance.
    const value = Reflect.get(client as object, property, client);
    return typeof value === "function" ? value.bind(client) : value;
  },
});
