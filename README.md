# Retaken

**Practice the hard conversation. Take back the answer that lost them.**

Retaken is an AI practice room for interviews, pitches, and high-stakes conversations. Upload a CV or notes, get a prep brief, practice with realistic evaluators, retake a weak answer with a clean slate, and export a report.

- **Live app:** https://retaken.viktosou.workers.dev
- **GitHub:** https://github.com/z99wE/retaken
- **Runs on Archil:** uses Archil sandboxes, sandbox disk/state, and checkpoint/fork for real rewinds.
- **Demo video:** `runs/full-check-hd/retaken-full-hd.mp4` (local artifact)
- **Swarm preview:**

![Retaken swarm preview](docs/swarm.gif)

- **Report preview:**

![Retaken report preview](docs/report-scroll.gif)

## Why this feels different

Most practice tools remember your bad answer. That means every retry is judged by a conversation that already went wrong.

Retaken gives you a real do-over.

- You answer.
- The evaluator reacts and scores you.
- If the answer lands badly, you take it back.
- The evaluator goes back to the moment before that answer.
- You try again with a clean slate.

## What you can do

- **Build a prep brief** from a company name, CV, job notes, or pitch notes.
- **Upload a CV or document** (PDF/DOCX/PPTX/text) or just paste text.
- **Practice in a room** with a tough but realistic evaluator.
- **Retake a weak answer** and see the score change.
- **Run a swarm check** to test one answer from multiple evaluator angles.
- **Export a report** with the full run, scores, and what changed.

## The innovation

The core idea is simple: **every agent gets its own computer**.

Instead of pretending to "forget" inside one shared chat, Retaken gives each evaluator its own isolated computer/session state. That means:

- each agent has its own memory
- each agent can read the same materials
- each agent can be reset to the exact same moment
- one bad answer does not leak into the next try
- a swarm of evaluators can test the same answer in parallel without influencing each other

This makes the retake real, not fake.

## How it works

```mermaid
flowchart LR
    A[You add CV / notes / role] --> B[Prep brief]
    B --> C[Practice room]
    C --> D[Evaluator gives pushback + score]
    D --> E{Take it back?}
    E -- Yes --> F[Restore the exact earlier moment]
    F --> G[Retake the answer]
    G --> D
    E -- No --> H[Run swarm check]
    H --> I[Export report]
```

## A computer for every agent

```mermaid
flowchart TD
    S[Same starting point] --> S1[Save point before answer]
    S1 --> A1[Evaluator computer 1<br/>Investor lens]
    S1 --> A2[Evaluator computer 2<br/>Skeptic lens]
    S1 --> A3[Evaluator computer 3<br/>Finance lens]
    S1 --> A4[Evaluator computer 4<br/>Champion lens]
    S1 --> A5[Evaluator computer 5<br/>Operator lens]
    S1 --> A6[Evaluator computer 6<br/>Coach lens]

    A1 --> R[Compare scores, objections, and fixes]
    A2 --> R
    A3 --> R
    A4 --> R
    A5 --> R
    A6 --> R
```

## Why the "separate computer" matters

```mermaid
sequenceDiagram
    participant You
    participant SavePoint as Save point
    participant Agent as Evaluator computer

    You->>Agent: Give answer
    Agent->>Agent: Reads notes + reacts + scores
    Agent-->>You: Pushback / low score
    You->>SavePoint: Take it back
    SavePoint->>Agent: Restore exact earlier state
    You->>Agent: Retake answer
    Agent-->>You: New reaction based only on the retake
```

## Product flow

1. **Set up** — add a company, role, CV, or pitch notes.
2. **Get a brief** — see likely questions and weak spots.
3. **Practice** — answer in the room.
4. **Retake** — rewind the bad answer and try again.
5. **Swarm check** — test one answer across multiple evaluators.
6. **Export** — download the report.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# optional: add your own keys/config in .env
cp .env.example .env

python3 -m retaken.cli web --local --port 8765 --no-open
```

Open: http://127.0.0.1:8765

## Tests

```bash
python3 -m pytest -q
```

## Repo layout

```text
retaken/      app logic, room flow, evaluator logic, UI
cloudflare/   deployed web app
tests/        tests
runs/         local demo/report artifacts
```

## How this runs on Archil

This project runs on **Archil**.

- **Archil sandboxes:** each practice session runs in an Archil sandbox (its own isolated computer).
- **Archil disk/state:** the CV/notes, transcript, evaluator memory, and score files live on the sandbox disk.
- **Archil checkpoints/forks:** before every answer Retaken creates a checkpoint, and a retake uses an Archil fork from that checkpoint so the evaluator returns to the exact earlier state.
- **Runs inside the sandbox:** evaluator logic runs inside the Archil sandbox, so the memory and execution move together when the sandbox is forked.

## Archil flow (separate)

```mermaid
flowchart TD
    A[User starts practice] --> B[Archil sandbox created]
    B --> C[CV, notes, transcript, memory on sandbox disk]
    C --> D[Checkpoint before answer]
    D --> E[Evaluator runs inside sandbox]
    E --> F{Retake?}
    F -- No --> G[Continue / export report]
    F -- Yes --> H[Fork from Archil checkpoint]
    H --> I[Fresh evaluator computer<br/>same earlier state]
    I --> J[User gives new answer]
    J --> D
```

## Notes

- The live app is built for quick practice and demos.
- Reports can be exported as HTML.
- The key product idea is real state rewind: practice, retake, improve.


## GitHub About (suggested)

- **Description:** Practice interviews and pitches, retake weak answers, and get honest feedback. Every evaluator runs on its own computer so rewinds are real.
- **Website:** https://retaken.viktosou.workers.dev
- **Topics:** `interview-prep` `mock-interview` `pitch-practice` `ai-coach` `interview-simulator` `public-speaking` `career-tools` `feedback` `practice` `swarm-agents` `stateful-agents` `rewind` `hackathon`

## FAQ

### What is Retaken?
Retaken is a web app for practicing interviews and pitches. It gives you a prep brief, a realistic practice room, and a way to retake a weak answer fairly.

### How is Retaken different from a normal AI chat?
Normal chats remember your bad answer. Retaken restores the evaluator to the exact moment before that answer, so the retry is clean.

### How does Retaken use computers for agents?
Every evaluator runs on its own computer with its own memory and state. This makes rewinds real and lets multiple evaluators test the same answer in parallel.

### Can I export a practice report?
Yes. Retaken exports an HTML report with scores, transcript, and what changed after a retake.
