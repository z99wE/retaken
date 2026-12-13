"""Session orchestration: one conversation, backed by one sandbox, branched by fork."""
from __future__ import annotations

import json
import re
import time

from . import config, personas
from .box import ArchilBox, LocalBox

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


def _slug(text, fallback="fourteenthtake"):
    """Archil sandbox names are lowercase [a-z0-9-], max 63 characters."""
    text = re.sub(r"[^a-z0-9-]+", "-", (text or "").lower()).strip("-")
    text = re.sub(r"-+", "-", text)
    return (text[:63].strip("-") or fallback)


class Session:
    def __init__(self, state):
        self.state = state

    # ------------------------------------------------------------------ io
    @classmethod
    def create(cls, offer_path, kind="local", name=None):
        offer = json.loads(open(offer_path).read())
        stamp = time.strftime("%Y%m%d-%H%M%S")
        session = _slug(name, "st-%s" % stamp) if name else "st-%s" % stamp
        personas_list = personas.build(offer)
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
        box = session_obj._new_box(base_name, parent=None, persona=personas_list[0]["slug"])
        files = {
            "offer.json": json.dumps(offer, indent=2),
            "app/buyer.py": open(config.PROJECT / "fourteenthtake" / "app" / "buyer.py").read(),
            "state/transcript.json": "[]",
            "state/verdict.json": json.dumps(
                {"bought": 15, "stance": "cold", "turns": 0}, indent=2),
            "state/persona": personas_list[0]["slug"],
        }
        for persona in personas_list:
            files["personas/%s.json" % persona["slug"]] = json.dumps(persona, indent=2)
        box.put(files)
        state["boxes"][base_name]["persona"] = personas_list[0]["slug"]
        config.save_state(state)
        return session_obj

    @classmethod
    def load(cls):
        state = config.load_state()
        if not state.get("session"):
            raise SystemExit("no session yet — run `fourteenthtake init --offer offer.json`")
        return cls(state)

    def save(self):
        config.save_state(self.state)

    def _new_box(self, name, parent=None, persona=None, checkpoint=None):
        name = _slug(name)
        kind = self.state["kind"]
        if kind == "local":
            if parent:
                box = LocalBox(parent).fork(name, checkpoint)
            else:
                box = LocalBox(name)
        else:
            base = None
            if parent:
                base = self.box(parent)
            payload = {"name": name, "base_image": config.DEFAULT_IMAGE}
            data = (base or ArchilBox(None, name))._req(
                "POST", "/api/sandboxes?wait=true" if base is None else
                "/api/sandboxes/%s/fork?wait=true" % base.id,
                payload if base is None else {"name": name, "checkpoint": checkpoint},
                timeout=300)
            box = ArchilBox(data.get("sandbox_id"), data.get("name", name),
                            data.get("status", "pending"))
            if box.status() != "running":
                box._wait(("running",))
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
        if self.state["kind"] == "local":
            return LocalBox(name)
        info = self.state["boxes"][name]
        return ArchilBox(info["id"], name)

    def _park(self, name):
        """Pause a branch we are done with: paused time is free on Archil."""
        if self.state["kind"] != "archil" or name not in self.state["boxes"]:
            return
        try:
            self.box(name).pause()
        except Exception:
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

    # ----------------------------------------------------------- focus group
    def focus(self, answer, show=True):
        """Same answer, three buyers, each in its own branch of the same state."""
        marks = self.state["checkpoints"].get(self.active) or []
        if marks:
            checkpoint = marks[-1]
        else:
            checkpoint = self.checkpoint()
        parent = self.active
        results = []
        for persona in personas.ARCHETYPES:
            name = "%s-f%s" % (self.state["session"], persona["slug"])
            box = self._new_box(name, parent=parent, persona=persona["slug"],
                                checkpoint=checkpoint)
            box.put({"state/persona": persona["slug"]})
            self.save()
            results.append(self._run_buyer(box, answer=answer))
            self._park(name)
        self._park(parent)
        if show:
            for result in results:
                self._render(result)
        return results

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
            except Exception as exc:  # a deleted branch should not kill the report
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
