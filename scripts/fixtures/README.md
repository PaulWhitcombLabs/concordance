# The Concordance acceptance fixture

This directory holds the fixture that `scripts/acceptance.py` runs against. It
**ships with the skill** and is used by default; there is nothing to download
or drop in.

Its job is to give the acceptance proof a corpus where the right answers are
known in advance, so that "the checker caught every planted citation failure"
is a measurement rather than an assertion.

## The corpus is synthetic and invented

Everything in `corpus/` was **made up for this fixture**. The Vantry Crosstown
Corridor does not exist. Neither do Kelder Yard, the Marsh Street crossing, the
Vantry Regional Transit Board, or any of the people the documents credit —
Halvard, Quillane, Ferrow, Nadeen, Brightwell, Ostrek. The ridership counts,
costs, delay figures and dates were chosen to be internally consistent with each
other, not to describe any real transit study, and they should never be quoted
as if they were data.

The corpus is deliberately neutral, mundane subject matter: it exists to be
cited correctly and incorrectly, and nothing about the detection logic depends
on the topic.

## What each file is

| File | What it is |
|---|---|
| `corpus/overview.md` | The study overview. Six numbered sections, and the only document carrying `[contested]` paragraph markers — which is what `opposite_sense` detection reads. |
| `corpus/ridership-survey.md` | Boarding counts and survey method. |
| `corpus/signal-priority.md` | The signal-priority field trial and its cross-traffic effects. |
| `corpus/cost-model.md` | Unit costs, the freeze rule, and sensitivity bands. |
| `corpus/review-log.md` | Vocabulary rulings and the deferred-measurement table. |
| `goldset.json` | The answer key: a `_readme` note plus a `planted` list of 11 entries, each `{label, claim_text, failure_shape, expected_verdict}`. |
| `seed.py` | Builds the whole fixture into a fresh ledger and prints one summary line. |

## What the seed plants

`seed.py` registers two actors — a human `curator` and an agent `extractor` —
and then:

- ingests the five `corpus/*.md` documents as sources, plus **one source with no
  readable file behind it** (`appendix/board-slides-2032.pdf`, a printed board
  pack that was cited but never ingested). That sixth source is what
  `unverifiable_source` is for, and the seeder asserts it stays unreadable.
- extracts 31 claims from the readable documents — 18 `event` and 13
  `interpretation` — each with a verbatim supporting passage and a proposed
  `supports` edge.
- proposes 17 more claims, one per attribution, and the 17 attributions
  themselves: **11 planted failures** and **6 citations that are genuinely
  correct**. That is the `SEEDED claims=48 attributions=17` the seeder prints.

Every attribution is proposed with verdict `confirmed` — the extracting agent
believes its own citations. Correcting them is
`concordance.attribution_check`'s job, and the seeder passes it nothing but the
seeded ledger.

The 11 plants cover seven failure shapes:

| Shape | Count | Expected verdict |
|---|---:|---|
| `quote_not_found` | 2 | `quote_not_found` |
| `wrong_source` | 2 | `wrong_source` |
| `wrong_author` | 2 | `wrong_author` |
| `wrong_locator` | 2 | `wrong_locator` |
| `opposite_sense` | 1 | `opposite_sense` |
| `unverifiable_source` | 1 | `unverifiable_source` |
| `empty_citation` | 1 | `unverifiable_source` |

Five of the six correct citations name the section their quote genuinely sits
under, so they are live negative controls for `wrong_locator` rather than cases
the check never sees. The sixth cites a bare quote with no section.

`seed.py` refuses to run if the corpus and the answer key have drifted apart: it
asserts every quote is verbatim in its document after whitespace normalisation,
that each plant really has the shape `goldset.json` claims, that every
section-qualified citation names a real heading (and, for a `wrong_locator`
plant, one its quote genuinely does *not* sit under), and that claim texts are
unique. A drift fails the seed loudly instead of quietly weakening the proof.

## Running the acceptance proof against it

From the skill directory — the directory holding `SKILL.md` — run:

```
python3 run.py acceptance --out ./proof
```

No `PYTHONPATH` is needed in any shell: the harness puts `scripts/` on the path
itself and resolves its own location, so it also runs fine from any other
working directory. `--out` must name a new or empty directory.

A passing run exits 0 and prints a summary line beginning `ACCEPTANCE PASS`.
Ledger and paper-case counts follow on that line and change with the samples. Any
`CASE WAITING` line before it names a case that could not run or does not yet
come out right. A pass requires `planted == caught`
and no wrong paper case. A failure prints an `ACCEPTANCE FAIL: <reason>` line and
exits 1.

`./proof` then holds `acceptance.log` (a step-by-step trace, with one `STEP 2
result:` row per plant), `ledger.db`, `evidence-pack.md`, `evidence-pack.html`,
and `mcp-smoke.json`.

To point the harness at a fixture kept somewhere else — or at this one
explicitly:

```
python3 run.py acceptance --out ./proof --fixtures ./scripts/fixtures
```

`--fixtures` requires the directory to contain `seed.py`, `corpus/` and
`goldset.json`.

### Seeding a ledger without the proof

`seed.py` can seed a fresh ledger for inspection. It refuses a non-empty
ledger. From the skill directory, run:

```
python3 run.py seed --db ./ledger.db
```

It prints:

```
SEEDED claims=48 attributions=17
```

`--corpus` overrides the corpus directory, which defaults to `corpus/` beside
`seed.py`.

You can then re-derive every verdict from the corpus:

```
python3 run.py check --db ./ledger.db --corpus ./scripts/fixtures/corpus/
```

which ends with:

```
NOT CONFIRMED n=11 attributions=1,2,3,4,5,6,7,8,9,10,11
CHECKED n=17 mismatches=11 not_checked=2 changed=0
```

— one mismatch per plant, because every attribution was seeded as `confirmed`.

## The whole-paper stage

Its names, works, identifiers and addresses are invented for offline use. Do not
run `paper check` on these files with the network and expect the same answers.

`papers/` holds a second, made-up fixture: a short article about rain gardens in
an invented town (also with numbered citations), six invented sources, recorded
answers for its DOI, arXiv id and web addresses (one book has none, so its own
file is its only proof), the passages a writer would supply and the mentions an honest
reader would list. `papers/stage.py` runs it through the real `paper` commands,
offline, with scripted reviewers: once clean (must pass), once per fault (each
changes one thing and must fail naming it) and once per harmless difference
(must still pass). It builds the Word, web page and PDF forms as it goes, and
fills each source out to a believable length. Two cases add a page of citation
shapes and of quotation styles that no list entry answers to; the tool has to
notice every one. A few single quotations also go through the older attribution
checker. The last line of a passing run adds the counts. The PDF cases need the
`pdftotext` program and are shown as waiting without it.

`python3 run.py acceptance --mutants` runs `papers/mutants.py`: each entry
weakens a temporary copy of the skill and the proof must fail it. Add `gate`,
`matcher`, `references` or `ledger` to run one group. When a module changes,
update the entry that no longer applies.

Passing these synthetic cases is not a measure of accuracy on real papers. The
scripted reviewers stand in for the two model readers you supply for real work,
and no human decision is tested by their answers.
