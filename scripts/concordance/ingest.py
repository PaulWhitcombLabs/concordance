"""File ingestion and exact quote attachment for Concordance.

Files are read and quotes are matched by :mod:`concordance.source_text`, the
same code the attribution check uses. The source's text is kept in source
metadata, one block per line, so quote locators can be reproduced without
maintaining a second, mutable copy of the source document.

Ledgers written before that carry no ``text_version``. Their stored text was
made by an older normalizer, so the file is read again whenever it is there.
Without the file, that text cannot confirm anything containing or next to a
digit, because the older normalizer turned raised digits into plain ones.

A passage's offsets count into the text named by ``offsets_in``: "saved_text"
(the text kept in the ledger) or "file" (the file read again).
"""
from __future__ import annotations

import re
from pathlib import Path

from . import source_text
from .ledger import LedgerError

__all__ = [
    "attach_passage",
    "find_quote",
    "ingest_file",
    "normalize",
    "verify_quote",
]


_DEFAULT_KINDS = {
    ".md": "note",
    ".txt": "note",
    ".html": "webpage",
    ".htm": "webpage",
    ".pdf": "pdf",
}

TEXT_VERSION = 2


def normalize(text: str) -> str:
    """The narrow fold the matcher uses. See :func:`source_text.fold`."""
    return source_text.fold(text)


def ingest_file(led, path, actor_id, *, kind=None, title=None) -> int:
    """Read a supported source file and add it as a ledger source."""
    origin_path = str(path)
    file_path = Path(path)
    try:
        source = source_text.load_source(file_path)
    except source_text.SourceError as exc:
        raise LedgerError(str(exc)) from exc

    return led.add_source(
        kind if kind is not None else _DEFAULT_KINDS[file_path.suffix.casefold()],
        title if title is not None else file_path.name,
        actor_id,
        content_sha256=source.sha256,
        meta={
            **source_text.stored_form(source),
            "origin_path": origin_path,
            "text_version": TEXT_VERSION,
        },
    )


def _source_payload(led, source_id) -> dict | None:
    """The source.added payload from the append-only public event log."""
    for event in reversed(led.events()):
        if event.get("event_type") != "source.added":
            continue
        payload = event.get("payload")
        if isinstance(payload, dict) and payload.get("source_id") == source_id:
            return payload
    return None


def _saved_source(led, source_id):
    """(SourceText, where its text came from) or (None, why not)."""
    payload = _source_payload(led, source_id) or {}
    meta = payload.get("meta")
    saved = source_text.from_stored(meta)
    if saved is None:
        return None, f"source {source_id} has no saved text; ingest its file"
    if meta.get("text_version") == TEXT_VERSION:
        return saved, "saved_text"
    # The older ingest_file gave a source no locator. Text saved another way
    # (a seeded ledger) was not passed through its normalizer.
    unsafe = "old_text" if not payload.get("locator") else "saved_text"

    try:
        origin = Path(meta.get("origin_path") or "")
        present = origin.is_file()
    except (OSError, TypeError, ValueError):
        present = False
    if not present:
        return saved, unsafe
    try:
        source = source_text.load_source(origin)
    except source_text.SourceError as exc:
        return None, str(exc)
    expected = payload.get("content_sha256")
    if not expected:
        return saved, unsafe
    if source.sha256 != expected:
        return None, (f"the file for source {source_id} has changed since it was "
                      "saved; ingest it again")
    return source, "file"


def _near_digit(source, match) -> bool:
    """True when a match holds a digit or sits beside one."""
    text = source.blocks[match.block_index].text
    around = text[max(0, match.start - 2):match.end + 2]
    return any(ch.isdigit() for ch in around + match.text)


def _locate(source, quote, where):
    """(match or None, its offsets, why it cannot be confirmed)."""
    matches = source_text.find_quote(source, quote)
    if where == "old_text":
        safe = [m for m in matches if not _near_digit(source, m)]
        if matches and not safe or re.search(r"\d", quote) and matches:
            return None, None, (
                "only text saved by an older version is left, and it cannot confirm "
                "words that hold or sit beside digits; restore the file or ingest it again")
        matches = safe
    if not matches:
        return None, None, None
    match = matches[0]

    def before(index):
        return sum(len(b.text) + 1 for b in source.blocks[:index])

    end_block = match.block_index if match.end_block is None else match.end_block
    return match, {"char_start": before(match.block_index) + match.start,
                   "char_end": before(end_block) + match.end,
                   "offsets_in": "file" if where == "file" else "saved_text"}, None


def find_quote(led, source_id, quote) -> dict[str, int] | None:
    """Locate a quote, on whole words, inside one block of a saved source."""
    source, where = _saved_source(led, source_id)
    if source is None:
        return None
    offsets = _locate(source, quote, where)[1]
    if offsets is None:
        return None
    return {key: offsets[key] for key in ("char_start", "char_end")}


def attach_passage(led, source_id, quote, actor_id) -> int:
    """Attach *quote* only when the saved source has those words."""
    source, where = _saved_source(led, source_id)
    if source is None:
        raise LedgerError(f"quote not checked: {where}")
    match, offsets, refusal = _locate(source, quote, where)
    if refusal:
        raise LedgerError(f"quote not checked: {refusal}")
    if match is None:
        message = f"quote not found verbatim in normalized source {source_id}"
        if source_text.find_marked_quote(source, quote):
            message += ('. Its pieces are there, but words are left out or changed; '
                        'quote each piece on its own')
        elif hint := source_text.closest(source, quote):
            if hint.differences and hint.differences[0][0] == "only capitals differ":
                message += ". Only capitals differ"
            message += f". Closest passage, a hint and not a match: {hint.passage!r}"
        if source.unread:
            message = f"quote not checked: {source.unread}; " + message
        raise LedgerError(message)
    locator = {**offsets,
               "method": "exact" if match.same_marks else "quote_marks_differ"}
    if match.continues:
        locator["number_continues"] = match.continues
    if match.notes:
        locator["notes"] = match.notes
    return led.add_passage(source_id, quote, actor_id, locator=locator)


def verify_quote(led, source_id, quote) -> bool:
    """Return whether the saved source has these words (see :func:`find_quote`)."""
    return find_quote(led, source_id, quote) is not None
