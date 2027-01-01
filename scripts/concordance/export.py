"""Evidence-pack exporter for Concordance.

Stdlib only. Builds a deterministic snapshot of a ledger's warranted (approved,
non-withdrawn) claims and of every attribution checked against it, and renders
it as Markdown or as a single self-contained HTML document.

Determinism contract: identical ledger state always produces byte-identical
output. Dates come from stored events, never from the clock. No randomness and
no dependence on dict iteration order beyond explicit sorting.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

from .ledger import LedgerError, show_controls

__all__ = ["build_pack", "render_markdown", "render_html", "export_pack"]

FORMATS = ("md", "html")

_TITLE = "Concordance evidence pack"
_FOUND_MEANS = ("Found means the words are in the source. It does not mean the "
                "source supports the claim.")
_LABELS = (
    "Each claim starts with its status in square brackets: documented means a "
    "person marked it as backed by an approved quote; inferred means a person "
    "judged it a reasonable reading; contested means approved quotes stand on "
    "both sides; unresolved means no conclusion has been recorded. The word in "
    "brackets before a quote (SUPPORTS, CONTRADICTS, QUALIFIES or MISATTRIBUTED) "
    "says how the quote bears on the claim above it."
)
_SECTIONS = (
    ("Event claims", "event", "Claims that something happened."),
    ("Interpretations", "interpretation", "Claims about what something means."),
)
_CHECK_NOTE = (
    "Each citation here was checked against the text stored for the cited "
    "source: the quoted words and, where the stored text allows it, the author, "
    "section and sense. Source files were not read again, so a later change to "
    "one would not show. Names of reviewers are self-declared."
)
_NOTHING_FAILED = "Nothing. Every quote and citation above passed the word check."
_PLAIN_VERDICT = {
    "confirmed": "the citation is right",
    "quote_not_found": "the quote is not in any source",
    "wrong_source": "the quote comes from a different source",
    "wrong_author": "the wrong author is credited",
    "wrong_locator": "the wrong section is cited",
    "opposite_sense": "the source says the opposite",
    "unverifiable_source": "the citation cannot be checked",
}
_PLAIN_VERB = {"approve": "Approved", "reject": "Rejected", "withdraw": "Withdrawn"}
_QUOTE_NOTE = {
    "found": "",
    "not_found": "NOT FOUND in the stored source text.",
    "unverified": "NOT CHECKED: the source has no stored text.",
}


def _attributions(led, claim_texts) -> list[dict]:
    events = led.events()
    names = {e["payload"]["actor_id"]: e["payload"]["name"]
             for e in events if e["event_type"] == "actor.registered"}
    proposed, decisions = [], {}
    for event in events:
        payload = event["payload"]
        if event["event_type"] == "attribution.proposed":
            proposed.append(payload)
        elif (event["event_type"].startswith("decision.")
              and payload.get("target_type") == "attribution"):
            decisions.setdefault(payload["target_id"], []).append({
                "verb": payload["verb"], "ts": event["ts"],
                "name": names.get(event["actor_id"], f"actor {event['actor_id']}"),
                "rationale": payload.get("rationale") or "",
                "despite_failed_check": bool(payload.get("despite_failed_check")),
            })
    titles = _sources(led)
    return [
        {
            "id": p["attribution_id"],
            "claim_id": p["claim_id"],
            # Only warranted claims have their wording repeated in a pack.
            "claim_text": claim_texts.get(p["claim_id"]),
            "verdict": p["verdict"],
            "source_id": p["cited_source_id"],
            "source_title": titles[p["cited_source_id"]]["title"],
            "cited_author": p.get("cited_author") or "",
            "decisions": decisions.get(p["attribution_id"], []),
            **led.check_attribution(p["attribution_id"]),
        }
        for p in sorted(proposed, key=lambda p: p["attribution_id"])
    ]


def _sources(led) -> dict[int, dict]:
    return {
        e["payload"]["source_id"]: {
            "id": e["payload"]["source_id"],
            "title": e["payload"]["title"],
            "sha256": e["payload"].get("content_sha256") or "",
            "has_text": led.saved_source(e["payload"]["source_id"]) is not None,
        }
        for e in led.events() if e["event_type"] == "source.added"
    }


def _earlier_note(edge, esc) -> str:
    old = edge.get("approved_for_earlier_wording")
    if old is None:
        return ""
    return f'This quote was approved for earlier wording of the claim: "{esc(old)}"'


def _problems(claims, attributions) -> list[str]:
    """Everything that failed or was not checked, in plain words."""
    out = []
    for claim in claims:
        number, text = claim["id"], claim["text"]
        for edge in claim["evidence"]:
            note = _QUOTE_NOTE[edge.get("quote_check", "unverified")]
            if note:
                out.append(f'Claim {number}, quote from {edge["source_title"]}: '
                           f'{note} "{edge["quote_text"]}"')
            earlier = _earlier_note(edge, str)
            if earlier:
                out.append(f'Claim {number}, quote from {edge["source_title"]}: {earlier}')
        if not claim["evidence"]:
            out.append(f"Claim {number} has no approved quote, so nothing about it "
                       f"was checked: {text}")
        relations = {edge["relation"] for edge in claim["evidence"]}
        if claim["status"] == "documented" and (
                "supports" not in relations or "contradicts" in relations):
            out.append(f"Claim {number} is marked documented, but its approved quotes "
                       f"do not support that: {text}")
    for a in attributions:
        if not a["agrees"]:
            lead = "" if a["result"] == "not_checked" else "Checked: "
            reason = (f"FAILED. Proposed finding was that {_PLAIN_VERDICT[a['verdict']]}. "
                      f"{lead}{a['finding']}.")
        elif a["result"] == "not_checked":
            reason = f"{a['finding']}."
        elif a["verdict"] != "confirmed":
            reason = f"Recorded as a problem: {_PLAIN_VERDICT[a['verdict']]}."
        elif a["decisions"] and a["decisions"][-1]["verb"] == "reject":
            last = a["decisions"][-1]
            reason = f"Rejected by the reviewer. {last['rationale']}".rstrip()
        elif a["warnings"]:
            reason = f"Warning: {'; '.join(a['warnings'])}."
        else:
            continue
        quote = f' Quote: "{a["quote"]}"' if a["quote"] else ""
        out.append(f"Attribution {a['id']}, on claim {a['claim_id']}: {reason}{quote}")
    return out


def build_pack(led) -> dict:
    """Deterministic snapshot of *led*.

    Returns ``claims`` (warranted, sorted by id, evidence sorted by
    ``(relation, passage_id)``), ``attributions``, ``sources`` and ``problems``.
    """
    claims = []
    for claim in led.warranted_claims():
        evidence = sorted(claim["evidence"],
                          key=lambda e: (e["relation"], e["passage_id"]))
        claims.append({**claim, "evidence": evidence})
    claims.sort(key=lambda c: c["id"])
    attributions = _attributions(led, {c["id"]: c["text"] for c in claims})
    used = {e["source_id"] for c in claims for e in c["evidence"]}
    used |= {a["source_id"] for a in attributions}
    sources = _sources(led)
    return {
        "claims": claims,
        "attributions": attributions,
        "sources": [sources[i] for i in sorted(used)],
        "problems": _problems(claims, attributions),
    }


def _plain(value) -> str:
    """One line, with any control character written out."""
    return show_controls(" ".join(str(value).splitlines()).replace("\t", " "))


def _md(value) -> str:
    """Ledger text as literal Markdown: it cannot add structure, links or HTML."""
    text = _plain(value).replace("\\", "\\\\")
    text = re.sub(r"([`*~\[\]])", r"\\\1", text)
    text = re.sub(r"(?<![^\W_])_|_(?![^\W_])", r"\\_", text)
    text = re.sub(r"&(?=#?\w+;)", "&amp;", text)
    return text.replace("<", "&lt;")


def _h(value) -> str:
    return html.escape(_plain(value))


def _attribution_lines(a, esc) -> list[str]:
    """The facts about one attribution, escaped by *esc*."""
    lines = []
    if a["claim_text"] is not None:
        lines.append(f"Claim: {esc(a['claim_text'])}")
    else:
        lines.append("Claim wording left out: it is not an approved claim.")
    lines.append(f"Cited source: {esc(a['source_title'])}")
    if a["cited_author"]:
        lines.append(f"Cited author: {esc(a['cited_author'])}")
    if a["quote"]:
        lines.append(f'Quote: "{esc(a["quote"])}"')
    lines.append(f"Check: {esc(a['finding'])}" + ("" if a["agrees"] else " (FAILED)"))
    lines.append(f"Proposed finding: {_PLAIN_VERDICT[a['verdict']]}")
    if not a["decisions"]:
        lines.append("Not reviewed by a person yet.")
    for d in a["decisions"]:
        line = f"{_PLAIN_VERB[d['verb']]} by {esc(d['name'])} on {d['ts']}"
        if d["despite_failed_check"]:
            line += " despite a failed check"
        if d["rationale"]:
            line += f". Reason: {esc(d['rationale'])}"
        lines.append(line)
    return lines


def _source_line(source, esc) -> str:
    fingerprint = (f"file SHA-256 {esc(source['sha256'])}" if source["sha256"]
                   else "no file fingerprint recorded")
    stored = "text stored" if source["has_text"] else "no text stored"
    return f"Source {source['id']}: {esc(source['title'])}; {fingerprint}; {stored}"


def _md_claim_lines(claim):
    lines = [f'- [{claim["status"]}] {_md(claim["text"])}']
    for edge in claim["evidence"]:
        line = (f'  > [{edge["relation"].upper()}] "{_md(edge["quote_text"])}" — '
                f'{_md(edge["source_title"])}')
        if edge["source_locator"]:
            line += f' ({_md(edge["source_locator"])})'
        note = _QUOTE_NOTE[edge.get("quote_check", "unverified")]
        if note:
            line += f" {note}"
        earlier = _earlier_note(edge, _md)
        if earlier:
            line += f" {earlier}"
        lines.append(line)
    return lines


def render_markdown(pack) -> str:
    """Render *pack* as Markdown."""
    lines = [f"# {_TITLE}", "", _FOUND_MEANS, "", _LABELS, ""]
    for heading, kind, meaning in _SECTIONS:
        lines.extend([f"## {heading}", "", meaning, ""])
        claims = [c for c in pack["claims"] if c["kind"] == kind]
        for claim in claims:
            lines.extend(_md_claim_lines(claim))
        if not claims:
            lines.append("_None._")
        lines.append("")
    lines.extend(["## Attributions", "", _CHECK_NOTE, ""])
    for a in pack.get("attributions", []):
        lines.append(f"- Attribution {a['id']}, on claim {a['claim_id']}")
        lines.extend(f"  - {line}" for line in _attribution_lines(a, _md))
    if not pack.get("attributions"):
        lines.append("_None._")
    lines.extend(["", "## Sources", ""])
    lines.extend(f"- {_source_line(s, _md)}" for s in pack.get("sources", []))
    if not pack.get("sources"):
        lines.append("_None._")
    lines.extend(["", "## Failed or not checked", ""])
    lines.extend(f"- {_md(p)}" for p in pack.get("problems", []))
    if not pack.get("problems"):
        lines.append(_NOTHING_FAILED)
    lines.append("")
    return "\n".join(lines)


_CSS = (
    "body{font-family:system-ui,sans-serif;max-width:52em;margin:2em auto;"
    "padding:0 1em;line-height:1.5;color:#1a1a1a;background:#fff;"
    "overflow-wrap:anywhere}"
    "h1{border-bottom:2px solid #333;padding-bottom:.3em}"
    "h2{margin-top:1.6em;border-bottom:1px solid #999;padding-bottom:.2em}"
    ".claim,.attribution{margin:1em 0}"
    ".status{font-weight:600;text-transform:uppercase;font-size:.85em;"
    "color:#555;letter-spacing:.03em}"
    "blockquote{margin:.4em 0 .4em 1.2em;padding:.2em .8em;"
    "border-left:3px solid #bbb;color:#333}"
    "blockquote .rel{font-weight:600}"
    ".note{font-weight:600;margin:.2em 0 .4em 1.2em}"
    "ul{padding-left:1.2em}"
    "@media (max-width:600px){body{margin:1em auto;padding:0 .75em;font-size:1rem}"
    "h1{font-size:1.4em}h2{font-size:1.15em}"
    "blockquote,.note{margin-left:0;margin-right:0}}"
)


def render_html(pack) -> str:
    """Render *pack* as a single self-contained HTML document.

    Inline ``<style>`` only; no scripts, no external URLs. All ledger text is
    HTML-escaped.
    """
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html.escape(_TITLE)}</title>",
        f"<style>{_CSS}</style>",
        "</head>",
        "<body>",
        f"<h1>{html.escape(_TITLE)}</h1>",
        f"<p><strong>{_FOUND_MEANS}</strong></p>",
        f"<p>{html.escape(_LABELS)}</p>",
    ]
    for heading, kind, meaning in _SECTIONS:
        parts.extend([f"<h2>{heading}</h2>", f"<p>{meaning}</p>"])
        claims = [c for c in pack["claims"] if c["kind"] == kind]
        if not claims:
            parts.append("<p><em>None.</em></p>")
        for claim in claims:
            parts.append('<div class="claim">')
            parts.append(f'<p><span class="status">[{_h(claim["status"])}]</span> '
                         f'{_h(claim["text"])}</p>')
            for edge in claim["evidence"]:
                locator = (f' ({_h(edge["source_locator"])})'
                           if edge["source_locator"] else "")
                parts.append(
                    f'<blockquote><span class="rel">[{_h(edge["relation"].upper())}]</span>'
                    f' &ldquo;{_h(edge["quote_text"])}&rdquo; — '
                    f'{_h(edge["source_title"])}{locator}</blockquote>')
                note = _QUOTE_NOTE[edge.get("quote_check", "unverified")]
                if note:
                    parts.append(f'<p class="note">{note}</p>')
                earlier = _earlier_note(edge, _h)
                if earlier:
                    parts.append(f'<p class="note">{earlier}</p>')
            parts.append("</div>")
    parts.extend(["<h2>Attributions</h2>", f"<p>{html.escape(_CHECK_NOTE)}</p>"])
    for a in pack.get("attributions", []):
        parts.append('<div class="attribution">')
        parts.append(f"<p><strong>Attribution {a['id']}, on claim "
                     f"{a['claim_id']}</strong></p>")
        parts.append("<ul>")
        parts.extend(f"<li>{line}</li>" for line in _attribution_lines(a, _h))
        parts.extend(["</ul>", "</div>"])
    if not pack.get("attributions"):
        parts.append("<p><em>None.</em></p>")
    for heading, rows, empty in (
            ("Sources", [_source_line(s, _h) for s in pack.get("sources", [])], "None."),
            ("Failed or not checked", [_h(p) for p in pack.get("problems", [])],
             _NOTHING_FAILED)):
        parts.append(f"<h2>{heading}</h2>")
        if rows:
            parts.append("<ul>")
            parts.extend(f"<li>{row}</li>" for row in rows)
            parts.append("</ul>")
        else:
            parts.append(f"<p>{empty}</p>")
    parts.extend(["</body>", "</html>", ""])
    return "\n".join(parts)


def export_pack(led, out_dir, fmt) -> Path:
    """Write the evidence pack to *out_dir* in format *fmt* ('md' or 'html').

    Returns the path written. Byte-identical across calls on unchanged state.
    """
    if fmt not in FORMATS:
        raise LedgerError(f"invalid fmt {fmt!r}; expected one of {', '.join(FORMATS)}")
    out_path = Path(out_dir)
    if not out_path.is_dir():
        raise LedgerError(f"out_dir does not exist or is not a directory: {out_dir}")
    pack = build_pack(led)
    if fmt == "md":
        content = render_markdown(pack)
        target = out_path / "evidence-pack.md"
    else:
        content = render_html(pack)
        target = out_path / "evidence-pack.html"
    target.write_text(content, encoding="utf-8")
    return target
