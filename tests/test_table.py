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

SERVE = """case $PRESET in
  32k)  CTX=32768   KV=f16  DEF_NMAX=4 UB=''   DEF_CACHE=7424 DRAFT_UB='' ;;
  64k)  CTX=65536   KV=f16  DEF_NMAX=4 UB=4096 DEF_CACHE=5200 DRAFT_UB=512 ;;
  256k) CTX=262144  KV=q4_0 DEF_NMAX=2 UB=4096 DEF_CACHE=5200 DRAFT_UB=512 ;;
  512k) CTX=557056  KV=q4_0 DEF_NMAX=2 UB=4096 DEF_CACHE=3150 DRAFT_UB=512 ;;
  1m)   CTX=1048576 KV=q4_0 DEF_NMAX=2 UB=2048 DEF_CACHE=500  DRAFT_UB=128 ;;
esac
"""

PRESET_TABLE = (
    "| preset | window | KV cache | MTP n-max | MoE cache on the card |\n"
    "|---|---|---|---|---|\n"
    "| `./rtx-3060/serve.sh` (32k) | 32,768 | f16 | 4 | 7,424 MiB |\n"
    "| `./rtx-3060/serve.sh 64k` | 65,536 | f16 | 4 | 5,200 MiB |\n"
    "| `./rtx-3060/serve.sh 256k` | 262,144 | q4_0 | 2 | 5,200 MiB |\n"
    "| `./rtx-3060/serve.sh 512k` | 557,056 | q4_0 | 2 | 3,150 MiB |\n"
    "| `./rtx-3060/serve.sh 1m` | 1,048,576 | q4_0 | 2 | 500 MiB |"
)


def readme_for(table_text):
    return f"# Test\n\n{table.START}\n{table_text}\n{table.END}\n"


def preset_readme_for(table_text):
    return f"# RTX\n\n{table.PSTART}\n{table_text}\n{table.PEND}\n"


class TableTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "cards").mkdir()
        self.readme = self.root / "README.md"
        (self.root / "rtx-3060").mkdir()
        self.serve = self.root / "rtx-3060" / "serve.sh"
        self.serve.write_text(SERVE, encoding="utf-8")
        self.rtx_readme = self.root / "rtx-3060" / "README.md"
        self.write_synced_presets()

    def write_card(self, text=CARD, name="test.md"):
        (self.root / "cards" / name).write_text(text, encoding="utf-8")

    def write_synced_presets(self):
        presets = table.load_presets(self.serve)
        self.rtx_readme.write_text(preset_readme_for(table.preset_table(presets)), encoding="utf-8")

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
        self.write_synced_presets()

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

    def test_check_rejects_stale_preset_table(self):
        self.write_synced_readme()
        self.rtx_readme.write_text(self.rtx_readme.read_text().replace("7,424 MiB", "7,000 MiB"))
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/README.md: preset table is out of date", str(code))

    def test_check_rejects_missing_preset_markers(self):
        self.write_synced_readme()
        self.rtx_readme.write_text("# RTX\n")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/README.md needs one pair of preset-table markers", str(code))

    def test_check_rejects_inverted_preset_markers(self):
        self.write_synced_readme()
        self.rtx_readme.write_text(f"# RTX\n{table.PEND}\n{table.PSTART}\n")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/README.md needs preset-table:start before preset-table:end", str(code))

    def test_check_rejects_missing_serve_script(self):
        self.write_synced_readme()
        self.serve.unlink()
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/serve.sh not found", str(code))

    def test_check_rejects_missing_rtx_readme(self):
        self.write_synced_readme()
        self.rtx_readme.unlink()
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/README.md not found", str(code))

    def test_missing_preset_line_reports_serve_path(self):
        self.write_synced_readme()
        self.serve.write_text("case $PRESET in\n  32k) CTX=32768 KV=f16 DEF_NMAX=4 DEF_CACHE=7424 ;;\n"
                              "  64k) CTX=65536 KV=f16 DEF_NMAX=4 DEF_CACHE=5200 ;;\nesac\n",
                              encoding="utf-8")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/serve.sh: can't find the 256k preset line", str(code))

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

    def test_load_rejects_zero_baseline(self):
        for key, value in (("baseline", "0.0"), ("mtp", "0.0")):
            self.write_card(CARD.replace(f"{key}: 60.0", f"{key}: {value}").replace(f"{key}: 90.0", f"{key}: {value}"))
            with self.assertRaises(ValueError) as cm:
                table.load(self.root / "cards" / "test.md")
            self.assertIn(f"{key} should be greater than 0", str(cm.exception))

    def test_table_rejects_zero_baseline(self):
        row = {"card": "Test GPU", "baseline": "0.0", "mtp": "90.0", "n-max": "4",
               "acceptance": "0.75", "by": "@tester", "note": "A test note."}
        with self.assertRaises(ValueError) as cm:
            table.table([row])
        self.assertIn("baseline should be greater than 0", str(cm.exception))

    def test_table_row_and_footnote(self):
        self.write_card()
        text = table.table([table.load(self.root / "cards" / "test.md")])
        self.assertTrue(text.startswith(
            "| Card | Baseline tok/s | With MTP tok/s | Gain | n-max | Acceptance | Contributor |\n"
            "|---|---|---|---|---|---|---|\n"
            "| Test GPU | 60.0 | 90.0 | 1.50x | 4 | 0.75 | @tester |"))
        self.assertIn("\\* Test GPU: A test note.", text)
        self.assertNotIn("patched llama.cpp", text)

    def test_preset_table_rows(self):
        self.assertEqual(table.preset_table(table.load_presets(self.serve)), PRESET_TABLE)

    def test_write_preserves_readme_mode(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        os.chmod(self.readme, 0o640)
        os.chmod(self.rtx_readme, 0o640)
        before = stat.S_IMODE(os.stat(self.readme).st_mode)
        before_presets = stat.S_IMODE(os.stat(self.rtx_readme).st_mode)
        code, _, _ = self.call_main([])
        self.assertEqual(code, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.readme).st_mode), before)
        self.assertEqual(stat.S_IMODE(os.stat(self.rtx_readme).st_mode), before_presets)

    def test_write_mode_updates_readme_without_leftovers(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        code, out, _ = self.call_main([])
        self.assertEqual(code, 0)
        self.assertIn("README.md: 1 card", out)
        self.assertIn("| 60.0 |", self.readme.read_text())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["README.md", "cards", "rtx-3060"])
        self.assertEqual(sorted(p.name for p in (self.root / "rtx-3060").iterdir()), ["README.md", "serve.sh"])

    def test_write_failure_leaves_both_readmes_unchanged(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        self.serve.write_text(self.serve.read_text().replace("DEF_CACHE=7424", "DEF_CACHE=7000"),
                              encoding="utf-8")
        old_readme = self.readme.read_text()
        old_rtx = self.rtx_readme.read_text()
        real = tempfile.NamedTemporaryFile
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk full")
            return real(*args, **kwargs)

        with mock.patch.object(table.tempfile, "NamedTemporaryFile", side_effect=flaky):
            code, _, _ = self.call_main([])
        self.assertIn("rtx-3060/README.md: can't write: disk full", str(code))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.readme.read_text(), old_readme)
        self.assertEqual(self.rtx_readme.read_text(), old_rtx)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["README.md", "cards", "rtx-3060"])
        self.assertEqual(sorted(p.name for p in (self.root / "rtx-3060").iterdir()), ["README.md", "serve.sh"])

    def test_replace_failure_rolls_back_first_readme(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        self.serve.write_text(self.serve.read_text().replace("DEF_CACHE=7424", "DEF_CACHE=7000"),
                              encoding="utf-8")
        old_readme = self.readme.read_text()
        old_rtx = self.rtx_readme.read_text()
        real = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(dst)
            if len(calls) == 2:
                raise OSError("replace failed")
            return real(src, dst)

        with mock.patch.object(table.os, "replace", side_effect=flaky):
            code, _, _ = self.call_main([])
        self.assertIn("rtx-3060/README.md: can't write: replace failed", str(code))
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.readme.read_text(), old_readme)
        self.assertEqual(self.rtx_readme.read_text(), old_rtx)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["README.md", "cards", "rtx-3060"])
        self.assertEqual(sorted(p.name for p in (self.root / "rtx-3060").iterdir()), ["README.md", "serve.sh"])

    def test_write_updates_preset_table_from_serve(self):
        self.write_synced_readme()
        self.serve.write_text(self.serve.read_text().replace("DEF_CACHE=7424", "DEF_CACHE=7000"),
                              encoding="utf-8")
        code, out, _ = self.call_main([])
        self.assertEqual(code, 0)
        self.assertIn("README.md: 1 card", out)
        text = self.rtx_readme.read_text(encoding="utf-8")
        self.assertIn("| `./rtx-3060/serve.sh` (32k) | 32,768 | f16 | 4 | 7,000 MiB |", text)
        self.assertNotIn("7,424 MiB", text)
        self.assertEqual(sorted(p.name for p in (self.root / "rtx-3060").iterdir()), ["README.md", "serve.sh"])
