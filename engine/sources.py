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


def parse_notice(text):
    """Parse the GeM notice header on page one of an IITK-published bid document."""
    page = text.split("\f")[0]
    tender = re.findall(r"Bid Number\s*:\s*(GEM/\d{4}/B/\d+)\b", page)
    dated = re.findall(r"Dated\s*:\s*(\d{2}-\d{2}-\d{4})\b", page)
    deadlines = re.findall(r"Bid End Date/Time\s+(\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}:\d{2})\b", page)
    if len(tender) != 1 or len(dated) != 1 or len(deadlines) != 1:
        raise ValueError("Missing or ambiguous GeM notice evidence on page 1")
    issued = datetime.strptime(dated[0], "%d-%m-%Y").date().isoformat()
    deadline = datetime.strptime(deadlines[0], "%d-%m-%Y %H:%M:%S").replace(tzinfo=IST).isoformat()
    return {"tender": tender[0], "dated": issued,
            "deadline": deadline, "locator": "page 1: Bid End Date/Time"}


def parse_extension(text):
    """Parse the GeM extension summary on page one of an IITK-published capture."""
    page = text.split("\f")[0]
    tender = re.findall(r"Bid Number\s*:\s*(GEM/\d{4}/B/\d+)\b", page)
    revisions = re.findall(
        r"Modified On:\s*([\d-]{10}\s+[\d:]{8})\s+Bid extended to\s*([\d-]{10}\s+[\d:]{8})", page
    )
    if len(tender) != 1 or len(revisions) != 1:
        raise ValueError("Missing or ambiguous GeM extension evidence on page 1")
    changed, deadline = (datetime.fromisoformat(x).replace(tzinfo=IST) for x in revisions[0])
    return {"tender": tender[0], "modified": changed.isoformat(),
            "deadline": deadline.isoformat(), "locator": "page 1: Modified On"}


def parse_source(raw, artifact_type=None):
    """Parse raw source bytes into a normalized observation envelope."""
    text = raw.decode("utf-8-sig")
    if "Modified On:" in text or "Bid extended to" in text:
        data = parse_extension(text)
        return {
            "origin": "iitk-gem",
            "publisher_id": data["tender"],
            "source_event_id": data["modified"],
            "artifact_type": artifact_type or "text/plain",
            "locator": data["locator"],
            "facts": {"tender": data["tender"], "modified": data["modified"], "deadline": data["deadline"]},
        }
    if "Bid End Date/Time" in text or "Dated:" in text:
        data = parse_notice(text)
        return {
            "origin": "iitk-gem",
            "publisher_id": data["tender"],
            "source_event_id": data["dated"],
            "artifact_type": artifact_type or "text/plain",
            "locator": data["locator"],
            "facts": {"tender": data["tender"], "dated": data["dated"], "deadline": data["deadline"]},
        }
    data = parse_boq(raw)
    return {
        "origin": "synthetic-boq",
        "publisher_id": data["tender"],
        "source_event_id": str(data["revision"]),
        "artifact_type": artifact_type or "text/csv",
        "locator": "CSV record 1",
        "facts": data,
    }
