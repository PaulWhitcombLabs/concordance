"""Human review-queue CLI for Concordance.

Importable module *and* command line tool::

    python3 run.py review --db PATH <subcommand> ...

Subcommands: ``actors add``, ``queue``, ``show``, ``approve``, ``reject``,
``withdraw``, ``status``. Every mutation goes through ``Ledger.decide`` or
``Ledger.set_status`` -- this CLI invents no approval path of its own.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys

from concordance.ledger import Ledger, LedgerError, show_controls

__all__ = ["build_parser", "main"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="concordance.review",
        description="Human review queue for a Concordance evidence ledger.")
    parser.add_argument("--db", required=True,
                        help="path to the ledger SQLite file")
    parser.add_argument("--create", action="store_true",
                        help="make a new ledger if the file does not exist")
    sub = parser.add_subparsers(dest="command", required=True)

    actors = sub.add_parser("actors", help="manage actors")
    actors_sub = actors.add_subparsers(dest="actors_command", required=True)
    actors_add = actors_sub.add_parser("add", help="register an actor")
    actors_add.add_argument("--kind", required=True,
                            choices=("human", "agent", "system"))
    actors_add.add_argument("--name", required=True)

    sub.add_parser("queue", help="list pending review items")

    show = sub.add_parser("show", help="show detail for one item")
    show.add_argument("--type", required=True,
                      choices=("claim", "evidence", "attribution", "revision"))
    show.add_argument("--id", required=True, type=int)

    for verb in ("approve", "reject", "withdraw"):
        cmd = sub.add_parser(verb, help=f"{verb} a pending item")
        cmd.add_argument("--type", required=True,
                         choices=("claim", "evidence", "attribution", "revision"))
        cmd.add_argument("--id", required=True, type=int)
        cmd.add_argument("--actor", required=True, type=int)
        cmd.add_argument("--rationale", default="")
        if verb == "approve":
            cmd.add_argument("--despite-failed-check", action="store_true",
                             help="approve an attribution that failed its check; "
                                  "needs --rationale")

    status = sub.add_parser("status", help="set a claim's status")
    status.add_argument("--id", required=True, type=int)
    status.add_argument("--set", required=True,
                        choices=("documented", "inferred", "contested",
                                 "withdrawn", "unresolved"))
    status.add_argument("--actor", required=True, type=int)
    status.add_argument("--rationale", default="")

    return parser


def _row(con, sql, params, label):
    row = con.execute(sql, params).fetchone()
    if row is None:
        raise LedgerError(f"unknown {label}")
    return row


_QUOTE_STATE = {
    "found": "found in the stored source text",
    "not_found": "FAILED: NOT FOUND in the stored source text",
    "unverified": "UNVERIFIED: the source has no stored text, so the quote was not checked",
}


def _who(con, actor_id) -> str:
    r = _row(con, "SELECT kind, name FROM actor WHERE id = ?", (actor_id,),
             f"actor id: {actor_id}")
    return f"{r['name']} ({r['kind']}, actor {actor_id})"


def _show_attribution(led, ident, say, indent="") -> None:
    con = led._db
    r = _row(con,
             "SELECT a.*, s.title AS cited_title FROM attribution a"
             " JOIN source s ON s.id = a.cited_source_id WHERE a.id = ?",
             (ident,), f"attribution id: {ident}")
    check = led.check_attribution(ident)
    say(f"{indent}attribution {r['id']}")
    say(f"{indent}check: {check['finding']}")
    say(f"{indent}proposed verdict: {r['verdict']}")
    if not check["agrees"]:
        say(f"{indent}FAILED: {check['why']}")
    say(f"{indent}review: {r['lifecycle']}")
    say(f"{indent}claim: {r['claim_id']}")
    say(f"{indent}cited source: {r['cited_source_id']} ({r['cited_title']})")
    if r["cited_locator"]:
        say(f"{indent}cited locator: {r['cited_locator']}")
    if r["cited_author"]:
        say(f"{indent}cited author: {r['cited_author']}")
    if r["resolved_source_id"] is not None:
        say(f"{indent}resolved source: {r['resolved_source_id']}")
    if r["resolved_passage_id"] is not None:
        say(f"{indent}resolved passage: {r['resolved_passage_id']}")
    say(f"{indent}proposed by: {_who(con, r['created_by'])}")
    if r["rationale"]:
        say(f"{indent}rationale: {r['rationale']}")


def _show_evidence(led, ident, say, indent="", with_claim=True) -> None:
    con = led._db
    r = _row(con,
             "SELECT e.*, c.text AS claim_text, p.quote_text,"
             " s.id AS source_id, s.title AS source_title"
             " FROM evidence e"
             " JOIN claim c ON c.id = e.claim_id"
             " JOIN passage p ON p.id = e.passage_id"
             " JOIN source s ON s.id = p.source_id"
             " WHERE e.id = ?",
             (ident,), f"evidence id: {ident}")
    say(f"{indent}evidence {r['id']} ({r['lifecycle']})")
    state = led.passage_check(r["source_id"], r["quote_text"])
    say(f"{indent}quote check: {_QUOTE_STATE[state]}")
    earlier = led.earlier_wording().get(r["id"])
    if earlier is not None:
        say(f"{indent}This quote was approved for earlier wording of the claim: "
            f'"{earlier}"')
    say(f"{indent}relation: {r['relation']}")
    if with_claim:
        say(f"{indent}claim {r['claim_id']}:   {r['claim_text']}")
    say(f"{indent}passage {r['passage_id']}: {r['quote_text']}")
    say(f"{indent}source {r['source_id']}: {r['source_title']}")
    say(f"{indent}proposed by: {_who(con, r['created_by'])}")
    if r["rationale"]:
        say(f"{indent}rationale: {r['rationale']}")


def _show(led, target_type, target_id, say) -> None:
    con = led._db
    if target_type == "claim":
        claim = led.get_claim(target_id)
        say(f"claim {claim['id']}")
        say(f"kind:   {claim['kind']}")
        say(f"status: {claim['status']}")
        say(f"review: {claim['lifecycle']}")
        say(f"text:   {claim['text']}")
        say(f"proposed by: {_who(con, claim['created_by'])}")
        for revision in claim["revisions"]:
            if revision["is_original"] and revision["rationale"]:
                say(f"rationale: {revision['rationale']}")
        for table, show in (("evidence", _show_evidence),
                            ("attribution", _show_attribution)):
            ids = [r["id"] for r in con.execute(
                f"SELECT id FROM {table} WHERE claim_id = ? ORDER BY id", (target_id,))]
            say(f"{table}:" if ids else f"{table}: none")
            for ident in ids:
                if table == "evidence":
                    show(led, ident, say, "  ", with_claim=False)
                else:
                    show(led, ident, say, "  ")
    elif target_type == "evidence":
        _show_evidence(led, target_id, say)
    elif target_type == "attribution":
        _show_attribution(led, target_id, say)
    else:
        r = _row(con,
                 "SELECT r.*, c.text AS current_text"
                 " FROM revision r JOIN claim c ON c.id = r.claim_id"
                 " WHERE r.id = ?",
                 (target_id,), f"revision id: {target_id}")
        say(f"revision {r['id']} ({r['lifecycle']})")
        say(f"claim {r['claim_id']} current text: {r['current_text']}")
        say(f"proposed text: {r['new_text']}")
        say(f"proposed by: {_who(con, r['created_by'])}")
        if r["rationale"]:
            say(f"rationale: {r['rationale']}")


def main(argv=None, *, stdout=None, stderr=None) -> int:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    args = build_parser().parse_args(argv)

    def say(line):
        out.write(show_controls(line) + "\n")

    led = None
    try:
        led = Ledger.open(args.db, create=args.create or args.command == "actors")
        if args.command == "actors":
            say(led.register_actor(args.kind, args.name))
        elif args.command == "queue":
            for item in led.pending_items():
                out.write("\t".join(show_controls(item[key]) for key in
                                    ("target_type", "target_id", "summary")) + "\n")
        elif args.command == "show":
            _show(led, args.type, args.id, say)
        elif args.command in ("approve", "reject", "withdraw"):
            led.decide(args.type, args.id, args.command, args.actor,
                       rationale=args.rationale,
                       despite_failed_check=getattr(args, "despite_failed_check", False))
            if args.command == "approve" and args.type == "attribution":
                say(f"check: {led.check_attribution(args.id)['finding']}")
            say("ok")
        elif args.command == "status":
            led.set_status(args.id, args.set, args.actor,
                           rationale=args.rationale)
            say("ok")
        out.flush()
    except BrokenPipeError:
        # The reader (such as `head`) has all it wants. Point stdout at nothing
        # so that the flush at exit has nowhere to fail.
        if stdout is None:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (LedgerError, sqlite3.Error, OverflowError, UnicodeError) as exc:
        err.write(show_controls(exc) + "\n")
        return 2
    finally:
        if led is not None:
            led.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
