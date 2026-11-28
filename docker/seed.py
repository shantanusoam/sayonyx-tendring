"""Idempotent container seed: ingest permitted fixtures, grant one partner, register one tenant, assess.

Run before `python3 -m engine serve`. Re-running is safe: duplicate bytes at the same source revision
return the existing cursor, tenant registration and assessments replace in place, and the partner token
is reset to the configured value so a redeploy does not strand the console.
"""
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.assess import get_chooser
from engine.ledger import assess_tenant, connect, create_partner, register_tenant

# Source order matters: a release may not precede the revision it amends.
FIXTURES = [
    "01-issued.csv",
    "02-amended.csv",
    "notice-excerpt.txt",
    "extension-excerpt.txt",
    "cancellation-excerpt.txt",
    "gepnic-notice.txt",
    "gepnic-corrigendum.txt",
    "assam-ocds-release.json",
    "iitk-notice-board.txt",
    "boq-01-issued.xlsx",
    "boq-02-amended.xlsx",
    "paid-feed-sample.json",
    "firecrawl-notice-board.json",
    "jina-reader-tenderhall.txt",
]

ORIGINS = [
    "synthetic-boq",
    "iitk-gem",
    "cppp-eprocure",
    "assam-ocds",
    "iitk-notice-board",
    "tender-impulse",
]


def upsert_partner(db, partner_id, origins, token):
    """Create the partner, or reset its token and grants if a previous deploy already created it."""
    try:
        return create_partner(db, partner_id, origins, token=token)
    except sqlite3.IntegrityError:
        with db:
            db.execute(
                "UPDATE partners SET token_hash=?, origins=? WHERE partner_id=?",
                (hashlib.sha256(token.encode()).hexdigest(), json.dumps(origins), partner_id),
            )
        return {"partner_id": partner_id, "token": token, "origins": origins, "reused": True}


def main():
    db_path = os.environ.get("SAYONYX_DB", "/data/tenders.sqlite")
    fixtures = Path(os.environ.get("SAYONYX_FIXTURES", "/app/fixtures"))
    partner_id = os.environ.get("SAYONYX_PARTNER_ID", "pilot-erp")
    tenant_id = os.environ.get("SAYONYX_TENANT_ID", "grasp-electricals")
    token = os.environ.get("SAYONYX_PARTNER_TOKEN")
    provider = os.environ.get("SAYONYX_ASSESS_PROVIDER", "baseline")

    if not token:
        sys.exit("SAYONYX_PARTNER_TOKEN is required. Generate one and keep it out of the image.")
    if os.environ.get("SAYONYX_SEED", "1") != "1":
        print("seed: skipped (SAYONYX_SEED=0)")
        return

    from engine.ledger import ingest  # imported here so a seed failure cannot block `serve`

    with closing(connect(db_path)) as db:
        ingested, skipped = 0, []
        for name in FIXTURES:
            path = fixtures / name
            if not path.exists():
                skipped.append(f"{name} (absent)")
                continue
            try:
                ingest(db, path.read_bytes())
                ingested += 1
            except (ValueError, PermissionError) as error:
                skipped.append(f"{name} ({error})")
        print(f"seed: ingested {ingested} fixtures", flush=True)
        for note in skipped:
            print(f"seed: skipped {note}", flush=True)

        partner = upsert_partner(db, partner_id, ORIGINS, token)
        print(f"seed: partner {partner['partner_id']} granted {len(ORIGINS)} origins", flush=True)

        catalogue_path = Path(os.environ.get("SAYONYX_CATALOGUE", fixtures / "catalogue.json"))
        catalogue = json.loads(catalogue_path.read_text())
        register_tenant(db, tenant_id, partner_id, catalogue)
        print(f"seed: tenant {tenant_id} registered with {len(catalogue)} catalogue rows", flush=True)

        chooser, method = get_chooser(provider)
        results = assess_tenant(db, tenant_id, chooser=chooser, method_name=method)
        matched = sum(1 for r in results if r["status"] == "spec_match")
        print(f"seed: {len(results)} assessments via {method} ({matched} spec_match)", flush=True)


if __name__ == "__main__":
    main()
