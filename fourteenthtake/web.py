"""The app: a local web server that runs the whole journey in one window.

Upload a deck, get a buyer, take an answer back, run the focus group, keep the
report. Everything the CLI can do is a click here, and the browser never talks
to Archil directly — every sandbox operation stays on this side.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, ingest, llm, personas, report
from .session import Session

UI_FILE = pathlib.Path(__file__).resolve().parent / "ui" / "index.html"


class Busy(Exception):
    pass


class App:
    def __init__(self, kind=None):
        self.kind = kind or ("archil" if config.archil_config()["key"] else "local")
        self.busy = threading.Lock()
        self.session = None
        self.last_upload = {}

    # ------------------------------------------------------------- helpers
    def _offer_path(self):
        return config.STATE_DIR / "offer.json"

    def offer(self):
        path = self._offer_path()
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return None

    def load(self):
        if self.session is None:
            state = config.load_state()
            if state.get("session"):
                self.session = Session(state)
        return self.session

    def require(self):
        session = self.load()
        if session is None:
            raise ValueError("no session yet — start one from the deal page first")
        return session

    def provider(self):
        return config.model_provider()

    def _guard(self):
        if not self.busy.acquire(blocking=False):
            raise Busy("the buyer is still answering the last thing you said")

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

    # ------------------------------------------------------------- actions
    def status(self):
        state = config.load_state()
        provider = self.provider()
        cfg = config.archil_config()
        boxes = state.get("boxes") or {}
        active = state.get("active")
        active_info = boxes.get(active, {})
        return {
            "session": state.get("session"),
            "started": bool(state.get("session")),
            "backend": state.get("kind") or self.kind,
            "region": cfg["region"],
            "archil": bool(cfg["key"]),
            "model": provider["model"] if provider["key"] else "offline",
            "model_ready": bool(provider["key"]),
            "branches": len(boxes),
            "active": active,
            "persona": active_info.get("persona"),
            "buyer": self.persona_for(active_info.get("persona") or "number")["name"]
                     if state.get("session") else None,
            "offer": self.offer(),
            "budget": 5,
        }

    def upload(self, filename, blob):
        got = ingest.text_from_bytes(filename, blob)
        self.last_upload = {"name": filename, **got}
        return {"name": filename, "kind": got["kind"], "chars": got["chars"],
                "text": got["text"]}

    def parse(self, text):
        return ingest.offer_from_text(text, "deck", self.provider())

    def start(self, payload):
        offer = ingest.offer_from_json(payload)
        if not offer["product"]:
            raise ValueError("give the deal a name")
        if not offer["what"]:
            offer["what"] = "what the deck describes"
        config.STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._offer_path().write_text(json.dumps(offer, indent=2))

        old = config.load_state()
        if old.get("boxes"):
            self._teardown(old)

        self._guard()
        try:
            self.session = Session.create(str(self._offer_path()), kind=self.kind)
            opening = self.session.intro(show=False)
        finally:
            self._release()
        turn = self._turn(opening)
        (config.STATE_DIR / "opening.json").write_text(json.dumps(turn))
        return {"opening": turn, "status": self.status(), "room": self.room()}

    def intro(self):
        cached = config.STATE_DIR / "opening.json"
        if cached.exists():
            try:
                turn = json.loads(cached.read_text())
                return {"turn": turn, "status": self.status()}
            except Exception:
                pass
        self._guard()
        try:
            session = self.require()
            result = session.intro(show=False)
        finally:
            self._release()
        turn = self._turn(result)
        cached.write_text(json.dumps(turn))
        return {"turn": turn, "status": self.status()}

    def answer(self, text):
        text = (text or "").strip()
        if not text:
            raise ValueError("say something first")
        self._guard()
        try:
            session = self.require()
            result = session.say(text, show=False)
        finally:
            self._release()
        return {"turn": self._turn(result), "status": self.status()}

    def rewind(self):
        self._guard()
        try:
            session = self.require()
            branch = session.rewind(1)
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
            results = session.focus(text, show=False)
        finally:
            self._release()
        cards = []
        for result in results:
            persona = self.persona_for(result.get("persona", "number"))
            cards.append({"persona": persona, "turn": self._turn(result)})
        cards.sort(key=lambda c: -c["turn"]["bought"])
        return {"cards": cards, "answer": text, "status": self.status()}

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
        return {"session": data["session"], "stats": report.summary(data)}

    def room(self):
        session = self.load()
        if not session:
            return None
        box = session.box()
        files = box.get(["state/transcript.json", "state/verdict.json",
                         "state/persona"])
        transcript = json.loads(files.get("state/transcript.json", b"[]"))
        verdict = json.loads(files.get("state/verdict.json", b"{}"))
        slug = files.get("state/persona", b"number").decode(errors="replace").strip()
        return {
            "branch": session.active,
            "persona": self.persona_for(slug or "number"),
            "turns": transcript,
            "verdict": verdict,
        }

    def reset(self):
        state = config.load_state()
        self._teardown(state)
        return {"status": self.status()}

    def _teardown(self, state):
        session = Session(state) if state.get("boxes") else None
        if session:
            for name in sorted(state["boxes"], key=lambda n: -len(n)):
                try:
                    box = session.box(name)
                    box.delete()
                except Exception:
                    pass
        shutil.rmtree(config.STATE_DIR / "local", ignore_errors=True)
        config.STATE_FILE.unlink(missing_ok=True)
        (config.STATE_DIR / "opening.json").unlink(missing_ok=True)
        (config.STATE_DIR / "offer.json").unlink(missing_ok=True)
        self.session = None

    @staticmethod
    def _turn(result):
        return {
            "reply": result.get("reply", ""),
            "buyer": result.get("buyer_name", "Buyer"),
            "persona": result.get("persona", ""),
            "bought": int(result.get("bought", 0)),
            "stance": result.get("stance", "cold"),
            "objection": result.get("objection", ""),
            "note": result.get("note", ""),
            "offline": bool(result.get("offline")),
        }


# ------------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    server_version = "FourteenthTake/1.0"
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
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return b""
        return self.rfile.read(length)

    def _payload(self):
        raw = self._body()
        if not raw:
            return {}
        try:
            return json.loads(raw.decode())
        except ValueError:
            return {}

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                return self._send(UI_FILE.read_text(), "text/html; charset=utf-8")
            if path == "/api/status":
                return self._json(self.app.status())
            if path == "/api/room":
                room = self.app.room()
                return self._json({"room": room, "status": self.app.status()})
            if path in ("/report", "/report/"):
                return self._serve_run("report.html", "text/html; charset=utf-8")
            if path == "/scorecard":
                return self._serve_run("scorecard.md", "text/markdown; charset=utf-8")
            if path == "/favicon.ico":
                return self._send(b"", "image/x-icon", 204)
            return self._json({"error": "not found"}, 404)
        except Exception as exc:
            return self._json({"error": str(exc)}, 500)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/upload":
                name = urllib.parse.unquote(self.headers.get("X-Filename") or "deck")
                return self._json(self.app.upload(name, self._body()))
            payload = self._payload()
            if path == "/api/parse":
                return self._json(self.app.parse(payload.get("text", "")))
            if path == "/api/start":
                return self._json(self.app.start(payload))
            if path == "/api/intro":
                return self._json(self.app.intro())
            if path == "/api/answer":
                return self._json(self.app.answer(payload.get("text", "")))
            if path == "/api/rewind":
                return self._json(self.app.rewind())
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
    print("14th Take is running at %s" % url)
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
        print("\nstopped — sandboxes are paused, not deleted")
    finally:
        httpd.server_close()
    return httpd
