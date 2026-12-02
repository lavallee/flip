"""Rename an entity without changing its ID or breaking its bundle links.

The destination is resolved before rewriting Markdown links and OKF path
fields. Captured material and copied bundles stay outside the edit.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

from . import events, manifest, okf_spec, pages, util, views

# Entity slugs (SPEC §3 naming rules): lowercase, digits, dashes.
ENTITY_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# Inline and reference-style Markdown destinations, including angle brackets.
_MD_LINK_RE = re.compile(
    r"(?P<prefix>\]\(|^[ ]{0,3}\[(?!\^)[^\]\n]+\]:[ \t]+)"
    r"(?P<target><[^>\n]+>|[^)\s]+)",
    re.MULTILINE,
)


def rename_entity(root: Path, entity_id: str, new_slug: str) -> tuple[Path, Path, int]:
    """Rename the page carrying `entity_id` to `<new_slug>.md`, rewriting every
    link to it notebook-wide. Returns (old path, new path, files rewritten).
    """
    root = util.require_notebook_root(root)
    if not ENTITY_SLUG_RE.match(new_slug or ""):
        raise SystemExit(
            f"invalid slug {new_slug!r}: entity slugs use lowercase letters, digits, "
            "and dashes (starting with a letter or digit), e.g. lecun-jepa-keynote"
        )
    if f"{new_slug}.md" in pages.RESERVED:
        raise SystemExit(
            f"'{new_slug}' is an OKF reserved name (index/log) and can't name an entity page"
        )
    page = pages.find_by_id(root, entity_id)
    if page is None:
        known = sorted(
            {p.id for d in pages.SCAN_DIRS for p in pages.iter_pages(root, d) if p.id},
            key=lambda s: (s.rstrip("0123456789"), len(s), s),
        )
        hint = f"known ids: {', '.join(known)}" if known else "no entity pages yet"
        raise SystemExit(f"no page with id '{entity_id}' ({hint}); `flip open <id>` resolves ids")
    old_path = page.path
    new_path = old_path.parent / f"{new_slug}.md"
    if new_path == old_path:
        raise SystemExit(f"{entity_id} is already named {new_slug}.md; nothing to do")
    if new_path.exists():
        raise SystemExit(
            f"{new_path.relative_to(root).as_posix()} already exists; pick a different slug"
        )
    rewrites = _link_rewrites(root, old_path, new_path)
    old_path.rename(new_path)
    for path, text in rewrites:
        (new_path if path == old_path else path).write_text(text, encoding="utf-8")
    changed = len(rewrites)
    manifest.touch_updated(root)
    views.regenerate(root)  # listings and the root body pick up the new slug
    events.emit(root, "rename", entity_id, to=new_path.relative_to(root).as_posix(),
                **{"from": old_path.relative_to(root).as_posix()})
    return old_path, new_path, changed


def _link_rewrites(root: Path, old_path: Path, new_path: Path) -> list[tuple[Path, str]]:
    """Plan rewrites while the original target exists for legacy resolution."""
    legacy = okf_spec.is_legacy(manifest.load_manifest(root).okf_version)
    rewrites = []
    replacement = quote(new_path.name)

    def rewrite(value: str, document: Path, *, field: bool = False) -> str:
        if okf_spec.resolve_path(root, document, value, legacy_field=legacy and field) != old_path:
            return value
        parts = okf_spec.uri_reference(value)
        if parts is None or not parts.path:
            return value
        prefix, sep, _name = parts.path.rpartition("/")
        return okf_spec.replace_uri_path(parts, prefix + sep + replacement)

    for path in okf_spec.authored_markdown(root):
        text = path.read_text(encoding="utf-8")
        try:
            fm, body = pages.parse(text)
        except ValueError:
            continue

        def rewrite_link(match: re.Match) -> str:
            target = match["target"]
            if target.startswith("<") and target.endswith(">"):
                target = "<" + rewrite(target[1:-1], path) + ">"
            else:
                target = rewrite(target, path)
            return match["prefix"] + target

        new_body = _MD_LINK_RE.sub(rewrite_link, body)
        changed_fields = False
        if path.name not in pages.RESERVED and fm.get("type"):
            for holder, key in okf_spec.path_fields(fm):
                old = holder[key]
                holder[key] = rewrite(old, path, field=True)
                changed_fields |= holder[key] != old
        if legacy and isinstance(fm.get("supports"), dict):
            for key, old in fm["supports"].items():
                if isinstance(old, str):
                    new = rewrite(old, path, field=True)
                    if new == old and old == "/" + old_path.relative_to(root).with_suffix("").as_posix():
                        new = "/" + new_path.relative_to(root).with_suffix("").as_posix()
                    if new != old:
                        fm["supports"][key] = new
                        changed_fields = True
        if changed_fields:
            rewrites.append((path, pages.dump_frontmatter(fm) + "\n" + new_body))
        elif new_body != body:
            rewrites.append((path, text.removesuffix(body) + new_body))
    return rewrites
