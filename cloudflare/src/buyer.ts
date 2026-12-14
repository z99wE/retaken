import { completeModel, modelAvailable, parseJsonBlock } from "./llm.js";
import type { ModelProviderConfig, Offer, Persona, TranscriptEntry, TurnResult, Verdict } from "./types.js";

const STANCES = new Set(["cold", "cool", "warm", "committed"]);

function buildSystemPrompt(persona: Persona): string {
  const cares = (persona.cares || []).map((c) => `- ${c}`).join("\n") || "- your budget";
  const style = (persona.style || []).map((s) => `- ${s}`).join("\n") || "- you ask for proof";
  return `You are ${persona.name || "The buyer"}, ${persona.role || "a buyer"}.

You are on the buying side of a pitch. You did not ask to be here and you are
not being polite. ${persona.attitude || ""}

What you care about, in your own words:
${cares}

How you react:
${style}

Rules:
- You only know what is in this conversation. If the candidate mentions a claim
  you have no evidence for, you say so.
- Stay in character. Never explain the exercise, never coach, never number your points.
- Reply in 2 to 4 sentences, the way a real buyer talks. Short sentences are fine.
- You have a private notebook. After you reply, write one line you now believe
  about this offer, the kind of thing you'd scribble for yourself.
- If the candidate dodges, press the same point harder rather than moving on.

Return JSON only, with exactly these keys:
{"reply": str, "bought": int, "stance": "cold"|"cool"|"warm"|"committed",
  "objection": str, "note": str}
\`bought\` must be an integer from 0 to 100 — never true/false, never a word.
\`stance\` must be exactly one of the four strings above.
\`objection\` is the live reason you are not buying yet, in under 15 words.
\`bought\` is how likely you are to sign at this offer today, 0 to 100.`;
}

function transcriptText(turns: TranscriptEntry[], limit = 14): string {
  if (!turns.length) return "(nothing yet — the candidate is about to open)";
  const lines: string[] = [];
  for (const turn of turns.slice(-limit)) {
    lines.push(`CANDIDATE: ${turn.you || ""}`);
    lines.push(`${turn.buyer_name || "BUYER"}: ${turn.buyer || ""}`);
  }
  return lines.join("\n");
}

function normalizeResult(raw: Record<string, unknown>, verdict: Verdict, persona: Persona, slug: string): TurnResult {
  let boughtRaw: unknown = raw.bought ?? verdict.bought ?? 20;
  if (typeof boughtRaw === "boolean") boughtRaw = boughtRaw ? 90 : 0;
  let num = Number(String(boughtRaw).trim().replace(/%$/, ""));
  if (Number.isNaN(num)) {
    num = Number(verdict.bought ?? 20);
    if (Number.isNaN(num)) num = 20;
  }
  const bought = Math.max(0, Math.min(100, Math.round(num)));
  let stance = String(raw.stance || "").trim().toLowerCase();
  if (!STANCES.has(stance)) {
    stance = bought >= 75 ? "committed" : bought >= 55 ? "warm" : bought >= 35 ? "cool" : "cold";
  }
  return {
    reply: String(raw.reply || ""),
    persona: slug,
    buyer_name: persona.name || "Buyer",
    bought,
    stance: stance as TurnResult["stance"],
    objection: String(raw.objection || "").trim(),
    note: String(raw.note || "").trim(),
    offline: Boolean(raw.offline),
  };
}

const SIGNALS: Array<[string, RegExp]> = [
  ["number", /\d/],
  ["evidence", /\b(measured|tested|ran|data|study|pilot|customer|case|benchmark|%)\b/],
  ["risk_reversal", /\b(refund|guarantee|free|trial|cancel|no fee|pilot|month to month|opt out)\b/],
  ["specificity", /\b(because|specifically|for example|which means|that's why|so that)\b/],
  ["concession", /\b(fair|you're right|good point|agree|understand)\b/],
];

const WEIGHTS: Record<string, Record<string, number>> = {
  number: { number: 11, risk_reversal: 10, evidence: 8, specificity: 7, concession: 6 },
  skeptic: { evidence: 11, specificity: 9, number: 7, risk_reversal: 7, concession: 5 },
  champion: { specificity: 10, risk_reversal: 10, concession: 9, evidence: 8, number: 8 },
};

const LINES: Record<string, Record<TurnResult["stance"], string>> = {
  target: {
    committed: "That directly answers my core concern. Let's schedule the follow-up and move this forward.",
    warm: "That is concrete and credible. Walk me through the exact next milestone and downside risk.",
    cool: "I see the direction, though I need tighter proof on the main risk we flagged.",
    cold: "That sounds generic — tie it directly to our actual priorities and show me concrete evidence.",
  },
  number: {
    committed: "The payback math checks out. Send the agreement and I will sign this week.",
    warm: "The unit economics mostly pencil out. What work lands on my team in week one?",
    cool: "I see the rough math, but I do not buy the payback period against what we spend today.",
    cold: "That has no numbers I can put in a budget line. What does it cost and when does it pay back?",
  },
  skeptic: {
    committed: "That actually holds up under scrutiny. Send over the pilot reference and the paperwork.",
    warm: "Fair enough on the pilot data. What happens on the day the system misses?",
    cool: "I believe the intent, not the proof yet. Give me a specific customer that looks like us.",
    cold: "That is the exact promise the last vendor made before it fell apart. Prove it.",
  },
  champion: {
    committed: "I can defend that line to my VP tomorrow morning. Let's get the pilot moving.",
    warm: "That gives me something concrete to bring upstairs. How fast can my team roll it out?",
    cool: "I want this to work, but my VP will poke holes in that phrasing in ten seconds.",
    cold: "I cannot walk this into a VP review without a clearer reason why it is worth the risk.",
  },
};

const OBJECTIONS: Record<string, Record<string, string>> = {
  target: {
    number: "unit metrics need clearer context",
    evidence: "proof point needs sharper specificity",
    risk_reversal: "execution risk still needs mitigation",
    specificity: "answer stays too broad for this room",
    concession: "core thesis still needs stronger defense",
    "": "missing concrete evidence for this room",
  },
  number: {
    number: "payback period still unverified",
    evidence: "roi claim needs tighter unit math",
    risk_reversal: "onboarding workload on my team unclear",
    specificity: "cost vs status quo still vague",
    concession: "no clear budget trade-off yet",
    "": "no price or payback case yet",
  },
  skeptic: {
    number: "numbers lack named customer proof",
    evidence: "need a reference customer like us",
    risk_reversal: "failure mode still unexplained",
    specificity: "claim needs proof under follow-up",
    concession: "not convinced this survives rollout",
    "": "no evidence this works in practice",
  },
  champion: {
    number: "still hard to frame in one sentence for my VP",
    evidence: "need a safer month-one rollout story",
    risk_reversal: "my credibility is exposed if adoption stalls",
    specificity: "VP will ask why this cannot wait a quarter",
    concession: "internal defense still feels shaky",
    "": "cannot defend this internally yet",
  },
};

export function heuristicBuyer(
  persona: Persona,
  answer: string,
  boughtBefore: number,
): Record<string, unknown> {
  const text = answer.toLowerCase();
  const slug = persona.slug || "number";
  const hits = SIGNALS.filter(([, re]) => re.test(text)).map(([name]) => name);
  const w = WEIGHTS[slug] || { number: 9, evidence: 9, risk_reversal: 9, specificity: 9, concession: 9 };
  const bias = slug === "number" ? -4 : slug === "skeptic" ? -7 : slug === "champion" ? -1 : -4;
  let score = boughtBefore + hits.reduce((acc, h) => acc + (w[h] || 0), 0) + bias;
  if (text.split(/\s+/).filter(Boolean).length < 12) score -= 12;
  if (text.trim().endsWith("?")) score -= 6;
  score = Math.max(0, Math.min(100, score));

  const stance: TurnResult["stance"] =
    score >= 75 ? "committed" : score >= 55 ? "warm" : score >= 35 ? "cool" : "cold";
  const line = (LINES[slug] || LINES.number)[stance];
  const firstHit = hits[0] || "";
  const objection = (OBJECTIONS[slug] || OBJECTIONS.number)[firstHit] || persona.default_objection || "still unconvinced";
  return {
    reply: line,
    bought: score,
    stance,
    objection,
    note: `${persona.name}: ${hits.join(", ") || "nothing concrete"}`,
    offline: true,
  };
}

export async function runBuyerTurn(params: {
  offer: Partial<Offer>;
  persona: Persona;
  personaSlug: string;
  transcript: TranscriptEntry[];
  verdict: Verdict;
  memoryMd: string;
  cvText: string;
  pitchText: string;
  pendingQuestion: string;
  answer: string;
  intro: boolean;
  provider: ModelProviderConfig;
}): Promise<{
  result: TurnResult;
  transcript: TranscriptEntry[];
  verdict: Verdict;
  memoryAppend: string;
  clearPending: boolean;
}> {
  const { offer, persona, personaSlug, transcript, verdict, memoryMd, cvText, pitchText, pendingQuestion, answer, intro, provider } = params;
  let rawDoc: Record<string, unknown> | null = null;

  if (intro) {
    if (modelAvailable(provider)) {
      const ctxNote =
        offer.company || offer.target_person
          ? ` Context: ${offer.company || offer.product || ""} / ${offer.target_person || ""}.`
          : "";
      try {
        const text = await completeModel(
          [
            { role: "system", content: buildSystemPrompt(persona) },
            { role: "user", content: `The candidate is about to open.${ctxNote} Say your opening line as this evaluator/buyer, then return the JSON.` },
          ],
          provider,
          { temperature: 0.7, jsonMode: true },
        );
        rawDoc = parseJsonBlock<Record<string, unknown>>(text, {
          reply: text,
          bought: 40,
          stance: "cold",
          objection: "unclear answer",
          note: "",
        });
      } catch {
        rawDoc = null;
      }
    }
    if (!rawDoc) {
      rawDoc = {
        reply: persona.opening || "Go ahead. You have my attention for two minutes.",
        bought: verdict.bought ?? 20,
        stance: verdict.stance || "cold",
        objection: persona.default_objection || "why should I care",
        note: "",
        offline: true,
      };
    }
  } else {
    if (modelAvailable(provider)) {
      const claims = offer.claims || [];
      const claimsBlock = claims.length ? claims.map((c) => `- ${c}`).join("\n") : "(none stated)";
      const userPrompt = [
        `MODE: ${offer.mode || "pitch"}`,
        `COMPANY / PRODUCT: ${offer.company || offer.product || ""} — ${offer.what || ""}`,
        "",
        `TARGET INVESTOR / INTERVIEWER: ${offer.target_person || ""}`,
        "",
        `PRICE / ASK: ${offer.price || offer.ask || ""}`,
        "",
        `WHO PAYS / AUDIENCE: ${offer.buyer || ""}`,
        "",
        `CLAIMED PROOF POINTS\n${claimsBlock}`,
        "",
        `CANDIDATE CV / BACKGROUND\n${cvText.slice(0, 4000) || "(none)"}`,
        "",
        `PITCH DOCUMENTS / NOTES\n${pitchText.slice(0, 5000) || "(none)"}`,
        "",
        `QUESTION YOU JUST ASKED (if any)\n${pendingQuestion || "(general conversation)"}`,
        "",
        `WHAT YOU HAVE ALREADY WRITTEN IN YOUR NOTEBOOK\n${memoryMd || "(empty)"}`,
        "",
        `THE CONVERSATION SO FAR\n${transcriptText(transcript)}`,
        "",
        `THE CANDIDATE JUST SAID\n${answer}`,
        "",
        "Reply in character and return the JSON.",
      ].join("\n");
      try {
        const text = await completeModel(
          [
            { role: "system", content: buildSystemPrompt(persona) },
            { role: "user", content: userPrompt },
          ],
          provider,
          { temperature: 0.7, jsonMode: true },
        );
        rawDoc = parseJsonBlock<Record<string, unknown>>(text, {
          reply: text,
          bought: 40,
          stance: "cold",
          objection: "unclear answer",
          note: "",
        });
      } catch {
        rawDoc = null;
      }
    }
    if (!rawDoc) {
      rawDoc = heuristicBuyer(persona, answer, Number(verdict.bought ?? 20));
    }
  }

  const result = normalizeResult(rawDoc, verdict, persona, personaSlug);
  const nextTranscript = [...transcript];
  if (!intro) {
    const entry: TranscriptEntry = {
      turn: nextTranscript.length + 1,
      you: answer,
      buyer: result.reply,
      buyer_name: result.buyer_name || "Buyer",
      persona: personaSlug,
      stance: result.stance,
      bought: result.bought,
      objection: result.objection,
    };
    if (pendingQuestion) {
      entry.prompted_by = pendingQuestion;
    }
    nextTranscript.push(entry);
  }

  const noteLines: string[] = [];
  if (result.note) noteLines.push(`- ${result.note}`);
  if (result.objection) noteLines.push(`- open objection: ${result.objection}`);
  const memoryAppend = noteLines.length ? `${noteLines.join("\n")}\n` : "";

  const nextVerdict: Verdict = {
    bought: result.bought,
    stance: result.stance,
    objection: result.objection,
    persona: personaSlug,
    turns: nextTranscript.length,
  };

  return {
    result,
    transcript: nextTranscript,
    verdict: nextVerdict,
    memoryAppend,
    clearPending: !intro && Boolean(pendingQuestion),
  };
}
