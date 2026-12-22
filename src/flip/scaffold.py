"""Scaffolding for `flip new`: the notebook root and profile-owned seeds.

Most profiles create exactly two files — index.md (the OKF bundle root carrying
the flip manifest frontmatter, SPEC §4) and notebook.md (the prose heart, an
OKF concept page with `type: Notebook`). The pursuit profile also seeds its
primary question and question plan because both must exist before retrieval.
Everything else (sources/, log/, references/, …) appears lazily when first
needed (SPEC §3): empty structure is worse than absent structure.
"""

from __future__ import annotations

from pathlib import Path

from . import pages, views
from .manifest import (
    DEFAULT_POLICY,
    VISIBILITIES,
    Manifest,
    require_valid_slug,
    save_manifest,
)
from .profiles import SECTIONS, Profile, load_profile
from .util import ROOT_FILE, new_uid, today

NOTEBOOK_MD = "notebook.md"

# The pursuit plan skeleton (Lane B): prose with dated headings — the agent's
# judgment stays in prose, never in schema. `{name}`/`{date}` fill at scaffold.
QUESTION_PLAN = """\
# Question plan — {name}

> The plan is prose with dated headings. Fill each section; replace or keep the
> prompts as a guide. Judgment stays here, in prose, not in structured fields.

## Answer shapes (before any retrieval)

> Enumerate the plausible shapes the answer could take — plural, written down
> before you look. For each: what would make it the true one?

## Prior

> The starting belief and how strongly it is held, stated before evidence.

## What we already hold

> Survey the corpus first (recall before acquire): what is already captured or
> known that bears on this question?

## Routes

> Fast/decent route (the cheap first pass) · slow/good fallback (if the fast
> route underdelivers) · stop rule (what "enough" looks like) · routing
> prediction (which route you expect to win, and why).

## Plan revision — {date} · after holdings survey

> What the corpus actually held, and how it moved the plan.

## Plan revision — {date} · after external evidence

> What acquisition changed.

## Plan revision — {date} · stop decision

> Why you stopped here; what remains open.

## Plan revision — {date} · what this taught the router

> The transferable lesson for the next question.
"""


def _seed_pursuit(root: Path, name: str) -> None:
    """Seed a `pursuit` notebook past the bare scaffold (Lane B): the primary
    question as Q1, and drafts/question-plan.md with the settled skeleton."""
    from . import ledgers  # local import: ledgers imports views, scaffold does too

    ledgers.add_question(root, name)  # allocates Q1, writes questions/<slug>.md
    plan = root / "drafts" / "question-plan.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(QUESTION_PLAN.format(name=name, date=today()), encoding="utf-8")


def _notebook_md_body(name: str, profile: Profile) -> str:
    """Render the notebook.md body: a title line, then one stub per profile
    section — heading plus the prompt as a blockquote the author replaces
    (prompts are prompts, not a form; SPEC §13)."""
    parts = [f"# Reporter's notebook — {name}\n"]
    for section in profile.sections:
        spec = SECTIONS[section]
        parts.append(f"\n## {spec['heading']}\n\n> {spec['prompt']}\n")
    return "".join(parts)


def create_notebook(
    dest: Path,
    slug: str,
    kind: str,
    title: str = "",
    visibility: str | None = None,
) -> Path:
    """Create a notebook at `dest`, including any profile-owned seed artifacts.

    Policy starts at the Manifest defaults, overlaid with the kind's, the profile's
    forced_policy, then the explicit `visibility` argument if given. All
    validation runs before mkdir, so a bad call creates nothing. Returns
    `dest`.
    """
    if (dest / ROOT_FILE).exists():
        raise SystemExit(
            f"{dest} already contains {ROOT_FILE}; work in that notebook or "
            f"pick a different directory"
        )
    require_valid_slug(slug)  # before mkdir: a bad slug creates nothing
    profile = load_profile(kind)  # SystemExit with shipped kinds if unknown
    if visibility is not None and visibility not in VISIBILITIES:
        raise SystemExit(
            f"invalid visibility '{visibility}' (one of: {', '.join(VISIBILITIES)})"
        )
    m = Manifest(
        slug=slug, uid=new_uid(), title=title, kind=kind,
        created=today(), updated=today(),
    )
    # The kind's own manifest defaults, which `flip kind adopt` already honoured:
    # a kind that says private must not start out internal.
    from . import kinds
    if kinds.kind_exists(kind):
        for key, value in kinds.load_kind(kind).defaults.items():
            if hasattr(m, key):
                setattr(m, key, value)
        if m.visibility not in VISIBILITIES:
            raise SystemExit(f"kind '{kind}' sets an invalid default visibility '{m.visibility}'")
    for key, value in profile.forced_policy.items():
        if key in DEFAULT_POLICY:
            setattr(m, key, value)
    if visibility is not None:
        m.visibility = visibility

    dest.mkdir(parents=True, exist_ok=True)
    save_manifest(dest, m)
    name = title or slug
    pages.write_page(
        dest / NOTEBOOK_MD,
        {"type": "Notebook", "description": name},
        _notebook_md_body(name, profile),
    )
    if kind == "pursuit":
        _seed_pursuit(dest, name)
    views.regenerate(dest)
    return dest
