"""One quotation against one source file: are these the source's words?

    python3 run.py quote --source FILE --quote "..."
"""
from __future__ import annotations

import argparse

from . import paper, source_text as st

NOTE = "This checks wording, not whether the passage supports your point."


def _answer(label: str, lines: list, code: int) -> int:
    print(label)
    for line in lines:
        print(line)
    print(NOTE)
    return code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="run.py quote", description="Check one quotation against one source.")
    parser.add_argument("--source", required=True, help=".md, .txt, .html or .pdf")
    parser.add_argument("--quote", required=True, help="the quoted words, without the surrounding marks")
    args = parser.parse_args(argv)
    words = args.quote.strip()
    try:
        source = st.load_source(args.source)
    except (st.SourceError, OSError, ValueError) as exc:
        return _answer("not checked", [f"The source was not read: {exc}"], 2)
    if not st.fold(words):
        return _answer("not checked", ["There are no words to look for."], 2)

    how, matches = paper._find(st, source, words)

    def sentences(found):
        return [f"Source sentence: {' '.join(m.context.split())}" for m in found[:3]]

    if how == "exact":
        same = any(m.same_marks for m in matches)
        return _answer("exact" if same else "same words, different spacing or quote marks", sentences(matches), 0)
    if how == "edited":
        left_out = [w for w in matches[0].omitted if w]
        lines = sentences(matches) + ([f"Left out of the quotation: {' / '.join(left_out)}"] if left_out else [])
        return _answer("edited", lines, 1)
    hint = st.closest(source, words)
    lines = [f"Closest passage (a hint, not a match): {hint.passage}"] if hint else ["Nothing close was found."]
    return _answer("not found", lines, 1)


if __name__ == "__main__":
    raise SystemExit(main())
