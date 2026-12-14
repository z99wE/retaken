"""Prep brief generator: runs INSIDE the micro-VM against disk-backed docs.

Reads `offer.json`, `docs/cv.txt`, `docs/pitch.txt`, and `personas/*.json` inside
the sandbox and writes `state/brief.json`:
  - predicted questions the investor/interviewer/company will ask
  - missing items & weak spots that need attention before the meeting
  - concrete strengths and answer angles
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request

DEFAULT_ROOT = "/root/retaken"

SYSTEM_PROMPT = """You prepare founders and candidates for high-stakes investor meetings, customer pitches, and job interviews.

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
- Keep each field crisp, specific, and immediately actionable."""


def read_json(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError):
        return default


def read_text(path, limit=12000):
    try:
        return pathlib.Path(path).read_text(errors="replace").strip()[:limit]
    except OSError:
        return ""


def _post(url, payload, headers, timeout=90):
    data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("User-Agent", "retaken/1.0")
    for key, value in headers.items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def call_model(cfg, user_prompt):
    if cfg["kind"] == "offline" or not cfg.get("key"):
        return None
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    try:
        if cfg["kind"] == "openai":
            payload = {
                "model": cfg["model"],
                "messages": messages,
                "temperature": 0.35,
                "response_format": {"type": "json_object"},
            }
            try:
                doc = _post(cfg["base"] + "/chat/completions", payload,
                            {"Authorization": "Bearer %s" % cfg["key"]})
            except urllib.error.HTTPError as exc:
                if exc.code == 400:
                    payload.pop("response_format", None)
                    doc = _post(cfg["base"] + "/chat/completions", payload,
                                {"Authorization": "Bearer %s" % cfg["key"]})
                else:
                    raise
            raw = doc["choices"][0]["message"]["content"]
        else:
            payload = {
                "model": cfg["model"],
                "max_tokens": 1800,
                "temperature": 0.35,
                "system": SYSTEM_PROMPT,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            doc = _post(cfg["base"] + "/v1/messages", payload, {
                "x-api-key": cfg["key"],
                "anthropic-version": "2023-06-01",
            })
            raw = "".join(p.get("text", "") for p in (doc.get("content") or []) if p.get("type") == "text")
        return parse_json(raw)
    except Exception:
        return None


def parse_json(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        try:
            return json.loads(match.group(0))
        except ValueError:
            pass
    return None


def normalize_brief(doc, fallback):
    if not isinstance(doc, dict):
        return fallback
    questions = []
    for q in doc.get("questions") or []:
        if not isinstance(q, dict) or not str(q.get("question") or "").strip():
            continue
        prio = str(q.get("priority") or "high").strip().lower()
        questions.append({
            "question": str(q.get("question", "")).strip(),
            "asked_by": str(q.get("asked_by") or fallback.get("default_asker", "Interviewer")).strip(),
            "why": str(q.get("why") or "").strip(),
            "idea": str(q.get("idea") or "").strip(),
            "priority": "high" if prio == "high" else "medium",
        })
    gaps = []
    for g in doc.get("gaps") or []:
        if not isinstance(g, dict) or not str(g.get("title") or "").strip():
            continue
        gaps.append({
            "title": str(g.get("title", "")).strip(),
            "evidence": str(g.get("evidence") or "").strip(),
            "action": str(g.get("action") or "").strip(),
        })
    strengths = [str(s).strip() for s in (doc.get("strengths") or []) if str(s).strip()][:5]
    if not questions:
        questions = fallback["questions"]
    if not gaps:
        gaps = fallback["gaps"]
    if not strengths:
        strengths = fallback["strengths"]
    return {
        "summary": str(doc.get("summary") or fallback["summary"]).strip(),
        "strengths": strengths,
        "questions": questions[:7],
        "gaps": gaps[:6],
        "source": "model",
    }


def heuristic_prep(offer, cv_text, pitch_text):
    mode = (offer.get("mode") or "pitch").lower()
    company = offer.get("company") or offer.get("product") or "your target company"
    target = offer.get("target_person") or (
        "Hiring Panel" if mode == "interview" else "Lead Investor / Buyer")
    what = offer.get("what") or ""
    price = offer.get("price") or ""
    claims = offer.get("claims") or offer.get("proof") or []
    combined = "\n".join([what, price, " ".join(claims), cv_text, pitch_text]).lower()

    has_numbers = bool(re.search(r"(\d+%|\$\d|\d+x|\d+\s*(ms|sec|hours|months|users|customers|arr|mrr))", combined))
    has_customers = bool(re.search(r"\b(customer|pilot|client|revenue|paid|deployed|production|user|cohort)\b", combined))
    has_moat = bool(re.search(r"\b(moat|competitor|alternative|different|defensib|patent|architecture|switching)\b", combined))
    has_cv = len(cv_text.strip()) >= 40
    has_pitch = len(pitch_text.strip()) >= 40 or len(what.strip()) >= 20

    gaps = []
    if not has_numbers:
        gaps.append({
            "title": "Quantified metrics and numbers are missing",
            "evidence": "Your uploaded/pasted background has few concrete numbers (%, $, time saved, scale, or conversion).",
            "action": "Add 2-3 verifiable metrics (e.g., latency cut, revenue impact, pilot conversion, or payback months).",
        })
    if mode == "interview":
        if not has_cv:
            gaps.append({
                "title": "CV / background details are too thin",
                "evidence": "No full CV or role history was provided beyond brief notes.",
                "action": "Paste your recent roles, specific systems built, and scope of ownership so questions target your real experience.",
            })
        if not re.search(r"\b(why|mission|product|culture|team)\b", combined):
            gaps.append({
                "title": "Missing a specific 'Why %s' thesis" % company,
                "evidence": "Your notes do not explain why %s specifically matches your trajectory right now." % company,
                "action": "Prepare a 30-second point tying one product or technical challenge at %s to work you have shipped." % company,
            })
        if not re.search(r"\b(fail|mistake|tradeoff|trade-off|incident|conflict|disagree)\b", combined):
            gaps.append({
                "title": "No prepared trade-off or failure recovery story",
                "evidence": "Senior panels at %s routinely probe a decision that went sideways or a cross-team disagreement." % company,
                "action": "Outline one concrete failure/trade-off story with what broke, what you changed, and what you measured afterward.",
            })
        if not has_customers:
            gaps.append({
                "title": "End-user / business impact is not connected to engineering work",
                "evidence": "Notes emphasize activity more than customer or business outcomes.",
                "action": "Frame each project in terms of who relied on it and what business metric moved.",
            })
    else:
        if not price:
            gaps.append({
                "title": "Pricing and unit economics are missing",
                "evidence": "No explicit price or deal size was included in your pitch setup or documents.",
                "action": "State exact pricing in the buyer's units and show how fast the spend pays for itself.",
            })
        if not has_customers:
            gaps.append({
                "title": "Named customer or pilot proof is missing",
                "evidence": "%s will immediately ask who is using this today and what changed for them." % target,
                "action": "Bring at least one specific pilot example (before/after numbers, even from a small cohort).",
            })
        if not has_moat:
            gaps.append({
                "title": "Why you win vs incumbents / doing nothing is unclear",
                "evidence": "Your pitch docs do not contrast clearly against the status quo or existing competitors.",
                "action": "Write one sharp sentence explaining what breaks in the status quo and why competitors cannot copy your wedge.",
            })
        if not has_cv:
            gaps.append({
                "title": "Founder / team 'why us' proof is missing",
                "evidence": "No founder CV or background was attached to prove why this team can execute.",
                "action": "Paste brief founder/team credentials showing domain edge or past shipping velocity.",
            })

    if not gaps:
        gaps.append({
            "title": "Tighten the opening 30-second claim-to-proof bridge",
            "evidence": "Strong core materials, but %s will pressure-test your boldest metric on turn one." % target,
            "action": "Keep raw customer numbers and downside mitigation ready so you do not hedge under follow-up.",
        })

    if mode == "interview":
        questions = [
            {
                "question": "Walk me through the hardest technical or product trade-off you made recently — why didn't you pick the simpler option?",
                "asked_by": target,
                "why": "%s tests ownership and judgment beyond listing responsibilities on a CV." % company,
                "idea": "State the constraint, two rejected alternatives, the decision criteria, and the measured outcome.",
                "priority": "high",
            },
            {
                "question": "Why %s, and what specific problem in our stack or product do you think your background prepares you to move fastest on?" % company,
                "asked_by": target,
                "why": "Separates candidates who know %s's realities from generic applicants." % company,
                "idea": "Connect one concrete project from your CV to a real product/scale bottleneck at %s." % company,
                "priority": "high",
            },
            {
                "question": "Tell me about a time a launch or project missed the mark. What did you personally get wrong?",
                "asked_by": "Marcus (Bar Raiser)",
                "why": "Checks self-awareness, accountability, and whether you instrument outcomes.",
                "idea": "Own the mistake directly without blaming others, then show the system fix you instituted.",
                "priority": "high",
            },
            {
                "question": "Looking at your CV, which metric are you most confident defending if we dig two levels into how it was measured?",
                "asked_by": "Dana (Scope & Impact)",
                "why": "Verifies you drove the outcome personally rather than sitting near a winning team.",
                "idea": "Break down baseline, your exact contribution, confounding factors, and final delta.",
                "priority": "medium",
            },
            {
                "question": "How do you convince a skeptical cross-functional partner when you don't have formal authority over their roadmap?",
                "asked_by": "Priya (Hiring Lead)",
                "why": "Evaluates whether you can unblock alignment inside %s." % company,
                "idea": "Share a specific disagreement resolved via data, small pilot scope, or shared user metrics.",
                "priority": "medium",
            },
        ]
    else:
        questions = [
            {
                "question": "What happens if the customer does nothing for the next 6 months — why does %s matter urgently right now?" % company,
                "asked_by": target,
                "why": "%s wants to see hair-on-fire urgency rather than a nice-to-have workflow vitamin." % target,
                "idea": "Quantify the weekly cost or missed revenue of the status quo in the buyer's exact units.",
                "priority": "high",
            },
            {
                "question": "Show me the unit math: what does it cost, how long until payback, and what breaks your margins at 10x scale?",
                "asked_by": "Dana (Finance)",
                "why": "Tests whether pricing and ROI survive first-principles arithmetic.",
                "idea": "Lead with exact price, payback period in weeks/months, and customer time saved.",
                "priority": "high",
            },
            {
                "question": "Why can't an incumbent or the buyer's internal team ship this in a weekend?",
                "asked_by": "Marcus (Skeptic)",
                "why": "%s has seen dozens of decks in this space fail to build a durable wedge." % target,
                "idea": "Point to the structural constraint, workflow lock-in, or data edge incumbents ignore.",
                "priority": "high",
            },
            {
                "question": "Which named pilot or customer proves this claim, and what pushed them over the line to pay?",
                "asked_by": target,
                "why": "Distinguishes real pull from polite pilot feedback.",
                "idea": "Cite concrete before/after metrics, adoption friction solved, and renewal/expansion behavior.",
                "priority": "high",
            },
            {
                "question": "If I champion this internally on Monday, what goes wrong in the first 30 days and how do you protect my team?",
                "asked_by": "Priya (Champion)",
                "why": "Tests onboarding friction and downside protection.",
                "idea": "Give a concrete day-1 to day-30 rollout plan and clear risk reversal.",
                "priority": "medium",
            },
        ]

    strengths = []
    if has_cv:
        strengths.append("Candidate background/CV is loaded on the micro-VM disk for tailored follow-ups.")
    if has_pitch:
        strengths.append("Core value proposition and pitch context are grounded for %s." % company)
    if claims:
        strengths.append("Documented proof point ready to cite: %s" % claims[0])
    if has_numbers:
        strengths.append("Concrete numeric signals detected — lead with them early in the room.")
    if not strengths:
        strengths.append("Clear starting target (%s) gives the room a focused persona to drill." % target)

    summary = (
        "Prepared %s brief inside the micro-VM for %s (%s). "
        "Found %d high-priority questions to rehearse and %d gaps needing attention before you walk in."
        % ("interview" if mode == "interview" else "pitch", company, target,
           len(questions), len(gaps))
    )

    return {
        "summary": summary,
        "strengths": strengths[:4],
        "questions": questions,
        "gaps": gaps,
        "source": "heuristic",
        "default_asker": target,
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=os.environ.get("ST_ROOT", DEFAULT_ROOT))
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root)
    offer = read_json(root / "offer.json", {})
    cv_text = read_text(root / "docs" / "cv.txt", 9000)
    pitch_text = read_text(root / "docs" / "pitch.txt", 11000)

    cfg = {
        "kind": os.environ.get("ST_PROVIDER", "offline"),
        "key": os.environ.get("ST_PROVIDER_KEY", ""),
        "base": os.environ.get("ST_PROVIDER_BASE", ""),
        "model": os.environ.get("ST_PROVIDER_MODEL", "heuristic"),
    }

    fallback = heuristic_prep(offer, cv_text, pitch_text)
    user_prompt = (
        "MODE: %s\n"
        "COMPANY / STARTUP: %s\n"
        "TARGET INVESTOR / INTERVIEWER: %s\n"
        "ONE-LINE SUMMARY / ROLE: %s\n"
        "PRICE / ASK: %s\n"
        "TARGET BUYER / AUDIENCE: %s\n"
        "CLAIMS / PROOF POINTS:\n%s\n\n"
        "CANDIDATE CV / BACKGROUND:\n%s\n\n"
        "PITCH DOCUMENTS / JOB CONTEXT:\n%s\n\n"
        "Generate the prep brief JSON."
    ) % (
        offer.get("mode", "pitch"),
        offer.get("company") or offer.get("product") or "",
        offer.get("target_person") or "",
        offer.get("what") or "",
        offer.get("price") or offer.get("ask") or "",
        offer.get("buyer") or "",
        "\n".join("- " + str(c) for c in (offer.get("claims") or offer.get("proof") or [])) or "(none)",
        cv_text or "(none provided)",
        pitch_text or "(none provided)",
    )

    model_doc = call_model(cfg, user_prompt)
    brief = normalize_brief(model_doc, fallback) if model_doc else fallback
    brief.pop("default_asker", None)

    out_path = root / "state" / "brief.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(brief, indent=2))
    sys.stdout.write(json.dumps(brief))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
