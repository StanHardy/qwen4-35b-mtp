import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import helpers

ROOT = helpers.ROOT
BASH = helpers.BASH
PY = sys.executable
RTX = ROOT / "rtx-3060"


def read_file(name):
    return (ROOT / name).read_text(encoding="utf-8")


def read_docs():
    return "\n".join(read_file(name)
                     for name in ("README.md", "rtx-3060/README.md", "CONTRIBUTING.md"))


def run_help(cmd):
    env = os.environ.copy()
    env.pop("QWEN4_PRESETS_FILE", None)
    return subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60)


class DocsContractTest(unittest.TestCase):
    def test_tool_help_flags_are_documented(self):
        docs = read_docs()
        commands = {
            "serve.sh": [BASH, (RTX / "serve.sh").as_posix(), "--help"],
            "doctor.sh": [BASH, (RTX / "doctor.sh").as_posix(), "--help"],
            "build.sh": [BASH, (RTX / "build.sh").as_posix(), "--help"],
            "download.sh": [BASH, (RTX / "download.sh").as_posix(), "--help"],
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
        rtx_readme = read_file("rtx-3060/README.md")
        serve_help = run_help([BASH, (RTX / "serve.sh").as_posix(), "--help"])
        self.assertEqual(serve_help.returncode, 0, serve_help.stderr)
        for claim in ("min(nproc, 8)", "default 1800", "default 10"):
            self.assertIn(claim, serve_help.stdout)
            self.assertIn(claim, rtx_readme)
        for tool in ("paired.py", "smoke.py"):
            r = run_help([PY, (ROOT / tool).as_posix(), "--help"])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("--probe-timeout", r.stdout)
            self.assertIn("default 3600", r.stdout)
        self.assertIn("default 3600", rtx_readme)
        download_help = run_help([BASH, (RTX / "download.sh").as_posix(), "--help"])
        self.assertEqual(download_help.returncode, 0, download_help.stderr)
        self.assertIn("--progress-interval", download_help.stdout)
        self.assertIn("default 2", download_help.stdout)
        self.assertIn("default 2", rtx_readme)

    def test_readme_preset_guides_match(self):
        pattern = re.compile(r"### Preset choice\n.*?(?=\n### |\Z)", re.S)
        guides = []
        for name in ("README.md", "rtx-3060/README.md"):
            match = pattern.search(read_file(name))
            self.assertIsNotNone(match, name)
            guide = match.group(0)
            self.assertIn("| Need | Pick |", guide)
            self.assertNotIn("Out-of-memory", guide)
            guides.append(guide)
        self.assertEqual(guides[0], guides[1])

    def test_readme_json_key_list_matches_dry_run_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            helpers.write_stub(
                bin_dir, "nvidia-smi",
                "#!/bin/sh\necho \"NVIDIA GeForce RTX 3060, 12288, %d\"\n"
                % helpers.CARD_LIMITS["REF_FREE_MIB"])
            helpers.write_stub(bin_dir, "powershell.exe", "#!/bin/sh\necho 64000000\n")
            helpers.write_stub(
                bin_dir, "llama-server",
                "#!/bin/sh\ncase \"${1:-}\" in\n"
                "  --help)\n    echo '--spec-type draft-mtp'\n    echo '--moe-cache-mib N'\n    exit 0 ;;\n"
                "  --version)\n    echo 'version: 1 (build 1, commit abcdef1)'\n    exit 0 ;;\n"
                "esac\nexit 0\n")
            model = root / "good.gguf"
            model.write_bytes(b"")
            env = os.environ.copy()
            env.pop("QWEN4_PRESETS_FILE", None)
            env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
            env["LLAMA_SERVER"] = (bin_dir / "llama-server").as_posix()
            env["QWEN4_LOG_DIR"] = (root / "logs").as_posix()
            r = subprocess.run(
                [BASH, (RTX / "serve.sh").as_posix(), "--dry-run", "--json", "--stock",
                 "--model", model.as_posix(), "--port", str(helpers.free_port())],
                cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            keys = list(json.loads(r.stdout))
        readme = read_file("README.md")
        match = re.search(
            r"`--dry-run --json` prints one JSON object with keys (.+?) \(`--json` requires",
            readme, re.S)
        self.assertIsNotNone(match)
        self.assertEqual(re.findall(r"`([a-z_]+)`", match.group(1)), keys)


if __name__ == "__main__":
    unittest.main()
