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
