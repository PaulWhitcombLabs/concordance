"""Deterministic attribution checking against the corpus on disk.

Every attribution proposal in a ledger names a source, an author, and the text
it claims to be quoting. This module re-derives the verdict that citation
*should* carry by going back to the file the source was ingested from and
matching exactly: whitespace-normalise both sides, substring-search, read the
surrounding paragraph, and note which markdown section the match fell under.
There is no similarity scoring and no model call
anywhere in here. The corpus files and the ledger are the only inputs: this
module re-derives every verdict from scratch and has no access to any answer
key describing what it is expected to find.

Verdicts produced (a subset of the ledger's attribution verdict enum):

``confirmed``
    The quote is present in the cited source and the cited author is not
    contradicted by the names that paragraph actually credits.
``quote_not_found``
    The quote is not written in the cited source or any other. A quote edited
    with "..." or "[...]" also lands here, with its pieces in ``hint``: words
    left out can turn a sentence round, so it is never confirmed.
``wrong_source``
    The quote is absent from the cited source but present verbatim in another.
``wrong_author``
    The quote is present, the cited author is named nowhere in the paragraph
    around it, and some other author the ledger cites elsewhere *is* named there.
``wrong_locator``
    The quote is present and the author checks out, but the citation's locator
    names sections of the cited document and the quote is in none of them: right
    document, wrong page.
``opposite_sense``
    The quote is present, but the paragraph carrying it is marked ``[contested]``
    in the source document and the claim it is cited for states the affirmative
    reading without carrying that reservation.
``unverifiable_source``
    Not checked. The cited source has no readable file behind it, or the
    citation quotes nothing at all. ``reason`` says which.

Every occurrence of a quote is judged; one that passes every check is enough for
``confirmed``, and a contested occurrence elsewhere is listed in ``warnings``.

Stdlib only (Python 3.11 or newer).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import inspect
import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

from . import source_text

__all__ = ["run_checks", "check_stored", "normalize_ws", "section_containing", "document_headings",
           "LOCATOR_SEPARATOR", "main"]

# A citation's locator either points at a section of the cited document or is
# only the quoted text. The two are told apart by this separator:
#
#     "## 2. Background :: <verbatim quote>"
#
# A locator without it is read whole as the quote -- which is how citations are
# commonly written -- and asserts no section, so there is nothing for
# ``wrong_locator`` to contradict.
LOCATOR_SEPARATOR = " :: "

# Provenance marker used by the corpus documents. A paragraph that opens or ends
# with it is contested. The same token also appears inside lists of tag names
# ("[confirmed], [inferred] or [contested]"), which contest nothing.
CONTESTED_MARKER = "[contested]"

# Wording a claim uses when it carries the source's reservation forward rather
# than flattening it into support. Matched as whole words, ignoring case.
RESERVATION_MARKERS = (
    "contested",
    "disputed",
    "dispute",
    "disputes",
    "argues against",
    "argue against",
    "evidence against",
    "reservation",
    "reservations",
    "epicycles",
)
_RESERVATION = re.compile(
    r"(?<![\w-])(?:" + "|".join(RESERVATION_MARKERS) + r")(?![\w-])", re.IGNORECASE)
_CLOSING_TAG = re.compile(r"\[contested\][\s.;:!?)\]\"']*$", re.IGNORECASE)
_TAG_LIST = re.compile(r"\]\s*(?:,\s*(?:and|or)?|and|or)\s*$", re.IGNORECASE)

# A locator head that points at a page or line, or at the web, not a section.
_NOT_A_SECTION = re.compile(
    r"^(?:(?i:pp?\.|pages?|p(?=\s*\d)|paragraphs?|paras?\.?|lines?|footnotes?|notes?|"
    r"fig\.|figure|table)\s*[\dIVXLC]|(?i:https?://))")

_NAME_TOKEN = re.compile(r"[^\W\d_](?:[^\W\d_]|['\u2019\-](?=[^\W\d_]))+")

# Connectors that appear inside multi-author citation strings and are not
# names. Without this filter a two-author citation of the form "X and Y"
# contributes "and" to the author lexicon, and every paragraph containing the
# word "and" then reads as crediting a rival author. Measured against a corpus
# of real papers, "and" alone accounted for 75 spurious wrong_author matches.
_NAME_STOPWORDS = frozenset({
    "and", "et", "al", "the", "with", "for", "from", "van", "von", "der",
    "den", "del", "dos", "das", "others", "colleagues", "eds", "editor",
    "editors", "trans", "translated", "de", "da", "di", "du", "la", "le",
    "el", "bin", "ibn", "of", "in", "on", "by", "an", "ed", "jr", "sr", "dr",
    "mr", "ms", "mrs", "st", "prof", "rev", "ii", "iii", "iv",
})

# Splits a citation string into groups: semicolons, ampersands and "and".
_GROUP_SEPARATOR = re.compile(r"\s*(?:;|&|\band\b)\s*")

# A heading is compared on two exact keys -- its lowercased word/number tokens
# and its leading section number -- so "section 5", "## 5. The experiments" and
# "5.2" all resolve without any similarity scoring.
_HEADING_WORD = re.compile(r"[^\W_]+")
_LEADING_NUMBER = re.compile(
    r"^(?:#{1,6}\s*)?(?:§\s*|sections?\s+|secs?\.?\s*)?(\d+(?:\.\d+)*)\b", re.IGNORECASE)

# A locator that only points somewhere and quotes nothing.
_PLACE = r"(?:\d+(?:\.\d+)*|[IVXLC]+|[A-Z])"
_POINTER = re.compile(
    r"^(?:#{1,6}\s.*"
    r"|(?i:pp?\.?|pages?|§§?|sections?|secs?\.?|chapters?|ch\.|parts?|appendix|"
    r"paragraphs?|paras?\.?|lines?|footnotes?|notes?|fig\.|figure|table)"
    rf"\s*{_PLACE}(?:\s*[-\u2013,]\s*{_PLACE})*(?:ff?)?\.?"
    r"|\d+(?:\.\d+)*\.?)$")


def normalize_ws(text: str) -> str:
    """Collapse every whitespace run to one space. For display, not matching."""
    return " ".join(text.split())


def _heading_tokens(text: str) -> frozenset[str]:
    """The lowercased word and number tokens of a heading or a reference to one."""
    return frozenset(_HEADING_WORD.findall(source_text.fold(text).lower()))


def _leading_number(text: str) -> str:
    """'## 4.1 Question 1' -> '4.1'; 'Section 5' -> '5'; 'Appendix A' -> ''."""
    match = _LEADING_NUMBER.match(text.strip())
    return match.group(1) if match else ""


def document_headings(raw_text: str) -> list[str]:
    """Every markdown heading in *raw_text* as "## Title", in document order."""
    return [b.markup for b in source_text.from_text(raw_text).blocks if b.is_heading]


def section_containing(raw_text: str, quote: str) -> str | None:
    """The heading whose section holds the first occurrence of *quote*.

    None when the quote is absent from *raw_text*, or when it sits above the
    document's first heading.
    """
    doc = source_text.from_text(raw_text)
    matches = source_text.find_quote(doc, quote)
    if not matches:
        return None
    for block in reversed(doc.blocks[:matches[0].block_index + 1]):
        if block.is_heading:
            return block.markup
    return None


# ------------------------------------------------------------------ ledger --
#
# Reads go through ``led.events()``: the append-only log is the ledger's source
# of truth and the only public surface that carries an attribution's
# cited_locator, cited_author and meta payloads.


def _sources_from_events(events) -> dict[int, dict]:
    sources: dict[int, dict] = {}
    for ev in events:
        if ev["event_type"] != "source.added":
            continue
        payload = ev["payload"]
        meta = payload.get("meta") or {}
        sources[payload["source_id"]] = {
            "id": payload["source_id"],
            "title": payload.get("title", ""),
            "origin_path": meta.get("origin_path", ""),
            "sha256": payload.get("content_sha256") or "",
        }
    return sources


def _attributions_from_events(events) -> list[dict]:
    out = []
    for ev in events:
        if ev["event_type"] != "attribution.proposed":
            continue
        payload = ev["payload"]
        out.append({
            "attribution_id": payload["attribution_id"],
            "claim_id": payload["claim_id"],
            "cited_source_id": payload["cited_source_id"],
            "cited_verdict": payload["verdict"],
            "cited_locator": payload.get("cited_locator") or "",
            "cited_author": payload.get("cited_author") or "",
        })
    return out


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except (OSError, ValueError):
        return False


def _digest(path: Path) -> str | None:
    try:
        if path.stat().st_size > source_text.MAX_BYTES:
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, ValueError):
        return None


def _load_source(corpus_dir: Path, origin_path: str, sha256: str):
    """(SourceText or None, why not, file changed since it was saved).

    Only a file whose content is the saved content is read: the cited path under
    the corpus, the cited path as given, then a same-name file directly under
    the corpus. Anything else is not checked.
    """
    if not origin_path:
        return None, "no file is recorded for this source", False
    origin_path = str(origin_path)
    under_corpus = corpus_dir / origin_path
    cited = [p for p in dict.fromkeys((under_corpus, Path(origin_path))) if _is_file(p)]
    namesake = corpus_dir / Path(origin_path).name
    shown = origin_path[:200]
    if not sha256 and (cited or _is_file(namesake)):
        return (None, "not checked: no saved hash for this source, so no file can be "
                      f"shown to be the one cited: {shown}", False)
    if not sha256:
        return None, f"the cited file is missing: {shown}", False
    for path in dict.fromkeys((*cited, *([namesake] if _is_file(namesake) else []))):
        if _digest(path) != sha256:
            continue
        try:
            source = source_text.load_source(path)
        except source_text.SourceError as exc:
            return None, str(exc), False
        if source.sha256 != sha256:
            return None, f"not checked: the file changed while it was read: {shown}", True
        return source, None, False
    if under_corpus in cited or (cited and Path(origin_path).is_absolute()):
        return None, f"not checked: the file has changed since it was saved: {shown}", True
    missing = f"the cited file is missing: {shown}"
    if _is_file(namesake) or cited:
        missing += " (a file with the same name has different content)"
    return None, missing, False


# ------------------------------------------------------------- classifiers --


def _name_tokens(text: str) -> list[str]:
    """Name parts long enough to match on. Initials yield nothing, by design.

    Connector words are dropped: they are not names, and treating them as
    names makes every ordinary paragraph look like it credits someone else.
    """
    tokens = _NAME_TOKEN.findall(unicodedata.normalize("NFC", text or ""))
    return [tok for tok in tokens
            if tok.casefold() not in _NAME_STOPWORDS
            and (len(tok) > 2 or (tok[0].isupper() and not tok[1].isupper()))]


def _surname_tokens(author: str) -> list[str]:
    """The surname of each person named, which is what a citation credits.

    Handles "Given Surname" and "Surname, Given". Given names are dropped for
    the rival-author test because they collide with ordinary vocabulary and
    with other people; a given name on its own is not evidence that a paragraph
    credits someone.
    """
    surnames = []
    for group in _GROUP_SEPARATOR.split(author or ""):
        parts = [part for part in group.split(",") if part.strip()]
        if len(parts) == 2 and len(_name_tokens(parts[0])) == 1:
            parts = parts[:1]           # "Surname, Given"
        for part in parts:
            tokens = _name_tokens(part)
            if tokens:
                surnames.append(tokens[-1])
    return surnames


def _name_key(text: str) -> str:
    """Names match with or without their accents."""
    decomposed = unicodedata.normalize("NFD", source_text.fold(text))
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def _names_a_token(text: str, tokens) -> bool:
    haystack = _name_key(text)
    return any(re.search(rf"(?<!\w){re.escape(_name_key(tok))}(?!\w)", haystack)
               for tok in tokens)


def _author_contradicted(cited_author: str, context: str, all_authors) -> bool:
    """True when the paragraph credits someone else and not the cited author."""
    tokens = _name_tokens(cited_author)
    if not tokens:
        return False  # nothing to contradict
    if _names_a_token(context, tokens):
        return False  # the document does name them here
    own = {_name_key(tok).casefold() for tok in tokens}
    for other in all_authors:
        if other == cited_author:
            continue
        # Surnames only, and never a surname the cited author also carries --
        # a lead-author citation must not be contradicted by the multi-author
        # citation that names that same lead author alongside the co-authors.
        other_tokens = [tok for tok in _surname_tokens(other)
                        if _name_key(tok).casefold() not in own]
        if other_tokens and _names_a_token(context, other_tokens):
            return True
    return False


def _carries_reservation(claim_text: str) -> bool:
    return bool(_RESERVATION.search(claim_text or ""))


def _is_contested(text: str) -> bool:
    """A paragraph, list item, quote or table cell that opens or ends with the tag."""
    for cell in text.split(" | "):
        if cell.lstrip(" \t-*>\u2022").casefold().startswith(CONTESTED_MARKER):
            return True
        closing = _CLOSING_TAG.search(cell)
        if closing and not _TAG_LIST.search(cell[:closing.start()]):
            return True
    return False


def _split_locator(raw: str) -> tuple[str, str]:
    """Split a locator into (section reference, quote).

    Everything before the first ``LOCATOR_SEPARATOR`` is the section the
    citation points at; everything after it is the quoted text. A locator
    carrying no separator is read whole as the quote.
    """
    text = normalize_ws(raw)
    if text.endswith(LOCATOR_SEPARATOR.rstrip()):
        return text[:-len(LOCATOR_SEPARATOR.rstrip())].strip(), ""
    head, separator, tail = text.partition(LOCATOR_SEPARATOR)
    if separator:
        return head, tail
    return "", text


def _quotes_nothing(section_ref: str, quote: str, doc) -> bool:
    """True when the locator only points at a place and quotes no words."""
    if not quote or _POINTER.match(quote):
        return True
    if section_ref or doc is None:
        return False

    def key(text):
        return re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", source_text.fold(text)).casefold()

    return any(block.is_heading and key(block.text) == key(quote) for block in doc.blocks)


def _names_heading(ref_tokens, ref_number: str, heading: str) -> bool:
    """True when *heading* is one of the headings a locator reference picks out.

    Two exact tests, no scoring: the reference carries the heading's section
    number, or every token of the reference is a token of the heading (so
    "## 2. Background" picks out "## 2. Background: methods and prior work").
    """
    number = _leading_number(heading)
    if ref_number and number and ref_number == number:
        return True
    return bool(ref_tokens) and ref_tokens <= _heading_tokens(heading)


def _named_headings(section_ref: str, doc) -> list:
    ref_tokens = _heading_tokens(section_ref)
    ref_number = _leading_number(section_ref)
    return [b for b in doc.blocks
            if b.is_heading and _names_heading(ref_tokens, ref_number, b.text)]


def _enclosing(block) -> tuple:
    return block.heading_path + ((block.text,) if block.is_heading else ())


def _locator_misplaces_quote(section_ref: str, doc, block) -> bool:
    """True when the locator names sections of *doc* and the quote is in none.

    A section holds its subsections. A reference that picks out no heading of
    the document is not a section pointer at all -- a URL, a page number -- and
    asserts nothing this check can contradict, so it is left alone.
    """
    if not section_ref or not _named_headings(section_ref, doc):
        return False
    ref_tokens = _heading_tokens(section_ref)
    ref_number = _leading_number(section_ref)
    return not any(_names_heading(ref_tokens, ref_number, heading)
                   for heading in _enclosing(block))


def _section_warning(section_ref: str, quote: str, doc) -> str | None:
    """Say so when the locator points somewhere the source cannot bear out."""
    ref = section_ref or (quote if _POINTER.match(quote) else "")
    if not ref or doc is None:
        return None
    name = ref.lstrip("# ").strip()
    if not doc.structured:
        return f'section not checked: "{name}" (the saved text has no headings)'
    if _named_headings(ref, doc):
        return None
    if _NOT_A_SECTION.match(name):
        return f'page or line reference not checked: "{name}"'
    return f'the source has no section called "{name}"'


_PAGE_REF = re.compile(
    r"^(?i:pp?\.?|pages?)\s*(\d{1,6})(?:\s*[-\u2013]\s*(\d{1,6}))?(?!\d)")


def _page_problem(section_ref: str, quote: str, doc, match) -> str | None:
    """Say so when "p. 77" of a PDF is not where the words are."""
    if doc is None or doc.kind != "pdf":
        return None
    cited = _PAGE_REF.match(section_ref or (quote if _POINTER.match(quote) else ""))
    pages = [b.page for b in doc.blocks if b.page is not None]
    if not cited or not pages:
        return None
    low = int(cited.group(1))
    high = int(cited.group(2) or low)
    if high < low:              # "pp. 123-5"
        high = low
    if low > max(pages):
        return f"the PDF has no page {low}; it has {max(pages)}"
    if match is not None and not low <= match.page <= high:
        return (f"the words are on page {match.page} of the PDF, not page {low}; "
                "printed page numbers can differ from the PDF's own")
    return None


def _warn_cut_number(out: dict, match) -> None:
    out["warnings"].extend(match.notes)
    if match.continues:
        out["warnings"].append(f"the source's number continues: {match.continues}")


def _place(doc, index: int) -> dict:
    block = doc.blocks[index]
    return {"file": None if doc.path is None else str(doc.path),
            "heading": " > ".join(_enclosing(block)) or None,
            "page": block.page}


def _hint(doc, quote: str) -> dict | None:
    hint = source_text.closest(doc, quote)
    if hint is None:
        return None
    return {**_place(doc, hint.block_index), "passage": hint.passage,
            "differences": [
                {"change": op, "in_quote": mine, "in_source": theirs}
                for op, mine, theirs in hint.differences],
            "note": "a hint, not a match"}


def _not_checked(reason: str | None = None) -> dict:
    return {"detected_verdict": "unverifiable_source", "found_in": None,
            "context": None, "marks_differ": False, "hint": None, "reason": reason,
            "all_failures": ["unverifiable_source"], "source_changed": False,
            "file_read": None, "warnings": [], "occurrences": []}


def _classify(att: dict, loaded: dict, all_authors, claim_text: str) -> dict:
    """The verdict for one attribution, with what was seen while reaching it."""
    out = _not_checked()
    section_ref, quote = _split_locator(att["cited_locator"])
    doc, why, changed = loaded.get(att["cited_source_id"],
                                   (None, "the cited source is not in the ledger", False))
    out["source_changed"] = changed
    out["file_read"] = None if doc is None else str(doc.path)
    warning = _section_warning(section_ref, quote, doc)
    # a page of a PDF whose pages are known is checked, further down
    if (warning and warning.startswith("page or line reference") and doc is not None
            and doc.kind == "pdf" and _PAGE_REF.match(section_ref or quote)):
        warning = None
    if warning:
        out["warnings"].append(warning)
    if changed:
        out["warnings"].append("the source file changed since it was saved")
    if _quotes_nothing(section_ref, quote, doc):
        out["reason"] = "no quote given"
        return out
    if doc is None:
        out["reason"] = why
        return out
    section_problem = out["warnings"][0] if warning and warning.startswith(
        "the source has no section") else None
    if problem := _page_problem(section_ref, quote, doc, None):
        out["warnings"].append(problem)
        section_problem = problem
    if source_text.too_many_pieces(quote):
        out["reason"] = (f"not checked: an edited quote may have at most "
                         f"{source_text.MAX_PIECES} pieces")
        return out
    if len(source_text.fold(quote).split()) < 3:
        short = "short quote"
    else:
        short = None

    def judged(verdict, failures=None):
        out["detected_verdict"] = verdict
        out["all_failures"] = (failures if failures is not None
                               else [] if verdict == "confirmed" else [verdict])
        return out

    matches = source_text.find_quote(doc, quote)
    if matches:
        if short:
            out["warnings"].append(short)
        if not doc.structured:
            out.update(found_in=_place(doc, matches[0].block_index),
                       context=matches[0].context,
                       marks_differ=not matches[0].same_marks,
                       reason="the words are in the saved text, but it has no paragraphs "
                              "or headings, so author, section and sense were not "
                              "checked; ingest the file again")
            return judged("unverifiable_source")
        checked = []
        for match in matches:
            block = doc.blocks[match.block_index]
            if match.end_block is not None:         # across a page break
                block = source_text.Block(
                    block.text + " " + doc.blocks[match.end_block].text,
                    block.heading_path, block.is_heading, block.page)
            failures = []
            if _is_contested(block.text) and not _carries_reservation(claim_text):
                failures.append("opposite_sense")
            if _author_contradicted(att["cited_author"], block.text, all_authors):
                failures.append("wrong_author")
            if _locator_misplaces_quote(section_ref, doc, block):
                failures.append("wrong_locator")
            checked.append((match, failures))
            out["occurrences"].append(
                {**_place(doc, match.block_index), "failures": failures})
        match, failures = min(
            checked, key=lambda item: (len(item[1]), bool(item[0].notes), not item[0].same_marks))
        out.update(found_in=_place(doc, match.block_index), context=match.context,
                   marks_differ=not match.same_marks, reason=section_problem)
        _warn_cut_number(out, match)
        problem = _page_problem(section_ref, quote, doc, match)
        if problem and problem not in out["warnings"]:
            out["warnings"].append(problem)
            out["reason"] = problem
        for other, _failures in checked:
            if other is not match and _is_contested(doc.blocks[other.block_index].text):
                where = _place(doc, other.block_index)["heading"] or "no heading"
                out["warnings"].append(f"also appears in a [contested] paragraph ({where})")
        return judged(failures[0] if failures else "confirmed", failures)

    marked = source_text.find_marked_quote(doc, quote)
    if marked:
        out.update(found_in=_place(doc, marked.block_index), context=marked.context,
                   marks_differ=not all(p.same_marks for p in marked.pieces),
                   reason="edited quote: each piece is in the source, but words were "
                          "left out or changed, so a person must check it",
                   hint={"pieces": [p.text for p in marked.pieces],
                         "omitted": marked.omitted, "note": "a hint, not a match"})
        return judged("quote_not_found")

    if doc.unread:
        out["reason"] = f"not checked: {doc.unread}"
        return judged("unverifiable_source")

    others = [(sid, item) for sid, item in loaded.items() if sid != att["cited_source_id"]]
    for _sid, (other, _why, other_changed) in others:
        found = source_text.find_quote(other, quote) if other is not None else []
        if found:
            if short:
                out["warnings"].append(short)
            if other_changed:
                out["warnings"].append("the file it was found in changed since it was saved")
            out.update(found_in=_place(other, found[0].block_index),
                       context=found[0].context, marks_differ=not found[0].same_marks)
            _warn_cut_number(out, found[0])
            return judged("wrong_source")

    out["hint"] = _hint(doc, quote)
    if out["hint"] and any(d["change"] == "only capitals differ"
                           for d in out["hint"]["differences"]):
        out["hint"]["note"] = "only capitals differ; a hint, not a match"
    for _sid, (other, _why, _changed) in others:
        if out["hint"] is None and other is not None:
            out["hint"] = _hint(other, quote)
    unread = [why for _sid, (other, why, _changed) in others if other is None]
    if unread:
        out["reason"] = "other sources not searched: " + "; ".join(unread)
    return judged("quote_not_found")


# -------------------------------------------------------------------- API --


def _judge_all(led, attributions: list[dict], loaded: dict) -> list[dict]:
    """The one judging pass shared by the file check and the stored-text check."""
    # The author lexicon is exactly the set of names this ledger cites; a name
    # nobody cites cannot be the person a paragraph credits "instead".
    all_authors = sorted({a["cited_author"] for a in
                          _attributions_from_events(led.events("attribution.proposed"))
                          if a["cited_author"].strip()})
    results = []
    for att in attributions:
        claim_text = ""
        try:
            claim_text = led.get_claim(att["claim_id"])["text"]
            judged = _classify(att, loaded, all_authors, claim_text)
        except Exception as exc:        # one bad entry never stops the rest
            judged = _not_checked(f"not checked: {type(exc).__name__} while judging")
        results.append({
            "attribution_id": att["attribution_id"],
            "label_guess": claim_text,
            "cited_verdict": att["cited_verdict"],
            **judged,
        })
    return results


def check_stored(led, attribution_row) -> dict:
    """Judge one attribution against the text saved in the ledger; no files.

    *attribution_row* is a row or dict of the ``attribution`` table (or the
    payload of its ``attribution.proposed`` event). Returns the same keys as one
    :func:`run_checks` result; ``file_read`` is None and ``source_changed``
    False because no file is looked at.
    """
    row = dict(attribution_row)
    att = {
        "attribution_id": row.get("attribution_id", row.get("id")),
        "claim_id": row["claim_id"],
        "cited_source_id": row["cited_source_id"],
        "cited_verdict": row.get("cited_verdict", row.get("verdict")),
        "cited_locator": row.get("cited_locator") or "",
        "cited_author": row.get("cited_author") or "",
    }
    loaded = {
        sid: (doc, None if doc is not None else "no text is saved for this source", False)
        for sid, doc in led.saved_sources().items()
    }
    result = _judge_all(led, [att], loaded)[0]
    result["file_read"] = None
    return result


def _check_ledger(led, corpus_dir) -> tuple[list[dict], int]:
    """(one result per attribution, number of sources whose file changed)."""
    corpus_dir = Path(corpus_dir)
    events = led.events()
    loaded = {sid: _load_source(corpus_dir, src["origin_path"], src["sha256"])
              for sid, src in _sources_from_events(events).items()}

    results = _judge_all(led, _attributions_from_events(events), loaded)
    return results, sum(changed for _doc, _why, changed in loaded.values())


def run_checks(led, corpus_dir) -> list[dict]:
    """Re-derive the correct verdict for every attribution proposal in *led*.

    Returns one dict per attribution, in ledger order, with keys
    ``attribution_id``, ``label_guess`` (the claim's text), ``detected_verdict``
    and ``cited_verdict``, plus ``found_in`` (file, heading, page), ``context``
    (whole sentence), ``marks_differ``, ``hint``, ``reason``, ``all_failures``,
    ``source_changed``, ``file_read``, ``warnings`` and ``occurrences``.
    """
    return _check_ledger(led, corpus_dir)[0]


# -------------------------------------------------------------------- CLI --


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 run.py check",
        description="Verify ledger attributions against the corpus files on disk.")
    parser.add_argument("--db", required=True, help="path to the ledger SQLite file")
    parser.add_argument("--corpus", required=True, help="directory holding the source files")
    parser.add_argument("--json", action="store_true",
                        help="also dump every result as JSON on stdout")
    args = parser.parse_args(argv)

    from concordance.ledger import Ledger, LedgerError

    # check only reads. Ledger.open creates a missing file, so a mistyped path
    # would otherwise leave an empty ledger behind and report a clean pass.
    if not Path(args.db).is_file():
        print(f"FAIL: ledger not found: {args.db}", file=sys.stderr)
        return 2
    if not Path(args.corpus).is_dir():
        print(f"FAIL: corpus directory not found: {args.corpus}", file=sys.stderr)
        return 2

    if Path(args.db).stat().st_size == 0:
        print(f"FAIL: not a ledger, the file is empty: {_printable(args.db)}",
              file=sys.stderr)
        return 2
    keep = ({"create": False}
            if "create" in inspect.signature(Ledger.open).parameters else {})
    try:
        led = Ledger.open(args.db, **keep)
        try:
            results, changed = _check_ledger(led, args.corpus)
        finally:
            led.close()
    except (sqlite3.Error, LedgerError) as exc:
        print(f"FAIL: cannot read ledger {_printable(args.db)}: {_printable(str(exc))}",
              file=sys.stderr)
        return 2

    mismatches = [r for r in results if r["detected_verdict"] != r["cited_verdict"]]
    for r in mismatches:
        print(f"MISMATCH attribution={r['attribution_id']} "
              f"cited={r['cited_verdict']} detected={r['detected_verdict']} "
              f"claim={_snip(r['label_guess'])}")
    for r in results:
        notes = list(dict.fromkeys(([r["reason"]] if r["reason"] else []) + r["warnings"]))
        if r["marks_differ"]:
            notes.append("same words, different spacing or marks")
        if notes:
            print(f"NOTE attribution={r['attribution_id']} {_printable('; '.join(notes))}")
    if args.json:
        dumped = json.dumps(results, indent=2, ensure_ascii=False)
        # json leaves C1 and direction controls raw; write them as \uXXXX.
        print("".join(json.dumps(c)[1:-1] if c != "\n" and _is_control(c) else c
                      for c in dumped))
    absent = [str(r["attribution_id"]) for r in results
              if any("no section called" in w for w in r["warnings"])]
    if absent:
        print(f"NOTE cited section not found n={len(absent)} "
              f"attributions={','.join(absent)}")
    unconfirmed = [str(r["attribution_id"]) for r in results
                   if r["detected_verdict"] != "confirmed"]
    print(f"NOT CONFIRMED n={len(unconfirmed)} attributions={','.join(unconfirmed) or 'none'}")
    not_checked = sum(r["detected_verdict"] == "unverifiable_source" for r in results)
    print(f"CHECKED n={len(results)} mismatches={len(mismatches)} "
          f"not_checked={not_checked} changed={changed}")
    return 0


def _is_control(char: str) -> bool:
    return unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp")


def _printable(text: str) -> str:
    """Show control characters as escapes so a source cannot drive the terminal."""
    return "".join(c.encode("unicode_escape").decode("ascii") if _is_control(c) else c
                   for c in str(text))


def _snip(text: str, limit: int = 90) -> str:
    text = _printable(normalize_ws(str(text)))
    return text if len(text) <= limit else text[:limit - 1] + "…"


if __name__ == "__main__":
    sys.exit(main())
