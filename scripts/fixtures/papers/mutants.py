"""Deliberately weakened copies of the skill. The acceptance proof must fail every one.

``python3 run.py acceptance --mutants [gate|matcher|references|ledger]`` copies the skill to a temporary folder,
applies one weakening, runs the proof there and expects it to fail. A weakening
whose text or function is no longer in the module counts as a failure too, so
this list cannot silently go out of date.

Each copy runs only the part of the proof its weakening can touch, and stops at
the first case that fails. The third item of an entry names the cases likely to
fail, which are tried first; it changes the time taken and never the verdict.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SKILL = Path(__file__).resolve().parents[3]
APPEND = None   # in place of the old text: add code at the end of the module

_SOURCE = "scripts/concordance/source_text.py"
_REFS = "scripts/concordance/references.py"
_INV = "scripts/concordance/paper_inventory.py"
_PAPER = "scripts/concordance/paper.py"
_CHECK = "scripts/concordance/attribution_check.py"
_LEDGER = "scripts/concordance/ledger.py"

# The parts of the proof a weakening in each group can change.
_PARTS = {"gate": "paper", "matcher": "all", "references": "paper", "ledger": "ledger"}


def _add(file, code):
    return [(file, APPEND, code)]


def _swap(file, old, new):
    return [(file, old, new)]


MUTANTS = [
    # -- matching words in a source
    ("match ignores case", _swap(_SOURCE, "                at = h.find(needle)\n",
                                 "                h, needle = h.lower(), needle.lower()\n                at = h.find(needle)\n")),
    ("raised digits read as ordinary digits", _add(_SOURCE, """
_kept_raised = find_quote
def find_quote(source, quote):
    found = _kept_raised(source, quote)
    if found:
        return found
    import dataclasses
    blocks = [dataclasses.replace(b, text=b.text.replace(_RAISED, "").replace(_END, "").translate(_PLAIN))
              for b in source.blocks]
    return _kept_raised(dataclasses.replace(source, blocks=blocks, _cache={}), quote)
"""), "raised power"),
    ("matches inside words", _add(_SOURCE, """
_kept_starts, _kept_ends = _starts_clean, _ends_clean
def _starts_clean(h, k, long):
    if 0 < k < len(h) and (h[k - 1].isalpha() and h[k].isalpha()):
        return True
    return _kept_starts(h, k, long)
def _ends_clean(h, k, long):
    if 0 < k < len(h) and (h[k - 1].isalpha() and h[k].isalpha()):
        return True
    return _kept_ends(h, k, long)
""")),
    ("matches inside numbers", _add(_SOURCE, """
_kept_starts, _kept_ends = _starts_clean, _ends_clean
def _starts_clean(h, k, long):
    if 0 < k < len(h) and (h[k - 1].isdigit() or h[k].isdigit()):
        return True
    return _kept_starts(h, k, long)
def _ends_clean(h, k, long):
    if 0 < k < len(h) and (h[k - 1].isdigit() or h[k].isdigit()):
        return True
    return _kept_ends(h, k, long)
""")),
    ("only the first 8 words of a quotation compared", _add(_SOURCE, """
_kept_exact = _find_exact
def _find_exact(source, quote):
    return _kept_exact(source, " ".join(quote.split()[:8]))
""")),
    ('"not" ignored on both sides', _add(_SOURCE, """
_kept_without_not = find_quote
def find_quote(source, quote):
    found = _kept_without_not(source, quote)
    if found:
        return found
    import dataclasses
    blocks = [dataclasses.replace(b, text=b.text.replace(" not ", " ")) for b in source.blocks]
    return _kept_without_not(dataclasses.replace(source, blocks=blocks, _cache={}), quote.replace(" not ", " "))
""")),
    ("a quotation 90 percent alike is accepted", _add(_SOURCE, """
_kept_find = find_quote
def find_quote(source, quote):
    found = _kept_find(source, quote)
    if found:
        return found
    wanted = fold(quote).split()
    for index in range(len(source.blocks)):
        words = source.folded(index)[0].split()
        for at in range(max(1, len(words) - len(wanted) + 1)):
            part = words[at:at + len(wanted)]
            if difflib.SequenceMatcher(None, wanted, part).ratio() >= 0.9:
                block = source.blocks[index]
                return [Match(True, " ".join(part), block.text, block.heading_path, block.page, index)]
    return []
""")),
    ("only the first occurrence in a block is looked at", _add(_SOURCE, """
_kept_occurrences = _occurrences
def _occurrences(*args, **kwargs):
    for item in _kept_occurrences(*args, **kwargs):
        yield item
        return
""")),
    ('"..." may join words from any distance', _swap(_SOURCE, "places.append((following, 0))", "places.extend((n, 0) for n in range(following, len(source.blocks)))")),
    # -- reference entries
    ("a file that is not UTF-8 read anyway", _swap(_SOURCE, 'text = raw.decode("utf-8-sig")\n',
                                                  'text = raw.decode("utf-8-sig", "replace")\n'), "not UTF-8"),
    ("any similar title accepted", _add(_REFS, """
_kept_confirm = _confirm
def _confirm(entry, record):
    import difflib
    out, title = _kept_confirm(entry, record), record["title"].lower()
    match = difflib.SequenceMatcher(None, title, entry.lower(), autojunk=False).find_longest_match()
    if out["problems"] == ["the title is different"] and match.size >= len(title) // 2:
        out["problems"] = []
    return out
"""), "one word off"),
    ("author check skipped", _add(_REFS, """
_kept_confirm = _confirm
def _confirm(entry, record):
    out = _kept_confirm(entry, record)
    out["problems"] = [p for p in out["problems"] if not p.startswith("not on the record")]
    return out
"""), "invented author"),
    ("a failed lookup counted as found", _add(_REFS, """
_kept_check = check_reference
def check_reference(ref, fetch=None):
    result = _kept_check(ref, fetch)
    if result.status == "not_checked" and not result.needs_file_proof:
        result.status = "found"
    return result
"""), "lookup cannot be completed"),
    ("a DOI that does not exist counted as found", _add(_REFS, """
_kept_check = check_reference
def check_reference(ref, fetch=None):
    result = _kept_check(ref, fetch)
    if "does not exist" in result.note:
        result.status = "found"
    return result
"""), "does not exist"),
    ("an entry with no DOI, link or file counted as found", _add(_REFS, """
_kept_check = check_reference
def check_reference(ref, fetch=None):
    result = _kept_check(ref, fetch)
    if result.needs_file_proof:
        result.status = "found"
    return result
"""), "no digital text"),
    ("a book the record does not name accepted", _add(_REFS, """
def _host_confirmed(ref, result):
    return result
"""), "invented book"),
    ("a number after a full stop given to the next sentence", _swap(_INV, "        marks = _MARKS.match(text, end)\n",
                                                                  "        marks = None\n"), "after the full stop"),
    ("a longer book title that contains the real one accepted", _add(_REFS, """
_kept_container = _unnamed_container
def _unnamed_container(ref, record):
    said = _book_key(_after_title(ref, record.get("title") or ""))
    if any(_book_key(book) and _book_key(book) in said for book in record.get("venues") or []):
        return ""
    return _kept_container(ref, record)
"""), "contains the real one"),
    ("an unreadable reference entry silently dropped", _swap(_INV, 'problem("unread_entry", ', '(lambda *a: None)("unread_entry", ')),
    ("citation matched to the first entry, whatever it names", _add(_INV, """
_kept_match = _Refs.match
_Refs.match = lambda self, names, year="", etal=False: self.records[:1]
""")),
    ("a citation with no entry not reported", _swap(_INV, 'problem("no_reference_entry", ', '(lambda *a, **k: None)("no_reference_entry", ')),
    # -- the paper gate
    ("a missing source counted as fine", _swap(_PAPER, 'if not ref["cited"] or rid in loaded:\n            continue\n        refused',
                                                 'if True:\n            continue\n        refused')
     + _swap(_PAPER, 'elif cite["id"] in by_review and cite["id"] in reviewed:',
             'elif cite["id"] in by_review and cite["id"] in reviewed or any(r not in loaded for r in cite["reference_ids"]):'),
     "no digital text|catalog page"),
    ("a source file with no record accepted", _add(_PAPER, """
_kept_sources = _sources
def _sources(work, inv=None, reports=None):
    loaded, broken, _loose = _kept_sources(work, inv, reports)
    return loaded, broken, []
"""), "dropped in the folder"),
    ("not-checked counted as passed", _swap(_PAPER, "passed = not problems and all(c[\"status\"] == \"cleared\" for c in citations)",
                                           "passed = all(p[\"kind\"] in NOT_CHECKED for p in problems)"), "no digital text|one reviewer"),
    ("a quotation from any source accepted", _swap(_PAPER, "for rid in wanted:\n            if rid in loaded:", "for rid in loaded:\n            if rid in loaded:"), "wrong source"),
    ("a passage not in the source accepted", _add(_PAPER, """
_kept_entry = _passage_entry
def _passage_entry(st, source, words, label):
    return _kept_entry(st, source, words, label) or {"for": label, "passage": words, "context": words, "section": ""}
"""), "passage that is not"),
    ("one reviewer is enough", _swap(_PAPER, 'for who in "AB":\n            answers', 'for who in "A":\n            answers'), "only one reviewer answers"),
    ("a reviewer's no ignored", _swap(_PAPER, 'said = [h for h in history if h["verdict"] == "not_supported"',
                                   'said = [h for h in [] if h["verdict"] == "not_supported"'), "says no"),
    ("one person allowed to be both reviewers", _add(_PAPER, """
_kept_one = _one_reviewer_problems
def _one_reviewer_problems(items, stored):
    return []
""") + _swap(_PAPER, 'if names["A"] & names["B"]:', "if False:"), "same reviewer"),
    ("one person allowed to do both readings", _swap(_PAPER, 'if names["A"] & names["B"]:', "if False:"), "both readings"),
    ("reviewer evidence not checked", _add(_PAPER, """
_kept_evidence = _evidence_in
def _evidence_in(evidence, item):
    return True
"""), "evidence"),
    ("evidence of one word accepted", _swap(_PAPER, "MIN_EVIDENCE_WORDS = 4", "MIN_EVIDENCE_WORDS = 1"), "three words"),
    ("evidence from one source enough", _swap(_PAPER, "return bool(sources) and all(", "return bool(sources) and any("), "two sources"),
    ("the paper's hash not checked", _swap(_PAPER, 'if saved["paper_sha256"] != inv["paper_sha256"]:', "if False:")
     + _swap(_PAPER, 'elif data["paper_sha256"] != inv["paper_sha256"]:', "elif False:"), "paper edited"),
    ("a source file's hash not checked", _swap(_PAPER, 'elif pi.sha256_file(path) != record["sha256"]:', "elif False:")
     + _swap(_PAPER, 'if loaded[rid].sha256 != record["sha256"]:', "if False:"), "source edited"),
    ("a catalog page accepted as the work", _swap(_PAPER, "if _NEVER.match(host) or _NEVER_PATH.match(where):", "if False:"), "catalog page"),
    ("the length floor for sources removed", _swap(_PAPER, "if words >= LEAST_WORDS else", "if True else"), "too short"),
    ("title and author check removed", _add(_PAPER, """
_kept_not_the_work = _not_the_work
def _not_the_work(source, ref, result, *, reports=None, ending=""):
    return ""
"""), "hand-added"),
    ("author not looked for in a source file", _swap(_PAPER, 'if ref["authors"] and not result.get("no_author") and',
                                                       "if False and"), "author's name"),
    ("title not looked for in a source file", _swap(_PAPER, 'if f" {title} " not in start and', "if False and"), "without the title"),
    ("a later yes overrides a no", _add(_PAPER, """
_kept_standing = _standing_refusals
def _standing_refusals(item, history):
    latest = {(h["reviewer"], h["item"]): h for h in history}
    return _kept_standing(item, list(latest.values()))
"""), "followed by a"),
    ("a trivial edit reopens a no", _add(_PAPER, """
_kept_key = _sentence_key
def _sentence_key(claim):
    return claim
"""), 'a "no", then'),
    ("an edit elsewhere in the paper reopens a no", _add(_PAPER, """
_kept_no = _standing_refusals
def _standing_refusals(item, history):
    now = _paper_key(item["text"]) if "text" in item else ""
    return _kept_no(item, [h for h in history if not h.get("paper") or h["paper"] == now])
"""), "edit in another section"),
    ("a trimmed passage reopens a no", _swap(_PAPER, "return run >= min(5, max(1, (shorter + 1) // 2))", "return a == b"), "trimmed"),
    ("a second no is not final", _swap(_PAPER, "return said if len(tried) >= 2 else []", "return []"), "second"),
    ("quotations clear without the reviewers", _add(_PAPER, """
_kept_review = _review_problems
def _review_problems(items, history):
    problems, cleared = _kept_review([i for i in items if i.get("kind") != "quotation"], history)
    cleared.update(c for i in items if i.get("kind") == "quotation" for c in i["citation_ids"])
    return problems, cleared
"""), "quotation cut|calls false"),
    ("a quotation judged misleading is accepted", _swap(_PAPER, 'verdict = STORED[ANSWERS.get(item.get("kind"), STORED).index(r["verdict"])]',
                                                      'verdict = "supported" if item.get("kind") == "quotation" else STORED[ANSWERS.get(item.get("kind"), STORED).index(r["verdict"])]'),
     "calls false"),
    ("reviewers not shown what stands around a quotation", _swap(_PAPER, "before, after, lead = match.before, match.after, match.lead",
                                                              'before, after, lead = "", "", ""'), "next sentence"),
    ("reviewers not warned about a quotation", _swap(_PAPER, '"warnings": list(dict.fromkeys(warnings)),', '"warnings": [],'),
     "warned"),
    ("a reviewer's answer that a file is not the work ignored",
     _swap(_PAPER, "problems += identity_problems + review_problems", "problems += review_problems"), "not the work"),
    ("an AI reviewer's yes recorded as a person's", _swap(_PAPER, 'cleared_by="two AI reviewers")',
                                                          'cleared_by="a person")'), "claim to be a person"),
    ("reviewers shown only the sentence", _swap(_PAPER, 'claim = _cited_at(inv, cite)\n', 'claim = cite["sentence"]\n')
     + _swap(_PAPER, '"claim": claim, "text": inv["text"],', '"claim": claim, "text": cite["sentence"],'),
     "abbreviation's full stop|referent"),
    ("reviewers not shown the paper", _swap(_PAPER, '"claim": claim, "text": inv["text"],',
                                            '"claim": claim, "text": claim,'), "lead-in that reverses"),
    ("a co-author found anywhere in the file proves the entry", _swap(_PAPER,
     'start = f" {_opening(loaded[ref[\'id\']])} "',
     'start = f" {squash(\' \'.join(b.text for b in loaded[ref[\'id\']].blocks))} "'), "only in the file's bibliography"),
    ("no author named and a dead link let through on the file alone", _swap(_REFS,
     "if not _cited_names(ref) and not result.no_author:", "if False:"), "link cannot be opened"),
    ("an author the linked page names not noticed", _swap(_REFS, "        if left_out:\n", "        if False:\n"),
     "the linked page names"),
    ("reviewers not told that an entry names no author", _swap(_PAPER, '"named_work", "no_named_author",', '"named_work",'),
     "last line names"),
    ("a silent file still proves its entry", _swap(_PAPER, "_file_may_prove(inv, results, loaded) - silent",
                                                  "_file_may_prove(inv, results, loaded)"), "invented conference"),
    ("an approval outlives the source file", _swap(_PAPER, "json.dumps([kind, shown, words, sorted(shas)])",
                                                  "json.dumps([kind, shown, words])"), "refutes the claim"),
    ("one yes enough to call two names the same book", _swap(_PAPER,
     'if i["kind"] == "book" and not _review_problems([i], history)[0]}',
     'if i["kind"] == "book" and any(h["item"] == i["key"] and h["verdict"] == "supported" for h in history)}')
     + _swap(_PAPER, "identity_problems, _ = _review_problems(asked, history)",
             "identity_problems, _ = _review_problems(works, history)"), "one meeting|names are one"),
    ("a no about a book name taken as a yes", _swap(_PAPER,
     'verdict = STORED[ANSWERS.get(item.get("kind"), STORED).index(r["verdict"])]\n',
     'verdict = "supported" if item.get("kind") == "book" else STORED[ANSWERS.get(item.get("kind"), STORED).index(r["verdict"])]\n'),
     "invented book|contains the real one"),
    ("only the heading nearest a claim shown to reviewers", _swap(_PAPER, '"paper": text,\n',
     '''"paper": re.sub(r"(?m)^(#+) .*\\n+(?=\\1#)", "", text),\n'''), "heading above its sub-section"),
    ("the source file cut down to the passages", _swap(_PAPER, '.write_text(_whole_text(loaded[rid]), encoding="utf-8")',
     '.write_text("".join(_whole_text(loaded[rid]).splitlines(True)[:5]), encoding="utf-8")'), "source denies"),
    ("any words passed over beside a cited author", _swap(_PAPER, "left = paper_held.beyond_reporting(shown, left)       #",
     "left = []       #"), "unlisted author beside"),
    ("a name called a source let through unchecked", _swap(_PAPER,
     '\\\n                and _covered(inv, numbered[item["paragraph"]], item["text"], citations):', ":"), "named again with no passage"),
    ("reviewers not given the source files", _swap(_PAPER, 'if "sources" in item:', "if False:"), "source denies"),
    ("a venue checked only after In or for a part of a book", _swap(_REFS,
     'if not names and not led and not check_numbers:',
     'if not led and not check_numbers:'), "invented journal|without .In. on a real"),
    ("words counted once, not copy by copy", _swap(_INV, "not_shown = list(dict.fromkeys(not_shown + list(lost)))",
                                                   "pass"), "same number stands elsewhere"),
    ("held items ignored", _add(_PAPER, """
_kept_reading = _reading_problems
def _reading_problems(*args):
    out, cleared, again = _kept_reading(*args)
    return [p for p in out if p["kind"] not in ("held", "held_is_a_source", "quote_no_citation")], cleared, again
"""), "held item|unlisted"),
    ("one reviewer enough to clear a held item", _swap(_PAPER, 'if not said and both == ["not_a_source"] * 2:',
     'if "not_a_source" in both:'), "held item"),
    ("a listed mention ignored", _swap(_PAPER,
     'if answer == NO_NEW or not _covered(inv, paragraph, row["words"], citations, plain=True):', "if False:"),
     "mention"),
    ("a good citation in the sentence covers any mention", _swap(_PAPER,
     'if not near or left:', "if not near:"),
     "good bracket"),
    ("a plain phrase covered whatever it names", _swap(_PAPER, "left = _names_outside(inv, paragraph, span, near, allowed(near))",
     "left = []"), "beside a cleared citation|dated study named|good bracket|unlisted author beside"),
    ("a name in lower case passed over beside a citation", _swap("scripts/concordance/paper_held.py",
     "out += _small_names(text, start, end)", "pass"), "name in lower case"),
    ("a figure passed over beside a citation", _swap("scripts/concordance/paper_held.py", "if word.islower() and not any(c.isdigit() for c in word):",
     "if word.islower() or word.isdigit():"), "dated study"),
    ("no new claim taken on one reviewer's word", _swap(_PAPER, 'if set(who) >= {"A", "B"}:', "if who:"), "only one reviewer says"),
    ("no new claim accepted for an author not cited", _swap(_PAPER, "if answer == NO_NEW or not _covered(",
     "if answer != NO_NEW and not _covered("), "uncited author"),
    ("every paragraph asked again after an edit", _swap(_PAPER, "(old if _para_key(p) in read else new)", "new"),
     "read again"),
    ("a changed paragraph counts as read", _add(_PAPER, """
_kept_para_key = _para_key
def _para_key(paragraph):
    return paragraph["kind"]
"""), "paper edited"),
    ("what is not plain text left out of the reading packet", _swap(_PAPER, '("paragraph", "kind", "text", "raw", "also")',
     '("paragraph", "kind", "text")'), "link address|comment|picture"),
    ("page headers never read", _add(_INV, """
_kept_read = read_paper
def read_paper(path):
    return [p for p in _kept_read(path) if p.kind != "header"]
"""), "page header"),
    ("one reading file accepted for both reviewers", _swap(_PAPER, "if sha and files.get(other) == sha:", "if False:"),
     "both reviewers"),
    ("a reading signed by the other reviewer accepted", _swap(_PAPER,
     'data.get("reviewer") not in (None, args.reviewer)', "False"), "handed in as"),
    ("a file's opening runs on into its own reference list", _add(_PAPER, """
def _before_references(source):
    return [(block, block.text) for block in source.blocks]
"""), "bibliography"),
    ("a title found anywhere in the source", _add(_PAPER, """
_kept_opening = _opening
def _opening(source):
    return squash(" ".join(block.text for block in source.blocks))
"""), "bibliography"),
    ("only reviewer A's mentions looked at", _swap(_PAPER, "for reading in history:\n        for row",
     'for reading in [h for h in history if h["reviewer"] == "A"]:\n        for row'), "listed by reviewer B"),
    ("headings left out of the reading packet", _swap(_PAPER, 'for p in inv["paragraphs"]:\n            entry =',
     'for p in [p for p in inv["paragraphs"] if p["kind"] != "heading"]:\n            entry ='), "clean|heading"),
    ("one reading of the paper is enough", _swap(_PAPER, 'for who in "AB":\n        mine = [h for h in history',
                                              'for who in "A":\n        mine = [h for h in history')
     + _swap(_PAPER, "answers, names, complete = {}, {}, {}", 'answers, names, complete = {"B": {}}, {"B": set()}, {"B": False}'),
     "only one reviewer reads|only one reading"),
    ("the report's exit code always 0", _swap(_PAPER, 'return 0 if report["result"] == "PASS" else 1', "return 0"), "clay|number changed"),
    ("the launcher's exit code always 0", _swap("run.py", "return 0 if result is None else int(result)", "return 0"), "number changed"),
    # -- the attribution checker and the ledger
    ("checker: a missing source counted as confirmed", _swap(_CHECK, '        out["reason"] = why\n        return out\n',
                                                            '        out["detected_verdict"] = "confirmed"\n        return out\n')),
    ("checker: contested passages ignored", _add(_CHECK, """
_kept_contested = _is_contested
def _is_contested(text):
    return False
""")),
    ("checker: other authors ignored", _add(_CHECK, """
_kept_author = _author_contradicted
def _author_contradicted(*args):
    return False
""")),
    ("checker: the cited section ignored", _add(_CHECK, """
_kept_locator = _locator_misplaces_quote
def _locator_misplaces_quote(*args):
    return False
""")),
    ("checker: an edited quotation confirmed", _swap(_CHECK, '"note": "a hint, not a match"})\n        return judged("quote_not_found")',
                                                     '"note": "a hint, not a match"})\n        return judged("confirmed")')),
    ("ledger: a failed citation approved without the override",
     _swap(_LEDGER, "if not despite_failed_check:", "if False:")),
    ("ledger: an agent may approve and set status", _swap(_LEDGER, 'if kind != "human":', 'if kind not in ("human", "agent"):')),
]


def apply(root: Path, edits) -> None:
    for file, old, new in edits:
        path = root / file
        text = path.read_text(encoding="utf-8")
        if old is APPEND:
            # A wrapper round a function that is gone would break the copy, not weaken it.
            for name in re.findall(r"^(?:def |_Refs\.)(\w+)", new, re.MULTILINE):
                if not re.search(rf"^\s*def {name}\(", text, re.MULTILINE):
                    raise LookupError(f"{file} no longer has {name}()")
            text = text.split('\nif __name__ == "__main__":')[0] + "\n" + new
        else:
            if old not in text:
                raise LookupError(f"text to weaken not found in {file}: {old.strip()[:60]!r}")
            text = text.replace(old, new)
        path.write_text(text, encoding="utf-8")


def group_of(edits) -> str:
    file = edits[0][0]
    if file == _SOURCE:
        return "matcher"
    if file in (_REFS, _INV):
        return "references"
    if file in (_CHECK, _LEDGER):
        return "ledger"
    return "gate"


def run_proof(edits, parts: str = "all", first_fail: str | None = None) -> tuple[bool, set, str]:
    """(passed, what failed, last line) for a copy of the skill with *edits*."""
    with tempfile.TemporaryDirectory(prefix="concordance-mutant-") as tmp:
        root = Path(tmp) / "skill"
        shutil.copytree(SKILL, root, ignore=shutil.ignore_patterns("__pycache__", "tests", "evals"))
        apply(root, edits)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        command = [sys.executable, str(root / "run.py"), "acceptance", "--out", str(Path(tmp) / "proof"),
                   "--parts", parts] + ([] if first_fail is None else ["--first-fail", first_fail])
        try:
            proc = subprocess.run(command, cwd=tmp, env=env, capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return False, {"timed out"}, "timed out"
        lines = (proc.stdout + proc.stderr).strip().splitlines() or ["no output"]
        failed = {line for line in lines if line.startswith("CASE FAIL [")}
        passed = lines[-1].startswith("ACCEPTANCE PASS")
        if not passed and not failed:
            failed = {lines[-1].replace(tmp, "")}
        return passed, failed, lines[-1]


def main(group: str = "all") -> int:
    chosen = [m for m in MUTANTS if group in ("all", group_of(m[1]))]
    passed, baseline, last = run_proof([])
    if not passed:
        print(f"note: the unweakened skill does not pass, so a mutant counts as caught "
              f"only when it fails something more: {sorted(baseline)}")

    def one(mutant):
        name, edits, *first = mutant
        kind = group_of(edits)
        try:
            # Stopping at the first failure is only sound when the unweakened skill has none.
            ok, failed, _ = run_proof(edits, _PARTS[kind], (first[0] if first else "(?!)") if passed else None)
        except LookupError as exc:
            return name, "NOT APPLIED", str(exc)
        known = {line.split("]")[0] for line in baseline}
        new = sorted(line for line in failed if line.split("]")[0] not in known)
        if ok or not new:
            return name, "SURVIVED", ""
        broken = [f for f in new if re.search(r"\b(NameError|SyntaxError|IndentationError|ImportError|TypeError|AttributeError)\b", f)]
        if broken:
            return name, "BROKEN", broken[0][:200]
        more = f" and {len(new) - 1} more" if len(new) > 1 else ""
        return name, "caught", new[0].removeprefix("CASE FAIL ")[:110] + more

    results = []
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
        for name, state, detail in pool.map(one, chosen):
            print(f"{state:11} {name}" + (f"  <- {detail}" if detail else ""), flush=True)
            results.append(state)
    caught = results.count("caught")
    ok = bool(chosen) and caught == len(chosen)
    print(f"MUTANTS {'PASS' if ok else 'FAIL'} group={group} mutants={len(chosen)} caught={caught}"
          + ("" if passed else " baseline=FAIL"))
    return 0 if ok and passed else 1
