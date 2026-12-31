import contextlib
import io
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import table

CARD = """---
card: Test GPU
baseline: 60.0
mtp: 90.0
n-max: 4
acceptance: 0.75
by: "@tester"
---
A test note.
"""


def readme_for(table_text):
    return f"# Test\n\n{table.START}\n{table_text}\n{table.END}\n"


class TableTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "cards").mkdir()
        self.readme = self.root / "README.md"

    def write_card(self, text=CARD, name="test.md"):
        (self.root / "cards" / name).write_text(text, encoding="utf-8")

    def call_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(table, "ROOT", self.root), \
             mock.patch.object(table, "README", self.readme), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                table.main(argv)
            except SystemExit as e:
                return e.code, out.getvalue(), err.getvalue()
        return 0, out.getvalue(), err.getvalue()

    def write_synced_readme(self):
        self.write_card()
        rows = [table.load(self.root / "cards" / "test.md")]
        self.readme.write_text(readme_for(table.table(rows)), encoding="utf-8")

    def test_check_ok(self):
        self.write_synced_readme()
        code, out, _ = self.call_main(["--check"])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "1 card, all good")

    def test_check_rejects_stale_table(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        code, _, _ = self.call_main(["--check"])
        self.assertIn("out of date", str(code))
        self.assertIn("| 61.0 |", self.readme.read_text())

    def test_check_rejects_missing_readme(self):
        self.write_card()
        code, _, _ = self.call_main(["--check"])
        self.assertIn("README.md not found", str(code))

    def test_check_rejects_missing_markers(self):
        self.write_card()
        self.readme.write_text("# No markers\n")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("speed-table markers", str(code))

    def test_check_rejects_inverted_markers(self):
        self.write_card()
        self.readme.write_text(f"# Test\n{table.END}\n{table.START}\n")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("speed-table:start before speed-table:end", str(code))

    def test_check_rejects_zero_cards(self):
        self.readme.write_text("# Test\n")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("no card files", str(code))

    def test_write_rejects_inverted_markers(self):
        self.write_card()
        text = f"# Test\n{table.END}\n{table.START}\n"
        self.readme.write_text(text)
        code, _, _ = self.call_main([])
        self.assertIn("speed-table:start before speed-table:end", str(code))
        self.assertEqual(self.readme.read_text(), text)

    def test_load_rejects_build_key(self):
        self.write_card(CARD.replace("by:", "build: stock\nby:"))
        with self.assertRaises(ValueError) as cm:
            table.load(self.root / "cards" / "test.md")
        self.assertIn("unknown line", str(cm.exception))

    def test_table_row_and_footnote(self):
        self.write_card()
        text = table.table([table.load(self.root / "cards" / "test.md")])
        self.assertTrue(text.startswith(
            "| Card | Baseline tok/s | With MTP tok/s | n-max | Acceptance | Contributor |\n"
            "|---|---|---|---|---|---|\n"
            "| Test GPU | 60.0 | 90.0 | 4 | 0.75 | @tester |"))
        self.assertIn("\\* Test GPU: A test note.", text)
        self.assertNotIn("patched llama.cpp", text)

    def test_write_preserves_readme_mode(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        os.chmod(self.readme, 0o640)
        before = stat.S_IMODE(os.stat(self.readme).st_mode)
        code, _, _ = self.call_main([])
        self.assertEqual(code, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.readme).st_mode), before)

    def test_write_mode_updates_readme_without_leftovers(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        code, out, _ = self.call_main([])
        self.assertEqual(code, 0)
        self.assertIn("README.md: 1 card", out)
        self.assertIn("| 60.0 |", self.readme.read_text())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["README.md", "cards"])
