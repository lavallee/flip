"""Shared OKF v0.3 semantics for Flip's readers and writers."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import SplitResult, quote, unquote, urlsplit, urlunsplit

from . import pages

OKF_VERSION = "0.3"
_LEGACY_VERSION = re.compile(r"0\.[012]")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
# Constrain offsets because datetime also accepts and normalizes values
# with out-of-range offset minutes.
_DATE_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)


def is_legacy(version: object) -> bool:
    return version is None or version == "" or bool(_LEGACY_VERSION.fullmatch(str(version)))


def timestamp(value: object) -> datetime | None:
    """Parse date-only values at midnight UTC and offset timestamps as instants."""
    if isinstance(value, datetime):
        return value if value.utcoffset() is not None else None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            if _DATE.fullmatch(value):
                return timestamp(date.fromisoformat(value))
            if _DATE_TIME.fullmatch(value):
                return datetime.fromisoformat(value.upper())
        except (ValueError, OverflowError):
            pass
    return None


def current_verifications(fm: dict) -> Iterator[dict]:
    generated = fm.get("generated")
    changed = generated.get("at") if isinstance(generated, dict) else None
    since = timestamp(changed)
    for event in pages.as_list(fm.get("verified")):
        if not isinstance(event, dict) or not isinstance(event.get("by"), str):
            continue
        checked = timestamp(event.get("at"))
        if event["by"].strip() and checked is not None and (
            changed in (None, "", []) or (since is not None and checked >= since)
        ):
            yield event


def trust_tier(fm: dict) -> str:
    tier = "unverified"
    for event in current_verifications(fm):
        if event["by"].startswith("human:") and event["by"][6:].strip():
            return "human-reviewed"
        tier = "machine-confirmed"
    return tier


def staleness(fm: dict, now: datetime) -> str | None:
    value = fm.get("stale_after")
    if value in (None, "", []):
        return None
    deadline = timestamp(value)
    if deadline is None:
        return "malformed"
    return "stale" if now >= deadline else "fresh"


def path_fields(fm: dict) -> Iterator[tuple[dict, str]]:
    """Yield holders of the standard path fields, retaining their original shape."""
    for key in ("resource", "computation", "superseded_by"):
        if isinstance(fm.get(key), str):
            yield fm, key
    for holder in (*pages.as_list(fm.get("sources")), fm.get("executor"), fm.get("attester")):
        if isinstance(holder, dict) and isinstance(holder.get("resource"), str):
            yield holder, "resource"


def uri_reference(value: str) -> SplitResult | None:
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme or parts.netloc or value.startswith("//"):
        return None
    return parts


def _bundle_path(root: Path, folder: Path, uri_path: str) -> Path | None:
    decoded = unquote(uri_path)
    if "\x00" in decoded or "\\" in decoded:
        return None
    # Keep the lexical path for rewriting, and also make sure symlinks stay
    # inside the bundle before any caller tests existence or reads it.
    path = Path(os.path.normpath(folder / decoded.lstrip("/")))
    if not path.is_relative_to(root):
        return None
    try:
        real = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not real.is_relative_to(root):
        return None
    for candidate in (path, real):
        if any(part.startswith(".") for part in candidate.relative_to(root).parts):
            return None
    return path


def resolve_path(root: Path, document: Path, value: str, *, legacy_field: bool = False) -> Path | None:
    """Resolve an in-bundle URI reference, including an as-yet unwritten target."""
    parts = uri_reference(value)
    if parts is None:
        return None
    root = root.resolve()
    document = root / document if not document.is_absolute() else document
    if not parts.path:
        return _bundle_path(root, document.parent, quote(document.name)) if parts.fragment else None
    absolute = parts.path.startswith("/")
    path = _bundle_path(root, root if absolute else document.parent, parts.path)
    if legacy_field and not absolute and path is not None and not path.exists():
        fallback = _bundle_path(root, root, parts.path)
        if fallback is not None and fallback.exists():
            return fallback
    return path


def replace_uri_path(parts: SplitResult, path: str) -> str:
    return urlunsplit(parts._replace(path=path))


def bundle_uri(path: Path) -> str:
    return "/" + quote(path.as_posix())


def authored_markdown(root: Path) -> Iterator[Path]:
    """Walk editable bundle Markdown, leaving custody and copied bundles alone."""
    root = root.resolve()
    excluded = {"sources", "derived", "renders", "node_modules", "__pycache__"}
    for dirname, dirs, files in os.walk(root):
        directory = Path(dirname)
        if directory != root:
            if "bagit.txt" in files or ".last-export.json" in files:
                dirs.clear()
                continue
            index = directory / "index.md"
            if "index.md" in files and not index.is_symlink():
                try:
                    metadata, _ = pages.parse(index.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    metadata = {}
                if {"okf_version", "flip", "flip_beat"} & metadata.keys():
                    dirs.clear()
                    continue
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in excluded)
        for filename in sorted(files):
            path = directory / filename
            if path.suffix == ".md" and not filename.startswith(".") and not path.is_symlink():
                yield path
