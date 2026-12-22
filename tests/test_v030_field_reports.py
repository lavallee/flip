"""Regressions from a week of real notebook sessions (see CHANGELOG 0.30.0)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from flip import cli, doctor, extensions, ledgers, scaffold, sessions, snapshot
from flip.manifest import load_manifest

KIND = """\
id = "family"
version = "0.1"
summary = "A line of descent"
aka = ["family tree"]

[defaults]
visibility = "private"

[[contract.require]]
id = "people"
what = "People records"
entity = "files"
path = "records/people/*.toml"
min = 1
assembled_by = "the tree"
"""


@pytest.fixture
def notebook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("FLIP_ACTOR", "agent:test")
    root = scaffold.create_notebook(tmp_path / "nb", "nb", "scout")
    monkeypatch.chdir(root)
    return root


def test_session_end_accepts_a_notebook_relative_path(notebook: Path):
    path = sessions.start_session(notebook, "sweep")
    rel = path.relative_to(notebook).as_posix()
    done = CliRunner().invoke(cli.main, ["session", "end", rel, "--summary", "done"])
    assert done.exit_code == 0, done.output
    rows = [json.loads(x) for x in (notebook / "log/events.jsonl").read_text("utf8").splitlines()]
    assert [r["path"] for r in rows if r["op"] == "session.end"] == [rel]


def test_session_end_refuses_a_page_outside_the_notebook(notebook: Path, tmp_path: Path):
    other = tmp_path / "2026-12-20T1200-other.md"
    other.write_text("---\ntype: Work Session\n---\n", encoding="utf8")
    before = other.read_bytes()
    with pytest.raises(SystemExit, match="outside this notebook"):
        sessions.end_session(notebook, other, "done")
    assert other.read_bytes() == before


def test_session_list_names_the_slug_end_takes(notebook: Path):
    sessions.start_session(notebook, "one")
    sessions.start_session(notebook, "two")
    sessions.end_session(notebook, "one", "done")
    run = CliRunner().invoke(cli.main, ["session", "list", "--open", "--json"])
    assert [r["slug"] for r in json.loads(run.output)] == ["two"]
    assert "one  ended" in CliRunner().invoke(cli.main, ["session", "list"]).output


@pytest.mark.parametrize("typed,meant", [("init", "flip new"), ("status", "flip show"),
                                         ("check", "flip doctor"), ("profile", "flip kind list")])
def test_reached_for_verbs_name_the_real_command(typed: str, meant: str):
    run = CliRunner().invoke(cli.main, [typed])
    assert run.exit_code == 2 and f"did you mean `{meant}" in run.output


def test_pass_records_what_it_concerns_and_its_control(notebook: Path):
    row = ledgers.add_passed(notebook, "baptism 1845-1855", "no entry",
                             absent_from="named_surfaces", surfaces=["parish index"],
                             about=["pierre-b"], control="same index, 'Jean B' found")
    kept = snapshot.snapshot(notebook)["passed"][0]
    for key in ("about", "control", "absent_from", "surfaces"):
        assert kept[key] == row[key]


def test_pass_refuses_an_unknown_flip_id(notebook: Path):
    with pytest.raises(SystemExit, match="C9: no such entity"):
        ledgers.add_passed(notebook, "x", "y", about=["C9"])
    assert not (notebook / ledgers.PASSED).exists()


def test_scoped_absence_without_a_control_is_noted(notebook: Path):
    args = ["pass", "x", "--reason", "y", "--absent-from", "named_surfaces", "--surface", "s"]
    assert "no --control recorded" in CliRunner().invoke(cli.main, args).output
    assert "no --control" not in CliRunner().invoke(cli.main, [*args, "--control", "ok"]).output


def test_new_notebook_starts_at_its_kinds_default_visibility(tmp_path: Path):
    kinds_dir = Path(os.environ["FLIP_HOME"]) / "kinds"
    kinds_dir.mkdir(parents=True)
    (kinds_dir / "family.toml").write_text(KIND, encoding="utf8")
    root = scaffold.create_notebook(tmp_path / "a", "a", "family")
    assert load_manifest(root).visibility == "private"
    shown = scaffold.create_notebook(tmp_path / "b", "b", "family", visibility="internal")
    assert load_manifest(shown).visibility == "internal"

    def missing() -> list[str]:
        return [f.path for f in doctor.run_doctor(root) if f.code == "missing-required"]
    assert "records/people/*.toml" in missing()
    (root / "records/people").mkdir(parents=True)
    (root / "records/people/a.toml").write_text('id = "a"\n', encoding="utf8")
    assert "records/people/*.toml" not in missing()


def _bundle(tmp_path: Path, command: str) -> extensions.Plugin:
    root = tmp_path / "bundle"
    root.mkdir()
    (root / "run.py").write_text("print()\n", encoding="utf8")
    handler = extensions.Handler(plugin_id="t/x", id="h", hook="check.provide@1",
                                 command=command.split(), protocol="flip-filter/1")
    return extensions.Plugin(id="t/x", version="1", summary="", root=root, handlers=[handler])


def test_tool_litter_does_not_drift_a_bundle_but_code_does(tmp_path: Path):
    plugin = _bundle(tmp_path, "python3 run.py")
    before = extensions._bundle_hash(plugin)
    for rel in (".venv/lib/a.py", ".pytest_cache/x", "thing.egg-info/PKG-INFO"):
        (plugin.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (plugin.root / rel).write_text("x", encoding="utf8")
    assert extensions._bundle_hash(plugin) == before
    (plugin.root / "dist").mkdir()
    (plugin.root / "dist/handler.js").write_text("x", encoding="utf8")
    assert extensions._bundle_hash(plugin) != before


def test_a_handler_run_from_the_venv_keeps_it_in_the_lock(tmp_path: Path):
    plugin = _bundle(tmp_path, ".venv/bin/python run.py")
    before = extensions._bundle_hash(plugin)
    (plugin.root / ".venv/bin").mkdir(parents=True)
    (plugin.root / ".venv/bin/python").write_text("x", encoding="utf8")
    assert extensions._bundle_hash(plugin) != before


def test_a_malformed_kind_file_reports_its_own_error(tmp_path: Path):
    kinds_dir = Path(os.environ["FLIP_HOME"]) / "kinds"
    kinds_dir.mkdir(parents=True)
    (kinds_dir / "family.toml").write_text(KIND.replace('assembled_by = "the tree"\n', ""), "utf8")
    with pytest.raises(SystemExit, match="no assembled_by"):
        scaffold.create_notebook(tmp_path / "a", "a", "family")
