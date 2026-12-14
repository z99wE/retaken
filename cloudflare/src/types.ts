export interface Env {
  RETAKEN_SESSIONS: DurableObjectNamespace;
  ARCHIL_API_KEY?: string;
  ARCHIL_REGION?: string;
  ARCHIL_BASE_URL?: string;
  ARCHIL_IMAGE?: string;
  RETAKEN_VM_PROVIDER?: string;
  RETAKEN_VM_URL?: string;
  RETAKEN_VM_TOKEN?: string;
  RETAKEN_VM_IMAGE?: string;
  RETAKEN_VM_HEADER?: string;
  RETAKEN_DOCKER_IMAGE?: string;
  OPENAI_API_KEY?: string;
  OPENAI_BASE_URL?: string;
  ANTHROPIC_API_KEY?: string;
  ANTHROPIC_BASE_URL?: string;
  ST_MODEL?: string;
}

export type VmProviderKind = "archil" | "docker" | "http" | "local";

export interface ByokOverrides {
  vm_provider?: string;
  archil_key?: string;
  archil_region?: string;
  archil_base?: string;
  archil_image?: string;
  docker_host?: string;
  docker_image?: string;
  vm_url?: string;
  vm_token?: string;
  vm_image?: string;
  vm_header?: string;
  model_provider?: string;
  model_key?: string;
  model_base?: string;
  model_name?: string;
}

export interface ModelProviderConfig {
  kind: "openai" | "anthropic" | "offline";
  key: string;
  base: string;
  model: string;
  source: "byok" | "env" | "none";
}

export interface ArchilConfig {
  key: string;
  region: string;
  host: string;
  base: string;
  image: string;
  source: "byok" | "env" | "none";
}

export interface DockerConfig {
  host: string;
  image: string;
  source: "byok" | "env" | "local";
}

export interface HttpVmConfig {
  url: string;
  token: string;
  image: string;
  header: string;
  source: "byok" | "env" | "none";
}

export interface ResolvedVmProvider {
  kind: VmProviderKind;
  source: string;
  archil: ArchilConfig;
  docker: DockerConfig;
  http: HttpVmConfig;
}

export interface Offer {
  mode: "pitch" | "interview";
  company: string;
  target_person: string;
  product: string;
  what: string;
  price: string;
  buyer: string;
  claims: string[];
  notes: string;
  ask?: string;
}

export interface Persona {
  slug: string;
  name: string;
  role: string;
  attitude: string;
  cares: string[];
  style: string[];
  opening: string;
  default_objection: string;
}

export interface BriefQuestion {
  question: string;
  asked_by: string;
  why: string;
  idea: string;
  priority: "high" | "medium";
}

export interface BriefGap {
  title: string;
  evidence: string;
  action: string;
}

export interface Brief {
  summary: string;
  strengths: string[];
  questions: BriefQuestion[];
  gaps: BriefGap[];
  source: string;
  default_asker?: string;
}

export interface TurnResult {
  reply: string;
  buyer?: string;
  buyer_name?: string;
  persona: string;
  bought: number;
  stance: "cold" | "cool" | "warm" | "committed";
  objection: string;
  note: string;
  offline: boolean;
  checkpoint?: string;
}

export interface TranscriptEntry {
  turn: number;
  you: string;
  buyer: string;
  buyer_name: string;
  persona: string;
  stance: string;
  bought: number;
  objection: string;
  prompted_by?: string;
}

export interface Verdict {
  bought: number;
  stance: string;
  objection?: string;
  persona?: string;
  turns: number;
}

export interface BoxInfo {
  id: string;
  parent: string | null;
  persona: string | null;
  created: string;
  label: string;
  checkpoint?: string;
}

export interface SessionState {
  session: string;
  kind: VmProviderKind;
  active: string;
  boxes: Record<string, BoxInfo>;
  checkpoints: Record<string, string[]>;
  vm_statuses?: Record<string, string>;
  created: string;
  offer: string;
}

export interface BranchData {
  info: BoxInfo;
  state?: Record<string, unknown>;
  personas?: Record<string, Persona>;
  error?: string;
}

export interface ReportData {
  session: string;
  kind: VmProviderKind;
  boxes: Record<string, BranchData>;
  offer: Offer | null;
  generated_at?: string;
}

export const BOX_ROOT = "/root/retaken";
export const DEFAULT_IMAGE = "python:3.13";
export const DEFAULT_DOCKER_IMAGE = "python:3.13-slim";
export const MAX_CHARS = 24000;
export const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
export const VALID_VM_PROVIDERS: readonly VmProviderKind[] = ["archil", "docker", "http", "local"];

export const CONTROL_HOSTS: Record<string, string> = {
  "aws-us-east-1": "control.green.us-east-1.aws.prod.archil.com",
  "aws-us-west-2": "control.green.us-west-2.aws.prod.archil.com",
  "aws-eu-west-1": "control.green.eu-west-1.aws.prod.archil.com",
  "gcp-us-central1": "control.blue.us-central1.gcp.prod.archil.com",
};

export function extractByok(headers: Headers): ByokOverrides {
  const clean = (name: string) => (headers.get(name) || "").trim();
  return {
    vm_provider: clean("X-VM-Provider"),
    archil_key: clean("X-Archil-Key"),
    archil_region: clean("X-Archil-Region"),
    archil_base: clean("X-Archil-Base"),
    archil_image: clean("X-Archil-Image"),
    docker_host: clean("X-Docker-Host"),
    docker_image: clean("X-Docker-Image"),
    vm_url: clean("X-VM-Url"),
    vm_token: clean("X-VM-Token"),
    vm_image: clean("X-VM-Image"),
    vm_header: clean("X-VM-Header"),
    model_provider: clean("X-Model-Provider"),
    model_key: clean("X-Model-Key"),
    model_base: clean("X-Model-Base"),
    model_name: clean("X-Model-Name"),
  };
}

export function resolveModelProvider(byok: ByokOverrides, env: Env): ModelProviderConfig {
  const byokKind = (byok.model_provider || "").toLowerCase();
  const byokKey = byok.model_key || "";
  const byokBase = (byok.model_base || "").replace(/\/+$/, "");
  const byokModel = byok.model_name || "";

  if (byokKind === "offline") {
    return { kind: "offline", key: "", base: "", model: "heuristic", source: "byok" };
  }

  if (byokKey || ((byokKind === "openai" || byokKind === "anthropic") && byokBase)) {
    const kind = byokKind === "anthropic" ? "anthropic" : "openai";
    if (kind === "anthropic") {
      return {
        kind: "anthropic",
        key: byokKey,
        base: byokBase || "https://api.anthropic.com",
        model: byokModel || "claude-sonnet-4-5",
        source: "byok",
      };
    }
    let key = byokKey;
    if (!key && byokBase && (byokBase.includes("localhost") || byokBase.includes("127.0.0.1"))) {
      key = "local";
    }
    if (key) {
      return {
        kind: "openai",
        key,
        base: byokBase || "https://api.openai.com/v1",
        model: byokModel || "gpt-4o-mini",
        source: "byok",
      };
    }
  }

  if (env.OPENAI_API_KEY) {
    return {
      kind: "openai",
      key: env.OPENAI_API_KEY,
      base: (env.OPENAI_BASE_URL || "https://api.openai.com/v1").replace(/\/+$/, ""),
      model: env.ST_MODEL || "gpt-4o-mini",
      source: "env",
    };
  }
  if (env.ANTHROPIC_API_KEY) {
    return {
      kind: "anthropic",
      key: env.ANTHROPIC_API_KEY,
      base: (env.ANTHROPIC_BASE_URL || "https://api.anthropic.com").replace(/\/+$/, ""),
      model: env.ST_MODEL || "claude-sonnet-4-5",
      source: "env",
    };
  }
  return { kind: "offline", key: "", base: "", model: "heuristic", source: "none" };
}

export function resolveArchilConfig(byok: ByokOverrides, env: Env): ArchilConfig {
  const region = byok.archil_region || env.ARCHIL_REGION || "aws-us-east-1";
  const base = (byok.archil_base || env.ARCHIL_BASE_URL || "").replace(/\/+$/, "");
  if (base && !(base.startsWith("https://") || base.startsWith("http://"))) {
    throw new Error(`invalid ARCHIL_BASE_URL ${JSON.stringify(base)}; expected http(s)://...`);
  }
  const host = CONTROL_HOSTS[region];
  if (!host && !base) {
    throw new Error(`unknown ARCHIL_REGION ${JSON.stringify(region)}; expected one of ${Object.keys(CONTROL_HOSTS).sort().join(", ")}`);
  }
  const byokKey = byok.archil_key || "";
  const envKey = env.ARCHIL_API_KEY || "";
  const key = byokKey || envKey;
  const source: "byok" | "env" | "none" = byokKey ? "byok" : envKey ? "env" : "none";
  const image = byok.archil_image || env.ARCHIL_IMAGE || DEFAULT_IMAGE;
  return {
    key,
    region,
    host: host || "",
    base,
    image: image || DEFAULT_IMAGE,
    source,
  };
}

export function resolveHttpVmConfig(byok: ByokOverrides, env: Env): HttpVmConfig {
  const url = (byok.vm_url || env.RETAKEN_VM_URL || "").replace(/\/+$/, "");
  if (url && !(url.startsWith("https://") || url.startsWith("http://"))) {
    throw new Error(`invalid HTTP VM URL ${JSON.stringify(url)}; expected http(s)://...`);
  }
  const byokTok = byok.vm_token || "";
  const envTok = env.RETAKEN_VM_TOKEN || "";
  const token = byokTok || envTok;
  const image = byok.vm_image || env.RETAKEN_VM_IMAGE || DEFAULT_IMAGE;
  const header = byok.vm_header || env.RETAKEN_VM_HEADER || "Authorization";
  const source: "byok" | "env" | "none" = byok.vm_url || byokTok ? "byok" : env.RETAKEN_VM_URL ? "env" : "none";
  return {
    url,
    token,
    image: image || DEFAULT_IMAGE,
    header: header || "Authorization",
    source,
  };
}

export function resolveDockerConfig(byok: ByokOverrides, env: Env): DockerConfig {
  const host = byok.docker_host || "";
  const image = byok.docker_image || env.RETAKEN_DOCKER_IMAGE || DEFAULT_DOCKER_IMAGE;
  const source: "byok" | "env" | "local" = byok.docker_host || byok.docker_image || byok.vm_provider === "docker" ? "byok" : "local";
  return { host, image, source };
}

export function resolveVmProvider(byok: ByokOverrides, env: Env): ResolvedVmProvider {
  const requested = (byok.vm_provider || env.RETAKEN_VM_PROVIDER || "").trim().toLowerCase();
  const archil = resolveArchilConfig(byok, env);
  const http = resolveHttpVmConfig(byok, env);
  const docker = resolveDockerConfig(byok, env);

  let kind: VmProviderKind;
  if ((VALID_VM_PROVIDERS as readonly string[]).includes(requested)) {
    kind = requested as VmProviderKind;
  } else if (archil.key) {
    kind = "archil";
  } else if (http.url) {
    kind = "http";
  } else {
    kind = "local";
  }

  const source = byok.vm_provider
    ? "byok"
    : kind === "archil"
      ? archil.source
      : kind === "http"
        ? http.source
        : kind === "docker"
          ? docker.source
          : "default";

  return { kind, source, archil, docker, http };
}
