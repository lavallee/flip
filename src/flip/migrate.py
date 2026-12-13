"""In-place upgrades to the current flip profile (SPEC §15).

Three passes, dispatched by what's on disk. A v0.3 notebook keeps its identity
in notebook.toml and its entities in JSONL ledgers (sources/ledger.jsonl,
analysis/claims.jsonl, log/decisions.jsonl, log/questions.jsonl) plus session
files under log/sessions/; the first pass converts all of that to the page
shape — manifest frontmatter in the root index.md, one entity page per
source / claim / decision / question / session — preserving every id, every
recorded field, and the append-only event history (log/log.jsonl,
log/passed.jsonl, sources/_provenance.jsonl, derived/ are left untouched).
The OKF v0.2 page pass (profile 0.7) rewrites entity pages in place:
timestamp/actor fold into `generated: {by, at}`, claims trade flat source
ids + `supports` + the `# Citations` block for OKF `sources` entries +
footnote attribution, and `verifications` records become `verified` events.
The profile pass brings any manifest current: mint the notebook uid (SPEC
§4) and move links.beat to the canonical ':' separator (this rewrite of
stored '#' refs continues even though '#' reads were removed in 0.10).

Each ledger's pages are written before that ledger is deleted, and
notebook.toml is deleted last, so an interrupted migration resumes cleanly:
re-running converts only what remains — rows whose id already has a page are
skipped (counted as already migrated), never duplicated — and a uid the
notebook already carries is never re-minted. Running against an already-
current notebook is a refusal, not a no-op, so scripted callers notice —
"current" meaning the manifest AND the pages, checked separately, because the
two drift apart and only the pages carry the judgment vocabulary.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from . import claims, events, manifest, okf_spec, pages, stance
from .sources import PRE_08_INDEPENDENCE
from .util import ROOT_FILE, is_notebook_root, new_uid, read_jsonl, today

NOTEBOOK_TOML = "notebook.toml"

# v0.3 ledger locations, in conversion order (claims cite sources, so
# references/ pages must exist first for citation links).
SOURCES_LEDGER = Path("sources") / "ledger.jsonl"
CLAIMS_LEDGER = Path("analysis") / "claims.jsonl"
DECISIONS_LEDGER = Path("log") / "decisions.jsonl"
QUESTIONS_LEDGER = Path("log") / "questions.jsonl"
SESSIONS_DIR = Path("log") / "sessions"

_DESCRIPTION_LIMIT = 160


def _description(text: str) -> str:
    s = " ".join(str(text).split())
    return s if len(s) <= _DESCRIPTION_LIMIT else s[: _DESCRIPTION_LIMIT - 1].rstrip() + "…"


def _read_ledger(root: Path, rel: Path) -> list[dict]:
    try:
        return read_jsonl(root / rel)
    except ValueError as e:
        raise SystemExit(f"{e}; fix that line before migrating") from None


def _regenerate_views(root: Path) -> None:
    """Refresh the generated index.md bodies / log.md after migrating —
    they are generated projections (SPEC §10)."""
    from . import views

    views.regenerate(root)


def _existing_page_ids(root: Path) -> set[str]:
    """Ids already carried by entity pages (page existence only — provenance
    ids must NOT count here, or a source's capture event would mask the
    ledger row that still needs its page written)."""
    ids: set[str] = set()
    for dirname in pages.SCAN_DIRS:
        found, _errors = pages.iter_pages_tolerant(root, dirname)
        ids.update(p.id for p in found if p.id)
    return ids


# --- manifest -------------------------------------------------------------


_TOP_STR_KEYS = ("title", "kind", "status", "created", "updated", "host")
_POLICY_KEYS = ("visibility", "renders_public", "source_trail_public", "citation_rule")
_TOP_KNOWN = ("slug", *_TOP_STR_KEYS, "relations", "consumers", "links", "tools", "policy")


def _manifest_from_toml(root: Path, path: Path) -> manifest.Manifest:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise SystemExit(f"{path}: invalid TOML: {e}") from None
    slug = data.get("slug")
    if not isinstance(slug, str) or not slug:
        raise SystemExit(f"{path}: missing required key 'slug'; add e.g. slug = \"my-notebook\"")
    m = manifest.Manifest(slug=slug, okf_version=None)
    for key in _TOP_STR_KEYS:
        if data.get(key) is not None:
            # tolerate unquoted TOML dates (tomllib yields date objects)
            setattr(m, key, str(data[key]))
    for key in ("relations", "consumers"):
        if isinstance(data.get(key), list):
            setattr(m, key, data[key])
    for key in ("links", "tools"):
        if isinstance(data.get(key), dict):
            setattr(m, key, data[key])
    policy = data.get("policy") if isinstance(data.get("policy"), dict) else {}
    if policy.get("visibility") is not None:
        m.visibility = str(policy["visibility"])
    if policy.get("citation_rule") is not None:
        m.citation_rule = str(policy["citation_rule"])
    for key in ("renders_public", "source_trail_public"):
        if key in policy:
            setattr(m, key, bool(policy[key]))
    m.extras = {k: v for k, v in data.items() if k not in _TOP_KNOWN}
    policy_extras = {k: v for k, v in policy.items() if k not in _POLICY_KEYS}
    if policy_extras:
        m.extras["policy"] = policy_extras  # unknown policy tunables survive
    return m


# --- sources --------------------------------------------------------------

# Ledger fields consumed into the SPEC §5.3 frontmatter slots; anything else
# on a row is preserved verbatim after them (unknown keys survive, SPEC §6.6).
_SOURCE_CONSUMED = (
    "id", "title", "notes", "url", "date", "authors", "publisher",
    "local", "grade", "independence", "freshness", "status",
)


def _write_source_page(root: Path, row: dict) -> pages.Page:
    sid = str(row["id"])
    title = str(row.get("title") or "") or (
        Path(str(row["local"])).name if row.get("local") else sid
    )
    notes = str(row.get("notes") or "")
    fm: dict = {
        "type": "Source",
        "id": sid,
        "aliases": [sid],
        "title": title,
        "description": _description(notes) if notes else f"{row.get('kind', 'captured')} source",
    }
    if row.get("url"):
        fm["resource"] = str(row["url"])  # SPEC §5.3: the canonical URL slot
    for key in ("date", "authors", "publisher", "local"):
        if row.get(key) is not None:
            fm[key] = row[key]
    # v0.3 rows carry pre-0.8 judgment vocabulary; write the 0.8 model
    # directly (design D-A/D-C): judged rows map + seed, unjudged rows stay
    # honestly bare — same rules as _upgrade_support_0_8.
    old_grade = str(row.get("grade") or "?")
    old_ind = str(row.get("independence") or "original")
    fm["grade"] = old_grade if old_grade in ("A", "B", "C", "D") else "?"
    if not (old_ind == "original" and fm["grade"] == "?"):
        if old_ind == "original":
            # Custody, not epistemics — park the letter, don't translate it.
            fm["independence"] = old_ind
            _park_unmigrated(fm, fm["grade"])
        else:
            fm["independence"] = _INDEPENDENCE_MAP.get(old_ind, old_ind)
            if fm["grade"] in ("A", "B", "C"):
                fm["support"] = {"seeded": "legacy-grade"}
        if row.get("freshness"):
            fm["freshness"] = str(row["freshness"])
    fm["status"] = str(row.get("status") or "captured")
    fm.update({k: v for k, v in row.items() if k not in _SOURCE_CONSUMED})
    directory = root / "references"
    slug = pages.unique_slug(directory, pages.slugify(title, fallback=sid.lower()), entity_id=sid)
    body = f"# {title}\n" + (f"\n{notes}\n" if notes else "")
    path = pages.write_page(directory / f"{slug}.md", fm, body)
    return pages.Page(path=path, fm=fm, body=body)


# --- claims ---------------------------------------------------------------

_CLAIM_CONSUMED = (
    "id", "text", "status", "load_bearing", "sources", "supports",
    "independent_corroboration", "first_asserted", "actor", "notes",
)


def _generated_from(actor: object, ts: object) -> dict | None:
    """A best-effort OKF `generated` mapping from legacy actor/timestamp
    values; None when neither survives. Ledger rows always carried an actor,
    so `by` is present in practice — a ts-only mapping is still emitted
    rather than dropping the date on the floor."""
    g: dict = {}
    if actor:
        g["by"] = str(actor)
    if ts:
        g["at"] = str(ts)
    return g or None


def _write_claim_page(root: Path, row: dict, src_by_id: dict[str, pages.Page]) -> pages.Page:
    cid = str(row["id"])
    text = str(row.get("text") or "").strip() or cid
    source_ids = [str(s) for s in row.get("sources") or []]
    # A pre-0.7 ledger row is a flat id list with no room for a citation role,
    # so every migrated citation is evidence — which is what it always was.
    cited = [(sid, claims.DEFAULT_CITATION_ROLE) for sid in source_ids]
    entries, defs = claims._attribution(src_by_id, cited)
    notes = str(row.get("notes") or "")
    fm: dict = {
        "type": "Claim",
        "id": cid,
        "aliases": [cid],
        "description": _description(text),
        "status": str(row.get("status") or "asserted"),
        "load_bearing": bool(row.get("load_bearing")),
        "sources": entries,
        # stored for consumers, recomputed here so it tracks the new pages
        "independent_corroboration": claims.corroboration_count(
            [p.fm for p in src_by_id.values()], source_ids
        ),
        "first_asserted": str(row.get("first_asserted") or today()),
    }
    generated = _generated_from(row.get("actor"), None)
    if generated:
        fm["generated"] = generated
    if notes:
        fm["notes"] = notes
    fm.update({k: v for k, v in row.items() if k not in _CLAIM_CONSUMED})
    markers = "".join(f"[^{sid}]" for sid in dict.fromkeys(source_ids))
    parts = [text + markers]
    if notes:
        parts.append(f"_{notes}_")
    if defs:
        parts.append("\n".join(defs))
    body = "\n\n".join(parts) + "\n"
    directory = root / "claims"
    slug = pages.unique_slug(directory, pages.slugify(text, fallback=cid.lower()), entity_id=cid)
    path = pages.write_page(directory / f"{slug}.md", fm, body)
    return pages.Page(path=path, fm=fm, body=body)


# --- decisions ------------------------------------------------------------

_DECISION_CONSUMED = ("id", "ts", "question", "decision", "why", "alternatives_rejected", "actor")


def _write_decision_page(root: Path, row: dict) -> pages.Page:
    did = str(row["id"])
    question = str(row.get("question") or "")
    decision = str(row.get("decision") or "") or did
    why = str(row.get("why") or "")
    rejected = [str(a) for a in row.get("alternatives_rejected") or []]
    fm: dict = {
        "type": "Decision",
        "id": did,
        "aliases": [did],
        "description": _description(decision),
        "question": question,
    }
    if rejected:
        fm["alternatives_rejected"] = rejected
    generated = _generated_from(row.get("actor"), row.get("ts"))
    if generated:
        fm["generated"] = generated
    fm.update({k: v for k, v in row.items() if k not in _DECISION_CONSUMED})
    paragraphs = [
        f"**Question.** {question}",
        f"**Decision.** {decision}",
        f"**Why.** {why}",
    ]
    if rejected:
        paragraphs.append("**Rejected.** " + "; ".join(rejected))
    body = "\n\n".join(paragraphs) + "\n"
    directory = root / "decisions"
    slug = pages.unique_slug(directory, pages.slugify(decision, fallback="decision"), entity_id=did)
    path = pages.write_page(directory / f"{slug}.md", fm, body)
    return pages.Page(path=path, fm=fm, body=body)


# --- questions ------------------------------------------------------------


# Event fields consumed into the SPEC §7 question-page slots; anything else
# on an event is folded into the page frontmatter (unknown keys survive,
# SPEC §6.6 — matching what sources/claims/decisions do with row leftovers).
_QUESTION_CONSUMED = ("id", "ts", "text", "actor", "status", "note")


def _fold_question_events(events: list[dict]) -> list[dict]:
    """One record per question id, in ask order: the ask text and timestamp
    come from the first event, the status from the last event that set one
    (last status wins), and — when the final status is "answered" — the
    answering event contributes answered/answered_by and any note. Fields the
    migration doesn't consume (priority, blocking, confidence, …) are folded
    across all of the question's events, later events winning per key.
    """
    order: list[str] = []
    folds: dict[str, dict] = {}
    for ev in events:
        qid = str(ev.get("id") or "")
        if not qid:
            continue
        rec = folds.get(qid)
        if rec is None:
            rec = folds[qid] = {
                "id": qid, "ask": ev, "status": "open", "answer": None, "extras": {},
            }
            order.append(qid)
        if ev.get("status"):
            rec["status"] = str(ev["status"])
            rec["answer"] = ev if rec["status"] == "answered" else None
        rec["extras"].update({k: v for k, v in ev.items() if k not in _QUESTION_CONSUMED})
    return [folds[qid] for qid in order]


def _write_question_page(root: Path, rec: dict) -> pages.Page:
    qid = rec["id"]
    ask = rec["ask"]
    text = str(ask.get("text") or "").strip() or qid
    fm: dict = {
        "type": "Question",
        "id": qid,
        "aliases": [qid],
        "description": _description(text),
        "status": rec["status"],
    }
    generated = _generated_from(ask.get("actor"), ask.get("ts"))
    if generated:
        fm["generated"] = generated
    body = text + "\n"
    answer = rec["answer"]
    if rec["status"] == "answered" and answer is not None:
        if answer.get("ts"):
            fm["answered"] = str(answer["ts"])
        if answer.get("actor"):
            fm["answered_by"] = str(answer["actor"])
        note = str(answer.get("note") or "").strip()
        if note:
            body = body.rstrip("\n") + f"\n\n## Answer\n{note}\n"
    fm.update(rec["extras"])
    directory = root / "questions"
    slug = pages.unique_slug(directory, pages.slugify(text, fallback="question"), entity_id=qid)
    path = pages.write_page(directory / f"{slug}.md", fm, body)
    return pages.Page(path=path, fm=fm, body=body)


# --- notebook.md ------------------------------------------------------------


def _upgrade_notebook_md(root: Path, m: manifest.Manifest) -> None:
    """Give a v0.3 notebook.md the OKF `type` frontmatter v0.4 requires.

    v0.3 never wrote frontmatter on notebook.md; v0.4 requires a `type` on
    every non-reserved page (SPEC §3). The prose body is preserved byte-for-
    byte; existing frontmatter keys survive (SPEC §6.6) and only a missing
    `type` (plus a `description` when absent) is added. An unparseable file
    is left alone — doctor reports it.
    """
    path = root / "notebook.md"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    try:
        fm, body = pages.parse(text)
    except ValueError:
        return
    if fm.get("type"):
        return
    if fm:
        fm = {"type": "Notebook", **fm}
    else:
        fm = {"type": "Notebook", "description": m.title or m.slug}
    pages.write_page(path, fm, body)


# --- sessions -------------------------------------------------------------


def _parse_session_file(text: str) -> tuple[dict, str]:
    """Split an old session file into (metadata, body).

    Real YAML frontmatter parses through the pages layer; otherwise a leading
    pseudo-frontmatter block — an initial run of `key: value` lines ended by
    a blank line, as some v0.3 templates wrote — is folded into metadata.
    Anything else is all body.
    """
    try:
        fm, body = pages.parse(text)
    except ValueError:
        return {}, text
    if fm:
        return fm, body
    lines = text.splitlines()
    meta: dict = {}
    consumed = 0
    for line in lines:
        head, sep, tail = line.partition(":")
        key = head.strip()
        bare = key.replace("_", "").replace("-", "")
        if not sep or not bare or not bare.isalnum() or key != key.lower():
            break  # metadata keys are lowercase identifiers (actor, model, started…)
        meta[key] = tail.strip()
        consumed += 1
    if not meta:
        return {}, text
    rest = "\n".join(lines[consumed:]).lstrip("\n")
    return meta, rest + ("\n" if rest and not rest.endswith("\n") else "")


def _move_session(root: Path, old: Path) -> Path:
    meta, body = _parse_session_file(old.read_text(encoding="utf-8"))
    fm: dict = {"type": "Work Session"}
    fm.update(meta)
    directory = root / "sessions"
    stem = pages.unique_slug(directory, old.stem)
    path = pages.write_page(directory / f"{stem}.md", fm, body)
    old.unlink()
    return path


# --- profile upgrade (0.4 → 0.5) -------------------------------------------


def _beat_link_fix(links: dict) -> str | None:
    """The canonical ':' form of a deprecated '<slug>#<TH#>' links.beat value,
    or None when there is nothing to rewrite."""
    ref = links.get("beat")
    if isinstance(ref, str):
        slug, sep, thread_id = ref.partition("#")
        if sep and slug and thread_id:
            return f"{slug}:{thread_id}"
    return None


def _upgrade_profile(root: Path) -> dict:
    """Bring the manifest at `root` to the current profile: mint the notebook
    uid when missing (an existing uid is identity — never re-minted) and move
    links.beat to the canonical ':' separator. save_manifest stamps
    flip: FLIP_PROFILE_VERSION; every other key — foreign
    frontmatter included — round-trips untouched. Only the beat link is
    rewritten: '#' anywhere else in links is somebody's URL fragment, not
    ours.
    """
    m = manifest.load_manifest(root)
    counts = {"uid_added": 0, "beat_link_rewritten": 0,
              "profile": manifest.FLIP_PROFILE_VERSION}
    if not m.uid:
        m.uid = new_uid()
        counts["uid_added"] = 1
    fixed = _beat_link_fix(m.links)
    if fixed is not None:
        m.links["beat"] = fixed
        counts["beat_link_rewritten"] = 1
    upgrade_okf = okf_spec.is_legacy(m.okf_version)
    if upgrade_okf:
        _upgrade_okf_paths(root)
        m.okf_version = manifest.OKF_VERSION
    if (counts["uid_added"] or counts["beat_link_rewritten"] or upgrade_okf
            or m.flip_version != manifest.FLIP_PROFILE_VERSION):
        m.updated = today()  # migration is a mutation
        manifest.save_manifest(root, m)
    return counts


def _upgrade_okf_paths(root: Path, *, dry_run: bool = False) -> list[str]:
    """Keep file-relative targets and make successful legacy fallbacks explicit."""
    root = root.resolve()
    changed_paths = []
    for path in okf_spec.authored_markdown(root):
        if path.name in pages.RESERVED:
            continue
        page = pages.read_page(path)
        fm = page.fm
        if not fm.get("type"):
            continue
        changed = False
        if (
            fm.get("type") == "Claim"
            and "superseded_by" in fm
            and (successor := stance.superseded_by({"superseded_by": fm["superseded_by"]}))
            and fm.get("status") == "superseded"
            and fm.get(stance.SUCCESSOR_KEY, successor) == successor
        ):
            fm[stance.SUCCESSOR_KEY] = successor
            del fm["superseded_by"]
            changed = True
        for holder, key in okf_spec.path_fields(fm):
            value = holder[key]
            normal = okf_spec.resolve_path(root, path, value)
            legacy = okf_spec.resolve_path(root, path, value, legacy_field=True)
            parts = okf_spec.uri_reference(value)
            if parts is not None and legacy is not None and legacy != normal:
                holder[key] = okf_spec.replace_uri_path(
                    parts, okf_spec.bundle_uri(legacy.relative_to(root))
                )
                changed = True
        if changed:
            changed_paths.append(path.relative_to(root).as_posix())
            if not dry_run:
                pages.write_page(path, fm, page.body)
    return changed_paths


# --- OKF v0.2 page layout (profile 0.7) ------------------------------------

# The generated `# Citations` section of a pre-0.7 claim body: heading to end
# of body, matching what the old generator owned.
_CITATIONS_SECTION_RE = re.compile(r"(?:^|\n)# Citations\n.*\Z", re.S)

# Entity directories rewritten in place. references/ first, so claim
# attribution resolves against final source pages.
_PAGE_DIRS = ("references", "claims", "decisions", "questions", "sessions", "threads")


def _upgrade_claim_fm(fm: dict, body: str, src_by_id: dict[str, pages.Page]) -> tuple[dict, str, bool]:
    """One claim's pre-0.7 shape → OKF v0.2: flat `sources` ids become
    entries, `supports` is dropped (the entries carry the paths), the
    `# Citations` body section becomes footnote attribution, and
    `verifications` records ({method, by, against, date, note}) become
    `verified` events ({by, at, method, …})."""
    changed = False
    flat = any(not isinstance(e, dict) for e in pages.as_list(fm.get("sources")))
    if flat or "supports" in fm or _CITATIONS_SECTION_RE.search(body):
        # `(ref, role)` pairs, so a page that already carries citation roles
        # keeps them through the layout upgrade (SPEC §7).
        cited = claims.source_citations(fm)
        entries, defs = claims._attribution(src_by_id, cited, fm.get("sources"))
        fm["sources"] = entries
        fm.pop("supports", None)
        body = _CITATIONS_SECTION_RE.sub("", body)
        body = claims._apply_attribution(body, cited, defs)
        changed = True
    legacy = fm.pop("verifications", None)
    if legacy is not None:
        records = pages.as_list(fm.get("verified"))
        for v in pages.as_list(legacy):
            if not isinstance(v, dict):
                continue
            rec: dict = {"by": str(v.get("by", ""))}
            if v.get("date"):
                rec["at"] = str(v["date"])
            if v.get("method"):
                rec["method"] = str(v["method"])
            against = [str(a) for a in pages.as_list(v.get("against"))]
            if against:
                rec["against"] = against
            if v.get("note"):
                rec["note"] = str(v["note"])
            records.append(rec)
        fm["verified"] = records
        changed = True
    return fm, body, changed


def _upgrade_pages_okf02(root: Path, *, dry_run: bool = False) -> dict:
    """Rewrite entity pages in place to the OKF v0.2 layout (profile 0.7):
    flat `timestamp`/`actor` fold into `generated: {by, at}` on every page,
    and claims get the full shape change (_upgrade_claim_fm). Idempotent —
    an already-0.7 page is untouched. Foreign keys round-trip (SPEC §6.6)."""
    count = 0
    src_by_id = {p.id: p for p in pages.iter_pages(root, "references") if p.id}
    for dirname in _PAGE_DIRS:
        for page in pages.iter_pages(root, dirname):
            path = page.path
            fm, body, changed = dict(page.fm), page.body, False
            ts = fm.pop("timestamp", None)
            actor = fm.pop("actor", None)
            if ts is not None or actor is not None:
                g = fm.get("generated") if isinstance(fm.get("generated"), dict) else {}
                if actor and "by" not in g:
                    g["by"] = str(actor)
                if ts and "at" not in g:
                    g["at"] = str(ts)
                fm["generated"] = g
                changed = True
            if dirname == "claims" and str(fm.get("type", "")) == "Claim":
                fm, body, claim_changed = _upgrade_claim_fm(fm, body, src_by_id)
                changed = changed or claim_changed
            if changed:
                count += 1
                if not dry_run:
                    pages.write_page(path, fm, body)
    return {"pages_okf02": count}


# --- support-tuple judgment model (profile 0.8) -----------------------------

# Pre-0.8 → 0.8 independence vocabulary (design D-C, revised 0.16).
#
# `original` is deliberately ABSENT. It is the one value whose axis changed
# rather than its spelling — pre-0.8 it meant custody ("we hold the original
# bytes"), 0.8 means epistemics ("independent of its own subject") — so the
# old original → independent mapping silently promoted every self-reported
# source to full corroboration weight. The custody-to-epistemics translation
# cannot be made mechanically; a human has to re-read the source. See
# `_park_unmigrated`.
_INDEPENDENCE_MAP = {
    "republisher": "derivative",
    "self-interested": "self-reported",
}


def _park_unmigrated(fm: dict, old_grade: str) -> None:
    """Leave `independence: original` in place as the unmigrated marker and
    reset the digest to "?" — uncountable, not confident.

    The authored letter is parked under `support.pre_08_grade` so whoever
    re-judges the source keeps the context, but it must stop being the `grade`
    the notebook displays: a source showing a confident A while corroborating
    nothing is the one failure mode that can silently corrupt a conclusion.
    """
    support = fm.get("support") if isinstance(fm.get("support"), dict) else {}
    support.pop("seeded", None)  # a seeded letter here would re-hide the problem
    support.setdefault("pre_08_grade", old_grade)
    fm["support"] = support
    fm["grade"] = "?"


def _parked(fm: dict) -> bool:
    """True when a previous run already parked this page: the marker is in
    place and the digest is "?", so only a human re-reading the source can
    finish the job. Re-running migrate must leave it alone."""
    support = fm.get("support") if isinstance(fm.get("support"), dict) else {}
    return bool(support.get("pre_08_grade")) and str(fm.get("grade") or "?") == "?"


def _pre_08_source_pages(root: Path) -> tuple[list[str], list[str]]:
    """(pages the mechanical pass can still act on, pages parked awaiting a
    human re-judgment) — both as root-relative paths.

    The manifest's `flip:` version and the page vocabulary drift apart, so this
    is what decides whether there is work to do: `migrate` used to read the
    manifest, see the current version, and decline to act while every source
    page inside carried pre-0.8 tuples.
    """
    directory = root / "references"
    if not directory.is_dir():
        return [], []
    needs_pass, parked = [], []
    for path in sorted(directory.glob("*.md")):
        if path.name in pages.RESERVED or path.name.startswith("_"):
            continue
        try:
            fm = pages.read_page(path).fm
        except SystemExit:
            continue  # a broken page is doctor's finding, not migrate's
        if str(fm.get("independence") or "") not in PRE_08_INDEPENDENCE:
            continue
        (parked if _parked(fm) else needs_pass).append(path.relative_to(root).as_posix())
    return needs_pass, parked


def _upgrade_support_0_8(root: Path) -> dict:
    """Rewrite reference pages to the 0.8 judgment model, in place.

    `republisher`/`self-interested` map straight across — same axis, different
    spelling — and a page with an authored letter A/B/C gains a
    `support.seeded: legacy-grade` marker so the derived digest returns that
    letter until a real re-grading replaces it.

    `original` is different. An unjudged page (grade "?") drops it as the
    decorative capture-time default it was. A *judged* page keeps it as an
    explicit unmigrated marker and has its grade reset to "?" — which will
    demote claims that were resting on it. That demotion is the point: the
    letter was never a judgment flip could read, and a claim whose
    corroboration came from an unreadable judgment was never verified. See
    `_park_unmigrated`. Idempotent."""
    count = 0
    directory = root / "references"
    if not directory.is_dir():
        return {"sources_08": 0}
    for path in sorted(directory.glob("*.md")):
        if path.name in pages.RESERVED or path.name.startswith("_"):
            continue
        page = pages.read_page(path)
        fm = dict(page.fm)
        old_ind = str(fm.get("independence") or "")
        if old_ind not in PRE_08_INDEPENDENCE:
            continue  # already 0.8 vocabulary (or never judged) — untouched
        if _parked(fm):
            continue  # waiting on a human, not on another mechanical pass
        old_grade = str(fm.get("grade") or "?")
        if old_ind == "original":
            if old_grade == "?":
                # Capture-time default, never a judgment — drop it and return
                # the page to honest unjudged.
                fm.pop("independence", None)
                if str(fm.get("freshness") or "") == "fresh":
                    fm.pop("freshness", None)
            else:
                _park_unmigrated(fm, old_grade)
        else:
            fm["independence"] = _INDEPENDENCE_MAP[old_ind]
            if old_grade in ("A", "B", "C"):
                support = fm.get("support") if isinstance(fm.get("support"), dict) else {}
                support.setdefault("seeded", "legacy-grade")
                fm["support"] = support
        pages.write_page(path, fm, page.body)
        count += 1
    return {"sources_08": count}


# --- the migration --------------------------------------------------------


def preview(root: Path) -> list[str]:
    """Describe the migration using its read-only page checks."""
    if (root / NOTEBOOK_TOML).is_file():
        return [
            "Convert notebook.toml and the legacy entity ledgers to Markdown pages.",
            f"Bring the notebook to Flip profile {manifest.FLIP_PROFILE_VERSION} "
            f"and OKF v{manifest.OKF_VERSION}.",
        ]
    m = _load_page_notebook(root)
    changes = []
    if okf_spec.is_legacy(m.okf_version):
        current = f"v{m.okf_version}" if m.okf_version else "undeclared"
        affected = sorted(_upgrade_okf_paths(root, dry_run=True))
        count = len(affected)
        if not affected:
            details = "No existing pages need path or successor-field updates."
        else:
            noun = "page" if count == 1 else "pages"
            details = f"{count} existing {noun} need{'s' if count == 1 else ''} path or successor-field updates."
        changes.append(f"OKF {current} → v{manifest.OKF_VERSION}. {details}")
        changes.extend(f"  {path}" for path in affected[:5])
        if count > 5:
            changes.append(f"  … and {count - 5} more")
    if m.flip_version != manifest.FLIP_PROFILE_VERSION:
        current = m.flip_version or "undeclared"
        changes.append(f"Flip profile {current} → {manifest.FLIP_PROFILE_VERSION}.")
    if not m.uid:
        changes.append("Assign a persistent notebook ID.")
    if _beat_link_fix(m.links) is not None:
        changes.append("Update the link to the notebook's beat.")
    needs_pass, parked = _pre_08_source_pages(root)
    # Execution checks this gate before trying the older layout pass.
    if changes or needs_pass:
        older_pages = _upgrade_pages_okf02(root, dry_run=True)["pages_okf02"]
        if older_pages:
            changes.append(f"Update the older metadata layout on {older_pages} page(s).")
    if needs_pass:
        changes.append(
            f"Update {len(needs_pass)} source page(s) with legacy judgment fields. "
            "Some sources may need regrading."
        )
    if not changes:
        changes.append("Nothing to migrate.")
    if parked:
        changes.append(f"{len(parked)} source page(s) already await regrading.")
    return changes


def _load_page_notebook(root: Path) -> manifest.Manifest:
    if not is_notebook_root(root):
        raise SystemExit(
            f"{root} is not a flip notebook (no {NOTEBOOK_TOML} to migrate and no "
            f"{ROOT_FILE} with flip manifest frontmatter)"
        )
    return manifest.load_manifest(root)


def _emit_migrate_event(
    root: Path,
    counts: dict,
    *,
    from_profile: str | None = None,
    from_okf: str | None = None,
) -> None:
    """Emit a single notebook.migrate event summarizing applied changes."""
    non_change_keys = {"already_migrated", "sources_unmigrated"}
    applied = [
        (name, n)
        for name, n in counts.items()
        if isinstance(n, int) and n > 0 and name not in non_change_keys
    ]
    parts = [f"{n} {name.replace('_', ' ')}" for name, n in applied]
    if from_okf != manifest.OKF_VERSION:
        parts.insert(0, f"OKF {from_okf or 'undeclared'} -> {manifest.OKF_VERSION}")
    if from_profile != counts.get("profile"):
        parts.insert(0, f"profile {from_profile or 'undeclared'} -> {counts.get('profile')}")
    events.emit(
        root,
        "notebook.migrate",
        profile=counts.get("profile"),
        changes=sum(n for _, n in applied),
        summary=", ".join(parts) if parts else "migrated",
    )


def migrate(root: Path) -> dict:
    """Upgrade the notebook at `root` to the current profile, in place.

    A v0.3 notebook (notebook.toml present) runs the full ledger→pages
    conversion, then the OKF v0.2 page pass and the profile pass; a
    page-shaped notebook gets the page pass (timestamp/actor → generated,
    claims to sources entries + footnote attribution, verifications →
    verified) and the profile pass. An already-current notebook is a
    refusal. Returns a summary dict: {"uid_added": n, "beat_link_rewritten":
    n, "pages_okf02": n, "profile": FLIP_PROFILE_VERSION}, plus — on the
    v0.3 path — per-entity counts {"sources": n, "claims": n, "decisions":
    n, "questions": n, "sessions": n, "already_migrated": n}; the last
    counts ledger rows skipped because a page with their id already exists
    (a resumed run).
    """
    root = Path(root)
    toml_path = root / NOTEBOOK_TOML
    if toml_path.is_file():
        counts = _migrate_v03(root, toml_path)
        counts.update(_upgrade_pages_okf02(root))  # idempotent belt-and-suspenders
        counts.update(_upgrade_support_0_8(root))
        counts.update(_upgrade_profile(root))
        _emit_migrate_event(root, counts, from_profile="0.3", from_okf=None)
        return counts
    m = _load_page_notebook(root)
    needs_pass, parked = _pre_08_source_pages(root)
    if (m.uid and m.flip_version == manifest.FLIP_PROFILE_VERSION
            and not okf_spec.is_legacy(m.okf_version)
            and _beat_link_fix(m.links) is None and not needs_pass):
        # The manifest is current AND no page has work left. Only both together
        # are "nothing to migrate": a manifest-only check declined to act on
        # notebooks whose every source page still carried pre-0.8 tuples, while
        # doctor was telling their owners to run exactly this command.
        msg = (
            f"{root} is already at the current profile (flip "
            f"{manifest.FLIP_PROFILE_VERSION}, uid {m.uid}); nothing to migrate"
        )
        if parked:
            msg += (
                f"\n{len(parked)} source page(s) still carry pre-0.8 independence "
                "vocabulary, which no migration can translate — it encoded custody, "
                "not epistemics. They derive grade '?' and corroborate nothing until "
                "re-read: `flip grade <id> --independence … --basis …`"
            )
        raise SystemExit(msg)
    from_profile = m.flip_version
    from_okf = m.okf_version
    counts = _upgrade_pages_okf02(root)
    counts.update(_upgrade_support_0_8(root))
    counts.update(_upgrade_profile(root))
    if needs_pass:
        counts["sources_unmigrated"] = len(_pre_08_source_pages(root)[1])
    _regenerate_views(root)
    _emit_migrate_event(root, counts, from_profile=from_profile, from_okf=from_okf)
    return counts


def _migrate_v03(root: Path, toml_path: Path) -> dict:
    """The v0.3 → page-shape conversion (SPEC §15); see the module docstring."""
    # Parse everything before writing anything, so a bad ledger aborts clean.
    m = _manifest_from_toml(root, toml_path)
    if is_notebook_root(root):
        # Resumed run: the interrupted first pass already wrote the root
        # index.md — keep the uid it may carry, it is the notebook's identity.
        prior = manifest.load_manifest(root)
        m.uid = prior.uid
        m.okf_version = prior.okf_version
    source_rows = _read_ledger(root, SOURCES_LEDGER)
    claim_rows = _read_ledger(root, CLAIMS_LEDGER)
    decision_rows = _read_ledger(root, DECISIONS_LEDGER)
    question_events = _read_ledger(root, QUESTIONS_LEDGER)
    for what, rows, rel in (
        ("source", source_rows, SOURCES_LEDGER),
        ("claim", claim_rows, CLAIMS_LEDGER),
        ("decision", decision_rows, DECISIONS_LEDGER),
    ):
        for i, row in enumerate(rows, 1):
            if not row.get("id"):
                raise SystemExit(f"{root / rel}:{i}: {what} row has no id; fix it, then re-run")

    manifest.save_manifest(root, m)  # the root index.md IS the manifest now
    _upgrade_notebook_md(root, m)  # v0.3 notebook.md gains its OKF type

    counts = {
        "sources": 0, "claims": 0, "decisions": 0, "questions": 0, "sessions": 0,
        "already_migrated": 0,
    }
    # Resume support: a run interrupted between writing pages and unlinking
    # the ledger leaves rows whose pages already exist. Re-writing them would
    # duplicate pages under a -2 slug AND their ids — skip them instead.
    existing_ids = _existing_page_ids(root)

    def _fresh(row_id: object) -> bool:
        if str(row_id) in existing_ids:
            counts["already_migrated"] += 1
            return False
        return True

    for row in source_rows:
        if _fresh(row["id"]):
            _write_source_page(root, row)
            counts["sources"] += 1
    (root / SOURCES_LEDGER).unlink(missing_ok=True)

    src_by_id = {p.id: p for p in pages.iter_pages(root, "references") if p.id}
    for row in claim_rows:
        if _fresh(row["id"]):
            _write_claim_page(root, row, src_by_id)
            counts["claims"] += 1
    (root / CLAIMS_LEDGER).unlink(missing_ok=True)

    for row in decision_rows:
        if _fresh(row["id"]):
            _write_decision_page(root, row)
            counts["decisions"] += 1
    (root / DECISIONS_LEDGER).unlink(missing_ok=True)

    for rec in _fold_question_events(question_events):
        if _fresh(rec["id"]):
            _write_question_page(root, rec)
            counts["questions"] += 1
    (root / QUESTIONS_LEDGER).unlink(missing_ok=True)

    sessions_dir = root / SESSIONS_DIR
    if sessions_dir.is_dir():
        for old in sorted(sessions_dir.glob("*.md")):
            _move_session(root, old)
            counts["sessions"] += 1
        if not any(sessions_dir.iterdir()):
            sessions_dir.rmdir()

    toml_path.unlink()  # last: an interrupted migration stays resumable
    manifest.touch_updated(root)
    _regenerate_views(root)
    return counts
