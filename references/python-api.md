## Python API surface

Import from the modules listed below.

- `concordance.ledger`: `Ledger` and `LedgerError`. All ids are ints; all
  errors raise `LedgerError`. `Ledger.open(path)` is a classmethod returning a
  `Ledger` (`Ledger.open(path, create=False)` refuses a missing file); the
  instance carries `.path` and these methods:
  - `close()`
  - `register_actor(kind, name)`
  - `add_source(kind, title, actor_id, *, locator='', content_sha256='', meta=None)`
  - `add_passage(source_id, quote_text, actor_id, *, locator=None)`
  - `propose_claim(text, kind, actor_id, *, rationale='')`
  - `propose_evidence(claim_id, passage_id, relation, actor_id, *, rationale='')`
  - `propose_attribution(claim_id, cited_source_id, verdict, actor_id, *, cited_locator='', cited_author='', resolved_source_id=None, resolved_passage_id=None, rationale='')`
  - `revise_claim(claim_id, new_text, actor_id, *, rationale='')`
  - `decide(target_type, target_id, verb, actor_id, *, rationale='', despite_failed_check=False)`: human only
  - `set_status(claim_id, status, actor_id, *, rationale='')`: human only
  - `get_claim(claim_id)`, `suggested_status(claim_id)`
  - `warranted_claims(*, status=None)`, `pending_items()`, `events()`
  - `verify_chain()`
  - `check_attribution(attribution_id)`, `fuller_check(attribution)`,
    `passage_check(source_id, quote_text)`, `saved_sources()`,
    `saved_source(source_id)`
- `concordance` (the package itself) re-exports `Ledger` and `LedgerError`, and
  carries `__version__` (`"0.1.0"`).
- `concordance.ingest`: `ingest_file(led, path, actor_id, *, kind=None,
  title=None)`, `attach_passage(led, source_id, quote, actor_id)`,
  `find_quote(led, source_id, quote)`, `verify_quote(led, source_id, quote)`,
  `normalize(text)`.
- `concordance.source_text`: `load_source(path)`, `find_quote(source, quote)`,
  `find_marked_quote(source, quote)`, `closest(source, quote)`, `fold(text)`.
- `concordance.references`: `parse_references(text)`,
  `check_reference(ref, fetch=None)`, `check_references(refs)`.
- `concordance.attribution_check`: `run_checks(led, corpus_dir)`,
  `check_stored(led, attribution_row)`,
  `normalize_ws(text)`, `section_containing(raw_text, quote)`,
  `document_headings(raw_text)`, `LOCATOR_SEPARATOR`, `main(argv=None)`.
- `concordance.review`: `build_parser()`, `main(argv=None, *, stdout=None,
  stderr=None)` (importable as well as CLI).
- `concordance.export`: `build_pack(led)`, `render_markdown(pack)`,
  `render_html(pack)`, `export_pack(led, out_dir, fmt)`.
- `concordance.api`: `make_server(db_path, port)`, `main(argv=None)`.
- `concordance.mcp_server`: `handle_message(led, agent_actor_id, msg_dict)`,
  `main(argv=None)`.
