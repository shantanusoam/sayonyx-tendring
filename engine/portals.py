"""Portal family registry, source rights grants, collection budgets, and Firecrawl challenger helpers."""
import json
import os
from urllib.request import Request, urlopen

PORTAL_FAMILIES = {
    "gem": "Government e-Marketplace (GeM) central and institutional bid/corrigendum PDFs",
    "gepnic": "NIC GePNIC / CPPP central, state, and PSU eProcurement portals (30+ instances)",
    "ocds": "Open Contracting Data Standard (OCDS) JSON release feeds",
    "notice-board": "Institutional, municipal, and PSU tabular HTML/PDF tender notice boards",
    "paid-feed": "Commercial wholesale and aggregator tender APIs",
    "synthetic": "Deterministic offline regression and sandbox fixtures",
}

DEFAULT_PORTALS = {
    "synthetic-boq": {
        "origin": "synthetic-boq",
        "family": "synthetic",
        "authority": "Sayonyx Sandbox",
        "portal_url": "local://fixtures",
        "supported_events": ["notice", "corrigendum", "boq"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": True,
            "license": "CC0-1.0",
            "attribution_required": False,
        },
        "budget": {"max_requests_per_day": 100000, "poll_interval_minutes": 1, "working_days_only": False},
    },
    "iitk-gem": {
        "origin": "iitk-gem",
        "family": "gem",
        "authority": "IIT Kanpur (GeM mirror notices and corrigenda)",
        "portal_url": "https://www.iitk.ac.in/tenders-notice",
        "supported_events": ["notice", "extension", "cancellation"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": False,
            "license": "Public-Notice-Lookup-Only",
            "attribution_required": True,
        },
        "budget": {"max_requests_per_day": 240, "poll_interval_minutes": 30, "working_days_only": False},
    },
    "gem-official": {
        "origin": "gem-official",
        "family": "gem",
        "authority": "Government e-Marketplace (GeM)",
        "portal_url": "https://bidplus.gem.gov.in",
        "supported_events": ["notice", "extension", "corrigendum", "cancellation", "boq"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": False,
            "license": "GeM-Public-Listing-Terms",
            "attribution_required": True,
        },
        "budget": {"max_requests_per_day": 1000, "poll_interval_minutes": 15, "working_days_only": False},
    },
    "cppp-eprocure": {
        "origin": "cppp-eprocure",
        "family": "gepnic",
        "authority": "Central Public Procurement Portal (eProcure GePNIC)",
        "portal_url": "https://eprocure.gov.in/eprocure/app",
        "supported_events": ["notice", "corrigendum", "cancellation", "boq"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": False,
            "license": "GODL-India-Verify-Origin",
            "attribution_required": True,
        },
        "budget": {"max_requests_per_day": 720, "poll_interval_minutes": 20, "working_days_only": False},
    },
    "bhel-gepnic": {
        "origin": "bhel-gepnic",
        "family": "gepnic",
        "authority": "Bharat Heavy Electricals Limited (BHEL eProcure)",
        "portal_url": "https://eprocurebhel.co.in/nicgep/app",
        "supported_events": ["notice", "corrigendum", "boq"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": False,
            "raw_export": False,
            "license": "BHEL-Disclaimer-Prior-Permission-Required",
            "attribution_required": True,
        },
        "budget": {"max_requests_per_day": 120, "poll_interval_minutes": 60, "working_days_only": True},
    },
    "mahatenders-gepnic": {
        "origin": "mahatenders-gepnic",
        "family": "gepnic",
        "authority": "Government of Maharashtra eTender (GePNIC)",
        "portal_url": "https://mahatenders.gov.in/nicgep/app",
        "supported_events": ["notice", "corrigendum", "cancellation", "boq"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": False,
            "license": "State-GePNIC-Public-Notice",
            "attribution_required": True,
        },
        "budget": {"max_requests_per_day": 480, "poll_interval_minutes": 30, "working_days_only": False},
    },
    "up-etender-gepnic": {
        "origin": "up-etender-gepnic",
        "family": "gepnic",
        "authority": "Government of Uttar Pradesh eTender (GePNIC)",
        "portal_url": "https://etender.up.nic.in/nicgep/app",
        "supported_events": ["notice", "corrigendum", "cancellation", "boq"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": False,
            "license": "State-GePNIC-Public-Notice",
            "attribution_required": True,
        },
        "budget": {"max_requests_per_day": 480, "poll_interval_minutes": 30, "working_days_only": False},
    },
    "assam-ocds": {
        "origin": "assam-ocds",
        "family": "ocds",
        "authority": "Assam Public Procurement (Open Contracting Data Standard)",
        "portal_url": "https://assamtenders.gov.in",
        "supported_events": ["notice", "corrigendum", "cancellation", "award"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": True,
            "license": "ODbL-1.0 / GODL-India",
            "attribution_required": True,
        },
        "budget": {"max_requests_per_day": 500, "poll_interval_minutes": 60, "working_days_only": False},
    },
    "iitk-notice-board": {
        "origin": "iitk-notice-board",
        "family": "notice-board",
        "authority": "IIT Kanpur Institutional Tender Notice Board",
        "portal_url": "https://www.iitk.ac.in/tenders-notice",
        "supported_events": ["notice", "corrigendum"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": False,
            "license": "Public-Notice-Lookup-Only",
            "attribution_required": True,
        },
        "budget": {"max_requests_per_day": 144, "poll_interval_minutes": 60, "working_days_only": False},
    },
    "tender-impulse": {
        "origin": "tender-impulse",
        "family": "paid-feed",
        "authority": "Tender Impulse Enterprise API",
        "portal_url": "https://tenderimpulse.co.in/api-docs",
        "supported_events": ["notice", "extension", "corrigendum", "cancellation"],
        "rights": {
            "capture": True,
            "parse": True,
            "inference": True,
            "api_display": True,
            "raw_export": False,
            "license": "Commercial-API-No-Bulk-Sublicense",
            "attribution_required": False,
        },
        "budget": {"max_requests_per_day": 5000, "poll_interval_minutes": 15, "working_days_only": True},
    },
}


def get_portal(origin):
    if origin in DEFAULT_PORTALS:
        return DEFAULT_PORTALS[origin]
    if origin.startswith("gepnic-"):
        return {
            "origin": origin,
            "family": "gepnic",
            "authority": f"GePNIC Portal ({origin})",
            "portal_url": "https://eprocure.gov.in",
            "supported_events": ["notice", "corrigendum", "cancellation", "boq"],
            "rights": {
                "capture": True,
                "parse": True,
                "inference": True,
                "api_display": True,
                "raw_export": False,
                "license": "GePNIC-Standard-Notice",
                "attribution_required": True,
            },
            "budget": {"max_requests_per_day": 360, "poll_interval_minutes": 30, "working_days_only": False},
        }
    raise ValueError(f"Unregistered portal origin: {origin}")


def check_budget(origin, requests_today):
    portal = get_portal(origin)
    if not portal["rights"].get("capture", False):
        raise PermissionError(f"Source {origin} is not permitted for capture")
    limit = portal["budget"]["max_requests_per_day"]
    if requests_today < 0 or requests_today >= limit:
        raise ValueError(f"Request budget exhausted for {origin} ({requests_today}/{limit})")
    return {"origin": origin, "remaining_requests": limit - requests_today - 1, "budget": portal["budget"]}


def jina_reader_scrape(url):
    """Fetch a permitted notice board URL via Agent-Reach's zero-cost Jina Reader backend (https://r.jina.ai/URL)."""
    request = Request(
        f"https://r.jina.ai/{url}",
        method="GET",
        headers={"User-Agent": "agent-reach/1.0"},
    )
    with urlopen(request, timeout=45) as response:
        return response.read().decode("utf-8")


def firecrawl_scrape(url, formats=None):
    """Fetch a permitted notice board URL via Firecrawl /v1/scrape (kept outside pure parsers)."""
    payload = {
        "url": url,
        "formats": formats or ["markdown", "links"],
    }
    request = Request(
        "https://api.firecrawl.dev/v1/scrape",
        method="POST",
        headers={
            "Authorization": "Bearer " + os.environ["FIRECRAWL_API_KEY"],
            "Content-Type": "application/json",
            "User-Agent": "sayonyx-engine/1.0",
        },
        data=json.dumps(payload).encode("utf-8"),
    )
    with urlopen(request, timeout=45) as response:
        return json.load(response)


def compare_crawl_modes(raw_trial, firecrawl_trial, expected_ids, jina_trial=None):
    """Compare raw HTTP, Agent-Reach Jina Reader ($0), and Firecrawl on identical pages; select lowest-cost passing adapter."""
    expected = set(expected_ids)
    modes = {"raw_http": raw_trial}
    if jina_trial is not None:
        modes["jina_reader"] = jina_trial
    modes["firecrawl"] = firecrawl_trial
    metrics = {}
    for name, trial in modes.items():
        found = set(trial.get("discovered_ids", []))
        missing_links = int(trial.get("missing_download_links", 0))
        corrupted = int(trial.get("corrupted_tables", 0))
        passed = (expected <= found) and missing_links == 0 and corrupted == 0
        metrics[name] = {
            "discovered_notices": len(found & expected),
            "missing_notices": sorted(expected - found),
            "missing_download_links": missing_links,
            "corrupted_tables": corrupted,
            "latency_ms": trial.get("latency_ms", 0),
            "cost_usd": trial.get("cost_usd", 0.0),
            "local_browser_ram_mb": trial.get("local_browser_ram_mb", 0),
            "passed": passed,
        }
    selected = "needs_manual_adapter"
    for candidate in ("raw_http", "jina_reader", "firecrawl"):
        if candidate in metrics and metrics[candidate]["passed"]:
            selected = candidate
            break
    return {"expected_count": len(expected), "modes": metrics, "selected_adapter": selected}

