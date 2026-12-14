import { Archil } from "disk";
import {
  BOX_ROOT,
  resolveArchilConfig,
  resolveHttpVmConfig,
  type ArchilConfig,
  type ByokOverrides,
  type Env,
  type HttpVmConfig,
  type VmProviderKind,
} from "./types.js";

export interface RunOutput {
  exit: number;
  stdout: string;
  stderr: string;
}

export interface BoxContract {
  kind: VmProviderKind;
  id: string;
  name: string;
  status(): Promise<string>;
  put(files: Record<string, string | Uint8Array>): Promise<void>;
  get(paths: string[]): Promise<Record<string, Uint8Array>>;
  run(argv: string[], env?: Record<string, string>, timeoutSeconds?: number): Promise<RunOutput>;
  pause(): Promise<string>;
  resume(): Promise<BoxContract>;
  fork(name: string, checkpoint?: string): Promise<BoxContract>;
  stop(): Promise<void>;
  delete(): Promise<void>;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function shellQuote(arg: string): string {
  if (/^[a-zA-Z0-9_./:-]+$/.test(arg)) return arg;
  return `'${arg.replace(/'/g, `'\\''`)}'`;
}

function bytesToBase64(bytes: Uint8Array): string {
  let bin = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

function base64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function normalizeRelPaths(paths: string[]): string[] {
  const boxRoot = BOX_ROOT.replace(/^\/+/, "");
  return paths.map((p) => {
    let rel = p.replace(/^\/+/, "");
    if (rel.startsWith(`${boxRoot}/`)) {
      rel = rel.slice(boxRoot.length + 1);
    }
    return rel || ".";
  });
}

// ------------------------------------------------------------------ ArchilBox
function archilBaseUrl(cfg: ArchilConfig): string {
  if (cfg.base) return cfg.base.replace(/\/+$/, "");
  return `https://${cfg.host}`;
}

export class ArchilBox implements BoxContract {
  kind: VmProviderKind = "archil";
  id: string;
  name: string;
  _status: string;
  private cfg: ArchilConfig;

  constructor(sandboxId: string, name: string, cfg: ArchilConfig, status = "running") {
    this.id = sandboxId;
    this.name = name;
    this.cfg = cfg;
    this._status = status;
  }

  private sdk(): Archil {
    if (!this.cfg.key) {
      throw new Error("ARCHIL_API_KEY is not set. Add your key in Keys (BYOK) or choose another VM backend.");
    }
    return new Archil({
      apiKey: this.cfg.key,
      region: this.cfg.region,
      ...(this.cfg.base ? { baseUrl: this.cfg.base } : {}),
    });
  }

  private async req(method: string, path: string, payload?: unknown, timeoutMs = 120_000): Promise<Record<string, unknown>> {
    if (!this.cfg.key) {
      throw new Error("ARCHIL_API_KEY is not set. Add your key in Keys (BYOK) or choose another VM backend.");
    }
    const url = `${archilBaseUrl(this.cfg)}${path}`;
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.cfg.key}`,
      "User-Agent": "retaken/1.0",
    };
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetch(url, {
        method,
        headers: payload !== undefined ? { ...headers, "Content-Type": "application/json" } : headers,
        body: payload !== undefined ? JSON.stringify(payload) : undefined,
        signal: controller.signal,
      });
      const text = await res.text();
      let doc: Record<string, unknown>;
      try {
        doc = JSON.parse(text) as Record<string, unknown>;
      } catch {
        doc = { raw: text };
      }
      if (res.status >= 300 || doc.success === false) {
        const err = String(doc.error || doc.raw || text);
        throw new Error(`archil ${method} ${path} failed (${res.status}): ${err}`);
      }
      return (doc.data as Record<string, unknown>) || doc;
    } finally {
      clearTimeout(timer);
    }
  }

  private async waitForStatus(targets: string[], timeoutMs = 180_000): Promise<Record<string, unknown>> {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const data = await this.req("GET", `/api/sandboxes/${this.id}`);
      const st = String(data.status || "");
      if (targets.includes(st)) {
        this._status = st;
        return data;
      }
      if (st === "failed" || st === "exited") {
        throw new Error(`sandbox ${this.name} went ${st}`);
      }
      await sleep(1500);
    }
    throw new Error(`sandbox ${this.name} did not reach ${targets.join(", ")} in ${Math.round(timeoutMs / 1000)}s`);
  }

  static async create(name: string, cfg: ArchilConfig, image?: string): Promise<ArchilBox> {
    const helper = new ArchilBox("", name, cfg, "pending");
    const payload = { name, base_image: image || cfg.image || "python:3.13" };
    const data = await helper.req("POST", "/api/sandboxes?wait=true", payload, 300_000);
    const box = new ArchilBox(
      String(data.sandbox_id || ""),
      String(data.name || name),
      cfg,
      String(data.status || "pending"),
    );
    if ((await box.status()) !== "running") {
      await box.waitForStatus(["running"]);
    }
    return box;
  }

  static async listSandboxes(cfg: ArchilConfig, limit = 50): Promise<Array<Record<string, unknown>>> {
    const helper = new ArchilBox("", "list", cfg);
    const data = await helper.req("GET", `/api/sandboxes?limit=${limit}`, undefined, 20_000);
    return Array.isArray(data.sandboxes) ? (data.sandboxes as Array<Record<string, unknown>>) : [];
  }

  static async deleteId(sandboxId: string, name: string, cfg: ArchilConfig): Promise<void> {
    await new ArchilBox(sandboxId, name || sandboxId, cfg).delete();
  }

  private async ensureRunning(timeoutMs = 180_000): Promise<void> {
    let st = await this.status();
    if (st === "running") return;
    if (st === "pending" || st === "starting" || st === "resuming") {
      await this.waitForStatus(["running"], timeoutMs);
      return;
    }
    if (st === "pausing") {
      await this.waitForStatus(["paused"], timeoutMs);
      st = "paused";
    }
    if (st === "paused") {
      await this.resume();
      return;
    }
    throw new Error(`sandbox ${this.name} is ${st}; a stopped sandbox cannot be resumed — recreate the session`);
  }

  async status(): Promise<string> {
    const data = await this.req("GET", `/api/sandboxes/${this.id}`);
    this._status = String(data.status || "unknown");
    return this._status;
  }

  async run(argv: string[], env?: Record<string, string>, timeoutSeconds = 180): Promise<RunOutput> {
    await this.ensureRunning();
    const sandbox = await this.sdk().sandboxes.get(this.id);
    const command = argv.map(shellQuote).join(" ");
    const res = await sandbox.exec(command, {
      env: env || {},
      timeoutSeconds,
    });
    const code = res.exitCode ?? (res.status === "completed" ? 0 : 1);
    return {
      exit: code,
      stdout: res.stdout || "",
      stderr: res.stderr || res.exitReason || "",
    };
  }

  async put(files: Record<string, string | Uint8Array>): Promise<void> {
    await this.ensureRunning();
    const sandbox = await this.sdk().sandboxes.get(this.id);
    const encoded: Record<string, string> = {};
    const textEnc = new TextEncoder();
    for (const [rel, val] of Object.entries(files)) {
      const bytes = typeof val === "string" ? textEnc.encode(val) : val;
      encoded[rel.replace(/^\/+/, "")] = bytesToBase64(bytes);
    }
    const script =
      "import sys,json,pathlib,base64\n" +
      "root=pathlib.Path(sys.argv[1])\n" +
      "doc=json.loads(sys.stdin.read())\n" +
      "for k,v in doc.items():\n" +
      "  p=root/k\n" +
      "  p.parent.mkdir(parents=True,exist_ok=True)\n" +
      "  p.write_bytes(base64.b64decode(v))\n";
    const cmd = `python3 -c ${shellQuote(script)} ${shellQuote(BOX_ROOT)}`;
    const proc = await sandbox.run(cmd, { timeoutSeconds: 180 });
    try {
      await proc.sendInput(JSON.stringify(encoded));
      await proc.closeStdin();
      const res = await proc.wait();
      const code = res.exitCode ?? (res.status === "completed" ? 0 : 1);
      if (code !== 0) {
        throw new Error(`upload failed: ${res.stderr || res.stdout || res.exitReason}`);
      }
    } finally {
      await proc.disconnect().catch(() => {});
    }
  }

  async get(paths: string[]): Promise<Record<string, Uint8Array>> {
    const rels = normalizeRelPaths(paths);
    const script =
      "import os,sys,json,pathlib,base64\n" +
      "root=pathlib.Path(sys.argv[1])\n" +
      "rels=json.loads(os.environ.get('RETAKEN_PATHS','[]'))\n" +
      "out={}\n" +
      "for r in rels:\n" +
      "  p=root/r\n" +
      "  if p.is_dir():\n" +
      "    for c in sorted(p.rglob('*')):\n" +
      "      if c.is_file(): out[str(c.relative_to(root))]=base64.b64encode(c.read_bytes()).decode()\n" +
      "  elif p.is_file():\n" +
      "    out[r]=base64.b64encode(p.read_bytes()).decode()\n" +
      "sys.stdout.write(json.dumps(out))\n";
    const res = await this.run(
      ["python3", "-c", script, BOX_ROOT],
      { RETAKEN_PATHS: JSON.stringify(rels) },
      120,
    );
    if (res.exit !== 0) {
      throw new Error(`read failed: ${res.stderr || res.stdout}`);
    }
    const raw = (res.stdout || "").trim();
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, string>;
    const out: Record<string, Uint8Array> = {};
    for (const [k, b64] of Object.entries(parsed)) {
      out[k] = base64ToBytes(b64);
    }
    return out;
  }

  async pause(): Promise<string> {
    await this.req("POST", `/api/sandboxes/${this.id}/pause`);
    const data = await this.waitForStatus(["paused"], 180_000);
    const checkpoint = String(data.checkpoint || "");
    this._status = "paused";
    if (!checkpoint) {
      throw new Error(`pause returned no checkpoint for ${this.name}`);
    }
    return checkpoint;
  }

  async resume(): Promise<BoxContract> {
    await this.req("POST", `/api/sandboxes/${this.id}/resume`);
    await this.waitForStatus(["running"]);
    return this;
  }

  async fork(name: string, checkpoint?: string): Promise<BoxContract> {
    const payload: Record<string, unknown> = { name };
    if (checkpoint) payload.checkpoint = checkpoint;
    const data = await this.req("POST", `/api/sandboxes/${this.id}/fork?wait=true`, payload, 300_000);
    const child = new ArchilBox(
      String(data.sandbox_id || ""),
      String(data.name || name),
      this.cfg,
      String(data.status || "pending"),
    );
    if (child._status !== "running") {
      await child.waitForStatus(["running"]);
    }
    return child;
  }

  async stop(): Promise<void> {
    await this.req("POST", `/api/sandboxes/${this.id}/stop?wait=true`, {}, 300_000);
    this._status = "stopped";
  }

  async delete(): Promise<void> {
    try {
      await this.req("DELETE", `/api/sandboxes/${this.id}`);
    } catch (err) {
      const msg = String(err).toLowerCase();
      if (msg.includes("(404)") || msg.includes("not found")) return;
      try {
        await this.stop();
      } catch (stopErr) {
        const stopMsg = String(stopErr).toLowerCase();
        if (stopMsg.includes("(404)") || stopMsg.includes("not found")) return;
      }
      try {
        await this.req("DELETE", `/api/sandboxes/${this.id}`);
      } catch (delErr) {
        const delMsg = String(delErr).toLowerCase();
        if (delMsg.includes("(404)") || delMsg.includes("not found")) return;
        throw delErr;
      }
    }
  }
}

// ----------------------------------------------------------------- HttpVmBox
export class HttpVmBox implements BoxContract {
  kind: VmProviderKind = "http";
  id: string;
  name: string;
  _status: string;
  private cfg: HttpVmConfig;

  constructor(sandboxId: string, name: string, cfg: HttpVmConfig, status = "running") {
    this.id = sandboxId;
    this.name = name;
    this.cfg = cfg;
    this._status = status;
  }

  private async req(method: string, path: string, payload?: unknown, timeoutMs = 120_000): Promise<Record<string, unknown>> {
    if (!this.cfg.url) {
      throw new Error("HTTP VM Control URL is not set. Configure it in Keys (BYOK) or env.");
    }
    const headers: Record<string, string> = { "User-Agent": "retaken/1.0" };
    if (this.cfg.token) {
      const hdrName = this.cfg.header || "Authorization";
      let val = this.cfg.token;
      if (hdrName.toLowerCase() === "authorization" && !val.toLowerCase().startsWith("bearer ")) {
        val = `Bearer ${val}`;
      }
      headers[hdrName] = val;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetch(`${this.cfg.url}${path}`, {
        method,
        headers: payload !== undefined ? { ...headers, "Content-Type": "application/json" } : headers,
        body: payload !== undefined ? JSON.stringify(payload) : undefined,
        signal: controller.signal,
      });
      const text = await res.text();
      let doc: Record<string, unknown> = {};
      try {
        doc = text ? (JSON.parse(text) as Record<string, unknown>) : {};
      } catch {
        doc = { raw: text };
      }
      if (res.status >= 300) {
        const err = String(doc.error || doc.raw || text);
        throw new Error(`http vm ${method} ${path} failed (${res.status}): ${err}`);
      }
      return (doc.data as Record<string, unknown>) || doc;
    } finally {
      clearTimeout(timer);
    }
  }

  static async listSandboxes(cfg: HttpVmConfig, limit = 50): Promise<Array<Record<string, unknown>>> {
    const helper = new HttpVmBox("", "list", cfg);
    const data = await helper.req("GET", `/v1/sandboxes?limit=${limit}`, undefined, 20_000);
    return Array.isArray(data.sandboxes) ? (data.sandboxes as Array<Record<string, unknown>>) : [];
  }

  static async create(name: string, cfg: HttpVmConfig, image?: string): Promise<HttpVmBox> {
    const helper = new HttpVmBox("", name, cfg);
    const data = await helper.req("POST", "/v1/sandboxes", { name, image: image || cfg.image }, 180_000);
    return new HttpVmBox(
      String(data.sandbox_id || data.id || name),
      String(data.name || name),
      cfg,
      String(data.status || "running"),
    );
  }

  static async deleteId(sandboxId: string, name: string, cfg: HttpVmConfig): Promise<void> {
    await new HttpVmBox(sandboxId, name || sandboxId, cfg).delete();
  }

  private async ensureRunning(): Promise<void> {
    const st = await this.status();
    if (st === "running") return;
    if (st === "paused") {
      await this.resume();
      return;
    }
    throw new Error(`HTTP VM sandbox ${this.name} is ${st}`);
  }

  async status(): Promise<string> {
    const data = await this.req("GET", `/v1/sandboxes/${this.id}`, undefined, 30_000);
    this._status = String(data.status || "unknown");
    return this._status;
  }

  async run(argv: string[], env?: Record<string, string>, timeoutSeconds = 180): Promise<RunOutput> {
    await this.ensureRunning();
    const data = await this.req(
      "POST",
      `/v1/sandboxes/${this.id}/exec`,
      { argv, env: env || {}, timeout: timeoutSeconds },
      (timeoutSeconds + 30) * 1000,
    );
    return {
      exit: Number(data.exit ?? data.exitCode ?? 0),
      stdout: String(data.stdout || ""),
      stderr: String(data.stderr || ""),
    };
  }

  async put(files: Record<string, string | Uint8Array>): Promise<void> {
    await this.ensureRunning();
    const encoded: Record<string, string> = {};
    const textEnc = new TextEncoder();
    for (const [rel, val] of Object.entries(files)) {
      const bytes = typeof val === "string" ? textEnc.encode(val) : val;
      encoded[rel.replace(/^\/+/, "")] = bytesToBase64(bytes);
    }
    await this.req("PUT", `/v1/sandboxes/${this.id}/files`, { files: encoded }, 120_000);
  }

  async get(paths: string[]): Promise<Record<string, Uint8Array>> {
    await this.ensureRunning();
    const data = await this.req(
      "POST",
      `/v1/sandboxes/${this.id}/files/read`,
      { paths: normalizeRelPaths(paths) },
      120_000,
    );
    const rawFiles = (data.files as Record<string, unknown>) || {};
    const out: Record<string, Uint8Array> = {};
    for (const [rel, b64] of Object.entries(rawFiles)) {
      out[rel] = typeof b64 === "string" ? base64ToBytes(b64) : new Uint8Array();
    }
    return out;
  }

  async pause(): Promise<string> {
    const data = await this.req("POST", `/v1/sandboxes/${this.id}/pause`, {}, 120_000);
    const checkpoint = String(data.checkpoint || `chk-${Math.floor(Date.now() / 1000)}`);
    this._status = "paused";
    return checkpoint;
  }

  async resume(): Promise<BoxContract> {
    await this.req("POST", `/v1/sandboxes/${this.id}/resume`, {}, 120_000);
    this._status = "running";
    return this;
  }

  async fork(name: string, checkpoint?: string): Promise<BoxContract> {
    const payload: Record<string, unknown> = { name };
    if (checkpoint) payload.checkpoint = checkpoint;
    const data = await this.req("POST", `/v1/sandboxes/${this.id}/fork`, payload, 180_000);
    return new HttpVmBox(
      String(data.sandbox_id || data.id || name),
      String(data.name || name),
      this.cfg,
      String(data.status || "running"),
    );
  }

  async stop(): Promise<void> {
    await this.req("POST", `/v1/sandboxes/${this.id}/stop`, {}, 120_000);
    this._status = "stopped";
  }

  async delete(): Promise<void> {
    try {
      await this.req("DELETE", `/v1/sandboxes/${this.id}`, undefined, 30_000);
    } catch (err) {
      const msg = String(err).toLowerCase();
      if (msg.includes("(404)") || msg.includes("not found")) return;
      throw err;
    }
  }
}

// ----------------------------------------------------------------- LocalDoBox
export class LocalDoBox implements BoxContract {
  kind: VmProviderKind = "local";
  id: string;
  name: string;
  private sql: SqlStorage;

  constructor(name: string, sql: SqlStorage) {
    this.name = name;
    this.id = `local-${name}`;
    this.sql = sql;
  }

  async status(): Promise<string> {
    const rows = this.sql.exec<{ status: string }>(
      "SELECT status FROM local_power WHERE branch = ?",
      this.name,
    ).toArray();
    return rows.length ? rows[0].status : "running";
  }

  private setPower(state: string): void {
    this.sql.exec(
      "INSERT OR REPLACE INTO local_power (branch, status) VALUES (?, ?)",
      this.name,
      state,
    );
  }

  async put(files: Record<string, string | Uint8Array>): Promise<void> {
    const dec = new TextDecoder();
    for (const [rel, val] of Object.entries(files)) {
      const cleanRel = rel.replace(/^\/+/, "");
      const text = typeof val === "string" ? val : dec.decode(val);
      this.sql.exec(
        "INSERT OR REPLACE INTO local_files (branch, path, content) VALUES (?, ?, ?)",
        this.name,
        cleanRel,
        text,
      );
    }
  }

  deleteFile(rel: string): void {
    this.sql.exec(
      "DELETE FROM local_files WHERE branch = ? AND path = ?",
      this.name,
      rel.replace(/^\/+/, ""),
    );
  }

  async get(paths: string[]): Promise<Record<string, Uint8Array>> {
    const enc = new TextEncoder();
    const allRows = this.sql.exec<{ path: string; content: string }>(
      "SELECT path, content FROM local_files WHERE branch = ? ORDER BY path ASC",
      this.name,
    ).toArray();
    const out: Record<string, Uint8Array> = {};
    const normalized = normalizeRelPaths(paths);
    for (const req of normalized) {
      for (const row of allRows) {
        if (row.path === req || row.path.startsWith(`${req}/`)) {
          out[row.path] = enc.encode(row.content);
        }
      }
    }
    return out;
  }

  getAllText(): Record<string, string> {
    const rows = this.sql.exec<{ path: string; content: string }>(
      "SELECT path, content FROM local_files WHERE branch = ?",
      this.name,
    ).toArray();
    const out: Record<string, string> = {};
    for (const r of rows) out[r.path] = r.content;
    return out;
  }

  async run(_argv: string[], _env?: Record<string, string>, _timeoutSeconds?: number): Promise<RunOutput> {
    throw new Error("LocalDoBox executes prep/buyer via TypeScript runtime");
  }

  async pause(): Promise<string> {
    const existing = this.sql.exec<{ label: string }>(
      "SELECT DISTINCT label FROM local_snapshots WHERE branch = ?",
      this.name,
    ).toArray();
    const label = `chk-${String(existing.length + 1).padStart(3, "0")}`;
    this.sql.exec("DELETE FROM local_snapshots WHERE branch = ? AND label = ?", this.name, label);
    const files = this.sql.exec<{ path: string; content: string }>(
      "SELECT path, content FROM local_files WHERE branch = ?",
      this.name,
    ).toArray();
    for (const f of files) {
      this.sql.exec(
        "INSERT INTO local_snapshots (branch, label, path, content) VALUES (?, ?, ?, ?)",
        this.name,
        label,
        f.path,
        f.content,
      );
    }
    this.setPower("paused");
    return label;
  }

  async resume(): Promise<BoxContract> {
    this.setPower("running");
    return this;
  }

  async fork(name: string, checkpoint?: string): Promise<BoxContract> {
    this.sql.exec("DELETE FROM local_files WHERE branch = ?", name);
    const sourceRows = checkpoint
      ? this.sql.exec<{ path: string; content: string }>(
          "SELECT path, content FROM local_snapshots WHERE branch = ? AND label = ?",
          this.name,
          checkpoint,
        ).toArray()
      : this.sql.exec<{ path: string; content: string }>(
          "SELECT path, content FROM local_files WHERE branch = ?",
          this.name,
        ).toArray();
    for (const f of sourceRows) {
      this.sql.exec(
        "INSERT INTO local_files (branch, path, content) VALUES (?, ?, ?)",
        name,
        f.path,
        f.content,
      );
    }
    const child = new LocalDoBox(name, this.sql);
    child.setPower("running");
    return child;
  }

  async stop(): Promise<void> {
    this.setPower("stopped");
  }

  async delete(): Promise<void> {
    this.sql.exec("DELETE FROM local_files WHERE branch = ?", this.name);
    this.sql.exec("DELETE FROM local_snapshots WHERE branch = ?", this.name);
    this.sql.exec("DELETE FROM local_power WHERE branch = ?", this.name);
  }
}

export function createBoxInstance(
  kind: VmProviderKind,
  sandboxId: string,
  name: string,
  byok: ByokOverrides,
  env: Env,
  sql: SqlStorage,
): BoxContract {
  if (kind === "local") return new LocalDoBox(name, sql);
  if (kind === "http") return new HttpVmBox(sandboxId || name, name, resolveHttpVmConfig(byok, env));
  if (kind === "docker") {
    throw new Error("Docker CLI runtime is only available when self-hosting locally (`python3 -m retaken.cli web`); on Cloudflare use Archil, HTTP VM Adapter v1, or Local mode.");
  }
  return new ArchilBox(sandboxId, name, resolveArchilConfig(byok, env));
}
