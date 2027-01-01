"""Frozen exchange with Paper Trail. Only the ledger writer runs this command.

Use the append-only history for approvals and evidence, not the contents of an
editable paper or the implicit 'approved' original revision. A transfer never
decides a claim, changes a status or publishes a file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import unicodedata

from .ledger import Ledger, LedgerError
from . import reviewed


FORMAT = "concordance-paper/1"
LINE_BREAK = re.compile(r"\r\n|\r|\n")
OMIT = {"private", "not-cited", "not-approved", "missing-report", "needs-check", "superseded"}
PRIVATE = re.compile(
    r"(?<![a-z])(?:confidential|do[ _-]not[ _-]share|hidden[ _-]test|answer[ _-]key"
    r"|private[ _-]+(?:marker|canary|only|note|data|key|draft|document|report|memo|material|appendix|copy|file|circulation)s?"
    r"|(?:strictly|marked|keep(?: this| it)?|is|are|remain|remains|treat as) private"
    r"|this (?:report|document|draft|memo|note|file|paper|section|appendix) is private)(?![a-z])"
    r"|(?<![a-z])private(?:_\w|-\d|[\])}*_\"' ]*:)|[\[({<] ?private ?[\])}>]"
    r"|/(?:home|users)/|[a-z]:\\users\\|[\w.+-]+@[\w.-]+\.[a-z]{2,}"
    r"|(?<![a-z])(?:xox[baprs]|xapp|gh[pousr]|sk)[_-][a-z0-9_-]{12,}", re.I)
SHOUTED = re.compile(r"(?<![A-Za-z])PRIVATE(?![a-z])")
ALONE = re.compile(r"[\W\d_]*private[\W\d_]*")
HEX = re.compile("[0-9a-f]{64}")


def has_marker(text):
    """Explicit privacy markings, contact details, paths and keys, not every use of the adjective."""
    normal = unicodedata.normalize("NFKC", text)
    # Match a single-spaced copy so wrapping cannot split a marker.
    folded = " ".join(normal.split()).casefold()
    return bool(any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in normal if c not in "\n\r\t")
                or PRIVATE.search(folded) or SHOUTED.search(normal)
                or any(ALONE.fullmatch(line) for line in normal.casefold().splitlines()))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def require(condition, why):
    if not condition:
        raise LedgerError(why)


def positive(n):
    return type(n) is int and n > 0


def clean(text, terms):
    """An extra tripwire. The writer's explicit scope and reviewed bytes are mandatory."""
    require(isinstance(text, str) and text.strip(), "missing report text or attribution")
    normal = unicodedata.normalize("NFKC", text)
    folded = " ".join(normal.split()).casefold()
    require(not has_marker(text)
            and not any(" ".join(unicodedata.normalize("NFKC", t).split()).casefold() in folded for t in terms),
            "private material in the proposed paper export")
    return text


def unlinked_parents(path):
    for folder in reversed(path.absolute().parents):
        require(stat.S_ISDIR(folder.lstat().st_mode), "use a restored directory without links")


def restored_input(path):
    """A recovery operates on independent working copies, never linked originals."""
    unlinked_parents(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
            "use a separate restored file without links")


def checked_copy(directory, relative_name, historical_name):
    """Preserve the original path tail. Never follow the ledger's historical path."""
    def plain_parts(name):
        parts = name.split("/")
        require("\\" not in name and "\0" not in name
                and all(part not in ("", ".", "..") for part in parts),
                "use a plain relative report path in the original plan")
        return parts

    require(historical_name.startswith("/"), "the original report needs an absolute origin")
    original = plain_parts(historical_name[1:])
    parts = plain_parts(relative_name)
    require(original[-len(parts):] == parts, "report path differs from the original")
    path = directory.joinpath(*parts)
    require(path.suffix.lower() in {".md", ".txt"} and str(path) != historical_name,
            "use a separate restored text or Markdown report")
    restored_input(path)
    return path


def report_file(spec, directory, original, terms, *, restored=False):
    source = spec["source"]
    require(spec.get("for_paper") is True, "a report lacks an explicit release for paper use")
    meta = original.get("meta") or {}
    if restored:
        from . import ingest
        require(meta.get("text_version") == ingest.TEXT_VERSION, "report needs current stored text")
        path = checked_copy(directory, spec["file"], meta.get("origin_path", ""))
    else:
        path = (directory / spec["file"]).resolve()
    require(path.is_relative_to(directory) and path.suffix.lower() in {".txt", ".md"},
            "use a local text or Markdown report under the plan directory")
    data = path.read_bytes()
    require(sha(data) == original["content_sha256"] == spec.get("checked_sha256"),
            "report changed or the independently checked digest is missing")
    text = clean(data.decode("utf-8"), terms)
    require(len(text.split()) >= 1000 or "review" in spec, "report has fewer than 1,000 words")
    title = clean(original["title"], terms)
    people = spec["authors"]
    require(isinstance(people, list) and people and type(spec["year"]) is int
            and 1000 <= spec["year"] <= 9999, "report needs a named author and year")
    authors = [{"family": clean(p["family"], terms), "given": clean(p["given"], terms)
                if p.get("given") else ""} for p in people]
    opening = " ".join(text.split()[:500]).casefold()
    require(all(" ".join(n.split()).casefold() in opening for n in [title, *(a["family"] for a in authors)]),
            "report opening does not name its title and authors")
    report = {"source": source, "title": title, "authors": authors, "year": spec["year"],
              "format": path.suffix.lower()[1:], "sha256": sha(data), "text": text}
    if len(text.split()) < 1000:
        from . import ingest, source_text
        origin = Path(meta.get("origin_path") or "")
        require(original["kind"] == "note" and not original["locator"]
                and origin.is_absolute() and (restored or origin.resolve() == path) and origin.suffix == path.suffix
                and meta.get("text_version") == ingest.TEXT_VERSION,
                "use the original local file ingested by absolute path")
        try:
            loaded = source_text.load_source(path)
        except source_text.SourceError:
            raise LedgerError("cannot read original report") from None
        require(loaded.sha256 == report["sha256"] and meta == {
            **source_text.stored_form(loaded), "origin_path": str(origin), "text_version": ingest.TEXT_VERSION
        }, "original report does not match the ledger")
        report["review"] = spec["review"]
        report["for_paper"] = spec["for_paper"]
        require(reviewed.valid(report), "check short report review, original title, byline and year")
    return report


def checked_claim(led, row, events, decisions, humans, passages, reports, terms):
    ident = row.get("claim")
    require(positive(ident) and positive(row.get("revision")), "each included row needs claim and revision IDs")
    claim = led.get_claim(ident)
    decision = decisions.get(("claim", ident))
    require(claim["lifecycle"] == "approved" and decision and decision["event_type"] == "decision.approve",
            "missing human approval for the claim")
    current = max(r["id"] for r in claim["revisions"] if r["lifecycle"] == "approved")
    require(current == row["revision"], "the selected revision is no longer current")
    history = [e for e in events if e["payload"].get("claim_id") == ident]
    versions = [e for e in history if e["event_type"] in {"claim.proposed", "claim.text_superseded"}]
    version = versions[-1]
    require(version["payload"].get("revision_id", current) == current
            and version["payload"]["text"] == claim["text"], "revision differs from the event history")
    status = [e for e in history if e["event_type"] in {"claim.status_set", "claim.status_lowered"}]
    require(claim["kind"] == "event" and claim["status"] == "documented" and status
            and status[-1]["payload"]["status"] == "documented" and status[-1]["actor_id"] in humans,
            "result must be documented with support and any dispute resolved")
    evidence = []
    for event in history:
        name, proposal = event["event_type"], event["payload"]
        if name not in {"evidence.proposed", "attribution.proposed", "revision.proposed"}:
            continue
        kind = name.split(".")[0]
        target = proposal[kind + "_id"]
        ruling = decisions.get((kind, target))
        require(ruling, "pending evidence, objection, attribution or revision")
        if ruling["event_type"] != "decision.approve" or kind == "revision":
            continue
        require(ruling["id"] > version["id"], "evidence approved for earlier wording needs a fresh decision")
        if kind == "attribution":
            require(proposal["verdict"] == "confirmed" and led.check_attribution(target)["result"] == "found"
                    and proposal["cited_source_id"] in reports, "unverified attribution")
            continue
        relation = proposal["relation"]
        require(relation in {"supports", "qualifies", "contradicts"}, "misattributed evidence")
        if relation == "contradicts":
            require(status[-1]["id"] > ruling["id"], "unresolved objection")
        passage = passages[proposal["passage_id"]]
        source = passage["source_id"]
        require(source in reports, "missing checked source report for evidence")
        report = reports[source]["text"]
        quote = clean(passage["quote_text"], terms)
        require(len(quote.split()) >= 4 and report.count(quote) == 1
                and led.passage_check(source, quote) == "found",
                "an evidence passage is missing, too short or ambiguous")
        evidence.append({"id": target, "passage": passage["passage_id"], "source": source,
                         "source_line": 1 + len(LINE_BREAK.findall(report, 0, report.index(quote))),
                         "relation": relation, "quote": quote, "approval": ruling["hash"]})
    require(any(e["relation"] == "supports" for e in evidence), "missing approved support")
    return {"row": row["row"], "claim": ident, "revision": current, "text": clean(claim["text"], terms),
            "approval": decision["hash"], "version": version["hash"], "status": status[-1]["hash"],
            "evidence": evidence}


def freeze(led, plan_path, *, restore=None):
    """Derive the entire packet in a single ledger snapshot. No actor names, paths or rationales."""
    require(led.verify_chain(), "ledger event chain is invalid")
    raw = plan_path.read_bytes()
    if restore is not None:
        require(sha(raw) == restore[0], "plan differs from the trusted pre-move SHA256")
    plan = json.loads(raw)
    terms = plan.get("private_terms", [])
    require(isinstance(terms, list) and all(isinstance(t, str) and t.strip() for t in terms),
            "invalid private terms")
    events = led.events()
    humans, sources, passages, decisions = set(), {}, {}, {}
    for event in events:
        name, p = event["event_type"], event["payload"]
        if name == "actor.registered" and p["kind"] == "human":
            humans.add(p["actor_id"])
        elif name == "source.added":
            sources[p["source_id"]] = p
        elif name == "passage.added":
            passages[p["passage_id"]] = p
        elif name.startswith("decision."):
            require(event["actor_id"] in humans, "decision lacks a recorded human actor")
            decisions[p["target_type"], p["target_id"]] = event
    reports = {}
    for spec in plan["reports"]:
        source = spec["source"]
        require(positive(source) and source in sources and source not in reports,
                "unknown or duplicate source report")
        reports[source] = report_file(spec, plan_path.resolve().parent, sources[source], terms,
                                      restored=restore is not None)
    claims, omissions, seen = [], [], set()
    for row in plan["rows"]:
        name = row["row"]
        require(re.fullmatch(r"[A-Z]{1,4}[0-9]+", name) and name not in seen,
                "each results row needs a unique short ID")
        seen.add(name)
        if "omit" in row:
            require(set(row) == {"row", "omit"} and row["omit"] in OMIT,
                    "excluded row needs a single recognized reason")
            omissions.append(row)
        else:
            claims.append(checked_claim(led, row, events, decisions, humans, passages, reports, terms))
    require(claims and len({c["claim"] for c in claims}) == len(claims), "missing or repeated claim")
    require(set(reports) == {e["source"] for c in claims for e in c["evidence"]},
            "a report is not used by any exported claim")
    schema = reviewed.SCHEMA if any("review" in r for r in reports.values()) else FORMAT
    packet = {"schema": schema, "claims": claims, "reports": list(reports.values()), "omissions": omissions}
    if restore is not None:
        require(sha(encode(packet)) == restore[1], "packet differs from the trusted pre-move SHA256")
    return packet, terms


def export_packet(led, plan, out, *, restore=None):
    led._db.execute("BEGIN")
    try:
        packet, _ = freeze(led, plan, restore=restore)
    finally:
        led._db.rollback()
    data = encode(packet)
    with out.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)
    print(f"Exported {len(packet['claims'])} claims, {len(packet['omissions'])} omissions. SHA256 {sha(data)}")


CITATION_FIELDS = {"row", "claim", "revision", "source", "evidence", "passage", "source_line",
                   "page", "check_line", "citation_id", "reference_id", "mark", "printed", "sentence"}
HASHES = {"export_sha256", "document_sha256", "checking_copy_sha256", "report_sha256"}


def validate_return(packet, patch, terms):
    """Verify the structure and all ledger facts, including every qualifying and opposing edge."""
    require(set(patch) == HASHES | {"schema", "sample", "citations"}
            and patch["schema"] == "paper-trail-return/1" and type(patch["sample"]) is bool
            and all(HEX.fullmatch(patch[k]) for k in HASHES), "invalid return receipt")
    require(sha(encode(packet)) == patch["export_sha256"], "the approved packet changed since export")
    expected = {}
    for claim in packet["claims"]:
        support = next(e for e in claim["evidence"] if e["relation"] == "supports")
        for edge in claim["evidence"]:
            expected[edge["id"]] = claim, edge, claim["text"] if edge == support else edge["quote"]
    seen = set()
    for cite in patch["citations"]:
        require(set(cite) == CITATION_FIELDS and positive(cite["evidence"]) and cite["evidence"] in expected,
                "invalid or duplicate evidence link")
        claim, edge, words = expected.pop(cite["evidence"])
        clean(cite["printed"], terms)
        clean(cite["sentence"], terms)
        require(cite["row"] == claim["row"] and all(positive(cite[k]) and cite[k] == claim[k]
                for k in ("claim", "revision")) and all(positive(cite[k]) and cite[k] == edge[k]
                for k in ("source", "passage", "source_line")), "a citation targets the wrong revision or passage")
        require(positive(cite["page"]) and positive(cite["check_line"])
                and re.fullmatch("C-[0-9a-f]+", cite["citation_id"]) and cite["citation_id"] not in seen
                and re.fullmatch("R-[0-9a-f]+", cite["reference_id"]) and re.fullmatch(r"\[[1-9]\d*\]", cite["mark"])
                and cite["mark"] in cite["sentence"] and " ".join(words.split()) in " ".join(cite["sentence"].split())
                and cite["printed"].strip(), "the checked sentence, page or citation does not match")
        seen.add(cite["citation_id"])
    require(not expected, "the return omits a claim, qualification or objection")


def record_return(led, plan, path, pin, actor, *, restore=None):
    """The writer checks a separately supplied reviewer digest, then appends one event atomically."""
    raw = path.read_bytes()
    require(sha(raw) == pin, "return differs from the independently reviewed SHA256")
    patch = json.loads(raw)
    with led._tx() as con:
        require(led.verify_chain(), "ledger event chain is invalid")
        require(led.actor_kind(actor) == "agent", "use a registered writer agent, not a human approval")
        existing = next((e for e in led.events("paper.citations_recorded")
                         if e["payload"]["patch_sha256"] == pin), None)
        if existing and restore is None:
            return existing["id"]
        packet, terms = freeze(led, plan, restore=restore)
        validate_return(packet, patch, terms)
        if existing:
            return existing["id"]
        return led._append_event(con, actor, "paper.citations_recorded", {**patch, "patch_sha256": pin})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--restore", nargs=2, metavar=("PLAN_SHA256", "PACKET_SHA256"),
                        help="rebuild a moved copy using trusted pre-move digests for plan and original export")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="freeze a reviewed result list and approved claim evidence")
    export.add_argument("--out", type=Path, required=True)
    record = commands.add_parser("record", help="writer only: record an independently checked return patch")
    record.add_argument("--patch", type=Path, required=True)
    record.add_argument("--sha256", required=True, help="digest from the independent checker")
    record.add_argument("--actor", type=int, required=True, help="registered writer agent ID")
    args = parser.parse_args(argv)
    try:
        if args.restore is not None:
            require(all(HEX.fullmatch(pin) for pin in args.restore), "supply both pre-move SHA256 digests")
            restored_input(args.db)
            restored_input(args.plan)
            if args.command == "record":
                restored_input(args.patch)
            else:
                unlinked_parents(args.out)
        mode = "ro" if args.command == "export" else "rw"
        con = sqlite3.connect(args.db.resolve().as_uri() + "?mode=" + mode, uri=True, isolation_level=None)
        con.row_factory = sqlite3.Row
        with Ledger(con, args.db) as led:
            if args.command == "export":
                export_packet(led, args.plan, args.out, restore=args.restore)
            else:
                event = record_return(led, args.plan, args.patch, args.sha256, args.actor, restore=args.restore)
                print(f"Checked citations recorded in ledger event {event}.")
    except LedgerError as e:
        print(f"Transfer refused: {e}", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, sqlite3.Error):
        print("Cannot transfer. Check ledger, plan, source files and destination.", file=sys.stderr)
        return 2
    return 0
