# Demo recording sheet

Target 2:20. One screen: terminal, then the browser for the report. No slides.

## Before recording

```bash
cd ~/shippa/archil-agent
python3 -m fourteenthtake.cli destroy || true   # free the five Free-plan slots
rm -rf .fourteenthtake runs
python3 -m fourteenthtake.cli doctor            # key accepted, region, model
```

The demo used NaraRouter's OpenAI-compatible endpoint with `muse-ember-1.1-free`:

Close everything else. Terminal at 15pt, warm background. Have
`https://console.archil.com` open in a second tab for the last beat, and
`runs/<session>/report.html` open (it will be replaced by `export`).

## The one sentence the video has to land

> A roleplay bot that has already heard your bad answer can never be surprised by
> your better one. So 14th Take forks the whole room and gives the buyer back
> the memory it had before you flinched.

## Shot list

| # | Time | On screen | Say |
|---|---|---|---|
| 1 | 0:00–0:18 | terminal, `fourteenthtake practice` starting | "Everyone who pitches practises against an AI that remembers their worst answer. So the retry is contaminated — the bot already knows you flinched. 14th Take fixes that with a rewind that is real." |
| 2 | 0:18–0:38 | Dana's opening line, the offer on screen | "Three buyers are built from your offer: the one who signs the invoice, the one who was burned last time, and the one who has to sell it internally. This one has fifteen minutes and no patience." |
| 3 | 0:38–1:00 | a deliberately weak answer, the objection, `bought 2x%` | "Weak answer. Watch what she does with it — she writes it down. That note is the thing you can never take back in a normal roleplay." |
| 4 | 1:00–1:14 | `/rewind`, then `/tree` | "Rewind. The sandbox was checkpointed before I answered, so this forks the entire room — buyer, transcript, her notes — at that moment. She has no memory of the answer I just took back." |
| 5 | 1:14–1:38 | the better answer, the new reaction, `bought 6x%` | "Now the test that ordinary practice cannot run: same buyer, same memory, better answer. Did the verdict move, and did the objection change?" |
| 6 | 1:38–1:58 | `/focus "…"` → three buyers react | "Focus group is the same primitive sideways: one answer, three forks from one checkpoint, three buyers who cannot influence each other." |
| 7 | 1:58–2:12 | `fourteenthtake export`, then `report.html` — the eggplant band with the two answers side by side | "And it exports the thing a coach actually wants: the same buyer on both sides of the rewind, with the delta, and the branch lineage underneath to prove each retry is a separate sandbox." |
| 8 | 2:12–2:25 | `console.archil.com` sandbox list showing base + forks | "Every branch here is a forked Archil sandbox. Pause is the checkpoint, fork is the rewind, and the buyer's model call runs inside the branch — so the memory fork is the memory the model actually has." |
| 9 | 2:25–2:35 | repo + `#ArchilHolidayHack` | "14th Take. Repo and the report are in the description." |

## Exact command sequence

```bash
python3 -m fourteenthtake.cli doctor
python3 -m fourteenthtake.cli init --offer examples/offer.json
python3 -m fourteenthtake.cli practice
```

Then in `practice`:

```
<weak answer>                      # make it vague and defensive
/rewind
<the better answer>                # number + proof + risk reversal
/focus <one sentence with a number and a named proof>
/export
```

Have the final answer written out beforehand. Improvising on camera reads as
improvised.

## Tamper-proof beat (optional, only if time allows)

Show the fork is a real filesystem branch rather than a replayed prompt:

```bash
# the abandoned branch still contains the answer and the note it caused
python3 - <<'PY'
import json, pathlib
state = json.loads(pathlib.Path(".fourteenthtake/state.json").read_text())
print(state["active"], state["boxes"][state["active"]]["parent"])
PY
python3 -m fourteenthtake.cli tree
```

## X post

> Every pitch coach, founder and candidate practises against an AI that already
> remembers the answer they fumbled. So the retry is fake — the bot is grading you
> against your worst attempt.
>
> 14th Take makes the rewind real. The buyer's transcript, notes and verdict live
> on an Archil sandbox disk, and its model call runs inside the sandbox. When you
> take an answer back, it forks the checkpoint from before you gave it. Same buyer,
> same memory, different answer — the only honest way to learn whether a better
> answer actually works.
>
> Focus group is the same fork pointed sideways: one answer, three buyers, three
> isolated branches.
>
> Built for #ArchilHolidayHack. Repo: <github> · Demo: <youtube> · Report in the video.
>
> @archildata

## Thumbnail

`report.html` hero: the branch tree with `bought 31%` on one branch and `bought 68%`
on its child, cropped tight. Two numbers, one fork.
