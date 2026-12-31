import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SHA = "9dbc21f91b07a11a20d0475bbfea98f2c9362d6ea1c51e6e85154f10eb200634"


class VocabTest(unittest.TestCase):
    def test_vocab_has_exactly_32768_unique_ids(self):
        lines = Path("rtx-3060/draft_vocab.txt").read_text(encoding="ascii").splitlines()
        self.assertEqual(len(lines), 32768)
        self.assertEqual(lines[:3], ["248044", "248045", "248046"])
        self.assertEqual(lines[32], "248076")
        self.assertEqual(lines[-1], "22999")
        ids = [int(x) for x in lines]
        self.assertEqual(len(set(ids)), 32768)
        self.assertTrue(all(0 <= i < 248320 for i in ids))

    def test_strata_vocab_hash_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "v.bin"
            r = subprocess.run([sys.executable, "rtx-3060/strata_vocab.py", str(out)],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), SHA)
