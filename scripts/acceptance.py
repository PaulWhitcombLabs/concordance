#!/usr/bin/env python3
"""Run Concordance's end-to-end acceptance proof against the bundled fixture.

After the ledger proof it runs a made-up article through the ``paper``
commands (see fixtures/papers/). ``--mutants`` checks the proof itself by
running it against deliberately weakened copies of the skill.

Self-contained: the ledger package lives in ``concordance/`` next to this file,
and the fixture assets live in ``fixtures/`` next to this file. Nothing outside
the skill directory is read, and no path is hard-coded to any machine.

Run it from the skill directory::

    python3 run.py acceptance --out ./proof
"""
from __future__ import annotations

import argparse
import html
import importlib.util
import json
import os
import re
import string
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path


# ``scripts/`` -- the import root for the vendored package. ``schema.sql`` sits
# here too, which is where ``concordance.ledger`` looks for it.
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Fixture assets, bundled under fixtures/ (see fixtures/README.md). Overridable at
# run time with --fixtures; relative values resolve against the current
# directory, so no absolute path is ever baked in.
DEFAULT_FIXTURES = ROOT / "fixtures"

SEED_SCRIPT = "seed.py"
CORPUS_DIRNAME = "corpus"
GOLDSET_FILENAME = "goldset.json"
REPORT_FILENAME = "expected.md"

from concordance.attribution_check import run_checks  # noqa: E402
from concordance.export import export_pack  # noqa: E402
from concordance.ingest import verify_quote  # noqa: E402
from concordance.ledger import Ledger, LedgerError  # noqa: E402


class AcceptanceError(RuntimeError):
    """A failed acceptance assertion."""


def _child_env() -> dict[str, str]:
    """Environment for child processes, with the vendored package importable.

    A fixture's seed script lives in ``fixtures/``, so Python puts that
    directory -- not the package root -- on ``sys.path``. Exporting PYTHONPATH
    is what makes ``import concordance`` work from anywhere in the bundle, and
    the launcher provides the same import access for normal commands.
    """
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    return env


def _check_fixtures(fixtures: Path) -> None:
    """Fail early and legibly when the fixture set is absent or incomplete."""
    if not fixtures.is_dir():
        raise AcceptanceError(
            f"fixture directory not found: {fixtures} -- the acceptance fixture is "
            "bundled under fixtures/; see fixtures/README.md"
        )
    required = [
        (fixtures / SEED_SCRIPT, f"seed script {SEED_SCRIPT}"),
        (fixtures / CORPUS_DIRNAME, f"corpus directory {CORPUS_DIRNAME}/"),
        (fixtures / GOLDSET_FILENAME, f"answer key {GOLDSET_FILENAME}"),
    ]
    missing = [label for path, label in required if not path.exists()]
    if missing:
        raise AcceptanceError(
            f"fixture set at {fixtures} is incomplete, missing: "
            + ", ".join(missing)
            + " -- see fixtures/README.md"
        )


class _Log:
    def __init__(self, path: Path):
        self._stream = path.open("x", encoding="utf-8")

    def write(self, message: str) -> None:
        self._stream.write(message.rstrip("\n") + "\n")
        self._stream.flush()

    def close(self) -> None:
        self._stream.close()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AcceptanceError(message)


def _one_line(value: object) -> str:
    return " ".join(str(value).split())


def _prepare_out(out_dir: Path) -> None:
    try:
        out_dir.mkdir(parents=True)
    except FileExistsError:
        if not out_dir.is_dir():
            raise AcceptanceError(f"out path is not a directory: {out_dir}")
        if any(out_dir.iterdir()):
            raise AcceptanceError(f"out directory is not empty: {out_dir}")


def _seed(db_path: Path, fixtures: Path, log: _Log) -> dict[str, int]:
    log.write(f"STEP 1 seed: starting a fresh ledger via fixtures/{SEED_SCRIPT}")
    # cwd is the package root so the seed script can ``import concordance``
    # exactly as this harness does.
    proc = subprocess.run(
        [sys.executable, str(fixtures / SEED_SCRIPT), "--db", str(db_path)],
        cwd=ROOT,
        env=_child_env(),
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if proc.returncode:
        detail = proc.stderr or proc.stdout or f"exit code {proc.returncode}"
        raise AcceptanceError(f"{SEED_SCRIPT} failed: {_one_line(detail)}")
    matches = re.findall(
        r"^SEEDED claims=(\d+) attributions=(\d+)$", proc.stdout, re.MULTILINE
    )
    _require(len(matches) == 1, "seed output did not contain one parseable SEEDED summary")
    _require(db_path.is_file(), "seed completed without creating ledger.db")
    retry = subprocess.run(
        [sys.executable, str(fixtures / SEED_SCRIPT), "--db", str(db_path)],
        cwd=ROOT, env=_child_env(), text=True, capture_output=True,
        timeout=120, check=False,
    )
    _require(retry.returncode == 1, "seeding a non-empty ledger must fail")
    _require(
        retry.stderr.strip() ==
        "seed: refusing to seed a non-empty ledger; use a fresh ledger",
        "seed refusal must be a single diagnostic without a traceback",
    )
    claims, attributions = (int(value) for value in matches[0])
    summary = {"claims": claims, "attributions": attributions}
    log.write(f"STEP 1 seed: SEEDED claims={claims} attributions={attributions}")
    return summary


def _event_payloads(events: list[dict], event_type: str) -> list[dict]:
    return [event["payload"] for event in events if event["event_type"] == event_type]


def _single_actor(events: list[dict], name: str, kind: str) -> int:
    matches = [
        payload["actor_id"]
        for payload in _event_payloads(events, "actor.registered")
        if payload.get("name") == name and payload.get("kind") == kind
    ]
    _require(len(matches) == 1, f"expected one seeded {kind} actor named {name!r}")
    return matches[0]


def _detect_and_score(led: Ledger, seed: dict[str, int], fixtures: Path, log: _Log) -> dict:
    log.write("STEP 2 attribution check: deriving verdicts from the corpus")

    # This process reads the answer key only after detection. The seed script
    # independently validates the fixture against the goldset, but run_checks
    # receives only the seeded ledger and corpus path; no gold-derived value is
    # passed into its detection path.
    detected = run_checks(led, fixtures / CORPUS_DIRNAME)

    gold = json.loads((fixtures / GOLDSET_FILENAME).read_text(encoding="utf-8"))
    planted = gold.get("planted")
    _require(isinstance(planted, list), f"{GOLDSET_FILENAME} has no planted list")
    _require(len(planted) >= 6, f"{GOLDSET_FILENAME} contains fewer than six planted failures")
    _require(
        len(detected) == seed["attributions"],
        "attribution_check did not return one verdict per seeded attribution",
    )

    by_claim: dict[str, list[dict]] = defaultdict(list)
    by_id: dict[int, dict] = {}
    for result in detected:
        by_claim[result["label_guess"]].append(result)
        attribution_id = result["attribution_id"]
        _require(attribution_id not in by_id, f"duplicate attribution result {attribution_id}")
        by_id[attribution_id] = result

    comparisons = []
    planted_ids: set[int] = set()
    for plant in planted:
        claim_text = plant.get("claim_text")
        matches = by_claim.get(claim_text, [])
        _require(
            len(matches) == 1,
            f"planted claim matched {len(matches)} detected attributions: {claim_text!r}",
        )
        result = matches[0]
        planted_ids.add(result["attribution_id"])
        caught = result["detected_verdict"] == plant.get("expected_verdict")
        row = {
            "label": plant.get("label", ""),
            "failure_shape": plant.get("failure_shape", ""),
            "expected_verdict": plant.get("expected_verdict", ""),
            "detected_verdict": result["detected_verdict"],
            "caught": caught,
            "attribution_id": result["attribution_id"],
        }
        comparisons.append(row)
        log.write(
            "STEP 2 result: "
            f"label={row['label']} shape={row['failure_shape']} "
            f"expected={row['expected_verdict']} detected={row['detected_verdict']} "
            f"caught={'yes' if caught else 'no'}"
        )

    caught_count = sum(row["caught"] for row in comparisons)
    _require(
        caught_count == len(planted),
        f"attribution detection caught {caught_count} of {len(planted)} planted failures",
    )

    false_positives = [
        result
        for result in detected
        if result["attribution_id"] not in planted_ids
        and result["detected_verdict"] != "confirmed"
    ]
    _require(
        not false_positives,
        "correct seeded attribution was not confirmed: "
        + ", ".join(
            f"{item['attribution_id']}={item['detected_verdict']}"
            for item in false_positives
        ),
    )
    log.write(
        f"STEP 2 attribution check: planted={len(planted)} caught={caught_count} "
        f"correct_confirmed={len(detected) - len(planted)}"
    )
    return {
        "results": detected,
        "comparisons": comparisons,
        "planted": len(planted),
        "caught": caught_count,
    }


def _curate(led: Ledger, scored: dict, log: _Log) -> dict:
    log.write("STEP 3 curator pass: verifying supports and recording human decisions")
    events = led.events()
    curator_id = _single_actor(events, "curator", "human")
    extractor_id = _single_actor(events, "extractor", "agent")

    passages = {
        payload["passage_id"]: payload
        for payload in _event_payloads(events, "passage.added")
    }
    supports = [
        payload
        for payload in _event_payloads(events, "evidence.proposed")
        if payload.get("relation") == "supports"
    ]
    attributions = {
        payload["attribution_id"]: payload
        for payload in _event_payloads(events, "attribution.proposed")
    }
    _require(supports, "seeded ledger has no supports-edge proposals")

    # Exercise the authority boundary before the curator makes any decision.
    # Both failed attempts must roll back without adding an event.
    authority_probe_claim = supports[0]["claim_id"]
    event_count = len(events)
    try:
        led.decide(
            "claim",
            authority_probe_claim,
            "approve",
            extractor_id,
            rationale="negative acceptance probe",
        )
    except LedgerError:
        pass
    else:
        raise AcceptanceError("extractor was able to approve a claim")
    _require(len(led.events()) == event_count, "failed agent decision changed the ledger")
    try:
        led.set_status(
            authority_probe_claim,
            "unresolved",
            extractor_id,
            rationale="negative acceptance probe",
        )
    except LedgerError:
        pass
    else:
        raise AcceptanceError("extractor was able to set claim status")
    _require(len(led.events()) == event_count, "failed agent status change altered the ledger")

    verified_by_claim: dict[int, list[dict]] = defaultdict(list)
    unverified_edges: list[int] = []
    for edge in supports:
        passage = passages.get(edge["passage_id"])
        _require(passage is not None, f"missing passage {edge['passage_id']}")
        if verify_quote(led, passage["source_id"], passage["quote_text"]):
            verified_by_claim[edge["claim_id"]].append(edge)
        else:
            unverified_edges.append(edge["evidence_id"])

    # An opposite-sense citation is more than a bad attribution: its genuine
    # source passage is adverse evidence for the claim. Have the extractor
    # propose that conflict explicitly so the curator can preserve it in the
    # warranted export. This is driven only by run_checks output, never by the
    # gold-set answer key.
    conflict_edges: list[dict] = []
    for result in scored["results"]:
        if result["detected_verdict"] != "opposite_sense":
            continue
        attribution_id = result["attribution_id"]
        attribution = attributions.get(attribution_id)
        _require(attribution is not None, f"missing attribution {attribution_id}")
        quote = attribution.get("cited_locator") or ""
        source_id = attribution["cited_source_id"]
        _require(
            verify_quote(led, source_id, quote),
            f"opposite_sense attribution {attribution_id} has no verifiable quote",
        )
        passage_id = led.add_passage(
            source_id,
            quote,
            extractor_id,
            locator={
                "method": "attribution_check",
                "attribution_id": attribution_id,
                "detected_verdict": "opposite_sense",
            },
        )
        evidence_id = led.propose_evidence(
            attribution["claim_id"],
            passage_id,
            "contradicts",
            extractor_id,
            rationale=(
                "attribution_check found the cited passage has the opposite "
                "sense from the claim"
            ),
        )
        conflict_edges.append(
            {
                "claim_id": attribution["claim_id"],
                "evidence_id": evidence_id,
                "passage_id": passage_id,
                "attribution_id": attribution_id,
                "quote_text": quote,
            }
        )

    _require(conflict_edges, "attribution check produced no exportable conflict")

    for claim_id in sorted(verified_by_claim):
        claim = led.get_claim(claim_id)
        _require(claim["lifecycle"] == "proposed", f"claim {claim_id} was pre-decided")
        led.decide(
            "claim",
            claim_id,
            "approve",
            curator_id,
            rationale="Curator verified a supports-edge quote against its source.",
        )
        for edge in sorted(verified_by_claim[claim_id], key=lambda item: item["evidence_id"]):
            led.decide(
                "evidence",
                edge["evidence_id"],
                "approve",
                curator_id,
                rationale="Curator verified the supports-edge quote against its source.",
            )

    for conflict in conflict_edges:
        claim_id = conflict["claim_id"]
        claim = led.get_claim(claim_id)
        if claim["lifecycle"] == "proposed":
            led.decide(
                "claim",
                claim_id,
                "approve",
                curator_id,
                rationale=(
                    "Curator approved this as a contested claim so the verified "
                    "adverse passage remains visible."
                ),
            )
        else:
            _require(
                claim["lifecycle"] == "approved",
                f"conflict claim {claim_id} cannot be curated from {claim['lifecycle']}",
            )
        led.decide(
            "evidence",
            conflict["evidence_id"],
            "approve",
            curator_id,
            rationale=(
                "Curator verified the opposite-sense quote and approved it as "
                "contradicting evidence."
            ),
        )

    detected_failure_claim_ids: set[int] = set()
    for result in scored["results"]:
        if result["detected_verdict"] == "confirmed":
            continue
        attribution_id = result["attribution_id"]
        payload = attributions.get(attribution_id)
        _require(payload is not None, f"missing attribution proposal {attribution_id}")
        detected_failure_claim_ids.add(payload["claim_id"])

    for result in scored["results"]:
        attribution_id = result["attribution_id"]
        _require(attribution_id in attributions, f"missing attribution {attribution_id}")
        verdict = result["detected_verdict"]
        verb = "approve" if verdict == "confirmed" else "reject"
        led.decide(
            "attribution",
            attribution_id,
            verb,
            curator_id,
            rationale=f"attribution_check detected verdict '{verdict}'.",
        )

    approved_support_claims = set(verified_by_claim)
    conflict_claim_ids = {edge["claim_id"] for edge in conflict_edges}
    approved_claims = approved_support_claims | conflict_claim_ids
    for claim_id in sorted(approved_claims):
        claim = led.get_claim(claim_id)
        _require(claim["lifecycle"] == "approved", f"claim {claim_id} was not approved")
        if claim_id in detected_failure_claim_ids:
            status = "contested" if claim_id in conflict_claim_ids else "unresolved"
        elif claim["kind"] == "event":
            status = "documented"
        else:
            status = "inferred"
        led.set_status(
            claim_id,
            status,
            curator_id,
            rationale="Curator assigned status after evidence review.",
        )

    wrongly_documented = [
        claim_id
        for claim_id in detected_failure_claim_ids
        if led.get_claim(claim_id)["status"] == "documented"
    ]
    _require(
        not wrongly_documented,
        "caught-failure claims entered documented status: "
        + ", ".join(map(str, wrongly_documented)),
    )
    exported_conflicts = [
        (claim, edge)
        for claim in led.warranted_claims()
        for edge in claim["evidence"]
        if edge["relation"] == "contradicts"
    ]
    _require(
        len(exported_conflicts) == len(conflict_edges),
        "approved conflicts are missing from warranted reads",
    )
    _require(
        all(claim["status"] == "contested" for claim, _edge in exported_conflicts),
        "approved conflict did not leave its claim contested",
    )
    final_events = led.events()
    decision_events = [
        event for event in final_events if event["event_type"].startswith("decision.")
    ]
    status_events = [
        event for event in final_events if event["event_type"] == "claim.status_set"
    ]
    _require(decision_events, "curator pass recorded no decision events")
    _require(status_events, "curator pass recorded no status events")
    _require(
        all(event["actor_id"] == curator_id for event in decision_events + status_events),
        "a non-curator actor recorded a decision or status assignment",
    )
    _require(led.verify_chain(), "event chain failed after curator decisions")
    log.write(
        f"STEP 3 curator pass: actor={curator_id} extractor={extractor_id} "
        "agent_authority_guard=yes "
        f"claims_approved={len(approved_claims)} "
        f"supports_approved={sum(map(len, verified_by_claim.values()))} "
        f"conflicts_approved={len(conflict_edges)} "
        f"supports_unverified={len(unverified_edges)} "
        f"attributions_decided={len(scored['results'])} "
        f"decisions={len(decision_events)} status_sets={len(status_events)}"
    )
    return {
        "curator_id": curator_id,
        "extractor_id": extractor_id,
        "decision_count": len(decision_events),
        "status_count": len(status_events),
        "conflict_claim_ids": conflict_claim_ids,
        "conflict_edges": conflict_edges,
    }


def _export(led: Ledger, out_dir: Path, log: _Log) -> dict:
    log.write("STEP 4 export: writing Markdown and HTML evidence packs")
    warranted = led.warranted_claims()
    conflicts = [
        (claim, edge)
        for claim in warranted
        for edge in claim["evidence"]
        if edge["relation"] == "contradicts"
    ]
    _require(conflicts, "warranted snapshot contains no conflict to export")
    markdown_path = export_pack(led, out_dir, "md")
    first_markdown = markdown_path.read_bytes()
    html_path = export_pack(led, out_dir, "html")
    html_bytes = html_path.read_bytes()
    _require(first_markdown, "Markdown evidence pack is empty")
    _require(html_bytes, "HTML evidence pack is empty")
    markdown_text = first_markdown.decode("utf-8")
    html_text = html_bytes.decode("utf-8")
    expected_md_claims = Counter(
        f"- [{claim['status']}] {claim['text']}" for claim in warranted
    )
    actual_md_claims = Counter(
        line for line in markdown_text.splitlines() if line.startswith("- [")
    )
    _require(
        actual_md_claims == expected_md_claims,
        "Markdown evidence pack claim rows differ from warranted reads",
    )
    expected_md_evidence = Counter(
        f'  > [{edge["relation"].upper()}] "{edge["quote_text"]}" — '
        f'{edge["source_title"]} ({edge["source_locator"]})'
        for claim in warranted
        for edge in claim["evidence"]
    )
    actual_md_evidence = Counter(
        line for line in markdown_text.splitlines() if line.startswith("  > [")
    )
    _require(
        actual_md_evidence == expected_md_evidence,
        "Markdown evidence rows differ from warranted reads",
    )
    expected_html_claims = Counter(
        '<p><span class="status">'
        f"[{html.escape(claim['status'])}]</span> {html.escape(claim['text'])}</p>"
        for claim in warranted
    )
    actual_html_claims = Counter(
        line
        for line in html_text.splitlines()
        if line.startswith('<p><span class="status">')
    )
    _require(
        actual_html_claims == expected_html_claims,
        "HTML evidence pack claim rows differ from warranted reads",
    )
    expected_html_evidence = Counter(
        '<blockquote><span class="rel">'
        f"[{html.escape(edge['relation'].upper())}]</span> "
        f"&ldquo;{html.escape(edge['quote_text'])}&rdquo; — "
        f"{html.escape(edge['source_title'])} "
        f"({html.escape(edge['source_locator'])})</blockquote>"
        for claim in warranted
        for edge in claim["evidence"]
    )
    actual_html_evidence = Counter(
        line
        for line in html_text.splitlines()
        if line.startswith('<blockquote><span class="rel">')
    )
    _require(
        actual_html_evidence == expected_html_evidence,
        "HTML evidence rows differ from warranted reads",
    )
    _require(
        markdown_text.count("[CONTRADICTS]") == len(conflicts),
        "Markdown evidence pack did not render every conflict exactly once",
    )
    _require(
        html_text.count("[CONTRADICTS]") == len(conflicts),
        "HTML evidence pack did not render every conflict exactly once",
    )
    for claim, edge in conflicts:
        quote = edge["quote_text"]
        _require(
            claim["text"] in markdown_text
            and f'[CONTRADICTS] "{quote}"' in markdown_text,
            f"Markdown evidence pack suppressed conflict on claim {claim['id']}",
        )
        _require(
            html.escape(claim["text"]) in html_text
            and (
                f'[CONTRADICTS]</span> &ldquo;{html.escape(quote)}&rdquo;'
                in html_text
            ),
            f"HTML evidence pack suppressed conflict on claim {claim['id']}",
        )
    export_pack(led, out_dir, "md")
    second_markdown = markdown_path.read_bytes()
    _require(first_markdown == second_markdown, "Markdown re-export was not byte-identical")
    log.write(
        f"STEP 4 export: md_bytes={len(second_markdown)} "
        f"html_bytes={len(html_bytes)} conflicts={len(conflicts)} "
        "md_reexport_identical=yes"
    )
    return {
        "claims": len(warranted),
        "conflicts": len(conflicts),
        "md_bytes": len(second_markdown),
        "html_bytes": len(html_bytes),
    }


def _jsonrpc_responses(stdout: str) -> dict[int, dict]:
    responses: dict[int, dict] = {}
    for line_number, line in enumerate(stdout.splitlines(), 1):
        if not line.strip():
            continue
        try:
            response = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AcceptanceError(f"MCP stdout line {line_number} is not JSON") from exc
        request_id = response.get("id")
        _require(isinstance(request_id, int), f"MCP response has invalid id: {request_id!r}")
        _require(request_id not in responses, f"duplicate MCP response id {request_id}")
        responses[request_id] = response
    return responses


def _mcp_result(responses: dict[int, dict], request_id: int) -> object:
    response = responses.get(request_id)
    _require(response is not None, f"MCP response {request_id} is missing")
    _require("error" not in response, f"MCP response {request_id} failed: {response.get('error')}")
    return response.get("result")


def _mcp_tool_payload(responses: dict[int, dict], request_id: int) -> object:
    result = _mcp_result(responses, request_id)
    _require(isinstance(result, dict), f"MCP tool response {request_id} has no result object")
    _require(not result.get("isError"), f"MCP tool response {request_id} set isError")
    content = result.get("content")
    _require(isinstance(content, list) and content, f"MCP tool response {request_id} has no content")
    text = content[0].get("text") if isinstance(content[0], dict) else None
    _require(isinstance(text, str), f"MCP tool response {request_id} has no text payload")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise AcceptanceError(f"MCP tool response {request_id} text is not JSON") from exc


def _candidate_query(led: Ledger) -> str:
    """A search term drawn from the ledger's own claim text.

    ``search_unverified_candidates`` matches case-insensitive substrings of
    claim text, so the smoke test needs a term that is guaranteed to hit. It is
    derived from the seeded corpus rather than hard-coded, which keeps this
    harness independent of any particular fixture's vocabulary.
    """
    claim_ids = sorted(
        payload["claim_id"]
        for payload in _event_payloads(led.events(), "claim.proposed")
    )
    _require(claim_ids, "seeded ledger has no claims to search for")
    for claim_id in claim_ids:
        words = [
            word.strip(string.punctuation)
            for word in led.get_claim(claim_id)["text"].split()
        ]
        for word in sorted(words, key=len, reverse=True):
            if len(word) >= 5 and word.isalpha():
                return word.casefold()
    raise AcceptanceError("no claim in the seeded ledger yields a searchable term")


def _mcp_smoke(
    led: Ledger, db_path: Path, out_dir: Path, extractor_id: int, log: _Log
) -> dict:
    log.write("STEP 5 MCP smoke: initializing server and exercising all tools")
    # F7-06 companion regression: reject human and unregistered identities
    # before handling a request. Requires the F7-06 startup validation fix.
    events = led.events()
    human_id = _single_actor(events, "curator", "human")
    unknown_id = 1 + max(
        actor["actor_id"] for actor in _event_payloads(events, "actor.registered")
    )
    probe = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "propose_claim", "arguments": {
            "text": "Identity boundary acceptance probe.", "kind": "event",
        }},
    }) + "\n"
    for label, actor_id in (("human", human_id), ("unknown", unknown_id)):
        proc = subprocess.run(
            [sys.executable, "-m", "concordance.mcp_server", "--db",
             str(db_path), "--agent-actor", str(actor_id)],
            cwd=ROOT, env=_child_env(), input=probe, text=True,
            capture_output=True, timeout=30, check=False,
        )
        _require(proc.returncode != 0, f"MCP accepted {label} actor at startup")
        _require(not proc.stdout, f"MCP handled a request for {label} actor")
        _require(led.events() == events,
                 f"MCP rejected {label} actor after changing the ledger")
        log.write(f"STEP 5 MCP identity: {label} rejected before proposal=yes")
    proposal_text = "Acceptance smoke proposal: agent output is not human-approved."
    candidate_query = _candidate_query(led)
    claim_ids_before = {
        payload["claim_id"]
        for payload in _event_payloads(led.events(), "claim.proposed")
    }
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "concordance-acceptance", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "get_approved_claims", "arguments": {}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "search_unverified_candidates",
                "arguments": {"query": candidate_query},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "propose_claim",
                "arguments": {
                    "text": proposal_text,
                    "kind": "event",
                    "rationale": "MCP acceptance smoke proposal",
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "get_approved_claims", "arguments": {}},
        },
    ]
    stdin = "".join(json.dumps(request, ensure_ascii=False) + "\n" for request in requests)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "concordance.mcp_server",
            "--db",
            str(db_path),
            "--agent-actor",
            str(extractor_id),
        ],
        cwd=ROOT,
        env=_child_env(),
        input=stdin,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if proc.returncode:
        detail = proc.stderr or proc.stdout or f"exit code {proc.returncode}"
        raise AcceptanceError(f"MCP server failed: {_one_line(detail)}")
    _require(not proc.stderr.strip(), f"MCP server wrote stderr: {_one_line(proc.stderr)}")

    responses = _jsonrpc_responses(proc.stdout)
    initialize = _mcp_result(responses, 1)
    _require(isinstance(initialize, dict), "MCP initialize result is not an object")
    _require(initialize.get("serverInfo", {}).get("name") == "concordance", "wrong MCP server")

    tools_result = _mcp_result(responses, 2)
    _require(isinstance(tools_result, dict), "MCP tools/list result is not an object")
    tools = tools_result.get("tools")
    _require(isinstance(tools, list), "MCP tools/list did not return tools")
    tool_names = [tool.get("name") for tool in tools if isinstance(tool, dict)]
    expected_tools = [
        "get_approved_claims",
        "search_unverified_candidates",
        "propose_claim",
    ]
    _require(tool_names == expected_tools, f"unexpected MCP tool list: {tool_names}")

    before = _mcp_tool_payload(responses, 3)
    candidates = _mcp_tool_payload(responses, 4)
    proposed = _mcp_tool_payload(responses, 5)
    after = _mcp_tool_payload(responses, 6)
    _require(isinstance(before, list) and isinstance(after, list), "approved claims are not lists")
    _require(
        isinstance(candidates, list) and candidates,
        "unverified candidate search returned no results",
    )
    _require(
        all(
            isinstance(candidate, dict)
            and candidate.get("warrant") == "none"
            and candidate.get("status") == "unreviewed"
            for candidate in candidates
        ),
        "candidate search omitted its unverified markers",
    )
    _require(isinstance(proposed, dict), "propose_claim result is not an object")
    proposal_id = proposed.get("proposed_claim_id")
    _require(isinstance(proposal_id, int), "propose_claim returned no integer id")

    claim_ids_after = {
        payload["claim_id"]
        for payload in _event_payloads(led.events(), "claim.proposed")
    }
    _require(
        claim_ids_after - claim_ids_before == {proposal_id}
        and len(claim_ids_after) == len(claim_ids_before) + 1,
        "MCP propose_claim did not persist exactly one fresh claim",
    )
    proposal = led.get_claim(proposal_id)
    _require(
        proposal["text"] == proposal_text
        and proposal["kind"] == "event"
        and proposal["status"] == "unresolved"
        and proposal["lifecycle"] == "proposed"
        and proposal["created_by"] == extractor_id,
        "MCP proposal was not persisted as the extractor's pending event claim",
    )
    _require(
        any(
            item["target_type"] == "claim" and item["target_id"] == proposal_id
            for item in led.pending_items()
        ),
        "fresh MCP proposal is absent from the review queue",
    )

    curated_warranted = led.warranted_claims()
    approved_only = (
        before == after
        and after == curated_warranted
        and all(item.get("id") != proposal_id for item in after)
        and all(item.get("text") != proposal_text for item in after)
    )
    _require(approved_only, "fresh MCP proposal leaked into get_approved_claims")
    smoke = {
        "approved_only": approved_only,
        "tool_names": tool_names,
        "warranted_count": len(after),
    }
    (out_dir / "mcp-smoke.json").write_text(
        json.dumps(smoke, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    log.write(
        f"STEP 5 MCP smoke: approved_only=yes tools={','.join(tool_names)} "
        f"query={candidate_query!r} candidates={len(candidates)} "
        f"warranted_count={len(after)} "
        f"proposal_id={proposal_id} proposal_persisted=yes"
    )
    return smoke


def _ledger_stats(led: Ledger) -> dict:
    events = led.events()
    claim_ids = [
        payload["claim_id"] for payload in _event_payloads(events, "claim.proposed")
    ]
    claims = [led.get_claim(claim_id) for claim_id in claim_ids]
    by_kind = Counter(claim["kind"] for claim in claims)
    by_status = Counter(claim["status"] for claim in claims)
    by_relation = Counter(
        edge["relation"]
        for claim in led.warranted_claims()
        for edge in claim["evidence"]
    )
    return {
        "claims": len(claims),
        "documented": by_status["documented"],
        "warranted": len(led.warranted_claims()),
        "sources": len(_event_payloads(events, "source.added")),
        "passages": len(_event_payloads(events, "passage.added")),
        "by_kind": dict(sorted(by_kind.items())),
        "by_status": dict(sorted(by_status.items())),
        "by_relation": dict(sorted(by_relation.items())),
    }


def _report_stats_row(label: str, stats: dict) -> str:
    return (
        f"| {label} | {stats['by_kind'].get('event', 0)} | "
        f"{stats['by_kind'].get('interpretation', 0)} | "
        f"{stats['by_status'].get('documented', 0)} | "
        f"{stats['by_status'].get('inferred', 0)} | "
        f"{stats['by_status'].get('contested', 0)} | "
        f"{stats['by_status'].get('unresolved', 0)} | "
        f"{stats['sources']} | {stats['passages']} | {stats['claims']} |"
    )


def _verify_report(
    summary: str,
    scored: dict,
    curated: dict,
    seeded_stats: dict,
    curated_stats: dict,
    exported: dict,
    smoke: dict,
    final_stats: dict,
    fixtures: Path,
) -> bool:
    """Cross-check the measured run against the fixture's expected report.

    The report is the fixture's own claim about what a passing run produces, so
    it ships with the fixture rather than with this harness. When the fixture
    supplies no ``expected.md`` the run still proves itself end to end -- every
    other step asserts against the live ledger -- and this cross-check is
    reported as skipped rather than silently passed. Returns True if it ran.
    """
    report_path = fixtures / REPORT_FILENAME
    if not report_path.is_file():
        return False
    report = report_path.read_text(encoding="utf-8")
    required = [
        f"Result: `{summary}`",
        _report_stats_row("Fresh seed", seeded_stats),
        _report_stats_row("Curator and export", curated_stats),
        _report_stats_row("Final, after MCP proposal", final_stats),
        (
            f"all {curated['decision_count']} decisions and all "
            f"{curated['status_count']} status assignments came from actor "
            f"{curated['curator_id']}"
        ),
        (
            f"{exported['md_bytes']:,} bytes for Markdown and "
            f"{exported['html_bytes']:,} bytes for HTML"
        ),
        f"| Warranted claim count | {smoke['warranted_count']} |",
        (
            f"- {curated_stats['by_relation'].get('supports', 0)} approved "
            f"`supports` quotes and "
            f"{curated_stats['by_relation'].get('contradicts', 0)} approved "
            "`contradicts` quote"
        ),
        "`wrong_locator`",
    ]
    for comparison in scored["comparisons"]:
        required.append(
            f"| `{comparison['label']}` | `{comparison['failure_shape']}` | "
            f"`{comparison['expected_verdict']}` | "
            f"`{comparison['detected_verdict']}` | "
            f"{'Yes' if comparison['caught'] else 'No'} |"
        )
    missing = [snippet for snippet in required if snippet not in report]
    _require(
        not missing,
        f"fixtures/{REPORT_FILENAME} does not match measured results: "
        + " | ".join(_one_line(snippet) for snippet in missing),
    )
    return True


def _load_paper_module(name: str):
    """A module of the paper stage, which ships under the bundled fixtures."""
    path = DEFAULT_FIXTURES / "papers" / f"{name}.py"
    _require(path.is_file(), f"the paper fixture is missing: fixtures/papers/{name}.py")
    spec = importlib.util.spec_from_file_location(f"concordance_acceptance_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _papers(log: _Log, **only) -> str:
    log.write("STEP 7 paper: whole-paper cases through the paper commands, offline")
    counts = _load_paper_module("stage").run(log, **only)
    for name, why in counts["failures"]:
        print(f"CASE FAIL [{name}] {_one_line(why)[:400]}")
    for name, why in counts["waiting"]:
        print(f"CASE WAITING [{name}] {why}")
    _require(not counts["failures"],
             f"{len(counts['failures'])} paper or checker cases came out wrong (listed above)")
    return (f"paper_clean={counts['clean']} paper_faults={counts['faults']} "
            f"paper_harmless={counts['harmless']} checker_cases={counts['checker']}"
            + (f" waiting={len(counts['waiting'])}" if counts["waiting"] else ""))


def _run(out_dir: Path, fixtures: Path, log: _Log, **only) -> str:
    db_path = out_dir / "ledger.db"
    seed = _seed(db_path, fixtures, log)
    led = Ledger.open(db_path)
    try:
        _require(led.verify_chain(), "seeded event chain is invalid")
        seeded_stats = _ledger_stats(led)
        scored = _detect_and_score(led, seed, fixtures, log)
        curated = _curate(led, scored, log)
        exported = _export(led, out_dir, log)
        curated_stats = _ledger_stats(led)
        smoke = _mcp_smoke(led, db_path, out_dir, curated["extractor_id"], log)

        log.write("STEP 6 chain: verifying the complete event ledger")
        _require(led.verify_chain(), "final event chain verification returned false")
        stats = _ledger_stats(led)
        _require(
            smoke["warranted_count"] == stats["warranted"],
            "MCP warranted count differs from the final ledger",
        )
        _require(
            exported["claims"] == stats["warranted"],
            "exported claim count differs from the final warranted count",
        )
        _require(
            exported["conflicts"] == stats["by_relation"].get("contradicts", 0),
            "exported conflict count differs from final warranted evidence",
        )
        log.write(
            "STEP 6 chain: ok=yes "
            f"sources={stats['sources']} passages={stats['passages']} "
            f"by_kind={json.dumps(stats['by_kind'], sort_keys=True)} "
            f"by_status={json.dumps(stats['by_status'], sort_keys=True)} "
            f"by_relation={json.dumps(stats['by_relation'], sort_keys=True)}"
        )
        summary = (
            f"ACCEPTANCE PASS planted={scored['planted']} caught={scored['caught']} "
            f"claims={stats['claims']} documented={stats['documented']} "
            f"warranted={stats['warranted']}"
        )
        checked = _verify_report(
            summary,
            scored,
            curated,
            seeded_stats,
            curated_stats,
            exported,
            smoke,
            stats,
            fixtures,
        )
        if checked:
            log.write(
                f"STEP 6 report: fixtures/{REPORT_FILENAME} matches measured results"
            )
        else:
            log.write(
                f"STEP 6 report: skipped, fixture supplies no {REPORT_FILENAME}"
            )
        return f"{summary} {_papers(log, **only)}"
    finally:
        led.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 run.py acceptance",
        description="Run the Concordance end-to-end acceptance proof.",
    )
    parser.add_argument("--out", type=Path,
                        help="new or empty output directory (default: fresh acceptance-proof-* directory in the current directory)")
    parser.add_argument("--fixtures", type=Path, default=None,
                        help="fixture directory (default: fixtures/ beside this script)")
    parser.add_argument("--mutants", nargs="?", const="all", choices=("all", "gate", "matcher", "references", "ledger"),
                        help="weaken a copy of the skill in many ways, or one group of ways, "
                             "and require the proof to fail each")
    # What --mutants passes to a weakened copy, to skip work its weakening cannot touch.
    parser.add_argument("--parts", choices=("all", "paper", "ledger"), default="all", help=argparse.SUPPRESS)
    parser.add_argument("--first-fail", metavar="CASES", default=None, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.mutants:
        return _load_paper_module("mutants").main(args.mutants)
    fixtures = (args.fixtures if args.fixtures is not None else DEFAULT_FIXTURES).resolve()
    log: _Log | None = None
    try:
        _check_fixtures(fixtures)
        out_dir = (args.out.resolve() if args.out is not None else
                   Path(tempfile.mkdtemp(prefix="acceptance-proof-", dir=Path.cwd())))
        _prepare_out(out_dir)
        log = _Log(out_dir / "acceptance.log")
        only = {"parts": args.parts, "first_fail": args.first_fail}
        # A part run is not the proof, so it never prints the proof's full summary line.
        summary = f"ACCEPTANCE PASS part=paper {_papers(log, **only)}" if args.parts == "paper" \
            else _run(out_dir, fixtures, log, **only)
        log.write(summary)
    except Exception as exc:
        reason = _one_line(exc) or exc.__class__.__name__
        failure = f"ACCEPTANCE FAIL: {reason}"
        if log is not None:
            try:
                log.write(failure)
            except OSError:
                pass
        print(failure)
        return 1
    finally:
        if log is not None:
            log.close()
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
