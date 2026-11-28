# Sayonyx tender engine

A local Python 3.12 reference implementation of the government tender feed. Start in this directory. The offline path requires Python's standard library. Make is optional.

    make test
    make demo
    python3 -m engine changes --after 1
    python3 -m engine changes --csv
    python3 -m engine snapshot
    python3 -m engine portals
    python3 -m engine evaluate fixtures/catalogue.json
    make serve

### Multi-tenant partner delivery

    python3 -m engine partner-create pilot-erp synthetic-boq iitk-gem cppp-eprocure
    python3 -m engine tenant-register grasp-electricals pilot-erp fixtures/catalogue.json
    python3 -m engine tenant-assess grasp-electricals --provider jev
    python3 -m engine tenant-feed grasp-electricals
    python3 -m engine serve --require-auth --port 8765

Authenticated endpoints (send `Authorization: Bearer <partner-token>`):

* `GET /v1/changes?after=N` — filtered to partner-granted origins and `api_display` rights.
* `GET /v1/snapshot` — latest releases per process + `high_water_cursor`.
* `GET /v1/tenders/{publisher_id}` and `/v1/tenders/{publisher_id}/releases/{version}`.
* `GET /v1/assessments?tenant=<tenant_id>` — tenant-isolated catalogue matches.

Budgeted polling and ERP sync:

    python3 -m engine poll-once iitk-gem fixtures/notice-excerpt.txt
    python3 -m engine poll-status
    python3 -m engine erp-sync grasp-electricals --base-url http://localhost:8000 --token key:secret
    python3 -m engine extract fixtures/gepnic-notice.txt

Read `http://127.0.0.1:8765/v1/changes?after=0`, `http://127.0.0.1:8765/v1/snapshot`, `http://127.0.0.1:8765/v1/portals`, or `http://127.0.0.1:8765/v1/tenders/DEMO-001` in a second terminal. Records include a commit-order cursor, a release, its original source digest and the changed fields. Repeat the demo to check replay. The default DB is `.local/tenders.sqlite`. Supply `--db PATH` before the command to start an independent ledger. The server is a loopback-only development reader.

## What the demo proves

The first synthetic CSV asks for 24 four-pole 63 A breakers. Its amendment requests 48 at 100 A and extends the deadline. The single demo SKU ceases to match. Each source revision commits its evidence bytes and event atomically. Duplicate bytes at the same revision have no effect; conflicting bytes, gaps and ambiguous matches surface explicitly.

## Supported portal families and BOQ formats

The engine normalizes observations under `(origin, publisher_id, source_event_id)` across five procurement portal families plus the synthetic baseline:

1. **GeM (`gem`)**: Original bid notices (`parse_notice`), deadline extensions (`parse_extension`), and bid cancellations (`parse_cancellation`) with page-one eligibility clause extraction.
2. **NIC GePNIC / CPPP (`gepnic`)**: Central (`cppp-eprocure`), PSU (`bhel-gepnic`), and 30+ state eProcurement portals (`mahatenders-gepnic`, `up-etender-gepnic`, `gepnic-*`) plus OpenXML `.xlsx` BOQ workbooks (`parse_xlsx_boq`) with cell locators (`Sheet2!A3:F3`), macro rejection, and line-level diffs (`added`, `removed`, `modified`, `moved`, `duplicate_line_ids`).
3. **Open Contracting Data Standard (`ocds`)**: OCDS release JSON feeds (`assam-ocds`) with item-level specifications and eligibility criteria.
4. **Institutional Notice Boards (`notice-board`)**: Tabular HTML/text notice boards (`iitk-notice-board`), zero-cost **Agent-Reach Jina Reader** (`https://r.jina.ai/URL`) markdown captures (`parse_jina_reader_board`), and paid **Firecrawl** (`/v1/scrape`) envelopes (`parse_firecrawl_board`) with 3-tier challenger selection (`raw_http` → `jina_reader` → `firecrawl` via `compare_crawl_modes`).
5. **Paid Aggregator Feeds (`paid-feed`)**: Commercial feeds (`tender-impulse`) ingested with independent source lineage for direct-vs-paid recall, critical-change, and lag comparison (`python3 -m engine compare iitk-gem tender-impulse`).

## Run the official evidence check

Run `make official` with `curl` and Poppler's `pdftotext` installed. It downloads two historical IIT Kanpur-hosted GeM notice pairs—`GEM/2025/B/6703910` (notice + deadline extension) and `GEM/2025/B/6924530` (notice + cancellation)—ingests and replays all four documents through a temporary ledger, and removes temporary files. Offline fixtures (`fixtures/notice-excerpt.txt`, `fixtures/extension-excerpt.txt`, `fixtures/cancellation-excerpt.txt`) transcribe only the factual header fields; restricted source PDFs stay local and ephemeral. [Original notice 6703910](https://www.iitk.ac.in/data/tender/file/GeM-Bidding-8374247-19-09-25.pdf) · [Extension 6703910](https://www.iitk.ac.in/data/tender/file/extend-GeM-Bid-Finalization-6703910-30-09-25.pdf) · [Original notice 6924530](https://www.iitk.ac.in/data/tender/file/GeM-Bidding-8626545-24-11-25.pdf) · [Cancellation 6924530](https://www.iitk.ac.in/data/tender/file/GeM_Bid-Cancellation-6924530-27-11-25.pdf)

## Run the model and typed decision experiments

The default assessment is a deterministic baseline (`exact-fields`). Every model or decision-API nomination must pass exact-field validation and unique-match verification before the feed returns `spec_match`:

    # OpenRouter chat completions (OPENROUTER_API_KEY, OPENROUTER_MODEL)
    python3 -m engine assess fixtures/catalogue.json --provider openrouter

    # Google: Gemini Decision 1 via OpenRouter Decisions API (/api/alpha/decisions)
    python3 -m engine assess fixtures/catalogue.json --provider gemini-decision-1

    # TypeSafe AI Jev Decision API (OpenRouter typesafe/jev-1.14 at /api/alpha/decisions, or direct /v1/systemone with JEV_API_KEY)
    python3 -m engine assess fixtures/catalogue.json --provider jev

    # Held-out evaluation harness
    python3 -m engine evaluate fixtures/catalogue.json

## Project map

`engine/portals.py` owns the portal family registry, source rights grants, request budgets, and Firecrawl challenger helpers. `engine/sources.py` parses CSV, GeM PDFs, GePNIC tables, OpenXML `.xlsx` BOQs, OCDS JSON, Firecrawl envelopes, and paid feeds offline. `engine/ledger.py` owns `(origin, publisher_id, source_event_id)` release identity, BOQ line diffs, snapshots, rights withdrawal, signed webhooks, and direct-vs-paid source comparisons. `engine/assess.py` owns the deterministic baseline, OpenRouter / Gemini Decision 1 / Jev decision providers, eligibility citations, and evaluation harness. `engine/__main__.py` supplies the CLI and local HTTP entry points. `tests/test_engine.py` exercises all contracts offline.
