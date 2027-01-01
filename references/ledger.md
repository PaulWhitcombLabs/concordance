# The evidence ledger

A ledger is one SQLite file holding sources, passages, claims, attributions and
who decided what. An approved evidence packet can supply Paper Trail with reports
and notes. Every paper still needs its own citation checks and reviews.

## Rules

- Humans decide, agents propose. Any actor may propose. Only a `human` actor may
  approve, reject, withdraw or set a status. The label is not authentication: the
  ledger trusts whoever writes it. As an agent, register and act only as an
  `agent`.
- Make a `human` actor, or use one, only to record a decision the person has
  stated to you. Never decide for them, and never approve your own proposals on
  your own say.
- Proposals are what was found. Warranted claims are what a human approved, and
  they always carry approved `contradicts` and `qualifies` evidence. Never show
  or export a claim with those removed.
- Events are hash-chained. If `verify_chain()` returns `False`, stop, say the
  ledger cannot be trusted, and do not repair it. It checks the event log only,
  not the other tables. The chain is not signed, so it does not prove who wrote
  the events or protect against someone who rewrites the whole file.
- A ledger holds the full text of every source, unencrypted. Ask before copying
  or sharing it. Keep one writer and a backup.

## Sources and proposals

Run a script with `python3 run.py py your_script.py`. This runs any Python with
your account's rights, so read the script and approve that one run. Never grant a
blanket permission for `run.py py` or `run.py -c`.

```python
from concordance.ledger import Ledger
from concordance.ingest import ingest_file, attach_passage

led = Ledger.open("./workspace.sqlite3")
agent = led.register_actor("agent", "extractor")
source_id = ingest_file(led, "./corpus/report.md", agent)
passage_id = attach_passage(led, source_id, "the exact quoted span", agent)
claim_id = led.propose_claim("Claim text.", "event", agent, rationale="why")
led.propose_evidence(claim_id, passage_id, "supports", agent)
led.propose_attribution(claim_id, source_id, "confirmed", agent,
                        cited_locator="## Background :: the exact quoted span",
                        cited_author="Author Name")
```

- Sources are `.md`, `.txt`, `.html` or `.pdf`. `attach_passage` takes only words
  that are in the source.
- A locator is `section :: quote`, or the quote alone, which names no section.
- Claim `kind` is `event` or `interpretation` and never changes. Change wording
  with `revise_claim`, which a human then approves.
- Evidence relations: `supports`, `contradicts`, `qualifies`, `misattributed`.

## Checking attributions

```
python3 run.py check --db ./workspace.sqlite3 --corpus ./corpus/
```

This reads the source files again and derives a verdict for each attribution:
`confirmed`, `quote_not_found`, `wrong_source`, `wrong_author`, `wrong_locator`,
`opposite_sense` or `unverifiable_source`. It prints `MISMATCH` lines where that
differs from the proposed verdict, `NOTE` lines, then:

```
NOT CONFIRMED n=1 attributions=2
CHECKED n=2 mismatches=1 not_checked=0 changed=0
```

It exits 0 even with mismatches, so read the output. A missing ledger or corpus
exits 2. `--json` adds every result. `changed` counts source files that differ
from what was saved.

- `confirmed` means the quote is there and no check objected, not that the
  source supports the claim.
- `wrong_locator` reads headings only, not page numbers. `opposite_sense` only
  sees a paragraph marked `[contested]`. `wrong_author` knows only authors this
  ledger cites.
- A source is looked for under the corpus folder and then at the path it was
  ingested from, so ingest with paths relative to the corpus folder.

## Human review

Present the queue to the person as a numbered list in chat, then run only the
decisions they state. These are the commands, for them or for recording:

```
python3 run.py review --db ./workspace.sqlite3 queue
python3 run.py review --db ./workspace.sqlite3 show --type claim --id 7
python3 run.py review --db ./workspace.sqlite3 actors add --kind human --name "Their name"
python3 run.py review --db ./workspace.sqlite3 approve --type claim --id 7 --actor 2 --rationale "their words"
python3 run.py review --db ./workspace.sqlite3 reject --type attribution --id 3 --actor 2
python3 run.py review --db ./workspace.sqlite3 withdraw --type claim --id 7 --actor 2
python3 run.py review --db ./workspace.sqlite3 status --id 7 --set documented --actor 2
```

- `actors add` prints the id that `--actor` takes. `--type` is `claim`,
  `evidence`, `attribution` or `revision`.
- A missing ledger is an error. `--create` makes a new one.
- A refused decision says why and exits 2. A decided item is not decided again.
- Approving an attribution that fails its check needs `--despite-failed-check`
  and `--rationale`. Use them only when the person, told of the failure, says to
  approve it anyway.
- The check shown by `queue` and `show` does not test whether a source file has
  changed. Run `check` before asking for approvals.
- A claim is warranted only when the claim itself is approved. `documented` also
  needs an `event` claim with an approved `supports` edge. Other statuses are
  `unresolved`, `inferred`, `contested` and `withdrawn`.

## Evidence packs

```python
from concordance.export import export_pack
export_pack(led, ".", "md")    # writes ./evidence-pack.md
export_pack(led, ".", "html")  # writes ./evidence-pack.html
```

Only warranted claims go in. The output folder must exist. The same ledger gives
byte-identical files.

## Paper Trail exchange

Keep the database with its single writer. Use `transfer` for documented results.
The ordinary evidence pack is for reading and does not supply the approval and
version checks that this exchange needs.

1. Reconcile the relevant results list against the plan. Include each row once
   with the current claim and revision IDs, or give its exclusion reason. Have a
   second reader check the list and recount each included report, then record the
   digest of the exact bytes they checked. A digest cannot establish that a
   recount occurred.
2. Use only reports cleared for the paper. The whole named report travels with the
   packet. Its title and author must be in the opening. Each UTF-8 text or Markdown
   report must be under the plan's directory. The minimum is 1,000 words
   except for a reviewed short internal original as described below.
   Use exact, unique passages of at least four words. A report's source line is
   used in place of a page for these unpaginated files.
3. Keep the plan local. List any restricted terms, including hidden task names,
   in `private_terms`. Automatic detection also checks for common private markers
   and account details. Neither check substitutes for inspecting the actual file
   and confirming permission to share it.

An illustrative plan uses `A1` and `A2` as row identifiers.

```json
{
  "rows": [{"row": "A1", "claim": 7, "revision": 9}, {"row": "A2", "omit": "needs-check"}],
  "reports": [{
    "source": 3, "file": "results/report.txt", "year": 2026,
    "authors": [{"family": "Example", "given": "A."}],
    "for_paper": true, "checked_sha256": "replace with the checked file digest"
  }],
  "private_terms": ["example restricted label"]
}
```

For a shorter report a second reader must verify its local internal origin,
PRIMARY status and completeness against the original record, including the end.
Never use this for a download, excerpt, abstract, landing page or uncertain copy.
Only the exact .md or .txt note ingested by absolute path qualifies. Its first
two nonblank lines must already be the title (optional Markdown # heading)
and a byline such as `By A. Example (2026)` with multiple names separated by
comma and space. Stop for missing attribution or a different format. Never
add a byline, expand the text or change the file to qualify.

Only after that review and separate clearance, keep the usual fields and add
this object as `review` on that report, using the original source ID, file
format and independently checked SHA256. These assertions cannot authenticate
the reviewer. The writer emits a version 2 packet for this handoff.

```json
{"origin":"local-internal","role":"PRIMARY","complete":true,
 "source":3,"format":"txt","sha256":"replace with the checked file digest"}
```

Allowed exclusions are `private`, `not-cited`, `not-approved`, `missing-report`,
`needs-check` and `superseded`. The packet contains the short row IDs and reasons.
Use non-sensitive IDs. A selected claim without human approval, a pending
objection, an unresolved status or evidence approved for earlier words stops the
export. A contrary passage stays with the claim even after the owner resolves the
dispute. Never set a status to clear this check on the owner's behalf.

```
python3 run.py transfer --db ledger.db --plan plan.json export --out packet.json
```

The output must be a new private file. Give Paper Trail the packet and the
writer's SHA256 by a trusted route. Keep the database, plan and full decision
history with the writer. In the paper project, use `ledger-import` at sources,
then `ledger-section` after outline approval.

A separate final checker verifies the current paper, its review receipt, the PDF
pages and every citation in `final/ledger-return.json`. The checker provides that
file's digest independently. Only the writer records the patch using a registered
agent's ID. Never take a digest supplied by an unchecked file as proof of origin.

```
python3 run.py transfer --db ledger.db --plan plan.json record --patch ledger-return.json --sha256 CHECKER_DIGEST --actor 2
```

The writer rebuilds the approved packet from current files and ledger events
inside one transaction. An old return cannot attach to a new revision. An exact
retry returns the original event ID. `Ledger.events("paper.citations_recorded")`
shows the checked sentences, source lines, printed citations, PDF pages and
document digests. Sample records stay labeled. This event grants no approval.

### Resume a reviewed export in a different folder

Before moving, keep the closed ledger, exact plan, reports, original packet,
complete Paper Trail project and original sources together in private storage.
Keep a trusted inventory of their SHA256 digests separately. Verify the whole
restore against that inventory before opening it. Preserve the backup and work
on an independent copy in a new private folder, with one writer and no links.
Do not proceed if a newer ledger exists, custody is uncertain or sharing
permission has changed.

An ordinary short-report export still requires its original location. For the
same reviewed packet after a move, take `PLAN_SHA256` and `PACKET_SHA256` from
the trusted pre-move inventory. These are the digests of the private plan and
the original export, respectively. Never derive them from an unverified copy
or return. If either is missing, keep the packet and stop.

```
python3 run.py transfer --db ledger.db --plan plan.json --restore PLAN_SHA256 PACKET_SHA256 export --out fresh.json
```

Use this mode only when every report was ingested at an absolute local path
with the current text reader. Keep its original, plain relative plan path
and filename under the restored plan folder. All report and approval checks
still apply. The new packet must match the old one byte for byte. A different
selection, revised claim or first export needs the ordinary process. No
ledger path or decision is rewritten.

After independent final checking, the writer can also record the return
from this location. Supply the checker's separate return digest and the
registered writer agent ID.

```
python3 run.py transfer --db ledger.db --plan plan.json --restore PLAN_SHA256 PACKET_SHA256 record --patch ledger-return.json --sha256 CHECKER_DIGEST --actor 2
```

This mode rechecks both digests even on a retry. A matching retry returns the
same event. Finding an existing event with an ordinary retry alone does not
verify that you can export from the restored folder.

## Acceptance proof and sample ledger

```
python3 run.py acceptance --out ./proof
```

It seeds a ledger from `scripts/fixtures/`, checks it against the answer key,
then runs the whole-paper samples offline with scripted reviewers. The inputs are
synthetic, so it does not replace the two model readers or a person's decisions.
A passing run exits 0 and prints a summary line beginning `ACCEPTANCE PASS`, with
counts for the current samples. `--out` must be new or empty. `python3 run.py seed --db ./ledger.db` seeds a
sample ledger without the proof. Details are in
`scripts/fixtures/README.md`.
