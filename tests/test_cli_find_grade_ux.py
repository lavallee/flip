"""Regression tests for CLI ergonomics on `flip find`/`flip ask` errors and `flip grade --basis`."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from click.testing import CliRunner

from flip import cli, sources


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FLIP_HOME", str(tmp_path / "fliphome"))
    monkeypatch.setenv("FLIP_ACTOR", "human:test")


def _init_notebook(tmp_path: Path) -> Path:
    root = tmp_path / "nb"
    runner = CliRunner()
    res = runner.invoke(cli.main, ["new", "demo", "--kind", "scout", "--dest", str(root)])
    assert res.exit_code == 0, res.output
    return root


def _write_research_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verb: str, body: str) -> None:
    script = tmp_path / f"fake-{verb}"
    script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    home = tmp_path / "fliphome"
    home.mkdir(exist_ok=True)
    (home / "config.toml").write_text(
        f'[research]\n{verb} = "{script} {{query}}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("FLIP_HOME", str(home))


# --- flip find / flip ask external tool error diagnostics -------------------


def test_find_pretty_json_stderr_extracts_message_not_closing_brace(tmp_path, monkeypatch):
    root = _init_notebook(tmp_path)
    _write_research_tool(
        tmp_path,
        monkeypatch,
        "find",
        'cat >&2 <<\'EOF\'\n{\n  "error": "rate limit exceeded",\n  "detail": "retry after 30s"\n}\nEOF\nexit 2\n',
    )
    res = CliRunner().invoke(cli.main, ["--notebook", str(root), "find", "acoustics"])
    assert res.exit_code == 1
    assert "research tool for 'find' failed (exit 2)" in res.output
    assert "rate limit exceeded" in res.output
    assert "retry after 30s" in res.output
    assert "— }" not in res.output
    assert "hint:" in res.output
    assert "flip find --help" in res.output


def test_ask_nested_json_stderr_extracts_message(tmp_path, monkeypatch):
    root = _init_notebook(tmp_path)
    _write_research_tool(
        tmp_path,
        monkeypatch,
        "ask",
        'cat >&2 <<\'EOF\'\n{\n  "error": {\n    "message": "upstream search 502",\n    "code": 502\n  }\n}\nEOF\nexit 3\n',
    )
    res = CliRunner().invoke(cli.main, ["--notebook", str(root), "ask", "who owns acme"])
    assert res.exit_code == 1
    assert "research tool for 'ask' failed (exit 3)" in res.output
    assert "upstream search 502" in res.output
    assert "— }" not in res.output
    assert "flip ask --help" in res.output


def test_find_malformed_json_and_braces_skips_structural_lines(tmp_path, monkeypatch):
    root = _init_notebook(tmp_path)
    _write_research_tool(
        tmp_path,
        monkeypatch,
        "find",
        'printf "{\\n  \\"error\\": \\"bad query syntax\\"\\n}\\n" >&2\nexit 2\n',
    )
    res = CliRunner().invoke(cli.main, ["--notebook", str(root), "find", "q"])
    assert res.exit_code == 1
    assert "bad query syntax" in res.output
    assert "— }" not in res.output


def test_find_braces_only_stderr_falls_back_to_stdout_or_no_output(tmp_path, monkeypatch):
    root = _init_notebook(tmp_path)
    _write_research_tool(
        tmp_path,
        monkeypatch,
        "find",
        'printf "{\\n}\\n" >&2\nprintf "quota exceeded on stdout\\n"\nexit 2\n',
    )
    res = CliRunner().invoke(cli.main, ["--notebook", str(root), "find", "q"])
    assert res.exit_code == 1
    assert "quota exceeded on stdout" in res.output
    assert "— }" not in res.output

    _write_research_tool(
        tmp_path,
        monkeypatch,
        "find",
        'printf "}\\n" >&2\nexit 2\n',
    )
    res2 = CliRunner().invoke(cli.main, ["--notebook", str(root), "find", "q"])
    assert res2.exit_code == 1
    assert "no output" in res2.output
    assert "— }" not in res2.output
    assert "hint:" in res2.output


def test_find_empty_stderr_and_stdout_is_readable(tmp_path, monkeypatch):
    root = _init_notebook(tmp_path)
    _write_research_tool(tmp_path, monkeypatch, "find", "exit 2\n")
    res = CliRunner().invoke(cli.main, ["--notebook", str(root), "find", "q"])
    assert res.exit_code == 1
    assert "research tool for 'find' failed (exit 2)" in res.output
    assert "no output" in res.output
    assert "hint:" in res.output


def test_find_long_stderr_is_bounded(tmp_path, monkeypatch):
    root = _init_notebook(tmp_path)
    long_msg = "error: " + ("x" * 500)
    _write_research_tool(tmp_path, monkeypatch, "find", f'printf "%s\\n" "{long_msg}" >&2\nexit 2\n')
    res = CliRunner().invoke(cli.main, ["--notebook", str(root), "find", "q"])
    assert res.exit_code == 1
    first_line = res.output.splitlines()[0]
    detail = first_line.split(" — ", 1)[1]
    assert len(detail) <= 240
    assert detail.endswith("...")


# --- flip grade --basis UX ergonomics ---------------------------------------


def test_grade_help_groups_and_explains_basis_vocabulary():
    res = CliRunner().invoke(cli.main, ["grade", "--help"])
    assert res.exit_code == 0, res.output
    for basis in sources.BASES:
        assert basis in res.output
    assert "Strong" in res.output
    assert "Sampled/reported" in res.output
    assert "Secondary/spoken" in res.output
    assert "--notes" in res.output and "--note" in res.output


def test_grade_invalid_basis_reminds_to_use_notes(tmp_path):
    root = _init_notebook(tmp_path)
    payload = tmp_path / "doc.txt"
    payload.write_text("hello world\n", encoding="utf-8")
    runner = CliRunner()
    add = runner.invoke(cli.main, ["--notebook", str(root), "add-source", str(payload)])
    assert add.exit_code == 0, add.output

    res = runner.invoke(
        cli.main,
        ["--notebook", str(root), "grade", "F1", "--independence", "independent", "--basis", "audited 10-K filing"],
    )
    assert res.exit_code == 2
    assert "audited 10-K filing" in res.output
    assert "official-record" in res.output
    assert "spoken-management-remarks" in res.output
    assert "--notes" in res.output and "--note" in res.output


def test_grade_note_alias_writes_notes(tmp_path):
    root = _init_notebook(tmp_path)
    payload = tmp_path / "doc.txt"
    payload.write_text("hello world\n", encoding="utf-8")
    runner = CliRunner()
    assert runner.invoke(cli.main, ["--notebook", str(root), "add-source", str(payload)]).exit_code == 0

    res = runner.invoke(
        cli.main,
        [
            "--notebook", str(root), "grade", "F1",
            "--independence", "independent",
            "--basis", "official-record",
            "--note", "Audited FY2025 10-K filing",
        ],
    )
    assert res.exit_code == 0, res.output
    rows = sources.list_sources(root)
    assert rows[0]["notes"] == "Audited FY2025 10-K filing"


def test_grade_source_invalid_basis_mentions_notes(tmp_path):
    root = _init_notebook(tmp_path)
    with pytest.raises(SystemExit) as ei:
        sources.grade_source(root, "F1", independence="independent", basis="free text")
    msg = str(ei.value)
    assert "invalid basis" in msg
    assert "--notes/--note" in msg
