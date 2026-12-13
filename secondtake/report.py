"""Report: the artifact a coach or a founder actually keeps."""
from __future__ import annotations

import html
import json
import pathlib

DIM = "#6b7280"
INK = "#111827"
LINE = "#e5e7eb"

CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin:0; background:#fbfaf8; color:#111827;
  font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif; }
.wrap { max-width: 960px; margin: 0 auto; padding: 56px 28px 96px; }
h1 { font-size: 30px; letter-spacing:-0.02em; margin: 0 0 6px; }
h2 { font-size: 15px; text-transform: uppercase; letter-spacing:0.08em;
  color:#6b7280; margin: 48px 0 12px; font-weight:600; }
.sub { color:#6b7280; margin:0 0 28px; }
.hero { display:flex; gap:28px; flex-wrap:wrap; border-top:2px solid #111827;
  border-bottom:1px solid #e5e7eb; padding:20px 0; }
.hero div { min-width:130px; }
.hero .k { font-size:11px; text-transform:uppercase; letter-spacing:.09em; color:#6b7280; }
.hero .v { font-size:26px; font-weight:600; letter-spacing:-0.02em; font-variant-numeric: tabular-nums; }
pre.tree { background:#111827; color:#e5e7eb; padding:16px 18px; border-radius:8px;
  font:12.5px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace; overflow-x:auto; }
table { width:100%; border-collapse:collapse; font-size:14px; }
th { text-align:left; font-size:11px; text-transform:uppercase; letter-spacing:.08em;
  color:#6b7280; border-bottom:1px solid #e5e7eb; padding:8px 10px 8px 0; font-weight:600; }
td { border-bottom:1px solid #f1f1ef; padding:9px 10px 9px 0; vertical-align:top; }
.bar { display:inline-block; font-family: ui-monospace, monospace; letter-spacing:1px; }
.card { border:1px solid #e5e7eb; border-radius:10px; background:#fff;
  padding:18px 20px; margin:12px 0; }
.card.you { border-left:3px solid #9ca3af; }
.card.buyer { border-left:3px solid #111827; }
.who { font-size:12px; text-transform:uppercase; letter-spacing:.08em; color:#6b7280; margin-bottom:4px; }
.obj { color:#b91c1c; font-size:13px; margin-top:6px; }
.note { font-size:13px; color:#6b7280; }
.diff td.old { background:#fef2f2; }
.diff td.new { background:#f0fdf4; }
footer { margin-top:64px; border-top:1px solid #e5e7eb; padding-top:16px;
  color:#6b7280; font-size:12.5px; }
code { font-family: ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12.5px;
  background:#f3f4f6; padding:1px 5px; border-radius:4px; }
"""


def e(value):
    return html.escape(str(value if value is not None else ""))


def bar(bought):
    filled = int(round((bought or 0) / 10))
    return "█" * filled + "·" * (10 - filled)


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


def _tree(data, branches):
    children = {}
    for branch in branches:
        children.setdefault(branch["parent"], []).append(branch)
    active = None
    lines = []

    def walk(node, prefix=""):
        info = node["info"] if isinstance(node, dict) and "info" in node else {}
        label = node["name"]
        mark = "*" if len(lines) == 0 else " "
        lines.append("%s%s %-28s %-9s bought %3d%%" % (
            prefix, mark, label, node["persona"], node["bought"]))
        kids = children.get(label, [])
        for index, kid in enumerate(kids):
            walk(kid, prefix + ("   " if index == len(kids) - 1 else "│  "))

    for root in children.get(None, []):
        walk(root)
    return "\n".join(lines)


def _compare(branches):
    """Two branches that forked from the same state: what changed, and did it work."""
    rows = []
    for branch in branches:
        if not branch["parent"] or "-f" in branch["name"]:
            continue
        parent = next((b for b in branches if b["name"] == branch["parent"]), None)
        if not parent:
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


def render(data, out_path):
    branches = _branches(data)
    offer = data.get("offer") or {}
    compare = _compare(branches)
    turns = sum(len(b["transcript"]) for b in branches)
    best = max(branches, key=lambda b: b["bought"], default=None)
    gains = [row["new_bought"] - row["old_bought"] for row in compare]
    recovery = max(gains) if gains else 0

    parts = []
    parts.append("<!doctype html><html><head><meta charset='utf-8'>")
    parts.append("<title>Second Take — %s</title><style>%s</style></head><body><div class='wrap'>"
                 % (e(data["session"]), CSS))
    parts.append("<h1>%s</h1>" % e(offer.get("product", "Pitch session")))
    parts.append("<p class='sub'>%s · session <code>%s</code> · every retry is a forked branch "
                 "of the same sandbox</p>" % (e(offer.get("buyer", "")), e(data["session"])))

    parts.append("<div class='hero'>")
    parts.append("<div><div class='k'>branches</div><div class='v'>%d</div></div>" % len(branches))
    parts.append("<div><div class='k'>turns</div><div class='v'>%d</div></div>" % turns)
    if best:
        parts.append("<div><div class='k'>most convinced</div><div class='v'>%d%%</div>"
                     "<div class='note'>%s</div></div>"
                     % (best["bought"], e(best["persona"])))
    if compare:
        parts.append("<div><div class='k'>rewind gain</div><div class='v'>%+d</div>"
                     "<div class='note'>best retry minus the answer it replaced</div></div>"
                     % recovery)
    parts.append("</div>")

    parts.append("<h2>The tree</h2><pre class='tree'>%s</pre>" % e(_tree(data, branches)))

    if compare:
        parts.append("<h2>What the rewind changed</h2>")
        parts.append("<table class='diff'><tr><th>turn</th><th>the answer that lost the buyer</th>"
                     "<th>the answer you rewound to</th><th>effect</th></tr>")
        for row in compare:
            delta = row["new_bought"] - row["old_bought"]
            parts.append(
                "<tr><td>%d<br><span class='note'>%s → %s</span></td>"
                "<td class='old'><b>%s</b><div class='note'>%s</div>"
                "<div class='bar'>%s %d%%</div></td>"
                "<td class='new'><b>%s</b><div class='note'>%s</div>"
                "<div class='bar'>%s %d%%</div></td>"
                "<td><b>%+d</b><div class='note'>%s</div></td></tr>"
                % (row["turn"], e(row["parent"]), e(row["branch"]),
                   e(row["old_answer"]), e(row["old_reply"]), bar(row["old_bought"]),
                   row["old_bought"], e(row["new_answer"]), e(row["new_reply"]),
                   bar(row["new_bought"]), row["new_bought"], delta,
                   e(row["objection"])))
        parts.append("</table>")

    focus = [b for b in branches if "-f" in b["name"]]
    if focus:
        parts.append("<h2>Focus group</h2><p class='sub'>One answer, three buyers, three "
                     "branches forked from the same checkpoint.</p>")
        parts.append("<table><tr><th>buyer</th><th>bought</th><th>their objection</th></tr>")
        for branch in sorted(focus, key=lambda b: -b["bought"]):
            persona = branch["personas"].get(branch["persona"], {})
            parts.append("<tr><td>%s<br><span class='note'>%s</span></td>"
                         "<td class='bar'>%s %d%%</td><td>%s</td></tr>"
                         % (e(persona.get("name", branch["persona"])),
                            e(persona.get("role", "")), bar(branch["bought"]),
                            branch["bought"], e(branch["verdict"].get("objection", ""))))
        parts.append("</table>")

    for branch in branches:
        persona = branch["personas"].get(branch["persona"], {})
        parts.append("<h2>%s · %s</h2>" % (e(branch["name"]),
                                           e(persona.get("name", branch["persona"]))))
        if not branch["transcript"]:
            parts.append("<p class='note'>No turns on this branch.</p>")
            continue
        for turn in branch["transcript"]:
            parts.append("<div class='card you'><div class='who'>you · turn %s</div>%s</div>"
                         % (e(turn.get("turn")), e(turn.get("you"))))
            parts.append("<div class='card buyer'><div class='who'>%s · %s</div>%s"
                         "<div class='bar'>%s %d%%</div>"
                         % (e(turn.get("buyer_name", "buyer")), e(turn.get("stance", "")),
                            e(turn.get("buyer")), bar(turn.get("bought", 0)),
                            turn.get("bought", 0)))
            if turn.get("objection"):
                parts.append("<div class='obj'>still unconvinced: %s</div>"
                             % e(turn["objection"]))
            parts.append("</div>")
        if branch["memory"].strip():
            parts.append("<div class='card'><div class='who'>what this buyer wrote down</div>"
                         "<pre class='note'>%s</pre></div>" % e(branch["memory"].strip()))

    parts.append("<footer>Every branch above is a forked Archil sandbox: the buyer's transcript, "
                 "its private notes and the model call that produced each reply all live inside "
                 "that branch. Rewinding forks the checkpoint taken before the answer you want "
                 "to take back, so the buyer remembers exactly what it remembered then — "
                 "nothing from the attempt you abandoned.<br><br>"
                 "Simulated buyers are practice partners, not market research. "
                 "Session %s · generated %s</footer>"
                 % (e(data["session"]), e(data.get("generated_at", ""))))
    parts.append("</div></body></html>")

    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts))
    return out


def scorecard(data, out_path):
    branches = _branches(data)
    offer = data.get("offer") or {}
    lines = ["# %s — practice scorecard" % offer.get("product", "Pitch session"), "",
             "Session `%s` · %d branches" % (data["session"], len(branches)), ""]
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
