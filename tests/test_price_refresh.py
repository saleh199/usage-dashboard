import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors import _pricing  # noqa: E402

BUNDLED = _pricing.PRICING_FILE


class SavedFileCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.saved = Path(tmp.name) / "usage-saver" / "pricing.json"
        p = mock.patch.dict(os.environ, {"USAGE_SAVER_PRICING": str(self.saved)})
        p.start()
        self.addCleanup(p.stop)


class ActiveFileTests(SavedFileCase):
    def save(self, fetched, text=None):
        data = json.loads(BUNDLED.read_text())
        data["_fetched"] = fetched
        data["models"]["claude-opus-5-5"]["output"] = 99
        self.saved.parent.mkdir(parents=True, exist_ok=True)
        self.saved.write_text(text if text is not None else json.dumps(data))

    def output_rate(self):
        return _pricing.table()["models"]["claude-opus-5-5"]["output"]

    def test_no_saved_file_uses_bundled(self):
        self.assertEqual((_pricing.active_file(), self.output_rate()), (BUNDLED, 20))

    def test_newer_saved_file_wins(self):
        self.save("2999-01-01")
        self.assertEqual((_pricing.active_file(), self.output_rate()), (self.saved, 99))

    def test_same_date_saved_file_wins(self):
        self.save(json.loads(BUNDLED.read_text())["_fetched"])
        self.assertEqual(self.output_rate(), 99)

    def test_older_saved_file_loses(self):
        self.save("2000-01-01")
        self.assertEqual(self.output_rate(), 20)

    def test_corrupt_saved_file_falls_back(self):
        for text in ("{not json", "[]", '{"_fetched": "2999-01-01"}'):
            self.save("x", text)
            self.assertEqual(self.output_rate(), 20, text)
