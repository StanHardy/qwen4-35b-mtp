import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class RepoChecksTest(unittest.TestCase):
    def test_ci_runs_linux_and_windows_and_all_checks(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for needle in ("ubuntu-latest", "windows-latest", "bash -n rtx-3060/*.sh",
                       "python presets.py --validate", "python table.py --check",
                       "python -m unittest discover -s tests"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
