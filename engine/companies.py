"""Government/Financial company enrichment pipeline, competitor ledger, and predictive bid strategy model."""
import json
import re
import sqlite3
from pathlib import Path

from .assess import _openrouter_post
from .portals import firecrawl_scrape, jina_reader_scrape

COMPANY_SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    company_id TEXT PRIMARY KEY,
    legal_name TEXT NOT NULL,
    cin TEXT,
    gstin TEXT,
    registered_state TEXT,
    incorporation_year INTEGER,
    company_status TEXT DEFAULT 'Active',
    msme_tier TEXT DEFAULT 'None',
    startup_recognized INTEGER DEFAULT 0,
    mii_class TEXT DEFAULT 'Class-I',
    authorized_capital_lakhs REAL,
    paid_up_capital_lakhs REAL,
    avg_annual_turnover_lakhs REAL,
    net_worth_lakhs REAL,
    oem_brands TEXT NOT NULL DEFAULT '[]',
    active_states TEXT NOT NULL DEFAULT '[]',
    active_categories TEXT NOT NULL DEFAULT '[]',
    provenance TEXT NOT NULL DEFAULT '{}'
);
"""


GST_STATE_CODES = {
    "01": "Jammu & Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "25": "Daman & Diu",
    "26": "Dadra & Nagar Haveli",
    "27": "Maharashtra",
    "28": "Andhra Pradesh (Old)",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman & Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
}
PAN_ENTITY_TYPES = {
    "C": "Company",
    "P": "Proprietorship / Individual",
    "F": "Partnership Firm / LLP",
    "H": "Hindu Undivided Family (HUF)",
    "T": "Trust",
    "A": "Association of Persons (AOP)",
    "B": "Body of Individuals (BOI)",
    "G": "Government Agency",
    "J": "Artificial Juridical Person",
    "L": "Local Authority",
}


def decode_gstin(gstin):
    """Decode a 15-character GSTIN into state, PAN, entity constitution, and structure validity."""
    cleaned = re.sub(r"\s+", "", str(gstin or "")).upper()
    valid_format = bool(re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", cleaned))
    info = {
        "gstin": cleaned,
        "valid_format": valid_format,
        "state_code": cleaned[:2] if len(cleaned) >= 2 else None,
        "registered_state": GST_STATE_CODES.get(cleaned[:2], "Unknown") if len(cleaned) >= 2 else None,
        "pan": cleaned[2:12] if len(cleaned) >= 12 else None,
        "entity_constitution": None,
    }
    if valid_format:
        info["entity_constitution"] = PAN_ENTITY_TYPES.get(cleaned[5], "Other")
    return info


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def ensure_company_schema(db):
    db.executescript(COMPANY_SCHEMA)


def ingest_companies(db, payload):
    """Ingest government/MCA/GST/Udyam/financial company records from JSON."""
    ensure_company_schema(db)
    records = json.loads(payload.decode("utf-8-sig") if isinstance(payload, bytes) else payload)
    count = 0
    with db:
        for rec in records:
            name = rec["legal_name"]
            company_id = rec.get("company_id") or rec.get("cin") or slugify(name)
            db.execute(
                """
                INSERT OR REPLACE INTO companies(
                    company_id, legal_name, cin, gstin, registered_state, incorporation_year,
                    company_status, msme_tier, startup_recognized, mii_class,
                    authorized_capital_lakhs, paid_up_capital_lakhs, avg_annual_turnover_lakhs,
                    net_worth_lakhs, oem_brands, active_states, active_categories, provenance
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    company_id, name, rec.get("cin"), rec.get("gstin"), rec.get("registered_state"),
                    rec.get("incorporation_year"), rec.get("company_status", "Active"),
                    rec.get("msme_tier", "None"), int(rec.get("startup_recognized", 0)),
                    rec.get("mii_class", "Class-I"),
                    rec.get("authorized_capital_lakhs"), rec.get("paid_up_capital_lakhs"),
                    rec.get("avg_annual_turnover_lakhs"), rec.get("net_worth_lakhs"),
                    json.dumps(rec.get("oem_brands", [])),
                    json.dumps(rec.get("active_states", [])),
                    json.dumps(rec.get("active_categories", [])),
                    json.dumps(rec.get("provenance", {})),
                ),
            )
            count += 1
    return {"ingested_companies": count}


def _row_to_company(row):
    c = dict(row)
    for f in ("oem_brands", "active_states", "active_categories", "provenance"):
        c[f] = json.loads(c[f]) if isinstance(c[f], str) else c[f]
    c["startup_recognized"] = bool(c["startup_recognized"])
    return c


def get_company(db, company_id):
    row = db.execute("SELECT * FROM companies WHERE company_id=?", (company_id,)).fetchone()
    if not row:
        raise KeyError(f"Unknown company: {company_id}")
    return _row_to_company(row)


def list_companies(db):
    return [_row_to_company(r) for r in db.execute("SELECT * FROM companies ORDER BY legal_name").fetchall()]


def enrich_company_online(url_or_name):
    """Online government/company enrichment via agent-reach Jina Reader + grounded OpenRouter extraction."""
    if url_or_name.startswith("http"):
        url = url_or_name
    else:
        url = "https://www.google.com/search?q=" + url_or_name.replace(" ", "+") + "+MCA+company+turnover"
    try:
        raw = jina_reader_scrape(url)
    except Exception:
        raw = json.dumps(firecrawl_scrape(url))
    payload = {
        "model": "typesafe/jev-router",
        "temperature": 0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Extract the company's publicly available government and financial profile as strict JSON: "
                    '{"legal_name": string, "cin": string or null, "gstin": string or null, '
                    '"registered_state": string or null, "incorporation_year": number or null, '
                    '"msme_tier": "Micro"|"Small"|"Medium"|"None", "mii_class": "Class-I"|"Class-II"|null, '
                    '"authorized_capital_lakhs": number or null, "paid_up_capital_lakhs": number or null, '
                    '"avg_annual_turnover_lakhs": number or null, "oem_brands": [string]}. '
                    "Use null when a fact is not in the source text."
                ),
            },
            {"role": "user", "content": raw[:14000]},
        ],
    }
    body = _openrouter_post("https://openrouter.ai/api/v1/chat/completions", payload)
    content = body["choices"][0]["message"]["content"].strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    profile = json.loads(content)
    profile["provenance"] = {"source_url": url, "extraction_model": body.get("model")}
    return profile


def sync_company_presence(db, event):
    """Roll historical evaluated/awarded tender bidder appearances into the companies registry."""
    ensure_company_schema(db)
    facts = event["facts"]
    if not facts.get("bidders"):
        return
    item = facts.get("item") or (facts.get("lines") or [{}])[0].get("item", "Unknown")
    buyer = facts.get("buyer") or facts.get("organisation", "Unknown")
    with db:
        for bidder in facts["bidders"]:
            name = bidder["seller_name"]
            existing = db.execute("SELECT company_id FROM companies WHERE legal_name=?", (name,)).fetchone()
            if existing:
                company_id = existing["company_id"]
            else:
                company_id = bidder.get("cin") or slugify(name)
                db.execute(
                    "INSERT OR IGNORE INTO companies(company_id,legal_name,cin,gstin,oem_brands,active_categories,provenance) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        company_id, name, bidder.get("cin"), bidder.get("gstin"),
                        json.dumps([bidder["offered_brand"]] if bidder.get("offered_brand") else []),
                        json.dumps([item]),
                        json.dumps({"discovered_from": "historical_bid", "buyer": buyer}),
                    ),
                )
            row = db.execute("SELECT oem_brands,active_categories FROM companies WHERE company_id=?", (company_id,)).fetchone()
            brands = json.loads(row["oem_brands"])
            if bidder.get("offered_brand") and bidder["offered_brand"] not in brands:
                brands.append(bidder["offered_brand"])
            cats = json.loads(row["active_categories"])
            if item and item not in cats:
                cats.append(item)
            db.execute(
                "UPDATE companies SET oem_brands=?, active_categories=? WHERE company_id=?",
                (json.dumps(brands), json.dumps(cats), company_id),
            )


def competitor_intel(db, item=None, buyer=None, origins=None):
    """Aggregate all historical competitors, technical qualification results, and L1/L2 pricing."""
    rows = db.execute("SELECT * FROM releases ORDER BY cursor").fetchall()
    stats = {}
    history = []
    reasons_count = {}
    for r in rows:
        facts = json.loads(r["facts"])
        if not facts.get("bidders"):
            continue
        if origins is not None and r["origin"] not in set(origins):
            continue
        f_item = facts.get("item") or (facts.get("lines") or [{}])[0].get("item")
        f_buyer = facts.get("buyer") or facts.get("organisation")
        if item and f_item != item:
            continue
        if buyer and buyer.lower() not in str(f_buyer or "").lower():
            continue
        history.append({"tender": r["publisher_id"], "buyer": f_buyer, "item": f_item, "bidders": facts["bidders"]})
        for b in facts["bidders"]:
            name = b["seller_name"]
            s = stats.setdefault(name, {
                "seller_name": name,
                "company_id": b.get("cin") or slugify(name),
                "appearances": 0,
                "technical_qualified_count": 0,
                "technical_disqualified_count": 0,
                "l1_wins": 0,
                "offered_brands": set(),
                "disqualification_reasons": set(),
                "mse_seller": bool(b.get("mse_status")),
                "quoted_units": [],
                "last_l1_unit_inr": None,
                "buyers": set(),
            })
            s["appearances"] += 1
            s["buyers"].add(str(f_buyer))
            if b.get("offered_brand"):
                s["offered_brands"].add(b["offered_brand"])
            if b.get("technical_status") == "disqualified":
                s["technical_disqualified_count"] += 1
                reason = b.get("disqualification_reason", "unspecified")
                s["disqualification_reasons"].add(reason)
                reasons_count[reason] = reasons_count.get(reason, 0) + 1
            else:
                s["technical_qualified_count"] += 1
                if b.get("quoted_unit_inr") is not None:
                    s["quoted_units"].append(float(b["quoted_unit_inr"]))
                if b.get("rank") == "L1":
                    s["l1_wins"] += 1
                    if b.get("quoted_unit_inr") is not None:
                        s["last_l1_unit_inr"] = float(b["quoted_unit_inr"])

    competitors = []
    for name, s in stats.items():
        units = sorted(s["quoted_units"])
        median = units[len(units) // 2] if units else None
        competitors.append({
            "seller_name": s["seller_name"],
            "company_id": s["company_id"],
            "appearances": s["appearances"],
            "technical_qualified_count": s["technical_qualified_count"],
            "technical_disqualified_count": s["technical_disqualified_count"],
            "technical_qualification_rate": round(s["technical_qualified_count"] / s["appearances"], 4),
            "l1_wins": s["l1_wins"],
            "win_rate": round(s["l1_wins"] / s["appearances"], 4),
            "offered_brands": sorted(s["offered_brands"]),
            "disqualification_reasons": sorted(s["disqualification_reasons"]),
            "mse_seller": s["mse_seller"],
            "buyers": sorted(s["buyers"]),
            "unit_price_stats_inr": {
                "min": units[0] if units else None,
                "median": median,
                "last_quoted": s["quoted_units"][-1] if units else None,
                "last_l1": s["last_l1_unit_inr"],
            },
        })
    competitors.sort(key=lambda c: (-c["l1_wins"], -c["appearances"], c["seller_name"]))
    return {
        "historical_bids_analyzed": len(history),
        "competitors": competitors,
        "common_disqualification_reasons": [
            {"reason": k, "occurrences": v}
            for k, v in sorted(reasons_count.items(), key=lambda kv: -kv[1])
        ],
    }
