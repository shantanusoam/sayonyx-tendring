"""Offline source adapters. No network access during parsing."""
import csv
import io
import re
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
COLUMNS = ["tender", "revision", "deadline", "item", "quantity", "poles", "amps"]


def parse_boq(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if reader.fieldnames != COLUMNS:
        raise ValueError("Unrecognised pilot BOQ columns")
    rows = list(reader)
    if len(rows) != 1:
        raise ValueError("Pilot adapter expects one BOQ line per release")
    row = rows[0]
    for field in ("revision", "quantity", "poles", "amps"):
        row[field] = int(row[field])
        if row[field] <= 0:
            raise ValueError(f"Invalid {field}")
    if not row["tender"].strip() or not row["item"].strip():
        raise ValueError("Missing tender or item")
    deadline = datetime.fromisoformat(row["deadline"])
    if deadline.utcoffset() is None:
        raise ValueError("Deadline requires a timezone")
    row["deadline"] = deadline.isoformat()
    return row


def parse_extension(text):
    """Parse the GeM extension summary on page one of an IITK-published capture."""
    page = text.split("\f")[0]
    tender = re.search(r"Bid Number:\s*(GEM/\d{4}/B/\d+)\b", page)
    revisions = re.findall(
        r"Modified On:\s*([\d-]{10}\s+[\d:]{8})\s+Bid extended to\s*([\d-]{10}\s+[\d:]{8})", page
    )
    if not tender or len(revisions) != 1:
        raise ValueError("Missing or ambiguous GeM extension evidence on page 1")
    changed, deadline = (datetime.fromisoformat(x).replace(tzinfo=IST) for x in revisions[0])
    return {"tender": tender[1], "modified": changed.isoformat(),
            "deadline": deadline.isoformat(), "locator": "page 1: Modified On"}
