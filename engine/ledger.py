"""Local reference ledger. Release and artifact are committed together."""
import hashlib
import json
import sqlite3
from pathlib import Path

from .sources import parse_source

META_FIELDS = ("tender", "revision", "dated", "modified")

SCHEMA = """
CREATE TABLE IF NOT EXISTS artifacts (
    digest TEXT PRIMARY KEY, artifact_type TEXT NOT NULL, payload BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS releases (
    cursor INTEGER PRIMARY KEY,
    origin TEXT NOT NULL,
    publisher_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL,
    tender TEXT NOT NULL,
    revision INTEGER NOT NULL,
    digest TEXT NOT NULL REFERENCES artifacts(digest),
    artifact_type TEXT NOT NULL,
    locator TEXT NOT NULL,
    facts TEXT NOT NULL,
    changes TEXT NOT NULL,
    UNIQUE(origin, publisher_id, source_event_id),
    UNIQUE(origin, publisher_id, revision)
);
"""


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db


def ingest(db, payload, artifact_type=None):
    obs = parse_source(payload, artifact_type=artifact_type)
    digest = hashlib.sha256(payload).hexdigest()
    key = (obs["origin"], obs["publisher_id"], obs["source_event_id"])
    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT digest, cursor FROM releases WHERE origin=? AND publisher_id=? AND source_event_id=?",
            key,
        ).fetchone()
        if existing:
            if existing["digest"] != digest:
                raise ValueError("Conflicting bytes for the same source revision")
            return existing["cursor"]
        previous = db.execute(
            "SELECT revision, source_event_id, facts FROM releases WHERE origin=? AND publisher_id=? ORDER BY revision DESC LIMIT 1",
            key[:2],
        ).fetchone()
        before = json.loads(previous["facts"]) if previous else {}
        if "revision" in obs["facts"]:
            revision = obs["facts"]["revision"]
            if revision != before.get("revision", 0) + 1:
                raise ValueError("Missing preceding release; replay in source order")
        else:
            if previous and obs["source_event_id"] <= previous["source_event_id"]:
                raise ValueError("Missing preceding release; replay in source order")
            revision = before.get("revision", 0) + 1
        facts = {**before, **obs["facts"], "revision": revision}
        changes = {k: {"from": before.get(k), "to": v} for k, v in obs["facts"].items()
                   if k not in META_FIELDS and before.get(k) != v}
        db.execute("INSERT OR IGNORE INTO artifacts VALUES (?,?,?)", (digest, obs["artifact_type"], payload))
        result = db.execute(
            "INSERT INTO releases(origin,publisher_id,source_event_id,tender,revision,digest,artifact_type,locator,facts,changes) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (*key, obs["publisher_id"], revision, digest, obs["artifact_type"], obs["locator"], json.dumps(facts), json.dumps(changes)),
        )
        return result.lastrowid


def feed(db, after=0, limit=100):
    if after < 0 or not 1 <= limit <= 500:
        raise ValueError("Expected a nonnegative cursor and limit 1..500")
    rows = db.execute("SELECT * FROM releases WHERE cursor>? ORDER BY cursor LIMIT ?", (after, limit))
    events = [{"cursor": r["cursor"], "facts": json.loads(r["facts"]), "changes": json.loads(r["changes"]),
               "evidence": {"sha256": r["digest"], "locator": r["locator"], "source": r["origin"],
                            "origin": r["origin"], "publisher_id": r["publisher_id"],
                            "source_event_id": r["source_event_id"], "artifact_type": r["artifact_type"]}}
              for r in rows]
    return {"schema_version": 1, "events": events, "next_cursor": events[-1]["cursor"] if events else after}
