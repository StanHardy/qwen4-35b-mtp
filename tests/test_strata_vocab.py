import hashlib
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path("rtx-3060/strata_vocab.py").resolve()
SHA = "9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634"


class StrataVocabTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def load_vocab(self):
        spec = importlib.util.spec_from_file_location("strata_vocab", SCRIPT)
        vocab = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(vocab)
        return vocab

    def run_script(self, script, *args):
        return subprocess.run([sys.executable, str(script), *args],
                              capture_output=True, text=True, cwd=self.root, timeout=30)

    def test_help_prints_usage_without_writing(self):
        before = {p.name for p in SCRIPT.parent.iterdir()}
        r = self.run_script(SCRIPT, "--help")
        after = {p.name for p in SCRIPT.parent.iterdir()}
        self.assertEqual(r.returncode, 0)
        self.assertIn("Usage", r.stdout)
        self.assertEqual(before, after)
        self.assertFalse((self.root / "--help").exists())

    def test_usage_errors_write_nothing(self):
        a, b = self.root / "a.bin", self.root / "b.bin"
        r = self.run_script(SCRIPT, str(a), str(b))
        self.assertEqual(r.returncode, 2)
        self.assertIn("one output path", r.stderr)
        self.assertFalse(a.exists() or b.exists())
        r = self.run_script(SCRIPT, "--foo")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown argument --foo", r.stderr)
        self.assertFalse((self.root / "--foo").exists())

    def test_missing_vocab_clean_error(self):
        script = self.root / "strata_vocab.py"
        shutil.copy(SCRIPT, script)
        r = self.run_script(script, str(self.root / "out.bin"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("strata_vocab.py: can't read", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_bad_token_clean_error(self):
        script = self.root / "strata_vocab.py"
        shutil.copy(SCRIPT, script)
        (self.root / "draft_vocab.txt").write_text("12\nabc\n")
        r = self.run_script(script, str(self.root / "out.bin"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("bad token id", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_missing_output_folder_clean_error(self):
        out = self.root / "missing" / "out.bin"
        r = self.run_script(SCRIPT, str(out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't write", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_rejects_non_decimal_and_leading_zero_tokens(self):
        vocab = self.load_vocab()
        for bad in ("+13", "1_4", "0013", "-5", "\u0661\u0663"):
            with self.subTest(bad=bad):
                p = self.root / "tokens.txt"
                p.write_text(f"1\n{bad}\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "bad token id") as cm:
                    vocab.token_ids(str(p), keep=2)
                self.assertIn("line 2", str(cm.exception))
                self.assertIn(repr(bad), str(cm.exception))

    def test_short_input_and_trailing_bad_line_fail(self):
        vocab = self.load_vocab()
        p = self.root / "short.txt"
        p.write_text("1\n2\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "only 2 usable token ids"):
            vocab.token_ids(str(p), keep=3)
        q = self.root / "trailing.txt"
        q.write_text("1\n2\nbad\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            vocab.token_ids(str(q), keep=2)

    def test_atomic_write_keeps_old_file_on_failure(self):
        vocab = self.load_vocab()
        out = self.root / "out.bin"
        out.write_bytes(b"old")
        with mock.patch.object(vocab.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                vocab.write_ids(str(out), [1, 2])
        self.assertEqual(out.read_bytes(), b"old")
        self.assertEqual(list(self.root.glob("out.bin.*")), [])

    def test_output_hash_matches(self):
        out = self.root / "out.bin"
        r = self.run_script(SCRIPT, str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("32768 token ids", r.stdout)
        self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), SHA)
