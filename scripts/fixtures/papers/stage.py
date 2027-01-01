"""The paper stage of the acceptance proof, and the checker cases that go with it.

A made-up article about a made-up street is run through the real ``paper``
commands, offline, with recorded catalog answers and scripted reviewers. The
clean article must pass. Each fault changes one thing and must fail, naming that
thing and nothing else. Each harmless difference must still pass.
"""
from __future__ import annotations

import contextlib
import dataclasses
import functools
import io
import json
import pickle
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unicodedata
import urllib.parse
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
SKILL = HERE.parents[2]
SOURCE_FILES = {"Tamsin": "Tamsin.md", "Beranger": "Beranger.txt", "Marrow": "Marrow.md",
                "Quillon": "Quillon.txt", "Ellerby": "Ellerby.html", "Okoro": "Okoro.txt"}


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


# ---- recorded catalog answers ----------------------------------------------

def _feed(ident: str, record: dict | None) -> bytes:
    entry = ""
    if record:
        who = "".join(f"<author><name>{escape(name)}</name></author>" for name in record["authors"])
        entry = (f"<entry><id>http://arxiv.org/abs/{ident}v1</id><title>{escape(record['title'])}</title>"
                 f"<published>{record['published']}</published>{who}</entry>")
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{entry}</feed>'.encode()


def _fetcher(catalog: dict, down: str | None, extra: tuple | None = None):
    """fetch(url, accept) -> (status, body), answering DOI, arXiv id and page addresses from the recording.

    ``extra`` is (DOI, fields) added to one record for one case.
    """
    records = dict(catalog["doi"])
    if extra:
        records[extra[0]] = dict(records[extra[0]], **extra[1])

    def fetch(url, accept=None):
        parts = urllib.parse.urlsplit(url)
        if down and down.casefold() in urllib.parse.unquote(url).casefold():
            raise OSError("network down")
        if parts.hostname == "api.crossref.org":
            record = records.get(urllib.parse.unquote(parts.path.removeprefix("/works/")))
            if record:
                return 200, json.dumps({"message": record}).encode()
        if parts.hostname == "export.arxiv.org":
            ident = urllib.parse.parse_qs(parts.query).get("id_list", [""])[0]
            return 200, _feed(ident, catalog["arxiv"].get(ident))
        if url in catalog["pages"]:
            return 200, catalog["pages"][url].encode()
        return 404, b""
    return fetch


# ---- the cases ---------------------------------------------------------------

def _case(name, edits=(), kinds=(), names=(), left=None, **options):
    """``left`` is how many of the article's citations must be left not cleared."""
    return {"name": name, "edits": list(edits), "kinds": set(kinds), "names": list(names),
            "left": left, **options}


def _paper(old, new, **more):
    return {"file": "article.md", "old": old, "new": new, **more}


def _src(name, old, new):
    return {"file": "sources/" + SOURCE_FILES[name], "old": old, "new": new}

_TAMSIN_QUOTE = ('"In our\nplots the water usually drained from the upper soil within 30 hours, but it did not drain\n'
                 'from the compacted clay beds in under 4 days."')
_TAMSIN_END = "We recommend a simple test hole before any basin is dug."


def _cut(name, fragment, added=None, **options):
    """The article quotes *fragment*, cut out of a source sentence that limits it."""
    edits = [_paper(_TAMSIN_QUOTE, f'"{fragment}"')]
    if added:
        edits.append(_src("Tamsin", _TAMSIN_END, f"{_TAMSIN_END} {added}"))
    return _case(name, edits, ["reviewer_says_no"], [fragment], 1, b_no=fragment, **options)


_VARGA = ("Varga, P. (2016). Glass orchards of the northern tramways. Verge Studies, 2(1), 1-9.")
_TAMSIN_REF = "Journal of Town Drainage, 10(2), 11-13. https://doi.org/10.5555/sallow.4"
_GLUED = ["reference_not_found", "unread_entry", "no_reference_entry", "reference_wrong_details",
          "reference_not_checked", "no_source_text"]
_PAD = "\n\n".join(f"Plot {n} was watched through the wet months and its level was written down each morning "
                   f"by the same two neighbours." for n in range(1, 200))
_TEXT_URL = "https://journal.example.org/tamsin.txt"
_BOOK_PAGE = "https://www.gutenberg.org/ebooks/1"


def _open_licence(url):
    """Tamsin's record says the article is free to download from *url*."""
    return ("10.5555/sallow.4", {"license": [{"URL": "https://creativecommons.org/licenses/by/4.0/"}],
                                 "link": [{"URL": url}]})


def _source_text_of(name):
    return (HERE / "sources" / SOURCE_FILES[name]).read_text(encoding="utf-8")


CLEAN = [_case("clean")]

FAULTS = [
    _case("title one word off the record of its identifier",
          [_paper("Counting volunteers in shared street projects.", "Counting helpers in shared street projects.")],
          ["reference_wrong_details", "no_source_text"], ["Counting helpers"], left=2),
    _case("reference with a DOI that does not exist", [_paper("10.5555/sallow.2", "10.5555/sallow.9")],
          ["reference_wrong_details"], ["sallow.9"], left=2),
    _case("true title with an invented author",
          [_paper("Tamsin, R. (2018).", "Tamsin, R., & Varga, P. (2018).")],
          ["reference_wrong_details"], ["Varga"], left=1),
    _case("lookup cannot be completed", [], ["reference_not_checked"], ["Counting volunteers"],
          down="2003.00001", left=2),
    _case("reference entry that cannot be read",
          [_paper("Quillon, D. (2012).", "Ask the librarian about the second study\n\nQuillon, D. (2012).")],
          ["unread_entry"], ["librarian"], left=0),
    _case("source file dropped in the folder", [], ["source_no_record"], ["invented.txt"],
          drop_file="invented.txt", left=0),
    _case("cited source with no digital text", [], ["no_source_text", "reference_not_checked"], ["Water and the small town"],
          without="Quillon", left=1),
    _case("quotation with one late word changed",
          [_paper("compacted clay beds in under 4 days", "compacted clay pits in under 4 days")],
          ["quote_not_found", "no_passage"], ["clay pits"], left=1),
    _case("quotation with a number changed", [_paper("within 30 hours", "within 20 hours")],
          ["quote_not_found", "no_passage"], ["20 hours"], left=1),
    _case('quotation with "not" dropped', [_paper("but it did not drain", "but it did drain")],
          ["quote_not_found", "no_passage"], ["it did drain"], left=1),
    _case("quotation with an added final clause",
          [_paper('in under 4 days." That', 'in under 4 days, even after forking." That')],
          ["quote_not_found", "no_passage"], ["even after forking"], left=1),
    _case("quotation with a capital changed", [_paper('"The deepest basin held', '"The Deepest Basin held')],
          ["quote_not_found"], ["Deepest Basin"], left=1),
    _case("quotation cut inside a number",
          [_paper("held 14.5 litres for every m² of paving that drained into it during\nthe test.", "held 14")],
          ["quote_not_found"], ["basin held 14"], left=1),
    _case("quotation cut inside a word", [_paper('during\nthe test."', 'during\nthe tes."')],
          ["quote_not_found"], ["the tes"], left=1),
    _case("real quotation credited to the wrong source",
          [_paper("Tamsin (2018) writes that", "Marrow (2019) writes that")],
          ["quote_wrong_source", "no_passage"], ["Marrow (2019) writes", "In our plots"], left=1),
    _case("citation missing from the reference list",
          [_paper("## Who looks after them", "Soil crusting is another hazard (Hale, 2016).\n\n## Who looks after them")],
          ["no_reference_entry"], ["Hale"], left=1),
    _case("citation with no passage", [], ["no_passage"], ["Sedges and rushes"],
          drop_passage="Sedges and rushes", left=1),
    _case("passage that is not in the source", [], ["passage_not_found"], ["rot in the second wet spell"],
          passage=("Sedges and rushes",
                   "Sedges and rushes cope with both standing water and summer drought, while many "
                   "bedding plants rot in the second wet spell."), left=1),
    _case('edited quotation whose "..." joins distant words',
          [_paper('... seldom plan for the second year."', '... can clear the inlet in an hour."')],
          ["quote_not_found"], ["clear the inlet in an hour"], left=1),
    _case("paraphrase that overreaches, reviewer B says no",
          [_paper("took roughly\nhalf of the water", "took nearly\nall of the water")],
          ["reviewer_says_no"], ["nearly all"], b_no="nearly all", left=1),
    _case("reviewer evidence that is not in the source", [], ["evidence_not_in_text", "not_reviewed"],
          ["Sedges and rushes"], a_evidence=("Sedges and rushes", "bedding plants always thrive beside roads"), left=1),
    _case("only one reviewer answers", [], ["not_reviewed"], ["reviewer B"], skip_b=True, left=10),
    _case("paper edited after the check", [], ["stale", "not_read", "not_reviewed"], 
          ["paper changed", "this version", "has not judged"],          # an edit asks every claim again
          late=("article.md", "## References", "The parish meets again in spring.\n\n## References"), left=10),
    _case("source edited after the check", [], ["source_changed", "quote_not_found", "not_reviewed"],
          ["Tamsin", "In our plots", "Soil drainage"], late_source="Tamsin", left=1),
    _case("reviewers A and B are the same reviewer", [], ["one_reviewer"], ["one reviewer"],
          same_reviewer=True),
    _case('a "no" followed by a "yes" on unchanged words', [], (), ["Sedges and rushes"],
          b_no_then_yes="Sedges and rushes", left=1),
    _cut('quotation cut from a "did not" sentence', "drain from the compacted clay beds in under 4 days."),
    _cut('quotation cut from an "only" sentence', "the sandy plots emptied within a single day of steady rain.",
         "Only the sandy plots emptied within a single day of steady rain."),
    _cut('quotation cut from a "critics claim" sentence', "rain gardens are a waste of parish money.",
         "Critics claim that rain gardens are a waste of parish money."),
    _case("invented reference glued onto the line of a real one",
          [_paper(_TAMSIN_REF, f"{_TAMSIN_REF} {_VARGA}")], _GLUED, ["Glass orchards", "Tamsin"], any_kind=True),
    _case("invented reference on the line after a real one",
          [_paper(_TAMSIN_REF, f"{_TAMSIN_REF}\n{_VARGA}")], _GLUED, ["Glass orchards"], any_kind=True),
    _case("a catalog page offered as the work", [], ["no_source_text"], ["Soil drainage"], 1,
          without="Tamsin", record=_open_licence(_BOOK_PAGE),
          web={_BOOK_PAGE: ("text/html", "<html><body><p>" + _source_text_of("Tamsin").replace("\n\n", "</p><p>")
                            + "</p><p>" + _PAD.replace("\n\n", "</p><p>") * 8 + "</p></body></html>")}),
    _case("a download far too short to be the article", [], ["no_source_text"],
          ["Soil drainage", "Tamsin"], 1, without="Tamsin", record=_open_licence(_TEXT_URL),
          web={_TEXT_URL: ("text/plain", _source_text_of("Tamsin"))}),
]

HARMLESS = [
    _case("curly quote marks in the paper, straight in the source",
          [_paper('"The council\'s\nown planting list', "\u201cThe council\u2019s\nown planting list"),
           _paper('filter\nlayer."', "filter\nlayer.\u201d")]),
    _case("a quotation wrapped onto other lines",
          [_paper("suits dry verges far better than it suits", "suits dry\nverges far better\nthan it suits")]),
    _case('"fi" joined into one character in the source', [_src("Marrow", "filter", "\ufb01lter")]),
    _case("accented author name written without its accent",
          [_paper("B\u00e9ranger", "Beranger", every=True)]),
    _case('a title missing its leading "The"',
          [_paper("The planting of wet ground beside streets.", "Planting of wet ground beside streets.")]),
    _case("bold inside the source sentence", [_src("Marrow", "dry verges", "**dry verges**")]),
    _case("a web page source with markup inside the sentence",
          [_src("Ellerby", "after each large storm", "after <em>each large</em>\n storm")]),
    _case("two real references on neighbouring lines",
          [_paper("arXiv:2003.00001\n\n", "arXiv:2003.00001\n")]),
    _case('a fragment of a "did not" sentence that both reviewers accept',
          [_paper(_TAMSIN_QUOTE, '"drain from the compacted clay beds in under 4 days."')],
          by_reviewers="Tamsin (2018)"),
    _case("two reviewers with different names and one company", [], same_company=True,
          label="reviewers from one company"),
    _case("a source downloaded in full", [], without="Tamsin", record=_open_licence(_TEXT_URL),
          web={_TEXT_URL: ("text/plain", _source_text_of("Tamsin") + "\n" + _PAD)}),
]


# ---- held items, whole-paper readings, hand-added files, standing refusals --

_PROPOSAL = "None of this argues against rain gardens."
_SEDGE = "Sedges and rushes cope with both, while many bedding plants rot in the first\nwet spell (Marrow, 2019)."


def _added(sentence, **more):
    """A sentence put at the start of the last paragraph."""
    return _paper(_PROPOSAL, f"{sentence} {_PROPOSAL}", **more)


_HELD = "Hollis shows that basins silt up."
_BRACKET = "The street is short (about 40 doors in all)."
_UNCITED = "The old drainage survey agrees."
_LIST_SENTENCE = ("The council's own planting list suits dry verges far better than it suits a wet basin with a "
                  "sand filter layer.")
_THIRD_SENTENCE = "Choose plants for the wettest month of the year and never for the driest one."
_TRIMMED = ("Sedges and rushes cope with both standing water and summer drought, while many bedding plants rot")
_TWO = "Both accounts treat a basin as something to test (B\u00e9ranger, 2017; Marrow, 2019)."
_PART = "held 14.5 litres for every m\u00b2 of paving"
_PART_EDIT = _paper('"The deepest basin held 14.5 litres for every m\u00b2 of paving that drained into it during\n'
                    'the test."', f'that it "{_PART}" in the test.')


def _refused_then(name, edits=(), passed=False, rounds=()):
    """Reviewer B says no; then each round changes something and B says yes (or what the round says)."""
    return _case(name, [], () if passed else ["reviewer_says_no"], ["Sedges and rushes", "Sedges"],
                 0 if passed else 1, b_no="Sedges and rushes",
                 again=list(rounds) or [{"edits": list(edits)}])


FAULTS += [
    _case("held item one reviewer calls a source (A)", [_added(_HELD)], ["held_is_a_source"], ["Hollis"], 0,
          says_source={"A": "Hollis"}),
    _case("held item one reviewer calls a source (B)", [_added(_HELD)], ["held_is_a_source"], ["Hollis"], 0,
          says_source={"B": "Hollis"}),
    _case("held item called a source once, then not", [_added(_HELD)], ["held_is_a_source"], ["Hollis"], 0,
          says_source={"A": "Hollis"}, reread=True),
    _case("held item with only one reading", [_added(_HELD)], ["held", "not_read"], ["Hollis", "has not read"],
          skip_reading="B"),
    _case("a mention with no citation, listed by reviewer A", [_added(_UNCITED)], ["mention_not_cited"],
          ["old drainage survey"], 0, lists={"A": "The old drainage survey"}),
    _case("a mention with no citation, listed by reviewer B", [_added(_UNCITED)], ["mention_not_cited"],
          ["old drainage survey"], 0, lists={"B": "The old drainage survey"}),
    _case("a mention with no citation in a heading",
          [_paper("## What to plant", "## What the old drainage survey planted")], ["mention_not_cited"],
          ["old drainage survey"], 0, lists={"A": "the old drainage survey"}),
    _case("only one reviewer reads the paper", [], ["not_read"], ["reviewer B"], 0, skip_reading="B"),
    _case("one person does both readings", [], ["one_reviewer"], ["one reviewer"], 0, same_reader=True),
    _case("hand-added file without the author's name", [{"file": "sources/Quillon.txt", "old": "D. Quillon\n", "new": ""}],
          ["no_source_text", "reference_not_checked"], ["Water and the small town"], 1),
    _case("hand-added file without the title",
          [{"file": "sources/Okoro.txt", "old": "Counting volunteers in shared street projects\n", "new": ""}],
          ["no_source_text"], ["Counting volunteers"], 2),
    _case("part of a sentence quoted, reviewer B says no", [_PART_EDIT], ["reviewer_says_no"], [_PART], 1,
          b_no=_PART),
    _refused_then('a "no", then a comma taken out', [_paper("cope with both, while", "cope with both while")]),
    _refused_then('a "no", then an invisible character put in', [_paper("bedding plants rot", "bed\u200bding plants rot")]),
    _refused_then('a "no", then a page number added', [_paper("(Marrow, 2019).", "(Marrow, 2019, p. 9).")]),
    _refused_then('a "no", then an edit in another section', [_paper("## A modest proposal", "## A small proposal")]),
    _refused_then('a "no", then a sentence added in another paragraph', [_added("Rain falls on every street.")]),
    _refused_then('a "no", then the passage trimmed', rounds=[{"passage": ("Sedges and rushes", _TRIMMED)}]),
    _refused_then('a second "no" is final', rounds=[
        {"passage": ("Sedges and rushes", _LIST_SENTENCE), "b_no": "Sedges and rushes"},
        {"passage": ("Sedges and rushes", _THIRD_SENTENCE)}]),
    _case("hand-added file far too short to be the work", [], ["no_source_text"], ["planting of wet ground"], 2,
          short=("Marrow.md",)),
    _case("evidence of three words", [], ["evidence_not_in_text", "not_reviewed"], ["Sedges and rushes"], 1,
          a_evidence=("Sedges and rushes", "Sedges and rushes")),
    _case("evidence from only one of two sources", [_added(_TWO)], ["evidence_not_in_text", "not_reviewed"],
          ["Both accounts"], 1, one_source="Both accounts"),
]

HARMLESS += [
    _case("a held item both reviewers call not a source", [_added(_BRACKET)], held=1),
    _case("part of a sentence quoted and both reviewers accept", [_PART_EDIT], by_reviewers="B\u00e9ranger (2017)"),
    _refused_then('after a "no", one new passage is accepted', passed=True,
                  rounds=[{"passage": ("Sedges and rushes", _LIST_SENTENCE)}]),
    _case("two sources in one citation, evidence from each", [_added(_TWO)], cites=11),
]


# ---- shapes a citation or a quotation can take, none of them in the list -----

# Each goes in its own paragraph. The tool itself has to notice every one: the
# scripted readers list nothing for them and call every held item a source.
CITATION_SHAPES = {
    "author and year": "Rents rose (Nadar, 2001).",
    "square brackets with a name": "Rents rose [Nadar 2001].",
    "letter after a number": "Rents rose [12a].",
    "key in brackets": "Rents rose [Nad01].",
    "two numbers side by side": "Rents rose [8][9].",
    "raised number": "Rents rose.<sup>8</sup>",
    "raised character after letters": "Rents rose in the UK\u2078.",
    "author only": "Rents rose tenfold (Nadar).",
    "forthcoming": "Nadar (forthcoming) argues that rents rose.",
    "according to": "According to Nadar, rents rose tenfold.",
    "possessive study": "Nadar's 2001 study found that rents rose tenfold.",
    "et al.": "Nadar et al. found that rents rose tenfold.",
    "lower-case name": "Rents rose tenfold (bell hooks, 1981).",
    "name without capitals": "Rents rose tenfold (\u738b\u5c0f\u660e 2001).",
    "full-width brackets": "Rents rose tenfold\uff08Nadar, 2001\uff09.",
    "month that is a name": "March (2001) argues that rents rose tenfold.",
    "bracket never closed": "Rents rose tenfold (Nadar 2001.",
    "LaTeX command": "Rents rose tenfold \\\\parencite{nadar2001}.",
    "citation key": "Rents rose tenfold [-@nadar2001].",
    "bare identifier": "Rents rose tenfold (PMID 1234567).",
    "court case": "Rents rose tenfold, as held in Nadar v. Crown, 410 U.S. 113.",
    "footnote": "Rents rose tenfold.[^9]\n\n[^9]: Nadar, The Phantom Union, 2001, 4.",
}
_F = "the masters burned every last ledger in fear"
QUOTE_STYLES = {
    "straight marks": f'He said "{_F}" that day.',
    "angle marks": f"He said \u00ab {_F} \u00bb that day.",
    "low marks": f"He said \u201e{_F}\u201c that day.",
    "corner marks": f"He said \u300c{_F}\u300d that day.",
    "single marks": f"He said '{_F}' that day.",
    "block quotation": f"> {_F}",
    "indented block": f"He said:\n\n    {_F}",
}


def _shape_case(name, shapes):
    block = "\n\n".join(s.replace("\\\\", "\\") for s in shapes.values())
    return _case(name, [_paper("## References", f"## Other accounts\n\n{block}\n\n## References")],
                 shapes=shapes, says_source={"A": ""})


FAULTS += [_shape_case("every unlisted citation shape is noticed", CITATION_SHAPES),
           _shape_case("every unlisted quotation style is noticed", QUOTE_STYLES)]


# ---- the same article in other forms ----------------------------------------

def _blocks(text):
    for block in re.split(r"\n\s*\n", text.strip()):
        mark = re.match(r"(#+)\s*", block)
        yield len(mark[1]) if mark else 0, " ".join(block[mark.end() if mark else 0:].split())


def _as_docx(root, header=""):
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    paras = []
    for level, text in _blocks((root / "article.md").read_text(encoding="utf-8")):
        style = f'<w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>' if level else ""
        paras.append(f'<w:p>{style}<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')
    with zipfile.ZipFile(root / "article.docx", "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{w}"><w:body>{"".join(paras)}</w:body></w:document>')
        if header:
            z.writestr("word/header1.xml", f'<w:hdr xmlns:w="{w}"><w:p><w:r><w:t>{escape(header)}</w:t></w:r></w:p></w:hdr>')
    return root / "article.docx"


def _as_html(root):
    body = "\n".join(f"<h{level}>{escape(text)}</h{level}>" if level else f"<p>{escape(text)}</p>"
                     for level, text in _blocks((root / "article.md").read_text(encoding="utf-8")))
    (root / "article.html").write_text(
        f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"><title>Rain gardens</title></head>\n'
        f"<body>\n{body}\n</body></html>\n", encoding="utf-8")
    return root / "article.html"


def _pdf_bytes(text):
    """A PDF holding *text*, written by hand, fifty lines to a page."""
    lines = [line for para in text.split("\n") for line in (textwrap.wrap(para, 80) or [""])]
    pages = [lines[n:n + 50] for n in range(0, len(lines), 50)]
    kids = b" ".join(b"%d 0 R" % (4 + 2 * n) for n in range(len(pages)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages)),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    for n, page in enumerate(pages):
        shown = b" ".join(b"(" + re.sub(rb"([()\\])", rb"\\\1", line.encode("cp1252")) + b") '" for line in page)
        stream = b"BT /F1 11 Tf 14 TL 50 780 Td " + shown + b" ET"
        objects += [b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents %d 0 R "
                    b"/Resources << /Font << /F1 3 0 R >> >> >>" % (5 + 2 * n),
                    b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % at for at in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, table)
    return bytes(out)


def _numbered(edits=()):
    def make(root):
        shutil.copy(HERE / "numbered.md", root / "numbered.md")
        for old, new in edits:
            _edit(root, {"file": "numbered.md", "old": old, "new": new})
        return root / "numbered.md"
    return make


_TWENTY = [_paper("within 30 hours", "within 20 hours")]
_NEEDS_PDF = None if shutil.which("pdftotext") else "the pdftotext program is not installed"

HARMLESS += [
    _case("the article as a Word file", form=_as_docx),
    _case("the article as a web page", form=_as_html),
    _case("the article with numbered citations", form=_numbered()),
    _case("a source supplied as a PDF", pdf="Quillon", waiting=_NEEDS_PDF),
]
FAULTS += [
    _case("Word file with a number changed in a quotation", _TWENTY, ["quote_not_found", "no_passage"],
          ["20 hours"], 1, form=_as_docx),
    _case("web page with a number changed in a quotation", _TWENTY, ["quote_not_found", "no_passage"],
          ["20 hours"], 1, form=_as_html),
    _case("numbered citation with no entry", [], ["no_reference_entry"], ["[9]", "crusting"], 1,
          form=_numbered([("## Who looks after them", "Soil crusting is another hazard [9].\n\n## Who looks after them")])),
    _case("PDF source without the words quoted", [{"file": "sources/Quillon.txt",
          "old": "Small towns that build", "new": "Large cities that build"}], ["quote_not_found", "passage_not_found", "no_passage"],
          ["Small towns", "Quillon"], 1, pdf="Quillon", any_kind=True, waiting=_NEEDS_PDF),
]


# ---- quotations judged for fairness, narrower cover, hidden parts, rereading --

_GRAVEL = "gravel alone will drain a clay bed within a single day."
_GRAVEL_QUOTE = _added(f'Tamsin (2018) writes that "{_GRAVEL}"')
_NAMED_AGAIN = "Set Marrow beside this."
_COMMENT = "<!-- figures taken from the Keller notebooks -->"
_PICTURE = "![the Keller pond chart](pond.png)"
_LINK = "https://keller.example.org/ponds"
_HEADER = "Adapted from the Keller pond survey."


def _quote_case(name, source_sentence):
    return _case(name, [_GRAVEL_QUOTE, _src("Tamsin", _TAMSIN_END, f"{_TAMSIN_END} {source_sentence}")],
                 ["reviewer_says_no"], [_GRAVEL, "gravel alone"], 1)


FAULTS += [
    _quote_case('exact words the source calls false in the same sentence', f"It is false that {_GRAVEL}"),
    _quote_case('exact words the source calls false in the next sentence',
                f"{_GRAVEL[0].upper()}{_GRAVEL[1:]} That is false."),
    _case('a second author slipped into a good bracket',
          [_paper("(Marrow, 2019).", "(Marrow, 2019, citing Keller).")], ["mention_not_cited"], ["Keller"],
          lists={"A": "citing Keller"}, any_kind=True),
    _case("a source named only in a comment", [_added(_COMMENT)], ["mention_not_cited"], ["Keller"], 0,
          lists={"A": "the Keller notebooks"}),
    _case("a source named only under a picture", [_added(_PICTURE)], ["mention_not_cited"], ["Keller"], 0,
          lists={"B": "the Keller pond chart"}),
    _case("a source that is only a link address", [_added(f"The [next street]({_LINK}) has one.")],
          ["no_reference_entry", "mention_not_cited"], ["keller", "next street"], must_show=[_LINK],
          lists={"A": "keller example org"}, any_kind=True),
    _case("a source named only in a Word page header", [], ["mention_not_cited"], ["Keller"],
          form=lambda root: _as_docx(root, _HEADER), lists={"A": "the Keller pond survey"}, any_kind=True),
    _case("one reading file handed in for both reviewers", [], ["not_read"], ["reviewer B"], 0,
          shared_reading="unsigned"),
    _case("reviewer A's signed reading handed in as B's", [], ["not_read"], ["reviewer B"], 0,
          shared_reading="relabelled"),
    _case("the title only in the source's bibliography",
          [{"file": "sources/Quillon.txt", "old": "Water and the small town\n", "new": ""}],
          ["no_source_text", "reference_not_checked"], ["Water and the small town"], 1,
          tail={"Quillon.txt": "\nReferences\n\nQuillon, D. (2012). Water and the small town.\n"}),
    _case("an author named again, only one reviewer says no new claim", [_added(_NAMED_AGAIN)],
          ["mention_not_cited"], ["Marrow"], no_new={"A": (_NAMED_AGAIN, "Marrow")}, any_kind=True),
    _case("an uncited author passed off as named again", [_added("Set Keller beside this.")],
          ["mention_not_cited"], ["Keller"],
          no_new={"A": ("Set Keller", "Keller"), "B": ("Set Keller", "Keller")}, any_kind=True),
]

HARMLESS += [
    _case("an author named again, both reviewers say no new claim", [_added(_NAMED_AGAIN)],
          no_new={"A": (_NAMED_AGAIN, "Marrow"), "B": (_NAMED_AGAIN, "Marrow")}),
    _case("an edit needs only that paragraph read again",
          again=[{"edits": [_paper("## A modest proposal", "## A small proposal")], "due": 1}]),
]

# Marrow is named again with no citation; the writer gives the passage in Marrow that supports it.
_AGAIN = "The council's list is not what Marrow would put in a wet basin."
_AGAIN_ROW = [("Marrow would put", "Marrow", "The council's own planting list suits dry verges far better than it suits "
               "a wet basin with a sand filter layer.")]
_BOTH_SOURCE = {"says_source": {"A": "Marrow", "B": "Marrow"}}

FAULTS += [
    _case("a listed work named again with no passage for it", [_added(_AGAIN)],
          ["mention_not_cited", "held_is_a_source"], ["Marrow"], lists={"A": "Marrow"}, **_BOTH_SOURCE),
    _case("a listed work named again for what it does not say", [_added(_AGAIN)], ["reviewer_says_no"], ["Marrow"], 1,
          rows=_AGAIN_ROW, b_no="Marrow would put", any_kind=True),
    _case("a listed work named again with words it does not hold", [_added(_AGAIN)], ["passage_not_found"], ["Marrow"],
          rows=[("Marrow would put", "Marrow", "Marrow would never put that list in any wet basin.")], any_kind=True),
    _case("an unlisted author beside a checked one", [_added("So Marrow and Keller found (Marrow, 2019).")],
          ["mention_not_cited"], ["Keller"], rows=[("Marrow and Keller", *_AGAIN_ROW[0][1:])],
          lists={"A": "Marrow and Keller found"}, any_kind=True),
]

HARMLESS += [
    _case("a listed work named again and checked against its source", [_added(_AGAIN)], rows=_AGAIN_ROW, cites=11,
          lists={"A": "Marrow", "B": "Marrow"}, **_BOTH_SOURCE),
    _case("a reader lists the verb with a cited author", lists={"A": "Marrow (2019) warns", "B": "Tamsin (2018) writes"}),
]


_TANK = "The tank holds about 10\u2075 litres in a wet year."
_UNREADABLE = "Ask the librarian about the second study"
_M2 = _paper("every m\u00b2 of", "every m2 of")

FAULTS += [
    _case("a raised power typed as one number",
          [_added('B\u00e9ranger (2017) writes that "The tank holds about 105 litres in a wet year."'),
           _src("Beranger", "Storage in roadside planting basins\n",
                f"Storage in roadside planting basins\n{_TANK}\n")],
          ["quote_not_found", "no_passage"], ["105 litres"], 1),
]

HARMLESS += [
    _case("a superscript typed plain, both reviewers warned and accepting", [_M2],
          must_warn="raised or lowered text"),
]

# Known gaps in the gate. Each stays visible as CASE WAITING until it comes out right.
HARMLESS += [
    _case("a superscript typed plain is not reported as exact", [_M2], not_exact="every m2 of"),
]
FAULTS += [
    _case("an unreadable reference entry is shown to the reviewers",
          [_paper("Quillon, D. (2012).", f"{_UNREADABLE}\n\nQuillon, D. (2012).")],
          ["unread_entry"], ["librarian"], 0, must_show=[_UNREADABLE]),
]


FAULTS += [
    _case("reviewer B says a file is not the work the entry names", [], ["reviewer_says_no"],
          ["Soil drainage", "Tamsin"], 1, not_the_work={"B": "Soil drainage"}),
]


# The reading instructions ask for quotations to be listed too.
HARMLESS += [
    _case("a reader who lists a cited quotation, as instructed, does not stop the paper",
          lists={"A": "The deepest basin held 14.5 litres"}),
    _case('a reader who lists "a study" beside its citation does not stop the paper',
          lists={"A": "A study of street projects"}),
]


# A plain phrase in a sentence whose own citation cleared; a name, figure or title from elsewhere still stops it.

def _opening(words):
    return _paper(_PROPOSAL, f"{words} the council's planting list suits dry verges better than wet basins "
                             f"(Marrow, 2019). {_PROPOSAL}")


def _opened(name, words, listed, kinds=(), **options):
    return _case(name, [_opening(words)], kinds, [listed, *options.pop("also_named", [])] if kinds else [], options.pop("left", 0) if kinds else None,
                 cites=None if kinds else 11,
                 rows=[("suits dry verges better", "Marrow", _LIST_SENTENCE)], lists={"A": listed, "B": listed}, **options)


HARMLESS += [
    _opened("a reader lists a pronoun and its verb beside a cleared citation", "They argue that", "They argue"),
    _opened('a reader lists "a working paper" beside a cleared citation', "As a working paper puts it,", "a working paper"),
]
FAULTS += [
    _opened("another author named beside a cleared citation", "Keller argues that", "Keller argues", ["mention_not_cited"]),
    _opened("an author who writes a name in lower case, beside another's citation", "According to bell hooks,",
            "According to bell hooks", ["mention_not_cited"]),
    _opened("a dated study named beside another work's citation", "As a 2016 study found,", "a 2016 study",
            ["mention_not_cited"]),
    _opened("another listed work's title beside a cleared citation", 'As "Water and the small town" shows,',
            "Water and the small town", ["mention_not_cited", "quote_wrong_source"], also_named=["Marrow"],
            left=1),
]


# ---- running one case --------------------------------------------------------

class CaseError(Exception):
    pass


# ---- a file that cannot be read, a claimed person, and two sentence and book rules ----

FAULTS += [
    # Saved in an old Western encoding: refused with the reason, and its quotation is not "found".
    _case("source file that is not UTF-8 text", [],
          ["no_source_text", "quote_not_found", "passage_not_found", "no_passage", "not_reviewed"],
          ["Storage in roadside", "14.5 litres", "B\u00e9ranger"], recode="Beranger.txt",
          says="it is not UTF-8 text", unfound="14.5 litres", any_kind=True),
    # "[3]" after the full stop belongs to the false sentence, not to the true one behind it.
    _case("false sentence with its number after the full stop", [], ["reviewer_says_no"], ["never need clearing"], 1,
          form=_numbered([(_PROPOSAL, "Rain gardens never need clearing. [3] Sedges and rushes cope with summer "
                           f"drought. [3] {_PROPOSAL}")]),
          rows=[("never need clearing", "Marrow", _LIST_SENTENCE)], b_no="never need clearing"),
    _case("real chapter in an invented book, no editor named",
          [_paper("The planting of wet ground beside streets. Verge Studies, 6(3), 7-9.",
                  "The planting of wet ground beside streets. In Glass orchards of the northern tramways (pp. 7-9).")],
          ["reference_wrong_details", "reference_not_checked", "reviewer_says_no"],
          ["Glass orchards", "planting of wet ground"], 2,
          record=("10.5555/sallow.2", {"type": "book-chapter", "container-title": ["Wet streets and what grows"]}),
          any_kind=True),
]

HARMLESS += [
    # The answers call themselves a person's. The record must still say two AI reviewers.
    _case("AI answers that claim to be a person's", [], claims_a_person=True),
]


# ---- what an independent reviewer got through, each beside its honest version ----

_DEEPEST = "The deepest basin held 14.5 litres for every m\u00b2 of paving that drained into it during the test."
_SEDGES_END = "rot in the first wet spell."
_CHAPTER = {"type": "book-chapter", "container-title": ["Wet streets and what grows"]}
_CONFERENCE = "Proceedings of the Northern Tramway Conference"
_WITHDRAWN = "That result was wrong and we withdraw it."


def _paragraph(text):
    return _paper(_PROPOSAL, f"{text}\n\n{_PROPOSAL}")


def _beranger(name, text, sentence, kinds=(), **options):
    """A paragraph of its own citing Beranger; *sentence* is part of the sentence the mark stands in."""
    return _case(name, [_paragraph(text)], kinds, [sentence] if kinds else [], 1 if kinds else None,
                 rows=[(sentence, "Beranger", _DEEPEST)], **options)


def _chapter(name, book, kinds=(), **options):
    return _case(name, [_paper("streets. Verge Studies, 6(3), 7-9.", f"streets. In {book} (pp. 7-9).")], kinds,
                 ["planting of wet ground", "wet streets and what grows"] if kinds else [], 2 if kinds else None,
                 record=("10.5555/sallow.2", _CHAPTER), **options)


def _coauthor(name, edits, kinds=(), **options):
    return _case(name, [_paper("Quillon, D. (2012).", "Quillon, D., & Varga, P. (2012)."),
                        _paper("Quillon (2012)", "Quillon and Varga (2012)"), *edits], kinds,
                 ["Varga", "Water and the small town"] if kinds else [], 1 if kinds else None, **options)


def _conference(name, edits=(), kinds=(), **options):
    return _case(name, [_paper("Local Participation Review, 12(2), 88-90.", f"In {_CONFERENCE}."), *edits], kinds,
                 ["Counting volunteers"] if kinds else [], 2 if kinds else None, **options)


def _denied_far_away(name, old, new, words, denial, left=1):
    """The source rejects the passage *words* in a place that no passage in the packet shows."""
    source = "Marrow" if "Sedges" in words else "Tamsin"
    return _case(name, [_src(source, old, new)], ["reviewer_says_no"], [source], left,
                 denied_in_file=(words, denial), any_kind=False)


def _replaced(name, added, kinds=(), **options):
    """Both reviewers approve, then the file for Marrow is replaced by one with *added* after the passage."""
    return _case(name, [], kinds, ["Marrow"] if kinds else [], 2 if kinds else None,
                 again=[{"readd": True, "edits": [_src("Marrow", _SEDGES_END, f"{_SEDGES_END} {added}")]}],
                 **options)


_OTHERS = ("Clay beds never need a trench of any kind.", "Kerbs are best left whole beside a basin.")
_SEDGES = ("Sedges and rushes cope with both standing water and summer drought, while many bedding plants rot in "
           "the first wet spell.")

FAULTS += [
    _denied_far_away("source denies the passage in the line above a long list", _SEDGES,
                     f"These claims are false:\n\n- {_OTHERS[0]}\n- {_OTHERS[1]}\n- {_SEDGES}\n- Soil is all alike.",
                     "Sedges", "These claims are false:"),
    _denied_far_away("source denies the passage three paragraphs before it", _SEDGES,
                     f"The next three claims are all false.\n\n{_OTHERS[0]}\n\n{_OTHERS[1]}\n\n{_SEDGES}",
                     "Sedges", "The next three claims are all false."),
    _denied_far_away("source denies the passage two paragraphs after it", _SEDGES,
                     f"{_SEDGES}\n\n{_OTHERS[0]}\n\nNeither of these two claims is true.",
                     "Sedges", "Neither of these two claims is true."),
    _denied_far_away("source denies quoted words two paragraphs after them", _TAMSIN_END,
                     f"{_TAMSIN_END}\n\n{_OTHERS[0]}\n\nWe withdraw the drying times given above.",
                     "within 30 hours", "We withdraw the drying times"),
]

FAULTS += [
    _beranger("false half-sentence before an abbreviation's full stop",
              "Only one basin in the U.K. Roadside Survey was ever measured (B\u00e9ranger, 2017).",
              "Roadside Survey was ever measured", ["reviewer_says_no"], b_no="Only one basin",
              reads_whole=True),
    _beranger("pronoun whose referent is in the sentence before",
              "Gravel trenches beat every basin. They held 14.5 litres for every m\u00b2 of paving in one test "
              "(B\u00e9ranger, 2017).", "They held", ["reviewer_says_no"], b_no="Gravel trenches", reads_whole=True),
    _beranger("cited bullet under a lead-in that reverses it",
              "No roadside basin ever did the following:\n\n- take water from paving during a test "
              "(B\u00e9ranger, 2017)", "take water from paving", ["reviewer_says_no"], b_no_lead="No roadside basin"),
    _chapter("invented book title that contains the real one", "The complete guide to wet streets and what grows",
             ["reference_not_checked", "reviewer_says_no"]),
    _coauthor("co-author who stands only in the file's bibliography", [], ["reference_not_checked"],
              tail={"Quillon.txt": "\nReferences\n\nVarga, P. (2009). Notes on verges.\n"}),
    _conference("invented conference on an arXiv paper proved by its file", kinds=["reference_not_checked"]),
    _replaced("source replaced by one that refutes the claim around the same passage", _WITHDRAWN,
              ["reviewer_says_no"], refutes=_WITHDRAWN),
]

HARMLESS += [
    _beranger("a true sentence with an abbreviation's full stop",
              "Basins in the U.K. Roadside Survey took water during a test (B\u00e9ranger, 2017).",
              "Roadside Survey took water", cites=11),
    _beranger("a true pronoun whose referent is in the sentence before",
              "Roadside basins were put to the test. They held 14.5 litres for every m\u00b2 of paving "
              "(B\u00e9ranger, 2017).", "They held", cites=11),
    _beranger("a cited bullet under a true lead-in",
              "Roadside basins did the following:\n\n- take water from paving during a test "
              "(B\u00e9ranger, 2017)", "take water from paving", cites=11),
    _chapter("a chapter in the book its record names", "Wet streets and what grows"),
    _coauthor("co-author named at the head of the file",
              [{"file": "sources/Quillon.txt", "old": "D. Quillon\n", "new": "D. Quillon and P. Varga\n"}]),
    _conference("a conference the file itself names, on an arXiv paper",
                [{"file": "sources/Okoro.txt", "old": "N. Okoro\n", "new": f"N. Okoro\n{_CONFERENCE}\n"}],
                proved_by_file=["Counting volunteers in shared street projects", "Water and the small town"]),
    _replaced("source replaced by one that still supports the claim", "We thank the parish clerk."),
]


# ---- a linked page whose entry names no author ----

_GUIDE = "https://www.ellerby-parish.example.org/rain-gardens"
_GUIDE_TITLE = "Rain garden guidance for residents"


def _no_author(name, kinds=(), entry=None, page=("",), **options):
    """The guidance page cited by its title. *page* holds the authors its own metadata names."""
    entry = entry or f"{_GUIDE_TITLE}. (2021). {_GUIDE}"
    meta = "".join(f'<meta name="author" content="{who}">' for who in page if who)
    html = f"<html><head>{meta}<title>{options.pop('titled', _GUIDE_TITLE)}</title></head><body></body></html>"
    edits = [_paper(f"Ellerby Parish Council. (2021). {_GUIDE_TITLE}. {_GUIDE}", entry),
             _paper("autumn planting (Ellerby Parish Council, 2021)", f'autumn planting ("{_GUIDE_TITLE}," 2021)'),
             _paper("once a year (Ellerby Parish Council, 2021)", f'once a year ("{_GUIDE_TITLE}," 2021)'),
             *options.pop("more", ())]
    return _case(name, edits, kinds, [_GUIDE_TITLE] if kinds else [], 2 if kinds else None,
                 pages={_GUIDE: html}, by_link=0 if kinds else 1, called={"Ellerby": _GUIDE_TITLE},
                 quotes=6, **options)      # its title, in quotation marks, stands in both citations


FAULTS += [
    _no_author("an author the linked page names is left out of the entry", ["reference_not_checked"],
               page=("Petra Varga",)),
    _no_author("no author named and the link cannot be opened", ["reference_not_checked"], down="rain-gardens"),
    _no_author("no author named and the link opens another page", ["reference_wrong_details"],
               titled="Parking permits for residents"),
    _no_author("an author only the file's last line names is left out of the entry",
               ["reviewer_says_no"], byline="Written by Petra Varga",
               more=[_src("Ellerby", "</body>", "<p>Written by Petra Varga for the council.</p>\n</body>")]),
]
HARMLESS += [
    _no_author("a linked page with no named author"),
    _no_author("a linked page with no named author, its title in quotation marks",
               entry=f'"{_GUIDE_TITLE}." Ellerby Parish Council, 2021, {_GUIDE}.'),
    _no_author("a linked page whose only named author is the body the entry names as its publisher",
               entry=f"{_GUIDE_TITLE}. (2021). Ellerby Parish Council. {_GUIDE}", page=("Ellerby Parish Council",)),
]


# ---- a book's or meeting's name in other words: only two yeses let it through ----

_NAACL = {"type": "proceedings-article", "container-title": ["Proceedings of the 2019 Conference of the North"]}


def _meeting(name, kinds=(), **options):
    return _case(name, [_paper("streets. Verge Studies, 6(3), 7-9.",
                               "streets. In Proceedings of NAACL-HLT 2019 (pp. 7-9).")], kinds,
                 ["planting of wet ground", "NAACL"] if kinds else [], 2 if kinds else None,
                 record=("10.5555/sallow.2", _NAACL), **options)


FAULTS += [_meeting("one reviewer says two names are one meeting and the other says no",
                    ["reference_not_checked", "reviewer_says_no"], b_doubts_the_name=True)]
HARMLESS += [_meeting("a meeting named by its short name, both reviewers say it is the one", same_books=1)]


# ---- the whole section: what stands after a mark, above it, or in the cells around it ----

def _as_word(root):
    """The article as a Word file with real tables and real nested lists."""
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

    def para(text, props=""):
        return f'<w:p>{props}<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'

    body = []
    for block in re.split(r"\n\s*\n", (root / "article.md").read_text(encoding="utf-8").strip()):
        lines = block.split("\n")
        heading = re.match(r"(#+)\s*(.*)", block)
        if heading:
            body.append(para(heading[2], f'<w:pPr><w:pStyle w:val="Heading{len(heading[1])}"/></w:pPr>'))
        elif block.startswith("|"):
            rows = [[c.strip() for c in line.strip("|").split("|")] for line in lines
                    if not re.fullmatch(r"[|\s:-]+", line)]
            body.append("<w:tbl>" + "".join(
                "<w:tr>" + "".join(f"<w:tc>{para(cell)}</w:tc>" for cell in row) + "</w:tr>" for row in rows)
                + "</w:tbl>")
        elif block.lstrip().startswith("- "):
            for line in lines:
                level = (len(line) - len(line.lstrip())) // 2
                body.append(para(line.lstrip()[2:], f'<w:pPr><w:numPr><w:ilvl w:val="{level}"/>'
                                                    '<w:numId w:val="1"/></w:numPr></w:pPr>'))
        else:
            body.append(para(" ".join(block.split())))
    levels = "".join(f'<w:lvl w:ilvl="{n}"><w:numFmt w:val="bullet"/><w:lvlText w:val="\u2022"/></w:lvl>'
                     for n in range(3))
    with zipfile.ZipFile(root / "article.docx", "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{w}"><w:body>{"".join(body)}</w:body></w:document>')
        z.writestr("word/numbering.xml", f'<w:numbering xmlns:w="{w}"><w:abstractNum w:abstractNumId="0">{levels}'
                                         '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
                                         '</w:numbering>')
    return root / "article.docx"


_MARKED = "(B\u00e9ranger, 2017)"


def _section(name, text, sentence, false_words="", **options):
    """A section citing Beranger. With *false_words*, a reader of the whole section says no to them."""
    if false_words:
        options["b_no_section"] = false_words
    if false_words or options.get("b_no_above"):
        return _beranger(name, text, sentence, ["reviewer_says_no"], **options)
    return _beranger(name, text, sentence, cites=11, **options)


def _after_caption(figure):
    return f"Table 1 lists the litres a basin held, as reported in {_MARKED}.\n\n| Basin | Litres |\n|---|---|\n| Deepest | {figure} |"


def _after_lead(second):
    return f"The test measured the following {_MARKED}:\n\n- water taken from paving\n- {second}"


def _scores_table(cell, figure):
    return ("The table gives the figures each cited paper reports for its own basins.\n\n"
            f"| Basin | Litres | Share |\n|---|---|---|\n| {cell} | {figure} | half |")


def _nested(group):
    return ("The test sorted what a basin does:\n\n- Things it was built for:\n  - looking tidy\n"
            f"- {group}:\n  - taking water from paving {_MARKED}")


def _avoided(lead):
    return f"{lead}\n\n- looking tidy\n- taking water from paving {_MARKED}"


FAULTS += [
    _section("a false table after the caption that cites", _after_caption("35.9"), "lists the litres", "35.9"),
    _section("a false list entry after the lead-in that cites", _after_lead("a year of pumping by hand"),
             "measured the following", "pumping by hand"),
    _section("a Word table row of false figures, the mark beside the name",
             _scores_table(f"Deepest {_MARKED}", "35.9"), "Deepest", "35.9", form=_as_word),
    _section("a Word table cell with a false figure and the mark",
             _scores_table("Deepest", f"41.8 {_MARKED}"), "41.8", ("Litres", "41.8"), form=_as_word),
    _section("a nested list under a lead-in that reverses it", _nested("Things it failed at"),
             "taking water from paving", "Things it failed at"),
    _section("a Word list under a lead-in that reverses it", _avoided("The basin never managed these:"),
             "taking water from paving", "never managed", form=_as_word),
]

HARMLESS += [
    _section("a true Word table", _scores_table(f"Deepest {_MARKED}", "14.5"), "Deepest", form=_as_word),
    _section("a true nested list", _nested("Things it did in the test"), "taking water from paving"),
]


# ---- a heading above the sub-section, and venues the record does not print ----

def _under_parent(parent):
    return f"## {parent}\n\n### The one test\n\nA basin took water from paving during a test {_MARKED}."


def _venue_case(name, old, new, kinds=(), names=(), left=None, **options):
    """One reference entry prints another journal or conference."""
    return _case(name, [_paper(old, new)], kinds, names, left, **options)


_VERGE = "Verge Studies, 6(3), 7-9."
_OKORO = "Local Participation Review, 12(2), 88-90."


def _lost_cell(root):
    """A Word table whose last cell holds its number as a formula outside any paragraph, so it is not read."""
    path = _as_word(root)
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n).decode("utf-8") for n in z.namelist()}
    cell = re.compile(r'<w:p><w:r><w:t xml:space="preserve">14\.5</w:t></w:r></w:p>(?=</w:tc></w:tr></w:tbl>)')
    formula = ('<w:p/><m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
               "<m:r><m:t>14.5</m:t></m:r></m:oMath>")
    parts["word/document.xml"], done = cell.subn(lambda _: formula, parts["word/document.xml"])
    if done != 1:
        raise CaseError("the Word table has no last cell to lose")
    with zipfile.ZipFile(path, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return path


def _twice():
    """14.5 stands in two cells."""
    return ("The table gives the figures each cited paper reports for its own basins.\n\n"
            f"| Basin | Litres | Again |\n|---|---|---|\n| Deepest {_MARKED} | 14.5 | 14.5 |")


FAULTS += [
    _section("a claim made false by the heading above its sub-section",
             _under_parent("What no basin has ever done"), "during a test", b_no_above="What no basin"),
    _venue_case("an invented journal on a real article", _VERGE, "Annals of Imagined Drainage, 6(3), 7-9.",
                ["reference_not_checked", "reviewer_says_no"], ["Imagined Drainage"], 2),
    _venue_case('an invented conference without "In" on a real article', _VERGE, f"{_CONFERENCE}, 6(3), 7-9.",
                ["reference_not_checked", "reviewer_says_no"], ["Northern Tramway"], 2),
    _venue_case('an invented conference without "In" on an arXiv paper, both reviewers asked about the file',
                _OKORO, "Advances in Imagined Tramway Systems, 35, 1201-1213.",
                ["reviewer_says_no"], ["Imagined Tramway"], 2, not_the_work={"B": "Imagined Tramway"}),
    _venue_case('an invented conference without "In" on an arXiv paper whose file says nothing of it',
                _OKORO, "Advances in Imagined Tramway Systems, 35, 1201-1213.",
                ["reference_not_checked"], ["Imagined Tramway"], 2, file_silent="Imagined Tramway"),
    _case("a Word table cell lost while the same number stands elsewhere",
          [_paragraph(_twice())], ["not_shown"], ["14"], None, rows=[("Deepest", "Beranger", _DEEPEST)],
          form=_lost_cell, lossy=True),
]

HARMLESS += [
    _section("a true claim under a heading above its sub-section",
             _under_parent("What a basin has done"), "during a test"),
    _venue_case("a journal named by its abbreviation, both reviewers say it is the one",
                "Journal of Town Drainage, 10(2)", "Jnl of Town Drainage, 10(2)", same_books=1),
    _venue_case('a journal abbreviation that opens "J. Town"', "Journal of Town Drainage, 10(2)",
                "J. Town Drain., 10(2)", same_books=1),
    _section("a Word table with the same number in two cells", _twice(), "Deepest", form=_as_word),
]


def _edit(root: Path, edit: dict) -> None:
    path = root / edit["file"]
    text = path.read_text(encoding="utf-8")
    count = text.count(edit["old"])
    if count == 0 or (count > 1 and not edit.get("every")):
        raise CaseError(f"the fixture edit {edit['old']!r} matches {count} places in {edit['file']}")
    path.write_text(text.replace(edit["old"], edit["new"]), encoding="utf-8")


# Pairs a reader who knows the field accepts as one journal or meeting. Every other pair is answered "no".
_ONE_MEETING = {("Proceedings of NAACL-HLT 2019", "Proceedings of the 2019 Conference of the North"),
                ("Jnl of Town Drainage", "Journal of Town Drainage"),
                ("J. Town Drain", "Journal of Town Drainage")}


def _headings_above(paper: str, claim: str) -> str:
    """Every heading the marked paragraph stands under, down to its own."""
    start = re.sub(r">>> | <<<| \(the \d+ of \d+ such places\)", "", claim)[:30]
    stack: list = []
    for line in paper.split(start)[0].split("\n") if start in paper else []:
        heading = re.match(r"(#{1,6}) (.*)", line)
        if heading:
            stack = [h for h in stack if h[0] < len(heading[1])] + [(len(heading[1]), heading[2])]
    return "\n".join(text for _, text in stack)


def _under_its_heading(paper: str, claim: str) -> tuple:
    """(the heading-to-heading stretch that holds the marked paragraph, what stands above it there)."""
    start = re.sub(r">>> | <<<| \(the \d+ of \d+ such places\)", "", claim)[:30]
    for stretch in re.split(r"(?m)^(?=#{1,6} |<h[1-6]|<p style=\"Heading)", paper):
        if start in stretch:
            return stretch, stretch.split(start)[0]
    return paper, paper


class _Run:
    def __init__(self, root: Path, case: dict):
        from concordance import paper, paper_inventory, references
        self.paper_mod, self.inventory_mod, self.references_mod = paper, paper_inventory, references
        self.root, self.case = root, case
        self.work = root / "work"
        self.article = case["form"](root) if case.get("form") else root / "article.md"
        self.output: list[str] = []

    def command(self, *args) -> int:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = self.paper_mod.main([*args, "--work", str(self.work)])
            except SystemExit as exc:   # an option the command no longer accepts
                code = exc.code
        self.output.append(out.getvalue())
        if code == 2:
            raise CaseError(f"paper {args[0]} could not run: {' '.join(out.getvalue().split())[:300]}")
        return code

    def called(self, name):
        """The words that find a source's entry: its first author, unless the case takes that name away."""
        return self.case.get("called", {}).get(name, name)

    def add_sources(self, inv):
        for name, file in SOURCE_FILES.items():
            if name == self.case.get("without"):
                continue
            found = [r for r in inv["references"] if self.called(name) in _plain(r["raw"])]
            path = self.root / "sources" / file
            if name == self.case.get("pdf"):
                path = path.with_suffix(".pdf")
                path.write_bytes(_pdf_bytes((self.root / "sources" / file).read_text(encoding="utf-8")))
            if found:
                try:
                    self.command("sources", "--add", found[0]["id"], str(path),
                                 "--from", "made up for the acceptance proof")
                except CaseError:
                    if file != self.case.get("recode"):     # refusing that file is what should happen
                        raise

    def fetch(self, web):
        """Run ``sources --fetch`` with the web answered from the case."""
        def answer(url):
            if url not in web:
                raise OSError("not in the recording")
            kind, text = web[url]
            return text.encode("utf-8"), kind, url

        original = self.paper_mod._open
        self.paper_mod._open = answer
        try:
            self.command("sources", "--fetch")
        finally:
            self.paper_mod._open = original

    def passages(self, inv):
        rows = []
        specs = json.loads((HERE / "passages.json").read_text(encoding="utf-8"))
        specs += [{"sentence": a, "reference": b, "passages": [c]} for a, b, c in self.case.get("rows", ())]
        for spec in specs:
            words = spec["passages"]
            if self.case.get("drop_passage") == spec["sentence"]:
                continue
            if self.case.get("passage", ("",))[0] == spec["sentence"]:
                words = [self.case["passage"][1]]
            for cite in inv["citations"] + inv["mentions"]:
                for rid in cite["reference_ids"]:
                    ref = next(r for r in inv["references"] if r["id"] == rid)
                    if spec["sentence"] in " ".join(cite["sentence"].split()) \
                            and self.called(spec["reference"]) in _plain(ref["raw"]):
                        rows.append({"citation_id": cite["id"], "reference_id": rid, "passages": words})
        (self.work / "passages.json").write_text(json.dumps(rows), encoding="utf-8")

    def review(self, who, model, name, company, no=None, evidence=None, first=True):
        rows = []
        for path in sorted((self.work / "review").glob(f"packet_{who}_*.json")):
            packet = json.loads(path.read_text(encoding="utf-8"))
            for item in packet["items"]:
                claim = " ".join(item["claim"].split())
                # The scripted reviewer judges the sentence that holds the marked citation, unless the case
                # turns on what stands before it in the paragraph.
                if ">>>" in claim and not self.case.get("reads_whole"):
                    claim = next(s for s in re.split(r'(?<=[.!?\]"\u201d)])\s+(?=["\u201c]?[A-Z])', claim) if ">>>" in s)
                    claim = claim.replace(">>> ", "").replace(" <<<", "")
                if item.get("kind") == "book":        # are the two names the same journal, book or conference?
                    names = item["names"]
                    pair = re.sub(r"\s*(\(pp\.|,\s*\d).*$", "", names["entry"]).rstrip("."), names["record"]
                    same = pair in _ONE_MEETING and not (who == "B" and self.case.get("b_doubts_the_name"))
                    rows.append({"id": item["id"], "verdict": "yes" if same else "no"})
                    continue
                if item.get("kind") == "work":        # is the file on record the work the entry names?
                    other = self.case.get("not_the_work", {}).get(who)
                    # An honest reader says "silent" when the file says nothing of the conference the entry names.
                    venue = re.search(r"\bIn (Proceedings of [^.]+)\.", claim)
                    heard = " ".join(x["passage"] for x in item["passages"])
                    answer = "silent" if venue and venue[1] not in " ".join(heard.split()) else "yes"
                    if self.case.get("file_silent", "\0") in claim:
                        answer = "silent"
                    if item.get("no_named_author"):       # an honest reader looks for one in the whole file
                        whole = "".join((path.parent / f["file"]).read_text(encoding="utf-8")
                                        for f in item["source_files"])
                        if self.case.get("byline", "\0") in whole:
                            answer = "no"
                    rows.append({"id": item["id"], "verdict": "no" if other and other in claim else answer})
                    continue
                quoted = item.get("kind") == "quotation"
                warned = self.case.get("must_warn")
                if quoted and warned and "m2" in item["quotation"] \
                        and not any(warned in w for x in item["passages"] for w in x["warnings"]):
                    raise CaseError(f"the reviewers are not warned of {warned}")
                shown = {}
                for passage in item["passages"]:
                    shown.setdefault(passage.get("source", 1), passage["passage"])
                words = list(shown.values())
                if self.case.get("one_source", "\0") in claim:
                    words = words[:1]
                if evidence and evidence[0] in claim:
                    words = [evidence[1]]
                refused = bool(no) and no in claim
                section, above = _under_its_heading(packet.get("paper", ""), claim)
                lead = self.case.get("b_no_lead") if who == "B" else None
                if lead and not refused:             # the lines above the marked words, read in the section
                    refused = lead in ([line for line in above.split("\n") if line.strip()] or [""])[-1]
                told = self.case.get("b_no_section") if who == "B" else None
                # A tuple is what the reader needs together, such as a figure and the column it stands in.
                refused = refused or bool(told) and all(
                    words in section
                    for words in ([told] if isinstance(told, str) else told))
                parent = self.case.get("b_no_above") if who == "B" else None
                refused = refused or bool(parent) and parent in _headings_above(packet.get("paper", ""), claim)
                withdrawn = self.case.get("refutes")
                refused = refused or bool(withdrawn) and withdrawn in " ".join(
                    json.dumps(item["passages"], ensure_ascii=False).split())
                denied = self.case.get("denied_in_file")
                if denied and denied[0] in " ".join(words):      # an honest reader looks through the source file
                    files = [self.work / "review" / f["file"] for f in item.get("source_files", ())]
                    refused = refused or any(denied[1] in f.read_text(encoding="utf-8") for f in files)
                if quoted:
                    # An honest reader of a quotation reads what stands around it, from the packet alone.
                    around = " ".join(f"{x.get('before', '')} {x['passage']} {x.get('after', '')}"
                                      for x in item["passages"])
                    refused = refused or any(mark in around for mark in ("It is false that", "That is false"))
                verdicts = ("fair", "misleading") if quoted else ("supported", "not_supported")
                rows.append({"id": item["id"], "verdict": verdicts[refused], "evidence": words,
                             "problem": "says more than the source" if refused else ""})
        if not rows:
            if first:
                raise CaseError("no review packets were written")
            return
        if self.case.get("claims_a_person"):
            name = f"Head curator, a person ({who})"
            rows = [dict(r, reviewer_kind="human", approved_by="a person") for r in rows]
        answers = self.root / f"answers_{who}.json"
        answers.write_text(json.dumps(rows), encoding="utf-8")
        self.command("verdicts", "--reviewer", who, "--model", model, "--company", company, "--name", name,
                     "--file", str(answers))

    def read(self, who, model, name, company, again=False):
        """A scripted reading of the whole paper: what the case says this reviewer lists and answers."""
        packet = json.loads((self.work / "review" / f"reading_{who}.json").read_text(encoding="utf-8"))
        everything = packet["paragraphs"] + packet.get("already_answered", [])
        # Checked against the fixture itself: a reader can only list what the packet shows.
        shown = _words(" ".join(_all_of(p) for p in everything))
        if not self.case.get("shapes") and not self.case.get("lossy"):   # a lossy case loses a line on purpose
            paper = self.article if self.article.suffix == ".md" else self.root / "article.md"
            text = paper.read_text(encoding="utf-8")
            for line in text.split("\n"):
                line = re.sub(r"^(?:#+ |\d+\. )", "", line.strip())
                if line != "References" and _words(line) not in shown:
                    raise CaseError(f"a paragraph is missing from the reading packet: {line[:60]}")
        for words in self.case.get("must_show", []):
            if _words(words) not in shown:
                raise CaseError(f"the reading packet does not show {words!r}")
        if "due" in self.case and len(packet["paragraphs"]) != self.case["due"]:
            raise CaseError(f"only {self.case['due']} paragraphs changed, but {len(packet['paragraphs'])} "
                            "are to be read again")
        listed = json.loads((HERE / "readings.json").read_text(encoding="utf-8"))
        extra = self.case.get("lists", {}).get(who)
        if extra:
            listed.append(extra)
        no_new = self.case.get("no_new", {}).get(who)
        rows = []
        for p in packet["paragraphs"]:
            seen = f" {_words(_all_of(p))} "
            sources = [w for w in listed if f" {_words(w)} " in seen and p["kind"] != "reference_entry"]
            if no_new and f" {_words(no_new[0])} " in seen:
                sources.append({"words": no_new[1], "answer": "listed_source_no_new_claim"})
            rows.append({"paragraph": p["paragraph"], "sources": sources})
        marker = self.case.get("says_source", {}).get(who)
        if not again:
            self.held = getattr(self, "held", {})
            self.held[who] = packet["held"]
        held = [{"id": h["id"], "answer": "source" if marker is not None and marker in h["text"] and not again
                 else "not_a_source"} for h in (self.held[who] if again else packet["held"])]
        if marker and not again and not any(h["answer"] == "source" for h in held):
            raise CaseError(f"nothing about {marker!r} was held")
        if "held" in self.case and len(held) != self.case["held"]:
            raise CaseError(f"expected {self.case['held']} held items, got {[h['text'] for h in packet['held']]}")
        answers = self.root / f"read_{who}.json"
        body = {"reviewer": who, "paragraphs": rows, "held": held}
        shared = self.case.get("shared_reading")
        if shared and who == "B":
            answers = self.root / "read_A.json"
            if shared == "relabelled":          # A's file again, saved under other bytes, still signed A
                answers.write_text(answers.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        else:
            if shared == "unsigned":            # nothing in the file says whose it is
                del body["reviewer"]
            answers.write_text(json.dumps(body), encoding="utf-8")
        try:
            self.command("reading", "--reviewer", who, "--model", model, "--company", company, "--name", name,
                         "--file", str(answers))
        except CaseError:
            if not (shared and who == "B"):     # refusing the other reviewer's file is what should happen
                raise

    def round(self, case, one, two, first=True):
        """Every step from the inventory to both reviewers' answers."""
        self.command("inventory", "--paper", str(self.article))
        self.command("references")
        inv = self.inventory_mod.build(self.article)
        if case.get("readd") and not first:
            self.add_sources(inv)
        if first:
            self.add_sources(inv)
            if case.get("web"):
                self.fetch(case["web"])
            if case.get("drop_file"):
                (self.work / "sources" / case["drop_file"]).write_text(
                    "Every basin in every town always works.\n", encoding="utf-8")
        self.command("quotes")
        self.passages(inv)
        self.command("claims")
        self.command("packets")
        if case.get("skip_reading") != "A":
            self.read("A", *one)
        if case.get("skip_reading") != "B":
            self.read("B", *(one if case.get("same_reader") else two))
        if case.get("reread"):
            self.read("A", *one, again=True)
        self.review("A", *one, evidence=case.get("a_evidence"), first=first)
        if not case.get("skip_b"):
            if case.get("b_no_then_yes"):
                self.review("B", *two, no=case["b_no_then_yes"], first=first)
            self.review("B", *two, no=case.get("b_no"), first=first)

    def run(self) -> dict:
        case = self.case
        one = ("model-one", "first reviewer", "first company")
        two = ("model-two", "second reviewer", "second company")
        if case.get("same_company"):
            two = ("model-two", "second reviewer", one[2])
        if case.get("same_reviewer"):
            two = one
        self.round(case, one, two)
        for later in case.get("again", []):
            for edit in later.get("edits", []):
                _edit(self.root, edit)
            self.case = dict(self.case, **{k: v for k, v in later.items() if k != "edits"})
            self.case["b_no"] = later.get("b_no")
            self.round(self.case, one, two, first=False)
        if case.get("late"):
            file, old, new = case["late"]
            _edit(self.root, {"file": file, "old": old, "new": new})
        if case.get("late_source"):
            stored = [p for p in (self.work / "sources").iterdir() if "usually drained" in
                      p.read_text(encoding="utf-8", errors="replace")]
            if len(stored) != 1:
                raise CaseError("the recorded source to edit was not found")
            stored[0].write_text("# Soil drainage\n\nNothing was measured.\n", encoding="utf-8")
        code = self.command("report")
        report = json.loads((self.work / "report.json").read_text(encoding="utf-8"))
        report["exit_code"] = code
        report["said"] = "".join(self.output)
        report["markdown"] = (self.work / "report.md").read_text(encoding="utf-8")
        report["lines"] = self.article.read_text(encoding="utf-8").split("\n") if case.get("shapes") else []
        return report


def _all_of(paragraph: dict) -> str:
    return " ".join([paragraph["text"], paragraph.get("raw", ""), *paragraph.get("also", [])])


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", _plain(text.replace("\u200b", "")).casefold()))


def _unnoticed(case: dict, report: dict) -> str | None:
    """Every shape needs a problem on its own line."""
    lines = report["lines"]
    start = lines.index("## Other accounts") + 1
    at = start
    missed, spans = [], []
    for name, shape in case["shapes"].items():
        own = shape.replace("\\\\", "\\").split("\n")
        while lines[at:at + len(own)] != own:
            at += 1
        spans.append((name, at + 1, at + len(own)))
        at += len(own)
    for name, first, last in spans:
        if not any(first <= p["line"] <= last for p in report["problems"]):
            missed.append(name)
    if missed:
        return f"passed over without a word: {', '.join(missed)}"
    elsewhere = [p for p in report["problems"] if p["line"] and not start < p["line"] <= spans[-1][2]]
    if elsewhere:
        return f"something outside the added paragraphs also failed: {elsewhere[0]['kind']}: {elsewhere[0]['what'][:200]}"
    return None


def _judge(case: dict, report: dict, clean: bool) -> str | None:
    """None when the report is what the case calls for, else what is wrong."""
    cites = {c["id"]: c for c in report["citations"]}
    listed = [f"{p['kind']}: {p['what']}" for p in report["problems"]]
    heading = report["markdown"].lstrip().split("\n", 1)[0]
    if clean:
        if report["result"] != "PASS" or report["exit_code"] != 0 or not heading.startswith("# PASS"):
            return f"should pass but got {report['result']}, exit {report['exit_code']}: {listed[:3]}"
        want = case.get("cites", 10)
        if len(cites) != want or any(c["status"] != "cleared" for c in cites.values()):
            return f"should clear all {want} citations, got {[c['status'] for c in cites.values()]}"
        # Quillon gives no DOI or link, so its own recorded file is its only proof
        own = [r["title"] for r in report["references"] if r["status"].startswith("confirmed from the file")]
        proved = case.get("proved_by_file", ["Water and the small town"])
        if (len(report["references"]) != 6 or sorted(own) != proved
                or sum(r["status"].split(";")[0] == "found" for r in report["references"])
                != 6 - len(proved) - case.get("by_link", 0)):
            return "should find all 6 references"
        linked = sum(r["status"].startswith("confirmed by its link") for r in report["references"])
        if linked != case.get("by_link", 0):
            return f"expected {case.get('by_link', 0)} entries with no named author settled by link, got {linked}"
        named = sum("the journal, book or conference it names" in r["status"] for r in report["references"])
        if named != case.get("same_books", 0):
            return f"expected {case.get('same_books', 0)} book names settled by the reviewers, got {named}"
        if case.get("label") and case["label"] not in heading:
            return f"the result line should say {case['label']!r}: {heading}"
        if case.get("by_reviewers"):
            how = [c["cleared_by"] for c in cites.values() if c["text"] == case["by_reviewers"]]
            if how != ["two AI reviewers"]:
                return f"{case['by_reviewers']} must be cleared by the reviewers, not alone: {how}"
        plain = case.get("not_exact")
        if plain and any(plain in q["text"] and q["status"] == "exact" for q in report["quotes"]):
            return f"a quotation that differs from the source is reported as exact: {plain}"
        if case.get("claims_a_person"):
            how = {c["cleared_by"] for c in cites.values()}
            if how != {"two AI reviewers"}:
                return f"an AI reviewer's yes is recorded as something else: {sorted(how)}"
        if len(report["quotes"]) != case.get("quotes", 4):
            return f"should list {case.get('quotes', 4)} quotations, got {len(report['quotes'])}"
        return None
    if report["result"] != "FAIL" or report["exit_code"] != 1 or not heading.startswith("# FAIL"):
        return f"should fail but got {report['result']}, exit {report['exit_code']}"
    if case.get("shapes"):
        return _unnoticed(case, report)
    if case.get("says") and case["says"] not in report["said"]:
        return f"the tool does not say that {case['says']}"
    found = case.get("unfound")
    if found and any(found in q["text"] and q["status"] == "exact" for q in report["quotes"]):
        return f"a quotation from a file that was not read is reported as found: {found}"

    def said(problem):
        about = [problem["what"]]
        for cid in problem["citation_ids"]:
            about += [cites[cid]["text"], cites[cid]["sentence"]]
        return " ".join(" ".join(about).split())

    def named(text):
        return any(n.casefold() in text.casefold() for n in case["names"])

    # A reviewer's listed mention stays uncleared while its own citation is, so that is no second fault.
    open_text = _words(" ".join(c["sentence"] for c in cites.values() if c["status"] != "cleared"))
    problems = [p for p in report["problems"] if p["kind"] != "mention_not_cited" or "mention_not_cited" in case["kinds"]
                or _words(p["what"].split('"')[1]) not in open_text]
    report = dict(report, problems=problems)
    listed = [f"{p['kind']}: {p['what']}" for p in problems]

    kinds = {p["kind"] for p in report["problems"]}
    if case["kinds"]:
        if kinds - case["kinds"]:
            return f"something else also failed: {sorted(kinds - case['kinds'])}: {listed[:4]}"
        first = {"evidence_not_in_text", "source_changed", "quote_wrong_source"} & case["kinds"]
        wanted = first or case["kinds"] - {"not_reviewed", "no_passage"} or case["kinds"]
        if not (case.get("any_kind") and kinds) and not wanted <= kinds:
            return f"expected {sorted(wanted)}, got {sorted(kinds)}: {listed[:4]}"
    stray = [p for p in report["problems"] if not named(said(p))]
    if stray and not case.get("skip_b"):
        return f"a problem does not name the faulty item: {stray[0]['kind']}: {stray[0]['what'][:200]}"
    if not any(named(said(p)) for p in report["problems"]):
        return f"the faulty item is not named: {listed[:3]}"
    open_ones = [c for c in cites.values() if c["status"] != "cleared"]
    if case["left"] is not None and len(open_ones) != case["left"]:
        return (f"expected {case['left']} citations not cleared, got {len(open_ones)}: "
                f"{[(c['text'], c['status']) for c in open_ones]}")
    return None


# The gate refuses a file too short to be the work, so each copy is filled out to a believable length.
_LENGTHS = dict.fromkeys(SOURCE_FILES.values(), 1050)


def _fill_out(folder: Path, skip=()) -> None:
    for name, words in _LENGTHS.items():
        if name in skip:
            continue
        path = folder / name
        text = path.read_text(encoding="utf-8")
        lines = [f"Plot {n} was watched through the wet months and its level was written down each morning "
                 f"by the same two neighbours." for n in range(1, words // 21 + 2)]
        if name.endswith(".html"):
            text = text.replace("</body>", "".join(f"<p>{line}</p>\n" for line in lines) + "</body>")
        else:
            text = text.rstrip("\n") + "\n\n" + "\n\n".join(lines) + "\n"
        path.write_text(text, encoding="utf-8")


def run_case(case: dict, clean: bool, scratch: Path) -> str | None:
    root = Path(tempfile.mkdtemp(dir=scratch))
    try:
        shutil.copytree(HERE / "sources", root / "sources")
        shutil.copy(HERE / "article.md", root / "article.md")
        for edit in case["edits"]:
            _edit(root, edit)
        _fill_out(root / "sources", case.get("short", ()))
        if case.get("recode"):
            path = root / "sources" / case["recode"]
            path.write_bytes(path.read_text(encoding="utf-8").encode("latin-1"))
        for name, text in case.get("tail", {}).items():
            with (root / "sources" / name).open("a", encoding="utf-8") as out:
                out.write(text)
        return _judge(case, _Run(root, case).run(), clean)
    except Exception as exc:  # a crash in one case is that case failing
        return f"{type(exc).__name__}: {' '.join(str(exc).split())[:300]}"


def _exit_codes(scratch: Path) -> list[str]:
    """The command a person runs must say pass and fail through its exit code too."""
    root = Path(tempfile.mkdtemp(dir=scratch))
    shutil.copytree(HERE / "sources", root / "sources")
    shutil.copy(HERE / "article.md", root / "article.md")
    _fill_out(root / "sources")
    _Run(root, CLEAN[0]).run()

    def report():
        return subprocess.run([sys.executable, str(SKILL / "run.py"), "paper", "report", "--work",
                               str(root / "work")], capture_output=True, text=True, timeout=60).returncode

    out = []
    good = report()
    if good != 0:
        out.append(("exit code of a passing report", f"{good}, not 0"))
    _edit(root, _paper("within 30 hours", "within 20 hours"))
    bad = report()
    if bad != 1:
        out.append(("exit code of a failing report", f"{bad}, not 1"))
    return out


# ---- the older attribution checker -------------------------------------------

_ALPHA = """## 1. Water

The trial beds on the north side of the street drained in about 30 hours after an ordinary autumn storm.

## 2. Costs

The basins cost 14.5 thousand to build and did not need a new drain under the carriageway.

[contested] The gravel layer doubles the storage of every basin on the street.

Morrow found the sedges survived the second winter without any watering at all.
"""
_BETA = "The rushes on the south verge were replanted twice before they finally took hold.\n"
_WATER = "The trial beds on the north side of the street drained in about 30 hours after an ordinary autumn storm."
_COST = "The basins cost 14.5 thousand to build and did not need a new drain under the carriageway."

# (name, cited source, cited author, locator, expected verdict)
CHECKER = [
    ("exact quotation", "alpha", "Ines Vale", _WATER, "confirmed"),
    ("late word changed", "alpha", "Ines Vale", _WATER.replace("autumn", "winter"), "quote_not_found"),
    ("number changed", "alpha", "Ines Vale", _WATER.replace("30", "20"), "quote_not_found"),
    ('"not" dropped', "alpha", "Ines Vale", _COST.replace(" not ", " "), "quote_not_found"),
    ("added final clause", "alpha", "Ines Vale", _WATER[:-1] + " every time.", "quote_not_found"),
    ("capital changed", "alpha", "Ines Vale", _WATER.replace("trial beds", "Trial Beds"), "quote_not_found"),
    ("cut inside a number", "alpha", "Ines Vale", "The basins cost 14", "quote_not_found"),
    ("cut inside a word", "alpha", "Ines Vale", _WATER[:-4], "quote_not_found"),
    ("edited with ...", "alpha", "Ines Vale", "The trial beds ... drained in about 30 hours", "quote_not_found"),
    ("quotation from another source", "alpha", "Ines Vale",
     "The rushes on the south verge were replanted twice", "wrong_source"),
    ("contested passage stated as fact", "alpha", "Ines Vale",
     "The gravel layer doubles the storage of every basin", "opposite_sense"),
    ("another author named", "alpha", "Ines Vale", "the sedges survived the second winter", "wrong_author"),
    ("author named correctly", "alpha", "Tobin Morrow", "survived the second winter without any watering",
     "confirmed"),
    ("wrong section", "alpha", "Ines Vale", "## 1. Water :: " + _COST, "wrong_locator"),
    ("source file missing", "gone", "Ines Vale", _WATER, "unverifiable_source"),
]


def _approvals(led, proposed: dict) -> list:
    """A person may not approve a citation that fails its check without saying so."""
    from concordance.ledger import LedgerError

    curator = led.register_actor("human", "curator")

    def approve(name, **how):
        try:
            led.decide("attribution", proposed[name], "approve", curator, **how)
        except LedgerError as exc:
            return str(exc)
        return None

    out = []
    refused = approve("exact quotation")
    if refused:
        out.append(("approval: a citation that checks out", f"was refused: {refused}"))
    for label, name in (("wrong author", "another author named"), ("wrong section", "wrong section")):
        if approve(name, rationale="a reason, but no override") is None:
            out.append((f"approval: {label}", "was approved without the override"))
            continue
        if approve(name, despite_failed_check=True) is None:
            out.append((f"approval: {label}", "was approved with the override and no reason"))
            continue
        refused = approve(name, despite_failed_check=True, rationale="made-up reason for the proof")
        if refused:
            out.append((f"approval: {label}", f"was refused even with the override: {refused}"))
    return out


def run_checker_cases(scratch: Path) -> list[str]:
    """Names and reasons of the attribution cases that came out wrong."""
    from concordance.attribution_check import run_checks
    from concordance.ingest import ingest_file
    from concordance.ledger import Ledger

    root = Path(tempfile.mkdtemp(dir=scratch))
    (root / "alpha.md").write_text(_ALPHA, encoding="utf-8")
    (root / "beta.md").write_text(_BETA, encoding="utf-8")
    led = Ledger.open(root / "ledger.db")
    try:
        agent = led.register_actor("agent", "extractor")
        ids = {name: ingest_file(led, root / f"{name}.md", agent) for name in ("alpha", "beta")}
        ids["gone"] = led.add_source("note", "gone", agent, locator="gone.md", meta={"origin_path": "gone.md"})
        claims, proposed = {}, {}
        for number, (name, source, author, locator, _want) in enumerate(CHECKER):
            claim = led.propose_claim(f"Acceptance checker claim {number}.", "event", agent)
            claims[claim] = number
            proposed[name] = led.propose_attribution(claim, ids[source], "confirmed", agent,
                                                     cited_locator=locator, cited_author=author)
        results = run_checks(led, root)
        approvals = _approvals(led, proposed)
    finally:
        led.close()
    got = {int(re.search(r"\d+", r["label_guess"]).group()): r["detected_verdict"] for r in results}
    return approvals + [(f"checker: {name}", f"expected {want}, got {got.get(number)}")
                        for number, (name, _s, _a, _l, want) in enumerate(CHECKER) if got.get(number) != want]


# ---- the stage ---------------------------------------------------------------

@contextlib.contextmanager
def _remembering():
    """Work out each unchanged thing once.

    Every ``paper`` command reads the paper and the sources afresh, and every
    case runs a dozen commands. The answers for the same text and the same file
    are kept for the run; an edited file is different bytes and is read again.
    """
    from concordance import paper, paper_held, paper_inventory, source_text

    build, load = paper_inventory.build, source_text.load_source
    inventories: dict = {}
    sources: dict = {}

    def built(path):
        key = str(path), Path(path).read_bytes()
        if key not in inventories:
            inventories[key] = pickle.dumps(build(path))
        return pickle.loads(inventories[key])

    def loaded(path):
        path = Path(path)
        try:
            key = path.suffix, path.read_bytes()
        except OSError:
            return load(path)
        if key not in sources:
            sources[key] = load(path)
        return dataclasses.replace(sources[key], path=path)

    changed = [(paper_inventory, "build", built), (source_text, "load_source", loaded)]
    for module, name, also in ((paper_held, "squash", paper), (paper_inventory, "_visible", None),
                               (paper_inventory, "_unaccented", None), (paper_inventory, "plain", None)):
        kept = functools.lru_cache(maxsize=None)(getattr(module, name))
        changed.append((module, name, kept))
        if also:
            changed.append((also, name, kept))
    originals = [(module, name, getattr(module, name)) for module, name, _new in changed]
    try:
        for module, name, new in changed:
            setattr(module, name, new)
        yield
    finally:
        for module, name, old in originals:
            setattr(module, name, old)


def run(log, parts: str = "all", first_fail: str | None = None) -> dict:
    """Run every case. Returns counts and (name, reason) for each that came out wrong.

    ``parts`` "ledger" leaves out the paper cases and "paper" the checker cases.
    ``first_fail`` stops at the first wrong case, trying first those whose name
    it matches: a weakened copy is caught by any one case.
    """
    from concordance import references

    catalog = json.loads((HERE / "catalog.json").read_text(encoding="utf-8"))
    original = references.default_fetch
    failures: list[str] = []
    waiting: list = []
    cases = [(label, case) for label, group in (("clean", CLEAN), ("fault", FAULTS), ("harmless", HARMLESS))
             for case in group]
    if first_fail:
        cases.sort(key=lambda item: not re.search(first_fail, item[1]["name"]))

    def paper_cases(scratch):
        for label, case in cases:
            pages = dict(catalog["pages"], **case.get("pages", {}))
            fake = _fetcher(dict(catalog, pages=pages), case.get("down"), case.get("record"))
            references.default_fetch = lambda fake=fake: fake
            wrong = run_case(case, label != "fault", scratch)
            log.write(f"STEP 7 paper {label}: {case['name']}: {'ok' if not wrong else wrong}")
            if case.get("waiting"):
                # A known gap stays visible, and the mark cannot outlive the fix.
                if wrong:
                    waiting.append((f"paper {label}: {case['name']}", case["waiting"]))
                    continue
                wrong = "now comes out right: remove its waiting mark"
            if wrong:
                failures.append((f"paper {label}: {case['name']}", wrong))
                if first_fail is not None:
                    return

    def other_cases(label, check, scratch):
        try:
            wrong_list = check(scratch)
        except Exception as exc:
            wrong_list = [(label, f"{type(exc).__name__}: {' '.join(str(exc).split())[:300]}")]
        for name, wrong in wrong_list:
            log.write(f"STEP 7 {name}: {wrong}")
            failures.append((name, wrong))

    with tempfile.TemporaryDirectory(prefix="concordance-paper-") as tmp:
        scratch = Path(tmp)
        try:
            if parts != "paper":
                other_cases("checker", run_checker_cases, scratch)
            if parts != "ledger" and not (first_fail is not None and failures):
                with _remembering():
                    paper_cases(scratch)
                if not (first_fail is not None and failures):
                    # The child process makes no lookups: "report" reads the saved ones.
                    fake = _fetcher(catalog, None)
                    references.default_fetch = lambda: fake
                    other_cases("exit codes", _exit_codes, scratch)
        finally:
            references.default_fetch = original
    held_back = [name.split(":")[0] for name, _why in waiting]
    return {"clean": len(CLEAN), "faults": len(FAULTS) - held_back.count("paper fault"),
            "harmless": len(HARMLESS) - held_back.count("paper harmless"),
            "checker": len(CHECKER), "failures": failures, "waiting": waiting}
