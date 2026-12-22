"""CLI wiring tests: every subcommand end-to-end through click's CliRunner.

The library modules own their behavior tests; these verify the wiring — argument
shapes, output, exit codes, and the actionable one-liners on unhappy paths —
against the v0.4 layout (index.md manifest, entity pages, JSONL event ledgers).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from click.testing import CliRunner

from flip import pages, util
from flip.cli import main


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch, tmp_path):
    """Keep every test away from the real ~/.flip and the host's git identity."""
    monkeypatch.setenv("FLIP_HOME", str(tmp_path / "fliphome"))
    monkeypatch.setenv("FLIP_ACTOR", "human:test")


def invoke(args: list[str]):
    return CliRunner().invoke(main, args)


def make_notebook(dest: Path, kind: str = "scout", slug: str = "demo") -> Path:
    result = invoke(["new", slug, "--kind", kind, "--dest", str(dest)])
    assert result.exit_code == 0, result.output
    return dest


# ---------------------------------------------------------------- new / profiles


def test_new_creates_notebook(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke(["new", "demo", "--kind", "scout", "--title", "Demo run"])
    assert result.exit_code == 0, result.output
    index = (tmp_path / "demo" / "index.md").read_text(encoding="utf-8")
    assert index.startswith("---\n")
    assert "flip: '0.9'" in index and "slug: demo" in index
    assert "uid: nb-" in index  # every new notebook gets a stable uid (SPEC §4)
    md = (tmp_path / "demo" / "notebook.md").read_text(encoding="utf-8")
    assert "# Reporter's notebook — Demo run" in md
    assert "## The tip" in md
    assert str(tmp_path / "demo") in result.output
    assert "actor: human:test" in result.output
    assert "flip config init" in result.output
    assert "flip session start first-pass" in result.output


def test_new_pursuit_detects_codex_before_seeding_q1(tmp_path, monkeypatch):
    """The first attributed write happens inside `flip new --kind pursuit`.

    Codex must therefore be detected before the creation skill has a chance to
    run a later `export FLIP_ACTOR=...` command.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FLIP_ACTOR", raising=False)
    for harness in ("CLAUDECODE", "CLAUDE_CODE"):  # running the suite inside Claude Code
        monkeypatch.delenv(harness, raising=False)
    monkeypatch.setenv("CODEX_SESSION_ID", "session-test")
    result = invoke(["new", "question", "--kind", "pursuit"])
    assert result.exit_code == 0, result.output
    q1 = pages.find_by_id(tmp_path / "question", "Q1")
    assert q1 is not None
    assert pages.generated_by(q1.fm) == "agent:codex"
    assert "actor: agent:codex" in result.output


@pytest.mark.parametrize(
    "marker",
    [
        "CODEX_SESSION_ID",
        "CODEX_THREAD_ID",
        "CODEX_CI",
        "CODEX_SANDBOX",
        "CODEX_HOME_ACTIVE",
    ],
)
def test_detect_actor_recognizes_codex_harness_markers(monkeypatch, marker):
    monkeypatch.delenv("FLIP_ACTOR", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE", raising=False)
    for name in (
        "CODEX_SESSION_ID",
        "CODEX_THREAD_ID",
        "CODEX_CI",
        "CODEX_SANDBOX",
        "CODEX_HOME_ACTIVE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(marker, "detected")
    assert util.detect_actor() == "agent:codex"


def test_new_unknown_kind_is_actionable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke(["new", "demo", "--kind", "no-such-kind"])
    assert result.exit_code == 1
    assert "unknown profile kind" in result.output
    assert "scout" in result.output  # lists what IS available


def test_new_refuses_existing_notebook(tmp_path):
    make_notebook(tmp_path / "demo")
    result = invoke(["new", "again", "--dest", str(tmp_path / "demo")])
    assert result.exit_code == 1
    assert "index.md" in result.output


def test_commands_outside_a_notebook_fail_actionably(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for args in (["log", "x"], ["show"], ["doctor"], ["question", "add", "x"],
                 ["open", "F1"], ["rename", "F1", "new-slug"]):
        result = invoke(args)
        assert result.exit_code == 1, args
        assert "not inside a flip notebook" in result.output


def test_profiles_lists_shipped_and_local(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    local = root / ".flip" / "profiles"
    local.mkdir(parents=True)
    local.joinpath("custom.toml").write_text(
        'id = "custom"\ndescription = "Project-local profile."\n', encoding="utf-8"
    )
    monkeypatch.chdir(root)
    result = invoke(["profiles"])
    assert result.exit_code == 0, result.output
    assert "scout — " in result.output
    assert "custom (local) — Project-local profile." in result.output


# ---------------------------------------------------------------- the full happy flow


def test_full_flow(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    payload = tmp_path / "report.txt"
    payload.write_text("vendor says 42%\n", encoding="utf-8")

    result = invoke(["add-source", str(payload), "--note", "vendor report"])
    assert result.exit_code == 0, result.output
    assert "F1" in result.output
    assert (root / "sources" / "raw" / "F1.txt").is_file()
    assert (root / "sources" / "_provenance.jsonl").is_file()
    assert (root / "references" / "report.md").is_file()  # slug, not id

    assert invoke(["log", "captured the vendor report"]).exit_code == 0
    assert (root / "log.md").is_file()  # generated view appears with the first event
    assert "Q1" in invoke(["question", "add", "does it replicate?"]).output
    assert (root / "questions" / "does-it-replicate.md").is_file()
    decided = invoke(
        ["decide", "--question", "scope", "--decision", "scout only",
         "--why", "fast screen", "--rejected", "full sweep"]
    )
    assert decided.exit_code == 0, decided.output
    assert "D1" in decided.output
    passed = invoke(["pass", "aggregator recap", "--reason", "derivative of F1"])
    assert passed.exit_code == 0
    assert "passed" in passed.output and "derivative of F1" in passed.output

    result = invoke(["claim", "add", "vendor reports 42% uplift", "--source", "F1",
                     "--load-bearing"])
    assert result.exit_code == 0, result.output
    assert "C1 asserted" in result.output
    assert "corroboration: 0" in result.output  # F1 is still grade "?"

    result = invoke(["grade", "F1", "--independence", "independent", "--basis", "official-record"])
    assert result.exit_code == 0, result.output
    assert "grade A" in result.output

    result = invoke(["claim", "status", "C1", "verified"])
    assert result.exit_code == 0, result.output
    assert "C1 → verified" in result.output

    hot = invoke(["show"])
    assert hot.exit_code == 0
    assert "Q1" in hot.output and "RECENT LOG" in hot.output

    data = json.loads(invoke(["show", "--json"]).output)
    assert data["slug"] == "demo"
    assert data["open_questions"][0]["id"] == "Q1"

    by_status = json.loads(invoke(["show", "--claims", "--json"]).output)["by_status"]
    assert [c["id"] for c in by_status["verified"]] == ["C1"]

    doc = invoke(["doctor"])
    assert doc.exit_code == 0, doc.output
    assert "ok: no findings" in doc.output


# ---------------------------------------------------------------- grade / claims


def test_grade_without_flags_is_actionable(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    # no flags at all: refused before the library is even reached
    result = invoke(["grade", "F1"])
    assert result.exit_code == 1
    assert "nothing to record" in result.output

    payload = tmp_path / "report.txt"
    payload.write_text("vendor says 42%\n", encoding="utf-8")
    assert invoke(["add-source", str(payload)]).exit_code == 0  # F1, unjudged
    # a flag is given, but the source has never been judged: independence is required first
    result = invoke(["grade", "F1", "--freshness", "fresh"])
    assert result.exit_code == 1
    assert "independence is the judgment's spine" in result.output


def test_grade_unknown_source_id(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["grade", "F9", "--independence", "independent"])
    assert result.exit_code == 1
    assert "unknown source id 'F9'" in result.output


def test_source_list_text_and_json(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    empty = invoke(["source", "list"])
    assert empty.exit_code == 0
    assert "no sources captured" in empty.output

    payload = tmp_path / "table.csv"
    payload.write_text("a,b\n", encoding="utf-8")
    invoke(["add-source", str(payload)])
    invoke(["grade", "F1", "--independence", "corroborated", "--basis", "survey",
             "--method", "cross-checked with a second source", "--freshness", "fresh"])

    listing = invoke(["source", "list"])
    assert listing.exit_code == 0, listing.output
    assert "F1 · B/corroborated/fresh · table.csv · references/table.md" in listing.output

    rows = json.loads(invoke(["source", "list", "--json"]).output)
    assert rows[0]["id"] == "F1"
    assert rows[0]["grade"] == "B"
    assert rows[0]["local"] == "sources/raw/F1.csv"


def test_question_list_text_and_json(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    empty = invoke(["question", "list"])
    assert empty.exit_code == 0
    assert "no questions recorded" in empty.output

    invoke(["question", "add", "who funded it?"])
    invoke(["question", "add", "when?"])
    invoke(["question", "answer", "Q1"])

    listing = invoke(["question", "list"])
    assert listing.exit_code == 0, listing.output
    assert "Q1 · answered · who funded it?" in listing.output
    assert "Q2 · open · when?" in listing.output

    rows = json.loads(invoke(["question", "list", "--json"]).output)
    assert [(r["id"], r["status"]) for r in rows] == [("Q1", "answered"), ("Q2", "open")]


def test_question_journey_commands(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "who funded it?"])

    noted = invoke(["question", "note", "Q1", "two filings name the trust",
                    "--answers", "narrower"])
    assert noted.exit_code == 0, noted.output
    assert "Q1 evidence noted (open) · answers: narrower" in noted.output

    zero = invoke(["question", "note", "Q1", "registry empty",
                   "--zero-yield", "corpus-gap"])
    assert zero.exit_code == 0, zero.output
    assert "zero yield: corpus-gap" in zero.output

    parked = invoke(["question", "dormant", "Q1", "--until", "2099-01-01",
                     "--note", "waiting on filings"])
    assert parked.exit_code == 0, parked.output
    assert "Q1 dormant · review by 2099-01-01" in parked.output

    woke = invoke(["question", "reopen", "Q1", "--because", "filing landed"])
    assert woke.exit_code == 0, woke.output
    assert "Q1 reopened" in woke.output

    closed = invoke(["question", "close", "Q1", "--reason", "split",
                     "--reopen-when", "the parts recombine"])
    assert closed.exit_code == 0, closed.output
    assert "Q1 closed · split" in closed.output

    listing = invoke(["question", "list"])
    assert "Q1 · closed · who funded it? · split" in listing.output
    filtered = invoke(["question", "list", "--status", "open"])
    assert "no open questions" in filtered.output


def test_question_answer_reopen_when_and_repose_sharpened(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "what about the money?"])
    reposed = invoke(["question", "repose", "Q1",
                      "which 2026 grants exceeded the cap?",
                      "--sharpened", "scope", "--note", "named the year"])
    assert reposed.exit_code == 0, reposed.output
    assert "sharpened: scope" in reposed.output

    answered = invoke(["question", "answer", "Q1", "--note", "three grants",
                       "--reopen-when", "a new grant cycle posts"])
    assert answered.exit_code == 0, answered.output
    assert "reopens when: a new grant cycle posts" in answered.output

    rows = json.loads(invoke(["question", "list", "--json"]).output)
    assert rows[0]["reopen_when"] == ["a new grant cycle posts"]


def test_commission_commands(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "which rows changed?"])
    added = invoke(["commission", "add", "refresh tracker rows",
                    "--universe", "the 180 active rows",
                    "--stop", "every row re-checked once",
                    "--does-not-redo", "no re-discovery of audited rows",
                    "--for", "Q1", "--roi-low", "+0.5"])
    assert added.exit_code == 0, added.output
    assert "K1 proposed · refresh tracker rows · for Q1 · roi +0.5" in added.output

    moved = invoke(["commission", "status", "K1", "dispatched"])
    assert moved.exit_code == 0, moved.output

    back = invoke(["commission", "status", "K1", "returned"])
    assert back.exit_code == 0, back.output
    assert "no --consumed receipt" in back.output

    listing = invoke(["commission", "list"])
    assert "K1 · returned · refresh tracker rows · for Q1" in listing.output
    rows = json.loads(invoke(["commission", "list", "--json"]).output)
    assert rows[0]["universe"] == "the 180 active rows"


def test_pass_echoes_ts_and_reason(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["pass", "vendor blog", "--reason", "self-interested recap"])
    assert result.exit_code == 0, result.output
    # something citable back: the recorded timestamp and the reason
    assert "passed 20" in result.output  # ts starts with the year
    assert "self-interested recap" in result.output


def test_new_bad_slug_is_actionable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke(["new", "Bad Slug!", "--kind", "scout"])
    assert result.exit_code == 1
    assert "invalid slug" in result.output
    assert not (tmp_path / "Bad Slug!").exists()


def test_doctor_fresh_scout_warns_but_exits_zero(tmp_path, monkeypatch):
    # SPEC §13: missing profile-required paths are WARNs while active.
    root = make_notebook(tmp_path / "demo")  # scout, nothing run yet
    monkeypatch.chdir(root)
    result = invoke(["doctor"])
    assert result.exit_code == 0, result.output
    assert "WARN missing-required" in result.output
    assert "ERROR" not in result.output


def test_claim_verified_below_bar_is_refused(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")  # scout: 1 independent original required
    monkeypatch.chdir(root)
    assert invoke(["claim", "add", "unbacked assertion"]).exit_code == 0
    result = invoke(["claim", "status", "C1", "verified"])
    assert result.exit_code == 1
    assert "cannot verify C1" in result.output


def test_claim_list_filters_and_json(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["claim", "add", "first"])
    invoke(["claim", "add", "second"])
    invoke(["claim", "status", "C2", "needs-2nd"])
    listing = invoke(["claim", "list", "--status", "needs-2nd"])
    assert "C2" in listing.output and "C1" not in listing.output
    rows = json.loads(invoke(["claim", "list", "--json"]).output)
    assert [r["id"] for r in rows] == ["C1", "C2"]
    assert rows[0]["description"] == "first"


def test_claim_status_rejects_unknown_status(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["claim", "status", "C1", "sideways"])
    assert result.exit_code == 2  # click.Choice rejects before the library runs
    assert "sideways" in result.output


# ---------------------------------------------------------------- questions / sessions


def test_question_answer_unknown_id(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["question", "answer", "Q9"])
    assert result.exit_code == 1
    assert "Q9" in result.output


def test_question_answer_rejects_non_question_id(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["claim", "add", "some claim"])
    result = invoke(["question", "answer", "C1"])
    assert result.exit_code == 1
    assert "not a question id" in result.output
    # the claim page was NOT touched
    claim_files = list((root / "claims").glob("*.md"))
    assert "answered" not in (root / "claims" / claim_files[0].name).read_text(encoding="utf-8")


def test_question_answer_with_note_lands_on_the_page(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "who funded it?"])
    result = invoke(["question", "answer", "Q1", "--note", "the county, per budget doc"])
    assert result.exit_code == 0, result.output
    page = (root / "questions" / "who-funded-it.md").read_text(encoding="utf-8")
    assert "status: answered" in page
    assert "## Answer\nthe county, per budget doc" in page


def test_question_add_empty_text(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["question", "add", "  "])
    assert result.exit_code == 1
    assert "empty question text" in result.output


def test_session_start_end_and_double_end(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    started = invoke(["session", "start", "sweep", "--model", "m1", "--tools", "rg"])
    assert started.exit_code == 0, started.output
    path = Path(started.output.strip())
    assert path.is_file() and path.name.endswith("-sweep.md")
    assert path.parent == root / "sessions"  # top level (SPEC §3)
    assert "model: m1" in path.read_text(encoding="utf-8")

    ended = invoke(["session", "end", "sweep", "--summary", "done"])
    assert ended.exit_code == 0, ended.output
    assert "## Summary\ndone" in path.read_text(encoding="utf-8")

    again = invoke(["session", "end", "sweep", "--summary", "twice"])
    assert again.exit_code == 1
    assert "already ended" in again.output


# ---------------------------------------------------------------- open / rename


def test_open_resolves_ids_to_page_paths(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "who funded it?"])
    result = invoke(["open", "Q1"])
    assert result.exit_code == 0, result.output
    assert Path(result.output.strip()) == root / "questions" / "who-funded-it.md"


def test_open_resolves_hypothesis_ids_in_analysis(tmp_path, monkeypatch):
    # H# ids live on analysis/ pages (SPEC §9): `flip open H1` must resolve
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    (root / "analysis").mkdir()
    (root / "analysis" / "hypotheses.md").write_text(
        "---\ntype: Hypothesis\nid: H1\naliases: [H1]\n---\n\n# H1: the dip is real\n",
        encoding="utf-8",
    )
    result = invoke(["open", "H1"])
    assert result.exit_code == 0, result.output
    assert Path(result.output.strip()) == root / "analysis" / "hypotheses.md"


def test_open_unknown_id_exits_1_with_hint(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "who funded it?"])
    result = invoke(["open", "Z9"])
    assert result.exit_code == 1
    assert "no page with id 'Z9'" in result.output
    assert "Q1" in result.output  # the hint lists what exists


def test_rename_moves_page_and_rewrites_links(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    payload = tmp_path / "report.txt"
    payload.write_text("vendor says 42%\n", encoding="utf-8")
    invoke(["add-source", str(payload)])
    invoke(["claim", "add", "vendor reports uplift", "--source", "F1"])
    claim_path = root / "claims" / "vendor-reports-uplift.md"
    assert "(../references/report.md)" in claim_path.read_text(encoding="utf-8")
    # prose elsewhere links to it too
    (root / "analysis").mkdir()
    (root / "analysis" / "findings.md").write_text(
        "---\ntype: Finding\n---\nSee [the report](../references/report.md#quote).\n",
        encoding="utf-8",
    )

    result = invoke(["rename", "F1", "vendor-report"])
    assert result.exit_code == 0, result.output
    assert "references/report.md → references/vendor-report.md" in result.output
    assert not (root / "references" / "report.md").exists()
    assert (root / "references" / "vendor-report.md").is_file()
    claim_text = claim_path.read_text(encoding="utf-8")
    assert "(../references/vendor-report.md)" in claim_text
    assert "report-txt" not in claim_text  # resource path rewritten too
    claim_fm = pages.read_page(claim_path).fm
    assert claim_fm["sources"][0]["resource"] == "/references/vendor-report.md"
    prose = (root / "analysis" / "findings.md").read_text(encoding="utf-8")
    assert "(../references/vendor-report.md#quote)" in prose
    # the generated listing picked up the new slug
    assert "vendor-report.md" in (root / "references" / "index.md").read_text(encoding="utf-8")
    # and the id still resolves
    assert "vendor-report.md" in invoke(["open", "F1"]).output


def test_rename_validates_slug_and_target(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "one?"])
    invoke(["question", "add", "two?"])
    bad = invoke(["rename", "Q1", "Bad Slug"])
    assert bad.exit_code == 1
    assert "invalid slug" in bad.output
    reserved = invoke(["rename", "Q1", "index"])
    assert reserved.exit_code == 1
    assert "reserved" in reserved.output
    unknown = invoke(["rename", "Q9", "fine-slug"])
    assert unknown.exit_code == 1
    assert "no page with id 'Q9'" in unknown.output
    collision = invoke(["rename", "Q1", "two"])
    assert collision.exit_code == 1
    assert "already exists" in collision.output
    noop = invoke(["rename", "Q1", "one"])
    assert noop.exit_code == 1
    assert "nothing to do" in noop.output


# ---------------------------------------------------------------- show / doctor


def test_show_rejects_conflicting_flags(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["show", "--claims", "--stale"])
    assert result.exit_code == 1
    assert "at most one" in result.output


def test_show_stale_lists_open_questions(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "still open?"])
    result = invoke(["show", "--stale"])
    assert result.exit_code == 0
    assert "OPEN QUESTIONS" in result.output


def test_doctor_exits_1_on_error_and_emits_json(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    (root / "notebook.md").unlink()
    text = invoke(["doctor"])
    assert text.exit_code == 1
    assert "missing-notebook" in text.output
    as_json = invoke(["doctor", "--json"])
    assert as_json.exit_code == 1
    findings = json.loads(as_json.output)
    assert {"level", "code", "message", "path"} <= set(findings[0])
    assert any(f["code"] == "missing-notebook" for f in findings)


# ---------------------------------------------------------------- index / export


def test_index_writes_registry(tmp_path, monkeypatch):
    make_notebook(tmp_path / "projects" / "demo")
    monkeypatch.chdir(tmp_path)
    result = invoke(["index", "--root", str(tmp_path / "projects")])
    assert result.exit_code == 0, result.output
    assert "indexed 1 notebook(s)" in result.output
    rows = [
        json.loads(line)
        for line in (tmp_path / "fliphome" / "index.jsonl").read_text().splitlines()
    ]
    assert rows[0]["slug"] == "demo"


def test_index_defaults_to_cwd(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["index"])
    assert result.exit_code == 0, result.output
    assert "indexed 1 notebook(s)" in result.output


def test_index_counts_workspaces_separately(tmp_path, monkeypatch):
    # A workspace row is not a notebook: 1 workspace + 1 notebook inside it
    # must not read as "indexed 2 notebook(s)".
    ws_root = tmp_path / "vault"
    make_notebook(ws_root / "demo")
    monkeypatch.chdir(ws_root)
    assert invoke(["ws", "init"]).exit_code == 0
    monkeypatch.chdir(tmp_path)
    result = invoke(["index", "--root", str(ws_root)])
    assert result.exit_code == 0, result.output
    assert "indexed 1 notebook(s) and 1 workspace(s)" in result.output


def test_index_nonexistent_root_is_rejected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke(["index", "--root", str(tmp_path / "nope")])
    assert result.exit_code == 2  # click validates existence


def test_export_csl_stdout_and_file(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    payload = tmp_path / "data.csv"
    payload.write_text("a,b\n", encoding="utf-8")
    invoke(["add-source", str(payload), "--kind", "file"])
    items = json.loads(invoke(["export", "csl"]).output)
    assert items[0]["id"] == "F1"
    out = tmp_path / "refs.json"
    result = invoke(["export", "csl", "--output", str(out)])
    assert result.exit_code == 0
    assert json.loads(out.read_text(encoding="utf-8")) == items


def test_export_json_cli_stdout_file_and_policy(tmp_path, monkeypatch):
    # default visibility (internal) refuses; --include-private overrides
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    refused = invoke(["export", "json"])
    assert refused.exit_code != 0
    assert "visibility is 'internal'" in refused.output
    data = json.loads(invoke(["export", "json", "--include-private"]).output)
    assert data["contract"] == "flip-render/1"
    out = tmp_path / "render.json"
    result = invoke(["export", "json", "--include-private", "--out", str(out)])
    assert result.exit_code == 0
    assert "flip-render/1" in result.output
    file_data = json.loads(out.read_text(encoding="utf-8"))
    file_data.pop("generated"), data.pop("generated")
    assert file_data == data


def test_export_json_out_refuses_notebook_interior_allows_renders(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    # inside the evidentiary tree: refused (a render is derived, not evidence)
    refused = invoke(["export", "json", "--include-private", "--out", "references/leak.json"])
    assert refused.exit_code != 0
    assert "refusing to write inside the notebook" in refused.output
    assert not (root / "references" / "leak.json").exists()
    # renders/ is the sanctioned in-notebook home; parents are created
    ok = invoke(["export", "json", "--include-private", "--out", "renders/site/data.json"])
    assert ok.exit_code == 0, ok.output
    assert json.loads((root / "renders" / "site" / "data.json").read_text(encoding="utf-8"))


def test_export_bag_writes_bag_and_refuses_existing_dest(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    dest = tmp_path / "bag"
    result = invoke(["export", "bag", str(dest)])
    assert result.exit_code == 0, result.output
    assert (dest / "bagit.txt").is_file()
    assert (dest / "data" / "index.md").is_file()
    manifest = (dest / "manifest-sha256.txt").read_text(encoding="utf-8")
    assert "data/notebook.md" in manifest
    again = invoke(["export", "bag", str(dest)])
    assert again.exit_code == 1
    assert "already exists" in again.output


# `flip export okf` wiring/behavior is owned by okf.py; see tests/test_okf.py.


# ---------------------------------------------------------------- migrate


def make_v03_notebook(root: Path) -> Path:
    """A minimal hand-built v0.3 notebook: notebook.toml + JSONL entity ledgers."""
    root.mkdir(parents=True)
    (root / "notebook.toml").write_text(
        'slug = "old"\nkind = "scout"\nstatus = "active"\n'
        'created = "2026-01-01"\nupdated = "2026-01-02"\n',
        encoding="utf-8",
    )
    (root / "notebook.md").write_text("# Reporter's notebook — old\n", encoding="utf-8")
    (root / "sources").mkdir()
    (root / "sources" / "ledger.jsonl").write_text(
        json.dumps({"id": "A1", "kind": "web", "title": "Vendor study",
                    "url": "https://example.com/study", "grade": "B",
                    "independence": "original"}) + "\n",
        encoding="utf-8",
    )
    (root / "analysis").mkdir()
    (root / "analysis" / "claims.jsonl").write_text(
        json.dumps({"id": "C1", "text": "vendor reports uplift", "status": "asserted",
                    "load_bearing": False, "sources": ["A1"]}) + "\n",
        encoding="utf-8",
    )
    return root


def test_migrate_converts_v03_and_walks_up(tmp_path, monkeypatch):
    root = make_v03_notebook(tmp_path / "old")
    sub = root / "analysis"
    monkeypatch.chdir(sub)  # migrate must find the v0.3 root by walking up
    result = invoke(["migrate"])
    assert result.exit_code == 0, result.output
    assert "1 sources" in result.output and "1 claims" in result.output
    assert not (root / "notebook.toml").exists()
    assert (root / "index.md").is_file()
    assert (root / "references" / "vendor-study.md").is_file()
    monkeypatch.chdir(root)
    shown = json.loads(invoke(["show", "--json"]).output)
    assert shown["slug"] == "old"
    assert [c["id"] for c in shown["claims_needing_work"]] == ["C1"]


def test_migrate_refuses_v04_and_non_notebooks(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["migrate"])
    assert result.exit_code == 1
    assert "already at the current profile" in result.output
    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    result = invoke(["migrate"])
    assert result.exit_code == 1
    assert "not a flip notebook" in result.output


# ---------------------------------------------------------------- claim source / verify / repose


def _seed_claim(root: Path, monkeypatch) -> None:
    monkeypatch.chdir(root)
    payload = root.parent / "src1.txt"
    payload.write_text("primary evidence\n", encoding="utf-8")
    assert invoke(["add-source", str(payload)]).exit_code == 0  # F1
    assert invoke(["grade", "F1", "--independence", "independent",
                    "--basis", "official-record"]).exit_code == 0
    assert invoke(["claim", "add", "the finding holds", "--load-bearing"]).exit_code == 0  # C1


def test_claim_source_add_rm_wiring(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    _seed_claim(root, monkeypatch)
    added = invoke(["claim", "source", "add", "C1", "F1"])
    assert added.exit_code == 0, added.output
    assert "linked F1" in added.output and "corroboration: 1" in added.output
    removed = invoke(["claim", "source", "rm", "C1", "F1"])
    assert removed.exit_code == 0, removed.output
    assert "unlinked F1" in removed.output and "corroboration: 0" in removed.output


def test_claim_source_add_unknown_id_refused(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    _seed_claim(root, monkeypatch)
    result = invoke(["claim", "source", "add", "C1", "ZZ9"])
    assert result.exit_code == 1
    assert "unknown source id(s) ZZ9" in result.output


def test_claim_verify_and_gate(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")  # scout: min_independent 1
    _seed_claim(root, monkeypatch)  # C1 has no sources → below the bar
    refused = invoke(["claim", "status", "C1", "verified"])
    assert refused.exit_code == 1
    assert "flip claim verify C1" in refused.output  # refusal names the verify path
    rec = invoke(["claim", "verify", "C1", "--method", "adversarial", "--note", "skeptic pass"])
    assert rec.exit_code == 0, rec.output
    assert "verified via adversarial" in rec.output
    ok = invoke(["claim", "status", "C1", "verified"])
    assert ok.exit_code == 0, ok.output
    assert "C1 → verified" in ok.output


def test_question_repose_wiring(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    assert invoke(["question", "add", "who?"]).exit_code == 0
    result = invoke(["question", "repose", "Q1", "who, exactly?"])
    assert result.exit_code == 0, result.output
    assert "Q1 re-posed" in result.output
    page = pages.read_page(root / "questions" / "who.md")
    assert page.fm["formulations"][0]["text"] == "who?"
    assert page.body.lstrip("\n").startswith("who, exactly?")


# ---------------------------------------------------------------- root anchoring / attribution (Lane D)


def test_mutation_from_inside_claims_dir_lands_correctly(tmp_path, monkeypatch):
    # the runs-under-the-wrong-directory corruption class: a write from inside
    # claims/ must anchor on the notebook root, not CWD.
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    assert invoke(["question", "add", "seed?"]).exit_code == 0
    claims_dir = root / "claims"
    claims_dir.mkdir(exist_ok=True)
    monkeypatch.chdir(claims_dir)
    result = invoke(["question", "add", "from inside claims?"])
    assert result.exit_code == 0, result.output
    # the page lands under root/questions/, never under root/claims/questions/
    assert (root / "questions" / "from-inside-claims.md").is_file()
    assert not (claims_dir / "questions").exists()


def test_notebook_pin_lets_command_run_from_outside(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(tmp_path)  # outside any notebook
    result = invoke(["--notebook", str(root), "question", "add", "pinned?"])
    assert result.exit_code == 0, result.output
    assert (root / "questions" / "pinned.md").is_file()


def test_notebook_pin_resolves_refs_from_outside(tmp_path, monkeypatch):
    # regression: `flip --notebook <path> resolve A3` crashed (ws_root None)
    # when run outside the notebook — the pin must anchor resolution too
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    invoke(["question", "add", "resolvable?"])
    monkeypatch.chdir(tmp_path)  # outside any notebook or workspace
    result = invoke(["--notebook", str(root), "resolve", "Q1"])
    assert result.exit_code == 0, result.output
    assert result.output.strip().endswith("resolvable.md")
    opened = invoke(["--notebook", str(root), "open", "Q1"])
    assert opened.exit_code == 0, opened.output


def test_claim_add_notes_dangling_source_ids(tmp_path, monkeypatch):
    # dangling cites stay legal (§6.1) — but the CLI says so at assert time
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["claim", "add", "cites a ghost", "--source", "A99"])
    assert result.exit_code == 0, result.output
    assert "A99 not captured yet" in result.output
    assert "dangling" in result.output


def test_flip_notebook_env_pins_root(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FLIP_NOTEBOOK", str(root))
    result = invoke(["question", "add", "env pinned?"])
    assert result.exit_code == 0, result.output
    assert (root / "questions" / "env-pinned.md").is_file()


def test_notebook_pin_disagreement_refuses(tmp_path, monkeypatch):
    a = make_notebook(tmp_path / "a", slug="a")
    b = make_notebook(tmp_path / "b", slug="b")
    monkeypatch.chdir(a)  # CWD walk-up resolves to a…
    result = invoke(["--notebook", str(b), "question", "add", "which?"])  # …pin says b
    assert result.exit_code == 1
    assert "refusing to act" in result.output
    assert not (a / "questions").exists() and not (b / "questions").exists()


def test_notebook_pin_not_a_notebook_refuses(tmp_path, monkeypatch):
    plain = tmp_path / "plain"
    plain.mkdir()
    result = invoke(["--notebook", str(plain), "question", "add", "x?"])
    assert result.exit_code == 1
    assert "not a flip notebook root" in result.output


def test_actor_flag_overrides_env(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    monkeypatch.setenv("FLIP_ACTOR", "human:env")
    assert invoke(["--actor", "agent:flag", "question", "add", "who?"]).exit_code == 0
    page = pages.read_page(root / "questions" / "who.md")
    assert pages.generated_by(page.fm) == "agent:flag"  # --actor wins over FLIP_ACTOR


def test_actor_falls_back_to_env_without_flag(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    monkeypatch.setenv("FLIP_ACTOR", "human:env")
    assert invoke(["question", "add", "who?"]).exit_code == 0
    fm = pages.read_page(root / "questions" / "who.md").fm
    assert pages.generated_by(fm) == "human:env"


# ---------------------------------------------------------------- ws show / auto-bind


def test_new_under_workspace_autobinds(tmp_path, monkeypatch):
    from flip.workspace import load_workspace

    ws = tmp_path / "vault"
    ws.mkdir()
    monkeypatch.chdir(ws)
    assert invoke(["ws", "init"]).exit_code == 0
    result = invoke(["new", "recipes", "--kind", "scout"])
    assert result.exit_code == 0, result.output
    assert "bound into workspace as 'recipes'" in result.output
    assert load_workspace(ws).notebooks == {"recipes": "recipes"}


def test_new_under_workspace_suffixes_handle_collision(tmp_path, monkeypatch):
    from flip.workspace import load_workspace

    ws = tmp_path / "vault"
    ws.mkdir()
    monkeypatch.chdir(ws)
    invoke(["ws", "init"])
    invoke(["new", "recipes", "--kind", "scout"])  # binds 'recipes'
    # a second notebook whose slug also derives 'recipes' gets 'recipes-2'
    result = invoke(["new", "recipes", "--kind", "scout", "--dest", str(ws / "more" / "recipes")])
    assert result.exit_code == 0, result.output
    assert "bound into workspace as 'recipes-2'" in result.output
    assert load_workspace(ws).notebooks["recipes-2"] == "more/recipes"


def test_new_outside_workspace_does_not_bind(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke(["new", "solo", "--kind", "scout"])
    assert result.exit_code == 0, result.output
    assert "bound into workspace" not in result.output


def test_ws_show_cli_text_and_json(tmp_path, monkeypatch):
    ws = tmp_path / "vault"
    ws.mkdir()
    monkeypatch.chdir(ws)
    invoke(["ws", "init"])
    invoke(["new", "recipes", "--kind", "scout"])
    monkeypatch.chdir(ws / "recipes")
    assert invoke(["question", "add", "who pays?"]).exit_code == 0
    monkeypatch.chdir(ws)
    text = invoke(["ws", "show"])
    assert text.exit_code == 0, text.output
    assert "recipes · scout · active" in text.output
    assert "OPEN QUESTIONS (1)" in text.output
    data = json.loads(invoke(["ws", "show", "--json"]).output)
    assert data["notebooks"][0]["handle"] == "recipes"
    assert data["notebooks"][0]["open_questions"][0]["id"] == "Q1"


def test_ws_show_open_claims_mutually_exclusive(tmp_path, monkeypatch):
    ws = tmp_path / "vault"
    ws.mkdir()
    monkeypatch.chdir(ws)
    invoke(["ws", "init"])
    result = invoke(["ws", "show", "--open", "--claims"])
    assert result.exit_code != 0
    assert "at most one" in result.output


# ---------------------------------------------------------------- cli map (Lane E)


def _tree_leaves(group, prefix=()):
    import click

    out = []
    for name, sub in group.commands.items():
        path = (*prefix, name)
        if isinstance(sub, click.Group):
            out += _tree_leaves(sub, path)
        else:
            out.append(" ".join(("flip", *path)))
    return out


def test_cli_map_json_lists_every_leaf():
    data = json.loads(invoke(["cli", "--json"]).output)
    got = {c["command"] for c in data["commands"]}
    assert got == set(_tree_leaves(main))  # generated from the live tree, no drift
    assert "flip cli" in got  # the map lists itself
    assert "--actor" in data["global_options"] and "--notebook" in data["global_options"]


def test_cli_map_json_captures_flags_and_args():
    data = json.loads(invoke(["cli", "--json"]).output)
    by_cmd = {c["command"]: c for c in data["commands"]}
    verify = by_cmd["flip claim verify"]
    assert verify["arguments"] == ["CLAIM_ID"]
    opt_names = {o["name"] for o in verify["options"]}
    assert {"--method", "--against", "--note"} <= opt_names
    assert any(o["name"] == "--method" and o["required"] for o in verify["options"])


def test_cli_map_text_has_actor_line_and_commands():
    out = invoke(["cli"]).output
    assert "there is no other actor flag" in out
    assert "flip claim verify <CLAIM_ID>" in out
    assert "flip ws show" in out


# ---------------------------------------------------------------- unknown-leaf suggestions


def test_unknown_leaf_suggests_add_and_never_executes(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["question", "who pays?"])
    assert result.exit_code != 0
    assert 'did you mean `flip question add "who pays?"`' in result.output
    assert "full command map: `flip cli`" in result.output
    assert not (root / "questions").exists()  # suggestion only — nothing ran


def test_unknown_leaf_typo_fuzzy_matches(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["claim", "ad"])
    assert result.exit_code != 0
    assert "did you mean `flip claim add`" in result.output


def test_unknown_leaf_lists_subcommands_when_no_guess(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    result = invoke(["session", "frobnicate"])
    assert result.exit_code != 0
    assert "no such subcommand 'frobnicate'" in result.output
    assert "subcommands: end, list, start" in result.output


# ---------------------------------------------------------------- doctor: expected vs real (E3)


def test_doctor_text_segregates_expected_until_use(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo", kind="scout")
    monkeypatch.chdir(root)
    result = invoke(["doctor"])
    assert result.exit_code == 0
    out = result.output
    assert "expected until use" in out
    # the appears-with-use notices sit under that section, not as top findings
    idx = out.index("expected until use")
    assert "missing-required" in out[idx:]
    assert "missing-required" not in out[:idx]


def test_doctor_json_marks_expected(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo", kind="scout")
    monkeypatch.chdir(root)
    data = json.loads(invoke(["doctor", "--json"]).output)
    missing = [f for f in data if f["code"] == "missing-required"]
    assert missing and all(f["expected"] for f in missing)
    # everything else in a fresh scout is either absent or a genuine finding
    assert all("expected" in f for f in data)  # the field is always present


# ---------------------------------------------------------------- misc


def test_version_flag():
    result = invoke(["--version"])
    assert result.exit_code == 0
    assert "flip" in result.output


def test_unicode_output_survives_narrow_process_encoding(tmp_path):
    root = make_notebook(tmp_path / "demo")
    assert invoke(["--notebook", str(root), "claim", "add", "A useful claim"]).exit_code == 0
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "cp1252"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "flip.cli",
            "--notebook",
            str(root),
            "claim",
            "status",
            "C1",
            "needs-2nd",
        ],
        capture_output=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert "C1 → needs-2nd" in result.stdout.decode("utf-8")


# --- flip grade --explain -------------------------------------------------------


def _graded(tmp_path: Path, *args: str) -> Path:
    root = make_notebook(tmp_path / "nb")
    target = tmp_path / "capture.csv"
    target.write_text("x\n", encoding="utf-8")
    assert invoke(["--notebook", str(root), "add-source", str(target)]).exit_code == 0
    if args:
        assert invoke(["--notebook", str(root), "grade", "F1", *args]).exit_code == 0
    return root


def test_grade_explain_names_what_moves_the_letter(tmp_path):
    # Only three of the seven graded fields move the letter, and `method` alone
    # gates B — discoverable before this flag only by reading derive_grade.
    root = _graded(tmp_path, "--independence", "independent",
                   "--basis", "official-record", "--n", "12 districts")
    result = invoke(["--notebook", str(root), "grade", "F1", "--explain"])
    assert result.exit_code == 0, result.output
    assert "grade A (derived)" in result.output
    assert "because:" in result.output
    assert "to move it: A is the ceiling" in result.output
    assert "method: —" in result.output
    assert "record_authority: —" in result.output
    assert "documentation only (never moves the letter):" in result.output
    assert "n=12 districts" in result.output


def test_official_record_authority_is_scoped_and_reversible(tmp_path):
    root = _graded(tmp_path, "--independence", "self-reported", "--basis", "official-record",
                   "--method", "Issued proposed budget table")
    grade = ["--notebook", str(root), "grade", "F1"]
    assert "grade C" in invoke([*grade, "--explain"]).output
    args = ["--authority-role", "issuer", "--authority-for", "The proposed allocation",
            "--authority-limit", "Adoption and actual spending need separate records"]
    assert "grade B" in invoke([*grade, *args]).output
    explained = invoke([*grade, "--explain"]).output
    assert "proposed allocation" in explained and "actual spending" in explained
    assert "self-reported" in explained
    assert "grade C" in invoke([*grade, "--base-undefined"]).output
    assert "grade B" in invoke([*grade, "--base-defined"]).output
    assert "grade C" in invoke([*grade, "--clear-authority"]).output
    assert invoke([*grade, "--authority-for", "Everything"]).exit_code != 0
    assert "grade B" in invoke([*grade, *args]).output
    assert "grade C" in invoke([*grade, "--method", "Revised reading of the production process"]).output
    assert "grade B" in invoke([*grade, *args]).output
    assert "grade D" in invoke([*grade, "--independence", "derivative"]).output
    assert invoke([*grade, *args]).exit_code != 0


def test_grade_explain_writes_nothing(tmp_path):
    root = _graded(tmp_path, "--independence", "self-reported")
    before = (root / "references" / "capture.md").read_text(encoding="utf-8")
    assert invoke(["--notebook", str(root), "grade", "F1", "--explain"]).exit_code == 0
    assert (root / "references" / "capture.md").read_text(encoding="utf-8") == before


def test_grade_explain_on_an_unjudged_source(tmp_path):
    root = _graded(tmp_path)
    result = invoke(["--notebook", str(root), "grade", "F1", "--explain"])
    assert result.exit_code == 0, result.output
    assert "grade ? (derived)" in result.output
    assert "capture is custody, not judgment" in result.output


def test_grade_explain_unknown_id(tmp_path):
    root = _graded(tmp_path)
    result = invoke(["--notebook", str(root), "grade", "A99", "--explain"])
    assert result.exit_code != 0
    assert "unknown source id" in result.output


# --- source list shows the DERIVED letter ---------------------------------------


def test_source_list_names_the_stored_letter_when_it_disagrees(tmp_path):
    root = make_notebook(tmp_path / "nb")
    pages.write_page(
        root / "references" / "stale.md",
        {"type": "Source", "id": "A1", "aliases": ["A1"], "title": "Carried over",
         "grade": "A", "independence": "original", "freshness": "fresh"},
        "# Carried over\n",
    )
    result = invoke(["--notebook", str(root), "source", "list"])
    assert result.exit_code == 0, result.output
    assert "? (stored A)" in result.output
    assert "corroborates nothing until re-judged" in result.output


# --- source retitle -------------------------------------------------------------


def test_source_retitle_handles_a_colon(tmp_path):
    root = _graded(tmp_path)
    result = invoke(["--notebook", str(root), "source", "retitle", "F1",
                     "Report: Q3 findings"])
    assert result.exit_code == 0, result.output
    assert "Report: Q3 findings" in result.output
    # the page still parses — an unquoted colon here broke `flip rename`
    # across a whole notebook until fixed by hand
    assert invoke(["--notebook", str(root), "source", "list"]).exit_code == 0
    assert pages.read_page(root / "references" / "capture.md").fm["title"] == \
        "Report: Q3 findings"


# --- doctor collapses a repeated code ------------------------------------------


def test_doctor_collapses_repeated_codes_but_json_keeps_all(tmp_path):
    root = make_notebook(tmp_path / "nb")
    for sid in ("A1", "A2", "A3", "A4", "A5"):
        pages.write_page(
            root / "references" / f"{sid.lower()}.md",
            {"type": "Source", "id": sid, "aliases": [sid], "title": f"source {sid}",
             "grade": "A", "independence": "original"},
            f"# source {sid}\n",
        )
    text = invoke(["--notebook", str(root), "doctor"]).output
    assert "and 2 more with the same code (--json for all)" in text
    assert text.count("WARN pre-08-vocabulary references/") == 3
    payload = json.loads(invoke(["--notebook", str(root), "doctor", "--json"]).output)
    assert len([f for f in payload if f["code"] == "pre-08-vocabulary"]) == 5
    assert payload[0]["code"] == "vocabulary-drift"  # the cause still leads


# --- what an agent sees when capture comes back empty-handed --------------------


def _fetcher(tmp_path: Path, name: str, body: str) -> Path:
    script = tmp_path / name
    script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    script.chmod(script.stat().st_mode | 0o100)
    return script


def _config(tmp_path: Path, text: str) -> Path:
    home = tmp_path / "fliphome"
    home.mkdir(exist_ok=True)
    (home / "config.toml").write_text(text, encoding="utf-8")
    return home / "config.toml"


def test_add_source_empty_handed_points_at_the_ladder_not_at_the_config(tmp_path):
    """The failure that started this: an agent asked for a paywalled paper, was
    told its configuration was probably broken, went off and improvised raw
    HTTP calls of its own. Nothing in the message named a next rung, the record
    option, or `flip pass` — so none of them happened."""
    root = make_notebook(tmp_path / "nb")
    tool = _fetcher(tmp_path, "papertool", "exit 0\n")
    _config(tmp_path, f'[fetchers]\npaper = "{tool} get {{id}} {{dest}}"\n')

    result = invoke(["--notebook", str(root), "add-source", "10.1017/S0140525X04000056",
                     "--kind", "paper"])
    assert result.exit_code == 1
    out = result.output
    assert "ran clean (exit 0)" in out and "brought nothing back" in out
    assert "archive-replay" in out and "publisher-api" in out
    assert f"{tool} --help" in out          # the tool has more verbs than flip wires
    assert "--record" in out
    assert "flip pass" in out
    assert "make sure its command" not in out   # the old misdiagnosis, retired


def test_add_source_record_opens_a_citable_page_for_what_it_could_not_get(tmp_path):
    root = make_notebook(tmp_path / "nb")
    result = invoke(["--notebook", str(root), "add-source", "10.1017/S0140525X04000056",
                     "--kind", "paper", "--record",
                     "--note", "fetcher found it, no full text; no archive snapshot"])
    assert result.exit_code == 0, result.output
    assert "P1" in result.output
    assert "recorded, not captured" in result.output
    assert "corroborates nothing" in result.output
    # no "judge it after reading" prompt: there is nothing to read
    assert "judge it after reading" not in result.output
    page = pages.read_page(root / "references" / "10-1017-s0140525x04000056.md")
    assert page.fm["status"] == "recorded" and page.fm["grade"] == "?"


def test_add_source_says_a_capture_is_thin_when_it_lands_not_only_at_doctor_time(tmp_path):
    """A JS shell captured as 200 is the failure that reads as a success. doctor
    has always named it — but doctor runs later, and by then the thin bytes have
    been cited. The moment to look in sources/raw/ is the moment it lands."""
    root = make_notebook(tmp_path / "nb")
    tool = _fetcher(
        tmp_path, "shellfetch",
        'printf "<html><body><noscript>enable JS</noscript></body></html>" > "$2/p.html"\n'
        'printf \'{"flip":{"strategy":"http-get","mime":"text/html"}}\' > "$2/flip.json"\n',
    )
    _config(tmp_path, f'[fetchers]\nweb = "{tool} {{url}} {{dest}}"\n')

    result = invoke(["--notebook", str(root), "add-source", "https://example.com/paper"])
    assert result.exit_code == 0, result.output
    assert "warning: thin capture" in result.output
    assert "sources/raw/A1/p.html" in result.output      # go and look at it
    assert "archive-replay" in result.output             # rungs still above us
    assert "http-get" not in result.output.split("climb (SPEC §5.1):")[1]
    assert "--record" in result.output


def test_config_show_names_the_lanes_this_machine_has(tmp_path):
    """"What tooling do I actually have here?" had no answer short of reading
    config.toml — so an agent that hit a wall improvised instead of reaching for
    a lane sitting right there."""
    _config(
        tmp_path,
        '[fetchers]\npaper = "papertool get {id} {dest}"\n'
        '[fetchers.web]\ndefault = "webtool {url} {dest}"\n'
        'browser = "rendertool {url} {dest}"\n'
        '[knowledge]\nrecall = "localcorpus {query}"\n',
    )
    result = invoke(["config", "show"])
    assert result.exit_code == 0, result.output
    assert "[fetchers]" in result.output and "[knowledge]" in result.output
    assert "papertool get {id} {dest}" in result.output
    assert "--via browser" in result.output
    assert "one verb of whatever fills it" in result.output

    payload = json.loads(invoke(["config", "show", "--json"]).output)
    assert payload["exists"] is True
    assert {(r["key"], r["variant"]) for r in payload["lanes"]} == {
        ("paper", None), ("web", "default"), ("web", "browser"), ("recall", None),
    }


def test_config_show_without_a_config_says_how_to_get_one(tmp_path):
    result = invoke(["config", "show"])
    assert result.exit_code == 1
    assert "flip config init" in result.output


def test_config_show_names_a_config_that_does_not_parse(tmp_path):
    """Uncommenting the starter's named-lane example under a live `web = "…"` line
    is a TOML duplicate key; `config show` reported it as "configures no lanes",
    which sends the operator to add lanes they already wrote."""
    _config(
        tmp_path,
        '[fetchers]\nweb = "webtool {url} {dest}"\n\n'
        '[fetchers.web]\nrender = "rendertool {url} {dest}"\n',
    )
    result = invoke(["config", "show"])
    assert result.exit_code == 1
    assert "not valid TOML" in result.output
    assert "configures no lanes" not in result.output
    assert "[fetchers.web]" in result.output and "default" in result.output


def test_starter_config_shows_named_lanes_with_their_default():
    from flip.integrations import STARTER_CONFIG
    block = STARTER_CONFIG.split("# [fetchers.web]", 1)[1].split("\n#\n", 1)[0]
    assert '# default  = "flip-fetch {url} {dest}"' in block
    assert "DELETE the `web" in STARTER_CONFIG


def test_claim_about_cites_the_source_the_claim_is_about(tmp_path, monkeypatch):
    """One spelling for the distinction, and it is a flag rather than a suffix
    on the id: `handle:ID` already means a workspace-qualified alias in flip,
    so `--source ID:subject` would have overloaded a separator that is already
    load-bearing. `--about` also reads as what it is — the claim is ABOUT this
    source — where a role suffix reads as a type annotation."""
    root = make_notebook(tmp_path / "demo")
    _seed_claim(root, monkeypatch)
    added = invoke(["claim", "source", "add", "C1", "--about", "F1"])
    assert added.exit_code == 0, added.output
    assert "linked F1" in added.output
    # never 0: the axis does not apply, and a zero here reads as thin evidence
    assert "corroboration: n/a (subject)" in added.output
    assert "corroboration: 0" not in added.output


def test_claim_add_about_and_source_can_be_mixed(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    _seed_claim(root, monkeypatch)  # F1 is graded independent
    result = invoke(["claim", "add", "the filing says X, and reporters relay it",
                     "--about", "F1", "--load-bearing"])
    assert result.exit_code == 0, result.output
    assert "corroboration: n/a (subject)" in result.output


def test_claim_source_add_reroles_and_says_so(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    _seed_claim(root, monkeypatch)
    assert invoke(["claim", "source", "add", "C1", "F1"]).exit_code == 0
    rerolled = invoke(["claim", "source", "add", "C1", "--about", "F1"])
    assert rerolled.exit_code == 0, rerolled.output
    assert "re-roled F1" in rerolled.output
    assert "corroboration: n/a (subject)" in rerolled.output


def test_claim_source_add_needs_at_least_one_citation(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    _seed_claim(root, monkeypatch)
    result = invoke(["claim", "source", "add", "C1"])
    assert result.exit_code != 0
    assert "--about" in result.output


# ------------------------------------------------- scale hardening (0.19) CLI


def _stuffed_capture(root: Path, with_provenance: bool = True) -> bytes:
    """A capture whose envelope holds a PDF inside a JSON string field."""
    from flip.util import append_jsonl, sha256_file

    payload = b"%PDF-1.7\n" + b"z" * 4000 + b"\n%%EOF"
    raw = root / "sources" / "raw" / "A1"
    raw.mkdir(parents=True, exist_ok=True)
    envelope = raw / "capture.json"
    envelope.write_text(
        json.dumps({"url": "https://example.com/p.pdf", "html": payload.decode("latin-1")}),
        encoding="utf-8",
    )
    pages.write_page(
        root / "references" / "a-paper.md",
        {"type": "Source", "id": "A1", "aliases": ["A1"], "title": "A Paper",
         "description": "paper source", "local": "sources/raw/A1/capture.json",
         "grade": "?", "status": "captured"},
        "# A Paper\n",
    )
    if with_provenance:
        append_jsonl(
            root / "sources" / "_provenance.jsonl",
            {"ts": "2026-08-01T09:00:00Z", "source_id": "A1",
             "url": "https://example.com/p.pdf",
             "local_path": "sources/raw/A1/capture.json",
             "sha256": sha256_file(envelope), "bytes": envelope.stat().st_size,
             "tool": "paperfetch", "tool_version": "paperfetch 2.1",
             "strategy": "http-get", "mime": "application/pdf", "actor": "human:test"},
        )
    return payload


def test_doctor_fix_rescues_a_document_from_its_envelope(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    payload = _stuffed_capture(root)

    result = invoke(["doctor", "--fix"])
    assert result.exit_code == 0, result.output
    assert "rescued sources/raw/A1/capture-html.pdf" in result.output

    # the bytes survive exactly — a rescue that corrupts custody is worse than
    # the bloat it fixes
    assert (root / "sources" / "raw" / "A1" / "capture-html.pdf").read_bytes() == payload
    envelope = json.loads((root / "sources" / "raw" / "A1" / "capture.json").read_text())
    assert envelope["html"].startswith("[flip: binary payload")
    assert envelope["url"] == "https://example.com/p.pdf"  # metadata untouched
    # the page points at the document, and the rescue is in the ledger
    assert pages.read_page(root / "references" / "a-paper.md").fm["local"] == (
        "sources/raw/A1/capture-html.pdf"
    )
    # the rescued bytes inherit the acquisition that fetched them: same URL,
    # same method, same tool. A row that dropped those would turn an honest
    # http-get capture into a source with no method on record — the very
    # finding this release stopped inventing.
    from flip.util import read_jsonl, sha256_file

    rows = read_jsonl(root / "sources" / "_provenance.jsonl")
    rescued_row = next(r for r in rows if r["local_path"].endswith("capture-html.pdf"))
    assert rescued_row["strategy"] == "http-get"
    assert rescued_row["url"] == "https://example.com/p.pdf"
    assert rescued_row["tool"] == "paperfetch"
    assert rescued_row["event"] == "rematerialize"
    assert "materialized out of capture.json" in rescued_row["note"]
    # the source still reports the method it was captured by
    from flip import sources as sources_mod

    assert sources_mod.latest_capture_event(root, "A1")["strategy"] == "http-get"
    assert "unreported-method" not in invoke(["doctor"]).output

    # the envelope changed while under custody, so its fixity row is superseded
    # rather than left asserting a hash the file no longer has
    envelope_rows = [r for r in rows if r["local_path"].endswith("capture.json")]
    assert len(envelope_rows) == 2
    assert envelope_rows[-1]["sha256"] == sha256_file(
        root / "sources" / "raw" / "A1" / "capture.json"
    )
    assert "supersedes the prior fixity row" in envelope_rows[-1]["note"]
    # and the finding it repairs is gone
    assert "binary-in-envelope" not in invoke(["doctor"]).output


def test_doctor_fix_is_idempotent(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    _stuffed_capture(root)
    assert invoke(["doctor", "--fix"]).exit_code == 0
    prov_after_first = (root / "sources" / "_provenance.jsonl").read_text(encoding="utf-8")

    second = invoke(["doctor", "--fix"])
    assert second.exit_code == 0, second.output
    assert "rescued" not in second.output  # nothing left to rescue
    assert (root / "sources" / "_provenance.jsonl").read_text(encoding="utf-8") == prov_after_first


def test_doctor_fix_leaves_unrecoverable_bytes_alone(tmp_path, monkeypatch):
    # A lossy decode upstream means the bytes are already gone; a breadcrumb
    # written over them would destroy the last record of what happened.
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    raw = root / "sources" / "raw" / "A1"
    raw.mkdir(parents=True)
    lossy = "%PDF-1.7\n�� broken � bytes"
    (raw / "capture.json").write_text(json.dumps({"html": lossy}), encoding="utf-8")

    assert invoke(["doctor", "--fix"]).exit_code == 0
    assert json.loads((raw / "capture.json").read_text())["html"] == lossy
    assert not list(raw.glob("*.pdf"))


def test_doctor_code_narrows_and_rejects_unknown_codes(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    _stuffed_capture(root)

    narrowed = invoke(["doctor", "--code", "binary-in-envelope", "--json"])
    assert narrowed.exit_code == 0, narrowed.output
    assert {f["code"] for f in json.loads(narrowed.output)} == {"binary-in-envelope"}

    quiet = invoke(["doctor", "--code", "duplicate-custody"])
    assert "ok: no findings for 'duplicate-custody'" in quiet.output

    unknown = invoke(["doctor", "--code", "not-a-real-code"])
    assert unknown.exit_code != 0
    assert "unknown finding code" in unknown.output
    assert "binary-in-envelope" in unknown.output  # it names what it does emit


def test_doctor_limit_truncates_out_loud(tmp_path, monkeypatch):
    # A truncated list that doesn't say so reads as complete.
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    for n in range(4):
        raw = root / "sources" / "raw" / f"A{n}"
        raw.mkdir(parents=True)
        (raw / "capture.json").write_text(
            json.dumps({"html": "%PDF-1.7 body"}), encoding="utf-8"
        )

    full = json.loads(invoke(["doctor", "--code", "binary-in-envelope", "--json"]).output)
    assert len(full) == 4

    limited = invoke(["doctor", "--code", "binary-in-envelope", "--limit", "2", "--json"])
    payload = json.loads(limited.output)
    assert len(payload["findings"]) == 2
    assert payload["truncated"] == {"binary-in-envelope": 2}

    assert invoke(["doctor", "--limit", "0"]).exit_code != 0


def test_question_list_armed_is_the_roster_the_hot_view_points_at(tmp_path, monkeypatch):
    root = make_notebook(tmp_path / "demo")
    monkeypatch.chdir(root)
    assert invoke(["question", "add", "does the effect hold at scale"]).exit_code == 0
    answered = invoke([
        "question", "answer", "Q1", "--note", "it holds to 10k",
        "--reopen-when", "a replication reports otherwise",
    ])
    assert answered.exit_code == 0, answered.output

    armed = invoke(["question", "list", "--armed"])
    assert armed.exit_code == 0, armed.output
    assert "Q1" in armed.output
    assert "when: a replication reports otherwise" in armed.output

    # the hot view names this exact command when its own list is capped
    assert "flip question list --armed" in views_footer_command()

    clash = invoke(["question", "list", "--armed", "--status", "open"])
    assert clash.exit_code != 0
    assert "--armed already selects" in clash.output


def views_footer_command() -> str:
    from flip import views

    return views._roster_overflow(
        [{"id": f"Q{n}"} for n in range(views.HOT_ROSTER_CAP + 1)], "flip question list --armed"
    )[0]
