"""Report: the artifact a coach or a founder actually keeps.

Visual system follows the Fastly DESIGN.md in `influence.design.md`: ink on
white, the brand red held back to the wordmark and one decorative arc, lime as
the only real accent, warm cream cards on hairline borders, and a single
eggplant band reserved for the rewind — the one moment worth emphasising.
"""
from __future__ import annotations

import html
import json
import math
import pathlib
import re

CSS = """
:root {
  color-scheme: light;
  --red:#ff282d; --lime:#e7ff7a; --lime-bright:#d0ff00; --orange:#ffa66b;
  --purple:#4d1935; --green:#355000; --blue:#004099;
  --ink:#000000; --ink-soft:#25201e; --ink-muted:#444639; --ink-weak:#8e8681;
  --canvas:#ffffff; --cream:#f4eeec; --hairline:#c4b9b3; --surface:#e2d8d5;
  --link:#00759c; --status-red:#e9190c;
  --display:"ES Rebond Grotesque","Space Grotesk","Inter Display",sans-serif;
  --body:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
}
* { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; }
body { margin:0; background:var(--canvas); color:var(--ink);
  font:16px/1.5 var(--body); -webkit-font-smoothing:antialiased; font-optical-sizing:auto; }
h1,h2,h3 { font-family:var(--display); font-weight:500; margin:0; letter-spacing:0;
  font-optical-sizing:auto; }
p { margin:0; }
a { color:var(--link); }
code { font-family:var(--body); font-size:13px; font-weight:500; background:var(--cream);
  color:var(--ink-soft); padding:2px 6px; border-radius:4px; }
.wrap { max-width:1080px; margin:0 auto; padding:0 24px; }
.inner { max-width:1280px; margin:0 auto; padding:0 24px; }
section { padding:40px 0; }

/* top nav — wordmark and arc are the only painted red in the page */
.nav { background:var(--canvas); border-bottom:1px solid var(--hairline); }
.nav .wrap { display:flex; align-items:center; justify-content:space-between;
  height:64px; padding-top:16px; padding-bottom:16px; gap:16px; }
.wordmark { font-family:var(--display); font-weight:700; font-size:20px;
  line-height:30px; color:var(--red); letter-spacing:-0.01em; }
.nav-meta { font-size:14px; color:var(--ink-weak); }

/* hero */
.hero { position:relative; overflow:hidden; padding:64px 0 56px; }
.hero h1 { font-size:48px; line-height:60px; max-width:780px; }
.hero .lead { margin-top:16px; max-width:600px; font-size:16px; line-height:24px;
  color:var(--ink); }
.hero .kicker { font-size:14px; font-weight:700; color:var(--ink-muted); margin-bottom:12px; }
.arc { position:absolute; top:-48px; right:-50px; width:620px; height:310px;
  pointer-events:none;
  -webkit-mask-image:linear-gradient(to right,transparent 0,transparent 18%,#000 58%);
  mask-image:linear-gradient(to right,transparent 0,transparent 18%,#000 58%); }

/* stat strip */
.stats { border-top:2px solid var(--ink); border-bottom:1px solid var(--hairline);
  padding:0; }
.stats .wrap { display:grid; grid-template-columns:repeat(4,1fr);
  padding-top:20px; padding-bottom:20px; }
.stat { padding-right:24px; }
.stat + .stat { padding-left:24px; border-left:1px solid var(--hairline); }
.stat .k { font-size:12px; font-weight:700; color:var(--ink-weak); }
.stat .v { font:400 36px/54px var(--body); letter-spacing:0; }
.stat .n { font-size:12px; color:var(--ink-weak); }

/* section heads */
.head { margin-bottom:20px; }
.head h2 { font-size:40px; line-height:50px; }
.head .sub { margin-top:8px; font-size:16px; line-height:24px; color:var(--ink);
  max-width:640px; }

/* chips */
.chip { display:inline-flex; align-items:center; height:28px; padding:0 8px;
  border-radius:8px; font:700 12px/1 var(--body); background:var(--cream);
  color:var(--ink); font-variant-numeric:tabular-nums; white-space:nowrap; }
.chip.lime { background:var(--lime); }
.chip.bright { background:var(--lime-bright); }
.chip.grey { background:var(--surface); }

/* the rewind band — the single eggplant emphasis surface on the page */
.band { background:var(--purple); color:var(--cream); padding:40px 0; }
.band h2 { font-size:40px; line-height:50px; color:var(--cream); }
.band .sub { margin-top:8px; font-size:16px; line-height:24px;
  color:rgba(244,238,236,.72); max-width:640px; }
.band .head { display:flex; justify-content:space-between; align-items:flex-start;
  gap:24px; flex-wrap:wrap; }
.pair { display:grid; grid-template-columns:1fr 72px 1fr; align-items:stretch;
  margin-top:24px; }
.panel { border-radius:8px; padding:24px; border:1px solid rgba(244,238,236,.18);
  background:rgba(244,238,236,.06); display:flex; flex-direction:column; gap:8px; }
.panel .label { font-size:12px; font-weight:700; color:rgba(244,238,236,.6); }
.panel .said { font-size:16px; line-height:24px; color:var(--cream); }
.panel .back { font-size:14px; line-height:21px; color:rgba(244,238,236,.72); }
.panel .footer { margin-top:auto; padding-top:8px; display:flex; align-items:center;
  gap:8px; }
.panel.lost .score { font:400 24px/29px var(--body); color:var(--status-red);
  font-variant-numeric:tabular-nums; }
.panel.won .chip { background:var(--lime); color:var(--ink); }
.seam { display:flex; align-items:center; justify-content:center; }
.delta { font:500 24px/1 var(--body); color:var(--lime);
  font-variant-numeric:tabular-nums; }

/* focus group — cream feature cells */
.grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(232px,1fr));
  gap:16px; }
.cell { background:var(--cream); border:1px solid var(--hairline); border-radius:8px;
  padding:20px 20px 16px; display:flex; flex-direction:column; gap:6px;
  box-shadow:0 8px 18px -6px rgba(68,70,57,0.12); }
.cell .top { display:flex; align-items:flex-start; justify-content:space-between;
  gap:12px; }
.cell h3 { font-size:20px; line-height:30px; }
.cell .role { font-size:12px; color:var(--ink-weak); }
.cell .obj { margin-top:8px; font-size:14px; line-height:21px; color:var(--ink-muted); }

/* lineage strip — one row, monochrome, uniform height */
.strip { border-top:1px solid var(--ink); border-bottom:1px solid var(--hairline); }
.strip .inner { display:flex; overflow-x:auto; }
.node { flex:0 0 auto; min-width:210px; padding:20px 24px;
  border-right:1px solid var(--hairline); }
.node .name { font-family:var(--display); font-weight:700; font-size:16px;
  line-height:28px; color:var(--ink); }
.node .meta { font-size:12px; color:var(--ink-weak); }
.node.best { box-shadow:inset 0 -3px 0 var(--lime); }

/* transcripts */
.branch { border-top:1px solid var(--hairline); padding-top:24px; margin-top:24px; }
.branch:first-of-type { border-top:0; padding-top:0; margin-top:0; }
.branch .title { display:flex; align-items:baseline; gap:12px; flex-wrap:wrap;
  margin-bottom:4px; }
.branch h3 { font-size:24px; line-height:36px; }
.branch .who { font-size:12px; color:var(--ink-weak); }
.turn { margin-top:12px; }
.bubble { border-radius:8px; padding:16px 20px; font-size:15px; line-height:24px; }
.bubble .label { font-size:12px; font-weight:700; color:var(--ink-weak);
  margin-bottom:4px; }
.bubble.you { background:var(--cream); color:var(--ink); }
.bubble.buyer { background:var(--canvas); border:1px solid var(--hairline); }
.bubble.buyer .score { margin-top:8px; display:flex; align-items:center; gap:8px; }
.obj { margin-top:8px; font-size:13px; line-height:21px; color:var(--ink-muted); }
.memory { margin-top:16px; background:var(--surface); border-radius:8px;
  padding:16px 20px; }
.memory .label { font-size:12px; font-weight:700; color:var(--ink-muted);
  margin-bottom:6px; }
.memory p { font-size:14px; line-height:21px; color:var(--ink-soft);
  white-space:pre-wrap; }

footer { border-top:1px solid var(--hairline); padding:40px 0 64px;
  font-size:14px; line-height:21px; color:var(--ink-weak); }
footer p + p { margin-top:12px; }

@media (max-width:900px) {
  .arc { display:none; }
  .hero h1 { font-size:40px; line-height:50px; }
  .stats .wrap { grid-template-columns:repeat(2,1fr); row-gap:16px; }
  .stat { padding-right:0; }
  .stat + .stat { border-left:0; padding-left:0; }
  .pair { grid-template-columns:1fr; gap:12px; }
  .seam { justify-content:flex-start; padding-left:4px; }
}
"""


def e(value):
    return html.escape(str(value if value is not None else ""))


def chip(bought, extra=""):
    """Score chip: lime when the buyer is close, cream midway, grey when cold."""
    bought = int(bought or 0)
    tone = "lime" if bought >= 55 else "" if bought >= 35 else "grey"
    return "<span class='chip %s %s'>%d%%</span>" % (tone, extra, bought)


def _arc():
    """The decorative protractor: the page's only painted red besides the wordmark."""
    ticks = []
    for i in range(25):
        angle = math.pi - math.pi * i / 24
        long_tick = i % 6 == 0
        inner = 250 - (28 if long_tick else 14)
        ticks.append(
            "<line x1='%.1f' y1='%.1f' x2='%.1f' y2='%.1f'/>"
            % (300 + 250 * math.cos(angle), 290 - 250 * math.sin(angle),
               300 + inner * math.cos(angle), 290 - inner * math.sin(angle)))
    return ("<svg class='arc' viewBox='0 0 600 300' aria-hidden='true'>"
            "<g fill='none' stroke='#ff282d' stroke-width='1.5' "
            "stroke-linecap='round'>"
            "<path d='M50 290 A 250 250 0 0 1 550 290'/>"
            "<path d='M100 290 A 200 200 0 0 1 500 290' opacity='.35'/>"
            + "".join(ticks) + "</g></svg>")


def _branches(data):
    out = []
    for name, entry in data["boxes"].items():
        if "error" in entry:
            continue
        state = entry.get("state", {})
        info = entry.get("info", {})
        transcript = state.get("transcript") or []
        verdict = state.get("verdict") or {}
        out.append({
            "name": name,
            "parent": info.get("parent"),
            "persona": info.get("persona") or state.get("persona") or "number",
            "created": info.get("created", ""),
            "transcript": transcript,
            "verdict": verdict,
            "bought": verdict.get("bought", 0),
            "memory": state.get("memory", ""),
            "personas": entry.get("personas", {}),
        })
    out.sort(key=lambda b: (b["created"], b["name"]))
    return out


def _is_focus(name):
    return bool(re.search(r"-f(target|number|skeptic|champion)$", name or ""))


def _extract_brief(data):
    for entry in (data.get("boxes") or {}).values():
        brief = (entry.get("state") or {}).get("brief")
        if isinstance(brief, dict) and (brief.get("questions") or brief.get("gaps")):
            return brief
    return None


def _brief_section(brief):
    if not brief:
        return ""
    gaps_html = []
    for g in brief.get("gaps") or []:
        gaps_html.append(
            "<div class='cell'><h3>%s</h3>"
            "<p class='obj'>%s</p>"
            "<p class='obj' style='color:#000;margin-top:8px'><strong>Fix:</strong> %s</p></div>"
            % (e(g.get("title")), e(g.get("evidence")), e(g.get("action"))))
    qs_html = []
    for q in brief.get("questions") or []:
        qs_html.append(
            "<div class='cell'><div class='top'><h3>%s</h3>"
            "<span class='chip'>%s</span></div>"
            "<p class='role'>Asked by %s</p>"
            "<p class='obj'>%s</p>"
            "<p class='obj' style='color:#000;margin-top:8px'><strong>Angle:</strong> %s</p></div>"
            % (e(q.get("question")), e(q.get("priority", "high")),
               e(q.get("asked_by", "")), e(q.get("why")), e(q.get("idea"))))
    parts = ["<section><div class='wrap'><div class='head'><h2>Prep brief</h2>"
             "<p class='sub'>%s</p></div>" % e(brief.get("summary", ""))]
    if gaps_html:
        parts.append("<h3 style='font-size:24px;line-height:34px;margin-bottom:12px'>Missing items needing attention</h3>"
                     "<div class='grid' style='margin-bottom:28px'>%s</div>" % "".join(gaps_html))
    if qs_html:
        parts.append("<h3 style='font-size:24px;line-height:34px;margin-bottom:12px'>Questions predicted for this room</h3>"
                     "<div class='grid' style='grid-template-columns:repeat(auto-fit,minmax(340px,1fr))'>%s</div>" % "".join(qs_html))
    parts.append("</div></section>")
    return "".join(parts)


def _compare(branches):
    """Two versions that split from the same saved moment: what changed, and did it work."""
    rows = []
    for branch in branches:
        if not branch["parent"] or _is_focus(branch["name"]):
            continue
        parent = next((b for b in branches if b["name"] == branch["parent"]), None)
        if not parent or branch["persona"] != parent["persona"]:
            continue
        parent_turns = parent["transcript"]
        fork_turns = branch["transcript"]
        index = 0
        while (index < len(parent_turns) and index < len(fork_turns)
               and parent_turns[index].get("you") == fork_turns[index].get("you")):
            index += 1
        if index >= len(parent_turns) or index >= len(fork_turns):
            continue
        rows.append({
            "branch": branch["name"],
            "parent": parent["name"],
            "turn": index + 1,
            "objection": parent_turns[index].get("objection", ""),
            "old_answer": parent_turns[index].get("you", ""),
            "old_reply": parent_turns[index].get("buyer", ""),
            "old_bought": parent_turns[index].get("bought", 0),
            "new_answer": fork_turns[index].get("you", ""),
            "new_reply": fork_turns[index].get("buyer", ""),
            "new_bought": fork_turns[index].get("bought", 0),
        })
    return rows


def _lineage(branches):
    best = max(branches, key=lambda b: b["bought"], default=None)
    nodes = []
    for branch in branches:
        classes = "node" + (" best" if best and branch["name"] == best["name"] else "")
        nodes.append(
            "<div class='%s'><div class='name'>%s</div>"
            "<div class='meta'>%s · from %s</div></div>"
            % (classes, e(branch["name"]), e(branch["persona"]),
               e(branch["parent"] or "root")))
    return "<div class='strip'><div class='inner'>%s</div></div>" % "".join(nodes)


def _band(compare):
    if not compare:
        return ""
    panels = []
    for row in compare:
        delta = row["new_bought"] - row["old_bought"]
        panels.append(
            "<div class='pair'>"
            "<div class='panel lost'>"
            "<span class='label'>the answer that lost the buyer</span>"
            "<p class='said'>%s</p><p class='back'>%s</p>"
            "<div class='footer'><span class='score'>%d%%</span>"
            "<span class='label'>%s</span></div></div>"
            "<div class='seam'><span class='delta'>%+d</span></div>"
            "<div class='panel won'>"
            "<span class='label'>after the rewind</span>"
            "<p class='said'>%s</p><p class='back'>%s</p>"
            "<div class='footer'>%s<span class='label'>same buyer, "
            "remembering less</span></div></div></div>"
            % (e(row["old_answer"]), e(row["old_reply"]),
               row["old_bought"], e(row["objection"]), delta,
               e(row["new_answer"]), e(row["new_reply"]),
               chip(row["new_bought"])))
    gain = max(row["new_bought"] - row["old_bought"] for row in compare)
    return (
        "<section class='band'><div class='inner'>"
        "<div class='head'><div><h2>What the rewind changed</h2>"
        "<p class='sub'>Two versions, one save point, the same evaluator on both sides. "
        "The only variable is the answer you replaced.</p></div>"
        "<span class='chip lime'>rewind gain %+d</span></div>"
        "%s</div></section>" % (gain, "".join(panels)))


def _focus(focus):
    if not focus:
        return ""
    cells = []
    for branch in sorted(focus, key=lambda b: -b["bought"]):
        persona = branch["personas"].get(branch["persona"], {})
        cells.append(
            "<div class='cell'><div class='top'><div><h3>%s</h3>"
            "<div class='role'>%s</div></div>%s</div>"
            "<p class='obj'>%s</p></div>"
            % (e(persona.get("name", branch["persona"])),
               e(persona.get("role", "")), chip(branch["bought"]),
               e(branch["verdict"].get("objection", ""))))
    return (
        "<section><div class='wrap'><div class='head'>"
        "<h2>One answer, three buyers</h2>"
        "<p class='sub'>Each evaluator started from the same save point and never saw the "
        "others. The spread is the useful part: it tells you which room your answer "
        "actually works in.</p></div>"
        "<div class='grid'>%s</div></div></section>" % "".join(cells))


def _transcripts(branches):
    parts = ["<section><div class='wrap'><div class='head'><h2>The room</h2>"
             "<p class='sub'>Full transcripts, exactly as each branch holds them. "
             "A branch that was abandoned stops where it stopped.</p></div>"]
    for branch in branches:
        persona = branch["personas"].get(branch["persona"], {})
        parts.append("<div class='branch'><div class='title'><h3>%s</h3>%s"
                     "<span class='who'>%s · %s</span></div>"
                     % (e(branch["name"]), chip(branch["bought"]),
                        e(persona.get("name", branch["persona"])),
                        e(persona.get("role", ""))))
        if not branch["transcript"]:
            parts.append("<p class='obj'>No turns on this branch.</p></div>")
            continue
        for turn in branch["transcript"]:
            parts.append(
                "<div class='turn'><div class='bubble you'>"
                "<div class='label'>you · turn %s</div>%s</div>"
                "<div class='bubble buyer'><div class='label'>%s · %s</div>%s"
                "<div class='score'>%s</div>"
                % (e(turn.get("turn")), e(turn.get("you")),
                   e(turn.get("buyer_name", "buyer")), e(turn.get("stance", "")),
                   e(turn.get("buyer")), chip(turn.get("bought", 0))))
            if turn.get("objection"):
                parts.append("<div class='obj'>still unconvinced: %s</div>"
                             % e(turn["objection"]))
            parts.append("</div></div>")
        if branch["memory"].strip():
            parts.append("<div class='memory'><div class='label'>what this buyer "
                         "wrote down</div><p>%s</p></div>"
                         % e(branch["memory"].strip()))
        parts.append("</div>")
    parts.append("</div></section>")
    return "".join(parts)


def render(data, out_path):
    branches = _branches(data)
    offer = data.get("offer") or {}
    compare = _compare(branches)
    turns = sum(len(b["transcript"]) for b in branches)
    best = max(branches, key=lambda b: b["bought"], default=None)
    gains = [row["new_bought"] - row["old_bought"] for row in compare]
    recovery = max(gains) if gains else 0
    focus = [b for b in branches if _is_focus(b["name"])]
    product = offer.get("product") or "Pitch session"
    title = "%s — practice report" % product

    parts = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>",
             "<meta name='viewport' content='width=device-width,initial-scale=1'>",
             "<title>%s</title>" % e(title),
             "<meta name='description' content='Pitch practice report: %d branches, "
             "%d turns, rewind gain %+d.'>" % (len(branches), turns, recovery),
             "<link rel='preconnect' href='https://fonts.googleapis.com'>",
             "<link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>",
             "<link rel='stylesheet' href='https://fonts.googleapis.com/css2?"
             "family=Inter:opsz,wght@14..32,400..700&family=Space+Grotesk:wght@500;700"
             "&display=swap'>",
             "<style>%s</style></head><body>" % CSS]

    parts.append("<div class='nav'><div class='wrap'><span class='wordmark'>"
                 "Practice report</span><span class='nav-meta'>"
                 "<code>%s</code></span></div></div>" % e(data["session"]))

    parts.append("<div class='hero'>%s<div class='wrap'>" % _arc())
    parts.append("<p class='kicker'>Practice report · %s</p>" % e(data["session"]))
    parts.append("<h1>%s</h1>" % e(product))
    target_desc = offer.get("target_person") or offer.get("buyer", "")
    verb = "Preparing for" if offer.get("mode") == "interview" else "Pitching to"
    parts.append("<p class='lead'>%s %s. Every retry below is a separate version of the same practice session, restored to "
                 "the moment before the answer you took back.</p>" % (verb, e(target_desc)))
    parts.append("</div></div>")

    parts.append("<div class='stats'><div class='wrap'>")
    parts.append("<div class='stat'><div class='k'>versions</div>"
                 "<div class='v'>%d</div><div class='n'>one saved path each</div></div>"
                 % len(branches))
    parts.append("<div class='stat'><div class='k'>turns</div>"
                 "<div class='v'>%d</div><div class='n'>answers on record</div></div>"
                 % turns)
    if best:
        parts.append("<div class='stat'><div class='k'>most convinced</div>"
                     "<div class='v'>%d%%</div><div class='n'>%s</div></div>"
                     % (best["bought"], e(best["persona"])))
    if compare:
        parts.append("<div class='stat'><div class='k'>rewind gain</div>"
                     "<div class='v'>%+d</div><div class='n'>best retry minus the "
                     "answer it replaced</div></div>" % recovery)
    parts.append("</div></div>")

    parts.append(_band(compare))
    parts.append(_focus(focus))
    parts.append(_brief_section(_extract_brief(data)))

    kind_label = {
        "archil": "hosted practice space",
        "docker": "local computer setup",
        "http": "your own connection",
        "local": "local snapshot branch",
    }.get(data.get("kind"), "private practice space")
    parts.append("<section><div class='wrap'><div class='head'><h2>The lineage</h2>"
                 "<p class='sub'>Separate %s versions. Rewinding restores the save point "
                 "from before the answer you took back; a focus group creates one version "
                 "per evaluator from the same save point.</p></div></div>%s</section>"
                 % (e(kind_label), _lineage(branches)))

    parts.append(_transcripts(branches))

    parts.append("<footer><div class='wrap'>"
                 "<p>Every version above is a separate saved practice space (%s): the evaluator's "
                 "transcript and private notes live with that version. Nothing from an abandoned attempt "
                 "crosses into the retry.</p>"
                 "<p>Simulated evaluators are practice partners, not market research. "
                 "Session %s · generated %s</p></div></footer>"
                 % (e(kind_label), e(data["session"]), e(data.get("generated_at", ""))))
    parts.append("</body></html>")

    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts))
    return out


def scorecard(data, out_path):
    branches = _branches(data)
    offer = data.get("offer") or {}
    lines = ["# %s — practice scorecard" % (offer.get("product") or "Pitch session"), "",
             "Session `%s` · %d branches" % (data["session"], len(branches)), ""]
    brief = _extract_brief(data)
    if brief:
        if brief.get("gaps"):
            lines.append("## Missing items needing attention")
            for g in brief["gaps"]:
                lines.append("- **%s**: %s -> _Fix:_ %s" % (g.get("title", ""), g.get("evidence", ""), g.get("action", "")))
            lines.append("")
        if brief.get("questions"):
            lines.append("## Predicted questions")
            for q in brief["questions"]:
                lines.append("- **%s** (%s) — %s" % (q.get("question", ""), q.get("asked_by", ""), q.get("idea", "")))
            lines.append("")
    for branch in branches:
        persona = branch["personas"].get(branch["persona"], {})
        lines.append("## %s (%s)" % (persona.get("name", branch["persona"]),
                                     persona.get("role", "")))
        lines.append("*branch `%s` · final likelihood %d%% · %s*"
                     % (branch["name"], branch["bought"],
                        branch["verdict"].get("stance", "")))
        lines.append("")
        if not branch["transcript"]:
            lines.append("_no turns_")
            lines.append("")
            continue
        for turn in branch["transcript"]:
            lines.append("> **you:** %s" % turn.get("you", ""))
            lines.append(">")
            lines.append("> **%s:** %s" % (turn.get("buyer_name", "buyer"),
                                           turn.get("buyer", "")))
            if turn.get("objection"):
                lines.append(">")
                lines.append("> _unconvinced: %s_" % turn["objection"])
            lines.append("")
        if branch["memory"].strip():
            lines.append("**What the buyer wrote down**")
            lines.append("")
            lines.append("```")
            lines.append(branch["memory"].strip())
            lines.append("```")
            lines.append("")
    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    return out


def summary(data):
    branches = _branches(data)
    compare = _compare(branches)
    return {
        "session": data["session"],
        "branches": len(branches),
        "turns": sum(len(b["transcript"]) for b in branches),
        "best": max((b["bought"] for b in branches), default=0),
        "rewinds": len(compare),
        "rewind_gain": max((r["new_bought"] - r["old_bought"] for r in compare), default=0),
    }


if __name__ == "__main__":
    import sys
    payload = json.loads(open(sys.argv[1]).read())
    print(render(payload, sys.argv[2]))
