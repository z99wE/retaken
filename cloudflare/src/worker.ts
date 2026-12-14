import indexHtml from "./generated/index.html";
export { RetakenSessionDO } from "./durable.js";
import type { Env } from "./types.js";

const UI_ROUTES = new Set([
  "/",
  "/index.html",
  "/how-it-works",
  "/buyers",
  "/deal",
  "/brief",
  "/room",
  "/focus",
  "/report-view",
]);

function parseCookies(header: string | null): Record<string, string> {
  const out: Record<string, string> = {};
  if (!header) return out;
  for (const part of header.split(";")) {
    const eq = part.indexOf("=");
    if (eq <= 0) continue;
    const k = part.slice(0, eq).trim();
    const v = part.slice(eq + 1).trim();
    if (k) out[k] = v;
  }
  return out;
}

function resolveSessionId(request: Request): { sid: string; isNew: boolean } {
  const hdr = (request.headers.get("X-Retaken-Session") || "").trim();
  if (/^[a-zA-Z0-9_-]{8,64}$/.test(hdr)) {
    return { sid: hdr, isNew: false };
  }
  const cookies = parseCookies(request.headers.get("Cookie"));
  const existing = (cookies.rt_sid || "").trim();
  if (/^[a-zA-Z0-9_-]{8,64}$/.test(existing)) {
    return { sid: existing, isNew: false };
  }
  return { sid: crypto.randomUUID(), isNew: true };
}

function appendSessionCookie(response: Response, sid: string, requestUrl: URL): Response {
  const next = new Response(response.body, response);
  const secure = requestUrl.protocol === "https:" ? "; Secure" : "";
  next.headers.append(
    "Set-Cookie",
    `rt_sid=${sid}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000${secure}`,
  );
  return next;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const path = url.pathname;
    const { sid, isNew } = resolveSessionId(request);

    if (request.method === "GET" && path === "/favicon.ico") {
      return new Response(null, { status: 204 });
    }

    if (request.method === "GET" && UI_ROUTES.has(path)) {
      const res = new Response(indexHtml, {
        status: 200,
        headers: {
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "no-store",
        },
      });
      return isNew ? appendSessionCookie(res, sid, url) : res;
    }

    if (
      path.startsWith("/api/") ||
      path === "/report" ||
      path === "/report/" ||
      path === "/scorecard" ||
      path === "/session.json"
    ) {
      const id = env.RETAKEN_SESSIONS.idFromName(sid);
      const stub = env.RETAKEN_SESSIONS.get(id);
      const res = await stub.fetch(request);
      return isNew ? appendSessionCookie(res, sid, url) : res;
    }

    return new Response(JSON.stringify({ error: "not found" }), {
      status: 404,
      headers: { "Content-Type": "application/json" },
    });
  },
};
