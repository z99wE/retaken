import { runBuyerTurn } from "./buyer.js";
import { ArchilBox, HttpVmBox, LocalDoBox, createBoxInstance, type BoxContract } from "./box.js";
import { offerFromJson, offerFromText, textFromBytes } from "./ingest.js";
import { pingModel } from "./llm.js";
import { buildPersonas, personaBySlug } from "./personas.js";
import { generateBrief } from "./prep.js";
import { renderReportHtml, renderScorecardMd, reportSummary } from "./report.js";
import buyerPy from "./generated/buyer.py";
import prepPy from "./generated/prep.py";
import {
  BOX_ROOT,
  MAX_CHARS,
  MAX_UPLOAD_BYTES,
  VALID_VM_PROVIDERS,
  extractByok,
  resolveArchilConfig,
  resolveDockerConfig,
  resolveHttpVmConfig,
  resolveModelProvider,
  resolveVmProvider,
  type BoxInfo,
  type Brief,
  type ByokOverrides,
  type Env,
  type Offer,
  type Persona,
  type ReportData,
  type SessionState,
  type TranscriptEntry,
  type TurnResult,
  type Verdict,
  type VmProviderKind,
} from "./types.js";

function nowIso(): string {
  return new Date().toISOString().slice(0, 19);
}

function formatStamp(): string {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getUTCFullYear()}${p(d.getUTCMonth() + 1)}${p(d.getUTCDate())}-${p(d.getUTCHours())}${p(d.getUTCMinutes())}${p(d.getUTCSeconds())}`;
}

function slugify(text: string, fallback = "retaken"): string {
  let clean = (text || "").toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "");
  clean = clean.replace(/-+/g, "-");
  return clean.slice(0, 63).replace(/^-+|-+$/g, "") || fallback;
}

class BadRequestError extends Error {
  status = 400;
}

export class RetakenSessionDO implements DurableObject {
  private state: DurableObjectState;
  private env: Env;
  private busy = false;

  constructor(state: DurableObjectState, env: Env) {
    this.state = state;
    this.env = env;
    this.state.blockConcurrencyWhile(async () => {
      this.state.storage.sql.exec(`
        CREATE TABLE IF NOT EXISTS kv (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS local_files (
          branch TEXT NOT NULL,
          path TEXT NOT NULL,
          content TEXT NOT NULL,
          PRIMARY KEY (branch, path)
        );
        CREATE TABLE IF NOT EXISTS local_snapshots (
          branch TEXT NOT NULL,
          label TEXT NOT NULL,
          path TEXT NOT NULL,
          content TEXT NOT NULL,
          PRIMARY KEY (branch, label, path)
        );
        CREATE TABLE IF NOT EXISTS local_power (
          branch TEXT PRIMARY KEY,
          status TEXT NOT NULL
        );
      `);
    });
  }

  private get sql(): SqlStorage {
    return this.state.storage.sql;
  }

  private kvGet<T>(key: string, fallback: T): T {
    const rows = this.sql.exec<{ value: string }>("SELECT value FROM kv WHERE key = ?", key).toArray();
    if (!rows.length) return fallback;
    try {
      return JSON.parse(rows[0].value) as T;
    } catch {
      return fallback;
    }
  }

  private kvSet(key: string, value: unknown): void {
    this.sql.exec(
      "INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)",
      key,
      typeof value === "string" ? value : JSON.stringify(value),
    );
  }

  private kvGetRaw(key: string): string | null {
    const rows = this.sql.exec<{ value: string }>("SELECT value FROM kv WHERE key = ?", key).toArray();
    return rows.length ? rows[0].value : null;
  }

  private kvSetRaw(key: string, raw: string): void {
    this.sql.exec("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", key, raw);
  }

  private kvDel(key: string): void {
    this.sql.exec("DELETE FROM kv WHERE key = ?", key);
  }

  private loadSession(): SessionState | null {
    const st = this.kvGet<SessionState | null>("session_state", null);
    return st && st.session ? st : null;
  }

  private saveSession(st: SessionState): void {
    this.kvSet("session_state", st);
  }

  private getOffer(): Offer | null {
    return this.kvGet<Offer | null>("offer", null);
  }

  private getPersonas(): Persona[] {
    return buildPersonas(this.getOffer() || {});
  }

  private getDocs(): { cv_text: string; pitch_text: string } {
    return this.kvGet("docs", { cv_text: "", pitch_text: "" });
  }

  private saveDocs(cvText: string, pitchText: string): void {
    this.kvSet("docs", {
      cv_text: (cvText || "").slice(0, MAX_CHARS),
      pitch_text: (pitchText || "").slice(0, MAX_CHARS),
    });
  }

  private getOpening(sessionId: string, slug: string): Record<string, unknown> | null {
    const doc = this.kvGet<Record<string, unknown> | null>("opening", null);
    if (!doc) return null;
    if ("turn" in doc && doc.session === sessionId && doc.persona === slug) {
      return doc.turn as Record<string, unknown>;
    }
    return null;
  }

  private saveOpening(sessionId: string, slug: string, turn: Record<string, unknown>): void {
    this.kvSet("opening", { session: sessionId, persona: slug, turn });
  }

  private getBrief(sessionId: string): Brief | null {
    const doc = this.kvGet<{ session?: string; brief?: Brief } | null>("brief", null);
    return doc && doc.session === sessionId ? doc.brief || null : null;
  }

  private saveBrief(sessionId: string, brief: Brief): void {
    this.kvSet("brief", { session: sessionId, brief });
  }

  private getFocus(sessionId: string): { cards: unknown[]; answer: string } | null {
    const doc = this.kvGet<{ session?: string; cards?: unknown[]; answer?: string } | null>("focus", null);
    return doc && doc.session === sessionId ? { cards: doc.cards || [], answer: doc.answer || "" } : null;
  }

  private getRoomCache(sessionId: string, branch: string): Record<string, Uint8Array> | null {
    const doc = this.kvGet<{ session?: string; branches?: Record<string, Record<string, string>> } | null>(
      "room_cache",
      null,
    );
    if (!doc || doc.session !== sessionId) return null;
    const raw = doc.branches?.[branch];
    if (!raw || typeof raw !== "object") return null;
    const enc = new TextEncoder();
    const out: Record<string, Uint8Array> = {};
    for (const [k, v] of Object.entries(raw)) {
      if (typeof v === "string") out[k] = enc.encode(v);
    }
    return out;
  }

  private saveRoomCache(sessionId: string, branch: string, files: Record<string, Uint8Array>): void {
    const dec = new TextDecoder();
    let doc = this.kvGet<{ session?: string; branches?: Record<string, Record<string, string>> }>("room_cache", {
      session: sessionId,
      branches: {},
    });
    if (doc.session !== sessionId) {
      doc = { session: sessionId, branches: {} };
    }
    const serialized: Record<string, string> = {};
    for (const [k, v] of Object.entries(files)) {
      serialized[k] = dec.decode(v);
    }
    doc.branches = doc.branches || {};
    doc.branches[branch] = serialized;
    this.kvSet("room_cache", doc);
  }

  private setVmStatusCache(st: SessionState, branch: string, vmStatus: string): void {
    st.vm_statuses = st.vm_statuses || {};
    if (st.vm_statuses[branch] !== vmStatus) {
      st.vm_statuses[branch] = vmStatus;
      this.saveSession(st);
    }
  }

  private boxForSession(st: SessionState, name: string | null, byok: ByokOverrides): BoxContract {
    const target = name || st.active;
    const kind = st.kind || "local";
    if (kind === "local") return new LocalDoBox(target, this.sql);
    const info = st.boxes[target];
    if (!info) throw new BadRequestError(`unknown branch: ${target}`);
    return createBoxInstance(kind, info.id, target, byok, this.env, this.sql);
  }

  private async newBox(
    st: SessionState,
    rawName: string,
    byok: ByokOverrides,
    opts: { parent?: string | null; persona?: string | null; checkpoint?: string; image?: string } = {},
  ): Promise<BoxContract> {
    const name = slugify(rawName);
    const kind = st.kind;
    let box: BoxContract;
    if (kind === "local") {
      if (opts.parent) {
        box = await new LocalDoBox(opts.parent, this.sql).fork(name, opts.checkpoint);
      } else {
        box = new LocalDoBox(name, this.sql);
      }
    } else if (opts.parent) {
      box = await this.boxForSession(st, opts.parent, byok).fork(name, opts.checkpoint);
    } else if (kind === "http") {
      box = await HttpVmBox.create(name, resolveHttpVmConfig(byok, this.env), opts.image);
    } else if (kind === "docker") {
      throw new BadRequestError(
        "Running on your own computer isn't available here. Choose 'On this device' or connect your own practice space in Connection settings.",
      );
    } else {
      box = await ArchilBox.create(name, resolveArchilConfig(byok, this.env), opts.image);
    }
    st.boxes[name] = {
      id: box.id,
      parent: opts.parent ?? null,
      persona: opts.persona ?? null,
      created: nowIso(),
      label: name,
    };
    return box;
  }

  private async parkBranch(st: SessionState, name: string, byok: ByokOverrides): Promise<void> {
    if (st.kind === "local" || !st.boxes[name]) return;
    try {
      await this.boxForSession(st, name, byok).pause();
    } catch {
      // ignore pause failures on background branch parking
    }
  }

  private async teardown(st: SessionState | null, byok: ByokOverrides): Promise<void> {
    if (st && st.boxes && Object.keys(st.boxes).length) {
      const names = Object.keys(st.boxes).sort((a, b) => b.length - a.length);
      for (const name of names) {
        try {
          await this.boxForSession(st, name, byok).delete();
        } catch {
          // ignore cleanup failures
        }
      }
    }
    this.sql.exec("DELETE FROM local_files");
    this.sql.exec("DELETE FROM local_snapshots");
    this.sql.exec("DELETE FROM local_power");
    for (const k of [
      "session_state",
      "opening",
      "focus",
      "brief",
      "docs",
      "offer",
      "room_cache",
      "export_session_id",
      "export_report",
      "export_scorecard",
      "export_session_json",
    ]) {
      this.kvDel(k);
    }
  }

  private async statusPayload(byok: ByokOverrides): Promise<Record<string, unknown>> {
    const st = this.loadSession();
    const provider = resolveModelProvider(byok, this.env);
    const vmCfg = resolveVmProvider(byok, this.env);
    const active = st?.active || null;
    const boxes = st?.boxes || {};
    const activeInfo: Partial<BoxInfo> = active ? boxes[active] || {} : {};
    const marks = active && st?.checkpoints ? st.checkpoints[active] || [] : [];
    const sessionId = st?.session || null;
    const exportedId = this.kvGetRaw("export_session_id");
    const reportReady = Boolean(sessionId && exportedId === sessionId);
    const backend = st?.kind || vmCfg.kind;
    let vmStatus = "idle";
    if (sessionId && active) {
      vmStatus = st?.vm_statuses?.[active] || (backend === "local" ? "local" : "running");
      if (backend === "local" && (vmStatus === "running" || vmStatus === "local")) {
        try {
          vmStatus = await new LocalDoBox(active, this.sql).status();
        } catch {
          // keep cached
        }
      }
    }
    const activePersonaSlug = activeInfo.persona || "number";
    const buyerName = sessionId ? personaBySlug(this.getPersonas(), activePersonaSlug).name : null;

    return {
      session: sessionId,
      started: Boolean(sessionId),
      backend,
      default_backend: vmCfg.kind,
      vm_provider: vmCfg.kind,
      vm_source: vmCfg.source,
      vm_status: vmStatus,
      runtime: "cloudflare",
      region: vmCfg.archil.region,
      archil: Boolean(vmCfg.archil.key),
      archil_source: vmCfg.archil.source,
      archil_image: vmCfg.archil.image,
      archil_base: vmCfg.archil.base,
      docker_host: vmCfg.docker.host,
      docker_image: vmCfg.docker.image,
      http_vm: Boolean(vmCfg.http.url),
      http_vm_url: vmCfg.http.url,
      http_vm_image: vmCfg.http.image,
      http_vm_source: vmCfg.http.source,
      model: provider.key ? provider.model : "offline",
      model_kind: provider.kind,
      model_base: provider.base,
      model_source: provider.source,
      model_ready: Boolean(provider.key),
      branches: Object.keys(boxes).length,
      active,
      persona: activeInfo.persona || null,
      buyer: buyerName,
      checkpoints: marks.length,
      can_rewind: marks.length > 0,
      report_ready: reportReady,
      offer: this.getOffer(),
      budget: 5,
    };
  }

  private turnView(result: Partial<TurnResult>): Record<string, unknown> {
    return {
      reply: result.reply || "",
      buyer: result.buyer_name || "Evaluator",
      persona: result.persona || "",
      bought: Number(result.bought ?? 0),
      stance: result.stance || "cold",
      objection: result.objection || "",
      note: result.note || "",
      offline: Boolean(result.offline),
    };
  }

  private async runPrep(st: SessionState, box: BoxContract, byok: ByokOverrides): Promise<Brief> {
    const provider = resolveModelProvider(byok, this.env);
    if (box instanceof LocalDoBox) {
      const files = box.getAllText();
      const offer = JSON.parse(files["offer.json"] || "{}") as Partial<Offer>;
      const cvText = (files["docs/cv.txt"] || "").trim();
      const pitchText = (files["docs/pitch.txt"] || "").trim();
      const brief = await generateBrief(offer, cvText, pitchText, provider);
      await box.put({ "state/brief.json": JSON.stringify(brief, null, 2) });
      return brief;
    }
    const res = await box.run(
      ["python3", `${BOX_ROOT}/app/prep.py`, "--root", BOX_ROOT],
      {
        ST_PROVIDER: provider.kind,
        ST_PROVIDER_KEY: provider.key,
        ST_PROVIDER_BASE: provider.base,
        ST_PROVIDER_MODEL: provider.model,
      },
      180,
    );
    if (res.exit !== 0) {
      throw new Error(`Couldn't prepare your brief:\n${res.stdout}\n${res.stderr}`);
    }
    const lastLine = res.stdout.trim().split(/\r?\n/).pop() || "";
    return JSON.parse(lastLine) as Brief;
  }

  private async runBuyer(
    st: SessionState,
    box: BoxContract,
    byok: ByokOverrides,
    opts: { answer?: string; intro?: boolean; persona?: string } = {},
  ): Promise<TurnResult> {
    const provider = resolveModelProvider(byok, this.env);
    if (box instanceof LocalDoBox) {
      const files = box.getAllText();
      const offer = JSON.parse(files["offer.json"] || "{}") as Partial<Offer>;
      const slug = opts.persona || (files["state/persona"] || "number").trim() || "number";
      const persona = JSON.parse(files[`personas/${slug}.json`] || "{}") as Persona;
      const transcript = JSON.parse(files["state/transcript.json"] || "[]") as TranscriptEntry[];
      const verdict = JSON.parse(files["state/verdict.json"] || '{"bought":20,"stance":"cold"}') as Verdict;
      const cvText = (files["docs/cv.txt"] || "").trim();
      const pitchText = (files["docs/pitch.txt"] || "").trim();
      const pendingDoc = JSON.parse(files["state/pending_question.json"] || "{}") as { question?: string };
      const memoryMd = files["state/memory.md"] || "";

      const out = await runBuyerTurn({
        offer,
        persona,
        personaSlug: slug,
        transcript,
        verdict,
        memoryMd,
        cvText,
        pitchText,
        pendingQuestion: pendingDoc.question || "",
        answer: opts.answer || "",
        intro: Boolean(opts.intro),
        provider,
      });

      const writes: Record<string, string> = {
        "state/verdict.json": JSON.stringify(out.verdict, null, 2),
      };
      if (!opts.intro) {
        writes["state/transcript.json"] = JSON.stringify(out.transcript, null, 2);
      }
      if (out.memoryAppend) {
        writes["state/memory.md"] = `${memoryMd}${out.memoryAppend}`;
      }
      await box.put(writes);
      if (out.clearPending) {
        box.deleteFile("state/pending_question.json");
      }
      return out.result;
    }

    const argv = ["python3", `${BOX_ROOT}/app/buyer.py`, "--root", BOX_ROOT];
    if (opts.intro) argv.push("--intro");
    else argv.push("--answer", opts.answer || "");
    if (opts.persona) argv.push("--persona", opts.persona);

    const res = await box.run(
      argv,
      {
        ST_PROVIDER: provider.kind,
        ST_PROVIDER_KEY: provider.key,
        ST_PROVIDER_BASE: provider.base,
        ST_PROVIDER_MODEL: provider.model,
      },
      180,
    );
    if (res.exit !== 0) {
      throw new Error(`Couldn't get a response:\n${res.stdout}\n${res.stderr}`);
    }
    const lastLine = res.stdout.trim().split(/\r?\n/).pop() || "";
    return JSON.parse(lastLine) as TurnResult;
  }

  private async checkpoint(st: SessionState, byok: ByokOverrides): Promise<string> {
    const box = this.boxForSession(st, st.active, byok);
    const token = await box.pause();
    await box.resume();
    st.checkpoints = st.checkpoints || {};
    const marks = (st.checkpoints[st.active] || []).concat(token).slice(-2);
    st.checkpoints[st.active] = marks;
    this.saveSession(st);
    return token;
  }

  private async collectSessionData(st: SessionState, byok: ByokOverrides): Promise<ReportData> {
    const dec = new TextDecoder();
    const data: ReportData = {
      session: st.session,
      kind: st.kind,
      boxes: {},
      offer: null,
    };
    for (const [name, info] of Object.entries(st.boxes)) {
      try {
        const files = await this.boxForSession(st, name, byok).get(["offer.json", "state", "personas"]);
        const entry = { info, state: {} as Record<string, unknown>, personas: {} as Record<string, Persona> };
        for (const [path, blob] of Object.entries(files)) {
          const text = dec.decode(blob);
          if (path === "offer.json") {
            data.offer = JSON.parse(text) as Offer;
          } else if (path.startsWith("state/")) {
            const key = path.slice("state/".length);
            if (key.endsWith(".json")) {
              try {
                entry.state[key.slice(0, -5)] = JSON.parse(text);
              } catch {
                entry.state[key.slice(0, -5)] = text;
              }
            } else {
              entry.state[key] = text;
            }
          } else if (path.startsWith("personas/")) {
            const slug = path.slice("personas/".length, -5);
            entry.personas[slug] = JSON.parse(text) as Persona;
          }
        }
        data.boxes[name] = entry;
        await this.parkBranch(st, name, byok);
      } catch (exc) {
        data.boxes[name] = { error: String(exc), info };
      }
    }
    if (!data.offer) data.offer = this.getOffer();
    return data;
  }

  private async buildRoomPayload(byok: ByokOverrides): Promise<Record<string, unknown> | null> {
    const st = this.loadSession();
    if (!st) return null;
    const dec = new TextDecoder();
    const box = this.boxForSession(st, st.active, byok);
    const kind = st.kind || "local";
    const sid = st.session;

    let vmStatus: string;
    try {
      vmStatus = await box.status();
    } catch (exc) {
      throw new BadRequestError(`Saved session (${st.active}) VM is unavailable: ${String(exc)}`);
    }
    this.setVmStatusCache(st, st.active, vmStatus);

    let files: Record<string, Uint8Array> | null = null;
    if ((vmStatus === "paused" || vmStatus === "stopped") && kind !== "local") {
      files = this.getRoomCache(sid, st.active);
      if (!files && vmStatus === "stopped") {
        throw new BadRequestError(`Saved session (${st.active}) VM is stopped — click Wake VM or start a new session.`);
      }
    }
    if (!files) {
      files = await box.get([
        "state/transcript.json",
        "state/verdict.json",
        "state/persona",
        "state/memory.md",
        "state/brief.json",
        "state/pending_question.json",
      ]);
      this.saveRoomCache(sid, st.active, files);
    }

    const transcript = JSON.parse(dec.decode(files["state/transcript.json"] || new TextEncoder().encode("[]"))) as TranscriptEntry[];
    const verdict = JSON.parse(dec.decode(files["state/verdict.json"] || new TextEncoder().encode("{}"))) as Record<string, unknown>;
    const slug = dec.decode(files["state/persona"] || new Uint8Array()).trim() || "number";
    const persona = personaBySlug(this.getPersonas(), slug);
    const memory = dec.decode(files["state/memory.md"] || new Uint8Array());
    let brief: Partial<Brief> = {};
    try {
      brief = JSON.parse(dec.decode(files["state/brief.json"] || new TextEncoder().encode("{}"))) as Partial<Brief>;
    } catch {
      brief = {};
    }
    if (!(brief.questions || []).length) {
      brief = this.getBrief(sid) || {};
    }
    let pendingQuestion: { question?: string; asked_by?: string } = {};
    try {
      pendingQuestion = JSON.parse(dec.decode(files["state/pending_question.json"] || new TextEncoder().encode("{}")));
    } catch {
      pendingQuestion = {};
    }
    const marks = st.checkpoints?.[st.active] || [];
    const opening = this.getOpening(sid, slug) || {
      reply: persona.opening || "",
      buyer: persona.name || "Evaluator",
      persona: slug,
      bought: 15,
      stance: "cold",
      objection: persona.default_objection || "",
      note: "",
      offline: false,
    };

    const branches = Object.entries(st.boxes)
      .filter(([bName]) => !/-f(target|number|skeptic|champion)$/.test(bName))
      .map(([bName, info]) => ({
        name: bName,
        parent: info.parent,
        persona: info.persona || "number",
        created: info.created || "",
        active: bName === st.active,
        checkpoints: (st.checkpoints?.[bName] || []).length,
      }))
      .sort((a, b) => (a.created < b.created ? -1 : a.created > b.created ? 1 : a.name.localeCompare(b.name)));

    return {
      branch: st.active,
      vm_provider: kind,
      vm_status: vmStatus,
      persona,
      personas: this.getPersonas().map((p) => ({ slug: p.slug, name: p.name, role: p.role })),
      opening,
      pending_question: pendingQuestion.question ? pendingQuestion : null,
      brief: (brief.questions || []).length || (brief.gaps || []).length ? brief : null,
      docs: this.getDocs(),
      turns: transcript,
      verdict,
      memory,
      can_rewind: marks.length > 0,
      checkpoints: marks.length,
      branches,
      focus: this.getFocus(sid),
    };
  }

  private guard(): void {
    if (this.busy) {
      throw Object.assign(new Error("the evaluator is still answering your previous turn"), { status: 409 });
    }
    this.busy = true;
  }

  private jsonResponse(payload: unknown, status = 200): Response {
    return new Response(JSON.stringify(payload), {
      status,
      headers: {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
      },
    });
  }

  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const path = url.pathname;
    const byok = extractByok(request.headers);

    try {
      if (request.method === "GET") {
        if (path === "/api/status") {
          return this.jsonResponse(await this.statusPayload(byok));
        }
        if (path === "/api/room") {
          const room = await this.buildRoomPayload(byok);
          return this.jsonResponse({ room, status: await this.statusPayload(byok) });
        }
        if (path === "/api/focus") {
          const status = await this.statusPayload(byok);
          const sid = status.session as string | null;
          return this.jsonResponse({ focus: sid ? this.getFocus(sid) : null, status });
        }
        if (path === "/api/sandboxes") {
          const st = this.loadSession();
          const vmCfg = resolveVmProvider(byok, this.env);
          const useKind = (url.searchParams.get("kind") || st?.kind || vmCfg.kind).toLowerCase();
          if (useKind === "local") {
            const boxes = await Promise.all(
              Object.keys(st?.boxes || {}).map(async (name) => ({
                name,
                status: await new LocalDoBox(name, this.sql).status(),
              })),
            );
            return this.jsonResponse({ kind: "local", archil: false, sandboxes: boxes });
          }
          if (useKind === "docker") {
            return this.jsonResponse({ kind: "docker", archil: false, sandboxes: [] });
          }
          if (useKind === "archil" && !vmCfg.archil.key) {
            return this.jsonResponse({ kind: "archil", archil: false, sandboxes: [] });
          }
          if (useKind === "http" && !vmCfg.http.url) {
            return this.jsonResponse({ kind: "http", archil: false, sandboxes: [] });
          }
          const list =
            useKind === "http"
              ? await HttpVmBox.listSandboxes(vmCfg.http)
              : await ArchilBox.listSandboxes(vmCfg.archil);
          return this.jsonResponse({ kind: useKind, archil: useKind === "archil", sandboxes: list });
        }
        if (path === "/report" || path === "/report/") {
          const body = this.kvGetRaw("export_report");
          if (!body) return this.jsonResponse({ error: "export the report first" }, 404);
          return new Response(body, { headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } });
        }
        if (path === "/scorecard") {
          const body = this.kvGetRaw("export_scorecard");
          if (!body) return this.jsonResponse({ error: "export the report first" }, 404);
          return new Response(body, { headers: { "Content-Type": "text/markdown; charset=utf-8", "Cache-Control": "no-store" } });
        }
        if (path === "/session.json") {
          const body = this.kvGetRaw("export_session_json");
          if (!body) return this.jsonResponse({ error: "export the report first" }, 404);
          return new Response(body, { headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
        }
        return this.jsonResponse({ error: "not found" }, 404);
      }

      if (request.method === "POST") {
        if (path === "/api/upload") {
          const cl = Number(request.headers.get("Content-Length") || 0);
          if (cl > MAX_UPLOAD_BYTES) throw new BadRequestError("file is too large (15 MB max)");
          const rawBytes = new Uint8Array(await request.arrayBuffer());
          if (rawBytes.length > MAX_UPLOAD_BYTES) throw new BadRequestError("file is too large (15 MB max)");
          const rawName = request.headers.get("X-Filename") || "deck";
          const name = decodeURIComponent(rawName);
          const got = textFromBytes(name, rawBytes);
          return this.jsonResponse({ name, kind: got.kind, chars: got.chars, text: got.text });
        }

        const rawText = await request.text();
        let payload: Record<string, unknown> = {};
        if (rawText) {
          try {
            payload = JSON.parse(rawText) as Record<string, unknown>;
          } catch {
            payload = {};
          }
        }

        if (path === "/api/byok/check") {
          const vmCfg = resolveVmProvider(byok, this.env);
          const modelCfg = resolveModelProvider(byok, this.env);
          const archilRes: Record<string, unknown> = {
            configured: Boolean(vmCfg.archil.key),
            source: vmCfg.archil.source,
            region: vmCfg.archil.region,
            ok: false,
            sandboxes: null,
            error: "",
          };
          if (vmCfg.archil.key) {
            try {
              const sbs = await ArchilBox.listSandboxes(vmCfg.archil, 10);
              archilRes.ok = true;
              archilRes.sandboxes = sbs.length;
            } catch (e) {
              archilRes.error = String(e).slice(0, 220);
            }
          }
          const dockerRes = {
            configured: false,
            host: vmCfg.docker.host,
            image: vmCfg.docker.image,
            ok: false,
            version: "",
            containers: 0,
            error: "Running on your own computer isn't available here. Use a hosted space, your own connection, or On this device.",
          };
          const httpRes: Record<string, unknown> = {
            configured: Boolean(vmCfg.http.url),
            url: vmCfg.http.url,
            image: vmCfg.http.image,
            ok: false,
            sandboxes: 0,
            error: "",
          };
          if (vmCfg.http.url) {
            try {
              const sbs = await HttpVmBox.listSandboxes(vmCfg.http, 20);
              httpRes.ok = true;
              httpRes.sandboxes = sbs.length;
            } catch (e) {
              httpRes.error = String(e).slice(0, 220);
            }
          }
          const modelRes: Record<string, unknown> = {
            configured: Boolean(modelCfg.key),
            source: modelCfg.source,
            kind: modelCfg.kind,
            model: modelCfg.model,
            base: modelCfg.base,
            ok: false,
            error: "",
          };
          if (modelCfg.key) {
            try {
              await pingModel(modelCfg, 20_000);
              modelRes.ok = true;
            } catch (e) {
              modelRes.error = String(e).slice(0, 220);
            }
          }
          return this.jsonResponse({
            vm_provider: vmCfg.kind,
            archil: archilRes,
            docker: dockerRes,
            http_vm: httpRes,
            model: modelRes,
            status: await this.statusPayload(byok),
          });
        }

        if (path === "/api/parse") {
          const text = String(payload.text || "");
          return this.jsonResponse(await offerFromText(text, resolveModelProvider(byok, this.env)));
        }

        if (path === "/api/start") {
          const offer = offerFromJson(payload);
          if (!(offer.company || offer.product)) {
            throw new BadRequestError("enter a company or product name first");
          }
          const cvText = String(payload.cv_text || "").trim().slice(0, MAX_CHARS);
          const pitchText = String(payload.pitch_text || "").trim().slice(0, MAX_CHARS);
          if (!offer.what) {
            if (pitchText) offer.what = pitchText.split(/\s+/).join(" ").slice(0, 220);
            else if (cvText) offer.what = `${offer.company} interview / candidacy evaluation`;
            else offer.what = `pitch evaluation for ${offer.company}`;
          }
          const vmCfg = resolveVmProvider(byok, this.env);
          const reqKindRaw = String(payload.backend || "").trim().toLowerCase();
          let useKind: VmProviderKind = vmCfg.kind;
          if ((VALID_VM_PROVIDERS as readonly string[]).includes(reqKindRaw)) {
            const rk = reqKindRaw as VmProviderKind;
            if (rk === "archil" && !vmCfg.archil.key) {
              throw new BadRequestError("The hosted practice space isn't connected yet. Add it in Connection settings, or choose On this device.");
            }
            if (rk === "http" && !vmCfg.http.url) {
              throw new BadRequestError("Add your own connection address in Connection settings, or choose On this device.");
            }
            if (rk === "docker") {
              throw new BadRequestError("Running on your own computer isn't available here. Choose On this device or your own connection.");
            }
            useKind = rk;
          }

          this.guard();
          try {
            const old = this.loadSession();
            if (old && old.boxes && Object.keys(old.boxes).length) {
              await this.teardown(old, byok);
            }
            this.kvSet("offer", offer);
            this.saveDocs(cvText, pitchText);

            const personasList = buildPersonas(offer);
            const validSlugs = new Set(personasList.map((p) => p.slug));
            const reqSlug = String(payload.persona || "").trim();
            const initialSlug = validSlugs.has(reqSlug) ? reqSlug : personasList[0].slug;

            const sid = `rt-${formatStamp()}`;
            const baseName = `${sid}-base`;
            const st: SessionState = {
              session: sid,
              kind: useKind,
              active: baseName,
              boxes: {},
              checkpoints: {},
              created: nowIso(),
              offer: "offer.json",
            };

            const box = await this.newBox(st, baseName, byok, { parent: null, persona: initialSlug });
            try {
              const files: Record<string, string> = {
                "offer.json": JSON.stringify(offer, null, 2),
                "app/buyer.py": buyerPy,
                "app/prep.py": prepPy,
                "state/transcript.json": "[]",
                "state/memory.md": "",
                "state/brief.json": "{}",
                "state/verdict.json": JSON.stringify({ bought: 15, stance: "cold", turns: 0 }, null, 2),
                "state/persona": initialSlug,
              };
              if (cvText) files["docs/cv.txt"] = cvText;
              if (pitchText) files["docs/pitch.txt"] = pitchText;
              for (const p of personasList) {
                files[`personas/${p.slug}.json`] = JSON.stringify(p, null, 2);
              }
              await box.put(files);
            } catch (err) {
              await box.delete().catch(() => {});
              throw err;
            }
            st.boxes[baseName].persona = initialSlug;
            this.saveSession(st);

            const brief = await this.runPrep(st, box, byok);
            const openingRaw = await this.runBuyer(st, box, byok, { intro: true });
            const turn = this.turnView(openingRaw);
            this.saveOpening(sid, String(turn.persona), turn);
            this.saveBrief(sid, brief);
            this.setVmStatusCache(st, st.active, "running");

            return this.jsonResponse({
              brief,
              opening: turn,
              status: await this.statusPayload(byok),
              room: await this.buildRoomPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/prepare") {
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one from the setup page first");
            const currentOffer = this.getOffer() || ({} as Offer);
            const merged: Record<string, unknown> = { ...currentOffer };
            for (const k of ["mode", "company", "target_person", "product", "what", "price", "buyer", "claims", "ask"]) {
              if (k in payload) merged[k] = payload[k];
            }
            const offer = offerFromJson(merged);
            const prevDocs = this.getDocs();
            const cvText = String("cv_text" in payload ? payload.cv_text : prevDocs.cv_text).trim().slice(0, MAX_CHARS);
            const pitchText = String("pitch_text" in payload ? payload.pitch_text : prevDocs.pitch_text).trim().slice(0, MAX_CHARS);
            this.kvSet("offer", offer);
            this.saveDocs(cvText, pitchText);

            const box = this.boxForSession(st, st.active, byok);
            const files: Record<string, string> = {
              "offer.json": JSON.stringify(offer, null, 2),
              "docs/cv.txt": cvText,
              "docs/pitch.txt": pitchText,
            };
            for (const p of buildPersonas(offer)) {
              files[`personas/${p.slug}.json`] = JSON.stringify(p, null, 2);
            }
            await box.put(files);
            const brief = await this.runPrep(st, box, byok);
            this.saveBrief(st.session, brief);
            this.setVmStatusCache(st, st.active, "running");
            return this.jsonResponse({
              brief,
              status: await this.statusPayload(byok),
              room: await this.buildRoomPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/challenge") {
          const question = String(payload.question || "").trim();
          if (!question) throw new BadRequestError("pick a question first");
          const askedBy = String(payload.asked_by || "").trim();
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one first");
            await this.boxForSession(st, st.active, byok).put({
              "state/pending_question.json": JSON.stringify({ question, asked_by: askedBy }),
            });
            this.setVmStatusCache(st, st.active, "running");
            return this.jsonResponse({
              status: await this.statusPayload(byok),
              room: await this.buildRoomPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/sandbox/power") {
          const action = String(payload.action || "").trim().toLowerCase();
          if (!["pause", "resume", "stop"].includes(action)) {
            throw new BadRequestError(`unknown power action ${JSON.stringify(action)}; expected pause, resume, or stop`);
          }
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one first");
            const box = this.boxForSession(st, st.active, byok);
            const kind = st.kind || "local";
            if (action === "pause") {
              const token = await box.pause();
              if (token) {
                st.checkpoints = st.checkpoints || {};
                const marks = st.checkpoints[st.active] || [];
                if (!marks.length || marks[marks.length - 1] !== token) {
                  marks.push(token);
                  st.checkpoints[st.active] = marks.slice(-2);
                  this.saveSession(st);
                }
              }
              this.setVmStatusCache(st, st.active, "paused");
              return this.jsonResponse({
                action: "pause",
                vm_status: "paused",
                vm_provider: kind,
                status: await this.statusPayload(byok),
              });
            }
            if (action === "resume") {
              await box.resume();
              const vmStatus = await box.status();
              this.setVmStatusCache(st, st.active, vmStatus);
              return this.jsonResponse({
                action: "resume",
                vm_status: vmStatus,
                vm_provider: kind,
                status: await this.statusPayload(byok),
                room: await this.buildRoomPayload(byok),
              });
            }
            await box.stop();
            this.setVmStatusCache(st, st.active, "stopped");
            return this.jsonResponse({
              action: "stop",
              vm_status: "stopped",
              vm_provider: kind,
              status: await this.statusPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/sandboxes/prune") {
          const st = this.loadSession();
          const vmCfg = resolveVmProvider(byok, this.env);
          const includeActive = Boolean(payload.include_active);
          let useKind = String(payload.kind || "").toLowerCase();
          if (!useKind) {
            useKind = vmCfg.archil.key && (!st?.kind || st.kind === "archil") ? "archil" : st?.kind || vmCfg.kind;
          }
          if (useKind === "local" || useKind === "docker") {
            return this.jsonResponse({ kind: useKind, deleted: 0, sandboxes: [] });
          }
          if (useKind === "archil" && !vmCfg.archil.key) {
            return this.jsonResponse({ kind: "archil", deleted: 0, sandboxes: [] });
          }
          if (useKind === "http" && !vmCfg.http.url) {
            return this.jsonResponse({ kind: "http", deleted: 0, sandboxes: [] });
          }
          const keepIds = new Set<string>();
          const keepNames = new Set<string>();
          if (!includeActive && st?.boxes) {
            for (const [name, info] of Object.entries(st.boxes)) {
              keepNames.add(name);
              if (info.id) keepIds.add(info.id);
            }
          }
          let deleted = 0;
          const currentList =
            useKind === "http" ? await HttpVmBox.listSandboxes(vmCfg.http) : await ArchilBox.listSandboxes(vmCfg.archil);
          for (const sb of currentList) {
            const sid = String(sb.sandbox_id || sb.id || sb.name || "");
            const sname = String(sb.name || "");
            if ((sid && keepIds.has(sid)) || (sname && keepNames.has(sname))) continue;
            try {
              if (useKind === "http") await HttpVmBox.deleteId(sid, sname, vmCfg.http);
              else await ArchilBox.deleteId(sid, sname, vmCfg.archil);
              deleted++;
            } catch {
              // skip undeletable sandbox
            }
          }
          const remaining =
            useKind === "http" ? await HttpVmBox.listSandboxes(vmCfg.http) : await ArchilBox.listSandboxes(vmCfg.archil);
          return this.jsonResponse({ kind: useKind, deleted, sandboxes: remaining });
        }

        if (path === "/api/intro") {
          const st = this.loadSession();
          if (!st) throw new BadRequestError("no session yet — start one first");
          const slug = st.boxes[st.active]?.persona || "number";
          const cached = this.getOpening(st.session, slug);
          if (cached) {
            return this.jsonResponse({ turn: cached, status: await this.statusPayload(byok) });
          }
          this.guard();
          try {
            const res = await this.runBuyer(st, this.boxForSession(st, st.active, byok), byok, { intro: true });
            this.setVmStatusCache(st, st.active, "running");
            const turn = this.turnView(res);
            this.saveOpening(st.session, slug, turn);
            return this.jsonResponse({ turn, status: await this.statusPayload(byok) });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/answer") {
          const text = String(payload.text || "").trim();
          if (!text) throw new BadRequestError("say something first");
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one first");
            const box = this.boxForSession(st, st.active, byok);
            await this.checkpoint(st, byok);
            const res = await this.runBuyer(st, box, byok, { answer: text });
            this.setVmStatusCache(st, st.active, "running");
            return this.jsonResponse({
              turn: this.turnView(res),
              status: await this.statusPayload(byok),
              room: await this.buildRoomPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/rewind") {
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one first");
            const marks = st.checkpoints?.[st.active] || [];
            if (!marks.length) throw new BadRequestError("nothing to rewind to yet — say something first");
            const dec = new TextDecoder();
            let undone = "";
            try {
              const files = await this.boxForSession(st, st.active, byok).get(["state/transcript.json"]);
              const turns = JSON.parse(dec.decode(files["state/transcript.json"] || new TextEncoder().encode("[]"))) as TranscriptEntry[];
              if (turns.length) undone = turns[turns.length - 1].you || "";
            } catch {
              // ignore fetch failure on undone preview
            }
            const checkpoint = marks[marks.length - 1];
            const parent = st.active;
            const rewindCount = Object.keys(st.boxes).filter((k) => k.includes("-r")).length + 1;
            const branch = `${st.session}-r${rewindCount}`;
            const persona = st.boxes[parent]?.persona || "number";
            await this.newBox(st, branch, byok, { parent, persona, checkpoint });
            st.active = branch;
            st.boxes[branch].checkpoint = checkpoint;
            this.saveSession(st);
            await this.parkBranch(st, parent, byok);
            if (st.kind !== "local") this.setVmStatusCache(st, parent, "paused");
            this.setVmStatusCache(st, branch, "running");
            return this.jsonResponse({
              branch,
              undone,
              status: await this.statusPayload(byok),
              room: await this.buildRoomPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/switch") {
          const slug = String(payload.persona || "").trim().toLowerCase();
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one first");
            const valid = new Set(["number", "skeptic", "champion", "target"]);
            if (!valid.has(slug)) throw new BadRequestError(`unknown buyer ${JSON.stringify(slug)}`);
            const marks = st.checkpoints?.[st.active] || [];
            const checkpoint = marks.length ? marks[marks.length - 1] : undefined;
            const parent = st.active;
            const pCount = Object.keys(st.boxes).filter((k) => k.includes("-p")).length + 1;
            const branch = `${st.session}-p${pCount}`;
            const box = await this.newBox(st, branch, byok, { parent, persona: slug, checkpoint });
            await box.put({ "state/persona": slug });
            st.active = branch;
            this.saveSession(st);
            await this.parkBranch(st, parent, byok);
            if (st.kind !== "local") this.setVmStatusCache(st, parent, "paused");
            this.setVmStatusCache(st, branch, "running");

            const files = await box.get(["state/transcript.json"]);
            const turns = JSON.parse(new TextDecoder().decode(files["state/transcript.json"] || new TextEncoder().encode("[]"))) as TranscriptEntry[];
            if (!turns.length && !this.getOpening(st.session, slug)) {
              const opening = await this.runBuyer(st, box, byok, { intro: true });
              this.saveOpening(st.session, slug, this.turnView(opening));
            }
            return this.jsonResponse({
              branch,
              status: await this.statusPayload(byok),
              room: await this.buildRoomPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/checkout") {
          const branch = String(payload.branch || "").trim();
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one first");
            if (!st.boxes[branch]) throw new BadRequestError(`unknown branch: ${branch}`);
            const prev = st.active;
            if (prev !== branch) {
              await this.parkBranch(st, prev, byok);
              if (st.kind !== "local") this.setVmStatusCache(st, prev, "paused");
            }
            st.active = branch;
            this.saveSession(st);
            return this.jsonResponse({
              branch,
              status: await this.statusPayload(byok),
              room: await this.buildRoomPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/focus") {
          const text = String(payload.text || "").trim();
          if (!text) throw new BadRequestError("the focus group needs an answer to test");
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one first");
            const stale = Object.keys(st.boxes).filter((k) => /-f(target|number|skeptic|champion)$/.test(k));
            for (const k of stale) {
              await this.boxForSession(st, k, byok).delete().catch(() => {});
              delete st.boxes[k];
              delete st.checkpoints[k];
            }
            if (stale.length) this.saveSession(st);

            const marks = st.checkpoints?.[st.active] || [];
            const checkpoint = marks.length ? marks[marks.length - 1] : await this.checkpoint(st, byok);
            const parent = st.active;

            let offerDoc: Partial<Offer> = this.getOffer() || {};
            try {
              const files = await this.boxForSession(st, parent, byok).get(["offer.json"]);
              if (files["offer.json"]) {
                offerDoc = JSON.parse(new TextDecoder().decode(files["offer.json"])) as Partial<Offer>;
              }
            } catch {
              // fall back to stored offer
            }
            const available = buildPersonas(offerDoc);
            const hasTarget = available.some((p) => p.slug === "target");
            const preferred = hasTarget
              ? ["target", "number", "skeptic", "champion", "operator", "customer", "risk", "coach"]
              : ["number", "skeptic", "champion", "operator", "customer", "risk", "coach"];
            const maxAgents = st.kind === "local" ? 6 : 3;
            const panel = available
              .filter((p) => preferred.includes(p.slug))
              .sort((a, b) => preferred.indexOf(a.slug) - preferred.indexOf(b.slug))
              .slice(0, maxAgents);

            const results: Array<TurnResult & { ok?: boolean; error?: string }> = [];
            for (const p of panel) {
              const name = `${st.session}-f${p.slug}`;
              try {
                const child = await this.newBox(st, name, byok, { parent, persona: p.slug, checkpoint });
                await child.put({ "state/persona": p.slug });
                this.saveSession(st);
                const r = await this.runBuyer(st, child, byok, { answer: text });
                results.push({ ...r, ok: true });
              } catch (e) {
                const msg = e instanceof Error ? e.message : String(e);
                results.push({
                  ok: false,
                  error: msg,
                  persona: p.slug,
                  buyer_name: p.name || "Evaluator",
                  reply: `(This evaluator was temporarily unavailable: ${msg})`,
                  bought: 0,
                  stance: "cold",
                  objection: "Temporarily unavailable (rate limit / provider error)",
                  note: "",
                  used_llm: false,
                  source: "error",
                } as any);
              } finally {
                await this.parkBranch(st, name, byok).catch(() => {});
              }
            }
            await this.parkBranch(st, parent, byok);
            this.setVmStatusCache(st, st.active, st.kind !== "local" ? "paused" : "running");

            const personasList = this.getPersonas();
            const cards = results
              .map((res) => ({
                persona: personaBySlug(personasList, res.persona || "number"),
                turn: this.turnView(res),
              }))
              .sort((a, b) => Number(b.turn.bought) - Number(a.turn.bought));

            const objections = cards.map((c:any) => `${c.persona?.name || "Evaluator"}: ${c.turn?.objection || ""}`.trim()).filter((s:string)=>s && !s.endsWith(":"));
            const avg = cards.length ? Math.round(cards.reduce((n:number,c:any)=>n + (Number(c.turn?.bought)||0),0)/cards.length) : 0;
            const low = text.toLowerCase();
            const actions: string[] = [];
            if (!/\d/.test(low)) actions.push("Add one concrete number (cost, time saved, revenue, users, or timeline).");
            if (!/\b(example|for example|when|at|led|built|shipped|saved|cut|grew|measured)\b/.test(low)) actions.push("Add one real proof point or example from your experience.");
            if (!/\b(next|ask|schedule|pilot|trial|call|meet|step)\b/.test(low)) actions.push("End with a clear next step / ask.");
            objections.slice(0,2).forEach((o:string)=>actions.push(`Address: ${o}`));
            const rewriteParts = [text.trim()];
            if (!/\d/.test(low)) rewriteParts.push("[Add a concrete number: e.g. saved X hours / $Y / Z users / N weeks.]");
            if (!/\b(example|for example)\b/.test(low)) rewriteParts.push("For example: [one specific proof point from your work].");
            if (!/\b(next|ask|schedule|pilot|trial|call|meet|step)\b/.test(low)) rewriteParts.push("Next step: [clear ask — schedule a 20-minute follow-up / pilot / decision].");
            const synthesis = { avg_buy_in: avg, top_objections: objections.slice(0,4), actions: actions.slice(0,6), rewrite: rewriteParts.join(" ") };

            this.kvSet("focus", { session: st.session, answer: text, cards, synthesis });
            return this.jsonResponse({ cards, answer: text, synthesis, status: await this.statusPayload(byok) });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/export") {
          this.guard();
          try {
            const st = this.loadSession();
            if (!st) throw new BadRequestError("no session yet — start one first");
            const data = await this.collectSessionData(st, byok);
            data.generated_at = nowIso().replace("T", " ").slice(0, 16);
            this.kvSetRaw("export_report", renderReportHtml(data));
            this.kvSetRaw("export_scorecard", renderScorecardMd(data));
            this.kvSetRaw("export_session_json", JSON.stringify(data, null, 2));
            this.kvSetRaw("export_session_id", data.session);
            return this.jsonResponse({
              session: data.session,
              stats: reportSummary(data),
              generated_at: data.generated_at,
              status: await this.statusPayload(byok),
            });
          } finally {
            this.busy = false;
          }
        }

        if (path === "/api/reset") {
          this.guard();
          try {
            await this.teardown(this.loadSession(), byok);
          } finally {
            this.busy = false;
          }
          return this.jsonResponse({ status: await this.statusPayload(byok) });
        }

        return this.jsonResponse({ error: "not found" }, 404);
      }

      return this.jsonResponse({ error: "method not allowed" }, 405);
    } catch (err) {
      const status = typeof (err as { status?: number })?.status === "number" ? (err as { status: number }).status : 400;
      const msg = err instanceof Error ? err.message : String(err);
      return this.jsonResponse({ error: msg || "request failed" }, status >= 400 && status < 600 ? status : 500);
    }
  }
}
