"""Session orchestration: one conversation, backed by one sandbox, branched by fork."""
from __future__ import annotations

import json
import re
import time

from . import config, personas, llm
from .box import ArchilBox, DockerBox, HttpVmBox, LocalBox, box_for

DIM = "\033[2m"
BOLD = "\033[1m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
CYAN = "\033[36m"
OFF = "\033[0m"


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _dim(text):
    return "%s%s%s" % (DIM, text, OFF)


def _slug(text, fallback="retaken"):
    """Archil sandbox names are lowercase [a-z0-9-], max 63 characters."""
    text = re.sub(r"[^a-z0-9-]+", "-", (text or "").lower()).strip("-")
    text = re.sub(r"-+", "-", text)
    return (text[:63].strip("-") or fallback)


class Session:
    def __init__(self, state):
        self.state = state

    # ------------------------------------------------------------------ io
    @classmethod
    def create(cls, offer_path, kind="local", name=None, persona=None, docs=None, image=None):
        offer = json.loads(open(offer_path).read())
        stamp = time.strftime("%Y%m%d-%H%M%S")
        session = _slug(name, "rt-%s" % stamp) if name else "rt-%s" % stamp
        personas_list = personas.build(offer)
        valid_slugs = {p["slug"] for p in personas_list}
        initial_slug = persona if persona in valid_slugs else personas_list[0]["slug"]
        base_name = "%s-base" % session
        state = {
            "session": session,
            "kind": kind,
            "active": base_name,
            "boxes": {},
            "checkpoints": {},
            "created": _now(),
            "offer": offer_path,
        }
        session_obj = cls(state)
        box = session_obj._new_box(base_name, parent=None, persona=initial_slug, image=image)
        try:
            files = {
                "offer.json": json.dumps(offer, indent=2),
                "app/buyer.py": open(config.PROJECT / "retaken" / "app" / "buyer.py").read(),
                "app/prep.py": open(config.PROJECT / "retaken" / "app" / "prep.py").read(),
                "state/transcript.json": "[]",
                "state/memory.md": "",
                "state/brief.json": "{}",
                "state/verdict.json": json.dumps(
                    {"bought": 15, "stance": "cold", "turns": 0}, indent=2),
                "state/persona": initial_slug,
            }
            for rel, content in (docs or {}).items():
                if content is not None and str(content).strip():
                    files[rel] = str(content)
            for p in personas_list:
                files["personas/%s.json" % p["slug"]] = json.dumps(p, indent=2)
            box.put(files)
        except (Exception, SystemExit):
            try:
                box.delete()
            except (Exception, SystemExit):
                pass
            raise
        state["boxes"][base_name]["persona"] = initial_slug
        config.save_state(state)
        return session_obj

    @classmethod
    def load(cls):
        state = config.load_state()
        if not state.get("session"):
            raise SystemExit("no session yet — run `retaken init --offer offer.json`")
        return cls(state)

    def save(self):
        config.save_state(self.state)

    def _new_box(self, name, parent=None, persona=None, checkpoint=None, image=None):
        name = _slug(name)
        kind = self.state["kind"]
        if kind == "local":
            if parent:
                box = LocalBox(parent).fork(name, checkpoint)
            else:
                box = LocalBox(name)
        elif parent:
            box = self.box(parent).fork(name, checkpoint=checkpoint)
        elif kind == "docker":
            box = DockerBox.create(name, image=image)
        elif kind == "http":
            box = HttpVmBox.create(name, image=image)
        else:
            box = ArchilBox.create(name, image=image)
        self.state["boxes"][name] = {
            "id": box.id,
            "parent": parent,
            "persona": persona,
            "created": _now(),
            "label": name,
        }
        return box

    def box(self, name=None):
        name = name or self.state["active"]
        kind = self.state.get("kind") or "local"
        if kind == "local":
            return LocalBox(name)
        info = self.state["boxes"][name]
        return box_for(kind, info.get("id"), name)

    def _park(self, name):
        """Pause a branch we are done with so cloud/container compute halts."""
        if self.state.get("kind") == "local" or name not in self.state["boxes"]:
            return
        try:
            self.box(name).pause()
        except (Exception, SystemExit):
            pass  # a branch that will not pause must not break the turn

    @property
    def active(self):
        return self.state["active"]

    # --------------------------------------------------------------- buyer
    def _provider_env(self):
        provider = config.model_provider()
        return {
            "ST_PROVIDER": provider["kind"],
            "ST_PROVIDER_KEY": provider["key"],
            "ST_PROVIDER_BASE": provider["base"],
            "ST_PROVIDER_MODEL": provider["model"],
        }

    def _run_buyer(self, box, answer="", intro=False, persona=None):
        root = str(box.root) if isinstance(box, LocalBox) else config.BOX_ROOT
        argv = ["python3", "%s/app/buyer.py" % root, "--root", root]
        if intro:
            argv.append("--intro")
        else:
            argv += ["--answer", answer]
        if persona:
            argv += ["--persona", persona]
        result = box.run(argv, env=self._provider_env(), timeout=180)
        if result["exit"] != 0:
            raise SystemExit("buyer failed inside the sandbox:\n%s\n%s"
                             % (result["stdout"], result["stderr"]))
        try:
            return json.loads(result["stdout"].strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise SystemExit("buyer returned something that was not JSON:\n%s"
                             % result["stdout"][:600])

    # ----------------------------------------------------------------- turn
    def checkpoint(self):
        """Snapshot before the candidate speaks, so a bad answer can be undone."""
        box = self.box()
        token = box.pause()
        box.resume()
        marks = self.state["checkpoints"].setdefault(self.active, [])
        marks.append(token)
        self.state["checkpoints"][self.active] = marks[-2:]
        self.save()
        return token

    def say(self, text, show=True):
        box = self.box()
        self.checkpoint()
        result = self._run_buyer(box, answer=text)
        result["checkpoint"] = self.state["checkpoints"][self.active][-1]
        if show:
            self._render(result)
        return result

    def prepare(self):
        """Run the prep brief analyzer inside the active micro-VM."""
        box = self.box()
        root = str(box.root) if isinstance(box, LocalBox) else config.BOX_ROOT
        argv = ["python3", "%s/app/prep.py" % root, "--root", root]
        result = box.run(argv, env=self._provider_env(), timeout=180)
        if result["exit"] != 0:
            raise SystemExit("prep failed inside the sandbox:\n%s\n%s"
                             % (result["stdout"], result["stderr"]))
        try:
            return json.loads(result["stdout"].strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise SystemExit("prep returned something that was not JSON:\n%s"
                             % result["stdout"][:600])

    def set_question(self, question, asked_by=""):
        """Pin a predicted question onto the micro-VM disk for the next answer."""
        self.box().put({
            "state/pending_question.json": json.dumps({
                "question": question,
                "asked_by": asked_by,
            })
        })

    def intro(self, show=True):
        result = self._run_buyer(self.box(), intro=True)
        if show:
            self._render(result, opening=True)
        return result

    def _render(self, result, opening=False):
        name = result.get("buyer_name", "Buyer")
        stance = result.get("stance", "cold")
        colour = {"cold": RED, "cool": YELLOW, "warm": GREEN,
                  "committed": GREEN}.get(stance, YELLOW)
        bought = result.get("bought", 0)
        bar = "█" * int(bought / 10) + "·" * (10 - int(bought / 10))
        print()
        print("%s%s%s %s" % (BOLD, name, OFF, _dim("· %s" % result.get("persona", ""))))
        print("%s%s%s" % (CYAN, result.get("reply", ""), OFF))
        print(_dim("   bought %s %s  %s") % (bar, "%3d%%" % bought, result.get("objection", "")))
        if result.get("offline"):
            print(_dim("   (offline heuristic buyer — no model key, replies are a scripted approximation)"))

    # ---------------------------------------------------------------- rewind
    def rewind(self, depth=1):
        marks = self.state["checkpoints"].get(self.active) or []
        if not marks:
            raise SystemExit("nothing to rewind to yet — say something first")
        if depth > len(marks):
            raise SystemExit(
                "rewind only goes back %d reply(ies): Archil keeps the current checkpoint "
                "and the one before it" % len(marks))
        checkpoint = marks[-depth]
        parent = self.active
        name = "%s-r%d" % (self.state["session"],
                           sum(1 for key in self.state["boxes"] if "-r" in key) + 1)
        persona = self.state["boxes"][parent].get("persona")
        self._new_box(name, parent=parent, persona=persona, checkpoint=checkpoint)
        self.state["active"] = name
        self.state["boxes"][name]["checkpoint"] = checkpoint
        self.save()
        self._park(parent)
        return name

    def switch(self, slug):
        valid = {a["slug"] for a in personas.ARCHETYPES} | {"target"}
        if slug not in valid:
            raise ValueError("unknown buyer %r; expected one of %s" % (slug, ", ".join(sorted(valid))))
        marks = self.state["checkpoints"].get(self.active) or []
        checkpoint = marks[-1] if marks else None
        parent = self.active
        name = "%s-p%d" % (self.state["session"],
                           sum(1 for key in self.state["boxes"] if "-p" in key) + 1)
        self._new_box(name, parent=parent, persona=slug, checkpoint=checkpoint)
        self.box(name).put({"state/persona": slug})
        self.state["active"] = name
        self.save()
        self._park(parent)
        return name

    def _synthesize_focus(self, answer, results):
        """Turn raw evaluator reactions into a useful action plan + rewritten answer."""
        objections = []
        buys = []
        notes = []
        for r in results:
            if not isinstance(r, dict):
                continue
            name = r.get("buyer_name") or r.get("persona") or "Evaluator"
            obj = str(r.get("objection") or "").strip()
            if obj and obj.lower() not in ("none", "n/a"):
                objections.append(f"{name}: {obj}")
            try:
                buys.append(int(r.get("bought") or 0))
            except Exception:
                pass
            note = str(r.get("note") or "").strip()
            if note:
                notes.append(f"{name}: {note}")
        avg = int(round(sum(buys) / len(buys))) if buys else 0
        top_objections = objections[:4]
        actions = []
        low = (answer or "").lower()
        if not re.search(r"\d", low):
            actions.append("Add one concrete number (cost, time saved, revenue, users, or timeline).")
        if not re.search(r"\b(example|for example|when|at|led|built|shipped|saved|cut|grew|measured)\b", low):
            actions.append("Add one real proof point or example from your experience.")
        if not re.search(r"\b(next|ask|schedule|pilot|trial|call|meet|step)\b", low):
            actions.append("End with a clear next step / ask.")
        if not re.search(r"\b(risk|tradeoff|downside|if|but)\b", low):
            actions.append("Name the main risk and how you handle it.")
        for o in top_objections[:2]:
            actions.append(f"Address: {o}")
        # de-dup
        seen=set(); dedup=[]
        for a in actions:
            k=a.lower()
            if k in seen: continue
            seen.add(k); dedup.append(a)
        actions = dedup[:5]

        # Try LLM rewrite when configured
        rewrite = ""
        try:
            provider = config.resolve_model_provider(self.state)
        except Exception:
            provider = None
        if provider and provider.get("key"):
            prompt = (
                "Rewrite this answer for a high-stakes meeting. Keep it truthful to the candidate's claims; do not invent facts or numbers. "
                "Make it tight, specific, and convincing. Address the objections. Return JSON with keys "
                "rewrite (string), why_it_works (array of short strings), next_line (string).\n\n"
                f"Original answer:\n{answer}\n\n"
                f"Evaluator objections:\n- " + "\n- ".join(top_objections[:5]) + "\n\n"
                f"Evaluator notes:\n- " + "\n- ".join(notes[:5])
            )
            try:
                raw = llm.complete(
                    [{"role":"system","content":"You are a sharp interview/pitch coach. Output JSON only."},
                     {"role":"user","content":prompt}],
                    provider, timeout=90, json_mode=True, temperature=0.3,
                )
                doc = llm.parse_json(raw, {}) or {}
                rewrite = str(doc.get("rewrite") or "").strip()
                why = doc.get("why_it_works") or []
                if isinstance(why, list):
                    for w in why[:3]:
                        w=str(w).strip()
                        if w: actions.append(w)
                next_line = str(doc.get("next_line") or "").strip()
            except Exception:
                rewrite = ""
        if not rewrite:
            # heuristic rewrite scaffold
            parts = [answer.strip()]
            if not re.search(r"\d", low):
                parts.append("[Add a concrete number: e.g. saved X hours / $Y / Z users / N weeks.]")
            if not re.search(r"\b(example|for example)\b", low):
                parts.append("For example: [one specific proof point from your work].")
            if not re.search(r"\b(next|ask|schedule|pilot|trial|call|meet|step)\b", low):
                parts.append("Next step: [clear ask — schedule a 20-minute follow-up / pilot / decision].")
            rewrite = " ".join(p for p in parts if p)

        return {
            "avg_buy_in": avg,
            "top_objections": top_objections,
            "actions": actions[:6],
            "rewrite": rewrite,
        }

    # ----------------------------------------------------------- focus group
    def focus(self, answer, show=True):
        """Same answer, three buyers, each in its own branch of the same state."""
        stale = [k for k in list(self.state["boxes"])
                 if re.search(r"-f(target|number|skeptic|champion)$", k)]
        for k in stale:
            try:
                self.box(k).delete()
            except (Exception, SystemExit):
                pass
            self.state["boxes"].pop(k, None)
            self.state["checkpoints"].pop(k, None)
        if stale:
            self.save()

        marks = self.state["checkpoints"].get(self.active) or []
        if marks:
            checkpoint = marks[-1]
        else:
            checkpoint = self.checkpoint()
        parent = self.active

        # Run a real swarm. Keep sandboxed providers conservative; local can run larger.
        try:
            offer_raw = self.box(parent).get(["offer.json"]).get("offer.json", b"{}")
            offer_doc = json.loads(offer_raw)
        except Exception:
            offer_doc = {}
        available = personas.build(offer_doc)
        kind = self.state.get("kind") or "local"
        max_agents = 6 if kind == "local" else 3
        if any(p["slug"] == "target" for p in available):
            preferred = ["target", "number", "skeptic", "champion", "operator", "customer", "risk", "coach"]
        else:
            preferred = ["number", "skeptic", "champion", "operator", "customer", "risk", "coach"]
        panel = [p for p in available if p["slug"] in preferred]
        panel.sort(key=lambda p: preferred.index(p["slug"]))
        panel = panel[:max_agents]

        results = []
        for persona in panel:
            name = "%s-f%s" % (self.state["session"], persona["slug"])
            try:
                box = self._new_box(name, parent=parent, persona=persona["slug"],
                                    checkpoint=checkpoint)
                box.put({"state/persona": persona["slug"]})
                self.save()
                result = self._run_buyer(box, answer=answer)
                result["ok"] = True
                results.append(result)
            except Exception as e:
                results.append({
                    "ok": False,
                    "error": str(e),
                    "persona": persona["slug"],
                    "buyer_name": persona.get("name", "Evaluator"),
                    "reply": f"(This evaluator was temporarily unavailable: {e})",
                    "bought": 0,
                    "stance": "cold",
                    "objection": "Temporarily unavailable (rate limit / provider error)",
                    "note": "",
                    "used_llm": False,
                    "source": "error",
                })
            finally:
                try:
                    self._park(name)
                except Exception:
                    pass
        self._park(parent)
        synthesis = self._synthesize_focus(answer, results)
        if show:
            for result in results:
                self._render(result)
        return {"results": results, "synthesis": synthesis}

    # ---------------------------------------------------------------- report
    def tree(self):
        boxes = self.state["boxes"]
        children = {}
        for name, info in boxes.items():
            children.setdefault(info.get("parent"), []).append(name)
        lines = []

        def walk(node, prefix=""):
            info = boxes[node]
            mark = "*" if node == self.active else " "
            lines.append("%s%s %s  %s" % (prefix, mark, node,
                                          _dim("%s · %s" % (info.get("persona"),
                                                            info.get("created", "")))))
            kids = children.get(node, [])
            for index, kid in enumerate(kids):
                walk(kid, prefix + ("  " if index == len(kids) - 1 else "│ "))

        for root in children.get(None, []):
            walk(root)
        return "\n".join(lines)

    def collect(self):
        """Pull the offer and the state of every branch out of the sandboxes."""
        data = {"session": self.state["session"], "kind": self.state["kind"],
                "boxes": {}, "offer": None}
        for name, info in self.state["boxes"].items():
            try:
                files = self.box(name).get(["offer.json", "state", "personas"])
            except (Exception, SystemExit) as exc:  # a deleted branch should not kill the report
                data["boxes"][name] = {"error": str(exc), "info": info}
                continue
            entry = {"info": info, "state": {}, "personas": {}}
            for path, blob in files.items():
                text = blob.decode(errors="replace")
                if path == "offer.json":
                    data["offer"] = json.loads(text)
                elif path.startswith("state/"):
                    key = path[len("state/"):]
                    if key.endswith(".json"):
                        try:
                            entry["state"][key[:-5]] = json.loads(text)
                        except ValueError:
                            entry["state"][key[:-5]] = text
                    else:
                        entry["state"][key] = text
                elif path.startswith("personas/"):
                    entry["personas"][path[len("personas/"):-5]] = json.loads(text)
            data["boxes"][name] = entry
            self._park(name)
        return data
