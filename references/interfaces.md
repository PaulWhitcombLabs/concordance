# HTTP API and MCP server

The HTTP API (`scripts/concordance/api.py`) exposes warranted reads and
proposal intake, with deliberately no approval surface. It binds `127.0.0.1`
only and runs until interrupted:

```
python3 run.py api --db ./workspace.sqlite3 --port 8000
```

The ledger must exist; `--create` makes a new one.

The server has no authentication. Any local process or user that can reach the
port can read every claim's text and add proposals under an agent's id. Run it
only for a single user on a trusted machine, and never expose it through a
proxy, tunnel or port forward.

Endpoints:

- `GET /v1/warranted` → `{"claims": [...]}`, the same list `warranted_claims`
  returns.
- `GET /v1/candidates?q=...` → `{"candidates": [...], "disclaimer": "similarity
  is not evidence"}`. It matches `q` case-insensitively against the text of
  **every** claim in the ledger, approved or not, and stamps each hit
  `"warrant": "none"`, `"status": "unreviewed"`. Those two markers are
  constants, not a lookup of the claim's real state, which is why the
  disclaimer is there. Never read a candidate as evidence.
- `POST /v1/proposals` with a JSON body of `actor_id` plus an `items` list,
  each item a `claim`, `evidence`, or `attribution` proposal → `{"proposed":
  [{"type": ..., "id": ...}]}`. A human `actor_id` is refused. Anything else is 400; `PUT`, `DELETE`, `PATCH`
  and every other path are 404.

Every request must carry a local `Host` header (`127.0.0.1`, `localhost` or
`[::1]`, any port), or it gets 403; a `POST` must send `Content-Type:
application/json`, or it gets 415. The Host allowlist blocks DNS rebinding:
`Host` names the request destination, not the initiating page, so direct
requests to local names still pass that check. The 415 check blocks simple
cross-origin POST forgery; `application/json` requires a browser preflight,
which fails because the handler has no `do_OPTIONS` implementation. These
checks are not authentication or a blanket guarantee against browser attacks.

Items commit one by one: a 400 can follow partial success, so check
`pending_items()` before retrying.

The MCP server (`scripts/concordance/mcp_server.py`) is newline-delimited
JSON-RPC over stdio and gives agents propose-side access only:

```
python3 run.py mcp --db ./workspace.sqlite3 --agent-actor 2
```

It reads one JSON-RPC request per line of stdin and writes one response per
line of stdout, so it is driven by a client rather than typed at. It serves
`initialize`, `tools/list`, and `tools/call` for exactly three tools:
`get_approved_claims` (warranted reads, including adverse edges; optional
`status` argument), `search_unverified_candidates` (required `query`; same
all-claims substring search and same constant unverified markers as
`/v1/candidates`), and `propose_claim` (required `text` and `kind`, optional
`rationale`; lands in the human review queue, never approved). `--agent-actor`
must parse as an integer or the process exits 2; give it the id of a registered
agent actor so proposals are attributed correctly. An id that is not registered,
or that belongs to a human actor, also exits 2 before the server starts.
