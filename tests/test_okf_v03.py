"""Regressions at the OKF version, edit, and render boundaries."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from click.testing import CliRunner

from flip import okf_spec, pages
from flip.cli import main


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FLIP_HOME", str(tmp_path / ".home"))
    monkeypatch.setenv("FLIP_ACTOR", "agent:test")
    runner = CliRunner()

    def invoke(*args):
        result = runner.invoke(main, list(args))
        assert result.exit_code == 0, (args, result.output, result.exception)
        return result.output

    return invoke


def test_migrate_preserves_legacy_targets_and_foreign_fields(tmp_path, run, monkeypatch):
    assert "OKF v0.3" in run("new", "sample")
    root = tmp_path / "sample"
    monkeypatch.chdir(root)
    index = pages.read_page(root / "index.md")
    index.fm.update(okf_version="0.2", license="CC-BY-4.0", description="Q3 research")
    pages.write_page(index.path, index.fm, index.body)

    assets = root / "assets"
    assets.mkdir()
    (assets / "data set.csv").touch()
    direct = root / "analysis" / "relative.md"
    pages.write_page(direct, {"type": "Note"}, "Existing local target.")
    (root / "relative.md").touch()

    path = root / "analysis" / "table.md"
    fm = {
        "type": "Attested Computation",
        "computation": "assets/data%20set.csv?revision=2#entry",
        "sources": {"resource": "assets/data%20set.csv", "x-other": {"receipt": 5}},
        "executor": {"resource": "../../outside.py"},
        "attester": {"resource": "https://example.com/verify"},
        "resource": "relative.md",
        "status": "deprecated",
        "superseded_by": "missing.md",
    }
    pages.write_page(path, fm, "See [data](../assets/data%20set.csv).")
    legacy_claim = root / "claims" / "prior.md"
    pages.write_page(legacy_claim, {
        "type": "Claim", "id": "C7", "status": "superseded", "superseded_by": "C8",
    }, "Historical claim.")

    run("log", "About to migrate")
    assert pages.read_page(index.path).fm["okf_version"] == "0.2"
    status = run("show")
    assert "OKF v0.2" in status
    assert "Optional OKF v0.3 upgrade · flip migrate --dry-run" in status
    assert json.loads(run("show", "--json"))["okf_version"] == "0.2"

    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    preview = run("migrate", "--dry-run")
    assert "read-only" in preview and "OKF v0.2 → v0.3" in preview
    assert "2 existing pages need path or successor-field updates" in preview
    assert "analysis/table.md" in preview and "claims/prior.md" in preview
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before

    assert "OKF v0.2 → v0.3" in run("migrate")
    status = run("show")
    assert "OKF v0.3" in status and "dry-run" not in status
    assert json.loads(run("show", "--json"))["okf_version"] == "0.3"
    assert "Nothing to migrate." in run("migrate", "--dry-run")

    expected = {
        **fm,
        "computation": "/assets/data%20set.csv?revision=2#entry",
        "sources": {"resource": "/assets/data%20set.csv", "x-other": {"receipt": 5}},
    }
    assert pages.read_page(path).fm == expected
    assert pages.read_page(path).body == "See [data](../assets/data%20set.csv).\n"
    assert pages.read_page(legacy_claim).fm == {
        "type": "Claim", "id": "C7", "status": "superseded", "x-flip-superseded-by": "C8",
    }
    updated_index = pages.read_page(index.path).fm
    assert {k: updated_index[k] for k in ("okf_version", "license", "description", "uid")} == {
        "okf_version": "0.3", "license": "CC-BY-4.0", "description": "Q3 research",
        "uid": index.fm["uid"],
    }
    result = CliRunner().invoke(main, ["migrate"])
    assert result.exit_code != 0 and "nothing to migrate" in result.output


def test_rename_updates_okf_paths_without_rewriting_external_or_unknown_fields(
    tmp_path, run, monkeypatch,
):
    run("new", "sample")
    root = tmp_path / "sample"
    monkeypatch.chdir(root)
    input_file = tmp_path / "source.txt"
    input_file.write_text("Source", encoding="utf-8")
    run("add-source", str(input_file))
    path = root / "analysis" / "retired.md"
    fm = {
        "type": "Generic",
        "status": "deprecated",
        "superseded_by": "../references/sourc%65.md?rev=1#point",
        "sources": [{"resource": "/references/source.md", "x-author-tool": "other"}],
        "executor": {"resource": "https://example.org/references/source.md"},
        "x-foreign": "/references/source.md",
    }
    pages.write_page(path, fm, "See [source].\n\n[source]: </references/sourc%65.md#part>\n")
    run("rename", "F1", "updated")
    page = pages.read_page(path)
    assert page.fm == {
        **fm,
        "superseded_by": "../references/updated.md?rev=1#point",
        "sources": [{"resource": "/references/updated.md", "x-author-tool": "other"}],
    }
    assert "[source]: </references/updated.md#part>" in page.body


def test_current_trust_is_visible_and_rechecks_meaningful_claim_edits(tmp_path, run, monkeypatch):
    run("new", "sample")
    root = tmp_path / "sample"
    monkeypatch.chdir(root)
    for name in ("first", "second"):
        path = tmp_path / f"{name}.txt"
        path.write_text(name, encoding="utf-8")
        run("add-source", str(path))
    run("claim", "add", "Example claim", "--source", "F1")
    path = root / "claims" / "example-claim.md"
    page = pages.read_page(path)
    page.fm["generated"]["x-model"] = "example"
    page.fm["sources"][0]["x-method"] = {"name": "direct"}
    page.fm["sources"].append({"resource": "entire population", "x-coverage": "all"})
    page.fm["stale_after"] = "2026-01-10T12:00:00"  # missing offset
    pages.write_page(path, page.fm, page.body)

    def render_claim(version):
        out = run("export", "json", "--out", "-", "--include-private",
                  "--render-version", version)
        return json.loads(out)["claims"][0]

    run("--actor", "human:test", "claim", "verify", "C1", "--method", "adversarial")
    assert render_claim("2")["okf"] == {"trust_tier": "human-reviewed", "staleness": "malformed"}
    assert "okf" not in render_claim("1")

    run("rename", "F1", "first-renamed")
    assert render_claim("2")["okf"]["trust_tier"] == "human-reviewed"
    run("claim", "source", "add", "C1", "F2")
    projected = render_claim("2")
    assert projected["okf"]["trust_tier"] == "unverified"
    assert projected["verifications"][0]["by"] == "human:test"
    updated = pages.read_page(path).fm
    assert updated["generated"]["x-model"] == "example"
    assert updated["sources"][0]["x-method"] == {"name": "direct"}
    assert {"resource": "entire population", "x-coverage": "all"} in updated["sources"]


def test_yaml_core_and_native_instants_round_trip():
    fm, body = pages.parse(
        "---\ntype: NewType\n"
        "generated: {by: 'agent:test', at: 2026-10-03T13:00:00.000001+01:00}\n"
        "verified: {by: 'human:test', at: 2026-10-03T12:00:00Z}\n"
        "stale_after: 2026-10-04\n"
        "x-values: [on, no, 012, 0o12, 12:34, 1e2, '1e2']\n"
        "---\n\nBody"
    )
    assert fm["x-values"] == ["on", "no", 12, 10, "12:34", 100.0, "1e2"]
    assert fm["generated"]["at"] == "2026-10-03T12:00:00.000001Z"
    assert okf_spec.trust_tier(fm) == "unverified"
    fm["verified"] = [fm["verified"], {"by": "team:x", "at": "2026-10-03T20:00:00+08:00"},
                      {"by": "process:x", "at": "2026-10-04"}]
    assert okf_spec.trust_tier(fm) == "machine-confirmed"
    fm["verified"] = {"by": "human:test", "at": "2026-10-03T20:00:00.000001+08:00"}
    assert okf_spec.trust_tier(fm) == "human-reviewed"
    assert okf_spec.staleness(fm, datetime(2026, 10, 4, tzinfo=timezone.utc)) == "stale"
    assert pages.parse(pages.dump_frontmatter(fm) + "\n" + body) == (fm, body)


def test_legacy_fallback_never_resolves_for_current_bundles_or_outside_links(tmp_path):
    root = tmp_path / "bundle"
    root.mkdir()
    (root / "asset.md").touch()
    doc = Path("analysis/doc.md")
    assert okf_spec.resolve_path(root, doc, "asset.md") == root / "analysis/asset.md"
    assert okf_spec.resolve_path(root, doc, "asset.md", legacy_field=True) == root / "asset.md"
    assert okf_spec.resolve_path(root, doc, "../../outside.md") is None
    assert okf_spec.resolve_path(root, doc, "HTTPS://example.org/asset.md") is None


def test_legacy_notebook_can_be_shared_and_exported_before_migration(tmp_path, run, monkeypatch):
    run("new", "sample")
    root = tmp_path / "sample"
    monkeypatch.chdir(root)
    index = root / "index.md"
    text = index.read_text(encoding="utf-8")
    index.write_text(
        text.replace("0.3", "0.2", 1).replace("visibility: internal", "visibility: public")
        .replace("source_trail_public: false", "source_trail_public: off"),
        encoding="utf-8",
    )
    source = tmp_path / "source.txt"
    source.write_text("Captured detail.", encoding="utf-8")
    run("add-source", str(source))
    run("claim", "add", "First claim", "--source", "F1")
    run("claim", "add", "Second claim", "--source", "F1")
    claim = root / "claims" / "first-claim.md"
    claim.write_text(
        claim.read_text(encoding="utf-8").replace("load_bearing: false", "load_bearing: no"),
        encoding="utf-8",
    )
    run("claim", "supersede", "C1", "--by", "C2", "--because", "The second claim narrows the scope.")
    before = pages.read_page(claim).fm
    assert before["superseded_by"] == "C2"
    assert before["load_bearing"] is False

    bundle = tmp_path / "public"
    run("export", "okf", str(bundle))
    assert pages.read_page(bundle / "index.md").fm["okf_version"] == "0.2"
    assert not (bundle / "sources").exists()

    nested = root / "analysis" / "child"
    pages.write_page(nested / "index.md", {"okf_version": "0.2"}, "# Child")
    pages.write_page(nested / "claim.md", {
        "type": "Claim", "status": "superseded", "superseded_by": "C2",
    }, "A separate notebook.")
    nested_page = (nested / "claim.md").read_bytes()

    run("migrate")
    after = pages.read_page(claim).fm
    assert "superseded_by" not in after
    assert after["x-flip-superseded-by"] == "C2"
    assert after["load_bearing"] is False
    assert (nested / "claim.md").read_bytes() == nested_page


def test_dry_run_describes_ledger_conversion_without_creating_files(tmp_path, run):
    legacy = tmp_path / "notebook.toml"
    legacy.write_text('slug = "legacy"\n', encoding="utf-8")
    mode = run("migrate", "--dry-run")
    assert "Convert notebook.toml and the legacy entity ledgers" in mode
    assert "OKF v0.3" in mode
    assert set(tmp_path.iterdir()) == {legacy}
