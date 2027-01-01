"""Read/propose HTTP API for Concordance.

Stdlib-only JSON surface over a single :class:`~concordance.ledger.Ledger`
handle. Exposes warranted reads, an unstamped candidate search, and proposal
intake. There is deliberately NO approval surface: humans decide elsewhere.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import threading
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from .ledger import Ledger, LedgerError

CANDIDATES_DISCLAIMER = "similarity is not evidence"
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
MAX_BODY = 1_000_000
# An oversized body is read and thrown away up to this size, so that the client
# is still listening when the refusal arrives.
_MAX_DRAIN = 32_000_000


def _check_values(item) -> None:
    """Reject what the database cannot hold, before any item is written."""
    for key, value in item.items():
        if isinstance(value, str):
            value.encode("utf-8")
        elif isinstance(value, int):
            if abs(value) >= 2 ** 63:
                raise ValueError(f"{key} is too large")
        elif value is not None:
            raise ValueError(f"{key} must be text or a whole number")
    for key in ("rationale", "cited_locator", "cited_author"):
        if key in item and not isinstance(item[key], str):
            raise ValueError(f"{key} must be text")


class _ServerClosed(Exception):
    """A keep-alive client sent another request after shutdown."""


def _failure(exc) -> tuple[int, str]:
    if isinstance(exc, _ServerClosed):
        return 503, "the server is shutting down"
    text = str(exc).lower()
    if isinstance(exc, sqlite3.OperationalError) and ("locked" in text or "busy" in text):
        return 503, "the ledger is busy; try again"
    return 500, f"internal error ({type(exc).__name__})"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30  # a client that stops sending cannot hold a thread for ever

    def log_message(self, *args):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self):
        self._send(404, {"error": "not found"})

    def _local_host(self):
        """Reject non-local destination names to block DNS rebinding.

        Host names the request destination, not the page that initiated it.
        A rebinding request retains the attacker's destination name even
        when it resolves to 127.0.0.1. Direct requests to local names pass.
        """
        host = (self.headers.get("Host") or "").strip().lower()
        name = host if host.endswith("]") else host.rsplit(":", 1)[0]
        if name in _LOCAL_HOSTS:
            return True
        self.close_connection = True
        self._send(403, {"error": "Host must be 127.0.0.1, localhost or [::1]"})
        return False

    def do_GET(self):
        if not self._local_host():
            return
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/v1/warranted":
                with self.server.ledger() as led:
                    claims = led.warranted_claims()
                self._send(200, {"claims": claims})
            elif parsed.path == "/v1/candidates":
                q = parse_qs(parsed.query).get("q", [""])[0]
                with self.server.ledger() as led:
                    rows = led._db.execute(
                        "SELECT id, text FROM claim"
                        " WHERE lower(text) LIKE '%' || lower(?) || '%'"
                        " ORDER BY id", (q,)).fetchall()
                candidates = [
                    {"claim_id": r["id"], "text": r["text"],
                     "warrant": "none", "status": "unreviewed"}
                    for r in rows
                ]
                self._send(200, {"candidates": candidates,
                                 "disclaimer": CANDIDATES_DISCLAIMER})
            else:
                self._not_found()
        except LedgerError as exc:
            self._send(400, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # one bad request must not lose its reply
            self._refuse(*_failure(exc))

    def _refuse(self, code, message, proposed=()):
        self.close_connection = True
        body = {"error": message}
        if proposed:
            body["proposed"] = list(proposed)
        try:
            self._send(code, body)
        except OSError:
            pass

    def _read_body(self):
        """The request body, or None after a refusal has been sent."""
        if self.headers.get("Transfer-Encoding"):
            self._refuse(400, "send the body with Content-Length")
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            self._refuse(400, "Content-Length must be a whole number")
            return None
        try:
            if length > MAX_BODY:
                left = min(length, _MAX_DRAIN)
                while left and (chunk := self.rfile.read(min(left, 65536))):
                    left -= len(chunk)
                self._refuse(413, f"request is larger than {MAX_BODY} bytes")
                return None
            return self.rfile.read(length)
        except TimeoutError:
            self._refuse(400, "the request body did not arrive")
            return None

    def do_POST(self):
        if not self._local_host():
            return
        parsed = urlparse(self.path)
        if parsed.path != "/v1/proposals":
            self._not_found()
            return
        # Reject simple cross-origin POST forgery, such as text/plain JSON.
        # application/json requires a browser preflight; this handler has no
        # do_OPTIONS implementation, so that preflight fails.
        if self.headers.get_content_type() != "application/json":
            self.close_connection = True
            self._send(415, {"error": "Content-Type must be application/json"})
            return
        raw = self._read_body()
        if raw is None:
            return
        proposed = []
        try:
            body = json.loads(raw or b"{}")
            actor_id = body["actor_id"]
            items = body["items"]
            # Check the shape up front: items commit one by one, so a bad
            # entry found midway would leave the earlier ones already written.
            if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
                raise ValueError("items must be a list of objects")
            if type(actor_id) is not int or abs(actor_id) >= 2 ** 63:
                raise ValueError("actor_id must be a whole number")
            for item in items:
                _check_values(item)
            with self.server.ledger() as led:
                if led.actor_kind(actor_id) == "human":
                    raise LedgerError(
                        f"actor_id {actor_id} is a human actor; proposals here must "
                        "come from an agent or system actor")
                for item in items:
                    itype = item.get("type")
                    if itype == "claim":
                        new_id = led.propose_claim(
                            item["text"], item["kind"], actor_id,
                            rationale=item.get("rationale", ""))
                    elif itype == "evidence":
                        new_id = led.propose_evidence(
                            item["claim_id"], item["passage_id"],
                            item["relation"], actor_id,
                            rationale=item.get("rationale", ""))
                    elif itype == "attribution":
                        new_id = led.propose_attribution(
                            item["claim_id"], item["cited_source_id"],
                            item["verdict"], actor_id,
                            cited_locator=item.get("cited_locator", ""),
                            cited_author=item.get("cited_author", ""),
                            resolved_source_id=item.get("resolved_source_id"),
                            resolved_passage_id=item.get("resolved_passage_id"),
                            rationale=item.get("rationale", ""))
                    else:
                        raise LedgerError(f"unknown proposal type: {itype!r}")
                    proposed.append({"type": itype, "id": new_id})
            self._send(200, {"proposed": proposed})
        except LedgerError as exc:
            self._refuse(400, str(exc), proposed)
        except (KeyError, TypeError, ValueError, RecursionError) as exc:
            self._refuse(400, f"malformed proposal body: {exc}", proposed)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            code, message = _failure(exc)
            self._refuse(code, message, proposed)

    def do_PUT(self):
        self._not_found()

    def do_DELETE(self):
        self._not_found()

    def do_PATCH(self):
        self._not_found()


class _LedgerServer(ThreadingHTTPServer):
    def __init__(self, port, ledger):
        self._lock = threading.Lock()
        # TCPServer may call server_close itself on a bind failure.
        self._ledger = None
        super().__init__(("127.0.0.1", port), _Handler)
        self._ledger = ledger

    @contextmanager
    def ledger(self):
        with self._lock:
            if self._ledger is None:
                raise _ServerClosed
            yield self._ledger

    def server_close(self):
        try:
            super().server_close()
        finally:
            # Wait for a database operation, never for an idle HTTP client.
            with self._lock:
                if self._ledger is not None:
                    self._ledger.close()
                    self._ledger = None


def make_server(db_path, port, *, create=False) -> ThreadingHTTPServer:
    with ExitStack() as setup:
        with Ledger.open(db_path, create=create) as original:
            con = sqlite3.connect(str(original.path), check_same_thread=False)
            setup.callback(con.close)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            ledger = Ledger(con, original.path)
        server = _LedgerServer(port, ledger)
        setup.pop_all()  # The bound server now owns the connection.
        return server


def main(argv=None):
    parser = argparse.ArgumentParser(prog="concordance.api")
    parser.add_argument("--db", required=True, help="path to ledger SQLite file")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--create", action="store_true",
                        help="make a new ledger if the file does not exist")
    args = parser.parse_args(argv)
    try:
        server = make_server(args.db, args.port, create=args.create)
    except LedgerError as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
