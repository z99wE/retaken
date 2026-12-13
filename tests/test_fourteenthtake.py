"""Tests that check the one claim that matters: a rewind really does undo the buyer's memory."""
from __future__ import annotations

import json
import pathlib

import pytest

from fourteenthtake import config, report
from fourteenthtake.session import Session


@pytest.fixture()
def room(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path / ".fourteenthtake")
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / ".fourteenthtake" / "state.json")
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
    return Session.create(str(offer), kind="local", name="st-test")


def read(box, rel):
    return box.get([rel]).get(rel, b"").decode()


def test_init_seeds_three_buyers(room):
    files = room.box().get(["personas", "offer.json", "state"])
    names = sorted(k for k in files if k.startswith("personas/"))
    assert names == ["personas/champion.json", "personas/number.json", "personas/skeptic.json"]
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
    results = room.focus("It saves your team six hours a month at two named customers.")
    assert len(results) == 3
    assert {r["persona"] for r in results} == {"number", "skeptic", "champion"}
    assert len(room.state["boxes"]) == 4  # base + one fork per buyer


def test_offline_buyer_is_deterministic(room):
    room.say("We measured 40% less admin time at two customers.")
    first = json.loads(read(room.box(), "state/transcript.json"))[0]["bought"]
    other = Session.create(str(pathlib.Path(room.state["offer"])), kind="local", name="st-two")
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
    assert "14th Take" in page or "Pitch session" in page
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
    from fourteenthtake import box
    environ = box._cli_env()
    assert environ["ARCHIL_API_KEY"] == "key-from-dotenv"
    assert environ["ARCHIL_REGION"] == "aws-us-west-2"


def test_sandbox_names_are_valid_slug_names():
    from fourteenthtake.session import _slug
    assert _slug("My Pitch/Session 01") == "my-pitch-session-01"
    assert len(_slug("x" * 200)) == 63


def test_model_output_is_normalised_before_it_reaches_the_report():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "buyer", config.PROJECT / "fourteenthtake" / "app" / "buyer.py")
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
