"""The app: local web server coordinating UI, micro-VM providers, and reports."""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import box as box_mod
from . import config, ingest, llm, personas, report
from .box import ArchilBox, DockerBox, HttpVmBox
from .session import Session

UI_FILE = pathlib.Path(__file__).resolve().parent / "ui" / "index.html"

UI_ROUTES = ("/", "/index.html", "/how-it-works", "/buyers", "/deal",
             "/brief", "/room", "/focus", "/report-view")
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


class Busy(Exception):
    pass


class App:
    def __init__(self, kind=None):
        self._fixed_kind = kind
        self.busy = threading.Lock()
        self.session = None
        self.last_upload = {}

    @property
    def kind(self):
        if self._fixed_kind:
            return self._fixed_kind
        return config.vm_provider()["kind"]

    # ------------------------------------------------------------- helpers
    def _offer_path(self):
        return config.STATE_DIR / "offer.json"

    def _opening_path(self):
        return config.STATE_DIR / "opening.json"

    def _focus_path(self):
        return config.STATE_DIR / "focus.json"

    def _brief_path(self):
        return config.STATE_DIR / "brief.json"

    def _docs_path(self):
        return config.STATE_DIR / "docs.json"

    def _room_cache_path(self):
        return config.STATE_DIR / "room_cache.json"

    def offer(self):
        try:
            return json.loads(self._offer_path().read_text())
        except (OSError, ValueError):
            return None

    def load(self):
        state = config.load_state()
        if state.get("session"):
            self.session = Session(state)
        else:
            self.session = None
        return self.session

    def require(self):
        session = self.load()
        if session is None:
            raise ValueError("No session yet — set up your brief first.")
        return session

    def provider(self):
        return config.model_provider()

    def _guard(self):
        if not self.busy.acquire(blocking=False):
            raise Busy("the evaluator is still answering your previous turn")

    def _release(self):
        try:
            self.busy.release()
        except RuntimeError:
            pass

    def _personas(self):
        return personas.build(self.offer() or {})

    def persona_for(self, slug):
        return personas.by_slug(self._personas(), slug)

    def _branch_persona(self, name=None):
        session = self.load()
        if not session:
            return None
        info = session.state["boxes"].get(name or session.active, {})
        return info.get("persona") or "number"

    def _read_opening(self, session_id, slug):
        try:
            doc = json.loads(self._opening_path().read_text())
            if isinstance(doc, dict) and "turn" in doc:
                if doc.get("session") == session_id and doc.get("persona") == slug:
                    return doc["turn"]
            elif isinstance(doc, dict) and doc.get("persona") == slug and doc.get("reply"):
                return doc
        except (OSError, ValueError):
            pass
        return None

    def _save_opening(self, session_id, slug, turn):
        config.STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._opening_path().write_text(json.dumps({
            "session": session_id,
            "persona": slug,
            "turn": turn,
        }))

    def _read_focus(self, session_id):
        try:
            doc = json.loads(self._focus_path().read_text())
            if doc.get("session") == session_id:
                return {"cards": doc.get("cards", []), "answer": doc.get("answer", "")}
        except (OSError, ValueError):
            pass
        return None

    def _read_brief(self, session_id):
        try:
            doc = json.loads(self._brief_path().read_text())
            if doc.get("session") == session_id:
                return doc.get("brief")
        except (OSError, ValueError):
            pass
        return None

    def _save_brief(self, session_id, brief):
        config.STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._brief_path().write_text(json.dumps({
            "session": session_id,
            "brief": brief,
        }))

    def _read_docs(self):
        try:
            return json.loads(self._docs_path().read_text())
        except (OSError, ValueError):
            return {"cv_text": "", "pitch_text": ""}

    def _save_docs(self, cv_text, pitch_text):
        config.STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._docs_path().write_text(json.dumps({
            "cv_text": (cv_text or "")[:ingest.MAX_CHARS],
            "pitch_text": (pitch_text or "")[:ingest.MAX_CHARS],
        }))

    def _read_room_cache(self, session_id, branch):
        try:
            doc = json.loads(self._room_cache_path().read_text())
            if doc.get("session") == session_id:
                raw = (doc.get("branches") or {}).get(branch)
                if isinstance(raw, dict):
                    return {k: v.encode() for k, v in raw.items() if isinstance(v, str)}
        except (OSError, ValueError):
            pass
        return None

    def _save_room_cache(self, session_id, branch, files: dict):
        config.STATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            doc = json.loads(self._room_cache_path().read_text())
            if doc.get("session") != session_id:
                doc = {"session": session_id, "branches": {}}
        except (OSError, ValueError):
            doc = {"session": session_id, "branches": {}}
        branches = doc.setdefault("branches", {})
        branches[branch] = {
            k: (v.decode(errors="replace") if isinstance(v, (bytes, bytearray)) else str(v))
            for k, v in files.items()
        }
        self._room_cache_path().write_text(json.dumps(doc))

    @staticmethod
    def _set_vm_status_cache(session, branch, vm_status):
        statuses = session.state.setdefault("vm_statuses", {})
        if statuses.get(branch) != vm_status:
            statuses[branch] = vm_status
            session.save()

    # ------------------------------------------------------------- actions
    def status(self):
        state = config.load_state()
        provider = self.provider()
        vm_cfg = config.vm_provider()
        archil_cfg = vm_cfg["archil"]
        docker_cfg = vm_cfg["docker"]
        http_cfg = vm_cfg["http"]
        boxes = state.get("boxes") or {}
        active = state.get("active")
        active_info = boxes.get(active, {})
        marks = (state.get("checkpoints") or {}).get(active) or []
        session_id = state.get("session")
        report_ready = bool(
            session_id and (config.PROJECT / "runs" / session_id / "report.html").exists()
        )
        backend = state.get("kind") or self.kind
        vm_status = "idle"
        if session_id and active:
            vm_status = (state.get("vm_statuses") or {}).get(active) or (
                "local" if backend == "local" else "running"
            )
            if backend == "local" and vm_status in ("running", "local"):
                try:
                    vm_status = box_mod.LocalBox(active).status()
                except Exception:
                    pass
        return {
            "session": session_id,
            "started": bool(session_id),
            "backend": backend,
            "default_backend": self.kind,
            "vm_provider": vm_cfg["kind"],
            "vm_source": vm_cfg["source"],
            "vm_status": vm_status,
            "region": archil_cfg["region"],
            "archil": bool(archil_cfg["key"]),
            "archil_source": archil_cfg.get("source", "none"),
            "archil_image": archil_cfg.get("image", config.DEFAULT_IMAGE),
            "archil_base": archil_cfg.get("base", ""),
            "docker_host": docker_cfg.get("host", ""),
            "docker_image": docker_cfg.get("image", config.DEFAULT_DOCKER_IMAGE),
            "http_vm": bool(http_cfg["url"]),
            "http_vm_url": http_cfg.get("url", ""),
            "http_vm_image": http_cfg.get("image", config.DEFAULT_IMAGE),
            "http_vm_source": http_cfg.get("source", "none"),
            "model": provider["model"] if provider["key"] else "offline",
            "model_kind": provider["kind"],
            "model_base": provider.get("base", ""),
            "model_source": provider.get("source", "none"),
            "model_ready": bool(provider["key"]),
            "branches": len(boxes),
            "active": active,
            "persona": active_info.get("persona"),
            "buyer": self.persona_for(active_info.get("persona") or "number")["name"]
                     if session_id else None,
            "checkpoints": len(marks),
            "can_rewind": len(marks) > 0,
            "report_ready": report_ready,
            "offer": self.offer(),
            "budget": 5,
        }

    def upload(self, filename, blob):
        if len(blob) > MAX_UPLOAD_BYTES:
            raise ValueError("file is too large (15 MB max)")
        got = ingest.text_from_bytes(filename, blob)
        self.last_upload = {"name": filename, **got}
        return {"name": filename, "kind": got["kind"], "chars": got["chars"],
                "text": got["text"]}

    def parse(self, text):
        return ingest.offer_from_text(text, "deck", self.provider())

    def start(self, payload):
        offer = ingest.offer_from_json(payload)
        if not (offer.get("company") or offer.get("product")):
            raise ValueError("enter a company or product name first")
        cv_text = (payload.get("cv_text") or "").strip()[:ingest.MAX_CHARS]
        pitch_text = (payload.get("pitch_text") or "").strip()[:ingest.MAX_CHARS]
        if not offer["what"]:
            if pitch_text:
                offer["what"] = " ".join(pitch_text.split())[:220]
            elif cv_text:
                offer["what"] = "%s interview / candidacy evaluation" % offer["company"]
            else:
                offer["what"] = "pitch evaluation for %s" % offer["company"]

        slug = (payload.get("persona") or "").strip() or None
        req_kind = (payload.get("backend") or "").strip().lower()
        if req_kind in config.VALID_VM_PROVIDERS:
            if req_kind == "archil" and not config.archil_config()["key"]:
                raise ValueError(
                    "The hosted practice space isn't connected yet. Add it in Connection settings, or choose \"On this device\"."
                )
            if req_kind == "http" and not config.http_vm_config()["url"]:
                raise ValueError(
                    "Add your own connection address first, or choose \"On this device\"."
                )
            use_kind = req_kind
        else:
            use_kind = self.kind

        docs = {}
        if cv_text:
            docs["docs/cv.txt"] = cv_text
        if pitch_text:
            docs["docs/pitch.txt"] = pitch_text

        self._guard()
        try:
            old = config.load_state()
            if old.get("boxes"):
                self._teardown(old)
            config.STATE_DIR.mkdir(parents=True, exist_ok=True)
            self._offer_path().write_text(json.dumps(offer, indent=2))
            self._save_docs(cv_text, pitch_text)
            try:
                self.session = Session.create(
                    str(self._offer_path()), kind=use_kind, persona=slug, docs=docs)
                brief = self.session.prepare()
                opening = self.session.intro(show=False)
            except Exception as exc:
                msg = str(exc)
                if use_kind == "archil" and any(
                    k in msg.lower() for k in ("limit", "quota", "maximum", "403", "429", "sandbox")
                ):
                    raise ValueError(
                        "Couldn't start the hosted practice space: %s — try 'Clear old spaces' or choose another option."
                        % msg
                    )
                if use_kind == "docker":
                    raise ValueError("Couldn't start the local setup: %s" % msg)
                if use_kind == "http":
                    raise ValueError("Couldn't connect to your own connection: %s" % msg)
                raise
        finally:
            self._release()
        turn = self._turn(opening)
        sid = self.session.state["session"]
        self._save_opening(sid, turn["persona"], turn)
        self._save_brief(sid, brief)
        self._set_vm_status_cache(self.session, self.session.active, "running")
        return {"brief": brief, "opening": turn, "status": self.status(), "room": self.room()}

    def reprepare(self, payload):
        self._guard()
        try:
            session = self.require()
            current_offer = self.offer() or {}
            merged = dict(current_offer)
            for key in ("mode", "company", "target_person", "product", "what", "price", "buyer", "claims", "ask"):
                if key in payload:
                    merged[key] = payload[key]
            offer = ingest.offer_from_json(merged)
            cv_text = (payload.get("cv_text") if "cv_text" in payload else self._read_docs().get("cv_text", "")).strip()[:ingest.MAX_CHARS]
            pitch_text = (payload.get("pitch_text") if "pitch_text" in payload else self._read_docs().get("pitch_text", "")).strip()[:ingest.MAX_CHARS]
            self._offer_path().write_text(json.dumps(offer, indent=2))
            self._save_docs(cv_text, pitch_text)
            files = {
                "offer.json": json.dumps(offer, indent=2),
                "docs/cv.txt": cv_text,
                "docs/pitch.txt": pitch_text,
            }
            for p in personas.build(offer):
                files["personas/%s.json" % p["slug"]] = json.dumps(p, indent=2)
            session.box().put(files)
            brief = session.prepare()
            self._save_brief(session.state["session"], brief)
            self._set_vm_status_cache(session, session.active, "running")
        finally:
            self._release()
        return {"brief": brief, "status": self.status(), "room": self.room()}

    def challenge(self, question, asked_by=""):
        question = (question or "").strip()
        if not question:
            raise ValueError("pick a question first")
        self._guard()
        try:
            session = self.require()
            session.set_question(question, asked_by)
            self._set_vm_status_cache(session, session.active, "running")
        finally:
            self._release()
        return {"status": self.status(), "room": self.room()}

    def power(self, action):
        """Directly pause, wake/resume, or stop the active branch's VM."""
        action = (action or "").strip().lower()
        if action not in ("pause", "resume", "stop"):
            raise ValueError("unknown power action %r; expected pause, resume, or stop" % action)
        self._guard()
        try:
            session = self.require()
            box = session.box()
            kind = session.state.get("kind") or "local"
            if action == "pause":
                token = box.pause()
                if token:
                    marks = session.state["checkpoints"].setdefault(session.active, [])
                    if not marks or marks[-1] != token:
                        marks.append(token)
                        session.state["checkpoints"][session.active] = marks[-2:]
                vm_status = "paused"
                self._set_vm_status_cache(session, session.active, vm_status)
                return {
                    "action": "pause",
                    "vm_status": vm_status,
                    "vm_provider": kind,
                    "status": self.status(),
                }
            if action == "resume":
                box.resume()
                vm_status = box.status()
                self._set_vm_status_cache(session, session.active, vm_status)
                return {
                    "action": "resume",
                    "vm_status": vm_status,
                    "vm_provider": kind,
                    "status": self.status(),
                    "room": self.room(),
                }
            box.stop()
            vm_status = "stopped"
            self._set_vm_status_cache(session, session.active, vm_status)
            return {
                "action": "stop",
                "vm_status": vm_status,
                "vm_provider": kind,
                "status": self.status(),
            }
        finally:
            self._release()

    def check_byok(self):
        vm_cfg = config.vm_provider()
        archil_cfg = vm_cfg["archil"]
        docker_cfg = vm_cfg["docker"]
        http_cfg = vm_cfg["http"]
        provider = self.provider()

        archil_res = {
            "configured": bool(archil_cfg["key"]),
            "source": archil_cfg.get("source", "none"),
            "region": archil_cfg["region"],
            "ok": False,
            "sandboxes": None,
            "error": "",
        }
        if archil_cfg["key"]:
            try:
                sbs = ArchilBox.list_sandboxes(limit=10)
                archil_res["ok"] = True
                archil_res["sandboxes"] = len(sbs)
            except Exception as exc:
                archil_res["error"] = str(exc)[:220]

        docker_res = {
            "configured": True,
            "host": docker_cfg.get("host", ""),
            "image": docker_cfg.get("image", config.DEFAULT_DOCKER_IMAGE),
            "ok": False,
            "version": "",
            "containers": 0,
            "error": "",
        }
        try:
            docker_res["version"] = DockerBox.daemon_info()
            docker_res["containers"] = len(DockerBox.list_sandboxes(limit=20))
            docker_res["ok"] = True
        except Exception as exc:
            docker_res["error"] = str(exc)[:220]

        http_res = {
            "configured": bool(http_cfg["url"]),
            "url": http_cfg.get("url", ""),
            "image": http_cfg.get("image", config.DEFAULT_IMAGE),
            "ok": False,
            "sandboxes": 0,
            "error": "",
        }
        if http_cfg["url"]:
            try:
                sbs = HttpVmBox.list_sandboxes(limit=20)
                http_res["ok"] = True
                http_res["sandboxes"] = len(sbs)
            except Exception as exc:
                http_res["error"] = str(exc)[:220]

        model_res = {
            "configured": bool(provider["key"]),
            "source": provider.get("source", "none"),
            "kind": provider["kind"],
            "model": provider["model"],
            "base": provider.get("base", ""),
            "ok": False,
            "error": "",
        }
        if provider["key"]:
            try:
                llm.ping(provider, timeout=20)
                model_res["ok"] = True
            except Exception as exc:
                model_res["error"] = str(exc)[:220]

        return {
            "vm_provider": vm_cfg["kind"],
            "archil": archil_res,
            "docker": docker_res,
            "http_vm": http_res,
            "model": model_res,
            "status": self.status(),
        }

    def sandboxes(self, kind=None):
        state = config.load_state()
        use_kind = (kind or state.get("kind") or self.kind).lower()
        if use_kind == "local":
            return {"kind": "local", "archil": False, "sandboxes": [
                {"name": name, "status": box_mod.LocalBox(name).status()}
                for name in (state.get("boxes") or {})
            ]}
        if use_kind == "archil" and not config.archil_config()["key"]:
            return {"kind": "archil", "archil": False, "sandboxes": []}
        if use_kind == "http" and not config.http_vm_config()["url"]:
            return {"kind": "http", "archil": False, "sandboxes": []}
        boxes = box_mod.list_provider_sandboxes(use_kind)
        return {"kind": use_kind, "archil": (use_kind == "archil"), "sandboxes": boxes}

    def prune_sandboxes(self, include_active=False, kind=None):
        state = config.load_state()
        use_kind = (kind or "").lower()
        if not use_kind:
            if config.archil_config()["key"] and state.get("kind") in (None, "archil"):
                use_kind = "archil"
            else:
                use_kind = state.get("kind") or self.kind
        if use_kind == "local":
            return {"kind": "local", "deleted": 0, "sandboxes": []}
        if use_kind == "archil" and not config.archil_config()["key"]:
            return {"kind": "archil", "deleted": 0, "sandboxes": []}
        if use_kind == "http" and not config.http_vm_config()["url"]:
            return {"kind": "http", "deleted": 0, "sandboxes": []}
        keep_ids = set()
        keep_names = set()
        if not include_active:
            for name, info in (state.get("boxes") or {}).items():
                keep_names.add(name)
                if info.get("id"):
                    keep_ids.add(info["id"])
        deleted = 0
        for sb in box_mod.list_provider_sandboxes(use_kind):
            sid = sb.get("sandbox_id") or sb.get("id") or sb.get("name")
            sname = sb.get("name", "")
            if (sid and sid in keep_ids) or (sname and sname in keep_names):
                continue
            try:
                box_mod.delete_provider_sandbox(use_kind, sid, sname)
                deleted += 1
            except (Exception, SystemExit):
                pass
        remaining = box_mod.list_provider_sandboxes(use_kind)
        return {"kind": use_kind, "deleted": deleted, "sandboxes": remaining}

    def intro(self):
        session = self.require()
        slug = self._branch_persona() or "number"
        cached_turn = self._read_opening(session.state["session"], slug)
        if cached_turn:
            return {"turn": cached_turn, "status": self.status()}
        self._guard()
        try:
            session = self.require()
            result = session.intro(show=False)
            self._set_vm_status_cache(session, session.active, "running")
        finally:
            self._release()
        turn = self._turn(result)
        self._save_opening(session.state["session"], slug, turn)
        return {"turn": turn, "status": self.status()}

    def answer(self, text):
        text = (text or "").strip()
        if not text:
            raise ValueError("say something first")
        self._guard()
        try:
            session = self.require()
            result = session.say(text, show=False)
            self._set_vm_status_cache(session, session.active, "running")
        finally:
            self._release()
        return {"turn": self._turn(result), "status": self.status(), "room": self.room()}

    def rewind(self):
        self._guard()
        try:
            session = self.require()
            undone = ""
            try:
                files = session.box().get(["state/transcript.json"])
                turns = json.loads(files.get("state/transcript.json") or b"[]")
                if turns:
                    undone = turns[-1].get("you", "")
            except (Exception, SystemExit):
                pass
            prev = session.active
            branch = session.rewind(1)
            if session.state.get("kind") != "local":
                self._set_vm_status_cache(session, prev, "paused")
            self._set_vm_status_cache(session, branch, "running")
        finally:
            self._release()
        return {"branch": branch, "undone": undone, "status": self.status(),
                "room": self.room()}

    def switch(self, slug):
        slug = (slug or "").strip().lower()
        self._guard()
        try:
            session = self.require()
            prev = session.active
            branch = session.switch(slug)
            if session.state.get("kind") != "local":
                self._set_vm_status_cache(session, prev, "paused")
            self._set_vm_status_cache(session, branch, "running")
            files = session.box().get(["state/transcript.json"])
            turns = json.loads(files.get("state/transcript.json") or b"[]")
            if not turns and not self._read_opening(session.state["session"], slug):
                opening = session.intro(show=False)
                self._save_opening(session.state["session"], slug, self._turn(opening))
        finally:
            self._release()
        return {"branch": branch, "status": self.status(), "room": self.room()}

    def checkout(self, branch):
        branch = (branch or "").strip()
        self._guard()
        try:
            session = self.require()
            if branch not in session.state["boxes"]:
                raise ValueError("unknown branch: %s" % branch)
            prev = session.active
            if prev != branch:
                session._park(prev)
                if session.state.get("kind") != "local":
                    self._set_vm_status_cache(session, prev, "paused")
            session.state["active"] = branch
            session.save()
        finally:
            self._release()
        return {"branch": branch, "status": self.status(), "room": self.room()}

    def focus(self, text):
        text = (text or "").strip()
        if not text:
            raise ValueError("the focus group needs an answer to test")
        self._guard()
        try:
            session = self.require()
            out = session.focus(text, show=False)
            if isinstance(out, dict) and "results" in out:
                results = out.get("results") or []
                synthesis = out.get("synthesis") or {}
            else:
                results = out or []
                synthesis = {}
            self._set_vm_status_cache(session, session.active,
                                      "paused" if session.state.get("kind") != "local" else "running")
        finally:
            self._release()
        cards = []
        for result in results:
            persona = self.persona_for(result.get("persona", "number"))
            cards.append({"persona": persona, "turn": self._turn(result)})
        cards.sort(key=lambda c: -c["turn"]["bought"])
        config.STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._focus_path().write_text(json.dumps({
            "session": session.state["session"],
            "answer": text,
            "cards": cards,
            "synthesis": synthesis,
        }))
        return {"cards": cards, "answer": text, "synthesis": synthesis, "status": self.status()}

    def export(self):
        self._guard()
        try:
            session = self.require()
            data = session.collect()
            data["generated_at"] = time.strftime("%Y-%m-%d %H:%M")
            out_dir = config.PROJECT / "runs" / data["session"]
            out_dir.mkdir(parents=True, exist_ok=True)
            report.render(data, out_dir / "report.html")
            report.scorecard(data, out_dir / "scorecard.md")
            (out_dir / "session.json").write_text(json.dumps(data, indent=2))
        finally:
            self._release()
        return {"session": data["session"], "stats": report.summary(data),
                "generated_at": data["generated_at"], "status": self.status()}

    def room(self):
        session = self.load()
        if not session:
            return None
        box = session.box()
        kind = session.state.get("kind") or "local"
        sid = session.state["session"]
        try:
            vm_status = box.status()
        except (RuntimeError, SystemExit, OSError) as exc:
            raise ValueError(
                "Saved session (%s) VM is unavailable: %s" % (session.active, exc)
            )
        self._set_vm_status_cache(session, session.active, vm_status)

        files = None
        if vm_status in ("paused", "stopped") and kind != "local":
            files = self._read_room_cache(sid, session.active)
            if files is None and vm_status == "stopped":
                raise ValueError(
                    "Saved session (%s) VM is stopped — click Wake VM or start a new session."
                    % session.active
                )
        if files is None:
            try:
                files = box.get(["state/transcript.json", "state/verdict.json",
                                 "state/persona", "state/memory.md",
                                 "state/brief.json", "state/pending_question.json"])
            except (RuntimeError, SystemExit, OSError) as exc:
                raise ValueError(
                    "Your saved session couldn't be opened right now: %s" % (exc,)
                )
            self._save_room_cache(sid, session.active, files)

        transcript = json.loads(files.get("state/transcript.json") or b"[]")
        verdict = json.loads(files.get("state/verdict.json") or b"{}")
        slug = (files.get("state/persona") or b"number").decode(errors="replace").strip() or "number"
        persona = self.persona_for(slug)
        memory = (files.get("state/memory.md") or b"").decode(errors="replace")
        try:
            brief = json.loads(files.get("state/brief.json") or b"{}")
        except ValueError:
            brief = {}
        if not brief.get("questions"):
            brief = self._read_brief(sid) or {}
        try:
            pending_question = json.loads(files.get("state/pending_question.json") or b"{}")
        except ValueError:
            pending_question = {}
        marks = (session.state.get("checkpoints") or {}).get(session.active) or []
        opening = self._read_opening(sid, slug) or {
            "reply": persona.get("opening", ""),
            "buyer": persona.get("name", "Evaluator"),
            "persona": slug,
            "bought": 15,
            "stance": "cold",
            "objection": persona.get("default_objection", ""),
            "note": "",
            "offline": False,
        }
        branches = []
        for b_name, info in session.state.get("boxes", {}).items():
            if re.search(r"-f(target|number|skeptic|champion)$", b_name):
                continue
            branches.append({
                "name": b_name,
                "parent": info.get("parent"),
                "persona": info.get("persona") or "number",
                "created": info.get("created", ""),
                "active": b_name == session.active,
                "checkpoints": len((session.state.get("checkpoints") or {}).get(b_name) or []),
            })
        branches.sort(key=lambda b: (b["created"], b["name"]))
        return {
            "branch": session.active,
            "vm_provider": kind,
            "vm_status": vm_status,
            "persona": persona,
            "personas": [{"slug": p["slug"], "name": p["name"], "role": p["role"]}
                         for p in self._personas()],
            "opening": opening,
            "pending_question": pending_question if pending_question.get("question") else None,
            "brief": brief if brief.get("questions") or brief.get("gaps") else None,
            "docs": self._read_docs(),
            "turns": transcript,
            "verdict": verdict,
            "memory": memory,
            "can_rewind": len(marks) > 0,
            "checkpoints": len(marks),
            "branches": branches,
            "focus": self._read_focus(sid),
        }

    def reset(self):
        self._guard()
        try:
            state = config.load_state()
            self._teardown(state)
        finally:
            self._release()
        return {"status": self.status()}

    def _teardown(self, state):
        session = Session(state) if state.get("boxes") else None
        if session:
            for name in sorted(state["boxes"], key=lambda n: -len(n)):
                try:
                    box = session.box(name)
                    box.delete()
                except (Exception, SystemExit):
                    pass
        shutil.rmtree(config.STATE_DIR / "local", ignore_errors=True)
        config.STATE_FILE.unlink(missing_ok=True)
        self._opening_path().unlink(missing_ok=True)
        self._focus_path().unlink(missing_ok=True)
        self._brief_path().unlink(missing_ok=True)
        self._docs_path().unlink(missing_ok=True)
        self._offer_path().unlink(missing_ok=True)
        self._room_cache_path().unlink(missing_ok=True)
        self.session = None

    @staticmethod
    def _turn(result):
        return {
            "reply": result.get("reply", ""),
            "buyer": result.get("buyer_name", "Evaluator"),
            "persona": result.get("persona", ""),
            "bought": int(result.get("bought", 0)),
            "stance": result.get("stance", "cold"),
            "objection": result.get("objection", ""),
            "note": result.get("note", ""),
            "offline": bool(result.get("offline")),
        }


# ------------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    server_version = "Retaken/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def app(self):
        return self.server.app

    def log_message(self, fmt, *args):
        if self.server.quiet:
            return
        print("  %s" % (fmt % args))

    # ------------------------------------------------------------- plumbing
    def _send(self, body, content_type, code=200):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload, code=200):
        self._send(json.dumps(payload), "application/json", code)

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("invalid Content-Length")
        if length <= 0:
            return b""
        if length > MAX_UPLOAD_BYTES:
            raise ValueError("request body is too large (15 MB max)")
        return self.rfile.read(length)

    def _payload(self):
        raw = self._body()
        if not raw:
            return {}
        try:
            return json.loads(raw.decode())
        except ValueError:
            return {}

    def _extract_byok(self):
        return {
            "vm_provider": self.headers.get("X-VM-Provider", ""),
            "archil_key": self.headers.get("X-Archil-Key", ""),
            "archil_region": self.headers.get("X-Archil-Region", ""),
            "archil_base": self.headers.get("X-Archil-Base", ""),
            "archil_image": self.headers.get("X-Archil-Image", ""),
            "docker_host": self.headers.get("X-Docker-Host", ""),
            "docker_image": self.headers.get("X-Docker-Image", ""),
            "vm_url": self.headers.get("X-VM-Url", ""),
            "vm_token": self.headers.get("X-VM-Token", ""),
            "vm_image": self.headers.get("X-VM-Image", ""),
            "vm_header": self.headers.get("X-VM-Header", ""),
            "model_provider": self.headers.get("X-Model-Provider", ""),
            "model_key": self.headers.get("X-Model-Key", ""),
            "model_base": self.headers.get("X-Model-Base", ""),
            "model_name": self.headers.get("X-Model-Name", ""),
        }

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        token = None
        try:
            token = config.push_byok(self._extract_byok())
            if path in UI_ROUTES:
                return self._send(UI_FILE.read_text(), "text/html; charset=utf-8")
            if path == "/api/status":
                return self._json(self.app.status())
            if path == "/api/room":
                room = self.app.room()
                return self._json({"room": room, "status": self.app.status()})
            if path == "/api/focus":
                status = self.app.status()
                cached = self.app._read_focus(status.get("session")) if status.get("session") else None
                return self._json({"focus": cached, "status": status})
            if path == "/api/sandboxes":
                kind = (qs.get("kind") or [None])[0]
                return self._json(self.app.sandboxes(kind=kind))
            if path in ("/report", "/report/"):
                return self._serve_run("report.html", "text/html; charset=utf-8")
            if path == "/scorecard":
                return self._serve_run("scorecard.md", "text/markdown; charset=utf-8")
            if path == "/session.json":
                return self._serve_run("session.json", "application/json; charset=utf-8")
            if path == "/favicon.ico":
                return self._send(b"", "image/x-icon", 204)
            return self._json({"error": "not found"}, 404)
        except (SystemExit, ValueError) as exc:
            return self._json({"error": str(exc) or "bad request"}, 400)
        except Exception as exc:
            return self._json({"error": str(exc)}, 500)
        finally:
            config.pop_byok(token)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        token = None
        try:
            token = config.push_byok(self._extract_byok())
            if path == "/api/upload":
                name = urllib.parse.unquote(self.headers.get("X-Filename") or "deck")
                return self._json(self.app.upload(name, self._body()))
            payload = self._payload()
            if path == "/api/byok/check":
                return self._json(self.app.check_byok())
            if path == "/api/parse":
                return self._json(self.app.parse(payload.get("text", "")))
            if path == "/api/start":
                return self._json(self.app.start(payload))
            if path == "/api/prepare":
                return self._json(self.app.reprepare(payload))
            if path == "/api/challenge":
                return self._json(self.app.challenge(
                    payload.get("question", ""), payload.get("asked_by", "")))
            if path == "/api/sandbox/power":
                return self._json(self.app.power(payload.get("action", "")))
            if path == "/api/sandboxes/prune":
                return self._json(self.app.prune_sandboxes(
                    bool(payload.get("include_active")),
                    kind=payload.get("kind"),
                ))
            if path == "/api/intro":
                return self._json(self.app.intro())
            if path == "/api/answer":
                return self._json(self.app.answer(payload.get("text", "")))
            if path == "/api/rewind":
                return self._json(self.app.rewind())
            if path == "/api/switch":
                return self._json(self.app.switch(payload.get("persona", "")))
            if path == "/api/checkout":
                return self._json(self.app.checkout(payload.get("branch", "")))
            if path == "/api/focus":
                return self._json(self.app.focus(payload.get("text", "")))
            if path == "/api/export":
                return self._json(self.app.export())
            if path == "/api/reset":
                return self._json(self.app.reset())
            return self._json({"error": "not found"}, 404)
        except Busy as exc:
            return self._json({"error": str(exc)}, 409)
        except (SystemExit, ValueError) as exc:
            return self._json({"error": str(exc) or "that did not work"}, 400)
        except Exception as exc:
            return self._json({"error": "%s: %s" % (type(exc).__name__, exc)}, 500)
        finally:
            config.pop_byok(token)

    def _serve_run(self, filename, content_type):
        status = self.app.status()
        if not status.get("session"):
            return self._json({"error": "no session yet"}, 404)
        path = config.PROJECT / "runs" / status["session"] / filename
        if not path.exists():
            return self._json(
                {"error": "export the report first"}, 404)
        return self._send(path.read_bytes(), content_type)


def serve(host="127.0.0.1", port=8765, kind=None, quiet=False, open_browser=True):
    if not UI_FILE.exists():
        raise SystemExit("the UI file is missing: %s" % UI_FILE)
    app = App(kind=kind)
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.app = app
    httpd.quiet = quiet
    httpd.daemon_threads = True
    url = "http://%s:%d/" % (host, port)
    print("Retaken is running at %s" % url)
    print("  backend %s · model %s" % (app.kind,
                                       app.provider()["model"]
                                       if app.provider()["key"] else "offline"))
    if open_browser:
        try:
            import webbrowser
            threading.Timer(0.6, lambda: webbrowser.open(url)).start()
        except Exception:
            pass
    print("  ctrl-c to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped — active VMs remain paused, not deleted")
    finally:
        httpd.server_close()
    return httpd
