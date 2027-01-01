import sys
import unittest

import check
from tests import helpers

ROOT = helpers.ROOT


class RepoChecksTest(unittest.TestCase):
    def test_ci_runs_linux_and_windows_and_all_checks(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for needle in ("ubuntu-latest", "windows-latest", "bash -n rtx-3060/*.sh",
                       "python presets.py --validate", "python table.py --check",
                       "python -m unittest discover -s tests"):
            self.assertIn(needle, text)

    def test_check_command_matches_ci_and_fast_mode_skips_slow_modules(self):
        full = check.unittest_command(False)
        self.assertEqual(full, [sys.executable, "-m", "unittest", "discover", "-s", "tests"])
        fast = check.unittest_command(True)[3:]
        self.assertIn("tests.test_lib", fast)
        self.assertNotIn("tests.test_serve", fast)
        self.assertNotIn("tests.test_download", fast)
        labels = [label for label, cmd in check.check_commands(True)]
        self.assertIn("Unit tests (fast)", labels)


if __name__ == "__main__":
    unittest.main()
