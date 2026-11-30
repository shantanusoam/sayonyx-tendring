import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from engine.assess import (
    assess,
    evaluate_suite,
    gemini_decision_choice,
    get_chooser,
    jev_decision_choice,
    model_choice,
)
from engine.ledger import (
    WebhookConsumer,
    build_webhook,
    compare_sources,
    connect,
    feed,
    get_tender,
    ingest,
    revoke_source,
    snapshot,
)
from engine.portals import check_budget, compare_crawl_modes, firecrawl_scrape, get_portal, jina_reader_scrape
from engine.sources import (
    build_xlsx_boq,
    parse_cancellation,
    parse_extension,
    parse_notice,
    parse_xlsx_boq,
)

F = Path(__file__).resolve().parents[1] / "fixtures"
ISSUE = (F / "01-issued.csv").read_bytes()
UPDATE = (F / "02-amended.csv").read_bytes()
NOTICE = (F / "notice-excerpt.txt").read_bytes()
EXTENSION = (F / "extension-excerpt.txt").read_bytes()
CANCELLATION = (F / "cancellation-excerpt.txt").read_bytes()
GEPNIC_NOTICE = (F / "gepnic-notice.txt").read_bytes()
GEPNIC_CORRIGENDUM = (F / "gepnic-corrigendum.txt").read_bytes()
OCDS_RELEASE = (F / "assam-ocds-release.json").read_bytes()
NOTICE_BOARD = (F / "iitk-notice-board.txt").read_bytes()
FIRECRAWL_BOARD = (F / "firecrawl-notice-board.json").read_bytes()
JINA_BOARD = (F / "jina-reader-tenderhall.txt").read_bytes()
PAID_SAMPLE = (F / "paid-feed-sample.json").read_bytes()
CAT = json.loads((F / "catalogue.json").read_text())


class Pipeline(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = connect(Path(folder.name) / "ledger.sqlite")
        self.addCleanup(self.db.close)

    def test_retry_preserves_events(self):
        for data in (ISSUE, UPDATE, ISSUE, UPDATE):
            ingest(self.db, data)
        events = feed(self.db)["events"]
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1]["changes"]["amps"], {"from": 63, "to": 100})
        stored = self.db.execute("SELECT payload FROM artifacts WHERE digest=?", (events[0]["evidence"]["sha256"],)).fetchone()
        self.assertEqual(stored[0], ISSUE)

    def test_conflict_rolls_back(self):
        ingest(self.db, ISSUE)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            ingest(self.db, ISSUE.replace(b",24,", b",25,"))
        self.assertEqual(len(feed(self.db)["events"]), 1)

    def test_out_of_order_can_recover(self):
        with self.assertRaisesRegex(ValueError, "preceding"):
            ingest(self.db, UPDATE)
        self.assertEqual(feed(self.db)["events"], [])
        ingest(self.db, ISSUE)
        ingest(self.db, UPDATE)

    def test_cursor_resume(self):
        ingest(self.db, ISSUE)
        first = feed(self.db, limit=1)
        ingest(self.db, UPDATE)
        second = feed(self.db, first["next_cursor"], 1)
        self.assertEqual(second["events"][0]["facts"]["revision"], 2)
        self.assertEqual(feed(self.db, second["next_cursor"])["events"], [])

    def test_malformed_input(self):
        with self.assertRaises(ValueError):
            ingest(self.db, ISSUE.replace(b"quantity", b"count"))

    def test_match_withdrawn_on_amendment(self):
        for data in [ISSUE, UPDATE]:
            ingest(self.db, data)
        first, second = feed(self.db)["events"]
        self.assertEqual(assess(first, CAT)["sku"], "DEMO-4P63")
        self.assertEqual(assess(second, CAT, lambda *_: "DEMO-4P63")["status"], "needs_review")
        self.assertIsNone(assess(first, CAT, lambda *_: "invented")["sku"])
        self.assertIsNone(assess(first, CAT + CAT)["sku"])

    def test_official_extension(self):
        text = (F / "extension-excerpt.txt").read_text()
        self.assertEqual(parse_extension(text)["deadline"], "2025-10-06T18:00:00+05:30")
        with self.assertRaises(ValueError):
            parse_extension(text + text)

    def test_official_notice(self):
        text = (F / "notice-excerpt.txt").read_text()
        parsed = parse_notice(text)
        self.assertEqual(parsed["tender"], "GEM/2025/B/6703910")
        self.assertEqual(parsed["dated"], "2025-09-19")
        self.assertEqual(parsed["deadline"], "2025-09-29T18:00:00+05:30")
        with self.assertRaises(ValueError):
            parse_notice(text + text)

    def test_official_cancellation(self):
        text = (F / "cancellation-excerpt.txt").read_text()
        parsed = parse_cancellation(text)
        self.assertEqual(parsed["tender"], "GEM/2025/B/6924530")
        self.assertEqual(parsed["status"], "cancelled")
        self.assertEqual(parsed["deadline"], "2025-12-04T18:00:00+05:30")
        ingest(self.db, CANCELLATION)
        event = feed(self.db)["events"][0]
        self.assertEqual(assess(event, CAT)["status"], "withdrawn_cancelled")

    def test_real_release_pair_replay(self):
        for data in (NOTICE, EXTENSION, NOTICE, EXTENSION):
            ingest(self.db, data)
        events = feed(self.db)["events"]
        processes = {
            (e["evidence"]["origin"], e["evidence"]["publisher_id"])
            for e in events
        }
        self.assertEqual(processes, {("iitk-gem", "GEM/2025/B/6703910")})
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["evidence"]["source_event_id"], "2025-09-19")
        self.assertEqual(events[0]["evidence"]["locator"], "page 1: Bid End Date/Time")
        self.assertEqual(events[0]["evidence"]["artifact_type"], "text/plain")
        self.assertEqual(events[1]["evidence"]["source_event_id"], "2025-09-29T22:30:27+05:30")
        self.assertEqual(events[1]["evidence"]["locator"], "page 1: Modified On")
        self.assertEqual(
            events[1]["changes"],
            {"deadline": {"from": "2025-09-29T18:00:00+05:30", "to": "2025-10-06T18:00:00+05:30"}},
        )
        self.assertEqual(assess(events[1], CAT)["status"], "needs_review")
        self.assertIsNone(assess(events[1], CAT)["sku"])

    def test_partial_observation_without_prior_deadline(self):
        ingest(self.db, EXTENSION)
        events = feed(self.db)["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["changes"],
            {"deadline": {"from": None, "to": "2025-10-06T18:00:00+05:30"}},
        )
        with self.assertRaisesRegex(ValueError, "preceding"):
            ingest(self.db, NOTICE)

    def test_xlsx_boq_adapter_and_line_diffs(self):
        wb1 = build_xlsx_boq(
            tender="CPWD-2026-BOQ-1",
            revision=1,
            deadline="2026-12-10T18:00:00+05:30",
            eligibility="OEM Authorization Certificate required",
            lines=[
                {"row": 3, "line_id": "L1", "item": "breaker", "quantity": 24, "unit": "nos", "poles": 4, "amps": 63},
                {"row": 4, "line_id": "L2", "item": "isolator", "quantity": 10, "unit": "nos", "poles": 2, "amps": 40},
            ],
        )
        wb2 = build_xlsx_boq(
            tender="CPWD-2026-BOQ-1",
            revision=2,
            deadline="2026-12-15T18:00:00+05:30",
            eligibility="OEM Authorization Certificate required",
            lines=[
                {"row": 5, "line_id": "L1", "item": "breaker", "quantity": 48, "unit": "nos", "poles": 4, "amps": 100},
                {"row": 6, "line_id": "L3", "item": "contactor", "quantity": 12, "unit": "nos", "poles": 3, "amps": 32},
                {"row": 7, "line_id": "L3", "item": "contactor", "quantity": 12, "unit": "nos", "poles": 3, "amps": 32},
            ],
        )
        ingest(self.db, wb1)
        ingest(self.db, wb2)
        ev1, ev2 = feed(self.db)["events"]
        res1 = assess(ev1, CAT)
        self.assertEqual(res1["sku"], "DEMO-4P63")
        self.assertEqual(res1["line_matches"][0]["cell"], "Sheet2!A3:F3")
        self.assertEqual(res1["eligibility_checks"][0]["clause"], "oem_authorization_required")
        line_changes = ev2["changes"]["lines"]
        self.assertEqual(line_changes["added"], ["L3"])
        self.assertEqual(line_changes["removed"], ["L2"])
        self.assertEqual(line_changes["moved"]["L1"], {"from": "Sheet2!A3:F3", "to": "Sheet2!A5:F5"})
        self.assertEqual(line_changes["modified"]["L1"]["amps"], {"from": 63, "to": 100})
        self.assertEqual(line_changes["duplicate_line_ids"], ["L3"])

        macro_wb = build_xlsx_boq(
            tender="CPWD-MACRO",
            revision=1,
            deadline="2026-12-10T18:00:00+05:30",
            lines=[{"row": 3, "line_id": "L1", "item": "breaker", "quantity": 24, "unit": "nos", "poles": 4, "amps": 63}],
            include_macro=True,
        )
        with self.assertRaisesRegex(ValueError, "Macro-enabled"):
            parse_xlsx_boq(macro_wb)

    def test_multi_portal_families_and_eligibility(self):
        ingest(self.db, GEPNIC_NOTICE)
        ingest(self.db, GEPNIC_CORRIGENDUM)
        ingest(self.db, OCDS_RELEASE)
        ingest(self.db, NOTICE_BOARD)
        events = feed(self.db)["events"]
        self.assertEqual(len(events), 4)
        gepnic_r1, gepnic_r2, ocds_ev, board_ev = events
        self.assertEqual(gepnic_r1["evidence"]["origin"], "cppp-eprocure")
        self.assertEqual(assess(gepnic_r1, CAT)["sku"], "DEMO-4P63")
        self.assertEqual(assess(gepnic_r2, CAT)["status"], "needs_review")
        self.assertEqual(ocds_ev["evidence"]["origin"], "assam-ocds")
        self.assertEqual(assess(ocds_ev, CAT)["sku"], "DEMO-4P63")
        self.assertEqual(len(assess(ocds_ev, CAT)["eligibility_checks"]), 1)
        self.assertEqual(board_ev["evidence"]["origin"], "iitk-notice-board")

    def test_snapshot_webhooks_and_rights_withdrawal(self):
        ingest(self.db, GEPNIC_NOTICE)
        ingest(self.db, OCDS_RELEASE)
        snap = snapshot(self.db)
        self.assertEqual(snap["high_water_cursor"], 2)
        self.assertEqual(len(snap["records"]), 2)

        consumer = WebhookConsumer(secret="pilot-secret")
        consumer.load_snapshot(snap)
        ingest(self.db, GEPNIC_CORRIGENDUM)
        ev3 = feed(self.db, after=snap["high_water_cursor"])["events"][0]
        wh = build_webhook(ev3, "pilot-secret")
        self.assertEqual(consumer.receive_webhook(wh["payload"], wh["signature"], self.db), "applied")
        self.assertEqual(consumer.receive_webhook(wh["payload"], wh["signature"], self.db), "duplicate")
        self.assertEqual(consumer.opportunities[("cppp-eprocure", "2026_CPWD_810001_1")]["revision"], 2)

        revoke_source(self.db, "cppp-eprocure")
        filtered = feed(self.db)["events"]
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["evidence"]["origin"], "assam-ocds")
        with self.assertRaises(KeyError):
            get_tender(self.db, "2026_CPWD_810001_1")

    def test_direct_vs_paid_comparison_and_budgets(self):
        ingest(self.db, NOTICE)
        ingest(self.db, EXTENSION)
        ingest(self.db, CANCELLATION)
        ingest(self.db, PAID_SAMPLE)
        report = compare_sources(
            self.db,
            "iitk-gem",
            "tender-impulse",
            manifest=["GEM/2025/B/6703910", "GEM/2025/B/6924530"],
        )
        self.assertEqual(report["direct_recall"], 1.0)
        self.assertEqual(report["paid_recall"], 0.5)
        self.assertEqual(report["missed_by_paid"], ["GEM/2025/B/6924530"])
        self.assertEqual(report["critical_changes_captured"]["iitk-gem"], 1)
        self.assertEqual(report["median_lag_seconds"]["tender-impulse"], 4565.0)
        budget = check_budget("iitk-gem", 10)
        self.assertEqual(budget["remaining_requests"], 229)
        with self.assertRaisesRegex(ValueError, "budget exhausted"):
            check_budget("iitk-gem", 240)
        self.assertEqual(get_portal("gepnic-wbtenders")["family"], "gepnic")

    def test_evaluation_harness(self):
        baseline_report = evaluate_suite(CAT)
        self.assertTrue(baseline_report["all_passed_after_verification"])
        self.assertEqual(baseline_report["verified_matches"], 1)
        self.assertEqual(baseline_report["abstentions"], 4)
        self.assertEqual(baseline_report["incorrect_confident_matches_blocked"], 0)

        hallucinating_report = evaluate_suite(
            CAT,
            chooser=lambda *_: "DEMO-4P63",
            model_version="hallucinating-stub",
            cost_per_call=0.001,
        )
        self.assertTrue(hallucinating_report["all_passed_after_verification"])
        self.assertEqual(hallucinating_report["incorrect_confident_matches_blocked"], 2)
        self.assertEqual(hallucinating_report["estimated_cost_usd"], 0.003)

    @patch.dict("os.environ", OPENROUTER_API_KEY="test", OPENROUTER_MODEL="test-model")
    @patch("engine.assess.urlopen")
    def test_provider_wire_format(self, opener):
        response = MagicMock()
        response.read.return_value = b'{"choices":[{"message":{"content":"{\\"sku\\":\\"demo\\"}"}}]}'
        opener.return_value.__enter__.return_value = response
        self.assertEqual(model_choice({}, []), "demo")
        request = opener.call_args.args[0]
        self.assertEqual(json.loads(request.data)["model"], "test-model")

    @patch.dict("os.environ", OPENROUTER_API_KEY="test-or-key")
    @patch("engine.assess.urlopen")
    def test_gemini_decision_1_openrouter_wire_format(self, opener):
        response = MagicMock()
        response.read.return_value = json.dumps({
            "id": "gen-dec-1",
            "model": "google/gemini-decision-1",
            "provider": "Google AI Studio",
            "answers": {
                "sku": {
                    "type": "choice",
                    "choice": "DEMO-4P63",
                    "probabilities": {"DEMO-4P63": 0.99, "NONE": 0.01},
                    "confidence": 0.99,
                },
                "exact_fit": {"type": "noul", "noul": 0.98, "confidence": 0.98},
            },
        }).encode()
        opener.return_value.__enter__.return_value = response
        chooser, method = get_chooser("gemini-decision-1")
        self.assertEqual(method, "verified-gemini-decision-1")
        choice = chooser({"item": "breaker", "poles": 4, "amps": 63}, CAT)
        self.assertEqual(choice, "DEMO-4P63")
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "https://openrouter.ai/api/alpha/decisions")
        sent = json.loads(request.data)
        self.assertEqual(sent["model"], "google/gemini-decision-1")
        self.assertEqual(sent["questions"]["sku"]["type"], "choice")
        self.assertEqual(sent["questions"]["exact_fit"]["type"], "noul")

        response.read.return_value = json.dumps({
            "answers": {
                "sku": {"type": "choice", "choice": "DEMO-4P63"},
                "exact_fit": {"type": "noul", "noul": 0.05},
            },
        }).encode()
        self.assertIsNone(gemini_decision_choice({"item": "breaker", "poles": 4, "amps": 100}, CAT))

        response.read.return_value = json.dumps({
            "answers": {
                "sku": {"type": "refusal"},
                "exact_fit": {"type": "noul", "noul": 0.99},
            },
        }).encode()
        self.assertIsNone(gemini_decision_choice({"item": "breaker", "poles": 4, "amps": 63}, CAT))

    @patch.dict("os.environ", JEV_API_KEY="jv_live_test")
    @patch("engine.assess.urlopen")
    def test_jev_decision_wire_format(self, opener):
        response = MagicMock()
        response.read.return_value = json.dumps({
            "answers": {
                "sku": {"type": "choice", "value": "DEMO-4P63"},
                "exact_fit": {"type": "truth", "value": True, "probability": 0.98},
            }
        }).encode()
        opener.return_value.__enter__.return_value = response
        chooser, method = get_chooser("jev")
        self.assertEqual(method, "verified-jev-decision")
        self.assertEqual(chooser({"item": "breaker", "poles": 4, "amps": 63}, CAT), "DEMO-4P63")
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.typesafe.ai/v1/systemone")
        sent = json.loads(request.data)
        self.assertEqual(sent["model"], "decisionnode-1.0")
        self.assertEqual(sent["questions"]["exact_fit"]["type"], "truth")

    @patch.dict("os.environ", FIRECRAWL_API_KEY="fc-test-key")
    @patch("engine.portals.urlopen")
    def test_firecrawl_adapter_and_challenger_comparison(self, opener):
        response = MagicMock()
        response.read.return_value = FIRECRAWL_BOARD
        opener.return_value.__enter__.return_value = response
        scraped = firecrawl_scrape("https://www.iitk.ac.in/tenders-notice")
        self.assertTrue(scraped["success"])
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.firecrawl.dev/v1/scrape")

        ingest(self.db, FIRECRAWL_BOARD)
        ev = feed(self.db)["events"][0]
        self.assertEqual(ev["evidence"]["artifact_type"], "application/json+firecrawl")
        self.assertEqual(ev["evidence"]["publisher_id"], "IITK/EE/2026-27/19")
        self.assertEqual(len(ev["facts"]["attachment_links"]), 1)

        both_pass = compare_crawl_modes(
            {"discovered_ids": ["N1", "N2"], "missing_download_links": 0, "corrupted_tables": 0, "latency_ms": 120, "cost_usd": 0.0},
            {"discovered_ids": ["N1", "N2"], "missing_download_links": 0, "corrupted_tables": 0, "latency_ms": 950, "cost_usd": 0.01},
            expected_ids=["N1", "N2"],
        )
        self.assertEqual(both_pass["selected_adapter"], "raw_http")

        raw_corrupted = compare_crawl_modes(
            {"discovered_ids": ["N1"], "missing_download_links": 1, "corrupted_tables": 1, "latency_ms": 120, "cost_usd": 0.0},
            {"discovered_ids": ["N1", "N2"], "missing_download_links": 0, "corrupted_tables": 0, "latency_ms": 950, "cost_usd": 0.01},
            expected_ids=["N1", "N2"],
        )
        self.assertEqual(raw_corrupted["selected_adapter"], "firecrawl")

        jina_preferred = compare_crawl_modes(
            {"discovered_ids": ["N1"], "missing_download_links": 1, "corrupted_tables": 1, "latency_ms": 120, "cost_usd": 0.0},
            {"discovered_ids": ["N1", "N2"], "missing_download_links": 0, "corrupted_tables": 0, "latency_ms": 950, "cost_usd": 0.01},
            expected_ids=["N1", "N2"],
            jina_trial={"discovered_ids": ["N1", "N2"], "missing_download_links": 0, "corrupted_tables": 0, "latency_ms": 380, "cost_usd": 0.0, "local_browser_ram_mb": 0},
        )
        self.assertEqual(jina_preferred["selected_adapter"], "jina_reader")

        ingest(self.db, JINA_BOARD)
        jina_ev = [e for e in feed(self.db)["events"] if e["evidence"]["artifact_type"] == "text/markdown+jina"][0]
        self.assertEqual(jina_ev["evidence"]["publisher_id"], "85/EE/Elect/2026-27")
        self.assertEqual(jina_ev["facts"]["estimated_cost_inr"], 348304)
        self.assertEqual(jina_ev["facts"]["deadline"], "2026-12-04T15:30:00+05:30")


class PartnerAndErp(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = connect(Path(folder.name) / "ledger.sqlite")
        self.addCleanup(self.db.close)

    def test_partner_auth_and_tenant_isolation(self):
        import json as json_lib
        from engine.ledger import (
            assess_tenant,
            authenticate_partner,
            create_partner,
            register_tenant,
            tenant_feed,
        )

        ingest(self.db, ISSUE)
        ingest(self.db, UPDATE)
        ingest(self.db, NOTICE)
        ingest(self.db, GEPNIC_NOTICE)
        ingest(self.db, OCDS_RELEASE)

        partner = create_partner(self.db, "pilot-erp", ["synthetic-boq", "iitk-gem"])
        token = partner["token"]
        scope = authenticate_partner(self.db, f"Bearer {token}")
        self.assertEqual(scope["partner_id"], "pilot-erp")

        scoped_feed = feed(self.db, origins=scope["origins"])["events"]
        self.assertEqual({e["evidence"]["origin"] for e in scoped_feed}, {"synthetic-boq", "iitk-gem"})

        with self.assertRaises(PermissionError):
            authenticate_partner(self.db, "Bearer invalid-token")

        register_tenant(self.db, "grasp-electricals", "pilot-erp", CAT)
        results = assess_tenant(self.db, "grasp-electricals")
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0]["sku"], "DEMO-4P63")
        self.assertEqual(results[1]["status"], "needs_review")
        self.assertEqual(results[2]["sku"], None)
        self.assertIsNone(self.db.execute(
            "SELECT 1 FROM tenant_assessments WHERE tenant_id='grasp-electricals' AND origin='assam-ocds'"
        ).fetchone())
        tf = tenant_feed(self.db, "grasp-electricals")
        self.assertEqual(len(tf["events"]), 3)

        other_partner = create_partner(self.db, "other-erp", ["synthetic-boq"])
        register_tenant(self.db, "other-supplier", "other-erp", CAT)
        other_results = assess_tenant(self.db, "other-supplier")
        self.assertEqual(len(other_results), 2)

    def test_budget_tracking_and_working_days(self):
        from datetime import datetime
        from engine.ledger import consume_budget, poll_source

        saturday = datetime.fromisoformat("2026-11-28T10:00:00+05:30")
        with self.assertRaisesRegex(ValueError, "working days"):
            consume_budget(self.db, "tender-impulse", now=saturday)
        monday = datetime.fromisoformat("2026-11-30T10:00:00+05:30")
        res = consume_budget(self.db, "tender-impulse", now=monday)
        self.assertEqual(res["used_today"], 1)

        for _ in range(10):
            consume_budget(self.db, "iitk-gem", now=monday)
        self.assertEqual(
            self.db.execute("SELECT requests FROM budget_usage WHERE origin='iitk-gem'").fetchone()["requests"],
            10,
        )

        ingest(self.db, PAID_SAMPLE)
        poll = poll_source(self.db, "iitk-gem", lambda: NOTICE)
        self.assertGreater(poll["cursor"], 0)

    def test_grounded_extraction_verifier(self):
        from engine.assess import verify_extracted_fields

        source = Path(F / "gepnic-notice.txt").read_text()
        extracted = {
            "tender_id": "2026_CPWD_810001_1",
            "emd_inr": 50000,
            "amps": 63,
            "deadline": "2026-11-15T18:00:00+05:30",
            "hallucinated_quantity": 9999,
        }
        verified, unverified = verify_extracted_fields(extracted, source)
        self.assertEqual(verified["tender_id"], "2026_CPWD_810001_1")
        self.assertEqual(verified["emd_inr"], 50000)
        self.assertEqual(verified["amps"], 63)
        self.assertIsNone(verified["hallucinated_quantity"])
        self.assertEqual(unverified, ["hallucinated_quantity"])

    def test_erpnext_connector_contract(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from engine.erp import ErpNextConnector

        state = {"next_id": 1, "opps": {}}

        class FakeFrappeHandler(BaseHTTPRequestHandler):
            def _json(self, payload, status=200):
                raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if "custom_sayonyx_process_id" in self.path:
                    matches = list(state["opps"].values())
                    self._json({"data": matches})
                else:
                    self._json({"data": []})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length))["data"]
                name = f"OPP-{state['next_id']:04d}"
                state["next_id"] += 1
                record = {
                    "name": name,
                    "opportunity_owner": "sales@example.com",
                    "sales_stage": "Prospecting",
                    "notes": "ERP-owned note",
                    **payload,
                }
                state["opps"][name] = record
                self._json({"data": record})

            def do_PUT(self):
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length))["data"]
                name = self.path.rsplit("/", 1)[-1]
                state["opps"][name].update(payload)
                self._json({"data": state["opps"][name]})

        server = HTTPServer(("127.0.0.1", 0), FakeFrappeHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        ingest(self.db, ISSUE)
        ev = feed(self.db)["events"][0]
        client = ErpNextConnector(f"http://127.0.0.1:{server.server_port}", "key:secret")
        res1 = client.sync_event(ev, {"status": "spec_match", "sku": "DEMO-4P63"}, "grasp-electricals")
        self.assertEqual(res1["action"], "created")
        res2 = client.sync_event(ev, {"status": "spec_match", "sku": "DEMO-4P63"}, "grasp-electricals")
        self.assertEqual(res2["action"], "stale")
        self.assertEqual(len(state["opps"]), 1)

        ingest(self.db, UPDATE)
        ev2 = feed(self.db, after=ev["cursor"])["events"][0]
        res3 = client.sync_event(ev2, {"status": "needs_review", "sku": None}, "grasp-electricals")
        self.assertEqual(res3["action"], "updated")
        stored = next(iter(state["opps"].values()))
        self.assertEqual(stored["custom_sayonyx_revision"], 2)
        self.assertEqual(stored["custom_sayonyx_review_required"], 1)
        self.assertIsNone(stored["custom_sayonyx_sku"])
        self.assertEqual(stored["opportunity_owner"], "sales@example.com")
        self.assertEqual(stored["sales_stage"], "Prospecting")
        self.assertEqual(stored["notes"], "ERP-owned note")


class CompetitorAndPrediction(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = connect(Path(folder.name) / "ledger.sqlite")
        self.addCleanup(self.db.close)

    def test_historical_award_and_company_enrichment(self):
        from engine.companies import competitor_intel, ingest_companies, list_companies
        from engine.sources import parse_gem_award

        award_text = (F / "gem-award-excerpt.txt").read_text()
        parsed = parse_gem_award(award_text)
        self.assertEqual(parsed["publisher_id"], "GEM/2025/B/6500001")
        self.assertEqual(len(parsed["facts"]["bidders"]), 4)
        self.assertEqual(parsed["facts"]["bidders"][0]["rank"], "L1")

        ingest(self.db, award_text.encode())
        ingest(self.db, (F / "gepnic-award.json").read_bytes())
        company_result = ingest_companies(self.db, (F / "companies-gov-financials.json").read_bytes())
        self.assertEqual(company_result["ingested_companies"], 5)

        companies = list_companies(self.db)
        self.assertGreaterEqual(len(companies), 5)
        shreeji = [c for c in companies if c["legal_name"] == "Shreeji Electricals"][0]
        self.assertEqual(shreeji["avg_annual_turnover_lakhs"], 450)
        self.assertEqual(shreeji["msme_tier"], "Small")

        intel = competitor_intel(self.db, item="breaker")
        self.assertEqual(intel["historical_bids_analyzed"], 2)
        self.assertEqual(len(intel["competitors"]), 5)
        self.assertEqual(intel["competitors"][0]["l1_wins"], 1)
        self.assertGreaterEqual(len(intel["common_disqualification_reasons"]), 2)

    def test_predict_tender_competition(self):
        from engine.companies import ingest_companies
        from engine.predict import predict_tender_competition

        ingest(self.db, ISSUE)
        ingest(self.db, (F / "gem-award-excerpt.txt").read_bytes())
        ingest(self.db, (F / "gepnic-award.json").read_bytes())
        ingest_companies(self.db, (F / "companies-gov-financials.json").read_bytes())

        result = predict_tender_competition(self.db, "DEMO-001")
        self.assertEqual(result["target_tender"]["publisher_id"], "DEMO-001")
        self.assertEqual(result["target_tender"]["quantity"], 24)
        self.assertEqual(result["historical_bids_analyzed"], 2)
        self.assertGreaterEqual(len(result["predicted_applicants"]), 4)
        top_applicant = result["predicted_applicants"][0]
        self.assertGreater(top_applicant["p_apply"], 0)
        self.assertGreater(top_applicant["technical_qualification_probability"], 0)
        self.assertIn("avg_annual_turnover", top_applicant["financials_lakhs"])

        price = result["price_prediction"]
        self.assertGreater(price["predicted_l1_unit_inr"], 0)
        self.assertAlmostEqual(price["projected_l1_total_inr"], price["predicted_l1_unit_inr"] * 24)
        self.assertAlmostEqual(price["mse_l1_plus_15_ceiling_unit_inr"], price["predicted_l1_unit_inr"] * 1.15, places=2)
        self.assertAlmostEqual(price["mii_l1_plus_20_ceiling_unit_inr"], price["predicted_l1_unit_inr"] * 1.20, places=2)
        self.assertIsNotNone(price["recommended_winning_unit_quote_inr"])
        self.assertTrue(len(result["preparation_playbook"]["technical_document_checklist"]) > 0)


class ProductDiscovery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = connect(Path(folder.name) / "ledger.sqlite")
        self.addCleanup(self.db.close)

    def test_csv_product_upload_and_tender_discovery(self):
        from engine.discovery import run_product_pipeline

        ingest(self.db, ISSUE)
        ingest(self.db, UPDATE)
        ingest(self.db, (F / "gem-award-excerpt.txt").read_bytes())
        ingest(self.db, (F / "gepnic-award.json").read_bytes())
        from engine.companies import ingest_companies
        ingest_companies(self.db, (F / "companies-gov-financials.json").read_bytes())

        raw = (F / "products-upload.csv").read_bytes()
        result = run_product_pipeline(self.db, "test-supplier", "test-partner", raw, use_ai=False)
        self.assertEqual(result["products_uploaded"], 10)
        self.assertEqual(result["products_normalized"], 10)
        self.assertGreater(result["tenders_matched"], 0)
        self.assertIn("DEMO-001", [m["tender"] for m in result["matches"]])
        self.assertIn("GRASP-4P63", [m["product_sku"] for m in result["matches"]])

    def test_xlsx_product_upload(self):
        from engine.discovery import _xlsx_to_products
        from engine.sources import build_xlsx_boq

        raw = build_xlsx_boq(
            tender="TEST-BOQ",
            revision=1,
            deadline="2026-12-10T18:00:00+05:30",
            lines=[{"row": 3, "line_id": "L1", "item": "breaker", "quantity": 24, "unit": "nos", "poles": 4, "amps": 63}],
        )
        products = _xlsx_to_products(raw)
        self.assertGreater(len(products), 0)
        items = [p["item"] for p in products]
        self.assertIn("breaker", items)


class Onboarding(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = connect(Path(folder.name) / "ledger.sqlite")
        self.addCleanup(self.db.close)

    def test_gstin_decoding(self):
        from engine.companies import decode_gstin

        info = decode_gstin("24AABFS5678M1ZQ")
        self.assertTrue(info["valid_format"])
        self.assertEqual(info["registered_state"], "Gujarat")
        self.assertEqual(info["pan"], "AABFS5678M")
        self.assertEqual(info["entity_constitution"], "Partnership Firm / LLP")
        info2 = decode_gstin("27AAACV1234K1ZP")
        self.assertEqual(info2["registered_state"], "Maharashtra")
        self.assertEqual(info2["entity_constitution"], "Company")
        self.assertFalse(decode_gstin("INVALID")["valid_format"])

    def test_freeform_product_spec_extraction(self):
        from engine.discovery import parse_freeform_products, _parse_product_row

        products = parse_freeform_products("Schneider 4P 63A MCCB @ Rs 850\nL&T 2-Pole 40A Isolator Rs 320")
        self.assertEqual(len(products), 2)
        self.assertEqual(products[0]["item"], "breaker")
        self.assertEqual(products[0]["poles"], 4)
        self.assertEqual(products[0]["amps"], 63)
        self.assertEqual(products[0]["brand"], "Schneider")
        self.assertEqual(products[0]["unit_price_inr"], 850.0)
        self.assertEqual(products[1]["item"], "isolator")
        self.assertEqual(products[1]["poles"], 2)
        self.assertEqual(products[1]["amps"], 40)

    def test_onboard_customer_end_to_end(self):
        from engine.discovery import onboard_customer

        ingest(self.db, ISSUE)
        ingest(self.db, UPDATE)
        ingest(self.db, (F / "gem-award-excerpt.txt").read_bytes())
        ingest(self.db, (F / "gepnic-award.json").read_bytes())

        result = onboard_customer(
            self.db,
            "Grasp Electricals",
            gstin="24AABFS5678M1ZQ",
            starter_pack="electrical-switchgear",
        )
        self.assertEqual(result["tenant_id"], "grasp-electricals")
        self.assertEqual(result["gstin_info"]["registered_state"], "Gujarat")
        self.assertEqual(result["input_mode"], "starter_pack:electrical-switchgear")
        self.assertGreater(result["tenders_matched"], 0)
        self.assertIn("DEMO-001", [m["tender"] for m in result["matches"]])
        self.assertGreater(len(result["products_normalized"]), 0)
        self.assertIn("breaker", [p["item"] for p in result["products_normalized"]])
