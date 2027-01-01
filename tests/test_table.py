import contextlib
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import presets
import table

ROOT = Path(__file__).resolve().parent.parent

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
        self.presets_file = self.root / "rtx-3060" / "presets.conf"
        self.presets_file.write_text((ROOT / "rtx-3060" / "presets.conf").read_text(encoding="utf-8"),
                                     encoding="utf-8")
        self.rtx_readme = self.root / "rtx-3060" / "README.md"
        self.write_synced_presets()

    def write_card(self, text=CARD, name="test.md"):
        (self.root / "cards" / name).write_text(text, encoding="utf-8")

    def write_synced_presets(self):
        rows = table.load_presets(self.presets_file)
        self.rtx_readme.write_text(preset_readme_for(table.preset_table(rows)), encoding="utf-8")

    def change_default_cache(self):
        data = presets.load_presets(self.presets_file)
        old = data[0]["cache"]
        new = old - 424
        lines = self.presets_file.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if line.strip() and not line.lstrip().startswith("#"):
                parts = line.split()
                if parts[0] == data[0]["name"]:
                    parts[5] = str(new)
                    lines[i] = " ".join(parts)
                    break
        self.presets_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return old, new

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

    def test_repo_docs_and_gitignore_are_current(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        rtx_readme = (ROOT / "rtx-3060" / "README.md").read_text(encoding="utf-8")
        docs = readme + "\n" + rtx_readme
        self.assertIn("free_vram_mib", readme)
        self.assertNotIn("cache, flags", readme)
        for text in ("--probe-timeout", "Python 3.7+"):
            self.assertIn(text, docs)
        contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("--preset PRESET", contributing)
        self.assertIn("QWEN4_PRESETS_FILE", contributing)
        r = subprocess.run([sys.executable, str(ROOT / "table.py"), "--check"], cwd=str(ROOT),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        if shutil.which("git") and (ROOT / ".git").exists():
            for name in ("paired.json", "model.part", "model.part.0", "model.gguf.verified"):
                g = subprocess.run(["git", "check-ignore", "-q", name], cwd=str(ROOT))
                self.assertEqual(g.returncode, 0, name)

    def test_check_accepts_placeholder_and_rejects_stale_contributing_preset(self):
        self.write_synced_readme()
        contributing = self.root / "CONTRIBUTING.md"
        contributing.write_text("Run ./rtx-3060/serve.sh --preset PRESET\n", encoding="utf-8")
        code, _, err = self.call_main(["--check"])
        self.assertEqual(code, 0, err)
        contributing.write_text("Run ./rtx-3060/serve.sh --preset stale\n", encoding="utf-8")
        code, _, err = self.call_main(["--check"])
        self.assertEqual(code, 1)
        self.assertIn("CONTRIBUTING.md", err)
        self.assertIn("stale", err)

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
        old = presets.default(presets.load_presets(self.presets_file))["cache"]
        self.rtx_readme.write_text(self.rtx_readme.read_text().replace(
            f"{old:,} MiB", f"{old - 424:,} MiB"))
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

    def test_check_rejects_missing_preset_file(self):
        self.write_synced_readme()
        self.presets_file.unlink()
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/presets.conf not found", str(code))

    def test_check_rejects_missing_rtx_readme(self):
        self.write_synced_readme()
        self.rtx_readme.unlink()
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/README.md not found", str(code))

    def test_bad_preset_config_reports_source(self):
        self.write_synced_readme()
        self.presets_file.write_text("too few columns\n", encoding="utf-8")
        code, _, _ = self.call_main(["--check"])
        self.assertIn("rtx-3060/presets.conf: line 1: expected 9 columns", str(code))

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

    def test_card_rejects_non_ascii_and_bad_nmax(self):
        cases = (
            ("n-max: 4", "n-max: 0", "n-max"),
            ("n-max: 4", "n-max: 65", "n-max"),
            ("n-max: 4", "n-max: 04", "n-max"),
            ("n-max: 4", "n-max: ١٢", "n-max"),
            ("baseline: 60.0", "baseline: ١٢.٣", "baseline"),
        )
        for old, new, field in cases:
            with self.subTest(value=new):
                self.write_card(CARD.replace(old, new))
                code, _, err = self.call_main(["--check"])
                self.assertEqual(code, 1)
                self.assertIn("cards/test.md", err)
                self.assertIn(field, err)
                self.assertNotIn("Traceback", err)

    def test_help_and_unknown_arguments(self):
        code, out, err = self.call_main(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("Usage:", out)
        self.assertEqual(err, "")
        for bad in ("--no-such-option", "extra"):
            code, _, err = self.call_main([bad])
            self.assertEqual(code, 2)
            self.assertIn("table.py: unknown argument", err)
            self.assertIn(bad, err)

    def test_bad_utf8_and_stale_custom_prose(self):
        self.write_synced_readme()
        self.readme.write_bytes(b"# Test\n\xff\n")
        code, _, err = self.call_main(["--check"])
        self.assertNotEqual(code, 0)
        self.assertIn("README.md", err)
        self.assertNotIn("Traceback", err)

        self.write_synced_readme()
        (self.root / "cards" / "test.md").write_bytes(b"---\ncard: \xff\n---\nnote\n")
        code, _, err = self.call_main(["--check"])
        self.assertNotEqual(code, 0)
        self.assertIn("cards/test.md", err)
        self.assertNotIn("Traceback", err)

        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text(encoding="utf-8") + "\nRun --preset stale.\n",
                              encoding="utf-8")
        code, _, err = self.call_main(["--check"])
        self.assertNotEqual(code, 0)
        self.assertIn("stale", err)

        self.write_synced_readme()
        self.rtx_readme.write_text(self.rtx_readme.read_text(encoding="utf-8") + "\nThe stale preset is best.\n",
                               encoding="utf-8")
        code, _, err = self.call_main(["--check"])
        self.assertNotEqual(code, 0)
        self.assertIn("stale", err)

        self.write_synced_readme()
        contributing = self.root / "CONTRIBUTING.md"
        contributing.write_text("Run ./rtx-3060/serve.sh --preset PRESET\n", encoding="utf-8")
        code, _, err = self.call_main(["--check"])
        self.assertEqual(code, 0, err)
        contributing.write_text("Run ./rtx-3060/serve.sh --preset stale\n", encoding="utf-8")
        code, _, err = self.call_main(["--check"])
        self.assertNotEqual(code, 0)
        self.assertIn("CONTRIBUTING.md", err)
        self.assertIn("stale", err)

    def test_check_real_repository_tables(self):
        r = subprocess.run([sys.executable, str(ROOT / "table.py"), "--check"], cwd=str(ROOT),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("1 card, all good", r.stdout)

    def test_rollback_failure_is_reported_with_original_error(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text(encoding="utf-8").replace("| 60.0 |", "| 61.0 |"),
                               encoding="utf-8")
        self.change_default_cache()
        real = os.replace
        calls = []
        def flaky(src, dst):
            calls.append(dst)
            if len(calls) >= 2:
                raise OSError("replace failed")
            return real(src, dst)
        with mock.patch.object(table.os, "replace", side_effect=flaky):
            code, _, err = self.call_main([])
        self.assertNotEqual(code, 0)
        self.assertIn("rtx-3060/README.md: can't write: replace failed", str(code))
        self.assertIn(f"table.py: rollback failed for {self.readme}", err)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ["README.md", "cards", "rtx-3060"])

    def test_stage_file_fsyncs_before_cleanup(self):
        target = self.root / "target.txt"
        target.write_text("old\n", encoding="utf-8")
        with mock.patch.object(table.os, "fsync") as fsync:
            tmp = table.stage_file(target, "new\n", "table.py: can't write")
        try:
            self.assertEqual(fsync.call_count, 1)
            self.assertEqual(Path(tmp).read_text(encoding="utf-8"), "new\n")
        finally:
            os.unlink(tmp)

    def test_preset_table_rows(self):
        data = presets.load_presets(self.presets_file)
        rows = table.preset_table(table.load_presets(self.presets_file)).splitlines()
        self.assertEqual(len(rows), 2 + len(data))
        self.assertEqual(rows[0], "| preset | window | KV cache | MTP n-max | MoE cache on the card | Fast-prefill |")
        self.assertEqual(rows[1], "|---|---|---|---|---|---|")
        for i, (p, row) in enumerate(zip(data, rows[2:])):
            label = (f"`./rtx-3060/serve.sh` ({p['name']})" if i == 0
                     else f"`./rtx-3060/serve.sh {p['name']}`")
            fast = (f"{p['fast_cache']:,} MiB cache, batch {p['fast_batch']:,}"
                    if p["fast_cache"] > 0 else "-")
            self.assertEqual(row, f"| {label} | {p['ctx']:,} | {p['kv']} | {p['nmax']} | {p['cache']:,} MiB | {fast} |")

    def test_preset_table_default_follows_first_row(self):
        self.presets_file.write_text(
            "# custom shared table\n"
            "alpha 1024 f16 2 0 100 0 0 0\n"
            "beta 2048 q4_0 1 4096 200 0 50 1024\n", encoding="utf-8")
        rows = table.preset_table(table.load_presets(self.presets_file)).splitlines()
        self.assertIn("| `./rtx-3060/serve.sh` (alpha) | 1,024 | f16 | 2 | 100 MiB | - |", rows)
        self.assertIn("| `./rtx-3060/serve.sh beta` | 2,048 | q4_0 | 1 | 200 MiB | 50 MiB cache, batch 1,024 |", rows)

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
        self.assertEqual(sorted(p.name for p in (self.root / "rtx-3060").iterdir()),
                         ["README.md", "presets.conf"])

    def test_write_failure_leaves_both_readmes_unchanged(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        self.change_default_cache()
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
        self.assertEqual(sorted(p.name for p in (self.root / "rtx-3060").iterdir()),
                         ["README.md", "presets.conf"])

    def test_replace_failure_rolls_back_first_readme(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text().replace("| 60.0 |", "| 61.0 |"))
        self.change_default_cache()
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
        self.assertEqual(sorted(p.name for p in (self.root / "rtx-3060").iterdir()),
                         ["README.md", "presets.conf"])

    def test_check_rejects_preset_name_in_root_prose(self):
        self.write_synced_readme()
        self.readme.write_text(self.readme.read_text() + "\nServe the `64k` preset.\n")
        code, _, err = self.call_main(["--check"])
        self.assertEqual(code, 1)
        self.assertIn("README.md: prose mentions preset `64k`", err)

    def test_check_rejects_stale_renamed_preset_in_prose(self):
        self.write_synced_readme()
        text = re.sub(r"(?m)^64k\s+", "65k ", self.presets_file.read_text(encoding="utf-8"), count=1)
        self.presets_file.write_text(text, encoding="utf-8")
        self.write_synced_presets()
        self.rtx_readme.write_text(self.rtx_readme.read_text(encoding="utf-8")
                                   + "\nSee `64k` or --preset 64k.\n", encoding="utf-8")
        code, _, err = self.call_main(["--check"])
        self.assertEqual(code, 1)
        self.assertIn("rtx-3060/README.md: prose mentions stale preset `64k`", err)

    def test_check_rejects_preset_claim_and_flag_in_rtx_prose(self):
        self.write_synced_readme()
        text = self.rtx_readme.read_text() + "\nThe 32k preset is best. Run --preset 256k.\n"
        self.rtx_readme.write_text(text)
        code, _, err = self.call_main(["--check"])
        self.assertEqual(code, 1)
        self.assertIn("rtx-3060/README.md: prose mentions preset name '32k'", err)
        self.assertIn("rtx-3060/README.md: prose hardcodes --preset 256k", err)

    def test_write_updates_preset_table_from_shared_source(self):
        self.write_synced_readme()
        self.change_default_cache()
        code, out, _ = self.call_main([])
        self.assertEqual(code, 0)
        self.assertIn("README.md: 1 card", out)
        text = self.rtx_readme.read_text(encoding="utf-8")
        p = presets.default(presets.load_presets(self.presets_file))
        fast = (f"{p['fast_cache']:,} MiB cache, batch {p['fast_batch']:,}"
                if p["fast_cache"] > 0 else "-")
        row = (f"| `./rtx-3060/serve.sh` ({p['name']}) | {p['ctx']:,} | {p['kv']} | {p['nmax']} | "
               f"{p['cache']:,} MiB | {fast} |")
        self.assertIn(row, text)
        old_row = row.replace(f"{p['cache']:,} MiB", f"{p['cache'] + 424:,} MiB")
        self.assertNotIn(old_row, text)
        self.assertEqual(sorted(p.name for p in (self.root / "rtx-3060").iterdir()),
                         ["README.md", "presets.conf"])
