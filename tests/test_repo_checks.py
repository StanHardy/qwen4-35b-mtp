import sys
import unittest

import check
from tests import helpers

ROOT = helpers.ROOT


class RepoChecksTest(unittest.TestCase):
    def test_ci_runs_windows_with_local_check_command(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("windows-latest", text)
        self.assertIn("python check.py", text)
        lowered = text.lower()
        for unwanted in ("ubuntu", "linux", "matrix"):
            self.assertNotIn(unwanted, lowered)
        for command in ("python -m py_compile", "python presets.py --validate",
                        "python table.py --check", "python -m unittest discover"):
            self.assertNotIn(command, text)

    def test_check_command_matches_ci_and_fast_mode_skips_slow_modules(self):
        full = check.unittest_command(False)
        self.assertEqual(full, [sys.executable, "-m", "unittest", "discover", "-s", "tests"])
        fast = check.unittest_command(True)[3:]
        self.assertIn("tests.test_lib", fast)
        self.assertNotIn("tests.test_serve", fast)
        self.assertNotIn("tests.test_download", fast)
        labels = [label for label, cmd in check.check_commands(True)]
        self.assertIn("Unit tests (fast)", labels)
        full_labels = [label for label, cmd in check.check_commands(False)]
        self.assertEqual(full_labels, ["Python compile", "Bash syntax", "Preset validation",
                                       "Table check", "Unit tests"])


if __name__ == "__main__":
    unittest.main()
