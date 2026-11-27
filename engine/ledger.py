"""Local reference ledger. Release, artifact, rights grants, snapshots, webhooks, and source comparisons."""
from datetime import datetime
import hashlib
import hmac
import json
import sqlite3
from pathlib import Path

from .portals import DEFAULT_PORTALS, get_portal
from .sources import parse_source

META_FIELDS = ("tender", "revision", "dated", "modified", "published_at", "observed_at")

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_grants (
    origin TEXT PRIMARY KEY,
    family TEXT NOT NULL,
    capture INTEGER NOT NULL,
    parse INTEGER NOT NULL,
    inference INTEGER NOT NULL,
    api_display INTEGER NOT NULL,
    raw_export INTEGER NOT NULL,
    license TEXT NOT NULL
);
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


def _ensure_grant(db, origin):
    row = db.execute("SELECT * FROM source_grants WHERE origin=?", (origin,)).fetchone()
    if row:
        return dict(row)
    portal = get_portal(origin)
    rights = portal["rights"]
    db.execute(
        "INSERT OR IGNORE INTO source_grants(origin,family,capture,parse,inference,api_display,raw_export,license) VALUES (?,?,?,?,?,?,?,?)",
        (
            origin,
            portal["family"],
            int(rights["capture"]),
            int(rights["parse"]),
            int(rights["inference"]),
            int(rights["api_display"]),
            int(rights["raw_export"]),
            rights["license"],
        ),
    )
    return dict(db.execute("SELECT * FROM source_grants WHERE origin=?", (origin,)).fetchone())


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    with db:
        for origin in DEFAULT_PORTALS:
            _ensure_grant(db, origin)
    return db


def set_source_grant(db, origin, **updates):
    with db:
        current = _ensure_grant(db, origin)
        for field in ("capture", "parse", "inference", "api_display", "raw_export"):
            if field in updates:
                current[field] = int(bool(updates[field]))
        if "license" in updates:
            current["license"] = str(updates["license"])
        db.execute(
            "UPDATE source_grants SET capture=?, parse=?, inference=?, api_display=?, raw_export=?, license=? WHERE origin=?",
            (
                current["capture"],
                current["parse"],
                current["inference"],
                current["api_display"],
                current["raw_export"],
                current["license"],
                origin,
            ),
        )
    return current


def revoke_source(db, origin):
    """Withdraw downstream API display and raw export rights for an origin."""
    return set_source_grant(db, origin, api_display=False, raw_export=False)


def diff_lines(before_lines, after_lines):
    """Compute line-level BOQ diffs including added, removed, modified, moved, and duplicate line IDs."""
    counts = {}
    for line in after_lines:
        lid = line["line_id"]
        counts[lid] = counts.get(lid, 0) + 1
    duplicates = sorted(lid for lid, c in counts.items() if c > 1)

    before_map = {}
    for line in before_lines or []:
        before_map.setdefault(line["line_id"], line)
    after_map = {}
    for line in after_lines:
        after_map.setdefault(line["line_id"], line)

    added = [lid for lid in after_map if lid not in before_map]
    removed = [lid for lid in before_map if lid not in after_map]
    modified = {}
    moved = {}
    spec_keys = ("item", "quantity", "unit", "poles", "amps")
    for lid, cur in after_map.items():
        if lid not in before_map:
            continue
        prev = before_map[lid]
        field_diffs = {
            k: {"from": prev.get(k), "to": cur.get(k)}
            for k in spec_keys
            if k in prev or k in cur
            if prev.get(k) != cur.get(k)
        }
        if field_diffs:
            modified[lid] = field_diffs
        if prev.get("cell") and cur.get("cell") and prev.get("cell") != cur.get("cell"):
            moved[lid] = {"from": prev["cell"], "to": cur["cell"]}

    result = {}
    if added:
        result["added"] = added
    if removed:
        result["removed"] = removed
    if modified:
        result["modified"] = modified
    if moved:
        result["moved"] = moved
    if duplicates:
        result["duplicate_line_ids"] = duplicates
    return result


def ingest(db, payload, artifact_type=None):
    obs = parse_source(payload, artifact_type=artifact_type)
    digest = hashlib.sha256(payload).hexdigest()
    key = (obs["origin"], obs["publisher_id"], obs["source_event_id"])
    with db:
        db.execute("BEGIN IMMEDIATE")
        grant = _ensure_grant(db, obs["origin"])
        if not grant["capture"] or not grant["parse"]:
            raise PermissionError(f"Source {obs['origin']} lacks capture/parse grant")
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
        changes = {}
        for k, v in obs["facts"].items():
            if k in META_FIELDS or k == "lines":
                continue
            if before.get(k) != v:
                changes[k] = {"from": before.get(k), "to": v}
        if "lines" in obs["facts"]:
            line_diff = diff_lines(before.get("lines", []), obs["facts"]["lines"])
            if line_diff:
                changes["lines"] = line_diff
        db.execute("INSERT OR IGNORE INTO artifacts VALUES (?,?,?)", (digest, obs["artifact_type"], payload))
        result = db.execute(
            "INSERT INTO releases(origin,publisher_id,source_event_id,tender,revision,digest,artifact_type,locator,facts,changes) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (*key, obs["publisher_id"], revision, digest, obs["artifact_type"], obs["locator"], json.dumps(facts), json.dumps(changes)),
        )
        return result.lastrowid


def _row_to_event(r):
    return {
        "cursor": r["cursor"],
        "facts": json.loads(r["facts"]),
        "changes": json.loads(r["changes"]),
        "evidence": {
            "sha256": r["digest"],
            "locator": r["locator"],
            "source": r["origin"],
            "origin": r["origin"],
            "publisher_id": r["publisher_id"],
            "source_event_id": r["source_event_id"],
            "artifact_type": r["artifact_type"],
        },
    }


def feed(db, after=0, limit=100, include_unentitled=False):
    if after < 0 or not 1 <= limit <= 500:
        raise ValueError("Expected a nonnegative cursor and limit 1..500")
    if include_unentitled:
        rows = db.execute(
            "SELECT * FROM releases WHERE cursor>? ORDER BY cursor LIMIT ?",
            (after, limit),
        ).fetchall()
    else:
        rows = db.execute(
            """
            SELECT r.* FROM releases r
            JOIN source_grants g ON g.origin = r.origin
            WHERE r.cursor > ? AND g.api_display = 1
            ORDER BY r.cursor LIMIT ?
            """,
            (after, limit),
        ).fetchall()
    events = [_row_to_event(r) for r in rows]
    return {"schema_version": 1, "events": events, "next_cursor": events[-1]["cursor"] if events else after}


def snapshot(db):
    """Return latest entitled release per (origin, publisher_id) process and a consistent high-water cursor."""
    max_row = db.execute("SELECT COALESCE(MAX(cursor), 0) AS hwm FROM releases").fetchone()
    high_water = max_row["hwm"] if max_row else 0
    rows = db.execute(
        """
        SELECT r.* FROM releases r
        JOIN source_grants g ON g.origin = r.origin
        WHERE g.api_display = 1
          AND r.cursor = (
              SELECT MAX(r2.cursor) FROM releases r2
              WHERE r2.origin = r.origin AND r2.publisher_id = r.publisher_id AND r2.cursor <= ?
          )
        ORDER BY r.cursor
        """,
        (high_water,),
    ).fetchall()
    return {
        "schema_version": 1,
        "high_water_cursor": high_water,
        "records": [_row_to_event(r) for r in rows],
    }


def get_tender(db, publisher_id, version=None):
    """Return the latest entitled release for a publisher_id, or a specific historical revision."""
    if version is not None:
        row = db.execute(
            """
            SELECT r.* FROM releases r
            JOIN source_grants g ON g.origin = r.origin
            WHERE r.publisher_id = ? AND r.revision = ? AND g.api_display = 1
            ORDER BY r.cursor DESC LIMIT 1
            """,
            (publisher_id, int(version)),
        ).fetchone()
    else:
        row = db.execute(
            """
            SELECT r.* FROM releases r
            JOIN source_grants g ON g.origin = r.origin
            WHERE r.publisher_id = ? AND g.api_display = 1
            ORDER BY r.cursor DESC LIMIT 1
            """,
            (publisher_id,),
        ).fetchone()
    if not row:
        raise KeyError(f"No entitled release found for {publisher_id}")
    return _row_to_event(row)


def sign_webhook(payload_bytes, secret):
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook(payload_bytes, signature, secret):
    expected = sign_webhook(payload_bytes, secret)
    return hmac.compare_digest(expected, signature)


def build_webhook(event, secret):
    ev = event["evidence"]
    facts = event["facts"]
    changes = event["changes"]
    if facts.get("status") == "cancelled":
        change_type = "tender.cancelled"
    elif facts["revision"] == 1:
        change_type = "tender.issued"
    else:
        change_type = "tender.amended"
    body = {
        "event_id": f"{ev['origin']}:{ev['publisher_id']}:{facts['revision']}:{ev['sha256'][:12]}",
        "cursor": event["cursor"],
        "origin": ev["origin"],
        "process_id": ev["publisher_id"],
        "release_version": facts["revision"],
        "change_type": change_type,
        "changed_fields": sorted(changes.keys()),
    }
    raw = json.dumps(body, sort_keys=True).encode("utf-8")
    return {"payload": raw, "signature": sign_webhook(raw, secret), "body": body}


class WebhookConsumer:
    """Reference independent partner consumer supporting snapshot bootstrap, webhook dedupe, and cursor recovery."""

    def __init__(self, secret):
        self.secret = secret
        self.cursor = 0
        self.seen_events = set()
        self.opportunities = {}

    def load_snapshot(self, snap):
        self.cursor = snap["high_water_cursor"]
        for event in snap["records"]:
            key = (event["evidence"]["origin"], event["evidence"]["publisher_id"])
            self.opportunities[key] = {
                "revision": event["facts"]["revision"],
                "facts": event["facts"],
                "cursor": event["cursor"],
            }

    def receive_webhook(self, payload_bytes, signature, db):
        if not verify_webhook(payload_bytes, signature, self.secret):
            raise ValueError("Invalid webhook signature")
        msg = json.loads(payload_bytes.decode("utf-8"))
        if msg["event_id"] in self.seen_events:
            return "duplicate"
        self.seen_events.add(msg["event_id"])
        key = (msg["origin"], msg["process_id"])
        current = self.opportunities.get(key)
        if current and msg["release_version"] <= current["revision"]:
            return "stale"
        release = get_tender(db, msg["process_id"], version=msg["release_version"])
        self.opportunities[key] = {
            "revision": release["facts"]["revision"],
            "facts": release["facts"],
            "cursor": release["cursor"],
        }
        if release["cursor"] > self.cursor:
            self.cursor = release["cursor"]
        return "applied"

    def reconcile(self, db):
        page = feed(db, after=self.cursor)
        for event in page["events"]:
            key = (event["evidence"]["origin"], event["evidence"]["publisher_id"])
            current = self.opportunities.get(key)
            if not current or event["facts"]["revision"] > current["revision"]:
                self.opportunities[key] = {
                    "revision": event["facts"]["revision"],
                    "facts": event["facts"],
                    "cursor": event["cursor"],
                }
        self.cursor = page["next_cursor"]


def compare_sources(db, direct_origin, paid_origin, manifest=None):
    """Compare direct official vs. paid aggregator observations over a matched cohort."""
    rows = db.execute(
        "SELECT * FROM releases WHERE origin IN (?, ?) ORDER BY cursor",
        (direct_origin, paid_origin),
    ).fetchall()
    by_origin = {direct_origin: {}, paid_origin: {}}
    critical_counts = {direct_origin: 0, paid_origin: 0}
    lags = {direct_origin: [], paid_origin: []}
    critical_fields = {"deadline", "status", "lines", "amps", "quantity"}

    for r in rows:
        origin = r["origin"]
        pub_id = r["publisher_id"]
        facts = json.loads(r["facts"])
        changes = json.loads(r["changes"])
        by_origin[origin].setdefault(pub_id, []).append(facts)
        if facts.get("revision", 1) > 1 and (set(changes.keys()) & critical_fields):
            critical_counts[origin] += 1
        if "published_at" in facts and "observed_at" in facts:
            pub_dt = datetime.fromisoformat(facts["published_at"])
            obs_dt = datetime.fromisoformat(facts["observed_at"])
            lags[origin].append((obs_dt - pub_dt).total_seconds())

    direct_ids = set(by_origin[direct_origin].keys())
    paid_ids = set(by_origin[paid_origin].keys())
    universe = set(manifest) if manifest else (direct_ids | paid_ids)
    denom = len(universe) if universe else 1

    direct_grant = _ensure_grant(db, direct_origin)
    paid_grant = _ensure_grant(db, paid_origin)

    return {
        "direct_origin": direct_origin,
        "paid_origin": paid_origin,
        "manifest_count": len(universe),
        "direct_recall": round(len(direct_ids & universe) / denom, 4),
        "paid_recall": round(len(paid_ids & universe) / denom, 4),
        "shared_processes": sorted(direct_ids & paid_ids),
        "missed_by_paid": sorted(direct_ids - paid_ids),
        "missed_by_direct": sorted(paid_ids - direct_ids),
        "critical_changes_captured": critical_counts,
        "median_lag_seconds": {
            k: (sorted(v)[len(v) // 2] if v else None) for k, v in lags.items()
        },
        "rights_summary": {
            direct_origin: {"api_display": bool(direct_grant["api_display"]), "license": direct_grant["license"]},
            paid_origin: {"api_display": bool(paid_grant["api_display"]), "license": paid_grant["license"]},
        },
    }
