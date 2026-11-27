"""Local reference ledger. Release and artifact are committed together."""
import hashlib
import json
import sqlite3
from pathlib import Path

from .sources import parse_boq

SCHEMA = """
CREATE TABLE IF NOT EXISTS artifacts (
    digest TEXT PRIMARY KEY, payload BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS releases (
    cursor INTEGER PRIMARY KEY, tender TEXT NOT NULL, revision INTEGER NOT NULL,
    digest TEXT NOT NULL REFERENCES artifacts(digest), facts TEXT NOT NULL,
    changes TEXT NOT NULL, UNIQUE(tender, revision)
);
"""


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db


def ingest(db, payload):
    facts = parse_boq(payload)
    digest = hashlib.sha256(payload).hexdigest()
    key = (facts["tender"], facts["revision"])
    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT digest,cursor FROM releases WHERE tender=? AND revision=?", key).fetchone()
        if existing:
            if existing["digest"] != digest:
                raise ValueError("Conflicting bytes for the same source revision")
            return existing["cursor"]
        previous = db.execute("SELECT facts FROM releases WHERE tender=? ORDER BY revision DESC LIMIT 1", key[:1]).fetchone()
        before = json.loads(previous["facts"]) if previous else {}
        if key[1] != before.get("revision", 0) + 1:
            raise ValueError("Missing preceding release; replay in source order")
        changes = {k: {"from": before.get(k), "to": v} for k, v in facts.items()
                   if k not in ("tender", "revision") and before.get(k) != v}
        db.execute("INSERT OR IGNORE INTO artifacts VALUES (?,?)", (digest, payload))
        result = db.execute("INSERT INTO releases(tender,revision,digest,facts,changes) VALUES (?,?,?,?,?)",
                            (*key, digest, json.dumps(facts), json.dumps(changes)))
        return result.lastrowid


def feed(db, after=0, limit=100):
    if after < 0 or not 1 <= limit <= 500:
        raise ValueError("Expected a nonnegative cursor and limit 1..500")
    rows = db.execute("SELECT * FROM releases WHERE cursor>? ORDER BY cursor LIMIT ?", (after, limit))
    events = [{"cursor": r["cursor"], "facts": json.loads(r["facts"]), "changes": json.loads(r["changes"]),
               "evidence": {"sha256": r["digest"], "locator": "CSV record 1", "source": "synthetic-boq"}}
              for r in rows]
    return {"schema_version": 1, "events": events, "next_cursor": events[-1]["cursor"] if events else after}
