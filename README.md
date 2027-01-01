# Concordance 0.1.0

A citation gate for papers, essays, reports and posts. It looks for invented
references, misquotes, quotations credited to the wrong source and paraphrases
that say more than the source. It also keeps an evidence ledger with recorded
human decisions.

Wording and reference checks are done by the program. Whether a source supports
a sentence is judged by two separate AI model readers that you supply. Their
names, models and companies are recorded as typed, and no label shows that a
source supports a sentence. A PASS is not a guarantee that a paper is correct.
Read [Limitations](#limitations).

## Requirements

- Python 3.11 or newer. No Python packages to install.
- Linux. macOS and Windows have not been verified for this release.
  `transfer export` uses `os.fchmod`, which Windows lacks before Python 3.13.
- Optional: the Poppler tools, for PDF sources. `pdftotext` is required to read
  a PDF. `pdftohtml`, `pdfinfo` and `pdfimages` add checks on raised text, page
  count and picture-only pages.
- Optional: network access, for `refs` and `paper` lookups.
- Optional: two AI reviewers, required for a paper to PASS.

## Get the release

From the
[v0.1.0 release](https://github.com/PaulWhitcombLabs/concordance/releases/tag/v0.1.0),
download `concordance-0.1.0.zip` and its `.sha256` file. Compute the digest and
compare it with the one in that file:

```
sha256sum concordance-0.1.0.zip
```

If they differ, stop. If they match, unzip into a new, empty folder, not over an
older copy:

```
unzip concordance-0.1.0.zip -d concordance-release
```

## Quick start

Run these from the folder that holds `run.py`. They use invented sample files
and need no network.

Check a quotation that is in the source. It answers `exact` and exits 0:

```
python3 run.py quote --source scripts/fixtures/papers/sources/Marrow.md --quote "Sedges and rushes cope with both standing water and summer drought"
```

Change two words. It answers `not found` and exits 1:

```
python3 run.py quote --source scripts/fixtures/papers/sources/Marrow.md --quote "Sedges and rushes cope with both standing water and winter frost"
```

Run the synthetic acceptance proof, which takes longer:

```
python3 run.py acceptance --out ./proof
```

`./proof` must be new or empty. A passing run exits 0 and prints a summary line
beginning `ACCEPTANCE PASS`. Any `CASE WAITING` line names a case that did not
run or does not yet come out right, such as a PDF case without `pdftotext`. The
inputs are synthetic and offline, and the reviewers are scripted. The proof
shows how the program behaves on those samples. It says nothing about your paper,
real lookups or how well a model judges support.

## Use from the command line

```
python3 run.py paper check --paper paper.md --work ./work --fetch   # needs network
python3 run.py refs --file refs.bib                                 # needs network
python3 run.py quote --source source.pdf --quote "the quoted words" # offline
```

To work from your paper's folder, give the full path, as in
`python3 /path/to/concordance-release/run.py quote ...`, adjusted to where
`run.py` landed.

`refs` only looks entries up. `paper check` is the gate: it also needs each cited
work's text, checks quotations and takes both readers' answers. A `found` from a
lookup (`refs` or `paper references`) is not a PASS.

Papers may be `.md`, `.txt`, `.html` or `.docx`. Source texts may be `.md`,
`.txt`, `.html` or `.pdf`. The full paper process, including the two reviewers,
is in [SKILL.md](SKILL.md). `python3 run.py --help` lists every command.

If a work folder was saved by an earlier build, run `paper check` again before
saying anything about its references. A saved lookup without the preprint venue
check is reported as out of date.

## Use as an agent skill

Copy the unzipped files (`run.py`, `SKILL.md` and the folders beside them) into
a new, empty folder named `concordance` where your agent host loads skills,
following that host's instructions. [SKILL.md](SKILL.md) is the entry point. It
is self-contained and needs no other skill. The agent runs `run.py` from that
folder by its full path.

## Exit status

| Command | 0 | 1 | 2 |
|---|---|---|---|
| `paper check`, `paper report` | PASS | FAIL | could not run |
| `refs` | every entry found | any entry not found or not checked | bad input |
| `quote` | words found | edited or not found | not checked |
| `check` (ledger) | ran, **even with mismatches** | | ledger or corpus unreadable |
| `transfer` | done | refused | could not run |
| `acceptance` | pass | fail | bad arguments |

For `check`, read the `MISMATCH` and `CHECKED` lines. Do not treat exit 0 as
"all citations confirmed".

## Privacy and safety

- **Network.** `refs`, `paper references` and `paper check` (with or without
  `--fetch`) look up the DOIs, arXiv numbers and links in a reference list.
  This tells Crossref, DataCite, doi.org, arXiv, video sites and the linked
  hosts what is being checked, along with your IP address. `--fetch` also
  downloads source files, including from the Internet Archive. A link that
  carries a private token is sent as written. For private or unpublished work,
  decide whether that is acceptable before running.
- **Reviewers.** Review packets hold the text of your paper and full source
  texts. Giving them to an AI service shares that material with its provider.
  Get the owner's consent first.
- **Local copies.** The work folder, ledger, exports and reviewer folders hold
  source texts unencrypted. Delete what you no longer need and check before
  sharing.
- **Running code.** `run.py py` and `run.py -c` run any Python with your
  account's rights. Never give an agent standing permission for them, or for
  `run.py` with any arguments.
- **HTTP API.** It has no authentication. Use it only on a single-user machine,
  over loopback. Do not expose it through a proxy, tunnel or port forward.
- **Human decisions.** The ledger cannot tell who is typing. The `human` label
  is trusted as given, so anyone who can write the file or run the commands can
  record a decision.

## Limitations

- The program never judges meaning. Reviewers can be wrong, and one agent posing
  as both cannot be detected.
- No catalog is searched by title. An entry needs its own DOI, arXiv number,
  link or source file.
- The paper report marks a quotation found only by typing raised or lowered text
  plain (`m2` for m²) as such, not `exact`. The `quote` command does not make
  this distinction. Neither can if the source text has already lost the raising.
- An arXiv record may name no venue. If the entry prints one and either reader
  says the source file is silent about it, the entry is not checked. Cite the
  preprint without a venue, or supply a copy that names it. This rests on the
  readers' answers and on recognizing venue words, so check venues yourself. A
  lookup alone does not test this.
- Splitting a reference list and reading journal abbreviations are rule-based,
  and unusual layouts or short forms can still stop an honest paper. A blank line
  between entries, or the journal's full name, helps.
- Page numbers are not checked. Pictures and charts are not read. Claims with no
  source are not checked.
- LaTeX source is not a supported paper format. Macros are not expanded, so
  check the rendered text, not `.tex` files.
- It is not a plagiarism detector or a general fact checker.

## More

- [references/ledger.md](references/ledger.md): the evidence ledger
- [references/interfaces.md](references/interfaces.md): HTTP API and MCP server
- [references/python-api.md](references/python-api.md): Python API
- [scripts/fixtures/README.md](scripts/fixtures/README.md): the synthetic samples

MIT licensed. See [LICENSE](LICENSE).
