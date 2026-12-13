"""The buyer. This file is uploaded into the sandbox and runs there.

Everything it knows is on the sandbox's own disk: the offer, the persona, the
transcript so far and the notes it has written for itself. It calls a model API
over the sandbox network (Archil's Free-plan allowlist already includes the
major providers) and writes the reply, the notes and the verdict back to disk.

Because state and inference both live inside the branch, forking the sandbox
gives you a buyer that remembers exactly what it remembered at that point.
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

DEFAULT_ROOT = "/root/fourteenthtake"

SYSTEM = """You are {name}, {role}.

You are on the buying side of a pitch. You did not ask to be here and you are
not being polite. {attitude}

What you care about, in your own words:
{cares}

How you react:
{style}

Rules:
- You only know what is in this conversation. If the candidate mentions a claim
  you have no evidence for, you say so.
- Stay in character. Never explain the exercise, never coach, never number your points.
- Reply in 2 to 4 sentences, the way a real buyer talks. Short sentences are fine.
- You have a private notebook. After you reply, write one line you now believe
  about this offer, the kind of thing you'd scribble for yourself.
- If the candidate dodges, press the same point harder rather than moving on.

Return JSON only, with exactly these keys:
{{"reply": str, "bought": int, "stance": "cold"|"cool"|"warm"|"committed",
  "objection": str, "note": str}}
`bought` must be an integer from 0 to 100 — never true/false, never a word.
`stance` must be exactly one of the four strings above.
`objection` is the live reason you are not buying yet, in under 15 words.
`bought` is how likely you are to sign at this offer today, 0 to 100."""


def system_prompt(persona):
    return SYSTEM.format(
        name=persona.get("name", "The buyer"),
        role=persona.get("role", "a buyer"),
        attitude=persona.get("attitude", ""),
        cares="\n".join("- " + c for c in persona.get("cares", [])) or "- your budget",
        style="\n".join("- " + s for s in persona.get("style", [])) or "- you ask for proof",
    )


def read_json(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError):
        return default


def write_json(path, value):
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2))


def transcript_text(turns, limit=14):
    lines = []
    for turn in turns[-limit:]:
        lines.append("CANDIDATE: %s" % turn.get("you", ""))
        lines.append("%s: %s" % (turn.get("buyer_name", "BUYER"), turn.get("buyer", "")))
    return "\n".join(lines) if lines else "(nothing yet — the candidate is about to open)"


def call_openai(cfg, messages, temperature=0.7):
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
        "response_format": {"type": "json_object"},
    }
    return _post(cfg["base"] + "/chat/completions", payload,
                 {"Authorization": "Bearer %s" % cfg["key"]})


def call_anthropic(cfg, messages, temperature=0.7):
    system = [m["content"] for m in messages if m["role"] == "system"]
    convo = [m for m in messages if m["role"] != "system"]
    payload = {
        "model": cfg["model"],
        "max_tokens": 700,
        "temperature": temperature,
        "system": "\n\n".join(system),
        "messages": convo,
    }
    return _post(cfg["base"] + "/v1/messages", payload, {
        "x-api-key": cfg["key"],
        "anthropic-version": "2023-06-01",
    })


def _post(url, payload, headers, timeout=90):
    data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("User-Agent", "fourteenthtake/1.0")
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        raise SystemExit("model call failed (%s): %s" % (exc.code, body[:400]))


def extract_text(doc, kind):
    if kind == "openai":
        return doc["choices"][0]["message"]["content"]
    parts = doc.get("content") or []
    return "".join(part.get("text", "") for part in parts if part.get("type") == "text")


def call_model(cfg, messages):
    """Call the model, or return None.

    A production buyer never takes the whole session down: a timeout, a 4xx/5xx
    or a malformed payload falls back to the offline heuristic buyer (marked
    `offline: true`) instead of crashing the run.
    """
    try:
        doc = (call_openai if cfg["kind"] == "openai" else call_anthropic)(cfg, messages)
        return parse_json_block(extract_text(doc, cfg["kind"]))
    except (Exception, SystemExit):
        return None


def parse_json_block(text):
    text = text.strip()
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
    return {"reply": text, "bought": 40, "stance": "cold",
            "objection": "unclear answer", "note": ""}


STANCES = ("cold", "cool", "warm", "committed")


def normalize_result(result, verdict):
    """Models drift: `bought` arrives as true/false, "85%", or a word.

    The score drives the report, so coerce it here rather than trusting the
    model's typing. A boolean is read as a yes/no answer.
    """
    raw = result.get("bought", verdict.get("bought", 20))
    if isinstance(raw, bool):
        raw = 90 if raw else 0
    try:
        bought = int(round(float(str(raw).strip().rstrip("%"))))
    except (TypeError, ValueError):
        try:
            bought = int(verdict.get("bought", 20))
        except (TypeError, ValueError):
            bought = 20
    bought = max(0, min(100, bought))
    stance = str(result.get("stance") or "").strip().lower()
    if stance not in STANCES:
        stance = ("committed" if bought >= 75 else "warm" if bought >= 55
                  else "cool" if bought >= 35 else "cold")
    result["bought"] = bought
    result["stance"] = stance
    result["objection"] = str(result.get("objection") or "").strip()
    result["note"] = str(result.get("note") or "").strip()
    return result


# ----------------------------------------------------------------- offline
SIGNALS = {
    "number": r"\d",
    "evidence": r"\b(measured|tested|ran|data|study|pilot|customer|case|benchmark|%)\b",
    "risk_reversal": r"\b(refund|guarantee|free|trial|cancel|no fee|pilot|month to month|opt out)\b",
    "specificity": r"\b(because|specifically|for example|which means|that's why|so that)\b",
    "concession": r"\b(fair|you're right|good point|agree|understand)\b",
}


def heuristic_buyer(persona, answer, turn, bought_before):
    text = answer.lower()
    hits = [name for name, pattern in SIGNALS.items() if re.search(pattern, text)]
    score = bought_before + len(hits) * 9 - 4
    if len(text.split()) < 12:
        score -= 12
    if text.strip().endswith("?"):
        score -= 6
    score = max(0, min(100, score))
    if score >= 75:
        stance, line = "committed", "Fine. Send the agreement and I'll sign it this week."
    elif score >= 55:
        stance, line = "warm", "That addresses most of it. What do you need from me to start?"
    elif score >= 35:
        stance, line = "cool", "I believe the intent. I don't believe the number yet."
    else:
        stance, line = "cold", "That's the same answer every vendor gives me. What is actually different?"
    objection = {
        "number": "the number is still unproven",
        "evidence": "no evidence behind the claim",
        "risk_reversal": "what happens when it does not work",
        "specificity": "too vague to act on",
        "concession": "still not convinced it applies to me",
    }.get(hits[0] if hits else "", "I do not see why this matters to me")
    return {
        "reply": line,
        "bought": score,
        "stance": stance,
        "objection": objection,
        "note": "%s: %s" % (persona["name"], ", ".join(hits) or "nothing concrete"),
        "offline": True,
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=os.environ.get("ST_ROOT", DEFAULT_ROOT))
    parser.add_argument("--answer", default="")
    parser.add_argument("--intro", action="store_true")
    parser.add_argument("--persona", default="")
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root)
    offer = read_json(root / "offer.json", {})
    persona_slug = args.persona or (root / "state" / "persona").read_text().strip()
    persona = read_json(root / "personas" / ("%s.json" % persona_slug), {})
    transcript = read_json(root / "state" / "transcript.json", [])
    verdict = read_json(root / "state" / "verdict.json", {"bought": 20, "stance": "cold"})

    cfg = {
        "kind": os.environ.get("ST_PROVIDER", "offline"),
        "key": os.environ.get("ST_PROVIDER_KEY", ""),
        "base": os.environ.get("ST_PROVIDER_BASE", ""),
        "model": os.environ.get("ST_PROVIDER_MODEL", "heuristic"),
    }

    if args.intro:
        result = None
        if cfg["kind"] != "offline":
            messages = [
                {"role": "system", "content": system_prompt(persona)},
                {"role": "user", "content":
                    "The candidate is about to open. Say your opening line as this buyer, "
                    "then return the JSON."},
            ]
            result = call_model(cfg, messages)
        if result is None:
            result = {
                "reply": persona.get("opening") or "Go ahead. You have my attention for two minutes.",
                "bought": verdict.get("bought", 20),
                "stance": verdict.get("stance", "cold"),
                "objection": persona.get("default_objection", "why should I care"),
                "note": "",
                "offline": True,
            }
    else:
        result = None
        if cfg["kind"] != "offline":
            system = system_prompt(persona)
            user = (
                "WHAT IS BEING SOLD\n%s\n\n"
                "PRICE\n%s\n\n"
                "WHAT YOU HAVE ALREADY WRITTEN IN YOUR NOTEBOOK\n%s\n\n"
                "THE CONVERSATION SO FAR\n%s\n\n"
                "THE CANDIDATE JUST SAID\n%s\n\n"
                "Reply as the buyer and return the JSON."
            ) % (
                offer.get("what", ""), offer.get("price", ""),
                (root / "state" / "memory.md").read_text() if (root / "state" / "memory.md").exists() else "(empty)",
                transcript_text(transcript), args.answer,
            )
            messages = [{"role": "system", "content": system},
                        {"role": "user", "content": user}]
            result = call_model(cfg, messages)
        if result is None:
            result = heuristic_buyer(persona, args.answer, len(transcript),
                                     int(verdict.get("bought", 20)))

    result.setdefault("reply", "")
    result = normalize_result(result, verdict)
    result["persona"] = persona_slug
    result["buyer_name"] = persona.get("name", "Buyer")

    if not args.intro:
        transcript.append({
            "turn": len(transcript) + 1,
            "you": args.answer,
            "buyer": result.get("reply", ""),
            "buyer_name": result["buyer_name"],
            "persona": persona_slug,
            "stance": result.get("stance"),
            "bought": result.get("bought"),
            "objection": result.get("objection"),
        })
        write_json(root / "state" / "transcript.json", transcript)

    notes = []
    if result.get("note"):
        notes.append(result["note"])
    if result.get("objection"):
        notes.append("open objection: %s" % result["objection"])
    if notes:
        memory = root / "state" / "memory.md"
        memory.parent.mkdir(parents=True, exist_ok=True)
        with memory.open("a") as handle:
            for note in notes:
                handle.write("- %s\n" % note)

    write_json(root / "state" / "verdict.json", {
        "bought": result.get("bought"),
        "stance": result.get("stance"),
        "objection": result.get("objection"),
        "persona": persona_slug,
        "turns": len(transcript),
    })

    sys.stdout.write(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
