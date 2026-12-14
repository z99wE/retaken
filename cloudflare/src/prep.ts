import { completeModel, modelAvailable, parseJsonBlock } from "./llm.js";
import type { Brief, BriefGap, BriefQuestion, ModelProviderConfig, Offer } from "./types.js";

const PREP_SYSTEM_PROMPT = `You prepare founders and candidates for high-stakes investor meetings, customer pitches, and job interviews.

You read the company / deal details, target investor or interviewer name, the candidate's CV/background, and any pitch documents on disk.
Return JSON ONLY with these exact keys:
{
  "summary": str,
  "strengths": [str],
  "questions": [
    {
      "question": str,
      "asked_by": str,
      "why": str,
      "idea": str,
      "priority": "high" | "medium"
    }
  ],
  "gaps": [
    {
      "title": str,
      "evidence": str,
      "action": str
    }
  ]
}

Rules:
- Generate 5 to 6 sharp, realistic questions tailored specifically to the named company, named investor/interviewer, CV, and pitch documents.
- Generate 4 to 5 concrete missing items / weak spots that genuinely need attention before walking into the room.
- Ground every gap and question in what IS or IS NOT present in the provided text. Never invent fake numbers.
- Keep each field crisp, specific, and immediately actionable.`;

export function heuristicPrep(offer: Partial<Offer>, cvText: string, pitchText: string): Brief {
  const mode = (offer.mode || "pitch").toLowerCase();
  const company = offer.company || offer.product || "your target company";
  const target = offer.target_person || (mode === "interview" ? "Hiring Panel" : "Lead Investor / Buyer");
  const what = offer.what || "";
  const price = offer.price || "";
  const claims = offer.claims || [];
  const combined = [what, price, claims.join(" "), cvText, pitchText].join("\n").toLowerCase();

  const hasNumbers = /(\d+%|\$\d|\d+x|\d+\s*(ms|sec|hours|months|users|customers|arr|mrr))/i.test(combined);
  const hasCustomers = /\b(customer|pilot|client|revenue|paid|deployed|production|user|cohort)\b/i.test(combined);
  const hasMoat = /\b(moat|competitor|alternative|different|defensib|patent|architecture|switching)\b/i.test(combined);
  const hasCv = cvText.trim().length >= 40;
  const hasPitch = pitchText.trim().length >= 40 || what.trim().length >= 20;

  const gaps: BriefGap[] = [];
  if (!hasNumbers) {
    gaps.push({
      title: "Quantified metrics and numbers are missing",
      evidence: "Your uploaded/pasted background has few concrete numbers (%, $, time saved, scale, or conversion).",
      action: "Add 2-3 verifiable metrics (e.g., latency cut, revenue impact, pilot conversion, or payback months).",
    });
  }

  if (mode === "interview") {
    if (!hasCv) {
      gaps.push({
        title: "CV / background details are too thin",
        evidence: "No full CV or role history was provided beyond brief notes.",
        action: "Paste your recent roles, specific systems built, and scope of ownership so questions target your real experience.",
      });
    }
    if (!/\b(why|mission|product|culture|team)\b/i.test(combined)) {
      gaps.push({
        title: `Missing a specific 'Why ${company}' thesis`,
        evidence: `Your notes do not explain why ${company} specifically matches your trajectory right now.`,
        action: `Prepare a 30-second point tying one product or technical challenge at ${company} to work you have shipped.`,
      });
    }
    if (!/\b(fail|mistake|tradeoff|trade-off|incident|conflict|disagree)\b/i.test(combined)) {
      gaps.push({
        title: "No prepared trade-off or failure recovery story",
        evidence: `Senior panels at ${company} routinely probe a decision that went sideways or a cross-team disagreement.`,
        action: "Outline one concrete failure/trade-off story with what broke, what you changed, and what you measured afterward.",
      });
    }
    if (!hasCustomers) {
      gaps.push({
        title: "End-user / business impact is not connected to engineering work",
        evidence: "Notes emphasize activity more than customer or business outcomes.",
        action: "Frame each project in terms of who relied on it and what business metric moved.",
      });
    }
  } else {
    if (!price) {
      gaps.push({
        title: "Pricing and unit economics are missing",
        evidence: "No explicit price or deal size was included in your pitch setup or documents.",
        action: "State exact pricing in the buyer's units and show how fast the spend pays for itself.",
      });
    }
    if (!hasCustomers) {
      gaps.push({
        title: "Named customer or pilot proof is missing",
        evidence: `${target} will immediately ask who is using this today and what changed for them.`,
        action: "Bring at least one specific pilot example (before/after numbers, even from a small cohort).",
      });
    }
    if (!hasMoat) {
      gaps.push({
        title: "Why you win vs incumbents / doing nothing is unclear",
        evidence: "Your pitch docs do not contrast clearly against the status quo or existing competitors.",
        action: "Write one sharp sentence explaining what breaks in the status quo and why competitors cannot copy your wedge.",
      });
    }
    if (!hasCv) {
      gaps.push({
        title: "Founder / team 'why us' proof is missing",
        evidence: "No founder CV or background was attached to prove why this team can execute.",
        action: "Paste brief founder/team credentials showing domain edge or past shipping velocity.",
      });
    }
  }

  if (!gaps.length) {
    gaps.push({
      title: "Tighten the opening 30-second claim-to-proof bridge",
      evidence: `Strong core materials, but ${target} will pressure-test your boldest metric on turn one.`,
      action: "Keep raw customer numbers and downside mitigation ready so you do not hedge under follow-up.",
    });
  }

  const questions: BriefQuestion[] =
    mode === "interview"
      ? [
          {
            question: "Walk me through the hardest technical or product trade-off you made recently — why didn't you pick the simpler option?",
            asked_by: target,
            why: `${company} tests ownership and judgment beyond listing responsibilities on a CV.`,
            idea: "State the constraint, two rejected alternatives, the decision criteria, and the measured outcome.",
            priority: "high",
          },
          {
            question: `Why ${company}, and what specific problem in our stack or product do you think your background prepares you to move fastest on?`,
            asked_by: target,
            why: `Separates candidates who know ${company}'s realities from generic applicants.`,
            idea: `Connect one concrete project from your CV to a real product/scale bottleneck at ${company}.`,
            priority: "high",
          },
          {
            question: "Tell me about a time a launch or project missed the mark. What did you personally get wrong?",
            asked_by: "Marcus (Bar Raiser)",
            why: "Checks self-awareness, accountability, and whether you instrument outcomes.",
            idea: "Own the mistake directly without blaming others, then show the system fix you instituted.",
            priority: "high",
          },
          {
            question: "Looking at your CV, which metric are you most confident defending if we dig two levels into how it was measured?",
            asked_by: "Dana (Scope & Impact)",
            why: "Verifies you drove the outcome personally rather than sitting near a winning team.",
            idea: "Break down baseline, your exact contribution, confounding factors, and final delta.",
            priority: "medium",
          },
          {
            question: "How do you convince a skeptical cross-functional partner when you don't have formal authority over their roadmap?",
            asked_by: "Priya (Hiring Lead)",
            why: `Evaluates whether you can unblock alignment inside ${company}.`,
            idea: "Share a specific disagreement resolved via data, small pilot scope, or shared user metrics.",
            priority: "medium",
          },
        ]
      : [
          {
            question: `What happens if the customer does nothing for the next 6 months — why does ${company} matter urgently right now?`,
            asked_by: target,
            why: `${target} wants to see hair-on-fire urgency rather than a nice-to-have workflow vitamin.`,
            idea: "Quantify the weekly cost or missed revenue of the status quo in the buyer's exact units.",
            priority: "high",
          },
          {
            question: "Show me the unit math: what does it cost, how long until payback, and what breaks your margins at 10x scale?",
            asked_by: "Dana (Finance)",
            why: "Tests whether pricing and ROI survive first-principles arithmetic.",
            idea: "Lead with exact price, payback period in weeks/months, and customer time saved.",
            priority: "high",
          },
          {
            question: "Why can't an incumbent or the buyer's internal team ship this in a weekend?",
            asked_by: "Marcus (Skeptic)",
            why: `${target} has seen dozens of decks in this space fail to build a durable wedge.`,
            idea: "Point to the structural constraint, workflow lock-in, or data edge incumbents ignore.",
            priority: "high",
          },
          {
            question: "Which named pilot or customer proves this claim, and what pushed them over the line to pay?",
            asked_by: target,
            why: "Distinguishes real pull from polite pilot feedback.",
            idea: "Cite concrete before/after metrics, adoption friction solved, and renewal/expansion behavior.",
            priority: "high",
          },
          {
            question: "If I champion this internally on Monday, what goes wrong in the first 30 days and how do you protect my team?",
            asked_by: "Priya (Champion)",
            why: "Tests onboarding friction and downside protection.",
            idea: "Give a concrete day-1 to day-30 rollout plan and clear risk reversal.",
            priority: "medium",
          },
        ];

  const strengths: string[] = [];
  if (hasCv) strengths.push("Candidate background/CV is loaded on the micro-VM disk for tailored follow-ups.");
  if (hasPitch) strengths.push(`Core value proposition and pitch context are grounded for ${company}.`);
  if (claims.length) strengths.push(`Documented proof point ready to cite: ${claims[0]}`);
  if (hasNumbers) strengths.push("Concrete numeric signals detected — lead with them early in the room.");
  if (!strengths.length) strengths.push(`Clear starting target (${target}) gives the room a focused persona to drill.`);

  return {
    summary: `Prepared ${mode === "interview" ? "interview" : "pitch"} brief inside the micro-VM for ${company} (${target}). Found ${questions.length} high-priority questions to rehearse and ${gaps.length} gaps needing attention before you walk in.`,
    strengths: strengths.slice(0, 4),
    questions,
    gaps,
    source: "heuristic",
    default_asker: target,
  };
}

function normalizeBrief(doc: Record<string, unknown> | null, fallback: Brief): Brief {
  if (!doc || typeof doc !== "object") return fallback;
  const questions: BriefQuestion[] = [];
  if (Array.isArray(doc.questions)) {
    for (const q of doc.questions) {
      if (!q || typeof q !== "object") continue;
      const item = q as Record<string, unknown>;
      const qText = String(item.question || "").trim();
      if (!qText) continue;
      const prio = String(item.priority || "high").trim().toLowerCase() === "high" ? "high" : "medium";
      questions.push({
        question: qText,
        asked_by: String(item.asked_by || fallback.default_asker || "Interviewer").trim(),
        why: String(item.why || "").trim(),
        idea: String(item.idea || "").trim(),
        priority: prio,
      });
    }
  }
  const gaps: BriefGap[] = [];
  if (Array.isArray(doc.gaps)) {
    for (const g of doc.gaps) {
      if (!g || typeof g !== "object") continue;
      const item = g as Record<string, unknown>;
      const title = String(item.title || "").trim();
      if (!title) continue;
      gaps.push({
        title,
        evidence: String(item.evidence || "").trim(),
        action: String(item.action || "").trim(),
      });
    }
  }
  const strengths = Array.isArray(doc.strengths)
    ? doc.strengths.map((s) => String(s || "").trim()).filter(Boolean).slice(0, 5)
    : [];
  return {
    summary: String(doc.summary || fallback.summary).trim(),
    strengths: strengths.length ? strengths : fallback.strengths,
    questions: (questions.length ? questions : fallback.questions).slice(0, 7),
    gaps: (gaps.length ? gaps : fallback.gaps).slice(0, 6),
    source: "model",
  };
}

export async function generateBrief(
  offer: Partial<Offer>,
  cvText: string,
  pitchText: string,
  provider: ModelProviderConfig,
): Promise<Brief> {
  const fallback = heuristicPrep(offer, cvText.slice(0, 9000), pitchText.slice(0, 11000));
  if (modelAvailable(provider)) {
    const userPrompt = [
      `MODE: ${offer.mode || "pitch"}`,
      `COMPANY / STARTUP: ${offer.company || offer.product || ""}`,
      `TARGET INVESTOR / INTERVIEWER: ${offer.target_person || ""}`,
      `ONE-LINE SUMMARY / ROLE: ${offer.what || ""}`,
      `PRICE / ASK: ${offer.price || offer.ask || ""}`,
      `TARGET BUYER / AUDIENCE: ${offer.buyer || ""}`,
      `CLAIMS / PROOF POINTS:\n${(offer.claims || []).map((c) => `- ${c}`).join("\n") || "(none)"}`,
      "",
      `CANDIDATE CV / BACKGROUND:\n${cvText.slice(0, 9000) || "(none provided)"}`,
      "",
      `PITCH DOCUMENTS / JOB CONTEXT:\n${pitchText.slice(0, 11000) || "(none provided)"}`,
      "",
      "Generate the prep brief JSON.",
    ].join("\n");
    try {
      const raw = await completeModel(
        [
          { role: "system", content: PREP_SYSTEM_PROMPT },
          { role: "user", content: userPrompt },
        ],
        provider,
        { temperature: 0.35, jsonMode: true },
      );
      const parsed = parseJsonBlock<Record<string, unknown> | null>(raw, null);
      const out = normalizeBrief(parsed, fallback);
      delete out.default_asker;
      return out;
    } catch {
      // fall through to heuristic
    }
  }
  const cleanFallback = { ...fallback };
  delete cleanFallback.default_asker;
  return cleanFallback;
}
