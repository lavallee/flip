"""Regression tests for session materiality ledgers and migrate/doctor events."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from flip import events, pages, util
from flip.cli import main

ACTOR = "agent:test"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FLIP_HOME", str(tmp_path / "fliphome"))
    monkeypatch.setenv("FLIP_ACTOR", ACTOR)


def _invoke(args: list[str], *, ok: bool = True):
    result = CliRunner().invoke(main, args)
    if ok:
        assert result.exit_code == 0, result.output
    return result


def _event_rows(root: Path) -> list[dict]:
    path = root / "log" / "events.jsonl"
    if not path.exists():
        return []
    return util.read_jsonl(path)


@pytest.fixture
def notebook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "demo"
    _invoke(["new", "demo", "--kind", "ledger", "--dest", str(root)])
    monkeypatch.chdir(root)
    return root


# --- session materiality floor: v0.24 ledgers ---------------------------------


def test_session_receipt_counts_leads_ledger(notebook: Path) -> None:
    _invoke(["session", "start", "lead-sweep"])
    _invoke(["lead", "add", "https://example.test/report", "--title", "Annual Report"])
    _invoke(["lead", "dismiss", "https://example.test/report", "--reason", "duplicate"])
    _invoke(["session", "end", "lead-sweep", "--summary", "Triaged one lead."])

    session_files = sorted((notebook / "sessions").glob("*-lead-sweep.md"))
    assert len(session_files) == 1
    receipt = pages.read_page(session_files[0]).fm["receipt"]

    assert receipt["protocol"] == "flip-session-receipt/1"
    assert receipt["events"]["count"] == 2
    assert receipt["events"]["by_ledger"]["log/leads.jsonl"] == 2
    assert "observed 2 append-only event(s)" in receipt["materiality_floor"]


def test_session_receipt_counts_directives_ledger(notebook: Path) -> None:
    _invoke(["session", "start", "directive-pass"])
    _invoke(["directive", "add", "Primary sources only."])
    _invoke(["session", "end", "directive-pass", "--summary", "Added standing directive."])

    session_files = sorted((notebook / "sessions").glob("*-directive-pass.md"))
    assert len(session_files) == 1
    receipt = pages.read_page(session_files[0]).fm["receipt"]

    assert receipt["protocol"] == "flip-session-receipt/1"
    assert receipt["events"]["count"] == 1
    assert receipt["events"]["by_ledger"]["log/directives.jsonl"] == 1
    assert "observed 1 append-only event(s)" in receipt["materiality_floor"]


# --- doctor --fix events ------------------------------------------------------


def test_doctor_fix_silent_on_clean_noop(notebook: Path) -> None:
    _invoke(["doctor", "--fix"], ok=False)
    assert _event_rows(notebook) == []


def test_doctor_fix_emits_event_on_real_repair_and_silent_on_rerun(notebook: Path) -> None:
    src_dir = notebook / "sources" / "raw" / "S1"
    src_dir.mkdir(parents=True)
    envelope = src_dir / "capture.json"
    envelope.write_text(
        json.dumps({"content": "%PDF-1.4\n" + ("0" * 512) + "\n%%EOF\n"}),
        encoding="utf-8",
    )
    pages.write_page(
        notebook / "references" / "s1.md",
        {
            "type": "Source",
            "id": "S1",
            "aliases": ["S1"],
            "title": "Stuffed PDF",
            "local": "sources/raw/S1/capture.json",
            "status": "captured",
        },
        "# Stuffed PDF\n",
    )

    _invoke(["doctor", "--fix"], ok=False)
    fix_events = [r for r in _event_rows(notebook) if r["op"] == "notebook.fix"]
    assert len(fix_events) == 1
    ev = fix_events[0]
    assert ev["actor"] == ACTOR
    assert ev["rescued"] == 1
    assert ev["repointed"] == 1
    assert ev["changes"] == 2
    assert ev["sources"] == ["S1"]
    assert "1 rescued" in ev["summary"]
    assert "1 repointed" in ev["summary"]

    # Re-running on the now-clean notebook must emit zero additional events.
    _invoke(["doctor", "--fix"], ok=False)
    assert [r for r in _event_rows(notebook) if r["op"] == "notebook.fix"] == fix_events


def test_doctor_fix_silent_when_only_unrecoverable_payload_declined(notebook: Path) -> None:
    src_dir = notebook / "sources" / "raw" / "S1"
    src_dir.mkdir(parents=True)
    (src_dir / "lossy.json").write_text(
        json.dumps({"content": "%PDF-1.4\n\ufffdcorrupted-bytes"}),
        encoding="utf-8",
    )

    _invoke(["doctor", "--fix"], ok=False)
    assert _event_rows(notebook) == []


def test_workspace_doctor_fix_emits_event_only_when_mutating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.chdir(ws)
    _invoke(["ws", "init"])

    nb = ws / "alpha"
    _invoke(["new", "alpha", "--kind", "ledger", "--dest", str(nb)])
    # Remove uid from alpha's manifest so workspace doctor --fix has a real mutation.
    index_page = pages.read_page(nb / "index.md")
    index_page.fm.pop("uid", None)
    pages.write_page(nb / "index.md", index_page.fm, index_page.body)

    _invoke(["doctor", "--workspace", "--fix"], ok=False)
    fix_events = [r for r in _event_rows(nb) if r["op"] == "notebook.fix"]
    assert len(fix_events) == 1
    assert fix_events[0]["uid_added"] == 1
    assert fix_events[0]["changes"] >= 1

    # Second run is a clean no-op and emits nothing.
    _invoke(["doctor", "--workspace", "--fix"], ok=False)
    assert [r for r in _event_rows(nb) if r["op"] == "notebook.fix"] == fix_events


# --- migrate events -----------------------------------------------------------


def _make_legacy_page_notebook(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.md").write_text(
        "---\n"
        'okf_version: "0.2"\n'
        'flip: "0.4"\n'
        "slug: legacy\n"
        "kind: ledger\n"
        "status: active\n"
        "created: 2026-01-01\n"
        "updated: 2026-01-01\n"
        "visibility: internal\n"
        "renders_public: false\n"
        "source_trail_public: false\n"
        "citation_rule: public-terminus\n"
        "---\n"
        "# legacy\n",
        encoding="utf-8",
    )
    return root


def test_migrate_dry_run_emits_zero_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_legacy_page_notebook(tmp_path / "legacy-dry")
    monkeypatch.chdir(root)

    _invoke(["migrate", "--dry-run"])
    assert not (root / "log" / "events.jsonl").exists()


def test_migrate_emits_event_on_mutation_and_silent_on_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_legacy_page_notebook(tmp_path / "legacy-run")
    monkeypatch.chdir(root)

    _invoke(["migrate"])
    mig_events = [r for r in _event_rows(root) if r["op"] == "notebook.migrate"]
    assert len(mig_events) == 1
    ev = mig_events[0]
    assert ev["actor"] == ACTOR
    assert ev["changes"] >= 1
    assert "profile" in ev and ev["profile"]
    assert "summary" in ev and ev["summary"]

    # Already-current notebook refuses migration and emits zero additional events.
    refused = _invoke(["migrate"], ok=False)
    assert refused.exit_code != 0
    assert [r for r in _event_rows(root) if r["op"] == "notebook.migrate"] == mig_events


def test_migrate_v03_emits_notebook_migrate_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "v03-nb"
    root.mkdir()
    (root / "notebook.toml").write_text(
        'slug = "v03-nb"\nkind = "ledger"\nstatus = "active"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(root)

    _invoke(["migrate"])
    mig_events = [r for r in _event_rows(root) if r["op"] == "notebook.migrate"]
    assert len(mig_events) == 1
    assert "profile 0.3 ->" in mig_events[0]["summary"]


def test_command_ops_classification_includes_doctor_and_migrate() -> None:
    assert events.COMMAND_OPS["doctor"] == ("notebook.fix",)
    assert events.COMMAND_OPS["migrate"] == ("notebook.migrate",)
    assert "doctor" not in events.EXEMPT
    assert "migrate" not in events.EXEMPT
