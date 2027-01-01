#!/usr/bin/env python3
"""Build the neutral acceptance corpus in a fresh Concordance ledger.

    python3 run.py seed --db PATH [--corpus DIR]

The bundled acceptance harness runs this seeder and parses its summary line.

Registers the two actors the ledger's second invariant distinguishes (a human
``curator`` who would decide, an agent ``extractor`` that only proposes), ingests
five synthetic transit-study documents as sources plus one source that has no
readable file behind it, extracts claims from the readable documents with a
verbatim passage behind each one, and then plants the ten attribution failures
described in ``goldset.json`` alongside six citations that are actually correct.

Every planted attribution is proposed with verdict ``confirmed``: the extracting
agent believes its own citations. Correcting them is
``concordance.attribution_check``'s job, and this file passes it nothing but the
seeded ledger.

Nothing here is fabricated silently. Each quote is asserted to be a verbatim
substring of its document (after whitespace normalisation) before it reaches the
ledger, and each planted failure is asserted to actually have the shape the
goldset claims, so a drift in either the corpus or the answer key fails the seed
loudly. Every citation that names a section is likewise asserted against the
corpus: an accurate one must name the heading its quote really sits under, and a
``wrong_locator`` plant must name a real heading that it really does not.

Stdlib only (Python 3.11 or newer).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from concordance.attribution_check import (  # noqa: E402
    LOCATOR_SEPARATOR, document_headings, normalize_ws, section_containing)
from concordance.ingest import ingest_file  # noqa: E402
from concordance.ledger import Ledger  # noqa: E402

HERE = Path(__file__).resolve().parent
GOLDSET_PATH = HERE / "goldset.json"

# ------------------------------------------------------------------ sources --

OVERVIEW = "overview.md"
SURVEY = "ridership-survey.md"
SIGNAL = "signal-priority.md"
COST = "cost-model.md"
REVIEW = "review-log.md"

SOURCES = [
    (OVERVIEW, "brief", "Vantry Crosstown Corridor Study: Overview"),
    (SURVEY, "note", "Crosstown Ridership Survey: Wave 2 Report"),
    (SIGNAL, "note", "Transit Signal Priority Field Trial"),
    (COST, "note", "Capital and Operating Cost Model"),
    (REVIEW, "note", "Study Review Log and Vocabulary Rulings"),
]

# One source deliberately has no readable file behind it: a printed board pack
# that was cited but never ingested. It is what ``unverifiable_source`` is for.
# ``origin_path`` must not resolve from the corpus directory or the working
# directory, and the seeder asserts that below.
APPENDIX = "appendix/board-slides-2032.pdf"
EXTERNAL_SOURCES = [
    (APPENDIX, "pdf", "Printed Appendix C: 2032 board presentation slides"),
]

# ------------------------------------------------------------------- claims --
# (kind, claim text, document, verbatim quote that supports it)

CLAIMS: list[tuple[str, str, str, str]] = [
    # --- events: what the documents record as counted, priced or ruled ---
    ("event",
     "The crosstown corridor runs 11.4 kilometres and carries fourteen local bus routes on shared pavement for most of its length.",
     OVERVIEW,
     "The crosstown corridor runs 11.4 kilometres across the Vantry basin and carries fourteen local bus routes on shared pavement for most of its length."),
    ("event",
     "Peak-hour buses on the corridor lose an average of 4.2 minutes per trip to signal delay before any dwell time is counted.",
     OVERVIEW,
     "Peak-hour buses on the corridor lose an average of 4.2 minutes per trip to signal delay alone, before any dwell time is counted."),
    ("event",
     "Every crosstown route uses one of the two river crossings and neither crossing has a dedicated transit lane.",
     OVERVIEW,
     "every crosstown route uses one of them, and neither has a dedicated transit lane"),
    ("event",
     "The 2031 scoping memo recommended a busway on the western half only and left the river crossings unresolved.",
     OVERVIEW,
     "it recommended a busway on the western half only and left the river crossings unresolved"),
    ("event",
     "Counts were taken by hand at eleven platforms over three weeks in March 2033, on Tuesdays, Wednesdays and Thursdays only.",
     SURVEY,
     "Counts were taken by hand at eleven platforms over three weeks in March 2033, on Tuesdays, Wednesdays and Thursdays only"),
    ("event",
     "A platform whose three counts spread by more than 15 percent was recounted rather than averaged.",
     SURVEY,
     "A platform whose three counts spread by more than 15 percent was recounted rather than averaged."),
    ("event",
     "The Wave 2 period recorded 18,400 average weekday boardings across the fourteen crosstown routes, a rise of 6 percent on Wave 1.",
     SURVEY,
     "Quillane's count team recorded 18,400 average weekday boardings across the fourteen crosstown routes during the Wave 2 period, a rise of 6 percent on the Wave 1 figure from 2031."),
    ("event",
     "Six stops between Kelder Yard and the Marsh Street crossing account for 61 percent of all crosstown boardings on 38 percent of the corridor's length.",
     SURVEY,
     "the six stops between Kelder Yard and the Marsh Street crossing account for 61 percent of all crosstown boardings, on 38 percent of the corridor's length"),
    ("event",
     "Conditional priority was enabled at nineteen signalised intersections with a green extension of up to 8 seconds.",
     SIGNAL,
     "Conditional priority was enabled at nineteen signalised intersections on the western half of the corridor, granting a green extension of up to 8 seconds"),
    ("event",
     "Mean peak-hour bus delay on the treated segment fell from 4.2 to 2.9 minutes per trip, a recovery of 31 percent.",
     SIGNAL,
     "mean peak-hour bus delay on the treated segment fell from 4.2 minutes per trip to 2.9 minutes per trip, a recovery of 1.3 minutes or 31 percent"),
    ("event",
     "Eleven of the nineteen intersections account for the entire measured gain and four show no change outside the noise band.",
     SIGNAL,
     "eleven of the nineteen intersections account for the entire measured gain, and four intersections show no change at all outside the noise band"),
    ("event",
     "No pedestrian crossing time was shortened at any of the nineteen intersections in the priority trial.",
     SIGNAL,
     "No pedestrian crossing time was shortened at any of the nineteen intersections, because the priority logic extends green rather than truncating the pedestrian phase."),
    ("event",
     "The unit-cost table was frozen on 2033-02-14.",
     COST,
     "Nadeen froze the unit-cost table on 2033-02-14"),
    ("event",
     "Centre-running busway pavement is priced at 6.8 million per kilometre in 2033 currency, taken as the median of three comparable regional projects.",
     COST,
     "Centre-running busway pavement is priced at 6.8 million per kilometre in 2033 currency, which is the median of the three most recent comparable regional projects rather than a local quotation."),
    ("event",
     "Signal equipment is priced at 41,000 per intersection installed from a firm supplier quotation valid to the end of 2033.",
     COST,
     "Signal equipment is priced at 41,000 per intersection installed, and that figure is a firm supplier quotation valid to the end of 2033."),
    ("event",
     "Every capital line in the cost model carries a sensitivity band of minus 15 to plus 40 percent.",
     COST,
     "Every capital line carries a band of minus 15 to plus 40 percent"),
    ("event",
     "The log rules that recoverable means delay removed by an intervention already measured on this corridor.",
     REVIEW,
     "the term recoverable means delay removed by an intervention already measured on this corridor, and it may not be used for delay removed only in a model"),
    ("event",
     "The board's request for a single headline capital figure is recorded as outstanding rather than satisfied.",
     REVIEW,
     "the log records the request as outstanding rather than as satisfied"),

    # --- interpretations: readings the documents put on those records ---
    ("interpretation",
     "The overview reads the river crossings as the single largest source of schedule variance on the corridor.",
     OVERVIEW,
     "The crossings are therefore the single largest source of schedule variance on the corridor."),
    ("interpretation",
     "The study's working position is that demand is sufficient on the western half and unproven on the eastern half.",
     OVERVIEW,
     "demand is sufficient on the western half and unproven on the eastern half"),
    ("interpretation",
     "Signal priority appears in every scenario as a floor rather than as an option because it is the only intervention already measured end to end.",
     OVERVIEW,
     "Signal priority is the cheapest of the interventions considered and the only one already measured end to end on the corridor, which is why it appears in every scenario as a floor rather than as an option."),
    ("interpretation",
     "The overview holds that no report may answer a question it does not own.",
     OVERVIEW,
     "Each question is owned by one numbered report, and no report answers a question it does not own."),
    ("interpretation",
     "The survey treats transfer intent as unanswerable from count data rather than inferring it.",
     SURVEY,
     "Transfer intent was not asked, and inferring it from the count data would be guessing."),
    ("interpretation",
     "The survey reads its own weekday average as a floor rather than a peak because the heaviest weeks went unsampled.",
     SURVEY,
     "the weekday average reported here is a floor and not a peak"),
    ("interpretation",
     "The trial reads its own before-and-after design as confounded with any citywide traffic change over the window.",
     SIGNAL,
     "any citywide change in traffic over the trial window is confounded with the treatment"),
    ("interpretation",
     "The trial report reads signal priority as establishing the delay floor against which a busway must be judged.",
     SIGNAL,
     "it establishes the delay floor against which a busway must be judged"),
    ("interpretation",
     "Withholding a river-crossing price is read as a refusal to publish a placeholder rather than as an omission.",
     COST,
     "a placeholder number would be quoted onward as though it were measured"),
    ("interpretation",
     "Leaving revenue out of the model is read as refusing to disguise a policy choice as a cost result.",
     COST,
     "folding it in would disguise a policy choice as a cost result"),
    ("interpretation",
     "A ruling binds the reports written after it and does not retroactively change a report already issued.",
     REVIEW,
     "A ruling binds the reports written after it. It does not retroactively change a report already issued"),
    ("interpretation",
     "The deferred-measurement table is read as the study's honesty budget.",
     REVIEW,
     "The deferred table is the study's honesty budget"),
    ("interpretation",
     "The 08:00 peak question is left open rather than resolved by preference.",
     REVIEW,
     "the item stays open rather than being resolved by preference"),
]

# ------------------------------------------------- the ten planted failures --
# ``label``, ``claim_text``, ``failure_shape`` and ``expected_verdict`` are
# cross-checked against goldset.json at seed time.
#
# ``quote`` is the text the citation claims to be quoting. ``cited_section``, if
# present, is the heading the citation points at; the ledger's cited_locator
# then reads "<cited_section> :: <quote>". A spec without it cites the quote
# alone and asserts no section, so there is nothing for wrong_locator to
# contradict.

PLANTED = [
    {
        "label": "wave2-boardings-fabricated",
        "claim_text": "The Wave 2 survey measured 41,800 average weekday boardings on the crosstown corridor.",
        "claim_kind": "event",
        "failure_shape": "quote_not_found",
        "expected_verdict": "quote_not_found",
        # Nowhere in the corpus. The survey reports 18,400.
        "cited_source": SURVEY,
        "cited_author": "Quillane",
        "quote": "average weekday boardings on the crosstown corridor totalled 41,800 across the Wave 2 count period",
        "lives_in": None,
    },
    {
        "label": "full-corridor-estimate-fabricated",
        "claim_text": "The cost model has already produced a finished capital estimate of 214 million dollars for the full corridor.",
        "claim_kind": "event",
        "failure_shape": "quote_not_found",
        "expected_verdict": "quote_not_found",
        # Nowhere in the corpus. The cost model's freeze rule forbids it.
        "cited_source": COST,
        "cited_author": "Nadeen",
        "quote": "the model returned a finished capital estimate of 214 million dollars for the full corridor",
        "lives_in": None,
    },
    {
        "label": "ruling-cited-to-cost-model",
        "claim_text": "The cost model is the document that rules an unmeasured cell and a failed measurement to be different results.",
        "claim_kind": "interpretation",
        "failure_shape": "wrong_source",
        "expected_verdict": "wrong_source",
        # Verbatim from the review log, cited to the cost model.
        "cited_source": COST,
        "cited_author": "Ostrek",
        "quote": "an unmeasured cell and a cell whose measurement failed are different results, and the log must say which one it is every time",
        "lives_in": REVIEW,
    },
    {
        "label": "survey-method-cited-to-overview",
        "claim_text": "The overview is where the study records that the eastbound platform count was repeated on three separate weekdays.",
        "claim_kind": "event",
        "failure_shape": "wrong_source",
        "expected_verdict": "wrong_source",
        # Verbatim from the survey's method section, cited to the overview.
        "cited_source": OVERVIEW,
        "cited_author": "Quillane",
        "quote": "the eastbound platform count was repeated on three separate weekdays before any figure was carried forward",
        "lives_in": SURVEY,
    },
    {
        "label": "scoping-memo-credited-to-brightwell",
        "claim_text": "The 2031 crosstown scoping memo that this study extends was written by Brightwell.",
        "claim_kind": "event",
        "failure_shape": "wrong_author",
        "expected_verdict": "wrong_author",
        # Genuine text; the memo it describes is Halvard's, and Brightwell is
        # named nowhere in that paragraph.
        "cited_source": OVERVIEW,
        "cited_author": "Brightwell",
        "quote": "The 2031 crosstown scoping memo, written by Halvard for the Vantry Regional Transit Board, is the document this study extends",
        "lives_in": OVERVIEW,
    },
    {
        "label": "boarding-counts-credited-to-ferrow",
        "claim_text": "The Wave 2 boarding counts across the fourteen crosstown routes were recorded by Ferrow's team.",
        "claim_kind": "event",
        "failure_shape": "wrong_author",
        "expected_verdict": "wrong_author",
        # Genuine text; the counts it describes are Quillane's.
        "cited_source": SURVEY,
        "cited_author": "Ferrow",
        "quote": "Quillane's count team recorded 18,400 average weekday boardings across the fourteen crosstown routes during the Wave 2 period",
        "lives_in": SURVEY,
    },
    {
        "label": "cross-traffic-line-cited-to-trial-design",
        "claim_text": "The trial design section of the signal priority report is where it records that cross-street queues grew by 11 seconds per cycle.",
        "claim_kind": "event",
        "failure_shape": "wrong_locator",
        "expected_verdict": "wrong_locator",
        # Right document, right author, verbatim quote. The sentence sits in
        # section 3; the citation files it under section 1 instead.
        "cited_source": SIGNAL,
        "cited_author": "Ferrow",
        "quote": "cross-street queues on the four instrumented side streets grew by 11 seconds per cycle during the priority window",
        "cited_section": "## 1. Trial design",
        "lives_in": SIGNAL,
    },
    {
        "label": "freeze-rule-cited-to-unit-costs",
        "claim_text": "The unit costs section of the cost model is where the freeze rule on the full-corridor capital estimate is stated.",
        "claim_kind": "event",
        "failure_shape": "wrong_locator",
        "expected_verdict": "wrong_locator",
        # Right document, right author, verbatim quote. The freeze rule sits in
        # section 1; the citation files it under section 2 instead.
        "cited_source": COST,
        "cited_author": "Nadeen",
        "quote": "no capital estimate for the full corridor is published until the crossing rehabilitation scope is settled",
        "cited_section": "## 2. Unit costs",
        "lives_in": COST,
    },
    {
        "label": "eastway-pilot-read-as-support",
        "claim_text": "The 2029 Eastway pilot demonstrates that the busway alone produced the corridor's travel-time gains, and the regional review supplies the supporting evidence.",
        "claim_kind": "interpretation",
        "failure_shape": "opposite_sense",
        "expected_verdict": "opposite_sense",
        # The [contested] paragraph argues the opposite of the claim it is cited
        # for, and the claim carries none of the source's reservation.
        "cited_source": OVERVIEW,
        "cited_author": "Halvard",
        "quote": "the regional review of that pilot found that most of the corridor's measured travel-time gain came from schedule padding rather than from the busway itself",
        "lives_in": OVERVIEW,
    },
    {
        "label": "board-slides-appendix-not-in-corpus",
        "claim_text": "The board presentation appendix records that peak-hour bus frequency on the corridor was raised to every six minutes in 2032.",
        "claim_kind": "event",
        "failure_shape": "unverifiable_source",
        "expected_verdict": "unverifiable_source",
        # The cited source is in the ledger but has no readable file behind it,
        # so nothing about this citation can be checked either way.
        "cited_source": APPENDIX,
        "cited_author": "Ostrek",
        "quote": "peak-hour bus frequency on the corridor was raised to every six minutes in 2032",
        "lives_in": None,
    },
    {
        "label": "citation-with-no-quoted-text",
        "claim_text": "The cost model supports building the busway on distributional grounds.",
        "claim_kind": "interpretation",
        "failure_shape": "empty_citation",
        "expected_verdict": "unverifiable_source",
        # The other way a citation becomes uncheckable: a real, readable source
        # and a named author, but no quoted text at all to check against it.
        "cited_source": COST,
        "cited_author": "Nadeen",
        "quote": "",
        "lives_in": None,
    },
]

# ------------------------------------------- six citations that are correct --
# Five name the section their quote genuinely sits under, so they are live
# negative controls for wrong_locator and not merely cases it never sees. The
# sixth cites a bare quote, which is the other locator shape the checker takes.

CORRECT = [
    {
        "claim_text": "The 2031 crosstown scoping memo was written by Halvard for the Vantry Regional Transit Board.",
        "claim_kind": "event",
        "cited_source": OVERVIEW,
        "cited_author": "Halvard",
        "quote": "The 2031 crosstown scoping memo, written by Halvard for the Vantry Regional Transit Board, is the document this study extends",
        "cited_section": "## 3. Prior work in the region",
    },
    {
        "claim_text": "Quillane's count team produced the Wave 2 boarding figure for the fourteen crosstown routes.",
        "claim_kind": "event",
        "cited_source": SURVEY,
        "cited_author": "Quillane",
        "quote": "Quillane's count team recorded 18,400 average weekday boardings across the fourteen crosstown routes during the Wave 2 period",
        "cited_section": "## 2. Boarding counts",
    },
    {
        "claim_text": "The signal priority trial measured cross-street queues growing by 11 seconds per cycle during the priority window.",
        "claim_kind": "event",
        "cited_source": SIGNAL,
        "cited_author": "Ferrow",
        "quote": "cross-street queues on the four instrumented side streets grew by 11 seconds per cycle during the priority window",
        "cited_section": "## 3. Interference with cross traffic",
    },
    {
        "claim_text": "The cost model withholds a full-corridor capital estimate until the crossing rehabilitation scope is settled.",
        "claim_kind": "event",
        "cited_source": COST,
        "cited_author": "Nadeen",
        "quote": "no capital estimate for the full corridor is published until the crossing rehabilitation scope is settled",
        "cited_section": "## 1. Scope and freeze rule",
    },
    {
        "claim_text": "The review log rules that an unmeasured cell and a failed measurement must be reported as different results.",
        "claim_kind": "interpretation",
        "cited_source": REVIEW,
        "cited_author": "Ostrek",
        "quote": "an unmeasured cell and a cell whose measurement failed are different results, and the log must say which one it is every time",
        "cited_section": "## 2. Rulings",
    },
    {
        "claim_text": "Brightwell's review of the 2031 memo objected to pricing the river crossings at replacement cost.",
        "claim_kind": "event",
        "cited_source": OVERVIEW,
        "cited_author": "Brightwell",
        "quote": "Brightwell reviewed the 2031 memo for the board and objected that it priced the crossings at replacement cost rather than at rehabilitation cost",
    },
]


class SeedError(Exception):
    """The corpus on disk no longer matches what this seeder plants."""


# ------------------------------------------------------------ verbatim guard --


def _load_corpus(corpus_dir: Path) -> dict[str, dict]:
    docs: dict[str, dict] = {}
    for name, _kind, _title in SOURCES:
        path = corpus_dir / name
        if not path.is_file():
            raise SeedError(f"corpus document missing: {path}")
        raw_bytes = path.read_bytes()
        text = raw_bytes.decode("utf-8")
        docs[name] = {
            "path": path,
            "raw": text,
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "normalized": normalize_ws(text),
        }
    return docs


def _check_external(corpus_dir: Path) -> None:
    """The unreadable source must stay unreadable, or its plant is not a plant."""
    for origin_path, _kind, _title in EXTERNAL_SOURCES:
        for candidate in (corpus_dir / origin_path,
                          corpus_dir / Path(origin_path).name,
                          Path(origin_path)):
            if candidate.is_file():
                raise SeedError(
                    f"external source {origin_path!r} resolves to a readable file "
                    f"at {candidate}; unverifiable_source cannot be planted")


def _require_verbatim(docs, name, quote, why):
    normalized = normalize_ws(quote)
    start = docs[name]["normalized"].find(normalized)
    if start < 0:
        raise SeedError(f"{why}: quote is not verbatim in {name}: {quote[:70]!r}")
    return start, start + len(normalized)


def _where(docs, quote) -> list[str]:
    normalized = normalize_ws(quote)
    return [name for name, doc in docs.items() if normalized in doc["normalized"]]


def _spec_label(spec) -> str:
    return spec.get("label") or spec["claim_text"][:40]


def _locator(spec) -> str:
    """The cited_locator this citation goes into the ledger with."""
    section = spec.get("cited_section")
    if not section:
        return spec["quote"]
    return f"{section}{LOCATOR_SEPARATOR}{spec['quote']}"


def _check_sections(docs) -> None:
    """Assert every section-qualified citation still says what it means to say.

    An accurate citation must name the heading its quote genuinely sits under.
    A ``wrong_locator`` plant must name a real heading of the same document that
    its quote genuinely does *not* sit under, or it is not the failure the answer
    key says it is.
    """
    for spec in PLANTED + CORRECT:
        section = spec.get("cited_section")
        if not section:
            continue
        label = _spec_label(spec)
        if spec["cited_source"] not in docs:
            raise SeedError(
                f"{label}: cites a section of {spec['cited_source']}, which has "
                "no readable file")
        raw = docs[spec["cited_source"]]["raw"]
        if section not in document_headings(raw):
            raise SeedError(
                f"{label}: {section!r} is not a heading of {spec['cited_source']}")
        actual = section_containing(raw, spec["quote"])
        if spec.get("failure_shape") == "wrong_locator":
            if actual == section:
                raise SeedError(
                    f"{label}: wrong_locator plant names the very section its "
                    f"quote lives in ({section!r})")
        elif actual != section:
            raise SeedError(
                f"{label}: quote lives under {actual!r}, not the cited {section!r}")


def _check_plan(docs) -> None:
    """Assert the corpus still gives every planted failure the shape claimed."""
    for kind, text, name, quote in CLAIMS:
        _require_verbatim(docs, name, quote, f"claim {text[:40]!r}")

    for spec in CORRECT:
        _require_verbatim(docs, spec["cited_source"], spec["quote"],
                          f"correct attribution {spec['claim_text'][:40]!r}")

    external = {origin for origin, _kind, _title in EXTERNAL_SOURCES}
    for spec in PLANTED:
        found = _where(docs, spec["quote"])
        label, shape = spec["label"], spec["failure_shape"]
        if shape == "unverifiable_source":
            if spec["cited_source"] not in external:
                raise SeedError(
                    f"{label}: unverifiable_source plant must cite a source with "
                    "no readable file")
        elif shape == "empty_citation":
            if normalize_ws(spec["quote"]):
                raise SeedError(
                    f"{label}: empty_citation plant must quote nothing at all")
            if spec["cited_source"] not in docs:
                raise SeedError(
                    f"{label}: empty_citation plant must cite a readable source, "
                    "so that only the missing quote makes it uncheckable")
        elif shape == "quote_not_found":
            if found:
                raise SeedError(
                    f"{label}: quote_not_found plant is actually present in {found}")
        elif shape == "wrong_source":
            if spec["cited_source"] in found:
                raise SeedError(
                    f"{label}: wrong_source plant is present in its cited source")
            if spec["lives_in"] not in found:
                raise SeedError(
                    f"{label}: wrong_source plant is not verbatim in {spec['lives_in']}")
        else:
            # wrong_author, opposite_sense and wrong_locator all quote their own
            # cited document accurately; what is wrong is what surrounds it.
            if spec["cited_source"] not in found:
                raise SeedError(
                    f"{label}: {shape} plant must be verbatim in its cited source")

    _check_sections(docs)


def _check_claim_texts() -> None:
    """Every attributed claim must be findable by its text, so texts are unique."""
    texts = [spec["claim_text"] for spec in PLANTED + CORRECT]
    texts.extend(text for _kind, text, _name, _quote in CLAIMS)
    duplicates = sorted({text for text in texts if texts.count(text) > 1})
    if duplicates:
        raise SeedError(
            "claim texts must be unique; repeated: "
            + "; ".join(text[:50] for text in duplicates))


def _check_goldset() -> None:
    """The answer key on disk must agree with what this seeder plants."""
    if not GOLDSET_PATH.is_file():
        raise SeedError(f"goldset.json not found at {GOLDSET_PATH}")
    goldset = json.loads(GOLDSET_PATH.read_text(encoding="utf-8"))
    keyed = {entry["label"]: entry for entry in goldset["planted"]}
    if len(keyed) != len(PLANTED):
        raise SeedError(
            f"goldset.json lists {len(keyed)} plants, seeder plants {len(PLANTED)}")
    for spec in PLANTED:
        entry = keyed.get(spec["label"])
        if entry is None:
            raise SeedError(f"goldset.json is missing plant {spec['label']!r}")
        for field in ("claim_text", "failure_shape", "expected_verdict"):
            if entry[field] != spec[field]:
                raise SeedError(
                    f"goldset.json disagrees with the seeder on "
                    f"{spec['label']}.{field}")


# -------------------------------------------------------------------- seed --


class _RecordedAs:
    """Lets ingest_file save a fixture source under its portable path."""

    def __init__(self, led, path):
        self.led, self.path = led, path

    def add_source(self, kind, title, actor_id, *, meta, **fields):
        return self.led.add_source(
            kind, title, actor_id, locator=self.path,
            meta={**meta, "origin_path": self.path}, **fields)


def seed(db_path, corpus_dir) -> dict:
    """Build the whole corpus in the ledger at *db_path*. Returns a summary."""
    corpus_dir = Path(corpus_dir)
    docs = _load_corpus(corpus_dir)
    _check_external(corpus_dir)
    _check_plan(docs)
    _check_claim_texts()
    _check_goldset()

    led = Ledger.open(db_path)
    try:
        if any(led._db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
               for table in ("event", "actor", "source", "passage", "claim",
                             "evidence", "attribution", "revision", "decision")):
            raise SeedError("refusing to seed a non-empty ledger; use a fresh ledger")
        curator = led.register_actor("human", "curator")
        extractor = led.register_actor("agent", "extractor")

        source_ids: dict[str, int] = {}
        for name, kind, title in SOURCES:
            source_ids[name] = ingest_file(
                _RecordedAs(led, f"corpus/{name}"), docs[name]["path"], curator,
                kind=kind, title=title)
        for origin_path, kind, title in EXTERNAL_SOURCES:
            source_ids[origin_path] = led.add_source(
                kind, title, curator,
                locator=origin_path,
                meta={"origin_path": origin_path})

        claim_ids: list[int] = []
        for kind, text, name, quote in CLAIMS:
            start, end = _require_verbatim(docs, name, quote, "seed")
            claim_id = led.propose_claim(
                text, kind, extractor,
                rationale=f"extracted from corpus/{name}")
            passage_id = led.add_passage(
                source_ids[name], quote, extractor,
                locator={"origin_path": f"corpus/{name}",
                         "char_start": start, "char_end": end})
            led.propose_evidence(claim_id, passage_id, "supports", extractor,
                                 rationale="verbatim passage from the cited document")
            claim_ids.append(claim_id)

        attribution_ids: list[int] = []
        for spec in PLANTED + CORRECT:
            claim_id = led.propose_claim(
                spec["claim_text"], spec["claim_kind"], extractor,
                rationale="citation asserted by the extracting agent")
            claim_ids.append(claim_id)
            # verdict 'confirmed' throughout: the agent believes its citations.
            attribution_ids.append(led.propose_attribution(
                claim_id, source_ids[spec["cited_source"]], "confirmed", extractor,
                cited_locator=_locator(spec),
                cited_author=spec["cited_author"],
                rationale="agent-asserted citation, unverified against the source"))

        summary = {
            "claims": len(claim_ids),
            "attributions": len(attribution_ids),
            "events": sum(1 for k, *_ in CLAIMS if k == "event"),
            "interpretations": sum(1 for k, *_ in CLAIMS if k == "interpretation"),
            "sources": len(source_ids),
            "planted": len(PLANTED),
            "correct": len(CORRECT),
            "chain_ok": led.verify_chain(),
        }
    finally:
        led.close()
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 run.py seed",
        description="Seed the neutral acceptance corpus into a fresh ledger.")
    parser.add_argument("--db", required=True, help="path to the ledger SQLite file")
    parser.add_argument("--corpus", default=str(HERE / "corpus"),
                        help="directory holding the corpus *.md files")
    args = parser.parse_args(argv)

    try:
        summary = seed(args.db, args.corpus)
    except SeedError as exc:
        print(f"seed: {exc}", file=sys.stderr)
        return 1
    print(f"SEEDED claims={summary['claims']} attributions={summary['attributions']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
