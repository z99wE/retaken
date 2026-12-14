import type { ModelProviderConfig } from "./types.js";

export interface ChatMessage {
  role: "system" | "user" | "assistant";
  content: string;
}

async function postJson(
  url: string,
  payload: unknown,
  headers: Record<string, string>,
  timeoutMs = 90_000,
): Promise<{ status: number; body: Record<string, unknown>; rawText: string }> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "User-Agent": "retaken/1.0",
        ...headers,
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    const rawText = await res.text();
    let body: Record<string, unknown> = {};
    try {
      body = JSON.parse(rawText) as Record<string, unknown>;
    } catch {
      body = {};
    }
    return { status: res.status, body, rawText };
  } finally {
    clearTimeout(timer);
  }
}

export function modelAvailable(provider?: ModelProviderConfig): boolean {
  return Boolean(provider && provider.key);
}

export async function pingModel(provider: ModelProviderConfig, timeoutMs = 20_000): Promise<string> {
  if (!modelAvailable(provider)) {
    throw new Error("no model key configured");
  }
  return completeModel(
    [{ role: "user", content: "Reply with OK" }],
    provider,
    { timeoutMs, jsonMode: false, temperature: 0 },
  );
}

export async function completeModel(
  messages: ChatMessage[],
  provider: ModelProviderConfig,
  opts: { timeoutMs?: number; jsonMode?: boolean; temperature?: number } = {},
): Promise<string> {
  const timeoutMs = opts.timeoutMs ?? 90_000;
  const jsonMode = opts.jsonMode ?? true;
  const temperature = opts.temperature ?? 0.2;

  if (provider.kind === "openai") {
    const payload: Record<string, unknown> = {
      model: provider.model,
      messages,
      temperature,
    };
    if (jsonMode) {
      payload.response_format = { type: "json_object" };
    }
    let res = await postJson(
      `${provider.base}/chat/completions`,
      payload,
      { Authorization: `Bearer ${provider.key}` },
      timeoutMs,
    );
    if (res.status === 400 && payload.response_format) {
      delete payload.response_format;
      res = await postJson(
        `${provider.base}/chat/completions`,
        payload,
        { Authorization: `Bearer ${provider.key}` },
        timeoutMs,
      );
    }
    if (res.status >= 300) {
      throw new Error(`model call failed (${res.status}): ${res.rawText.slice(0, 400)}`);
    }
    const choices = res.body.choices as Array<{ message?: { content?: string } }> | undefined;
    const text = choices?.[0]?.message?.content;
    if (typeof text !== "string") {
      throw new Error("model returned unexpected OpenAI response shape");
    }
    return text;
  }

  if (provider.kind === "anthropic") {
    const system = messages
      .filter((m) => m.role === "system")
      .map((m) => m.content)
      .join("\n");
    const convo = messages
      .filter((m) => m.role !== "system")
      .map((m) => ({ role: m.role, content: m.content }));
    const payload = {
      model: provider.model,
      max_tokens: 1800,
      system,
      temperature,
      messages: convo,
    };
    const res = await postJson(
      `${provider.base}/v1/messages`,
      payload,
      {
        "x-api-key": provider.key,
        "anthropic-version": "2023-06-01",
      },
      timeoutMs,
    );
    if (res.status >= 300) {
      throw new Error(`model call failed (${res.status}): ${res.rawText.slice(0, 400)}`);
    }
    const parts = (res.body.content as Array<{ type?: string; text?: string }>) || [];
    return parts.map((p) => (p.type === "text" || !p.type ? p.text || "" : "")).join("");
  }

  throw new Error("no model provider configured");
}

export function parseJsonBlock<T>(text: string, fallback: T): T {
  let clean = (text || "").trim();
  if (clean.startsWith("```")) {
    clean = clean.replace(/^```[a-zA-Z]*\n?/, "").replace(/```$/, "").trim();
  }
  try {
    return JSON.parse(clean) as T;
  } catch {
    // fall through
  }
  const match = clean.match(/\{[\s\S]*\}/);
  if (match) {
    try {
      return JSON.parse(match[0]) as T;
    } catch {
      // fall through
    }
  }
  return fallback;
}
