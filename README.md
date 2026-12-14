# Retaken

**Practice the hard conversation. Take back the answer that lost them.**

Retaken helps people prepare for interviews, pitches, and tough questions. You bring your CV, notes, or a document. You get a prep brief, a realistic practice room, and a clean way to retake a weak answer without carrying the old mistake forward.

Live app: https://retaken.viktosou.workers.dev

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

## Notes

- The live app is built for quick practice and demos.
- Reports can be exported as HTML.
- The key product idea is real state rewind: practice, retake, improve.
