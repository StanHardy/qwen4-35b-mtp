import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import presets

ROOT = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash") or "bash"
PRESETS_PY = ROOT / "presets.py"


def write_table(tmp, text, name="presets.conf"):
    path = Path(tmp) / name
    path.write_text(text, encoding="utf-8")
    return path


def run_presets_cli(*args, env=None):
    e = dict(os.environ)
    e.pop("QWEN4_PRESETS_FILE", None)
    e.update(env or {})
    return subprocess.run([sys.executable, str(PRESETS_PY), *args], capture_output=True,
                          text=True, env=e, cwd=str(ROOT), timeout=30)


def make_serve_tree(tmp, text):
    rtx = Path(tmp) / "rtx-3060"
    rtx.mkdir()
    shutil.copy(ROOT / "rtx-3060" / "serve.sh", rtx / "serve.sh")
    shutil.copy(ROOT / "rtx-3060" / "card.conf", rtx / "card.conf")
    shutil.copy(ROOT / "rtx-3060" / "moe-cache.sh", rtx / "moe-cache.sh")
    shutil.copy(ROOT / "rtx-3060" / "lib.sh", rtx / "lib.sh")
    shutil.copy(ROOT / "rtx-3060" / "env.sh", rtx / "env.sh")
    shutil.copy(ROOT / "rtx-3060" / "draft_vocab.txt", rtx / "draft_vocab.txt")
    (rtx / "presets.conf").write_text(text, encoding="utf-8")
    return rtx


def run_serve_help(tmp, text, env=None):
    rtx = make_serve_tree(tmp, text)
    e = dict(os.environ)
    e.pop("QWEN4_PRESETS_FILE", None)
    e.update(env or {})
    return subprocess.run([BASH, (rtx / "serve.sh").as_posix(), "--help"], capture_output=True,
                          text=True, cwd=str(ROOT), env=e, timeout=30)


class PresetsTest(unittest.TestCase):
    def test_shared_file_has_default_first_and_unique_names(self):
        data = presets.load_presets()
        self.assertGreaterEqual(len(data), 1)
        self.assertEqual(presets.default(data), data[0])
        self.assertEqual(presets.names(data), [p["name"] for p in data])
        self.assertEqual(len(set(presets.names(data))), len(data))
        for p in data:
            self.assertEqual(set(p), set(presets.FIELDS))
            self.assertGreater(p["ctx"], 0)
            self.assertGreater(p["nmax"], 0)
            self.assertEqual(p["fast_cache"] > 0, p["fast_batch"] > 0)

    def test_loads_rows_default_fast_and_get(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_table(tmp, "# comment\n\ntiny 1024 f16 2 0 1000 0 900 4096\n"
                                    "wide 8192 q4_0 1 4096 500 128 0 0\n")
            data = presets.load_presets(path)
            self.assertEqual(presets.names(data), ["tiny", "wide"])
            self.assertEqual(presets.default(data)["name"], "tiny")
            self.assertEqual(presets.get("tiny", data), {
                "name": "tiny", "ctx": 1024, "kv": "f16", "nmax": 2,
                "batch": 0, "cache": 1000, "draft_ub": 0, "fast_cache": 900, "fast_batch": 4096})
            self.assertEqual(presets.get("wide", data)["draft_ub"], 128)
            self.assertEqual(presets.fast_prefill_names(data), ["tiny"])
            self.assertEqual(presets.fast_prefill_message(data),
                             "--fast-prefill works only with the tiny preset in rtx-3060/presets.conf")

    def test_fast_prefill_message_for_none_and_many(self):
        with tempfile.TemporaryDirectory() as tmp:
            none = write_table(tmp, "tiny 1024 f16 2 0 1000 0 0 0\n")
            self.assertIn("isn't available", presets.fast_prefill_message(presets.load_presets(none)))
            many = write_table(tmp, "one 1024 f16 2 0 1000 0 900 4096\ntwo 2048 f16 2 0 1000 0 900 4096\n")
            self.assertEqual(presets.fast_prefill_message(presets.load_presets(many)),
                             "--fast-prefill works only with these presets in rtx-3060/presets.conf: one, two")

    def test_fast_prefill_message_uses_custom_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "other.conf"
            path.write_text("tiny 4096 f16 2 0 1000 0 900 200\n", encoding="utf-8")
            data = presets.load_presets(path)
            self.assertIn("other.conf", presets.fast_prefill_message(data, label="other.conf"))
            with mock.patch.dict(os.environ, {"QWEN4_PRESETS_FILE": str(path)}):
                self.assertIn("other.conf", presets.fast_prefill_message(data))

    def test_missing_file_and_bad_values_have_clear_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = run_presets_cli("--file", str(Path(tmp) / "missing.conf"), "--list")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("can't read", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_accepts_boundary_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_table(tmp, "tiny 1 f16 64 0 1000 0 0 0\n"
                                    "max 2147483647 f16 64 0 1000 0 0 0\n")
            data = presets.load_presets(path)
            self.assertEqual((data[0]["ctx"], data[0]["nmax"]), (1, 64))
            self.assertEqual(data[1]["ctx"], 2147483647)

    def test_rejects_zero_leading_zero_negative_and_unicode_boundaries(self):
        cases = (
            ("tiny 0 f16 1 0 1000 0 0 0\n", "ctx must be greater than 0"),
            ("tiny 1024 f16 0 0 1000 0 0 0\n", "nmax must be greater than 0"),
            ("tiny 01024 f16 1 0 1000 0 0 0\n", "ctx must be a whole number"),
            ("tiny 1024 f16 01 0 1000 0 0 0\n", "nmax must be a whole number"),
            ("tiny -1 f16 1 0 1000 0 0 0\n", "ctx must be a whole number"),
            ("tiny \u0661\u0660\u0662\u0664 f16 1 0 1000 0 0 0\n", "ctx must be a whole number"),
        )
        for text, expected in cases:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as tmp:
                path = write_table(tmp, text)
                with self.assertRaises(presets.PresetError) as cm:
                    presets.load_presets(path)
                self.assertIn(expected, str(cm.exception))

    def test_file_option_takes_precedence_over_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = write_table(tmp, "envrow 1024 f16 1 0 1000 0 0 0\n", name="env.conf")
            file_path = write_table(tmp, "filerow 2048 f16 1 0 1000 0 0 0\n", name="file.conf")
            r = run_presets_cli("--file", str(file_path), "--json",
                                env={"QWEN4_PRESETS_FILE": str(env_path)})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([p["name"] for p in json.loads(r.stdout)], ["filerow"])

    def test_rejects_bad_rows(self):
        cases = [
            ("too few\n", "line 1: expected 9 columns"),
            ("tiny 1024 f16 two 0 1000 0 0 0\n", "nmax must be a whole number"),
            ("tiny 1024 f16 2 0 1000 0 0 0\n" * 2, "line 2: duplicate preset tiny"),
            ("-tiny 1024 f16 2 0 1000 0 0 0\n", "bad preset name"),
            ("tiny 0 f16 2 0 1000 0 0 0\n", "ctx must be greater than 0"),
            ("tiny 01024 f16 2 0 1000 0 0 0\n", "ctx must be a whole number"),
            ("tiny 2147483648 f16 2 0 1000 0 0 0\n", "ctx is too large"),
            ("tiny 999999999999999999999 f16 2 0 1000 0 0 0\n", "ctx is too large"),
            ("tiny 1024 f16 2 0 1000 0 0 00\n", "fast_batch must be a whole number"),
            ("tiny 1024 f16 2 0 1000 0 0 4096\n", "fast_cache and fast_batch must both be 0 or greater than 0"),
            ("tiny 1024 f16 2 0 1000 0 900 0\n", "fast_cache and fast_batch must both be 0 or greater than 0"),
            ("tiny 1024 f16 2 0 1000 0 0 0 extra\n", "expected 9 columns"),
            ("tiny ١٠٢٤ f16 2 0 1000 0 0 0\n", "must be a whole number"),
            ("# only a comment\n\n", "needs at least one preset row"),
        ]
        for text, expected in cases:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as tmp:
                path = write_table(tmp, text)
                with self.assertRaises(presets.PresetError) as cm:
                    presets.load_presets(path)
                self.assertIn(expected, str(cm.exception))

    def test_missing_file_reports_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(presets.PresetError) as cm:
                presets.load_presets(Path(tmp) / "missing.conf")
            self.assertIn("can't read", str(cm.exception))

    def test_invalid_utf8_reports_preset_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "presets.conf"
            path.write_bytes(b"\xff\xfe\n")
            with self.assertRaises(presets.PresetError) as cm:
                presets.load_presets(path)
            self.assertIn("can't read", str(cm.exception))

    def test_cli_helpers_format_help_and_exit_cleanly(self):
        data = presets.load_presets()
        text = presets.help_text("preset: {presets} default {default} fast {fast_presets}", data)
        self.assertIn(f"default {presets.default(data)['name']}", text)
        for name in presets.names(data):
            self.assertIn(name, text)
        with mock.patch.object(presets, "load_presets", side_effect=presets.PresetError("bad config")):
            with self.assertRaises(SystemExit) as cm:
                presets.load_for_cli("paired.py")
        self.assertEqual(str(cm.exception), "paired.py: rtx-3060/presets.conf: bad config")

    def test_env_override_selects_custom_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_table(tmp, "other 4096 f16 2 0 1000 0 0 0\n", name="other.conf")
            with mock.patch.dict(os.environ, {"QWEN4_PRESETS_FILE": str(path)}):
                self.assertEqual(presets.names(), ["other"])
                self.assertEqual(presets.presets_label(), str(path))
                r = run_presets_cli("--list", env={"QWEN4_PRESETS_FILE": str(path)})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.splitlines(), ["other"])

    def test_cli_list_json_validate_name_and_file(self):
        data = presets.load_presets()
        r = run_presets_cli("--list")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), presets.names(data))
        r = run_presets_cli("--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), data)
        first = data[0]["name"]
        r = run_presets_cli("--name", first, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), data[0])
        r = run_presets_cli("--validate")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f"rtx-3060/presets.conf: ok, {len(data)} presets")
        with tempfile.TemporaryDirectory() as tmp:
            path = write_table(tmp, "tiny 1024 f16 2 0 1000 0 900 128\n")
            r = run_presets_cli("--file", str(path), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)[0]["fast_batch"], 128)
            r = run_presets_cli("--file", str(path), "--validate")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"{path}: ok, 1 preset", r.stdout)
        r = run_presets_cli("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        for flag in ("--list", "--json", "--validate", "--name", "--file"):
            self.assertIn(flag, r.stdout)

    def test_cli_errors_are_clean(self):
        cases = [
            ((), "use one of --list, --json or --validate"),
            (("--list", "--json"), "use one of --list, --json or --validate"),
            (("--list", "--list"), "use one of --list, --json or --validate"),
            (("--list", "--name", "32k"), "--name works only with --json"),
            (("--file",), "--file needs a value"),
            (("--file", "--json"), "--file needs a value"),
            (("--name",), "--name needs a value"),
            (("--bogus",), "unknown argument --bogus"),
            (("--help", "--bogus"), "--help takes no other arguments"),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                r = run_presets_cli(*args)
                self.assertEqual(r.returncode, 1, (args, r.stdout, r.stderr))
                self.assertIn(expected, r.stderr)
        r = run_presets_cli("--name", "not-a-preset", "--json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown preset not-a-preset", r.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_table(tmp, "too few\n")
            r = run_presets_cli("--file", str(path), "--validate")
            self.assertEqual(r.returncode, 1)
            self.assertIn("expected 9 columns", r.stderr)


class ParserParityTest(unittest.TestCase):
    """The Python loader and serve.sh must accept and reject the same preset tables."""

    def parse_with_python(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                return True, presets.load_presets(write_table(tmp, text))
            except presets.PresetError:
                return False, []

    def test_accept_and_reject_parity(self):
        valid = [
            "tiny 1024 f16 2 0 1000 0 0 0\n",
            "# comment\n\ntiny 1024 f16 2 0 1000 0 900 4096\nwide 8192 q4_0 1 4096 500 128 0 0\n",
            "tiny 1024 f16 2 0 1000 0 0 0\r\nwide 8192 q4_0 1 4096 500 128 0 0\r\n",
            "tiny\t1024\tf16\t2\t0\t1000\t0\t900\t256\n",
            "  tiny   1024   f16   2   0   1000   0   900   4096  \n\n",
        ]
        invalid = [
            "",
            "# only comments\n\n",
            "tiny 1024 f16 2 0 1000 0 0\n",
            "tiny 1024 f16 2 0 1000 0 0 0 extra\n",
            "tiny 1024 f16 two 0 1000 0 0 0\n",
            "-tiny 1024 f16 2 0 1000 0 0 0\n",
            ".tiny 1024 f16 2 0 1000 0 0 0\n",
            "tiny 1024 f/16 2 0 1000 0 0 0\n",
            "tiny 0 f16 2 0 1000 0 0 0\n",
            "tiny 1024 f16 0 0 1000 0 0 0\n",
            "tiny 01024 f16 2 0 1000 0 0 0\n",
            "tiny 1024 f16 2 0 1000 0 0 04096\n",
            "tiny 2147483648 f16 2 0 1000 0 0 0\n",
            "tiny 999999999999999999999 f16 2 0 1000 0 0 0\n",
            "tiny 1024 f16 2 0 1000 0 900 0\n",
            "tiny 1024 f16 2 0 1000 0 0 4096\n",
            "tiny 1024 f16 2 0 1000 0 0 0\ntiny 2048 f16 2 0 1000 0 0 0\n",
            "tiny 1024 f16 2 0 1000 0 0 0\rtiny 2048 f16 2 0 1000 0 0 0\n",
            "tiny ١٠٢٤ f16 2 0 1000 0 0 0\n",
            "tiny 1024 f16 2 0 1000 0 1x0 4096\n",
        ]
        for text in valid + invalid:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as tmp:
                py_ok, data = self.parse_with_python(text)
                r = run_serve_help(tmp, text)
                sh_ok = r.returncode == 0
                self.assertEqual(py_ok, sh_ok, (r.stdout, r.stderr))
                if py_ok:
                    self.assertIn("Presets from rtx-3060/presets.conf", r.stdout)
                    for i, p in enumerate(data):
                        self.assertIn(p["name"], r.stdout)
                        self.assertIn(f"{p['ctx']:,} window", r.stdout)
                        self.assertIn(f"{p['kv']} cache", r.stdout)
                        self.assertIn(f"MTP n-max {p['nmax']}", r.stdout)
                        if p["fast_cache"] > 0:
                            self.assertIn(f"fast-prefill cache {p['fast_cache']:,} MiB, batch {p['fast_batch']:,}", r.stdout)
                        if i == 0:
                            self.assertRegex(r.stdout, rf"{re.escape(p['name'])}.*\(default\)")

    def test_env_override_whitespace_parity(self):
        with mock.patch.dict(os.environ, {"QWEN4_PRESETS_FILE": "   "}):
            with self.assertRaises(presets.PresetError):
                presets.load_presets()
        with tempfile.TemporaryDirectory() as tmp:
            r = run_serve_help(tmp, "tiny 1024 f16 2 0 1000 0 0 0\n", env={"QWEN4_PRESETS_FILE": "   "})
            self.assertEqual(r.returncode, 1)

    def run_serve_dry_json(self, tmp, text, args=()):
        rtx = make_serve_tree(tmp, text)
        bindir = Path(tmp) / "bin"
        bindir.mkdir()
        stubs = {
            "llama-server": "#!/bin/sh\n"
                            "case \"${1:-}\" in\n"
                            "  --help) echo '--spec-type draft-mtp'; echo '--moe-cache-mib N'; exit 0 ;;\n"
                            "  --version) echo 'version: 1 (build 1, commit abcdef1)'; exit 0 ;;\n"
                            "esac\nexit 0\n",
            "nvidia-smi": "#!/bin/sh\necho 'Test GPU, 12288, 12000'\n",
        }
        for name, body in stubs.items():
            path = bindir / name
            path.write_text(body, encoding="utf-8", newline="\n")
            path.chmod(0o755)
        model = Path(tmp) / "model.gguf"
        model.write_bytes(b"")
        e = dict(os.environ)
        e.pop("QWEN4_PRESETS_FILE", None)
        e.update({"PATH": str(bindir) + os.pathsep + e.get("PATH", ""),
                  "LLAMA_SERVER": (bindir / "llama-server").as_posix(),
                  "QWEN4_LOG_DIR": (Path(tmp) / "logs").as_posix()})
        return subprocess.run(
            [BASH, (rtx / "serve.sh").as_posix(), *args, "--dry-run", "--json",
             "--model", model.as_posix(), "--port", "18080"],
            capture_output=True, text=True, cwd=str(ROOT), env=e, timeout=30)

    def test_parsed_fields_match_serve_dry_run(self):
        text = ("tiny 4096 f16 2 2048 1000 64 900 1024\n"
                "wide 8192 q4_0 1 0 500 0 0 0\n")
        with tempfile.TemporaryDirectory() as td:
            rows = presets.load_presets(write_table(td, text))
        for p in rows:
            with self.subTest(preset=p["name"]), tempfile.TemporaryDirectory() as tmp:
                r = self.run_serve_dry_json(tmp, text, (p["name"],))
                self.assertEqual(r.returncode, 0, r.stderr)
                data = json.loads(r.stdout)
                self.assertEqual((data["preset"], data["ctx"], data["kv"], data["n_max"],
                                  data["cache_mib"]),
                                 (p["name"], p["ctx"], p["kv"], p["nmax"], p["cache"]))
                cmd = data["command"]
                if p["batch"]:
                    self.assertEqual(cmd[cmd.index("-b") + 1], str(p["batch"]))
                    self.assertEqual(cmd[cmd.index("-ub") + 1], str(p["batch"]))
                else:
                    self.assertNotIn("-b", cmd)
                    self.assertNotIn("-ub", cmd)
                if p["draft_ub"]:
                    self.assertEqual(data["switches"],
                                     f"QWEN4_DRAFT_UB={p['draft_ub']} source rtx-3060/env.sh deep")
                else:
                    self.assertEqual(data["switches"], "source rtx-3060/env.sh short")
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_serve_dry_json(tmp, text, ("tiny", "--fast-prefill"))
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            cmd = data["command"]
            self.assertEqual(data["cache_mib"], 900)
            self.assertEqual(cmd[cmd.index("-b") + 1], "1024")
            self.assertEqual(cmd[cmd.index("-ub") + 1], "1024")


if __name__ == "__main__":
    unittest.main()
