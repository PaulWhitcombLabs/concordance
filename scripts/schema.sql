-- Concordance core ledger — full DDL (Wave A).
--
-- Design: `event` is the append-only, hash-chained source of truth. Every other
-- table is a *projection* maintained by concordance.ledger as events are
-- appended. CHECK constraints and triggers below are the DB-level backstop for
-- the invariants the Python API also enforces, so a raw SQL client cannot slip
-- past them.
--
-- This script is idempotent (IF NOT EXISTS everywhere) and is executed by
-- Ledger.open() on every open.

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- actors ----

CREATE TABLE IF NOT EXISTS actor (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT    NOT NULL CHECK (kind IN ('human', 'agent', 'system')),
    name        TEXT    NOT NULL,
    created_ts  TEXT    NOT NULL
);

-- Invariant 2 helper: the set of actors permitted to decide.
CREATE VIEW IF NOT EXISTS human_actor AS
    SELECT id, name FROM actor WHERE kind = 'human';

-- ------------------------------------------------------ event log (truth) ---

CREATE TABLE IF NOT EXISTS event (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT    NOT NULL,
    actor_id      INTEGER NOT NULL REFERENCES actor(id),
    event_type    TEXT    NOT NULL,
    payload_json  TEXT    NOT NULL,
    prev_hash     TEXT    NOT NULL,
    hash          TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS event_by_type ON event(event_type);

-- Append-only: events may never be removed. (UPDATE is deliberately *not*
-- blocked -- out-of-band tampering is meant to be detectable by verify_chain(),
-- not prevented at the storage layer.)
CREATE TRIGGER IF NOT EXISTS event_no_delete
BEFORE DELETE ON event
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'event log is append-only: DELETE is forbidden');
END;

-- --------------------------------------------------- sources & passages -----

CREATE TABLE IF NOT EXISTS source (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT    NOT NULL CHECK (kind IN ('pdf', 'webpage', 'note', 'brief')),
    title           TEXT    NOT NULL,
    locator         TEXT    NOT NULL DEFAULT '',
    content_sha256  TEXT    NOT NULL DEFAULT '',
    meta_json       TEXT,
    created_by      INTEGER NOT NULL REFERENCES actor(id),
    created_ts      TEXT    NOT NULL,
    event_id        INTEGER REFERENCES event(id)
);

CREATE TABLE IF NOT EXISTS passage (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id     INTEGER NOT NULL REFERENCES source(id),
    quote_text    TEXT    NOT NULL,
    locator_json  TEXT,
    created_by    INTEGER NOT NULL REFERENCES actor(id),
    created_ts    TEXT    NOT NULL,
    event_id      INTEGER REFERENCES event(id)
);

CREATE INDEX IF NOT EXISTS passage_by_source ON passage(source_id);

-- ---------------------------------------------------------------- claims ----

CREATE TABLE IF NOT EXISTS claim (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    text        TEXT    NOT NULL,
    kind        TEXT    NOT NULL CHECK (kind IN ('event', 'interpretation')),
    status      TEXT    NOT NULL DEFAULT 'unresolved'
                CHECK (status IN ('documented', 'inferred', 'contested',
                                  'withdrawn', 'unresolved')),
    lifecycle   TEXT    NOT NULL DEFAULT 'proposed'
                CHECK (lifecycle IN ('proposed', 'approved', 'rejected', 'withdrawn')),
    created_by  INTEGER NOT NULL REFERENCES actor(id),
    created_ts  TEXT    NOT NULL,
    event_id    INTEGER REFERENCES event(id)
);

-- Invariant 5: kind is immutable after creation.
CREATE TRIGGER IF NOT EXISTS claim_kind_immutable
BEFORE UPDATE OF kind ON claim
FOR EACH ROW WHEN NEW.kind IS NOT OLD.kind
BEGIN
    SELECT RAISE(ABORT, 'claim.kind is immutable after creation');
END;

-- Invariant 3: 'documented' is legal only for kind='event' claims ...
CREATE TRIGGER IF NOT EXISTS claim_documented_kind_insert
BEFORE INSERT ON claim
FOR EACH ROW WHEN NEW.status = 'documented' AND NEW.kind <> 'event'
BEGIN
    SELECT RAISE(ABORT, 'status=documented requires kind=event');
END;

CREATE TRIGGER IF NOT EXISTS claim_documented_kind_update
BEFORE UPDATE OF status ON claim
FOR EACH ROW WHEN NEW.status = 'documented' AND NEW.kind <> 'event'
BEGIN
    SELECT RAISE(ABORT, 'status=documented requires kind=event');
END;

-- ... AND requires >= 1 approved 'supports' evidence edge.
CREATE TRIGGER IF NOT EXISTS claim_documented_supports_insert
BEFORE INSERT ON claim
FOR EACH ROW WHEN NEW.status = 'documented'
BEGIN
    SELECT RAISE(ABORT, 'status=documented requires an approved supports edge');
END;

CREATE TRIGGER IF NOT EXISTS claim_documented_supports_update
BEFORE UPDATE OF status ON claim
FOR EACH ROW WHEN NEW.status = 'documented' AND NOT EXISTS (
    SELECT 1 FROM evidence
     WHERE evidence.claim_id  = NEW.id
       AND evidence.relation  = 'supports'
       AND evidence.lifecycle = 'approved')
BEGIN
    SELECT RAISE(ABORT, 'status=documented requires an approved supports edge');
END;

-- -------------------------------------------------------------- evidence ----

CREATE TABLE IF NOT EXISTS evidence (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id    INTEGER NOT NULL REFERENCES claim(id),
    passage_id  INTEGER NOT NULL REFERENCES passage(id),
    relation    TEXT    NOT NULL
                CHECK (relation IN ('supports', 'contradicts', 'qualifies', 'misattributed')),
    lifecycle   TEXT    NOT NULL DEFAULT 'proposed'
                CHECK (lifecycle IN ('proposed', 'approved', 'rejected', 'withdrawn')),
    rationale   TEXT    NOT NULL DEFAULT '',
    created_by  INTEGER NOT NULL REFERENCES actor(id),
    created_ts  TEXT    NOT NULL,
    event_id    INTEGER REFERENCES event(id)
);

CREATE INDEX IF NOT EXISTS evidence_by_claim ON evidence(claim_id, lifecycle);

-- ----------------------------------------------------------- attribution ----

CREATE TABLE IF NOT EXISTS attribution (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id             INTEGER NOT NULL REFERENCES claim(id),
    cited_source_id      INTEGER NOT NULL REFERENCES source(id),
    verdict              TEXT    NOT NULL
                         CHECK (verdict IN ('confirmed', 'quote_not_found', 'wrong_source',
                                            'wrong_author', 'wrong_locator', 'opposite_sense',
                                            'unverifiable_source')),
    cited_locator        TEXT    NOT NULL DEFAULT '',
    cited_author         TEXT    NOT NULL DEFAULT '',
    resolved_source_id   INTEGER REFERENCES source(id),
    resolved_passage_id  INTEGER REFERENCES passage(id),
    lifecycle            TEXT    NOT NULL DEFAULT 'proposed'
                         CHECK (lifecycle IN ('proposed', 'approved', 'rejected', 'withdrawn')),
    rationale            TEXT    NOT NULL DEFAULT '',
    created_by           INTEGER NOT NULL REFERENCES actor(id),
    created_ts           TEXT    NOT NULL,
    event_id             INTEGER REFERENCES event(id)
);

CREATE INDEX IF NOT EXISTS attribution_by_claim ON attribution(claim_id, lifecycle);

-- ------------------------------------------------------------- revisions ----

-- Invariant 6: every claim's text history, oldest first. The row created with
-- the claim carries is_original=1 and lifecycle='approved'; later revisions
-- stay 'proposed' until a human approves them.
CREATE TABLE IF NOT EXISTS revision (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id     INTEGER NOT NULL REFERENCES claim(id),
    new_text     TEXT    NOT NULL,
    is_original  INTEGER NOT NULL DEFAULT 0 CHECK (is_original IN (0, 1)),
    lifecycle    TEXT    NOT NULL DEFAULT 'proposed'
                 CHECK (lifecycle IN ('proposed', 'approved', 'rejected', 'withdrawn')),
    rationale    TEXT    NOT NULL DEFAULT '',
    created_by   INTEGER NOT NULL REFERENCES actor(id),
    created_ts   TEXT    NOT NULL,
    event_id     INTEGER REFERENCES event(id)
);

CREATE INDEX IF NOT EXISTS revision_by_claim ON revision(claim_id, id);

-- ------------------------------------------------------------- decisions ----

-- Invariant 2 backstop. `ts` and `rationale` carry defaults so that the minimal
-- raw INSERT named in the contract reaches the trigger rather than failing on a
-- NOT NULL column.
CREATE TABLE IF NOT EXISTS decision (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    target_type  TEXT    NOT NULL
                 CHECK (target_type IN ('claim', 'evidence', 'attribution', 'revision')),
    target_id    INTEGER NOT NULL,
    verb         TEXT    NOT NULL CHECK (verb IN ('approve', 'reject', 'withdraw')),
    actor_id     INTEGER NOT NULL REFERENCES actor(id),
    rationale    TEXT    NOT NULL DEFAULT '',
    event_id     INTEGER REFERENCES event(id)
);

CREATE INDEX IF NOT EXISTS decision_by_target ON decision(target_type, target_id);

-- Humans decide; agents propose. `IS NOT 'human'` (rather than <>) also traps a
-- NULL from an actor_id that matches no row.
CREATE TRIGGER IF NOT EXISTS decision_human_only_insert
BEFORE INSERT ON decision
FOR EACH ROW
WHEN (SELECT kind FROM actor WHERE id = NEW.actor_id) IS NOT 'human'
BEGIN
    SELECT RAISE(ABORT, 'decision.actor_id must reference a human actor');
END;

CREATE TRIGGER IF NOT EXISTS decision_human_only_update
BEFORE UPDATE OF actor_id ON decision
FOR EACH ROW
WHEN (SELECT kind FROM actor WHERE id = NEW.actor_id) IS NOT 'human'
BEGIN
    SELECT RAISE(ABORT, 'decision.actor_id must reference a human actor');
END;

-- Decisions are historical fact: never rewritten, never removed.
CREATE TRIGGER IF NOT EXISTS decision_no_delete
BEFORE DELETE ON decision
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'decision log is append-only: DELETE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS decision_verb_immutable
BEFORE UPDATE OF verb, target_type, target_id ON decision
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'decision rows are immutable');
END;
