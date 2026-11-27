import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from engine.assess import assess, model_choice
from engine.ledger import connect, feed, ingest
from engine.sources import parse_extension

F = Path(__file__).resolve().parents[1] / "fixtures"
ISSUE = (F / "01-issued.csv").read_bytes()
UPDATE = (F / "02-amended.csv").read_bytes()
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

    @patch.dict("os.environ", OPENROUTER_API_KEY="test", OPENROUTER_MODEL="test-model")
    @patch("engine.assess.urlopen")
    def test_provider_wire_format(self, opener):
        response = MagicMock()
        response.read.return_value = b'{"choices":[{"message":{"content":"{\\"sku\\":\\"demo\\"}"}}]}'
        opener.return_value.__enter__.return_value = response
        self.assertEqual(model_choice({}, []), "demo")
        request = opener.call_args.args[0]
        self.assertEqual(json.loads(request.data)["model"], "test-model")
