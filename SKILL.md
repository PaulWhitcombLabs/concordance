---
name: concordance
description: >-
  Citation gate for papers, essays, reports and posts, above all ones written
  with AI or with AI help. Catches invented or hallucinated references,
  misquotes, quotes credited to the wrong source and paraphrases that say more
  than the source. Use when asked to check a paper's citations, sources,
  bibliography, reference list or quotes, whether the AI made anything up,
  whether a cited work exists, or whether one quote really appears in a
  document, and before calling any AI-written or AI-assisted paper with
  citations finished, even if nobody says "concordance". Papers in .md, .txt,
  .html or .docx; source texts in .md, .txt, .html or .pdf. Also keeps an
  evidence ledger with human approvals and exports evidence packs. Not for
  plagiarism detection, restyling citations, or fact-checking claims that cite
  no source.
---

# Concordance: no invented citations

`run.py` here runs everything, with Python 3.11+ (and `pdftotext` for PDF
sources). Give its full path and run it from the paper's folder.

For one quote or a bibliography, see "Shorter jobs".

## Privacy and permissions

- `refs`, `paper references` and `paper check`, even without `--fetch`, send the
  reference list's DOIs, arXiv numbers and links to outside services and linked
  hosts. `--fetch` downloads from them. For private or unpublished material, tell
  the person this and get their consent before any lookup.
- Reviewer folders hold the paper and full source texts. Before giving them to
  another agent, model or person outside what the person has already approved,
  say who receives them and get consent. Without consent, do not share; the paper
  stays FAIL.
- `run.py py` and `run.py -c` run any Python. Never ask for or rely on a blanket
  permission for them or for `run.py` with any arguments. Approve each script
  after reading it.

## The paper gate

While writing, give each reference entry its own proof: a DOI, arXiv number or
link copied from a page you opened, or the work's file, saved for step 3. Never
write an identifier from memory.

```
python3 run.py paper check --paper paper.md --work ./work --fetch
```

It prints what to fix and what is still needed (details in `work/report.md`).
Exit 0 is PASS, 1 FAIL, 2 could not run.

Never soften a FAIL or call a paper finished without a PASS. To clear a
problem, quote exactly, reword to the source, or cut. Do not edit the person's
paper unless they say so; tell them what to change.

### 1. Inventory

Needs a reference list or full footnotes (export a PDF paper to an accepted
format). A citation with no entry, an unreadable entry or quotation mark, or no
citations fails.

Anything it cannot classify (such as an uncited quotation, a name, a picture or
a link) is HELD for the reviewers, and clears only if both find no unsupported
use of a source and neither ever said otherwise. Otherwise cite or cut it. For
the paper's own quoted phrase, `work/marks.json` can give them a reason, which
clears nothing: `{"not_source_quotation": [{"id": "Q-1234abcd", "reason": "our
term"}]}`

### 2. References

Each entry is checked against its own proof: its DOI, arXiv number, link, or the
file on record for it. The title and every named author must match. No catalog
is searched for a title.

- `found_wrong_details`, including a DOI or page that does not exist: correct the
  entry from the real record, or cut it and every claim resting on it. Do not
  swap in a similar work you have not read.
- `not_checked`: do what its note says, usually add a DOI, arXiv number, link
  or file, or rerun a failed lookup. A file proves a work only if its opening
  names every author (get a clean copy of a garbled scan) and both reviewers
  answer yes.
- If only your wording of a journal, book or conference name differs from the
  published record's, ordinary abbreviations are fine: both reviewers are asked
  "is this the same journal, book or conference?" and both must say yes.
- An arXiv record may name no venue while the entry prints one. The lookup can
  still say `found`; the gate then relies on the reviewers' reading of the file.
  A "silent" answer leaves the entry `not_checked`: cite the preprint without a
  venue, or supply a copy that names it.
- `found` is a lookup result, not a PASS. Only the report of `paper check` is the
  gate. Rerun it on a work folder saved by an earlier build before making any
  claim about its references.
- A conference paper known only by arXiv number may need the publisher's DOI,
  or no proceedings name.
- If a publisher's web page misspells an author, link the paper's own PDF.
- A linked page whose entry names no author passes only if the link opens, the
  title matches, the page names no author the entry leaves out, and both
  reviewers answer yes. No author is checked, and the report says so. Never drop
  an author to use this.

### 3. Sources

Every cited work needs its text on file, even with a DOI or link. `--fetch`
downloads what it can, but not catalog, shop or landing pages. Add the rest:

```
python3 run.py paper sources --work ./work --add R-1234abcd source.pdf --from "where it came from"
```

The file must be the work itself, from the person or from the publisher, author
or archive, with 1,000 words or more and the full title and a cited author's
name in its opening pages. Never type, summarize or recall text into a source
file, or edit one. Check each file in `work/sources/`.

Print-only works fail: get a digital copy or cut.

### 4. Quotes

The tool only finds a quotation: word for word in the cited source, within one
paragraph, with its capitals, marked edits (`...`, `[t]he`) allowed. Both
reviewers judge every one found. Fix any that is `not found`, `in another
source` or `not continuous`. "Closest words" are only a hint; read them in the
source.

### 5. Passages

Reviewers judge every citation with the whole paper in front of them, the mark
shown as `>>> mark <<<`. So passages must cover all the paper credits to that source there. Copy them exactly (four or more words each) into
`work/passages.json`, in the format "Still needed" shows. Found quotations already count.

If the source does not support it all, or it is the author's own comparison,
give no passage and tell the person what to reword.

When the paper names a listed, cited author again without a citation, `paper inventory`
gives that name an id (`M-...`). Cite it again, or give passages for that id
and the work meant. Both reviewers then judge it like a citation.

For a PDF source, copy from its text, written outside `work/`:

```
pdftotext -enc UTF-8 source.pdf "$(mktemp -d)/source.txt"
```

### 6. Two reviewers

Start once passages are in for the sources on file and the paper is nearly
final: any edit to its text asks every claim and quotation again. Do not wait for missing sources. You need two agents, neither the paper's
writer, on different companies' models if available, else different models.
Without them the paper stays FAIL. Never write or edit their answers.

`paper check` writes the packets (if `report.md` says `paper packets`, that is
`python3 run.py paper packets --work ./work`). "Still needed" names each
reviewer's files and answer files. Give each reviewer a new temporary folder,
never `work/`:

```
A=$(mktemp -d); B=$(mktemp -d)
cp work/review/*_A* "$A"/; cp work/review/*_B* "$B"/
```

Get consent first for private material (see "Privacy and permissions"), and
delete these folders once the answers are stored.

Tell agent A, and B likewise, with the folder's full path:

> Follow INSTRUCTIONS_A.md in [folder]. Read nothing outside that folder, and
> write your answer files there.

Say nothing about what you expect. Then store:

```
python3 run.py paper reading --work ./work --reviewer A --name reviewer-a --model MODEL --company COMPANY --file "$A/read_A.json"
python3 run.py paper verdicts --work ./work --reviewer A --name reviewer-a --model MODEL --company COMPANY --file "$A/answers_A.json"
```

and likewise for B as `reviewer-b`. Give the true model and company.

They also say whether each source file is the work: yes, no or silent. After
"no", add the real work. "silent" means the file does not show the journal,
conference, book or proceedings the entry names, so it cannot prove that entry
or a preprint's unconfirmed venue.

Each folder holds the full text of the sources to judge against, since a source may reject a passage pages
away. "supported" and "fair" need four exact words per source; a reviewer may recopy any not found.

Plain phrases such as "they argue" can stand beside a cleared citation. A short name for a
work, or a person or work described by a cited source, needs an explicit link when the
entry alone does not identify it. Both readers must independently use `supported_by`
for the same occurrence, citation mark and reference entry in that paragraph. They must
agree the source supports the sentence. Each copies the identifiers from the reading
packet and at least four exact words from that entry's passage or context. Use the
same link on a matching held item. The ordinary checks on the citation still apply.
Changed evidence requires fresh links. If a link is missing, disputed or unsupported,
the paper fails. A link never clears an uncited quotation.

Never ask again for a yes. To answer a "no", change the text or quotation, or
for a claim try one genuinely different passage, once. A "no" stands through
edits elsewhere in the paper, until the claim's own paragraph changes.

After any change, rerun and answer only what is listed, in new folders.

### 7. Report and final check

Tell the person the report's first lines with any labels (such as "2 sources
added by hand"), both models, and what is left. Works proved only by their file
are named first; the final checker opens those first.

Before calling it finished, a separate agent or person who did not write it
runs:

```
python3 run.py paper check --paper paper.md --work ./work --fresh --fetch
```

`--fresh` redoes lookups, downloads and checks but keeps reviews and added
files, so the checker opens those and reads what was marked or passed after a
first "no".

## What a PASS means

- Every cited reference was confirmed by its own DOI, arXiv number or link, or
  by its file and both reviewers, with each work's full text on file.
- Every quotation's words are in its source. One found only by typing raised or
  lowered text plain is labeled "same words, raised or lowered text typed plain",
  not `exact`; compare it with the source.
- The tool never judges meaning. Two AI reviewers, given the whole paper and the
  full text of each source, judged every quotation and paraphrase, and either
  "no" would have stopped the paper. The tool can't tell how much of a source
  they read.
- Anything unread, changed or unreachable counts as not checked, and fails.

Known limits: good work can be stopped. An invented subtitle after a full stop
on a real article may only be noted; so is a journal or conference when the
published record names none, and a wrong year. Page numbers are unchecked. A short
name cannot borrow a citation from another paragraph. Pictures and charts are not read (reviewers are told), nor are unsourced claims
checked. One agent posing as both reviewers is undetectable, so a non-writer does the final check.

Reference splitting, venue words and journal abbreviations are read by rules, so
unusual forms can be misread. Reviewer, model and company labels are taken as
typed and do not show that a source supports a sentence. LaTeX macros are not
expanded.

## Asking the person

Make questions phone-sized: numbered, one line each, with choices ("Line 22,
Kuhn 1962: no digital text. Send a file, or cut?"). Record only their answers;
a yes cannot turn a FAIL into a PASS.

## Shorter jobs

### One quote

Never verify from memory; ask for the source file.

```
python3 run.py quote --source source.pdf --quote "the quoted words"
```

Report the result shown. Only "exact" and "same
words, different spacing or quote marks" mean the words are there, and neither
shows the source supports what they are cited for. This command does not flag
raised or lowered text typed plain (`m2` for m²), so compare such characters with
the source. It runs offline. Exit 0 means the words were found, 1 edited or not
found, 2 not checked.

### A bibliography

```
python3 run.py refs --file refs.bib
```

Takes `.bib`, `.txt` or `.md`; `--json` for machine output. It uses only each
entry's DOI, arXiv number or link, so one with none is `not checked`. It needs
the network. Exit 0 means every entry was found, 1 not, 2 bad input. This is a
lookup, not the paper gate: it reads no source file, so it cannot settle a venue
that an arXiv record does not name.

## Lasting records and other tools

- [references/ledger.md](references/ledger.md): read for a lasting record with
  the person's approvals, evidence packs, `check`, `review`, `seed` or
  `acceptance`.
- [references/interfaces.md](references/interfaces.md): read for the HTTP API or
  MCP server.
- [references/python-api.md](references/python-api.md): read when writing code
  against the package.
