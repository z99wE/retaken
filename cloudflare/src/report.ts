import type { Brief, Persona, ReportData, TranscriptEntry, Verdict } from "./types.js";

const REPORT_CSS = `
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
.nav { background:var(--canvas); border-bottom:1px solid var(--hairline); }
.nav .wrap { display:flex; align-items:center; justify-content:space-between;
  height:64px; padding-top:16px; padding-bottom:16px; gap:16px; }
.wordmark { font-family:var(--display); font-weight:700; font-size:20px;
  line-height:30px; color:var(--red); letter-spacing:-0.01em; }
.nav-meta { font-size:14px; color:var(--ink-weak); }
.hero { position:relative; overflow:hidden; padding:64px 0 56px; }
.hero h1 { font-size:48px; line-height:60px; max-width:780px; }
.hero .lead { margin-top:16px; max-width:600px; font-size:16px; line-height:24px;
  color:var(--ink); }
.hero .kicker { font-size:14px; font-weight:700; color:var(--ink-muted); margin-bottom:12px; }
.arc { position:absolute; top:-48px; right:-50px; width:620px; height:310px;
  pointer-events:none;
  -webkit-mask-image:linear-gradient(to right,transparent 0,transparent 18%,#000 58%);
  mask-image:linear-gradient(to right,transparent 0,transparent 18%,#000 58%); }
.stats { border-top:2px solid var(--ink); border-bottom:1px solid var(--hairline);
  padding:0; }
.stats .wrap { display:grid; grid-template-columns:repeat(4,1fr);
  padding-top:20px; padding-bottom:20px; }
.stat { padding-right:24px; }
.stat + .stat { padding-left:24px; border-left:1px solid var(--hairline); }
.stat .k { font-size:12px; font-weight:700; color:var(--ink-weak); }
.stat .v { font:400 36px/54px var(--body); letter-spacing:0; }
.stat .n { font-size:12px; color:var(--ink-weak); }
.head { margin-bottom:20px; }
.head h2 { font-size:40px; line-height:50px; }
.head .sub { margin-top:8px; font-size:16px; line-height:24px; color:var(--ink);
  max-width:640px; }
.chip { display:inline-flex; align-items:center; height:28px; padding:0 8px;
  border-radius:8px; font:700 12px/1 var(--body); background:var(--cream);
  color:var(--ink); font-variant-numeric:tabular-nums; white-space:nowrap; }
.chip.lime { background:var(--lime); }
.chip.bright { background:var(--lime-bright); }
.chip.grey { background:var(--surface); }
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
.strip { border-top:1px solid var(--ink); border-bottom:1px solid var(--hairline); }
.strip .inner { display:flex; overflow-x:auto; }
.node { flex:0 0 auto; min-width:210px; padding:20px 24px;
  border-right:1px solid var(--hairline); }
.node .name { font-family:var(--display); font-weight:700; font-size:16px;
  line-height:28px; color:var(--ink); }
.node .meta { font-size:12px; color:var(--ink-weak); }
.node.best { box-shadow:inset 0 -3px 0 var(--lime); }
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
`;

interface NormalizedBranch {
  name: string;
  parent: string | null;
  persona: string;
  created: string;
  transcript: TranscriptEntry[];
  verdict: Verdict;
  bought: number;
  memory: string;
  personas: Record<string, Persona>;
}

interface CompareRow {
  branch: string;
  parent: string;
  turn: number;
  objection: string;
  old_answer: string;
  old_reply: string;
  old_bought: number;
  new_answer: string;
  new_reply: string;
  new_bought: number;
}

function esc(value: unknown): string {
  return String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] || c
  ));
}

function signed(n: number): string {
  return n >= 0 ? `+${n}` : `${n}`;
}

function chip(bought: number, extra = ""): string {
  const n = Math.round(Number(bought || 0));
  const tone = n >= 55 ? "lime" : n >= 35 ? "" : "grey";
  return `<span class='chip ${tone} ${extra}'>${n}%</span>`;
}

function protractorArc(): string {
  const ticks: string[] = [];
  for (let i = 0; i < 25; i++) {
    const angle = Math.PI - (Math.PI * i) / 24;
    const longTick = i % 6 === 0;
    const inner = 250 - (longTick ? 28 : 14);
    ticks.push(
      `<line x1='${(300 + 250 * Math.cos(angle)).toFixed(1)}' y1='${(290 - 250 * Math.sin(angle)).toFixed(1)}' x2='${(300 + inner * Math.cos(angle)).toFixed(1)}' y2='${(290 - inner * Math.sin(angle)).toFixed(1)}'/>`,
    );
  }
  return `<svg class='arc' viewBox='0 0 600 300' aria-hidden='true'><g fill='none' stroke='#ff282d' stroke-width='1.5' stroke-linecap='round'><path d='M50 290 A 250 250 0 0 1 550 290'/><path d='M100 290 A 200 200 0 0 1 500 290' opacity='.35'/>${ticks.join("")}</g></svg>`;
}

function isFocusBranch(name: string): boolean {
  return /-f(target|number|skeptic|champion)$/.test(name || "");
}

function extractBranches(data: ReportData): NormalizedBranch[] {
  const out: NormalizedBranch[] = [];
  for (const [name, entry] of Object.entries(data.boxes || {})) {
    if (entry.error) continue;
    const st = (entry.state || {}) as Record<string, unknown>;
    const info = entry.info || { id: name, parent: null, persona: "number", created: "", label: name };
    const transcript = (Array.isArray(st.transcript) ? st.transcript : []) as TranscriptEntry[];
    const verdict = ((st.verdict && typeof st.verdict === "object" ? st.verdict : {}) as Verdict);
    out.push({
      name,
      parent: info.parent ?? null,
      persona: info.persona || String(st.persona || "number"),
      created: info.created || "",
      transcript,
      verdict,
      bought: Number(verdict.bought || 0),
      memory: String(st.memory || ""),
      personas: entry.personas || {},
    });
  }
  out.sort((a, b) => (a.created < b.created ? -1 : a.created > b.created ? 1 : a.name.localeCompare(b.name)));
  return out;
}

function extractBrief(data: ReportData): Brief | null {
  for (const entry of Object.values(data.boxes || {})) {
    const brief = (entry.state as Record<string, unknown> | undefined)?.brief as Brief | undefined;
    if (brief && typeof brief === "object" && ((brief.questions || []).length || (brief.gaps || []).length)) {
      return brief;
    }
  }
  return null;
}

function computeCompare(branches: NormalizedBranch[]): CompareRow[] {
  const rows: CompareRow[] = [];
  for (const branch of branches) {
    if (!branch.parent || isFocusBranch(branch.name)) continue;
    const parent = branches.find((b) => b.name === branch.parent);
    if (!parent || branch.persona !== parent.persona) continue;
    let index = 0;
    while (
      index < parent.transcript.length &&
      index < branch.transcript.length &&
      parent.transcript[index].you === branch.transcript[index].you
    ) {
      index++;
    }
    if (index >= parent.transcript.length || index >= branch.transcript.length) continue;
    rows.push({
      branch: branch.name,
      parent: parent.name,
      turn: index + 1,
      objection: parent.transcript[index].objection || "",
      old_answer: parent.transcript[index].you || "",
      old_reply: parent.transcript[index].buyer || "",
      old_bought: Number(parent.transcript[index].bought || 0),
      new_answer: branch.transcript[index].you || "",
      new_reply: branch.transcript[index].buyer || "",
      new_bought: Number(branch.transcript[index].bought || 0),
    });
  }
  return rows;
}

export function renderReportHtml(data: ReportData): string {
  const branches = extractBranches(data);
  const offer = data.offer;
  const compare = computeCompare(branches);
  const turns = branches.reduce((acc, b) => acc + b.transcript.length, 0);
  const best = branches.reduce<NormalizedBranch | null>((acc, b) => (!acc || b.bought > acc.bought ? b : acc), null);
  const gains = compare.map((r) => r.new_bought - r.old_bought);
  const recovery = gains.length ? Math.max(...gains) : 0;
  const focus = branches.filter((b) => isFocusBranch(b.name));
  const product = offer?.product || "Pitch session";
  const title = product.toLowerCase().includes("retaken") ? `${product} — practice report` : `${product} — Retaken`;
  const targetDesc = offer?.target_person || offer?.buyer || "";
  const verb = offer?.mode === "interview" ? "Preparing for" : "Pitching to";

  const parts: string[] = [
    "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
    "<meta name='viewport' content='width=device-width,initial-scale=1'>",
    `<title>${esc(title)}</title>`,
    `<meta name='description' content='Pitch practice report: ${branches.length} branches, ${turns} turns, rewind gain ${signed(recovery)}.'>`,
    "<link rel='preconnect' href='https://fonts.googleapis.com'>",
    "<link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>",
    "<link rel='stylesheet' href='https://fonts.googleapis.com/css2?family=Inter:opsz,wght@14..32,400..700&family=Space+Grotesk:wght@500;700&display=swap'>",
    `<style>${REPORT_CSS}</style></head><body>`,
    `<div class='nav'><div class='wrap'><span class='wordmark'>Retaken</span><span class='nav-meta'>practice report · <code>${esc(data.session)}</code></span></div></div>`,
    `<div class='hero'>${protractorArc()}<div class='wrap'><p class='kicker'>Practice report · ${esc(data.session)}</p><h1>${esc(product)}</h1><p class='lead'>${verb} ${esc(targetDesc)}. Every retry below is a forked branch of the same sandbox, taken from the checkpoint the evaluator existed in before you answered.</p></div></div>`,
    "<div class='stats'><div class='wrap'>",
    `<div class='stat'><div class='k'>branches</div><div class='v'>${branches.length}</div><div class='n'>one sandbox each</div></div>`,
    `<div class='stat'><div class='k'>turns</div><div class='v'>${turns}</div><div class='n'>answers on record</div></div>`,
  ];

  if (best) {
    parts.push(`<div class='stat'><div class='k'>most convinced</div><div class='v'>${best.bought}%</div><div class='n'>${esc(best.persona)}</div></div>`);
  }
  if (compare.length) {
    parts.push(`<div class='stat'><div class='k'>rewind gain</div><div class='v'>${signed(recovery)}</div><div class='n'>best retry minus the answer it replaced</div></div>`);
  }
  parts.push("</div></div>");

  if (compare.length) {
    const panels = compare
      .map(
        (row) =>
          `<div class='pair'><div class='panel lost'><span class='label'>the answer that lost the buyer</span><p class='said'>${esc(row.old_answer)}</p><p class='back'>${esc(row.old_reply)}</p><div class='footer'><span class='score'>${row.old_bought}%</span><span class='label'>${esc(row.objection)}</span></div></div><div class='seam'><span class='delta'>${signed(row.new_bought - row.old_bought)}</span></div><div class='panel won'><span class='label'>after the rewind</span><p class='said'>${esc(row.new_answer)}</p><p class='back'>${esc(row.new_reply)}</p><div class='footer'>${chip(row.new_bought)}<span class='label'>same buyer, remembering less</span></div></div></div>`,
      )
      .join("");
    parts.push(
      `<section class='band'><div class='inner'><div class='head'><div><h2>What the rewind changed</h2><p class='sub'>Two branches, one checkpoint, the same buyer on both sides. The only variable is the answer you replaced.</p></div><span class='chip lime'>rewind gain ${signed(recovery)}</span></div>${panels}</div></section>`,
    );
  }

  if (focus.length) {
    const cells = [...focus]
      .sort((a, b) => b.bought - a.bought)
      .map((branch) => {
        const persona = branch.personas[branch.persona] || ({} as Partial<Persona>);
        return `<div class='cell'><div class='top'><div><h3>${esc(persona.name || branch.persona)}</h3><div class='role'>${esc(persona.role || "")}</div></div>${chip(branch.bought)}</div><p class='obj'>${esc(branch.verdict.objection || "")}</p></div>`;
      })
      .join("");
    parts.push(
      `<section><div class='wrap'><div class='head'><h2>One answer, three buyers</h2><p class='sub'>Each buyer forked from the same checkpoint and never saw the others. The spread is the useful part: it tells you which room your answer actually works in.</p></div><div class='grid'>${cells}</div></div></section>`,
    );
  }

  const brief = extractBrief(data);
  if (brief) {
    parts.push(`<section><div class='wrap'><div class='head'><h2>Prep brief from the micro-VM</h2><p class='sub'>${esc(brief.summary || "")}</p></div>`);
    if (brief.gaps?.length) {
      const gapsHtml = brief.gaps
        .map(
          (g) =>
            `<div class='cell'><h3>${esc(g.title)}</h3><p class='obj'>${esc(g.evidence)}</p><p class='obj' style='color:#000;margin-top:8px'><strong>Fix:</strong> ${esc(g.action)}</p></div>`,
        )
        .join("");
      parts.push(`<h3 style='font-size:24px;line-height:34px;margin-bottom:12px'>Missing items needing attention</h3><div class='grid' style='margin-bottom:28px'>${gapsHtml}</div>`);
    }
    if (brief.questions?.length) {
      const qsHtml = brief.questions
        .map(
          (q) =>
            `<div class='cell'><div class='top'><h3>${esc(q.question)}</h3><span class='chip'>${esc(q.priority || "high")}</span></div><p class='role'>Asked by ${esc(q.asked_by || "")}</p><p class='obj'>${esc(q.why)}</p><p class='obj' style='color:#000;margin-top:8px'><strong>Angle:</strong> ${esc(q.idea)}</p></div>`,
        )
        .join("");
      parts.push(`<h3 style='font-size:24px;line-height:34px;margin-bottom:12px'>Questions predicted for this room</h3><div class='grid' style='grid-template-columns:repeat(auto-fit,minmax(340px,1fr))'>${qsHtml}</div>`);
    }
    parts.push("</div></section>");
  }

  const kindLabel =
    data.kind === "archil"
      ? "Archil micro-VM"
      : data.kind === "docker"
        ? "Docker container"
        : data.kind === "http"
          ? "HTTP VM adapter"
          : data.kind === "local"
            ? "local snapshot branch"
            : "isolated sandbox";

  const lineageNodes = branches
    .map(
      (b) =>
        `<div class='node${best && b.name === best.name ? " best" : ""}'><div class='name'>${esc(b.name)}</div><div class='meta'>${esc(b.persona)} · from ${esc(b.parent || "root")}</div></div>`,
    )
    .join("");

  parts.push(
    `<section><div class='wrap'><div class='head'><h2>The lineage</h2><p class='sub'>Isolated ${esc(kindLabel)} branches. Rewinding forks the checkpoint taken before the answer you took back; a focus group forks one checkpoint once per evaluator.</p></div></div><div class='strip'><div class='inner'>${lineageNodes}</div></div></section>`,
  );

  const branchSections = branches
    .map((branch) => {
      const persona = branch.personas[branch.persona] || ({} as Partial<Persona>);
      let html = `<div class='branch'><div class='title'><h3>${esc(branch.name)}</h3>${chip(branch.bought)}<span class='who'>${esc(persona.name || branch.persona)} · ${esc(persona.role || "")}</span></div>`;
      if (!branch.transcript.length) {
        return `${html}<p class='obj'>No turns on this branch.</p></div>`;
      }
      for (const turn of branch.transcript) {
        html += `<div class='turn'><div class='bubble you'><div class='label'>you · turn ${esc(turn.turn)}</div>${esc(turn.you)}</div><div class='bubble buyer'><div class='label'>${esc(turn.buyer_name || "buyer")} · ${esc(turn.stance || "")}</div>${esc(turn.buyer)}<div class='score'>${chip(turn.bought || 0)}`;
        if (turn.objection) {
          html += `<div class='obj'>still unconvinced: ${esc(turn.objection)}</div>`;
        }
        html += "</div></div></div>";
      }
      if (branch.memory.trim()) {
        html += `<div class='memory'><div class='label'>what this buyer wrote down</div><p>${esc(branch.memory.trim())}</p></div>`;
      }
      return `${html}</div>`;
    })
    .join("");

  parts.push(`<section><div class='wrap'><div class='head'><h2>The room</h2><p class='sub'>Full transcripts, exactly as each branch holds them. A branch that was abandoned stops where it stopped.</p></div>${branchSections}</div></section>`);

  parts.push(
    `<footer><div class='wrap'><p>Every branch above is a separate forked environment (${esc(kindLabel)}): the evaluator's transcript, its private notes and the model call that produced each reply all live inside that branch. Nothing from an abandoned attempt crosses into the retry.</p><p>Simulated evaluators are practice partners, not market research. Session ${esc(data.session)} · generated ${esc(data.generated_at || "")}</p></div></footer></body></html>`,
  );

  return parts.join("\n");
}

export function renderScorecardMd(data: ReportData): string {
  const branches = extractBranches(data);
  const offer = data.offer;
  const lines: string[] = [
    `# ${offer?.product || "Pitch session"} — practice scorecard`,
    "",
    `Session \`${data.session}\` · ${branches.length} branches`,
    "",
  ];
  const brief = extractBrief(data);
  if (brief) {
    if (brief.gaps?.length) {
      lines.push("## Missing items needing attention");
      for (const g of brief.gaps) {
        lines.push(`- **${g.title || ""}**: ${g.evidence || ""} -> _Fix:_ ${g.action || ""}`);
      }
      lines.push("");
    }
    if (brief.questions?.length) {
      lines.push("## Predicted questions");
      for (const q of brief.questions) {
        lines.push(`- **${q.question || ""}** (${q.asked_by || ""}) — ${q.idea || ""}`);
      }
      lines.push("");
    }
  }
  for (const branch of branches) {
    const persona = branch.personas[branch.persona] || ({} as Partial<Persona>);
    lines.push(`## ${persona.name || branch.persona} (${persona.role || ""})`);
    lines.push(`*branch \`${branch.name}\` · final likelihood ${branch.bought}% · ${branch.verdict.stance || ""}*`, "");
    if (!branch.transcript.length) {
      lines.push("_no turns_", "");
      continue;
    }
    for (const turn of branch.transcript) {
      lines.push(`> **you:** ${turn.you || ""}`, ">", `> **${turn.buyer_name || "buyer"}:** ${turn.buyer || ""}`);
      if (turn.objection) {
        lines.push(">", `> _unconvinced: ${turn.objection}_`);
      }
      lines.push("");
    }
    if (branch.memory.trim()) {
      lines.push("**What the buyer wrote down**", "", "```", branch.memory.trim(), "```", "");
    }
  }
  return lines.join("\n");
}

export function reportSummary(data: ReportData): Record<string, unknown> {
  const branches = extractBranches(data);
  const compare = computeCompare(branches);
  return {
    session: data.session,
    branches: branches.length,
    turns: branches.reduce((acc, b) => acc + b.transcript.length, 0),
    best: branches.length ? Math.max(...branches.map((b) => b.bought)) : 0,
    rewinds: compare.length,
    rewind_gain: compare.length ? Math.max(...compare.map((r) => r.new_bought - r.old_bought)) : 0,
  };
}
