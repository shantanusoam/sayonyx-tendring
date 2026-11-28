"""Offline source adapters across portal families and BOQ formats. No network access during parsing."""
import csv
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
COLUMNS = ["tender", "revision", "deadline", "item", "quantity", "poles", "amps"]
XLSX_COLUMNS = ["line_id", "item", "quantity", "unit", "poles", "amps"]
MAX_XLSX_BYTES = 5 * 1024 * 1024
NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _iso_ist(text, fmt=None):
    dt = datetime.strptime(text.strip(), fmt) if fmt else datetime.fromisoformat(text.strip())
    if dt.utcoffset() is None:
        dt = dt.replace(tzinfo=IST)
    return dt.isoformat()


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
    """Parse the GeM notice header and page-one eligibility clauses of an IITK-published bid document."""
    page = text.split("\f")[0]
    tender = re.findall(r"Bid Number\s*:\s*(GEM/\d{4}/B/\d+)\b", page)
    dated = re.findall(r"Dated\s*:\s*(\d{2}-\d{2}-\d{4})\b", page)
    deadlines = re.findall(r"Bid End Date/Time\s+(\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}:\d{2})\b", page)
    if len(tender) != 1 or len(dated) != 1 or len(deadlines) != 1:
        raise ValueError("Missing or ambiguous GeM notice evidence on page 1")
    issued = datetime.strptime(dated[0], "%d-%m-%Y").date().isoformat()
    deadline = _iso_ist(deadlines[0], "%d-%m-%Y %H:%M:%S")
    result = {"tender": tender[0], "dated": issued,
              "deadline": deadline, "locator": "page 1: Bid End Date/Time"}
    clauses = []
    if "OEM Authorization Certificate" in page:
        clauses.append({"clause": "oem_authorization_required", "value": True,
                        "locator": "page 1: Document required from seller"})
    turnover = re.search(r"Minimum Average Annual Turnover.*?(\d+)\s*Lakh", page, re.DOTALL)
    if turnover:
        clauses.append({"clause": "min_turnover_lakhs", "value": int(turnover[1]),
                        "locator": "page 1: Minimum Average Annual Turnover"})
    if clauses:
        result["eligibility_clauses"] = clauses
    return result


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


def parse_cancellation(text):
    """Parse a GeM bid cancellation capture on page one."""
    page = text.split("\f")[0]
    tender = re.findall(r"Bid Number\s*:\s*(GEM/\d{4}/B/\d+)\b", page)
    status = re.findall(r"Bid Status\s*:\s*(Cancelled)\b", page)
    end_dates = re.findall(
        r"Bid End Date\s*/\s*Time\s*:\s*(\d{2}-\d{2}-\d{4})\b.*?\b(\d{2}:\d{2}:\d{2})\b",
        page,
        re.DOTALL,
    )
    if len(tender) != 1 or len(status) != 1 or len(end_dates) != 1:
        raise ValueError("Missing or ambiguous GeM cancellation evidence on page 1")
    d_part, t_part = end_dates[0]
    deadline = _iso_ist(f"{d_part} {t_part}", "%d-%m-%Y %H:%M:%S")
    return {
        "tender": tender[0],
        "status": "cancelled",
        "deadline": deadline,
        "cancelled_event_id": f"cancelled:{deadline[:10]}",
        "locator": "page 1: Bid Status: Cancelled",
    }


def parse_gepnic(text):
    """Parse a standard NIC GePNIC / CPPP notice or corrigendum summary."""
    fields = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()
    origin = fields.get("Origin", "cppp-eprocure")
    tender_id = fields.get("Tender ID") or fields.get("Tender Reference Number")
    event_id = fields.get("Event ID") or fields.get("Published Date")
    deadline_raw = fields.get("Bid Submission End Date")
    if not tender_id or not event_id or not deadline_raw:
        raise ValueError("Missing required GePNIC fields (Tender ID, Event ID/Published Date, Bid Submission End Date)")
    deadline = _iso_ist(deadline_raw)
    facts = {
        "tender": tender_id,
        "deadline": deadline,
        "status": fields.get("Status", "active").lower(),
    }
    if "Organisation Chain" in fields:
        facts["buyer"] = fields["Organisation Chain"]
    if "EMD Amount" in fields:
        facts["emd_inr"] = int(fields["EMD Amount"])
    if "Item" in fields:
        facts["item"] = fields["Item"]
    if "Quantity" in fields:
        facts["quantity"] = int(fields["Quantity"])
    if "Poles" in fields:
        facts["poles"] = int(fields["Poles"])
    if "Amps" in fields:
        facts["amps"] = int(fields["Amps"])
    if fields.get("OEM Authorization Required", "").lower() in ("yes", "true"):
        facts["eligibility_clauses"] = [{
            "clause": "oem_authorization_required",
            "value": True,
            "locator": "GePNIC table: OEM Authorization Required",
        }]
    return {
        "origin": origin,
        "publisher_id": tender_id,
        "source_event_id": _iso_ist(event_id) if "T" in event_id or len(event_id) > 10 else event_id,
        "artifact_type": "text/html",
        "locator": f"GePNIC table: Tender ID {tender_id}",
        "facts": facts,
    }


def parse_gem_award(text):
    """Parse a GeM Bid Finalization Technical Evaluation + Financial Evaluation / Award capture."""
    page = text.split("\f")[0]
    fields = {}
    for line in page.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()
    tender = fields.get("Bid Number") or fields.get("tender")
    if not tender:
        raise ValueError("Missing Bid Number in award document")
    quantity = int(fields.get("Quantity", 1))
    item = fields.get("Item", "Unknown")
    bidders = []
    for line in text.splitlines():
        if line.strip().startswith("BIDDER|"):
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 11:
                continue
            _, name, brand, status, reason, rank, unit_price, total_price, mse, mii, awarded = parts[:11]
            bidders.append({
                "seller_name": name,
                "offered_brand": brand,
                "technical_status": status,
                "disqualification_reason": None if reason in ("-", "") else reason,
                "rank": None if rank in ("-", "") else rank,
                "quoted_unit_inr": None if unit_price in ("-", "") else float(unit_price),
                "quoted_total_inr": None if total_price in ("-", "") else float(total_price),
                "mse_status": mse.lower() in ("yes", "true", "1"),
                "mii_class": None if mii in ("-", "") else mii,
                "awarded": awarded.lower() in ("yes", "true", "1"),
            })
    if not bidders:
        raise ValueError("No BIDDER rows found in GeM award document")
    facts = {
        "tender": tender,
        "item": item,
        "quantity": quantity,
        "status": "awarded" if any(b["awarded"] for b in bidders) else "evaluated",
        "buyer": fields.get("Buyer", fields.get("Organisation", "GeM Buyer")),
        "deadline": fields.get("Bid End Date", "2026-01-01T18:00:00+05:30"),
        "bidders": bidders,
    }
    if "Min Turnover Lakhs" in fields:
        facts["min_turnover_lakhs"] = float(fields["Min Turnover Lakhs"])
    return {
        "origin": fields.get("Origin", "iitk-gem"),
        "publisher_id": tender,
        "source_event_id": fields.get("Event ID", f"award:{tender}"),
        "artifact_type": "text/plain",
        "locator": "page 1: TECHNICAL & FINANCIAL EVALUATION",
        "facts": facts,
    }


def parse_notice_board(text):
    """Parse an institutional notice-board row or record."""
    fields = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()
    origin = fields.get("Origin", "iitk-notice-board")
    enquiry = fields.get("Enquiry No")
    posting = fields.get("Posting Date")
    closing = fields.get("Closing Date")
    if not enquiry or not posting or not closing:
        raise ValueError("Missing required Notice Board fields (Enquiry No, Posting Date, Closing Date)")
    return {
        "origin": origin,
        "publisher_id": enquiry,
        "source_event_id": posting,
        "artifact_type": "text/html",
        "locator": f"Notice Board row: {enquiry}",
        "facts": {
            "tender": enquiry,
            "dated": posting,
            "deadline": _iso_ist(closing),
            "buyer": fields.get("Department", "Institutional Buyer"),
            "description": fields.get("Description", ""),
        },
    }


def parse_ocds(raw):
    """Parse an Open Contracting Data Standard (OCDS) release JSON."""
    doc = json.loads(raw.decode("utf-8-sig"))
    origin = doc.get("origin", "assam-ocds")
    ocid = doc.get("ocid")
    release_id = doc.get("id")
    release_date = doc.get("date")
    tender = doc.get("tender", {})
    end_date = tender.get("tenderPeriod", {}).get("endDate")
    if not ocid or not release_id or not release_date or not end_date:
        raise ValueError("Missing required OCDS release fields (ocid, id, date, tender.tenderPeriod.endDate)")
    facts = {
        "tender": ocid,
        "deadline": _iso_ist(end_date),
        "status": tender.get("status", "active"),
    }
    if doc.get("buyer", {}).get("name"):
        facts["buyer"] = doc["buyer"]["name"]
    items = tender.get("items", [])
    if items:
        lines = []
        for idx, item in enumerate(items, start=1):
            line = {
                "line_id": str(item.get("id", f"L{idx}")),
                "item": item.get("description", ""),
                "quantity": int(item.get("quantity", 1)),
                "unit": item.get("unit", {}).get("name", "nos"),
                "cell": f"tender.items[{idx - 1}]",
            }
            if "poles" in item:
                line["poles"] = int(item["poles"])
            if "amps" in item:
                line["amps"] = int(item["amps"])
            lines.append(line)
        facts["lines"] = lines
        if len(lines) == 1 and "poles" in lines[0] and "amps" in lines[0]:
            facts.update({"item": lines[0]["item"], "quantity": lines[0]["quantity"],
                          "poles": lines[0]["poles"], "amps": lines[0]["amps"]})
    if tender.get("eligibilityCriteria"):
        facts["eligibility_clauses"] = [{
            "clause": "eligibility_criteria",
            "value": tender["eligibilityCriteria"],
            "locator": "$.tender.eligibilityCriteria",
        }]
    return {
        "origin": origin,
        "publisher_id": ocid,
        "source_event_id": _iso_ist(release_date),
        "artifact_type": "application/json+ocds",
        "locator": f"$.releases[?(@.id=='{release_id}')]",
        "facts": facts,
    }


def parse_paid_feed(raw):
    """Parse a wholesale/aggregator tender JSON record into the standard observation schema."""
    doc = json.loads(raw.decode("utf-8-sig"))
    origin = doc.get("vendor_origin", "tender-impulse")
    pub_id = doc.get("publisher_id")
    event_id = doc.get("source_event_id")
    deadline = doc.get("deadline")
    if not pub_id or not event_id or not deadline:
        raise ValueError("Missing required paid-feed fields (publisher_id, source_event_id, deadline)")
    facts = {
        "tender": pub_id,
        "deadline": _iso_ist(deadline),
        "status": doc.get("status", "active"),
    }
    if "published_at" in doc:
        facts["published_at"] = _iso_ist(doc["published_at"])
    if "observed_at" in doc:
        facts["observed_at"] = _iso_ist(doc["observed_at"])
    for k in ("item", "quantity", "poles", "amps", "buyer"):
        if k in doc:
            facts[k] = doc[k]
    if "lines" in doc:
        facts["lines"] = doc["lines"]
    if "bidders" in doc:
        facts["bidders"] = doc["bidders"]
    if "min_turnover_lakhs" in doc:
        facts["min_turnover_lakhs"] = doc["min_turnover_lakhs"]
    if "eligibility_clauses" in doc:
        facts["eligibility_clauses"] = doc["eligibility_clauses"]
    return {
        "origin": origin,
        "publisher_id": pub_id,
        "source_event_id": _iso_ist(event_id) if "T" in event_id else str(event_id),
        "artifact_type": "application/json",
        "locator": f"$.records[publisher_id='{pub_id}']",
        "facts": facts,
    }


def build_xlsx_boq(tender, revision, deadline, lines, sheet_name="Sheet2", eligibility=None, include_macro=False):
    """Build a minimal standard OpenXML .xlsx BOQ workbook in memory for deterministic offline fixtures."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '</Types>'
        ))
        zf.writestr("xl/workbook.xml", (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/></sheets>'
            '</workbook>'
        ))
        rows_xml = []
        meta_cells = [
            ("A1", str(tender)),
            ("B1", str(revision)),
            ("C1", str(deadline)),
            ("D1", str(eligibility or "")),
        ]
        rows_xml.append(
            '<row r="1">' + "".join(
                f'<c r="{ref}" t="inlineStr"><is><t>{val}</t></is></c>' for ref, val in meta_cells
            ) + "</row>"
        )
        headers = [("A2", "line_id"), ("B2", "item"), ("C2", "quantity"), ("D2", "unit"), ("E2", "poles"), ("F2", "amps")]
        rows_xml.append(
            '<row r="2">' + "".join(
                f'<c r="{ref}" t="inlineStr"><is><t>{val}</t></is></c>' for ref, val in headers
            ) + "</row>"
        )
        for idx, line in enumerate(lines, start=3):
            row_num = int(line.get("row", idx))
            cells = [
                (f"A{row_num}", str(line["line_id"]), "inlineStr"),
                (f"B{row_num}", str(line["item"]), "inlineStr"),
                (f"C{row_num}", str(line["quantity"]), "n"),
                (f"D{row_num}", str(line.get("unit", "nos")), "inlineStr"),
                (f"E{row_num}", str(line["poles"]), "n"),
                (f"F{row_num}", str(line["amps"]), "n"),
            ]
            row_str = f'<row r="{row_num}">'
            for ref, val, ctype in cells:
                if ctype == "n":
                    row_str += f'<c r="{ref}"><v>{val}</v></c>'
                else:
                    row_str += f'<c r="{ref}" t="inlineStr"><is><t>{val}</t></is></c>'
            row_str += "</row>"
            rows_xml.append(row_str)
        sheet_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(rows_xml)}</sheetData>'
            '</worksheet>'
        )
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        if include_macro:
            zf.writestr("xl/vbaProject.bin", b"macro-payload")
    return buf.getvalue()


def parse_xlsx_boq(raw, origin="cppp-eprocure"):
    """Parse an OpenXML .xlsx BOQ workbook with bounded decompression, macro rejection, and cell locators."""
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        total_uncompressed = sum(info.file_size for info in zf.infolist())
        if total_uncompressed > MAX_XLSX_BYTES:
            raise ValueError("XLSX workbook exceeds maximum permitted uncompressed size")
        names = set(zf.namelist())
        if any(name.endswith("vbaProject.bin") for name in names):
            raise ValueError("Macro-enabled workbooks are rejected")
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_el = wb_root.find(".//main:sheets/main:sheet", NS)
        sheet_name = sheet_el.attrib.get("name", "Sheet1") if sheet_el is not None else "Sheet1"
        shared_strings = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall(".//main:si", NS):
                shared_strings.append("".join(t.text or "" for t in si.findall(".//main:t", NS)))
        ws_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        parsed_rows = {}
        for row_el in ws_root.findall(".//main:sheetData/main:row", NS):
            r_num = int(row_el.attrib["r"])
            row_cells = {}
            for c_el in row_el.findall("main:c", NS):
                ref = c_el.attrib.get("r", "")
                col = re.sub(r"\d+", "", ref)
                ctype = c_el.attrib.get("t", "")
                if ctype == "inlineStr":
                    val = "".join(t.text or "" for t in c_el.findall(".//main:t", NS))
                elif ctype == "s":
                    v_el = c_el.find("main:v", NS)
                    val = shared_strings[int(v_el.text)] if v_el is not None and v_el.text is not None else ""
                else:
                    v_el = c_el.find("main:v", NS)
                    val = v_el.text if v_el is not None and v_el.text is not None else ""
                row_cells[col] = val
            parsed_rows[r_num] = row_cells
    meta = parsed_rows.get(1, {})
    header = parsed_rows.get(2, {})
    header_cols = [header.get(c) for c in ("A", "B", "C", "D", "E", "F")]
    if header_cols != XLSX_COLUMNS:
        raise ValueError("Unrecognised XLSX BOQ header columns")
    tender = meta.get("A", "").strip()
    revision = int(meta.get("B", "0"))
    deadline = _iso_ist(meta.get("C", ""))
    eligibility_note = meta.get("D", "").strip()
    if not tender or revision <= 0:
        raise ValueError("Invalid XLSX BOQ tender or revision metadata")
    lines = []
    for r_num in sorted(k for k in parsed_rows if k >= 3):
        cells = parsed_rows[r_num]
        if not any(cells.values()):
            continue
        line_id = cells.get("A", "").strip()
        item = cells.get("B", "").strip()
        quantity = int(cells.get("C", "0"))
        unit = cells.get("D", "nos").strip()
        poles = int(cells.get("E", "0"))
        amps = int(cells.get("F", "0"))
        if not line_id or not item or quantity <= 0 or poles <= 0 or amps <= 0:
            raise ValueError(f"Invalid BOQ line at {sheet_name}!A{r_num}:F{r_num}")
        lines.append({
            "line_id": line_id,
            "item": item,
            "quantity": quantity,
            "unit": unit,
            "poles": poles,
            "amps": amps,
            "cell": f"{sheet_name}!A{r_num}:F{r_num}",
        })
    if not lines:
        raise ValueError("XLSX BOQ contains no item lines")
    facts = {
        "tender": tender,
        "revision": revision,
        "deadline": deadline,
        "lines": lines,
        "item": lines[0]["item"],
        "quantity": lines[0]["quantity"],
        "poles": lines[0]["poles"],
        "amps": lines[0]["amps"],
    }
    if eligibility_note:
        facts["eligibility_clauses"] = [{
            "clause": "oem_authorization_required" if "OEM" in eligibility_note.upper() else "qualification_note",
            "value": eligibility_note,
            "locator": f"{sheet_name}!D1",
        }]
    return {
        "origin": origin,
        "publisher_id": tender,
        "source_event_id": str(revision),
        "artifact_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "locator": f"{sheet_name}!A2:F{max(k for k in parsed_rows if k >= 3)}",
        "facts": facts,
    }


def parse_firecrawl_board(raw):
    """Parse a captured Firecrawl /v1/scrape JSON envelope from an irregular notice board."""
    doc = json.loads(raw.decode("utf-8-sig"))
    data = doc.get("data", {})
    md = data.get("markdown", "")
    meta = data.get("metadata", {})
    links = data.get("links", [])
    origin = meta.get("origin", "iitk-notice-board")
    parsed = parse_notice_board(md)
    facts = dict(parsed["facts"])
    if links:
        facts["attachment_links"] = list(links)
    return {
        "origin": origin,
        "publisher_id": parsed["publisher_id"],
        "source_event_id": parsed["source_event_id"],
        "artifact_type": "application/json+firecrawl",
        "locator": f"firecrawl:{meta.get('sourceURL', 'markdown')}",
        "facts": facts,
    }


def parse_jina_reader_board(text):
    """Parse an Agent-Reach Jina Reader (https://r.jina.ai/...) markdown capture from an institutional notice board."""
    url_match = re.search(r"^URL Source:\s*(\S+)", text, re.MULTILINE)
    source_url = url_match[1] if url_match else "https://r.jina.ai"
    row_match = re.search(
        r"^(Electrical Works|Civil work)\t([^\t]+)\t(\S+)\tRs\.\s*([\d,]+(?:\.\d+)?)/-\t(\d{2}-\d{2}-\d{4})(?:\s+(\d{1,2}:\d{2}\s*[AP]M))?",
        text,
        re.MULTILINE,
    )
    if not row_match:
        raise ValueError("Missing recognizable tender row in Jina Reader markdown capture")
    category, description, tender_no, est_cost, close_date, close_time = row_match.groups()
    if close_time:
        dt = datetime.strptime(f"{close_date} {close_time.strip()}", "%d-%m-%Y %I:%M %p").replace(tzinfo=IST)
    else:
        dt = datetime.strptime(f"{close_date} 17:00", "%d-%m-%Y %H:%M").replace(tzinfo=IST)
    cost_inr = int(float(est_cost.replace(",", "")))
    return {
        "origin": "iitk-notice-board",
        "publisher_id": tender_no,
        "source_event_id": close_date,
        "artifact_type": "text/markdown+jina",
        "locator": f"jina:{source_url}#{tender_no}",
        "facts": {
            "tender": tender_no,
            "category": category,
            "description": description.strip(),
            "estimated_cost_inr": cost_inr,
            "deadline": dt.isoformat(),
        },
    }


def parse_source(raw, artifact_type=None):
    """Parse raw source bytes into a normalized observation envelope across supported portal families."""
    if raw.startswith(b"PK\x03\x04"):
        return parse_xlsx_boq(raw)
    text = raw.decode("utf-8-sig")
    stripped = text.lstrip()
    if stripped.startswith("{"):
        doc = json.loads(stripped)
        if "ocid" in doc:
            return parse_ocds(raw)
        if isinstance(doc.get("data"), dict) and "markdown" in doc["data"]:
            return parse_firecrawl_board(raw)
        if "vendor_origin" in doc or "publisher_id" in doc:
            return parse_paid_feed(raw)
    if "URL Source:" in text and "Markdown Content:" in text:
        return parse_jina_reader_board(text)
    if "Bid Status: Cancelled" in text:
        data = parse_cancellation(text)
        return {
            "origin": "iitk-gem",
            "publisher_id": data["tender"],
            "source_event_id": data["cancelled_event_id"],
            "artifact_type": artifact_type or "text/plain",
            "locator": data["locator"],
            "facts": {"tender": data["tender"], "status": "cancelled", "deadline": data["deadline"]},
        }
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
        facts = {"tender": data["tender"], "dated": data["dated"], "deadline": data["deadline"]}
        if "eligibility_clauses" in data:
            facts["eligibility_clauses"] = data["eligibility_clauses"]
        return {
            "origin": "iitk-gem",
            "publisher_id": data["tender"],
            "source_event_id": data["dated"],
            "artifact_type": artifact_type or "text/plain",
            "locator": data["locator"],
            "facts": facts,
        }
    if "BIDDER|" in text:
        return parse_gem_award(text)
    if "Tender ID:" in text or "Bid Submission End Date:" in text:
        return parse_gepnic(text)
    if "Enquiry No:" in text and "Closing Date:" in text:
        return parse_notice_board(text)
    data = parse_boq(raw)
    return {
        "origin": "synthetic-boq",
        "publisher_id": data["tender"],
        "source_event_id": str(data["revision"]),
        "artifact_type": artifact_type or "text/csv",
        "locator": "CSV record 1",
        "facts": data,
    }
