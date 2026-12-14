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
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#fcfbfa"/><circle cx="32" cy="32" r="18" fill="none" stroke="#d95f1a" stroke-width="4"/><path d="M32 18v14l9 9" fill="none" stroke="#000" stroke-width="4" stroke-linecap="round"/><circle cx="32" cy="32" r="3" fill="#d95f1a"/></svg>`;
      return new Response(svg, { status: 200, headers: { "Content-Type": "image/svg+xml; charset=utf-8", "Cache-Control": "public, max-age=86400" } });
    }

    if (request.method === "GET" && path === "/robots.txt") {
      const body = `User-agent: *\nAllow: /\nSitemap: https://retaken.viktosou.workers.dev/sitemap.xml\n`;
      return new Response(body, { status: 200, headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=3600" } });
    }

    if (request.method === "GET" && path === "/sitemap.xml") {
      const urls = ["/", "/how-it-works", "/buyers", "/deal"];
      const body = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls.map(u=>`  <url><loc>https://retaken.viktosou.workers.dev${u}</loc><changefreq>weekly</changefreq><priority>${u==="/"?"1.0":"0.8"}</priority></url>`).join("\n")}\n</urlset>\n`;
      return new Response(body, { status: 200, headers: { "Content-Type": "application/xml; charset=utf-8", "Cache-Control": "public, max-age=3600" } });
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
