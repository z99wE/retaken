"""`retaken` — pitch & interview rehearsal where the evaluator's memory can be rewound."""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys

from . import config, personas, report
from .session import Session, DIM, OFF, BOLD, GREEN, RED, YELLOW

PROG = "retaken"


def _head(title):
    print("\n%s%s%s" % (BOLD, title, OFF))


def cmd_doctor(args):
    provider = config.model_provider()
    cfg = config.archil_config()
    state = config.load_state()
    print("%s doctor" % PROG)
    print()
    print("  python           %s" % sys.version.split()[0])
    print("  project          %s" % config.PROJECT)
    print("  ARCHIL_API_KEY   %s" % ("present (%s…)" % cfg["key"][:11] if cfg["key"] else "missing")
          )
    print("  ARCHIL_REGION    %s" % cfg["region"])
    print("  control plane    %s" % cfg["host"])
    print("  model            %s %s" % (provider["kind"],
                                        "(%s)" % provider["model"] if provider["key"] else
                                        "(no key — offline heuristic buyer)"))
    print("  session          %s" % (state.get("session") or "none"))
    print("  backend          %s" % (state.get("kind") or "none"))
    npx = shutil.which("npx")
    print("  npx              %s" % (npx or "missing (only needed against real sandboxes)"))
    if cfg["key"]:
        try:
            from .box import ArchilBox
            data = ArchilBox(None, "doctor")._req("GET", "/api/sandboxes?limit=1", timeout=15)
            found = len(data.get("sandboxes", []))
            print("  live check       key accepted · %d sandbox(es) on this account" % found)
        except Exception as exc:
            print("  live check       failed: %s" % str(exc)[:160])
    if not provider["key"]:
        print()
        print("  Set OPENAI_API_KEY (or ANTHROPIC_API_KEY) in .env to use a real buyer.")
    if not cfg["key"]:
        print("  Set ARCHIL_API_KEY in .env, or run everything with --local.")


def cmd_init(args):
    kind = "local" if args.local else config.vm_provider()["kind"]
    if kind == "archil" and not config.archil_config()["key"]:
        raise SystemExit("ARCHIL_API_KEY is not set. Add it to .env, or pass --local.")
    offer_path = pathlib.Path(args.offer)
    if not offer_path.exists():
        raise SystemExit("offer file not found: %s" % offer_path)
    print("seeding the room on %s…" % ("a local directory" if kind == "local" else "an Archil sandbox"))
    session = Session.create(str(offer_path), kind=kind, name=args.name)
    print("  session   %s" % session.state["session"])
    print("  base      %s" % session.state["active"])
    print("  personas  %s" % ", ".join(p["name"] for p in personas.build(
        json.loads(offer_path.read_text()))))
    print()
    print("next: %s practice" % PROG)


def cmd_say(args):
    session = Session.load()
    session.say(args.text)


def cmd_intro(args):
    session = Session.load()
    session.intro()


def cmd_rewind(args):
    session = Session.load()
    name = session.rewind(args.depth)
    marks = session.state["checkpoints"].get(session.state["boxes"][name]["parent"], [])
    print("%srewound%s → branch %s (from checkpoint %s)" %
          (GREEN, OFF, name, marks[-args.depth] if marks else "?"))
    print("%sthe buyer remembers only what happened before the answer you took back%s"
          % (DIM, OFF))


def cmd_switch(args):
    session = Session.load()
    name = session.switch(args.persona)
    print("now talking to %s (branch %s)" % (args.persona, name))


def cmd_focus(args):
    session = Session.load()
    _head("one answer, three buyers")
    session.focus(args.text)


def cmd_tree(args):
    session = Session.load()
    print(session.tree())


def cmd_export(args):
    session = Session.load()
    data = session.collect()
    data["generated_at"] = __import__("time").strftime("%Y-%m-%d %H:%M")
    out_dir = pathlib.Path(args.out) if args.out else config.PROJECT / "runs" / data["session"]
    out_dir.mkdir(parents=True, exist_ok=True)
    report.render(data, out_dir / "report.html")
    report.scorecard(data, out_dir / "scorecard.md")
    (out_dir / "session.json").write_text(json.dumps(data, indent=2))
    stats = report.summary(data)
    print("wrote %s" % (out_dir / "report.html"))
    print("wrote %s" % (out_dir / "scorecard.md"))
    print()
    print("  branches %d   turns %d   best %d%%   rewinds %d   rewind gain %+d"
          % (stats["branches"], stats["turns"], stats["best"],
             stats["rewinds"], stats["rewind_gain"]))


def cmd_web(args):
    from . import web
    kind = "local" if args.local else None
    web.serve(port=args.port, kind=kind, open_browser=not args.no_open)


def cmd_practice(args):
    session = Session.load()
    print("%sRetaken%s — %s" % (BOLD, OFF,
                                   session.state.get("session", "session")))
    print("%s/rewind  /tree  /focus <answer>  /who <persona>  /export  /quit%s"
          % (DIM, OFF))
    session.intro()
    while True:
        try:
            text = input("\nyou > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text in ("/quit", "/exit"):
            break
        if text == "/rewind":
            cmd_rewind(argparse.Namespace(depth=1))
            continue
        if text == "/tree":
            print(session.tree())
            continue
        if text == "/export":
            cmd_export(argparse.Namespace(out=""))
            continue
        if text.startswith("/focus "):
            session.focus(text[len("/focus "):])
            continue
        if text.startswith("/who "):
            name = session.switch(text[len("/who "):])
            session.intro()
            continue
        session.say(text)
    print("%severy branch is still on disk: run /export before quitting next time%s"
          % (DIM, OFF))


def cmd_destroy(args):
    session = Session.load()
    depth = {}
    for name, info in session.state["boxes"].items():
        level, parent = 0, info.get("parent")
        while parent:
            level += 1
            parent = session.state["boxes"].get(parent, {}).get("parent")
        depth[name] = level
    for name in sorted(session.state["boxes"], key=lambda n: -depth[n]):
        try:
            session.box(name).delete()
        except Exception as exc:
            print("  %s: %s" % (name, exc))
    if session.state.get("kind") == "local":
        shutil.rmtree(config.STATE_DIR / "local", ignore_errors=True)
    config.STATE_FILE.unlink(missing_ok=True)
    print("deleted")


def main(argv=None):
    parser = argparse.ArgumentParser(prog=PROG, description=__doc__)
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("doctor", help="show config and what is wired up")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("init", help="create a sandbox and seed the room")
    p.add_argument("--offer", required=True)
    p.add_argument("--local", action="store_true", help="use a local directory instead of Archil")
    p.add_argument("--name", default=None)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("web", help="open the app: upload a deck, practise, export")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--local", action="store_true", help="use local directories, not Archil")
    p.add_argument("--no-open", action="store_true")
    p.set_defaults(func=cmd_web)

    p = sub.add_parser("practice", help="interactive pitch loop")
    p.set_defaults(func=cmd_practice)

    p = sub.add_parser("say", help="say one thing to the current buyer")
    p.add_argument("text")
    p.set_defaults(func=cmd_say)

    p = sub.add_parser("intro", help="get the buyer's opening line")
    p.set_defaults(func=cmd_intro)

    p = sub.add_parser("rewind", help="fork from the checkpoint before the last answer")
    p.add_argument("depth", nargs="?", type=int, default=1)
    p.set_defaults(func=cmd_rewind)

    p = sub.add_parser("switch", help="put a different buyer in the room")
    p.add_argument("persona", choices=[a["slug"] for a in personas.ARCHETYPES])
    p.set_defaults(func=cmd_switch)

    p = sub.add_parser("focus", help="run one answer past all three buyers")
    p.add_argument("text")
    p.set_defaults(func=cmd_focus)

    p = sub.add_parser("tree", help="show the branch tree")
    p.set_defaults(func=cmd_tree)

    p = sub.add_parser("export", help="write report.html and scorecard.md")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("destroy", help="delete every sandbox in this session")
    p.set_defaults(func=cmd_destroy)

    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        args = parser.parse_args(["web"])
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
