"""Shared primitives: time, hashing, JSONL io, actor detection, id allocation.

Everything in flip that touches disk goes through here so conventions stay
uniform: ISO-8601 UTC timestamps, append-only JSONL with one object per line,
sha256 fixity, and compact per-notebook ids.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import random
import re
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT_FILE = "index.md"

# CLI-scoped overrides, set once per invocation by the `flip` group callback
# (set_cli_overrides) and consulted by detect_actor / require_notebook_root.
# They default to None so library and test call sites that never run the group
# callback see plain env/CWD behavior. --notebook pins the notebook root
# (with FLIP_NOTEBOOK as its env fallback); --actor pins attribution ahead of
# FLIP_ACTOR (SPEC §8).
_NOTEBOOK_PIN: Path | None = None
_ACTOR_OVERRIDE: str | None = None


def set_cli_overrides(notebook: str | Path | None = None, actor: str | None = None) -> None:
    """Record the global --notebook/--actor pins for one CLI invocation.

    The `flip` group callback calls this exactly once, so every command resets
    both to the current invocation's values — no state leaks between runs."""
    global _NOTEBOOK_PIN, _ACTOR_OVERRIDE
    _NOTEBOOK_PIN = Path(notebook) if notebook else None
    _ACTOR_OVERRIDE = actor or None

# Workspace marker: a vault/repo root that binds notebooks to handles (SPEC §18).
WORKSPACE_FILE = Path(".flip") / "workspace.toml"

# Notebook uid: stable machine-generated identity that travels with the bundle
# (SPEC §4). Metadata only — never appears in links or filenames. Crockford
# base32 lowercased, minus vowels, so uids are compact and unpronounceable-safe.
UID_ALPHABET = "0123456789bcdfghjkmnpqrstvwxyz"
UID_RE = re.compile(r"^nb-[0-9bcdfghjkmnpqrstvwxyz]{8}$")

# Workspace handles are importer-owned petnames (SPEC §18). Deliberately
# narrower than SLUG_RE: no dots/underscores, no leading digit, so a handle is
# always a TOML bare key and reads unambiguously before ':' in a ref.
HANDLE_RE = re.compile(r"^[a-z][a-z0-9-]*$")

# Cross-notebook reference grammar (SPEC §9): "A3" or "handle:A3". The pre-0.5
# '#' synonym is gone — '#' reads were removed in flip 0.10 (stored '#' refs
# are still rewritten by `flip migrate`).
REF_RE = re.compile(r"^(?:(?P<handle>[a-z][a-z0-9-]*):)?(?P<id>[A-Z]+\d+)$")

# Excerpt refs (SPEC §9): "T1§relevance-null" pins a named passage inside a
# source — the exchange a claim actually rests on, not the whole transcript.
# '§' is the separator because ':' is taken by handles and '#' was retired as a
# ref separator in 0.10; a label is slug-shaped so it doubles as a markdown
# anchor (`references/<slug>.md#relevance-null`).
# How far an absence assertion reaches (shared by the passed ledger and
# absence claims): `corpus` speaks only for what the notebook holds;
# anything wider must name the surfaces the desk can show an attempt
# against; `world` asserts more than any search can witness.
ABSENT_FROM = ("corpus", "named_surfaces", "world")

EXCERPT_SEP = "§"
EXCERPT_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
EXCERPT_REF_RE = re.compile(
    r"^(?P<base>(?:[a-z][a-z0-9-]*:)?[A-Z]+\d+)"
    rf"(?:{EXCERPT_SEP}(?P<label>[a-z0-9][a-z0-9-]*))?$"
)


def new_uid(rng: random.Random | None = None) -> str:
    """Mint a notebook uid like nb-7k3m9p2x. Pass a seeded Random in tests."""
    pick = rng.choice if rng is not None else secrets.SystemRandom().choice
    return "nb-" + "".join(pick(UID_ALPHABET) for _ in range(8))


def parse_ref(ref: str) -> tuple[str | None, str]:
    """Parse an entity reference into (handle, id).

    "A3" -> (None, "A3"); "recipes:A3" -> ("recipes", "A3"). The pre-0.5
    "recipes#A3" form no longer reads (removed in flip 0.10) — it, and
    anything else off the grammar, exits with the grammar in the message.
    """
    m = REF_RE.match(ref or "")
    if not m:
        raise SystemExit(
            f"invalid reference {ref!r}: expected a compact id like A3 or a "
            "qualified form like recipes:A3 (handle = lowercase letters, "
            "digits, hyphens; id = PREFIX + number)"
        )
    return m.group("handle"), m.group("id")


def format_ref(handle: str | None, entity_id: str) -> str:
    """"A3" or "recipes:A3" — the canonical textual form of a reference."""
    return f"{handle}:{entity_id}" if handle else entity_id


def split_ref(ref: str) -> tuple[str, str | None]:
    """Split an excerpt ref into (base ref, excerpt label).

    "T1" -> ("T1", None); "T1§relevance-null" -> ("T1", "relevance-null");
    "muse:T1§x" -> ("muse:T1", "x"). The base is returned unparsed so callers
    that only care about the entity keep using parse_ref on it — the one place
    excerpt-awareness enters is where a passage is being pinned or displayed.

    Anything off the grammar exits with the grammar in the message; an empty
    or malformed label is an error rather than a silently-dropped suffix,
    because a dropped label would cite the whole transcript while reading as
    though it cited one exchange.
    """
    m = EXCERPT_REF_RE.match(ref or "")
    if not m:
        raise SystemExit(
            f"invalid reference {ref!r}: expected an id like T1, a qualified form "
            "like muse:T1, or an excerpt ref like T1§relevance-null (label = "
            "lowercase letters, digits, hyphens)"
        )
    return m.group("base"), m.group("label")


def format_excerpt_ref(base: str, label: str | None) -> str:
    """"T1" or "T1§relevance-null" — the canonical form of an excerpt ref."""
    return f"{base}{EXCERPT_SEP}{label}" if label else base


def is_notebook_root(directory: Path) -> bool:
    """A flip notebook root is a directory whose index.md opens with a
    frontmatter block declaring a `flip:` profile version (SPEC §4). Cheap
    textual sniff — no YAML parse — so root discovery stays dependency-light;
    doctor does the strict validation. Plain OKF bundles (okf_version but no
    flip key) and generated sub-indexes (no frontmatter) don't match.
    """
    path = directory / ROOT_FILE
    try:
        with open(path, encoding="utf-8") as f:
            head = f.read(4096)
    except OSError:
        return False
    if not head.startswith("---\n"):
        return False
    block = head.split("\n---", 1)[0]
    return any(line.startswith("flip:") for line in block.splitlines())


def utc_now() -> str:
    """ISO-8601 UTC timestamp with seconds precision, e.g. 2026-07-10T14:31:02Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def generated_now() -> dict:
    """OKF `generated` mapping for a meaningful content change."""
    at = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    return {"by": detect_actor(), "at": at}


def stamp_slug() -> str:
    """Timestamp prefix for session/log filenames: 2026-07-10T1431."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M")


_LEDGER_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?")


def age_months(date_str: object, today_date) -> int | None:
    """Whole months between a ledger date ("2025-11-23", "2025-11", "2025")
    and `today_date` (a datetime.date); None when the date doesn't parse.
    Shared by views (stale/dated projections) and doctor (stale-freshness)."""
    m = _LEDGER_DATE_RE.match(str(date_str or ""))
    if not m:
        return None
    year, month, day = int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1)
    months = (today_date.year - year) * 12 + (today_date.month - month)
    if today_date.day < day:
        months -= 1
    return months


def idle_days(updated: object, today_date=None) -> int | None:
    """Whole days between an `updated` date ("2026-06-01", "2026-06", "2026")
    and today (UTC), or None when it doesn't parse. Backs the `idle Nd`
    staleness hint in `flip show` / `flip ws show` (SPEC §18) — visibility,
    not a gate: status stays a human/agent judgment (no auto-transition)."""
    m = _LEDGER_DATE_RE.match(str(updated or ""))
    if not m:
        return None
    year, month, day = int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1)
    if today_date is None:
        today_date = datetime.now(timezone.utc).date()
    try:
        then = datetime(year, month, day, tzinfo=timezone.utc).date()
    except ValueError:
        return None
    return max((today_date - then).days, 0)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def append_jsonl(path: Path, obj: dict) -> None:
    """Append one object to a JSONL file, creating parents as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    """Read a JSONL file tolerantly: blank lines skipped, bad lines raise."""
    if not path.exists():
        return []
    out: list[dict] = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"{path}:{i}: invalid JSONL line") from e
    return out


def write_jsonl(path: Path, objs: list[dict]) -> None:
    """Rewrite a whole JSONL file (only for current-state ledgers, never logs)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for obj in objs:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def detect_actor() -> str:
    """Who is acting: FLIP_ACTOR env wins; known agent harnesses next; else git/OS user.

    Returns strings like "human:marc-lavallee" or "agent:claude" (SPEC §8).
    """
    if _ACTOR_OVERRIDE:  # --actor wins over FLIP_ACTOR (SPEC §8 precedence)
        return _ACTOR_OVERRIDE
    explicit = os.environ.get("FLIP_ACTOR")
    if explicit:
        return explicit
    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE"):
        return "agent:claude"
    # Codex has used different markers across the local CLI, hosted runner,
    # and CI harness.  Session/thread ids are the strongest current signal;
    # keep the older markers so existing installations do not regress.
    if any(
        os.environ.get(name)
        for name in (
            "CODEX_SESSION_ID",
            "CODEX_THREAD_ID",
            "CODEX_CI",
            "CODEX_SANDBOX",
            "CODEX_HOME_ACTIVE",
        )
    ):
        return "agent:codex"
    name = ""
    try:
        name = subprocess.run(
            ["git", "config", "user.name"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except Exception:
        pass
    if not name:
        name = getpass.getuser()
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"
    return f"human:{slug}"


def next_id(prefix: str, existing: list[str]) -> str:
    """Allocate the next compact id for a prefix: next_id("C", ["C1","C7"]) == "C8".

    Ids are never reused (SPEC §9); callers pass every id ever issued,
    including retracted ones.
    """
    top = 0
    pat = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    for s in existing:
        m = pat.match(s)
        if m:
            top = max(top, int(m.group(1)))
    return f"{prefix}{top + 1}"


def find_notebook_root(start: Path | None = None) -> Path | None:
    """Walk up from `start` (default cwd) to the nearest flip notebook root
    (an index.md carrying flip manifest frontmatter — see is_notebook_root)."""
    cur = (start or Path.cwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if is_notebook_root(candidate):
            return candidate
    return None


_NO_NOTEBOOK_MSG = (
    "not inside a flip notebook (no index.md with flip manifest frontmatter "
    "found here or above); run `flip new <slug>` to create one, or "
    "`flip migrate` inside a v0.3 notebook"
)


def _resolve_pinned_root() -> Path:
    """Resolve the notebook root for a CLI command, honoring the --notebook/
    FLIP_NOTEBOOK pin. Every write then anchors on the resolved root, never on
    CWD. When a pin and a CWD walk-up both resolve to *different* roots the
    command refuses loudly: a mismatch means it would otherwise write into a
    notebook the operator did not mean (the runs-under-the-wrong-directory
    corruption class, SPEC §15)."""
    cwd_root = find_notebook_root()
    if _NOTEBOOK_PIN is None:
        if cwd_root is None:
            raise SystemExit(_NO_NOTEBOOK_MSG)
        return cwd_root
    pin = _NOTEBOOK_PIN.expanduser().resolve()
    if not is_notebook_root(pin):
        raise SystemExit(
            f"--notebook/FLIP_NOTEBOOK points at {pin}, which is not a flip notebook "
            "root (no index.md with flip manifest frontmatter); pin the notebook's "
            "top directory"
        )
    if cwd_root is not None and cwd_root != pin:
        raise SystemExit(
            f"refusing to act: --notebook/FLIP_NOTEBOOK pins {pin} but the current "
            f"directory is inside a different notebook ({cwd_root}); cd out of that "
            "notebook or drop the pin so the two agree"
        )
    return pin


def require_notebook_root(start: Path | None = None) -> Path:
    # A CLI entry point (start is None) consults the --notebook/FLIP_NOTEBOOK
    # pin; a library caller passing an already-resolved root just walks up from
    # it (idempotent — returns the root itself) and never triggers pin logic.
    if start is None:
        return _resolve_pinned_root()
    root = find_notebook_root(start)
    if root is None:
        raise SystemExit(_NO_NOTEBOOK_MSG)
    return root


def find_notebook_root_pinned(start: Path | None = None) -> Path | None:
    """find_notebook_root, honoring the --notebook/FLIP_NOTEBOOK pin.

    For read-only, workspace-aware commands (doctor, profiles, obsidian,
    migrate) that must tolerate "no notebook here": with no pin it walks up
    from `start`/cwd and may return None; with a pin set it returns the
    validated pinned root, still refusing loudly when a set pin and a CWD
    notebook disagree (via _resolve_pinned_root)."""
    if _NOTEBOOK_PIN is None:
        return find_notebook_root(start)
    return _resolve_pinned_root()


def is_workspace_root(directory: Path) -> bool:
    """A workspace root is any directory carrying .flip/workspace.toml (SPEC §18)."""
    return (directory / WORKSPACE_FILE).is_file()


def find_workspace_root(start: Path | None = None) -> Path | None:
    """Walk up from `start` (default cwd) to the nearest workspace root."""
    cur = (start or Path.cwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if is_workspace_root(candidate):
            return candidate
    return None
