# Second Take

**Pitch practice where the buyer can be rewound.**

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

Second Take makes the state explicit and forkable:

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
you lost the buyer    →  secondtake rewind           → fork of that checkpoint
you answer again      →  same buyer, memory ends before your bad answer
you compare           →  secondtake tree / export    → both branches side by side, with the delta
```

**Focus group** is the same primitive pointed sideways: one answer, three forks,
three buyers with different jobs, all branching from the same checkpoint, so no
buyer can be influenced by another's reaction.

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
   sandbox, the transcript or `.secondtake/`. Asserted by a test.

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
  `.secondtake/state.json`.
- **Three independent buyers from one moment.** Focus-group branches cannot leak
  into one another because their filesystems are separate.

## Quickstart

```bash
git clone <this repo> && cd secondtake
cp .env.example .env          # ARCHIL_API_KEY + OPENAI_API_KEY
python3 -m pip install -e .

secondtake doctor             # config, region, model, session
secondtake init --offer examples/offer.json
secondtake practice
```

Inside `practice`:

```
you > It's $49 a month. You already charge $250 an hour.
Dana · number
   That's not a payback case. What do I stop paying for?
   bought ███·······  31%  no payback case

you > /rewind
rewound → branch st-…-r1 (from checkpoint chk-003)
the buyer remembers only what happened before the answer you took back

you > Because your founder fumbles the pricing question in front of the one
      investor who matters, and you hear about it afterwards. You get the
      scorecard before your paid hour.
Dana · number
   …
```

Other commands:

| command | what it does |
|---|---|
| `secondtake say "…"` | one turn, scriptable |
| `secondtake rewind [n]` | fork the checkpoint from `n` answers ago |
| `secondtake focus "…"` | same answer, three buyers, three branches |
| `secondtake switch skeptic` | put a different buyer in the room (forks the state) |
| `secondtake tree` | the branch tree with each buyer's likelihood |
| `secondtake export` | `runs/<session>/report.html` + `scorecard.md` |
| `secondtake destroy` | delete every sandbox in the session, deepest first |
| `--local` on `init` | run the identical logic against a local directory |

`--local` exists so the pipeline can be developed and tested with no account and
no network: `LocalBox` implements `pause` as "copy the tree" and `fork` as "copy
the snapshot", which is the same semantics with none of the guarantees.

## The offer file

```json
{
  "product": "Second Take",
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

`secondtake export` writes:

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
  the room while the founder practises alone. Second Take hands them a scorecard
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
