"""Tests that check the one claim that matters: a rewind really does undo the buyer's memory."""
from __future__ import annotations

import json
import pathlib

import pytest

from retaken import config, report
from retaken.session import Session


@pytest.fixture()
def room(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path / ".retaken")
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / ".retaken" / "state.json")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no.env")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    offer = tmp_path / "offer.json"
    offer.write_text(json.dumps({
        "product": "Test Co",
        "what": "a thing that saves time",
        "price": "$50 per month",
        "buyer": "operators",
    }))
    return Session.create(str(offer), kind="local", name="rt-test")


def read(box, rel):
    return box.get([rel]).get(rel, b"").decode()


def test_init_seeds_three_buyers(room):
    files = room.box().get(["personas", "offer.json", "state"])
    names = sorted(k for k in files if k.startswith("personas/"))
    assert "personas/champion.json" in names
    assert "personas/number.json" in names
    assert "personas/skeptic.json" in names
    assert "personas/operator.json" in names
    assert "personas/customer.json" in names
    assert "personas/risk.json" in names
    assert "personas/coach.json" in names
    assert len(names) == 7
    assert json.loads(files["state/transcript.json"]) == []
    assert "Test Co" in files["offer.json"].decode()


def test_say_writes_transcript_and_moves_the_verdict(room):
    before = json.loads(read(room.box(), "state/verdict.json"))["bought"]
    room.say("We measured 40% less admin time at two customers, and it is month to month.")
    transcript = json.loads(read(room.box(), "state/transcript.json"))
    assert len(transcript) == 1
    assert transcript[0]["you"].startswith("We measured")
    assert transcript[0]["buyer"]
    after = json.loads(read(room.box(), "state/verdict.json"))["bought"]
    assert after >= before
    assert "open objection:" in read(room.box(), "state/memory.md")


def test_checkpoint_is_taken_before_each_answer(room):
    room.say("first answer")
    first = room.state["checkpoints"][room.active][-1]
    room.say("second answer")
    marks = room.state["checkpoints"][room.active]
    assert len(marks) == 2
    assert marks[-2] == first
    # the newest checkpoint predates the last answer, which is the whole point
    snapshot = room.box()._snapshots() / marks[-1] / "state" / "transcript.json"
    assert len(json.loads(snapshot.read_text())) == 1


def test_rewind_forks_state_that_excludes_the_abandoned_answer(room):
    room.say("We are cheaper than the alternative.")
    bad_memory = read(room.box(), "state/memory.md")
    assert "open objection:" in bad_memory

    name = room.rewind()
    assert name != room.state["boxes"][name]["parent"]
    assert room.active == name

    fork = room.box()
    transcript = json.loads(read(fork, "state/transcript.json"))
    assert transcript == []  # the answer that lost the buyer is gone from this branch
    assert read(fork, "state/memory.md") == "" or "open objection:" not in read(fork, "state/memory.md")


def test_the_two_branches_disagree_after_a_retry(room):
    room.say("It is cheap.")
    parent = room.active
    room.rewind()
    child = room.active
    room.say("Two customers cut review time by 40%; cancel any month.")

    parent_turns = json.loads(read(room.box(parent), "state/transcript.json"))
    child_turns = json.loads(read(room.box(child), "state/transcript.json"))
    assert len(parent_turns) == 1 and len(child_turns) == 1
    assert parent_turns[0]["you"] != child_turns[0]["you"]
    assert child_turns[0]["bought"] > parent_turns[0]["bought"]

    data = room.collect()
    rows = [row for row in report._compare(report._branches(data))]
    assert len(rows) == 1
    assert rows[0]["new_bought"] > rows[0]["old_bought"]


def test_rewind_depth_is_bounded_by_archil(room):
    room.say("one")
    room.say("two")
    with pytest.raises(SystemExit):
        room.rewind(3)


def test_focus_group_runs_one_answer_past_three_buyers(room):
    room.say("opening")
    out = room.focus("It saves your team six hours a month at two named customers.")
    results = out["results"] if isinstance(out, dict) else out
    assert len(results) == 6
    assert {r["persona"] for r in results} == {"number", "skeptic", "champion", "operator", "customer", "risk"}
    assert len(room.state["boxes"]) == 7  # base + one fork per evaluator
    if isinstance(out, dict):
        assert "synthesis" in out


def test_offline_buyer_is_deterministic(room):
    room.say("We measured 40% less admin time at two customers.")
    first = json.loads(read(room.box(), "state/transcript.json"))[0]["bought"]
    other = Session.create(str(pathlib.Path(room.state["offer"])), kind="local", name="rt-two")
    other.say("We measured 40% less admin time at two customers.")
    second = json.loads(read(other.box(), "state/transcript.json"))[0]["bought"]
    assert first == second


def test_export_writes_the_artifacts(room, tmp_path):
    room.say("It costs less than your last hire.")
    out = tmp_path / "out"
    data = room.collect()
    data["generated_at"] = "now"
    report.render(data, out / "report.html")
    report.scorecard(data, out / "scorecard.md")
    page = (out / "report.html").read_text()
    card = (out / "scorecard.md").read_text()
    assert "Practice report" in page or "Test Co" in page
    assert room.state["session"] in page
    assert "-base" in card
    assert "It costs less than your last hire." in card


def test_model_key_is_never_written_to_the_session(room):
    secret = "sk-should-never-touch-the-disk"
    room._provider_env = lambda: {"ST_PROVIDER": "offline", "ST_PROVIDER_KEY": secret,
                                  "ST_PROVIDER_BASE": "", "ST_PROVIDER_MODEL": "x"}
    room.say("short answer")
    root = config.STATE_DIR
    for path in root.rglob("*"):
        if path.is_file():
            assert secret not in path.read_text(errors="ignore"), path


def test_archil_cli_gets_credentials_from_the_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("ARCHIL_API_KEY=key-from-dotenv\nARCHIL_REGION=aws-us-west-2\n")
    monkeypatch.setattr(config, "ENV_FILE", env_file)
    monkeypatch.delenv("ARCHIL_API_KEY", raising=False)
    monkeypatch.delenv("ARCHIL_REGION", raising=False)
    from retaken import box
    environ = box._cli_env()
    assert environ["ARCHIL_API_KEY"] == "key-from-dotenv"
    assert environ["ARCHIL_REGION"] == "aws-us-west-2"


def test_sandbox_names_are_valid_slug_names():
    from retaken.session import _slug
    assert _slug("My Pitch/Session 01") == "my-pitch-session-01"
    assert len(_slug("x" * 200)) == 63


def test_model_output_is_normalised_before_it_reaches_the_report():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "buyer", config.PROJECT / "retaken" / "app" / "buyer.py")
    buyer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(buyer)

    false_result = buyer.normalize_result(
        {"bought": False, "stance": "skeptical"}, {"bought": 20})
    assert false_result["bought"] == 0
    assert false_result["stance"] == "cold"

    percent = buyer.normalize_result(
        {"bought": "85%", "stance": "nope"}, {"bought": 20})
    assert percent["bought"] == 85
    assert percent["stance"] == "committed"

    junk = buyer.normalize_result({"bought": "lots"}, {"bought": 42})
    assert junk["bought"] == 42


def test_no_pill_tags_in_ui_or_report(room, tmp_path):
    ui = (config.PROJECT / "retaken" / "ui" / "index.html").read_text()
    assert "9999px" not in ui
    assert "class='pill'" not in ui
    assert 'class="pill"' not in ui

    room.say("It costs less than your last hire.")
    out = tmp_path / "out"
    data = room.collect()
    data["generated_at"] = "now"
    report.render(data, out / "report.html")
    page = (out / "report.html").read_text()
    assert "9999px" not in page
    assert "class='pill'" not in page
    assert 'class="pill"' not in page


def test_ingest_accepts_proof_and_claims():
    from retaken import ingest
    offer = ingest.offer_from_json({
        "product": "Retaken",
        "what": "Rewindable pitch room",
        "price": "$49/mo",
        "buyer": "coaches",
        "proof": ["fact one", "fact two"],
    })
    assert offer["claims"] == ["fact one", "fact two"]


def test_focus_group_can_run_multiple_times_without_collision(room):
    room.say("opening")
    first = room.focus("First answer with 20% savings.")
    first_results = first["results"] if isinstance(first, dict) else first
    assert len(first_results) == 6
    second = room.focus("Second answer with 40% savings and cancel anytime.")
    second_results = second["results"] if isinstance(second, dict) else second
    assert len(second_results) == 6
    focus_boxes = [k for k in room.state["boxes"] if "-f" in k]
    assert len(focus_boxes) == 6


def test_focus_group_is_resilient_to_one_agent_failure(room, monkeypatch):
    room.say("opening")
    real = room._run_buyer

    def flaky(box, answer=None):
        persona = (box.get(["state/persona"]).get("state/persona") or b"").decode().strip()
        if persona == "skeptic":
            raise RuntimeError("rate limited")
        return real(box, answer=answer)

    monkeypatch.setattr(room, "_run_buyer", flaky)
    out = room.focus("A clear answer with 40% savings and two named customers.", show=False)
    results = out["results"] if isinstance(out, dict) else out
    assert len(results) == 6
    failed = [r for r in results if r.get("ok") is False]
    ok = [r for r in results if r.get("ok") is True]
    assert len(failed) == 1
    assert failed[0]["persona"] == "skeptic"
    assert len(ok) == 5


def test_llm_post_retries_on_429(monkeypatch):
    import io
    import urllib.error
    from retaken import llm

    calls = {"n": 0}

    class FakeResp:
        def read(self):
            return b'{"choices":[{"message":{"content":"ok"}}]}'
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass

    def fake_urlopen(req, timeout=120):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "rate", {"Retry-After": "0"}, io.BytesIO(b"slow down"))
        return FakeResp()

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    out = llm._post("https://x.test/v1/chat/completions", {"x": 1}, {"Authorization": "Bearer k"}, timeout=1)
    assert calls["n"] == 2
    assert out["choices"][0]["message"]["content"] == "ok"



def test_web_app_full_journey_and_routes(tmp_path, monkeypatch):
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    from retaken import web

    monkeypatch.setattr(config, "STATE_DIR", tmp_path / ".retaken")
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / ".retaken" / "state.json")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no.env")
    monkeypatch.setattr(config, "PROJECT", tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    # Ensure buyer.py and prep.py are copied from the real source path in Session.create
    real_app_dir = pathlib.Path(__file__).resolve().parent.parent / "retaken" / "app"
    app_dir = tmp_path / "retaken" / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("buyer.py", "prep.py"):
        (app_dir / fname).write_text((real_app_dir / fname).read_text())

    app = web.App(kind="local")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    srv.app = app
    srv.quiet = True
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def req(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {} if body is None else {"Content-Type": "application/json"}
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers)
        with opener.open(r, timeout=10) as resp:
            return resp.status, resp.read().decode()

    try:
        # All landing & workspace HTML routes return 200
        for route in ("/", "/how-it-works", "/buyers", "/deal", "/brief", "/room", "/focus", "/report-view"):
            code, html_body = req(route)
            assert code == 200
            assert "Retaken" in html_body
            assert "9999px" not in html_body

        # Upload & parse txt deck
        up_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/upload",
            data=b"Acme Widget\nSaves 10 hours a week for ops teams at $99 per month.",
            headers={"X-Filename": "deck.txt"},
        )
        with opener.open(up_req, timeout=10) as resp:
            up = json.loads(resp.read().decode())
        assert up["kind"] == "text"

        # Start with skeptic persona
        _, start_raw = req("/api/start", {
            "product": "Acme Widget",
            "what": "Cuts ops triage in half",
            "price": "$99 per month",
            "buyer": "ops leads",
            "persona": "skeptic",
        })
        start_doc = json.loads(start_raw)
        assert start_doc["status"]["started"] is True
        assert start_doc["room"]["persona"]["slug"] == "skeptic"
        assert start_doc["room"]["opening"]["reply"]
        assert start_doc["room"]["can_rewind"] is False

        # Send weak answer -> checkpoint created, memory written
        _, ans1_raw = req("/api/answer", {"text": "It is great."})
        ans1 = json.loads(ans1_raw)
        assert ans1["room"]["can_rewind"] is True
        assert "open objection:" in ans1["room"]["memory"]

        # Rewind -> restored memory, undone text returned, can_rewind resets cleanly
        _, rw_raw = req("/api/rewind", {})
        rw = json.loads(rw_raw)
        assert rw["undone"] == "It is great."
        assert rw["room"]["turns"] == []
        assert rw["room"]["can_rewind"] is False
        assert "It is great." not in rw["room"]["memory"]

        # Stronger answer
        _, ans2_raw = req("/api/answer", {"text": "Two customers cut admin hours by 40%, $99 per month, cancel anytime."})
        ans2 = json.loads(ans2_raw)
        assert ans2["turn"]["bought"] > ans1["turn"]["bought"]

        # Switch buyer to champion
        _, sw_raw = req("/api/switch", {"persona": "champion"})
        sw = json.loads(sw_raw)
        assert sw["room"]["persona"]["slug"] == "champion"

        # Checkout back to rewound branch
        _, co_raw = req("/api/checkout", {"branch": rw["branch"]})
        co = json.loads(co_raw)
        assert co["room"]["branch"] == rw["branch"]

        # Focus group twice (ensures cleanup & rerun work)
        _, f1_raw = req("/api/focus", {"text": "Saves 6 hours a week at $99/mo."})
        assert len(json.loads(f1_raw)["cards"]) == 6
        _, f2_raw = req("/api/focus", {"text": "Measured 40% reduction across 2 customers, cancel anytime."})
        assert len(json.loads(f2_raw)["cards"]) == 6

        # Export & serve artifacts
        _, ex_raw = req("/api/export", {})
        ex = json.loads(ex_raw)
        assert ex["stats"]["rewinds"] == 1
        code, rpt_html = req("/report")
        assert code == 200 and "9999px" not in rpt_html
        code, sc_md = req("/scorecard")
        assert code == 200 and "Acme Widget" in sc_md
        code, sess_js = req("/session.json")
        assert code == 200 and "Acme Widget" in sess_js

        # Reset
        _, rs_raw = req("/api/reset", {})
        assert json.loads(rs_raw)["status"]["started"] is False

        # Company + CV Interview flow with NO file upload + named target interviewer
        _, int_raw = req("/api/start", {
            "mode": "interview",
            "company": "Stripe",
            "target_person": "Sarah Chen",
            "cv_text": "6 years distributed ledger infrastructure at Square, built idempotency services.",
            "persona": "target",
        })
        int_doc = json.loads(int_raw)
        assert int_doc["brief"]["questions"]
        assert int_doc["brief"]["gaps"]
        assert int_doc["room"]["persona"]["slug"] == "target"
        assert int_doc["room"]["persona"]["name"] == "Sarah Chen"

        # Pin a predicted question onto the micro-VM disk and practice + rewind
        first_q = int_doc["brief"]["questions"][0]["question"]
        _, ch_raw = req("/api/challenge", {"question": first_q, "asked_by": "Sarah Chen"})
        ch = json.loads(ch_raw)
        assert ch["room"]["pending_question"]["question"] == first_q

        _, bad_int = req("/api/answer", {"text": "I did a lot of teamwork."})
        assert json.loads(bad_int)["room"]["can_rewind"] is True

        _, rw_int = req("/api/rewind", {})
        rw_int_doc = json.loads(rw_int)
        assert rw_int_doc["room"]["pending_question"]["question"] == first_q

        # Re-run prep inside the micro-VM after updating CV text
        _, prep_raw = req("/api/prepare", {
            "cv_text": "6 years distributed ledger infra; cut p99 latency by 38% across 45k req/s; owned incident reviews.",
        })
        prep_doc = json.loads(prep_raw)
        assert prep_doc["brief"]["questions"]

        _, ex2_raw = req("/api/export", {})
        ex2 = json.loads(ex2_raw)
        assert ex2["stats"]["turns"] == 1
        code, rpt2 = req("/report")
        assert code == 200 and "Prep brief" in rpt2
    finally:
        srv.shutdown()
        srv.server_close()


def test_archil_box_get_tolerates_missing_files(monkeypatch):
    from retaken import box
    captured = {}

    def fake_run(self, argv, env=None, timeout=120):
        captured["cmd"] = argv
        return {"exit": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(box.ArchilBox, "run", fake_run)
    ab = box.ArchilBox("id-1", "sb-1")
    out = ab.get(["state/transcript.json", "state/memory.md"])
    assert out == {}
    assert "[ -e" in captured["cmd"][2]


def test_byok_headers_override_env_and_never_touch_disk(tmp_path, monkeypatch):
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    from retaken import box, llm, web

    monkeypatch.setattr(config, "STATE_DIR", tmp_path / ".retaken")
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / ".retaken" / "state.json")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no.env")
    monkeypatch.setattr(config, "PROJECT", tmp_path)
    monkeypatch.delenv("ARCHIL_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    real_app_dir = pathlib.Path(__file__).resolve().parent.parent / "retaken" / "app"
    app_dir = tmp_path / "retaken" / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("buyer.py", "prep.py"):
        (app_dir / fname).write_text((real_app_dir / fname).read_text())

    app = web.App()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    srv.app = app
    srv.quiet = True
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    archil_secret = "key-byok-secret-archil-999"
    model_secret = "sk-ant-byok-secret-999"

    def call(path, body=None, extra_headers=None):
        data = None if body is None else json.dumps(body).encode()
        headers = dict(extra_headers or {})
        if body is not None:
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers)
        with opener.open(r, timeout=10) as resp:
            return resp.status, resp.read().decode()

    try:
        # Without BYOK headers, server reports local/offline
        _, base_raw = call("/api/status")
        base_s = json.loads(base_raw)
        assert base_s["archil"] is False
        assert base_s["model_ready"] is False
        assert base_s["default_backend"] == "local"

        # With BYOK headers, status dynamically flips to Archil + Anthropic without leaking secrets
        byok_hdrs = {
            "X-Archil-Key": archil_secret,
            "X-Archil-Region": "aws-us-west-2",
            "X-Archil-Image": "python:3.12-slim",
            "X-Archil-Base": "https://custom.archil.example",
            "X-Model-Provider": "anthropic",
            "X-Model-Key": model_secret,
            "X-Model-Name": "claude-sonnet-4-5",
        }
        _, byok_raw = call("/api/status", extra_headers=byok_hdrs)
        assert archil_secret not in byok_raw
        assert model_secret not in byok_raw
        byok_s = json.loads(byok_raw)
        assert byok_s["archil"] is True
        assert byok_s["archil_source"] == "byok"
        assert byok_s["region"] == "aws-us-west-2"
        assert byok_s["archil_image"] == "python:3.12-slim"
        assert byok_s["archil_base"] == "https://custom.archil.example"
        assert byok_s["default_backend"] == "archil"
        assert byok_s["model_ready"] is True
        assert byok_s["model_kind"] == "anthropic"
        assert byok_s["model_source"] == "byok"
        assert byok_s["model"] == "claude-sonnet-4-5"

        # Request isolation: next request without BYOK headers does not inherit previous request
        _, after_raw = call("/api/status")
        assert json.loads(after_raw)["archil"] is False

        # Live check endpoint with mocked external providers
        monkeypatch.setattr(box.ArchilBox, "list_sandboxes", classmethod(lambda cls, limit=10: [{"name": "sb-1"}]))
        monkeypatch.setattr(llm, "ping", lambda provider, timeout=20: "OK")
        _, chk_raw = call("/api/byok/check", {}, extra_headers=byok_hdrs)
        assert archil_secret not in chk_raw
        assert model_secret not in chk_raw
        chk = json.loads(chk_raw)
        assert chk["archil"]["ok"] is True and chk["archil"]["sandboxes"] == 1
        assert chk["model"]["ok"] is True and chk["model"]["kind"] == "anthropic"

        # Start local session while carrying BYOK headers (forcing offline model key won't hit net)
        # Verify BYOK secrets never touch disk anywhere in tmp_path
        _, st_raw = call("/api/start", {
            "mode": "interview",
            "company": "Linear",
            "cv_text": "Built sync engines.",
            "backend": "local",
        }, extra_headers={"X-Archil-Key": archil_secret, "X-Model-Provider": "offline"})
        assert json.loads(st_raw)["status"]["started"] is True
        call("/api/export", {})
        for path in tmp_path.rglob("*"):
            if path.is_file():
                text = path.read_text(errors="ignore")
                assert archil_secret not in text, path
                assert model_secret not in text, path
    finally:
        srv.shutdown()
        srv.server_close()


def test_prep_system_prompt_has_single_json_braces():
    from retaken.app import prep

    assert "{{" not in prep.SYSTEM_PROMPT
    assert "}}" not in prep.SYSTEM_PROMPT
    assert '"questions": [' in prep.SYSTEM_PROMPT
    assert '"gaps": [' in prep.SYSTEM_PROMPT


def test_archil_box_delete_tolerates_stopped_or_missing(monkeypatch):
    from retaken.box import ArchilBox

    # Case 1: initial DELETE fails (running), stop() fails (already paused), retry DELETE succeeds
    calls = []

    def fake_req(self, method, path, payload=None, timeout=120):
        calls.append((method, path))
        if method == "DELETE" and len(calls) == 1:
            raise RuntimeError("archil DELETE failed (409): sandbox must be stopped first")
        if method == "POST" and "/stop" in path:
            raise RuntimeError("archil POST /stop failed (400): sandbox is paused")
        return {}

    monkeypatch.setattr(ArchilBox, "_req", fake_req)
    ArchilBox("sb_123", "demo-sb").delete()
    assert calls == [
        ("DELETE", "/api/sandboxes/sb_123"),
        ("POST", "/api/sandboxes/sb_123/stop?wait=true"),
        ("DELETE", "/api/sandboxes/sb_123"),
    ]

    # Case 2: 404 Not Found exits quietly without calling stop
    calls_404 = []

    def fake_404(self, method, path, payload=None, timeout=120):
        calls_404.append((method, path))
        raise RuntimeError("archil DELETE failed (404): not found")

    monkeypatch.setattr(ArchilBox, "_req", fake_404)
    ArchilBox("sb_missing", "missing-sb").delete()
    assert calls_404 == [("DELETE", "/api/sandboxes/sb_missing")]


def test_stale_archil_room_returns_400_and_resets(tmp_path, monkeypatch):
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer
    from retaken import web

    monkeypatch.setattr(config, "PROJECT", tmp_path)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path / ".retaken")
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / ".retaken" / "state.json")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no.env")
    monkeypatch.delenv("ARCHIL_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    (tmp_path / ".retaken").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".retaken" / "state.json").write_text(json.dumps({
        "session": "stale-1",
        "kind": "archil",
        "active": "main",
        "boxes": {"main": {"id": "sb_gone", "name": "stale-main", "persona": "number"}},
        "checkpoints": {},
        "personas": ["number", "skeptic", "champion"],
    }))

    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    srv.app = web.App()
    srv.quiet = True
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/room")
        with pytest.raises(urllib.error.HTTPError) as exc:
            opener.open(req, timeout=10)
        assert exc.value.code == 400
        err_doc = json.loads(exc.value.read().decode())
        assert "unavailable" in err_doc["error"].lower()

        reset_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/reset",
            data=b"{}",
            headers={"Content-Type": "application/json"},
        )
        with opener.open(reset_req, timeout=10) as resp:
            assert resp.status == 200
            assert json.loads(resp.read().decode())["status"]["started"] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_ui_and_report_no_pills_and_backend_choice():
    import re
    root = pathlib.Path(__file__).resolve().parent.parent / "retaken"
    html = (root / "ui" / "index.html").read_text()
    rep = (root / "report.py").read_text()
    assert "9999px" not in html
    assert "9999px" not in rep
    assert "text-transform:uppercase" not in html.replace(" ", "").lower()
    assert "Space Grotesk" in html and "Space Grotesk" in rep
    svgs = re.findall(r"<svg\b[^>]*>", html)
    assert all('class="arc"' in s for s in svgs), svgs
    assert "Retaken" in html
    assert "fourteenthtake" not in html.lower()
    assert "retakeme" not in html.lower()
    assert "14th take" not in html.lower()
    assert "vm-status-badge" in html
    assert "vm-power-btn" in html
    assert "backendTouched" in html
    assert "resetSession" in html
    assert "deal-resume-banner" in html


def test_docker_box_lifecycle_commands(monkeypatch):
    import subprocess
    from retaken import box

    calls = []
    state = {"status": "running", "cid": "cid_root_12"}

    def fake_run(cmd, input=None, capture_output=True, text=True, timeout=120, env=None):
        sub = cmd[1:]
        calls.append(sub)
        if sub[:2] == ["info", "--format"]:
            return subprocess.CompletedProcess(cmd, 0, "27.1.1\n", "")
        if sub[:2] == ["ps", "-a"]:
            return subprocess.CompletedProcess(cmd, 0, f"{state['cid']}\tdemo-base\t{state['status']}\n", "")
        if sub[0] == "rm":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub[0] == "run":
            return subprocess.CompletedProcess(cmd, 0, "abc123def4567890\n", "")
        if sub[0] == "inspect":
            return subprocess.CompletedProcess(cmd, 0, f"{state['status']}\n", "")
        if sub[0] == "commit":
            return subprocess.CompletedProcess(cmd, 0, "sha256:chk\n", "")
        if sub[0] == "pause":
            state["status"] = "paused"
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub[0] in ("unpause", "start"):
            state["status"] = "running"
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub[0] == "stop":
            state["status"] = "exited"
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub[0] == "exec":
            return subprocess.CompletedProcess(cmd, 0, "ok\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(box, "_docker_argv", lambda: ["docker"])
    monkeypatch.setattr(subprocess, "run", fake_run)

    b = box.DockerBox.create("demo-base", image="python:3.13-slim")
    assert b.status() == "running"
    assert len(box.DockerBox.list_sandboxes()) == 1
    b.put({"offer.json": '{"company":"Retaken"}'})
    chk = b.pause()
    assert chk.startswith("retaken-chk:demo-base-")
    assert b.status() == "paused"
    b.resume()
    assert b.status() == "running"
    forked = b.fork("demo-r1", checkpoint=chk)
    assert forked.name == "demo-r1"
    b.stop()
    assert b.status() == "stopped"
    b.delete()
    assert any(c[0] == "pause" for c in calls)
    assert any(c[0] == "commit" for c in calls)


def test_standardized_http_vm_adapter_and_power_controls(tmp_path, monkeypatch):
    import base64
    import shutil
    import threading
    import urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from retaken import web

    monkeypatch.setattr(config, "STATE_DIR", tmp_path / ".retaken")
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / ".retaken" / "state.json")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no.env")
    monkeypatch.setattr(config, "PROJECT", tmp_path)
    for var in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ARCHIL_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    real_app_dir = pathlib.Path(__file__).resolve().parent.parent / "retaken" / "app"
    app_dir = tmp_path / "retaken" / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("buyer.py", "prep.py"):
        (app_dir / fname).write_text((real_app_dir / fname).read_text())

    # In-process Standardized HTTP VM Adapter v1 mock server backed by LocalBox directories
    vm_root = tmp_path / "remote_vms"
    vm_state = {"seq": 0, "boxes": {}}

    class MockVmHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, doc, code=200):
            body = json.dumps(doc).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n).decode()) if n else {}

        def _auth_ok(self):
            return self.headers.get("Authorization") == "Bearer vm-secret-1"

        def do_GET(self):
            if not self._auth_ok():
                return self._send({"error": "unauthorized"}, 401)
            if self.path.startswith("/v1/sandboxes?"):
                return self._send({"sandboxes": [
                    {"sandbox_id": k, "name": v["name"], "status": v["status"]}
                    for k, v in vm_state["boxes"].items()
                ]})
            if self.path.startswith("/v1/sandboxes/"):
                sid = self.path.split("/")[3]
                if sid not in vm_state["boxes"]:
                    return self._send({"error": "not found"}, 404)
                return self._send({"sandbox_id": sid, "status": vm_state["boxes"][sid]["status"]})
            return self._send({"error": "not found"}, 404)

        def do_PUT(self):
            if not self._auth_ok():
                return self._send({"error": "unauthorized"}, 401)
            parts = self.path.strip("/").split("/")
            sid = parts[2]
            body = self._json()
            box_dir = vm_state["boxes"][sid]["dir"]
            for rel, b64 in (body.get("files") or {}).items():
                p = box_dir / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(base64.b64decode(b64))
            return self._send({"ok": True})

        def do_POST(self):
            if not self._auth_ok():
                return self._send({"error": "unauthorized"}, 401)
            body = self._json()
            if self.path == "/v1/sandboxes":
                vm_state["seq"] += 1
                sid = f"vm_{vm_state['seq']}"
                bdir = vm_root / sid
                bdir.mkdir(parents=True, exist_ok=True)
                vm_state["boxes"][sid] = {"name": body.get("name", sid), "status": "running", "dir": bdir, "snaps": {}}
                return self._send({"sandbox_id": sid, "name": body.get("name", sid), "status": "running"})
            parts = self.path.strip("/").split("/")
            sid, op = parts[2], parts[3]
            meta = vm_state["boxes"][sid]
            if op == "files":
                out = {}
                for rel in body.get("paths") or []:
                    target = meta["dir"] / rel
                    if target.is_dir():
                        for child in target.rglob("*"):
                            if child.is_file():
                                out[str(child.relative_to(meta["dir"]))] = base64.b64encode(child.read_bytes()).decode()
                    elif target.exists():
                        out[rel] = base64.b64encode(target.read_bytes()).decode()
                return self._send({"files": out})
            if op == "exec":
                argv = [
                    (str(meta["dir"]) + str(a)[len("/root/retaken"):]) if str(a).startswith("/root/retaken") else a
                    for a in body["argv"]
                ]
                env_m = dict(__import__("os").environ)
                env_m.update(body.get("env") or {})
                env_m["ST_ROOT"] = str(meta["dir"])
                proc = __import__("subprocess").run(argv, cwd=str(meta["dir"]), env=env_m, capture_output=True, text=True)
                return self._send({"exit": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr})
            if op == "pause":
                chk = f"chk-{len(meta['snaps']) + 1}"
                sdir = vm_root / f"{sid}_{chk}"
                if sdir.exists():
                    shutil.rmtree(sdir)
                shutil.copytree(meta["dir"], sdir)
                meta["snaps"][chk] = sdir
                meta["status"] = "paused"
                return self._send({"checkpoint": chk, "status": "paused"})
            if op == "resume":
                meta["status"] = "running"
                return self._send({"status": "running"})
            if op == "fork":
                vm_state["seq"] += 1
                new_sid = f"vm_{vm_state['seq']}"
                src = meta["snaps"].get(body.get("checkpoint")) or meta["dir"]
                ndir = vm_root / new_sid
                shutil.copytree(src, ndir)
                vm_state["boxes"][new_sid] = {"name": body.get("name", new_sid), "status": "running", "dir": ndir, "snaps": {}}
                return self._send({"sandbox_id": new_sid, "name": body.get("name", new_sid), "status": "running"})
            if op == "stop":
                meta["status"] = "stopped"
                return self._send({"status": "stopped"})
            return self._send({"error": "not found"}, 404)

        def do_DELETE(self):
            if not self._auth_ok():
                return self._send({"error": "unauthorized"}, 401)
            sid = self.path.strip("/").split("/")[2]
            vm_state["boxes"].pop(sid, None)
            return self._send({"ok": True})

    vm_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockVmHandler)
    vm_srv.daemon_threads = True
    threading.Thread(target=vm_srv.serve_forever, daemon=True).start()
    vm_url = f"http://127.0.0.1:{vm_srv.server_address[1]}"

    app = web.App()
    app_srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    app_srv.app = app
    app_srv.quiet = True
    threading.Thread(target=app_srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{app_srv.server_address[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    byok = {
        "X-VM-Provider": "http",
        "X-VM-Url": vm_url,
        "X-VM-Token": "vm-secret-1",
        "X-Model-Provider": "offline",
    }

    def call(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        hdrs = dict(byok)
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        r = urllib.request.Request(base + path, data=data, headers=hdrs)
        with opener.open(r, timeout=15) as resp:
            return json.loads(resp.read().decode())

    try:
        chk = call("/api/byok/check", {})
        assert chk["http_vm"]["ok"] is True
        started = call("/api/start", {
            "mode": "interview",
            "company": "Stripe",
            "cv_text": "Built payment ledger systems.",
            "backend": "http",
        })
        assert started["status"]["backend"] == "http"
        assert started["room"]["vm_status"] == "running"

        # Pause VM directly -> stays paused even after GET /api/room!
        paused = call("/api/sandbox/power", {"action": "pause"})
        assert paused["vm_status"] == "paused"
        room_while_paused = call("/api/room")
        assert room_while_paused["room"]["vm_status"] == "paused"

        # Wake VM -> flips back to running
        woken = call("/api/sandbox/power", {"action": "resume"})
        assert woken["vm_status"] == "running"

        # Say + rewind -> creates second VM branch and parks base branch!
        call("/api/answer", {"text": "We had a cool tool."})
        rw = call("/api/rewind", {})
        assert vm_state["boxes"]["vm_1"]["status"] == "paused"
        assert vm_state["boxes"][rw["branch"] if False else "vm_2"]["status"] == "running"

        # Checkout back to base -> parks r1 branch cleanly
        call("/api/checkout", {"branch": started["room"]["branch"]})
        assert vm_state["boxes"]["vm_2"]["status"] == "paused"

        call("/api/reset", {})
        assert len(vm_state["boxes"]) == 0
    finally:
        app_srv.shutdown()
        app_srv.server_close()
        vm_srv.shutdown()
        vm_srv.server_close()
