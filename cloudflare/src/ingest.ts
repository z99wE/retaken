import { unzlibSync, unzipSync } from "fflate";
import { completeModel, modelAvailable, parseJsonBlock } from "./llm.js";
import { MAX_CHARS, type ModelProviderConfig, type Offer } from "./types.js";

function decodeEntities(s: string): string {
  return s
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(Number(n)))
    .replace(/&#x([0-9a-fA-F]+);/g, (_, h) => String.fromCodePoint(parseInt(h, 16)));
}

function decodeLatin1(bytes: Uint8Array): string {
  let out = "";
  for (let i = 0; i < bytes.length; i++) {
    out += String.fromCharCode(bytes[i]);
  }
  return out;
}

function pdfStrings(data: Uint8Array): string[] {
  const s = decodeLatin1(data);
  const out: string[] = [];
  const token = /\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>/g;
  let m: RegExpExecArray | null;
  while ((m = token.exec(s)) !== null) {
    const raw = m[0];
    if (raw.startsWith("(")) {
      const body = raw
        .slice(1, -1)
        .replace(/\\n/g, " ")
        .replace(/\\r/g, " ")
        .replace(/\\t/g, " ")
        .replace(/\\\(/g, "(")
        .replace(/\\\)/g, ")")
        .replace(/\\\\/g, "\\");
      out.push(body);
      continue;
    }
    const digits = raw.slice(1, -1).replace(/\s+/g, "");
    if (!digits || digits.length % 2) continue;
    const blob = new Uint8Array(digits.length / 2);
    for (let i = 0; i < digits.length; i += 2) {
      blob[i / 2] = parseInt(digits.slice(i, i + 2), 16);
    }
    if (blob.length > 1 && blob[0] === 0) {
      let utf16 = "";
      for (let i = 0; i + 1 < blob.length; i += 2) {
        utf16 += String.fromCharCode((blob[i] << 8) | blob[i + 1]);
      }
      out.push(utf16);
    } else {
      out.push(decodeLatin1(blob));
    }
  }
  return out;
}

export function pdfText(blob: Uint8Array): string {
  const latin = decodeLatin1(blob);
  const chunks: string[] = [];
  const re = /stream(?:\r\n|\n|\r)([\s\S]*?)endstream/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(latin)) !== null) {
    const start = m.index + m[0].indexOf(m[1]);
    const end = start + m[1].length;
    const rawBytes = blob.slice(start, end);
    let data = rawBytes;
    try {
      data = unzlibSync(rawBytes);
    } catch {
      data = rawBytes;
    }
    const sample = decodeLatin1(data);
    if (!sample.includes("BT") && !sample.includes("Tj") && !sample.includes("TJ")) {
      continue;
    }
    chunks.push(...pdfStrings(data));
  }
  return chunks
    .join(" ")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/\s*\n\s*/g, "\n")
    .trim();
}

function naturalKey(a: string, b: string): number {
  const pa = a.split(/(\d+)/);
  const pb = b.split(/(\d+)/);
  const len = Math.max(pa.length, pb.length);
  for (let i = 0; i < len; i++) {
    const sa = pa[i] ?? "";
    const sb = pb[i] ?? "";
    if (sa === sb) continue;
    const na = /^\d+$/.test(sa);
    const nb = /^\d+$/.test(sb);
    if (na && nb) return Number(sa) - Number(sb);
    return sa < sb ? -1 : 1;
  }
  return 0;
}

function officeText(blob: Uint8Array, prefixes: string[], tags: string[]): string {
  const files = unzipSync(blob);
  const names = Object.keys(files)
    .filter((n) => prefixes.some((p) => n.startsWith(p)) && n.endsWith(".xml"))
    .sort(naturalKey);
  const decoder = new TextDecoder("utf-8", { fatal: false, ignoreBOM: false });
  const out: string[] = [];
  for (const name of names) {
    const xml = decoder.decode(files[name]);
    const runs: string[] = [];
    for (const tag of tags) {
      const re = new RegExp(`<${tag}[^>]*>([\\s\\S]*?)</${tag}>`, "g");
      let m: RegExpExecArray | null;
      while ((m = re.exec(xml)) !== null) {
        const cleaned = decodeEntities(m[1]).trim();
        if (cleaned) runs.push(cleaned);
      }
    }
    if (runs.length) out.push(runs.join(" "));
  }
  return out.filter((p) => p.trim()).join("\n\n");
}

function pptxText(blob: Uint8Array): string {
  const slides = officeText(blob, ["ppt/slides/slide"], ["a:t"]);
  const notes = officeText(blob, ["ppt/notesSlides/notesSlide"], ["a:t"]);
  return (slides + (notes ? `\n\nSpeaker notes:\n${notes}` : "")).trim();
}

function docxText(blob: Uint8Array): string {
  const files = unzipSync(blob);
  const doc = files["word/document.xml"];
  if (!doc) return "";
  const xml = new TextDecoder("utf-8", { fatal: false, ignoreBOM: false }).decode(doc);
  const paragraphs: string[] = [];
  for (const block of xml.split("</w:p>")) {
    const re = /<w:t[^>]*>([\s\S]*?)<\/w:t>/g;
    let combined = "";
    let m: RegExpExecArray | null;
    while ((m = re.exec(block)) !== null) {
      combined += m[1];
    }
    const clean = decodeEntities(combined).trim();
    if (clean) paragraphs.push(clean);
  }
  return paragraphs.join("\n");
}

export function textFromBytes(filename: string, blob: Uint8Array): { text: string; kind: string; chars: number } {
  const name = (filename || "").toLowerCase();
  const isPdfHeader = decodeLatin1(blob.slice(0, 5)) === "%PDF-";
  let text = "";
  let kind = "text";

  if (name.endsWith(".pdf") || isPdfHeader) {
    text = pdfText(blob);
    kind = "pdf";
  } else if (name.endsWith(".pptx") || name.endsWith(".ppsx")) {
    text = pptxText(blob);
    kind = "pptx";
  } else if (name.endsWith(".docx")) {
    text = docxText(blob);
    kind = "docx";
  } else if (/\.(txt|md|markdown|csv|json|rtf)$/.test(name)) {
    text = new TextDecoder("utf-8", { fatal: false, ignoreBOM: false }).decode(blob);
    kind = "text";
  } else {
    try {
      text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: false }).decode(blob);
      kind = "text";
    } catch {
      throw new Error(
        "I can read PDF, PPTX, DOCX, TXT and MD. That file looks like something else — export it to PDF and drop it again.",
      );
    }
  }

  text = (text || "").trim().replace(/\n{3,}/g, "\n\n");
  if (text.length < 40) {
    throw new Error(
      `I got ${text.length} characters out of that ${kind}. If the deck is image-only, export it to PPTX or paste the key lines instead.`,
    );
  }
  return { text: text.slice(0, MAX_CHARS), kind, chars: text.length };
}

const EXTRACT_PROMPT = `You read a sales deck or pitch notes and turn it into four fields
a buyer simulator needs.

Return JSON only, exactly these keys:
{"product": str, "what": str, "price": str, "buyer": str, "claims": [str]}

- product: the name of what is being sold. Short.
- what: one sentence, under 25 words, saying what it does for the buyer.
- price: the stated price with its unit ("$49 per coach per month"). If no price
  is stated, use "" — never invent one.
- buyer: who pays for it, in a phrase ("pitch coaches and accelerator leads").
- claims: up to five numbers or proof points the deck actually states. Quote
  them. Never add a number that is not in the text.

If the text is not a sales pitch at all, still return your best four fields.

TEXT:
-----
`;

function cleanField(value: unknown, fallback = ""): string {
  if (typeof value === "number") value = String(value);
  if (typeof value !== "string") return fallback;
  return value.split(/\s+/).join(" ").trim().slice(0, 400) || fallback;
}

function heuristicOffer(text: string): Record<string, unknown> {
  const lines = text
    .split(/\r?\n/)
    .map((ln) => ln.replace(/^[\s#*\-•\t]+|[\s#*\-•\t]+$/g, ""))
    .filter((ln) => ln.length > 2);
  const product = (lines[0] || "Untitled pitch").slice(0, 70);
  const body = lines.slice(1, 8).join(" ").slice(0, 400);
  const m = text.match(/([$£€]\s?\d[\d,.]*)\s*(?:\/|per\s+)?\s*(month|mo|year|yr|seat|user|coach|hour)?/i);
  return {
    product,
    what: body || "the product in the deck",
    price: m ? m[0].trim() : "",
    buyer: "the person who signs off on this",
    claims: [],
    source: "heuristic",
  };
}

export async function offerFromText(
  text: string,
  provider?: ModelProviderConfig,
): Promise<Record<string, unknown>> {
  if (provider && modelAvailable(provider)) {
    try {
      const raw = await completeModel(
        [
          { role: "system", content: "You extract structured deal data." },
          { role: "user", content: `${EXTRACT_PROMPT}${text.slice(0, 16000)}\n-----` },
        ],
        provider,
      );
      const doc = parseJsonBlock<Record<string, unknown> | null>(raw, null);
      if (doc && typeof doc === "object") {
        const claims = Array.isArray(doc.claims)
          ? doc.claims.map((c) => cleanField(c)).filter(Boolean).slice(0, 5)
          : [];
        return {
          product: cleanField(doc.product, "Untitled pitch"),
          what: cleanField(doc.what, "what the deck describes"),
          price: cleanField(doc.price),
          buyer: cleanField(doc.buyer, "the person who signs off"),
          claims,
          source: "model",
        };
      }
    } catch {
      // a model outage must not lose the user's upload
    }
  }
  return heuristicOffer(text);
}

export function offerFromJson(payload: Record<string, unknown> | string): Offer {
  let obj: Record<string, unknown>;
  if (typeof payload === "string") {
    try {
      obj = JSON.parse(payload) as Record<string, unknown>;
    } catch {
      obj = { product: payload };
    }
  } else {
    obj = payload || {};
  }
  let rawClaims = obj.claims ?? obj.proof ?? [];
  if (typeof rawClaims === "string") {
    rawClaims = rawClaims
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
  }
  const claimsList = Array.isArray(rawClaims)
    ? rawClaims.map((c) => cleanField(c)).filter(Boolean).slice(0, 5)
    : [];

  let mode = cleanField(obj.mode, "pitch").toLowerCase();
  if (mode !== "pitch" && mode !== "interview") mode = "pitch";

  let company = cleanField(obj.company, "");
  const product = cleanField(obj.product, "") || company || "Untitled pitch";
  if (!company) company = product;

  const out: Offer = {
    mode: mode as "pitch" | "interview",
    company,
    target_person: cleanField(obj.target_person, ""),
    product,
    what: cleanField(obj.what, ""),
    price: cleanField(obj.price, ""),
    buyer: cleanField(obj.buyer, mode === "interview" ? "hiring panel" : "the person who signs off"),
    claims: claimsList,
    notes: String(obj.notes || "").slice(0, MAX_CHARS),
  };
  if (obj.ask) {
    out.ask = cleanField(obj.ask, "");
  }
  return out;
}
