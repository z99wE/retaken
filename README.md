# Retaken

**Pitch & interview rehearsal where the evaluator's memory can be rewound.**

You pitch a simulated buyer. When an answer loses them, you rewind to the moment
before you gave it and try again — and the buyer remembers *only* what it
remembered then. Not your bad answer, not the objection it provoked, not the
notes it wrote about you afterwards.

That sounds small. It is the difference between practice and rehearsal: a chatbot
that has already heard your weak answer can never be surprised by your better one.

Built for the [Archil Holiday Hackathon](https://archil.com) — every branch is a
forked Archil sandbox.

> **Measured in the real run** (Muse Ember inside an Archil sandbox, region
> `aws-us-east-1`): the same buyer went from **5%** on the weak answer to **30%**
> after a rewind to the pre-answer checkpoint. The focus group then ran that same
> answer past three buyers forked from one checkpoint and got **25% / 28% / 38%**.
> Report: `runs/st-demo/report.html`.

---

## The problem this actually solves

Anyone who has to pitch — a founder in front of investors, a coach prepping that
founder, an engineer doing a mock interview — runs into the same wall: **the real
buyer has no memory of your rehearsal, but your rehearsal partner has a memory of
your worst attempt.**

Ask a normal role-play bot to "let me try that again" and it is already biased:
it knows you flinched, it knows the objection it raised, and it grades the retry
against what it just heard. The retry is contaminated, so you learn nothing about
whether the better answer actually worked.

Retaken makes the state explicit and forkable across interchangeable VM providers:

| Thing | Where it lives |
|---|---|
| the offer, personas, transcript | files on the sandbox disk |
| the buyer's private notes ("`- open objection: no payback case`") | a file the buyer appends to |
| the buyer's verdict (likelihood, stance, live objection) | a JSON file |
| the model call that writes all three | runs **inside** the sandbox |

Because the buyer's memory and its inference both live in the sandbox, forking the
sandbox at the right moment gives you a buyer with that exact memory. Rewinding is
not prompt surgery — it is `fork`.

## The mechanic, in one line each

```
you answer            →  sandbox pauses (checkpoint) → resumes → buyer replies → notes written to disk
you lost the buyer    →  retaken rewind                  → fork of that checkpoint
you answer again      →  same buyer, memory ends before your bad answer
you compare           →  retaken tree / export           → both branches side by side, with the delta
```

**Focus group** is the same primitive pointed sideways: one answer, three forks,
three buyers with different jobs, all branching from the same checkpoint, so no
buyer can be influenced by another's reaction.

## Standardized VM Providers (BYOK)

Bring whichever isolated runtime fits your budget — every backend implements the same `Box` contract (`create`, `put`, `get`, `run`, `pause`, `resume`, `fork`, `stop`, `delete`, `status`):

- **Archil cloud micro-VMs (`archil`)**: Free-tier or paid Archil API key (`pause` commits CoW snapshots; `fork` branches in sub-second copy-on-write).
- **Docker containers (`docker`)**: Local Docker / OrbStack / Podman or remote `DOCKER_HOST` (`docker commit` + `docker pause` / `docker unpause` + isolated forked containers). Zero cloud VM spend.
- **Standardized HTTP VM Adapter v1 (`http`)**: Point Retaken at any REST VM provider (`RETAKEN_VM_URL` + bearer token) implementing:
  - `GET /v1/sandboxes`, `POST /v1/sandboxes`, `GET /v1/sandboxes/{id}`, `DELETE /v1/sandboxes/{id}`
  - `POST /v1/sandboxes/{id}/exec`, `PUT /v1/sandboxes/{id}/files`, `POST /v1/sandboxes/{id}/files/read`
  - `POST /v1/sandboxes/{id}/pause`, `POST /v1/sandboxes/{id}/resume`, `POST /v1/sandboxes/{id}/fork`, `POST /v1/sandboxes/{id}/stop`
- **Local directory snapshots (`local`)**: Unlimited zero-cost directory snapshots and offline heuristic evaluation.

### Room header Pause / Wake control

From the room header in the UI, users see the live VM status (`Running`, `Paused`, `Stopped`, `Local`) and can click **Pause VM** / **Wake VM** at any time (`POST /api/sandbox/power`) to freeze compute when stepping away and resume later without losing branch state.

## How Archil is used

Archil is the product's state machine, not its hosting.

1. **One sandbox per session.** `POST /api/sandboxes` with `base_image: python:3.13`.
   The offer, the personas, the buyer script, the transcript and the buyer's notes
   all live on that sandbox's disk.
2. **A checkpoint before every answer.** `POST /api/sandboxes/{id}/pause` snapshots
   the VM and returns a checkpoint name; the sandbox is resumed immediately.
   This is what makes "take back the last answer" a real operation instead of a
   best-effort prompt edit.
3. **A branch per retry.** `POST /api/sandboxes/{id}/fork` with `{checkpoint}` creates
   an isolated, writable branch of that exact state. The retry runs in the fork;
   the original conversation is untouched. `fork` with a checkpoint neither pauses
   nor resumes the source, so you can branch the same moment as often as you like.
4. **The buyer runs in the branch.** Reading the offer, reading its own notes,
   calling the model and writing the reply all happen inside the forked VM. Archil's
   Free-plan egress allowlist already includes the major model APIs, so this needs
   no network configuration.
5. **The model key never touches the disk.** It is passed per run
   (`archil sandbox run --env ST_PROVIDER_KEY=…`) and never written into the
   sandbox, the transcript or `.retaken/`. Asserted by a test.

```
        ┌──────── sandbox: st-…-base ────────┐
        │ offer.json   personas/*.json       │
        │ app/buyer.py state/transcript.json │
        │ state/memory.md  state/verdict.json│
        └───────────────┬────────────────────┘
      pause → checkpoint │ (before every answer)
        ┌───────────────┴──────────────────────────────┐
        │                                              │
   fork @ chk-007                                 fork @ chk-007
   branch st-…-r1                                 branch st-…-fnumber
   (your retry, same buyer)                       (focus group: 3 buyers,
                                                   one answer each)
```

### Why not just replay the prompt?

You could re-send "pretend you never heard that" to a stateless bot and get
something that reads like a rewind. What you cannot get that way:

- **Two branches alive at once.** The abandoned attempt stays on disk, so the
  report can show the answer that lost the buyer next to the one that did not, with
  the buyer's notes for each. A replay overwrites; a fork preserves.
- **A retry that costs nothing to start.** A fork of a paused sandbox is a
  copy-on-write branch of an already-warm state — no re-seeding, no re-parsing the
  offer, no replaying the transcript into a context window.
- **A session that outlives your laptop.** Paused sandboxes bill nothing; the whole
  room is still there tomorrow, on any machine, from the branch tree in
  `.retaken/state.json`.
- **Three independent buyers from one moment.** Focus-group branches cannot leak
  into one another because their filesystems are separate.

## Quickstart

```bash
git clone <this repo> && cd archil-agent
cp .env.example .env          # ARCHIL_API_KEY + ARCHIL_REGION + OPENAI_API_KEY/BASE_URL/ST_MODEL
python3 -m retaken.cli doctor
python3 -m retaken.cli web
```

`web` opens the app at `http://127.0.0.1:8765`.

### The user journey

1. **Drop a deck or paste a company + CV** (PDF, PPTX, DOCX, TXT, MD). Retaken prepares a brief inside the VM — predicted questions, missing items, and gaps. Edit anything.
2. **Enter the room.** A simulated buyer built from the deal opens with the objection they actually care about. You answer the way you would in the real meeting.
3. **Take it back.** When an answer lands badly, hit **Rewind my last answer**. The app checkpoints the sandbox before every answer and forks from that checkpoint — the buyer's transcript, notes and verdict are restored. Same buyer, no memory of the answer you took back.
4. **Pressure-test it.** Run one answer past three buyers (finance, burned skeptic, internal champion). Each is a separate fork from the same checkpoint; they never see each other.
5. **Keep the report.** Export writes `runs/<session>/report.html` and `scorecard.md` — both sides of the rewind, the delta, the focus-group spread, and every transcript.

No Archil account yet? `python3 -m retaken.cli web --local` runs the same checkpoint/fork flow against local directories.

### CLI (same engine)

| command | what it does |
|---|---|
| `retaken web` | the app (upload → room → rewind → focus group → report) |
| `retaken practice --offer examples/offer.json` | interactive terminal session |
| `retaken say "…"` | one turn, scriptable |
| `retaken rewind [n]` | fork the checkpoint from `n` answers ago |
| `retaken focus "…"` | same answer, three buyers, three branches |
| `retaken switch skeptic` | put a different buyer in the room (forks the state) |
| `retaken tree` | the branch tree with each buyer's likelihood |
| `retaken export` | `runs/<session>/report.html` + `scorecard.md` |
| `retaken destroy` | delete every sandbox in the session |

`--local` exists so the pipeline can be developed and tested with no account and
no network: `LocalBox` implements `pause` as "copy the tree" and `fork` as "copy
the snapshot", which is the same semantics with none of the guarantees.

## Cloudflare Workers deployment

The `cloudflare/` package runs Retaken on the **Cloudflare Workers Free plan** using SQLite-backed Durable Objects (`RetakenSessionDO`) for per-visitor isolated sessions — zero Containers plan or paid tiers required.

```bash
cd cloudflare
npm install
npm run dev      # local Worker testing via wrangler dev
npm run deploy   # deploys to *.workers.dev and syncs retaken/ui + retaken/app
```

- **Supported at the edge:** `Archil` cloud micro-VMs (via the official `disk` SDK's Workers WebSocket transport + REST fork/pause), `HTTP VM Adapter v1`, and `Local` Durable Object SQLite snapshot trees, plus per-session **Keys (BYOK)** stored only in browser `sessionStorage`.
- **Docker mode:** Requires a local Docker CLI/daemon (`python3 -m retaken.cli web`), so on Cloudflare Workers use Archil, HTTP VM Adapter v1, or Local mode.

## The offer file

```json
{
  "product": "Retaken",
  "what": "one paragraph on what it does",
  "price": "what it costs, in the buyer's units",
  "buyer": "who you are pitching",
  "proof": ["the three facts you would actually cite"],
  "ask": "what you want at the end of the meeting"
}
```

Three buyers are built from it deterministically — the finance lead who converts
every claim into a number, the buyer who was burned last time and wants proof, and
the internal champion who has to defend the purchase to someone else. Pass a model
key and they behave like people; pass none and an offline heuristic buyer keeps the
plumbing honest.

## What you get out

`retaken export` writes:

- **`report.html`** — the page a coach opens: the branch lineage as live sandboxes,
  a single eggplant band carrying the rewind (the answer that lost the buyer next to
  the one that replaced it, both likelihoods, the delta), the focus group as a
  comparison grid, and every branch's full transcript plus the notes the buyer wrote
  about you. The visual system is adapted from Fastly's published `DESIGN.md`: ink on
  white, the brand red held back to the wordmark and one decorative protractor arc,
  lime as the only real accent, warm cream cards on hairline borders, and one
  emphasis band that is spent on the rewind and nowhere else.
- **`scorecard.md`** — the same thing as something a coach reads in a paid hour:
  per buyer, what was said, what the buyer said back, what stayed unresolved.
- **`session.json`** — the raw state of every branch, for your own analysis.

## Limits, honestly

- **Rewind depth is two.** Archil keeps a session's current checkpoint and the one
  before it, so you can take back the last answer or the one before that. Deeper
  history would need a checkpoint per turn, which sandboxes do not expose.
- **Five concurrent sandboxes on the Free plan.** A session plus three focus-group
  forks fits; a fourth fork does not. Rewind targets are separate sandboxes too.
- **30-minute session cap and 1 sandbox-hour per month** on Free. Paused sandboxes
  bill nothing, so finished branches are parked as soon as the fork is made and only
  the branch you are actually talking to stays running.
- **Simulated buyers are practice partners, not market research.** They are
  plausible objections, not evidence about your market. The product says this on
  screen and in the report.
- **The buyer's judgement is a model's judgement.** The useful signal is the delta
  between branches — same buyer, same memory, different answer — not the absolute
  score.

## Tests

```bash
python3 -m pytest -q      # 13 tests, no network, no account
```

They check the only claim that matters: after a rewind the fork's transcript and
the buyer's notes contain nothing from the answer you abandoned, while the original
branch still does. Plus: checkpoint-before-answer ordering, rewind depth refusal,
focus-group isolation, deterministic offline buyer, export artifacts, and that the
model key never reaches disk.

## Who pays for this

The buyer is the person already paid to prepare other people for a room:

- **Pitch coaches and accelerator leads.** $150–350 an hour, and they cannot be in
  the room while the founder practises alone. Retaken hands them a scorecard
  *before* the paid hour: which objection killed the founder, what they said, what
  the retry changed. $49/month per coach.
- **Individuals prepping for a specific room** (demo day, board meeting, interview).
  Mock interviews with a human sell for $200+ a session; the same person will pay
  $19/month to rehearse the version of the answer that survives.
- **Sales teams** use the identical mechanic on a different buyer — same engine,
  different personas.

Wedge: run one founder's session free, show the coach the tree, charge when they
want a second seat.

## License

MIT.
