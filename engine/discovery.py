"""AI product catalogue ingestion, India-wide tender discovery, and bid competitor analysis."""
import json
import re

from .assess import _openrouter_post
from .companies import competitor_intel
from .ledger import register_tenant, assess_tenant, tenant_feed, create_partner
from .predict import predict_tender_competition

CATEGORY_SYNONYMS = {
    "breaker": ["breaker", "mccb", "mcb", "switchgear", "distribution board", "rccb"],
    "isolator": ["isolator", "switch disconnector", "disconnector"],
    "contactor": ["contactor", "power contactor"],
    "server": ["server", "rack server", "compute node", "blade server"],
    "camera": ["camera", "cctv", "surveillance", "ip camera", "dome camera"],
    "panel": ["panel", "control panel", "lt panel", "ht panel", "plc panel"],
    "cable": ["cable", "wire", "conductor", "lt cable", "ht cable"],
    "transformer": ["transformer", "distribution transformer", "power transformer"],
    "ups": ["ups", "inverter", "battery backup", "online ups"],
    "fan": ["fan", "exhaust fan", "ceiling fan", "industrial fan"],
    "light": ["light", "led", "luminaire", "street light", "flood light"],
    "pump": ["pump", "water pump", "submersible pump", "centrifugal pump"],
    "motor": ["motor", "induction motor", "electric motor", "three phase motor"],
    "generator": ["generator", "dg set", "genset", "diesel generator"],
    "battery": ["battery", "lithium battery", "lead acid battery", "vrla"],
    "solar": ["solar", "solar panel", "solar inverter", "pv module"],
    "switch": ["switch", "network switch", "ethernet switch"],
    "router": ["router", "network router", "wifi router"],
    "firewall": ["firewall", "utm", "network security"],
    "computer": ["computer", "desktop", "workstation", "laptop", "notebook"],
    "printer": ["printer", "laser printer", "mfp", "multifunction printer"],
    "scanner": ["scanner", "document scanner", "barcode scanner"],
    "projector": ["projector", "video projector", "lcd projector"],
    "display": ["display", "monitor", "led display", "interactive panel"],
    "ac": ["ac", "air conditioner", "split ac", "window ac", "cassette ac"],
    "refrigerator": ["refrigerator", "fridge", "deep freezer", "cooler"],
    "washing": ["washing machine", "laundry"],
    "water_purifier": ["water purifier", "ro", "water filter", "uv purifier"],
    "fire_extinguisher": ["fire extinguisher", "fire safety", "fire fighting"],
    "cctv": ["cctv", "surveillance", "security camera"],
    "access_control": ["access control", "biometric", "attendance", "door lock"],
    "elevator": ["elevator", "lift", "escalator"],
    "furniture": ["furniture", "chair", "table", "desk", "workstation"],
    "stationery": ["stationery", "paper", "pen", "office supplies"],
    "medical": ["medical", "surgical", "hospital equipment", "diagnostic"],
    "lab": ["lab", "laboratory", "test equipment", "analyzer"],
    "software": ["software", "license", "subscription", "saas"],
    "service": ["service", "amc", "maintenance", "repair", "annual maintenance"],
    "construction": ["construction", "civil work", "building", "renovation"],
    "electrical_work": ["electrical work", "wiring", "installation", "electrical maintenance"],
}


def _parse_product_row(row):
    """Parse one CSV/XLSX product row into canonical schema."""
    return {
        "sku": row.get("sku") or row.get("SKU") or row.get("Sku") or "",
        "item": row.get("item") or row.get("Item") or row.get("product") or row.get("Product") or row.get("name") or "",
        "poles": int(row.get("poles") or row.get("Poles") or 0) or None,
        "amps": int(row.get("amps") or row.get("Amps") or row.get("Amperes") or 0) or None,
        "brand": row.get("brand") or row.get("Brand") or row.get("make") or row.get("Make") or "",
        "description": row.get("description") or row.get("Description") or row.get("specs") or "",
        "unit_price_inr": float(row.get("unit_price_inr") or row.get("price") or row.get("Price") or 0) or None,
    }


def _csv_to_products(raw):
    import csv
    import io
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    return [_parse_product_row(dict(r)) for r in reader]


def _xlsx_to_products(raw):
    import zipfile
    import io
    import xml.etree.ElementTree as ET
    NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        names = set(zf.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall(".//main:si", NS):
                shared.append("".join(t.text or "" for t in si.findall(".//main:t", NS)))
        ws = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        rows = []
        for row_el in ws.findall(".//main:sheetData/main:row", NS):
            cells = {}
            for c in row_el.findall("main:c", NS):
                ref = c.attrib.get("r", "")
                col = re.sub(r"\d+", "", ref)
                ctype = c.attrib.get("t", "")
                if ctype == "inlineStr":
                    val = "".join(t.text or "" for t in c.findall(".//main:t", NS))
                elif ctype == "s":
                    v = c.find("main:v", NS)
                    val = shared[int(v.text)] if v is not None and v.text is not None else ""
                else:
                    v = c.find("main:v", NS)
                    val = v.text if v is not None and v.text is not None else ""
                cells[col] = val
            rows.append(cells)
        if not rows:
            return []
        header_row_idx = None
        for i, r in enumerate(rows):
            vals = {v.strip().lower() for v in r.values() if v}
            if "sku" in vals or "item" in vals or "product" in vals or "name" in vals:
                header_row_idx = i
                break
        if header_row_idx is None:
            return []
        headers = rows[header_row_idx]
        col_map = {col: h.strip().lower() for col, h in headers.items()}
        products = []
        for r in rows[header_row_idx + 1:]:
            row = {col_map.get(k, k): v for k, v in r.items()}
            products.append(_parse_product_row(row))
        return [p for p in products if p["item"] or p["sku"]]


def ai_normalize_products(products, model="typesafe/jev-router"):
    """Use OpenRouter to map arbitrary product descriptions to canonical schema with confidence."""
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Map each product to the Sayonyx tender schema. Return strict JSON array: "
                    '[{"sku": string, "item": string (canonical category like breaker/server/camera/panel), '
                    '"poles": int or null, "amps": int or null, "brand": string, '
                    '"unit_price_inr": number or null, "confidence": 0..1}]. '
                    "Canonical categories: breaker, isolator, contactor, server, camera, panel, cable, "
                    "transformer, ups, fan, light, pump, motor, generator, battery, solar, switch, router, "
                    "firewall, computer, printer, scanner, projector, display, ac, refrigerator, washing, "
                    "water_purifier, fire_extinguisher, cctv, access_control, elevator, furniture, stationery, "
                    "medical, lab, software, service, construction, electrical_work. "
                    "If unsure, use the closest category and set confidence < 0.7."
                ),
            },
            {"role": "user", "content": json.dumps(products)},
        ],
    }
    body = _openrouter_post("https://openrouter.ai/api/v1/chat/completions", payload)
    content = body["choices"][0]["message"]["content"].strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    normalized = json.loads(content)
    return {"model": body.get("model"), "products": normalized}


def discover_tenders_for_products(db, tenant_id, normalized_products):
    """Scan all entitled tenders and find matches for the uploaded catalogue."""
    matches = []
    for product in normalized_products:
        item = product.get("item", "").lower()
        poles = product.get("poles")
        amps = product.get("amps")
        for event in db.execute("SELECT * FROM releases ORDER BY cursor DESC").fetchall():
            facts = json.loads(event["facts"])
            f_item = (facts.get("item") or "").lower()
            f_lines = facts.get("lines", [])
            if f_item == item and (not poles or facts.get("poles") == poles) and (not amps or facts.get("amps") == amps):
                matches.append({
                    "product_sku": product["sku"],
                    "product_item": product["item"],
                    "tender": event["publisher_id"],
                    "origin": event["origin"],
                    "revision": facts["revision"],
                    "deadline": facts.get("deadline"),
                    "quantity": facts.get("quantity"),
                    "match_type": "exact_spec",
                    "confidence": 1.0,
                })
                continue
            for line in f_lines:
                if line.get("item", "").lower() == item and (not poles or line.get("poles") == poles) and (not amps or line.get("amps") == amps):
                    matches.append({
                        "product_sku": product["sku"],
                        "product_item": product["item"],
                        "tender": event["publisher_id"],
                        "origin": event["origin"],
                        "revision": facts["revision"],
                        "deadline": facts.get("deadline"),
                        "quantity": line.get("quantity"),
                        "line_id": line.get("line_id"),
                        "cell": line.get("cell"),
                        "match_type": "boq_line",
                        "confidence": 1.0,
                    })
        # Fuzzy category match
        synonyms = CATEGORY_SYNONYMS.get(item, [item])
        for event in db.execute("SELECT * FROM releases ORDER BY cursor DESC").fetchall():
            facts = json.loads(event["facts"])
            f_item = (facts.get("item") or "").lower()
            f_title = (facts.get("title") or facts.get("description") or "").lower()
            if any(s in f_item or s in f_title for s in synonyms):
                already = any(m["tender"] == event["publisher_id"] and m["product_sku"] == product["sku"] for m in matches)
                if not already:
                    matches.append({
                        "product_sku": product["sku"],
                        "product_item": product["item"],
                        "tender": event["publisher_id"],
                        "origin": event["origin"],
                        "revision": facts["revision"],
                        "deadline": facts.get("deadline"),
                        "quantity": facts.get("quantity"),
                        "match_type": "category_fuzzy",
                        "confidence": 0.6,
                    })
    return matches


def run_product_pipeline(db, tenant_id, partner_id, raw_file_bytes, use_ai=True):
    """End-to-end: upload catalogue → normalize → discover tenders → competitor analysis."""
    if raw_file_bytes.startswith(b"PK\x03\x04"):
        products = _xlsx_to_products(raw_file_bytes)
    else:
        products = _csv_to_products(raw_file_bytes)
    if not products:
        raise ValueError("No products found in uploaded file")

    if use_ai:
        normalized = ai_normalize_products(products)
        normalized_products = normalized["products"]
    else:
        normalized_products = products

    if not db.execute("SELECT 1 FROM partners WHERE partner_id=?", (partner_id,)).fetchone():
        create_partner(db, partner_id, ["synthetic-boq", "iitk-gem", "cppp-eprocure", "assam-ocds", "iitk-notice-board", "tender-impulse"])
    register_tenant(db, tenant_id, partner_id, normalized_products)
    assessments = assess_tenant(db, tenant_id)
    matches = discover_tenders_for_products(db, tenant_id, normalized_products)

    competitor_reports = {}
    for m in matches:
        tender = m["tender"]
        if tender not in competitor_reports:
            try:
                report = predict_tender_competition(db, tender, tenant_id=tenant_id)
                competitor_reports[tender] = {
                    "predicted_l1_unit_inr": report["price_prediction"]["predicted_l1_unit_inr"],
                    "recommended_quote_inr": report["price_prediction"]["recommended_winning_unit_quote_inr"],
                    "predicted_winner": report["price_prediction"]["predicted_l1_winner"],
                    "top_competitors": [c["seller_name"] for c in report["predicted_applicants"][:3]],
                    "mse_threats": report["price_prediction"]["mse_matching_threats"],
                }
            except Exception:
                competitor_reports[tender] = None

    return {
        "tenant_id": tenant_id,
        "products_uploaded": len(products),
        "products_normalized": len(normalized_products),
        "assessments_computed": len(assessments),
        "tenders_matched": len(matches),
        "matches": matches,
        "competitor_analysis": competitor_reports,
    }
