import os
import re
import subprocess
import sys
import unittest

from tests import helpers

ROOT = helpers.ROOT
BASH = helpers.BASH
PY = sys.executable


def read_docs():
    return "\n".join((ROOT / name).read_text(encoding="utf-8")
                     for name in ("README.md", "rtx-3060/README.md", "CONTRIBUTING.md"))


def run_help(cmd):
    env = os.environ.copy()
    env.pop("QWEN4_PRESETS_FILE", None)
    return subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60)


class DocsContractTest(unittest.TestCase):
    def test_tool_help_flags_are_documented(self):
        docs = read_docs()
        commands = {
            "serve.sh": [BASH, (ROOT / "rtx-3060" / "serve.sh").as_posix(), "--help"],
            "doctor.sh": [BASH, (ROOT / "rtx-3060" / "doctor.sh").as_posix(), "--help"],
            "build.sh": [BASH, (ROOT / "rtx-3060" / "build.sh").as_posix(), "--help"],
            "download.sh": [BASH, (ROOT / "rtx-3060" / "download.sh").as_posix(), "--help"],
            "probe.py": [PY, (ROOT / "probe.py").as_posix(), "--help"],
            "depth.py": [PY, (ROOT / "depth.py").as_posix(), "--help"],
            "paired.py": [PY, (ROOT / "paired.py").as_posix(), "--help"],
            "smoke.py": [PY, (ROOT / "smoke.py").as_posix(), "--help"],
            "presets.py": [PY, (ROOT / "presets.py").as_posix(), "--help"],
            "table.py": [PY, (ROOT / "table.py").as_posix(), "--help"],
            "serverctl.py": [PY, (ROOT / "serverctl.py").as_posix(), "--help"],
            "check.py": [PY, (ROOT / "check.py").as_posix(), "--help"],
        }
        for name, cmd in commands.items():
            with self.subTest(tool=name):
                r = run_help(cmd)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                flags = sorted(set(re.findall(r"--[a-z][a-z0-9-]*", r.stdout + r.stderr)) - {"--help"})
                missing = [flag for flag in flags if flag not in docs]
                self.assertEqual(missing, [], f"{name} flags missing from docs")

    def test_documented_defaults_match_cli_help(self):
        docs = read_docs()
        serve_help = run_help([BASH, (ROOT / "rtx-3060" / "serve.sh").as_posix(), "--help"])
        self.assertEqual(serve_help.returncode, 0, serve_help.stderr)
        for claim in ("min(nproc, 8)", "default 1800", "default 10"):
            self.assertIn(claim, serve_help.stdout)
            self.assertIn(claim, docs)
        for tool in ("paired.py", "smoke.py"):
            r = run_help([PY, (ROOT / tool).as_posix(), "--help"])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("--probe-timeout", r.stdout)
            self.assertIn("default 3600", r.stdout)
        self.assertIn("default 3600", docs)

    def test_readme_preset_guides_match(self):
        pattern = re.compile(r"### Preset choice\n.*?\n```text\n.*?\n```\n", re.S)
        guides = []
        for name in ("README.md", "rtx-3060/README.md"):
            match = pattern.search((ROOT / name).read_text(encoding="utf-8"))
            self.assertIsNotNone(match, name)
            guides.append(match.group(0))
        self.assertEqual(guides[0], guides[1])


if __name__ == "__main__":
    unittest.main()
