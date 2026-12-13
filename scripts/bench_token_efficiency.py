#!/usr/bin/env python3
"""Benchmark cold-pickup payload sizes for Flip bounded views vs. full raw notebook dumps.

Measures UTF-8 byte counts and deterministic estimated tokens (char/4 heuristic)
completely offline, without touching any real user directory or network.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator

from click.testing import CliRunner

from flip import claims, ledgers, scaffold, sessions, sources
from flip.cli import main as flip_cli

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO_NOTEBOOK = REPO_ROOT / "examples" / "public-notebook-demo" / "notebook"

# Files under .flip/ are internal tool cache/counters, not notebook content.
EXCLUDED_TOP_DIRS = {".flip"}

# Bounded pickup views compared against the full raw notebook dump.
PICKUP_VIEWS: list[tuple[str, list[str]]] = [
    ("flip next", ["next"]),
    ("flip show", ["show"]),
    ("flip show --claims", ["show", "--claims"]),
    ("flip snapshot", ["snapshot"]),
]


@dataclass(frozen=True)
class ViewMeasurement:
    name: str
    command: str
    utf8_bytes: int
    chars: int
    est_tokens_char4: int
    byte_reduction_pct: float
    token_reduction_pct: float


@dataclass(frozen=True)
class SuiteResult:
    suite: str
    description: str
    notebook_path: str
    raw_file_count: int
    raw_utf8_bytes: int
    raw_chars: int
    raw_est_tokens_char4: int
    raw_breakdown_bytes: dict[str, int]
    views: list[ViewMeasurement]


def estimate_tokens_char4(text: str) -> int:
    """Deterministic ~4 chars/token heuristic (ceil(len(text) / 4))."""
    if not text:
        return 0
    return math.ceil(len(text) / 4)


def measure_raw_notebook(root: Path) -> tuple[int, int, int, int, dict[str, int]]:
    """Measure all readable text content in a notebook directory.

    Includes all markdown pages, JSONL logs, references, claims, questions,
    decisions, sessions, drafts, raw text sources, and derived text files.
    Excludes internal `.flip/` cache/counter files.
    """
    file_count = 0
    total_bytes = 0
    total_chars = 0
    breakdown: dict[str, int] = {}

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        top = rel.parts[0]
        if top in EXCLUDED_TOP_DIRS:
            continue
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            # Skip non-UTF-8 binary attachments rather than guessing token counts.
            continue
        file_count += 1
        n_bytes = len(raw)
        total_bytes += n_bytes
        total_chars += len(text)
        bucket = top if len(rel.parts) > 1 else "(root)"
        breakdown[bucket] = breakdown.get(bucket, 0) + n_bytes

    return (
        file_count,
        total_bytes,
        total_chars,
        estimate_tokens_char4("x" * total_chars),
        dict(sorted(breakdown.items())),
    )


def run_flip_view(root: Path, args: list[str], flip_home: Path) -> str:
    """Invoke a read-only Flip CLI command in-process against `root`."""
    runner = CliRunner()
    env = {
        "FLIP_HOME": str(flip_home),
        "FLIP_ACTOR": "agent:bench",
        "NO_COLOR": "1",
    }
    result = runner.invoke(
        flip_cli,
        ["--notebook", str(root), *args],
        env=env,
        catch_exceptions=False,
    )
    if result.exit_code != 0:
        raise RuntimeError(
            f"flip {' '.join(args)} failed (exit {result.exit_code}): {result.output}"
        )
    return result.output


def benchmark_notebook(
    *,
    suite: str,
    description: str,
    root: Path,
    display_path: str,
    flip_home: Path,
) -> SuiteResult:
    file_count, raw_bytes, raw_chars, raw_tokens, breakdown = measure_raw_notebook(root)
    if raw_bytes == 0:
        raise RuntimeError(f"Notebook at {root} has no measurable UTF-8 files")

    views: list[ViewMeasurement] = []
    for name, cli_args in PICKUP_VIEWS:
        output = run_flip_view(root, cli_args, flip_home)
        v_bytes = len(output.encode("utf-8"))
        v_chars = len(output)
        v_tokens = estimate_tokens_char4(output)
        byte_red = round((1.0 - (v_bytes / raw_bytes)) * 100.0, 1)
        token_red = round((1.0 - (v_tokens / raw_tokens)) * 100.0, 1)
        views.append(
            ViewMeasurement(
                name=name,
                command=f"flip {' '.join(cli_args)}",
                utf8_bytes=v_bytes,
                chars=v_chars,
                est_tokens_char4=v_tokens,
                byte_reduction_pct=byte_red,
                token_reduction_pct=token_red,
            )
        )

    return SuiteResult(
        suite=suite,
        description=description,
        notebook_path=display_path,
        raw_file_count=file_count,
        raw_utf8_bytes=raw_bytes,
        raw_chars=raw_chars,
        raw_est_tokens_char4=raw_tokens,
        raw_breakdown_bytes=breakdown,
        views=views,
    )


@contextmanager
def _isolated_env(flip_home: Path) -> Iterator[None]:
    """Pin FLIP_HOME and FLIP_ACTOR temporarily while building a synthetic notebook."""
    keys = ("FLIP_HOME", "FLIP_ACTOR")
    previous = {k: os.environ.get(k) for k in keys}
    os.environ["FLIP_HOME"] = str(flip_home)
    os.environ["FLIP_ACTOR"] = "agent:bench"
    try:
        yield
    finally:
        for k, val in previous.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val


def build_synthetic_notebook(
    base: Path,
    flip_home: Path,
    *,
    num_sources: int = 40,
    num_claims: int = 60,
    num_sessions: int = 6,
) -> Path:
    """Build a deterministic multi-session synthetic notebook in `base`."""
    staging = base / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    nb_dest = base / "synthetic-transit-audit"

    with _isolated_env(flip_home):
        root = scaffold.create_notebook(
            nb_dest,
            slug="synthetic-transit-audit",
            kind="pursuit",
            title="Multi-corridor regional transit reliability and capital audit (2022-2025)",
        )

        # Write realistic prose working memory in notebook.md.
        notebook_md = root / "notebook.md"
        working_notes = [
            "# Working Memory",
            "",
            "## Scope",
            (
                f"Auditing {num_sources} regional transit agency performance filings, corridor "
                "telemetry tables, and rider complaint logs across 2022-2025 to determine "
                "whether signal-priority investments improved headway adherence."
            ),
            "",
            "## Session Handoff Notes",
        ]
        for s_idx in range(1, num_sessions + 1):
            working_notes.append(
                f"- Session {s_idx}: Reviewed corridor batch {s_idx}, reconciled "
                f"timepoint definitions, and logged source grades and verification notes."
            )
        notebook_md.write_text("\n".join(working_notes) + "\n", encoding="utf-8")

        # 1. Capture and grade sources (CSV & text reports) + derived extracts for half.
        source_ids: list[str] = []
        derived_dir = root / "derived"
        derived_dir.mkdir(exist_ok=True)
        derived_count = num_sources // 2
        for i in range(1, num_sources + 1):
            corridor = f"corridor-{(i - 1) % 8 + 1:02d}"
            year = 2022 + (i % 4)
            if i % 2 == 1:
                src_file = staging / f"agency_{corridor}_{year}_{i:02d}.csv"
                rows = ["month,corridor,scheduled_trips,on_time_pct,headway_var_sec,dwell_sec"]
                for m in range(1, 13):
                    otp = 72.0 + ((i + m) % 15) * 0.8
                    hvar = 95 - ((i + m) % 20)
                    dwell = 24 + (m % 7)
                    rows.append(
                        f"{year}-{m:02d},{corridor},{1200 + m * 25},{otp:.1f},{hvar},{dwell}"
                    )
                src_file.write_text("\n".join(rows) + "\n", encoding="utf-8")
                indep = "independent"
                basis = "official-record"
                method = "Automated Vehicle Location (AVL) full-trip timepoint export"
            else:
                src_file = staging / f"corridor_memo_{corridor}_{year}_{i:02d}.txt"
                paragraphs = [
                    f"Regional Transit Authority Operations Memo #{i:02d} ({corridor}, {year})",
                    "=" * 68,
                    (
                        f"Summary: Corridor {corridor} operated under revised transit signal "
                        f"priority (TSP) timing plans during {year}. Field supervisors audited "
                        f"peak-hour boarding intervals, curb-lane obstructions, and wheelchair "
                        f"ramp deployment dwell times across 14 major arterial intersections."
                    ),
                    (
                        f"Findings: Peak headway variance declined across express trips while "
                        f"local stopping patterns experienced intermittent construction detours "
                        f"near transfer hubs. Dispatch logs record {140 + i * 3} holding actions "
                        f"and {18 + (i % 9)} signal controller faults during the reporting period."
                    ),
                    (
                        f"Caveats: Q3 {year} figures exclude two weeks of detoured service "
                        f"during utility trenching. Rider satisfaction survey responses "
                        f"(n={420 + i * 15}) reflect self-selected mobile-app respondents and "
                        f"should be triangulated against AVL logs before drawing causal conclusions."
                    ),
                ]
                src_file.write_text("\n\n".join(paragraphs) + "\n", encoding="utf-8")
                indep = "self-reported" if i % 4 == 0 else "independent"
                basis = "survey"
                method = "Operations field audit memo with rider survey appendix"

            page = sources.add_source(
                root,
                str(src_file),
                note=f"Corridor {corridor} {year} operations record #{i:02d}",
            )
            sid = str(page.fm["id"])
            source_ids.append(sid)
            sources.grade_source(
                root,
                sid,
                independence=indep,
                basis=basis,
                n=str(1200 + i * 30),
                method=method,
                vintage=f"{year}-12",
                base_defined=True,
                notes=f"Graded during synthetic benchmark batch {(i - 1) // 8 + 1}.",
            )

            # Populate derived text extracts for half of the sources to mirror real notebooks.
            if i <= derived_count:
                extract_text = (
                    f"# Extracted text for {sid} ({corridor}, {year})\n\n"
                    f"Normalized summary table and key operational metrics extracted from "
                    f"{src_file.name}. Total scheduled trips analyzed: {14400 + i * 120}. "
                    f"Mean on-time performance: {74.0 + (i % 10) * 0.9:.1f}%. "
                    f"Documented exceptions include seasonal weather advisories and "
                    f"arterial resurfacing along segment B.\n"
                )
                (derived_dir / f"{sid}.txt").write_text(extract_text, encoding="utf-8")

        # 2. Add 8 questions (5 answered with 2 reopen triggers, 3 open).
        question_specs = [
            ("Did system-wide on-time performance improve after signal-priority rollout?", True),
            ("Did express corridors outperform local corridors on peak headway variance?", True),
            ("Were Q3 construction detours consistently excluded from agency OTP baselines?", True),
            ("Did wheelchair ramp dwell times increase disproportionately on articulated buses?", True),
            ("Do rider survey complaints correlate with AVL bunching rates by corridor?", True),
            ("What share of signal controller faults remained unresolved past 48 hours?", False),
            ("How did late-night frequency changes affect off-peak transfer wait times?", False),
            ("Did fare-collection upgrades reduce average boarding dwell at downtown stops?", False),
        ]
        for idx, (q_text, should_answer) in enumerate(question_specs, 1):
            src_a = source_ids[((idx - 1) * 4) % num_sources]
            src_b = source_ids[((idx - 1) * 4 + 1) % num_sources]
            q_page = ledgers.add_question(
                root,
                q_text,
                resolves_via=[src_a, src_b] if src_a != src_b else [src_a],
            )
            qid = str(q_page.fm["id"])
            ledgers.note_question(
                root,
                qid,
                text=f"Cross-checked corridor logs for {qid} across initial AVL and memo batch.",
                sources=[src_a],
            )
            if should_answer:
                reopen = (
                    [f"Agency restates {2023 + (idx % 3)} timepoint methodology"]
                    if idx <= 2
                    else None
                )
                ledgers.answer_question(
                    root,
                    qid,
                    note=(
                        f"Resolved {qid} using corroborated AVL exports and corridor memos; "
                        f"residual edge cases logged in claims."
                    ),
                    reopen_when=reopen,
                )

        # 3. Add 4 decisions.
        for d_idx in range(1, 5):
            ledgers.add_decision(
                root,
                question=f"How should corridor batch {d_idx} treat detoured trips in OTP denominators?",
                decision=f"Exclude planned multi-week utility detours and report sensitivity band #{d_idx}.",
                why=(
                    "Including planned detours conflates capital utility work with transit "
                    "signal priority performance; reporting both keeps the baseline auditable."
                ),
                alternatives_rejected=[
                    "Include all detoured trips without annotation",
                    "Drop entire quarter whenever any detour occurred",
                ],
            )

        # 4. Add claims across the sources (60% verified, 30% asserted, 10% needs-2nd).
        verified_cutoff = int(num_claims * 0.6)
        needs_second_start = num_claims - max(1, num_claims // 10)
        load_bearing_cutoff = max(1, num_claims // 6)
        dual_source_cutoff = int(num_claims * 0.7)
        for c_idx in range(1, num_claims + 1):
            corridor = f"corridor-{(c_idx - 1) % 8 + 1:02d}"
            s1 = source_ids[(c_idx - 1) % num_sources]
            s2 = source_ids[(c_idx + 7) % num_sources]
            claim_sources = [s1, s2] if (c_idx <= dual_source_cutoff and s1 != s2) else [s1]
            c_page = claims.add_claim(
                root,
                text=(
                    f"Claim {c_idx:02d}: On {corridor}, peak-period headway adherence "
                    f"changed by {1.2 + (c_idx % 9) * 0.4:.1f} percentage points between "
                    f"baseline and post-priority quarters."
                ),
                sources=claim_sources,
                load_bearing=(c_idx <= load_bearing_cutoff),
                notes=(
                    f"Derived from {corridor} AVL tables and operations memos; "
                    f"denominator checked against scheduled trip counts."
                ),
                value=f"{1.2 + (c_idx % 9) * 0.4:.1f}",
                unit="percentage points",
            )
            cid = str(c_page.fm["id"])
            if c_idx <= verified_cutoff:
                claims.verify_claim(
                    root,
                    cid,
                    method="recomputation",
                    against=claim_sources,
                    note=f"Recomputed {cid} directly from raw CSV trip counts and memo tables.",
                )
            elif c_idx > needs_second_start:
                claims.set_claim_status(
                    root,
                    cid,
                    "needs-2nd",
                    because=(
                        f"Rider survey appendix disagrees with AVL timepoint export on {corridor}; "
                        f"awaiting independent dispatch exception log."
                    ),
                )

        # 5. Record working sessions (closed handoffs).
        for s_idx in range(1, num_sessions + 1):
            s_path = sessions.start_session(
                root,
                slug=f"corridor-audit-pass-{s_idx}",
                model="bench-synthetic",
                tools=["flip", "python"],
                workflow="question-pursuit@1.0",
                phase="retrieve" if s_idx <= (num_sessions // 2) else "audit",
                item=f"Q{min(s_idx, len(question_specs))}",
            )
            out_a = f"C{min((s_idx - 1) * max(1, num_claims // num_sessions) + 1, num_claims)}"
            out_b = f"C{min(s_idx * max(1, num_claims // num_sessions), num_claims)}"
            sessions.end_session(
                root,
                s_path,
                summary=(
                    f"Completed audit pass {s_idx}: processed corridor batch {s_idx}, "
                    f"updated claim verification status, and documented open follow-ups."
                ),
                outputs=[out_a, out_b] if out_a != out_b else [out_a],
                checks=["flip doctor: clean"],
            )

    return root


def format_markdown(results: list[SuiteResult]) -> str:
    lines: list[str] = [
        "# Flip Token-Efficiency Benchmark",
        "",
        "Offline comparison of cold-pickup payload sizes between reading a full raw notebook dump "
        "and Flip's bounded pickup views.",
        "",
        "> **Token estimate note:** Token counts use the deterministic `ceil(chars / 4)` "
        "heuristic (char/4) alongside exact UTF-8 byte counts so results are 100% reproducible "
        "without external tokenizer downloads or API calls.",
        "",
    ]

    for res in results:
        lines.extend(
            [
                f"## {res.suite}",
                "",
                f"- **Description:** {res.description}",
                f"- **Notebook:** `{res.notebook_path}`",
                (
                    f"- **Full raw notebook dump:** {res.raw_file_count} UTF-8 files, "
                    f"**{res.raw_utf8_bytes:,} bytes** "
                    f"(~{res.raw_est_tokens_char4:,} tokens, char/4 heuristic)"
                ),
                "",
                "| Surface | UTF-8 bytes | ~Tokens (char/4) | Byte reduction vs. raw | Token reduction vs. raw |",
                "|---|---:|---:|---:|---:|",
                (
                    f"| Full raw notebook dump | {res.raw_utf8_bytes:,} | "
                    f"{res.raw_est_tokens_char4:,} | 0.0% (baseline) | 0.0% (baseline) |"
                ),
            ]
        )
        for v in res.views:
            lines.append(
                f"| `{v.command}` | {v.utf8_bytes:,} | {v.est_tokens_char4:,} | "
                f"{v.byte_reduction_pct:.1f}% | {v.token_reduction_pct:.1f}% |"
            )
        lines.append("")

    return "\n".join(lines)


def run_benchmarks(
    suite: str = "all",
    custom_notebook: Path | None = None,
) -> list[SuiteResult]:
    results: list[SuiteResult] = []
    with tempfile.TemporaryDirectory(prefix="flip-token-bench-") as tmp:
        tmp_path = Path(tmp)
        flip_home = tmp_path / "flip-home"
        flip_home.mkdir()

        if custom_notebook is not None:
            resolved = custom_notebook.resolve()
            results.append(
                benchmark_notebook(
                    suite="custom",
                    description="User-specified local notebook",
                    root=resolved,
                    display_path=str(resolved),
                    flip_home=flip_home,
                )
            )
            return results

        if suite in ("all", "demo"):
            results.append(
                benchmark_notebook(
                    suite="public-notebook-demo",
                    description="Shipped 2-source / 2-claim demo notebook",
                    root=DEMO_NOTEBOOK,
                    display_path="examples/public-notebook-demo/notebook",
                    flip_home=flip_home,
                )
            )

        if suite in ("all", "synthetic"):
            synth_root = build_synthetic_notebook(tmp_path / "synthetic", flip_home)
            results.append(
                benchmark_notebook(
                    suite="synthetic-40s-60c",
                    description=(
                        "Synthetic multi-session notebook (40 sources, 20 derived extracts, "
                        "60 claims, 8 questions, 4 decisions, 6 sessions)"
                    ),
                    root=synth_root,
                    display_path="<temp>/synthetic-transit-audit",
                    flip_home=flip_home,
                )
            )

    return results


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark Flip bounded pickup views vs. full raw notebook dumps (offline)."
    )
    parser.add_argument(
        "--suite",
        choices=("all", "demo", "synthetic"),
        default="all",
        help="Which built-in benchmark suite to run (default: all).",
    )
    parser.add_argument(
        "--notebook",
        type=Path,
        default=None,
        help="Optional path to a specific local notebook to benchmark instead of built-in suites.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit structured JSON output instead of Markdown.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    results = run_benchmarks(suite=args.suite, custom_notebook=args.notebook)
    if args.as_json:
        payload = {
            "schema": "flip-token-efficiency-bench/1",
            "token_estimator": "ceil(chars / 4) deterministic char/4 heuristic",
            "suites": [asdict(r) for r in results],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(format_markdown(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
