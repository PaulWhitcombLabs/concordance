"""Raw newline-delimited JSON-RPC server for Concordance MCP tools."""
from __future__ import annotations

import json
import sqlite3
import sys

from concordance.ledger import Ledger, LedgerError


PROTOCOL_VERSION = "2025-06-18"
MAX_LINE = 1_000_000

TOOLS = [
    {
        "name": "get_approved_claims",
        "description": (
            "Return warranted claims. Results are human-approved evidence, "
            "including approved evidence edges that qualify or contradict them."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"status": {"type": "string"}},
        },
    },
    {
        "name": "search_unverified_candidates",
        "description": (
            "Search all claim text for candidate matches. Results are UNVERIFIED "
            "and similarity is not proof."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "propose_claim",
        "description": (
            "Propose a claim for later human review; this does not approve it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "kind": {"type": "string"},
                "rationale": {"type": "string"},
            },
            "required": ["text", "kind"],
        },
    },
]


def _result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id, code, message):
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _tool_result(payload, *, is_error=False):
    result = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(payload, ensure_ascii=False),
            }
        ]
    }
    if is_error:
        result["isError"] = True
    return result


def _invalid_params(request_id, message="Invalid params"):
    return _error(request_id, -32602, message)


def _has_only(arguments, allowed):
    return not (set(arguments) - set(allowed))


def _candidate_claims(led, query):
    claim_ids = []
    seen = set()
    for event in led.events():
        if event.get("event_type") != "claim.proposed":
            continue
        claim_id = event.get("payload", {}).get("claim_id")
        if isinstance(claim_id, int) and claim_id not in seen:
            seen.add(claim_id)
            claim_ids.append(claim_id)

    needle = query.casefold()
    candidates = []
    for claim_id in sorted(claim_ids):
        claim = led.get_claim(claim_id)
        if needle not in claim["text"].casefold():
            continue
        candidates.append(
            {
                "id": claim["id"],
                "text": claim["text"],
                "kind": claim["kind"],
                "warrant": "none",
                "status": "unreviewed",
            }
        )
    return candidates


def _call_tool(led, agent_actor_id, name, arguments):
    if name == "get_approved_claims":
        if not _has_only(arguments, {"status"}):
            raise ValueError("get_approved_claims accepts only 'status'")
        if "status" in arguments and not isinstance(arguments["status"], str):
            raise ValueError("status must be a string")
        return led.warranted_claims(status=arguments.get("status"))

    if name == "search_unverified_candidates":
        if not _has_only(arguments, {"query"}):
            raise ValueError("search_unverified_candidates accepts only 'query'")
        if "query" not in arguments or not isinstance(arguments["query"], str):
            raise ValueError("query is required and must be a string")
        return _candidate_claims(led, arguments["query"])

    if name == "propose_claim":
        if not _has_only(arguments, {"text", "kind", "rationale"}):
            raise ValueError("propose_claim accepts only 'text', 'kind', and 'rationale'")
        if "text" not in arguments or not isinstance(arguments["text"], str):
            raise ValueError("text is required and must be a string")
        if "kind" not in arguments or not isinstance(arguments["kind"], str):
            raise ValueError("kind is required and must be a string")
        if "rationale" in arguments and not isinstance(arguments["rationale"], str):
            raise ValueError("rationale must be a string")
        claim_id = led.propose_claim(
            arguments["text"],
            arguments["kind"],
            agent_actor_id,
            rationale=arguments.get("rationale", ""),
        )
        return {"proposed_claim_id": claim_id}

    raise ValueError(f"unknown tool: {name}")


def handle_message(led, agent_actor_id, msg_dict) -> dict | None:
    """Handle one decoded JSON-RPC message; notifications yield no response."""
    if not isinstance(msg_dict, dict) or msg_dict.get("jsonrpc") != "2.0":
        request_id = msg_dict.get("id") if isinstance(msg_dict, dict) else None
        return _error(request_id, -32600, "Invalid Request")

    is_notification = "id" not in msg_dict
    method = msg_dict.get("method")
    if not isinstance(method, str):
        return None if is_notification else _error(
            msg_dict.get("id"), -32600, "Invalid Request"
        )

    if is_notification:
        return None

    request_id = msg_dict.get("id")
    params = msg_dict.get("params", {})

    if method == "initialize":
        if not isinstance(params, dict):
            return _invalid_params(request_id)
        return _result(
            request_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "concordance", "version": "0.1"},
            },
        )

    if method == "tools/list":
        if not isinstance(params, dict):
            return _invalid_params(request_id)
        return _result(request_id, {"tools": TOOLS})

    if method == "tools/call":
        if not isinstance(params, dict):
            return _invalid_params(request_id)
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _invalid_params(request_id)
        if set(params) - {"name", "arguments"}:
            return _invalid_params(request_id)
        try:
            payload = _call_tool(led, agent_actor_id, name, arguments)
        except ValueError as exc:
            return _invalid_params(request_id, str(exc))
        except LedgerError as exc:
            return _result(request_id, _tool_result(str(exc), is_error=True))
        except sqlite3.OperationalError as exc:
            message = ("the ledger is busy; try again"
                       if "locked" in str(exc) or "busy" in str(exc) else str(exc))
            return _result(request_id, _tool_result(message, is_error=True))
        return _result(request_id, _tool_result(payload))

    return _error(request_id, -32601, "Method not found")


def _parse_args(argv):
    db_path = None
    agent_actor_id = None
    index = 0
    while index < len(argv):
        option = argv[index]
        if option not in {"--db", "--agent-actor"} or index + 1 >= len(argv):
            raise ValueError(
                "usage: python3 run.py mcp "
                "--db PATH --agent-actor ID"
            )
        value = argv[index + 1]
        if option == "--db":
            db_path = value
        else:
            try:
                agent_actor_id = int(value)
            except ValueError as exc:
                raise ValueError("--agent-actor must be an integer ID") from exc
        index += 2
    if db_path is None or agent_actor_id is None:
        raise ValueError(
            "usage: python3 run.py mcp "
            "--db PATH --agent-actor ID"
        )
    return db_path, agent_actor_id


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv in (["--help"], ["-h"]):
        print("usage: python3 run.py mcp --db PATH --agent-actor ID")
        return 0
    try:
        db_path, agent_actor_id = _parse_args(
            sys.argv[1:] if argv is None else argv
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    try:
        led = Ledger.open(db_path, create=False)
    except LedgerError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    # Everything this server writes is attributed to --agent-actor. A human
    # actor here would put agent proposals under a person's name, and that
    # person can then approve them: the ledger could not tell the two apart.
    row = led._db.execute(
        "SELECT kind FROM actor WHERE id = ?", (agent_actor_id,)).fetchone()
    if row is None or row["kind"] == "human":
        led.close()
        reason = "is not a registered actor" if row is None else "is a human actor"
        print(f"--agent-actor {agent_actor_id} {reason}; "
              "register an agent actor and pass its id", file=sys.stderr)
        return 2

    try:
        for line in _lines(getattr(sys.stdin, "buffer", sys.stdin)):
            _reply(_respond(led, agent_actor_id, line))
    finally:
        led.close()
    return 0


def _lines(stream):
    """Request lines; None stands for one too large to read."""
    while line := stream.readline(MAX_LINE + 1):
        newline = b"\n" if isinstance(line, bytes) else "\n"
        if len(line) <= MAX_LINE or line.endswith(newline):
            yield line
            continue
        while (rest := stream.readline(65536)) and not rest.endswith(newline):
            pass
        yield None


def _respond(led, agent_actor_id, line):
    """One reply per line. No single request may end the server."""
    if line is None:
        return _error(None, -32600, "request is too large")
    try:
        message = json.loads(line.decode("utf-8") if isinstance(line, bytes) else line)
    except (TypeError, ValueError, RecursionError):
        return _error(None, -32700, "Parse error")
    try:
        return handle_message(led, agent_actor_id, message)
    except Exception as exc:
        return _error(message.get("id") if isinstance(message, dict) else None,
                      -32603, f"internal error ({type(exc).__name__})")


def _reply(response) -> None:
    if response is None:
        return
    try:
        text = json.dumps(response, ensure_ascii=False)
        text.encode(sys.stdout.encoding or "utf-8")
    except RecursionError:
        text = json.dumps(_error(None, -32600, "Invalid Request"))
    except UnicodeError:
        text = json.dumps(response)
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    raise SystemExit(main())
