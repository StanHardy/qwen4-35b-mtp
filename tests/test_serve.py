import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import presets
from tests import helpers

ROOT = Path(__file__).resolve().parent.parent
SERVE = ROOT / "rtx-3060" / "serve.sh"
BASH = helpers.BASH
STUB_PYTHON = shlex.quote(Path(sys.executable).as_posix())
SHARED_PRESETS = helpers.SHARED_PRESETS
DEFAULT_PRESET = helpers.DEFAULT_PRESET
FAST_PRESET = helpers.FAST_PRESET
SLOW_PRESET = helpers.SLOW_PRESET
REF_FREE = helpers.CARD_LIMITS["REF_FREE_MIB"]
env_log_first_line = helpers.env_log_first_line

LLAMA_SERVER_STUB = """#!/bin/sh
case "${1:-}" in
  --help)
    echo '--spec-type draft-mtp'
    echo '--moe-cache-mib N'
    if [ "${STUB_BS:-0}" = 1 ]; then echo '--backend-sampling'; fi
    exit 0 ;;
  --version)
    echo 'version: 1 (build 1, commit abcdef1)'
    exit 0 ;;
esac
if [ -n "${STUB_STARTS:-}" ]; then echo start >> "$STUB_STARTS"; fi
if [ -n "${STUB_ENV_LOG:-}" ]; then
  echo "LLAMA_KOPT_QSA_LIMIT=${LLAMA_KOPT_QSA_LIMIT:-unset}" >> "$STUB_ENV_LOG"
  echo "LLAMA_API_KEY=${LLAMA_API_KEY:-unset}" >> "$STUB_ENV_LOG"
  echo "LLAMA_ARG_API_KEY_FILE=${LLAMA_ARG_API_KEY_FILE:-unset}" >> "$STUB_ENV_LOG"
fi
if [ -n "${STUB_ARGS:-}" ]; then printf '%s\n' "$*" >> "$STUB_ARGS"; fi
case "${STUB_MODE:-oom}" in
  boom)
    echo boom >&2 ;;
  hang)
    echo 'loading model test'
    exec __PY__ -c 'import time; time.sleep(3)' ;;
  serve)
    echo 'loading model test'
    exec "${STUB_PY:-__PY__}" -c 'import time; time.sleep(1)' ;;
  ignore-term)
    echo 'loading model test'
    if [ -n "${STUB_CHILD_PID:-}" ]; then echo $$ > "$STUB_CHILD_PID"; fi
    trap '' TERM
    exec "${STUB_PY:-__PY__}" -c 'import time; time.sleep(60)' ;;
  bsfail)
    has_bs=0
    for a in "$@"; do
      if [ "$a" = "-bs" ]; then has_bs=1; fi
    done
    if [ "$has_bs" = 1 ]; then
      echo boom >&2
    else
      echo 'ggml_cuda: OutOfDeviceMemory' >&2
    fi ;;
  *)
    echo 'ggml_cuda: OutOfDeviceMemory' >&2 ;;
esac
exit 1
""".replace("__PY__", STUB_PYTHON)

NVIDIA_SMI_STUB = """#!/bin/sh
echo "NVIDIA GeForce RTX 3060, 12288, ${STUB_FREE:-%d}"
""" % REF_FREE

SLEEP_STUB = """#!/bin/sh
if [ "${STUB_REAL_SLEEP:-0}" = 1 ]; then
  exec __PY__ -c 'import sys, time; time.sleep(float(sys.argv[1]))' "${1:-1}"
fi
exit 0
""".replace("__PY__", STUB_PYTHON)

CURL_STUB = """#!/bin/sh
if [ "${STUB_CURL:-}" = ok ]; then
  case "$*" in
    *"/v1/chat/completions"*) echo '{"choices":[{"message":{"content":"hi"}}]}' ;;
  esac
  exit 0
fi
exit 1
"""


free_port = helpers.free_port


class ServeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.model = self.tmp / "good.gguf"
        self.model.write_bytes(b"")
        self.port = free_port()
        self.write_stub("llama-server", LLAMA_SERVER_STUB)
        self.write_stub("nvidia-smi", NVIDIA_SMI_STUB)
        self.write_stub("sleep", SLEEP_STUB)
        self.write_stub("curl", CURL_STUB)

    def write_stub(self, name, text):
        return helpers.write_stub(self.bin, name, text)

    def run_serve(self, *args, env=None):
        return self.run_serve_script(SERVE, *args, env=env)

    def run_serve_script(self, script, *args, env=None):
        e = dict(os.environ)
        e["PATH"] = str(self.bin) + os.pathsep + e.get("PATH", "")
        e["LLAMA_SERVER"] = (self.bin / "llama-server").as_posix()
        e["QWEN4_LOG_DIR"] = (self.tmp / "logs").as_posix()
        e["STUB_STARTS"] = (self.tmp / "starts.log").as_posix()
        e["STUB_ENV_LOG"] = (self.tmp / "env.log").as_posix()
        e["STUB_ARGS"] = (self.tmp / "args.log").as_posix()
        e.update(env or {})
        return subprocess.run([BASH, script.as_posix(), *args], capture_output=True,
                              text=True, timeout=60, env=e, cwd=str(ROOT))

    def make_custom_serve(self, presets_text):
        rtx = helpers.copy_rtx_tree(self.tmp / "custom") / "rtx-3060"
        (rtx / "presets.conf").write_text(presets_text, encoding="utf-8")
        return rtx / "serve.sh"

    def clean_env(self):
        e = {k: v for k, v in os.environ.items()
             if not k.startswith(("LLAMA_KOPT_", "LLAMA_DRAFT_", "QWEN4_DRAFT_UB"))}
        return e

    def test_help_hides_shell_options(self):
        r = subprocess.run([BASH, SERVE.as_posix(), "--help"], capture_output=True,
                           text=True, cwd=str(ROOT))
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("set -u", r.stdout)
        self.assertNotIn("pipefail", r.stdout)
        for flag in ("min(nproc, 8)", "--fast-prefill", "--dry-run", "--json", "--start-timeout",
                     "--api-key-file", "--api-key-env", "--log-keep"):
            self.assertIn(flag, r.stdout)
        for name in presets.names(SHARED_PRESETS):
            self.assertIn(name, r.stdout)

    def test_help_has_aligned_preset_columns(self):
        r = self.run_serve("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"preset\s+window\s+KV\s+n-max\s+batch\s+MoE cache\s+fast-prefill")
        p = DEFAULT_PRESET
        self.assertRegex(r.stdout,
                         rf"(?m)^\s*{re.escape(p['name'])}\s+{p['ctx']:,}\s+{re.escape(p['kv'])}\b")

    def test_empty_shared_presets_exits_cleanly(self):
        script = self.make_custom_serve("# no rows\n\n")
        r = self.run_serve_script(script, "--help")
        self.assertEqual(r.returncode, 1)
        self.assertIn("has no presets", r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertNotIn("Traceback", r.stderr)

    def test_custom_shared_presets_default_and_fast_prefill_batch(self):
        script = self.make_custom_serve(
            "# custom shared table\n"
            "tiny 4096 f16 2 2048 1000 0 0 0\n"
            "fastbig 8192 q4_0 1 2048 900 128 700 1024\n")
        r = self.run_serve_script(script, "--stock", "--dry-run", "--json",
                                  "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["preset"], "tiny")
        self.assertEqual((data["ctx"], data["kv"], data["n_max"], data["cache_mib"]),
                         (4096, "f16", 2, 1000))
        cmd = data["command"]
        self.assertEqual((cmd.count("-b"), cmd.count("-ub")), (1, 1))
        self.assertEqual(cmd[cmd.index("-b") + 1], "2048")
        self.assertEqual(cmd[cmd.index("-ub") + 1], "2048")
        r = self.run_serve_script(script, "fastbig", "--stock", "--fast-prefill", "--dry-run", "--json",
                                  "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["preset"], "fastbig")
        self.assertEqual(data["cache_mib"], 700)
        cmd = data["command"]
        self.assertEqual((cmd.count("-b"), cmd.count("-ub")), (1, 1))
        self.assertEqual(cmd[cmd.index("-b") + 1], "1024")
        self.assertEqual(cmd[cmd.index("-ub") + 1], "1024")

    def test_custom_shared_presets_reject_malformed_unselected_row(self):
        script = self.make_custom_serve(
            "tiny 4096 f16 2 2048 1000 0 0 0\n"
            "bad 8192 f16 nope 0 1000 0 0 0\n")
        r = self.run_serve_script(script, "tiny", "--dry-run", "--json",
                                  "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 1)
        self.assertIn("rtx-3060/presets.conf: line 2:", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_env_presets_file_override(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "custom.conf"
            path.write_text("custom 4096 f16 2 0 1000 0 0 0\n", encoding="utf-8")
            r = self.run_serve("--stock", "--dry-run", "--json", "--model", self.model.as_posix(),
                               "--port", str(self.port), env={"QWEN4_PRESETS_FILE": path.as_posix()})
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["preset"], "custom")
            self.assertEqual(data["ctx"], 4096)
            self.assertIn(f"Presets from {path.as_posix()}", self.run_serve(
                "--help", env={"QWEN4_PRESETS_FILE": path.as_posix()}).stdout)

    def test_env_presets_file_errors_use_its_path(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.conf"
            path.write_text("too few\n", encoding="utf-8")
            r = self.run_serve("--help", env={"QWEN4_PRESETS_FILE": path.as_posix()})
            self.assertEqual(r.returncode, 1)
            self.assertIn(f"{path.as_posix()}: line 1: expected 9 columns", r.stderr)

    def test_rejects_bad_option_values(self):
        for flag, value in (("--port", "0"), ("--port", "65536"), ("--n-max", "0"),
                            ("--threads", "0"), ("--threads", "abc"), ("--cache", "65537"),
                            ("--start-timeout", "0"), ("--start-timeout", "86401"),
                            ("--start-timeout", "abc"), ("--log-keep", "0"),
                            ("--log-keep", "1001"), ("--log-keep", "abc")):
            r = self.run_serve(flag, value)
            self.assertEqual(r.returncode, 1, (flag, value, r.stderr))
            self.assertIn(f"serve.sh: {flag}", r.stderr)
            self.assertNotIn("unbound variable", r.stderr)
            self.assertFalse((self.tmp / "logs").exists())

    def test_rejects_non_numeric_free_vram(self):
        r = self.run_serve("--port", str(self.port), env={"STUB_FREE": "N/A"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("nvidia-smi gave no free VRAM number", r.stderr)

    def test_rejects_bad_shard_suffix(self):
        bad = self.tmp / "m-00001-of-xx.gguf"
        bad.write_bytes(b"")
        r = self.run_serve("--model", bad.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("can't read the shard count", r.stderr)

    def test_walks_cache_then_window_then_dies(self):
        r = self.run_serve("--no-bs", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 1, r.stderr)
        starts = (self.tmp / "starts.log").read_text().splitlines()
        cache = DEFAULT_PRESET["cache"]
        cache_steps = -(-(cache - 256) // 512) if cache > 256 else 0
        window_steps = -(-(DEFAULT_PRESET["ctx"] - 16384) // 16384) if DEFAULT_PRESET["ctx"] > 16384 else 0
        self.assertEqual(len(starts), 1 + cache_steps + window_steps)
        self.assertEqual(r.stdout.count("stepping the MoE cache down"), cache_steps)
        self.assertEqual(r.stdout.count("stepping the window down"), window_steps)
        self.assertIn("stepping the MoE cache down to 256 MiB", r.stdout)
        self.assertIn("stepping the window down to 16,384", r.stdout)
        self.assertIn("still out of GPU memory", r.stderr)
        logs = list((self.tmp / "logs").glob("*.log"))
        self.assertTrue(logs)
        first_line = logs[0].read_text(encoding="utf-8", errors="ignore").splitlines()[0]
        self.assertEqual(first_line, env_log_first_line(DEFAULT_PRESET))

    def test_bs_retry_does_not_consume_a_step(self):
        r = self.run_serve("32k", "--cache", "300", "--model", self.model.as_posix(),
                           "--port", str(self.port),
                           env={"STUB_BS": "1", "STUB_MODE": "bsfail"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(len((self.tmp / "starts.log").read_text().splitlines()), 4)
        self.assertEqual(r.stdout.count("stepping the MoE cache down"), 1)
        self.assertEqual(r.stdout.count("stepping the window down"), 1)
        self.assertIn("still out of GPU memory", r.stderr)

    def test_extra_deep_does_not_enable_deep_env(self):
        r = self.run_serve("32k", "--model", self.model.as_posix(), "--port", str(self.port),
                           "--", "deep", env={"STUB_MODE": "boom"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("LLAMA_KOPT_QSA_LIMIT=unset",
                      (self.tmp / "env.log").read_text())

    def test_dry_run_prints_resolved_config_without_starting(self):
        r = self.run_serve("--dry-run", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        p = DEFAULT_PRESET
        expected_mode = "deep" if p["draft_ub"] else "short"
        expected_switches = helpers.switches(p)
        out = r.stdout
        for text in ("engine  ", f"gpu     NVIDIA GeForce RTX 3060, {REF_FREE:,} MiB free",
                     f"model   {self.model.as_posix()}", f"preset  {p['name']}",
                     f"window {p['ctx']:,}", f"{p['kv']} cache",
                     f"MTP on (n-max {p['nmax']})", f"cache   {p['cache']:,} MiB MoE cache",
                     f"mode    patched (rtx-3060/env.sh {expected_mode})",
                     f"switches {expected_switches}", "command ",
                     "--spec-type draft-mtp", f"--moe-cache-mib {p['cache']}", "--parallel 1",
                     "--fit off"):
            self.assertIn(text, out)
        self.assertFalse((self.tmp / "starts.log").exists())
        self.assertFalse((self.tmp / "logs").exists())
        self.assertFalse((self.tmp / "args.log").exists())

    def test_shared_presets_dry_run_json(self):
        for p in SHARED_PRESETS:
            with self.subTest(preset=p["name"]):
                r = self.run_serve("--dry-run", "--json", p["name"], "--model", self.model.as_posix(),
                                   "--port", str(self.port))
                self.assertEqual(r.returncode, 0, r.stderr)
                data = json.loads(r.stdout)
                self.assertEqual(data["preset"], p["name"])
                self.assertEqual(data["ctx"], p["ctx"])
                self.assertEqual(data["kv"], p["kv"])
                self.assertEqual(data["n_max"], p["nmax"])
                self.assertEqual(data["cache_mib"], p["cache"])
                expected_mode = "deep" if p["draft_ub"] else "short"
                self.assertIn(f"rtx-3060/env.sh {expected_mode}", data["mode"])
                cmd = data["command"]
                self.assertEqual(cmd[cmd.index("--moe-cache-mib") + 1], str(p["cache"]))
                if p["batch"]:
                    self.assertEqual(cmd[cmd.index("-b") + 1], str(p["batch"]))
                    self.assertEqual(cmd[cmd.index("-ub") + 1], str(p["batch"]))
                else:
                    self.assertNotIn("-b", cmd)
                    self.assertNotIn("-ub", cmd)
                self.assertFalse((self.tmp / "starts.log").exists())

    def test_fast_prefill_dry_run_sets_cache_and_batch_args(self):
        if FAST_PRESET is None:
            self.skipTest("no shared preset supports --fast-prefill")
        p = FAST_PRESET
        r = self.run_serve(p["name"], "--dry-run", "--fast-prefill", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"cache   {p['fast_cache']:,} MiB MoE cache", r.stdout)
        self.assertIn(f"--moe-cache-mib {p['fast_cache']}", r.stdout)
        self.assertIn(f"-b {p['fast_batch']}", r.stdout)
        self.assertIn(f"-ub {p['fast_batch']}", r.stdout)
        if p["fast_cache"] != p["cache"]:
            self.assertNotIn(f"--moe-cache-mib {p['cache']}", r.stdout)
        self.assertFalse((self.tmp / "starts.log").exists())
        self.assertFalse((self.tmp / "logs").exists())

    def test_fast_prefill_shrinks_base_cache_with_free_vram(self):
        if FAST_PRESET is None:
            self.skipTest("no shared preset supports --fast-prefill")
        p = FAST_PRESET
        r = self.run_serve(p["name"], "--dry-run", "--fast-prefill", "--model", self.model.as_posix(),
                           "--port", str(self.port), env={"STUB_FREE": "10600"})
        self.assertEqual(r.returncode, 0, r.stderr)
        # fast base - (REF_FREE - 10600), rounded down to a 64 MiB step
        expected = max(256, (p["fast_cache"] - (REF_FREE - 10600)) // 64 * 64)
        self.assertIn(f"cache   {expected:,} MiB MoE cache", r.stdout)
        self.assertIn(f"--moe-cache-mib {expected}", r.stdout)
        self.assertIn(f"-b {p['fast_batch']}", r.stdout)
        self.assertIn(f"-ub {p['fast_batch']}", r.stdout)

    def test_fast_prefill_respects_explicit_cache(self):
        if FAST_PRESET is None:
            self.skipTest("no shared preset supports --fast-prefill")
        r = self.run_serve(FAST_PRESET["name"], "--dry-run", "--fast-prefill", "--cache", "4500",
                           "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--moe-cache-mib 4500", r.stdout)
        self.assertIn(f"-b {FAST_PRESET['fast_batch']}", r.stdout)
        self.assertIn(f"-ub {FAST_PRESET['fast_batch']}", r.stdout)

    def test_fast_prefill_rejected_with_other_presets(self):
        if FAST_PRESET is None or SLOW_PRESET is None:
            self.skipTest("needs one fast-prefill preset and one other preset")
        r = self.run_serve(SLOW_PRESET["name"], "--fast-prefill", "--dry-run",
                           "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--fast-prefill", r.stderr)
        self.assertIn(f"{FAST_PRESET['name']} preset", r.stderr)
        self.assertFalse((self.tmp / "starts.log").exists())

    def test_ipv6_loopback_host_uses_bracketed_url(self):
        r = self.run_serve("--dry-run", "--host", "::1", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"url     http://[::1]:{self.port}", r.stdout)
        self.assertIn("--host ::1", r.stdout)
        self.assertNotIn("without a password", r.stdout + r.stderr)

    def test_remote_host_warns_about_missing_password(self):
        r = self.run_serve("--dry-run", "--host", "0.0.0.0", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("warning: serving on 0.0.0.0 without a password", r.stdout)
        self.assertIn("--host 0.0.0.0", r.stdout)

    def test_loopback_host_has_no_remote_warning(self):
        r = self.run_serve("--dry-run", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("without a password", r.stdout + r.stderr)

    def test_successful_start_health_and_shutdown(self):
        r = self.run_serve("--model", self.model.as_posix(), "--port", str(self.port),
                           env={"STUB_CURL": "ok", "STUB_MODE": "serve", "STUB_PY": sys.executable})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("serving ", r.stdout)
        self.assertIn("llama-server exited", r.stdout)

    def test_low_ram_warning_uses_shared_meminfo_and_powershell(self):
        mem = self.tmp / "meminfo"
        mem.write_text("MemTotal: 1000 kB\nMemAvailable: 8388608 kB\n", encoding="utf-8")
        r = self.run_serve("--dry-run", "--json", "--model", self.model.as_posix(),
                           env={"QWEN4_MEMINFO": str(mem)})
        data = json.loads(r.stdout)
        self.assertTrue(any("8,192 MiB" in w for w in data["warnings"]))
        self.write_stub("powershell.exe", "#!/bin/sh\necho 3145728\n")
        empty = self.tmp / "meminfo-empty"
        empty.write_text("MemTotal: 1000 kB\n", encoding="utf-8")
        r = self.run_serve("--dry-run", "--json", "--model", self.model.as_posix(),
                           env={"QWEN4_MEMINFO": str(empty)})
        self.assertTrue(any("3,072 MiB" in w for w in json.loads(r.stdout)["warnings"]))

    @unittest.skipIf(os.name == "nt", "POSIX signal cleanup")
    def test_term_ignoring_server_is_killed_after_stop_wait(self):
        pid_file = self.tmp / "child.pid"
        env = dict(os.environ)
        env.update({
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "LLAMA_SERVER": (self.bin / "llama-server").as_posix(),
            "QWEN4_LOG_DIR": (self.tmp / "logs").as_posix(),
            "STUB_MODE": "ignore-term",
            "STUB_CHILD_PID": pid_file.as_posix(),
            "STUB_PY": sys.executable,
        })
        proc = subprocess.Popen(
            [BASH, SERVE.as_posix(), "--no-bs", "--model", self.model.as_posix(),
             "--port", str(self.port)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=str(ROOT))
        deadline = time.time() + 10
        while time.time() < deadline and not pid_file.exists():
            if proc.poll() is not None:
                self.fail("serve.sh exited early: " + proc.stderr.read())
            time.sleep(0.05)
        self.assertTrue(pid_file.exists(), "llama-server stub did not start")
        child = int(pid_file.read_text(encoding="utf-8").strip())
        try:
            proc.terminate()
            out, err = proc.communicate(timeout=15)
            self.assertEqual(proc.returncode, 130, out + err)
            with self.assertRaises(OSError):
                os.kill(child, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
            try:
                os.kill(child, 9)
            except OSError:
                pass

    def test_model_folder_and_shard_validation(self):
        quant = self.tmp / "quant"
        quant.mkdir()
        first = quant / "m-00001-of-00002.gguf"
        second = quant / "m-00002-of-00002.gguf"
        first.write_bytes(b"")
        second.write_bytes(b"")
        r = self.run_serve("--dry-run", "--json", "--model", quant.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["model"], first.as_posix())
        second.unlink()
        r = self.run_serve("--dry-run", "--model", first.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 1)
        self.assertIn("shard 2 of 2 isn't next to the first", r.stderr)
        second.write_bytes(b"")
        (quant / "other.gguf").write_bytes(b"")
        r = self.run_serve("--dry-run", "--model", quant.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 1)
        self.assertIn("more than one model", r.stderr)

    def test_uncensored_no_mtp_and_model_override(self):
        other = self.tmp / "other.gguf"
        other.write_bytes(b"")
        r = self.run_serve("--dry-run", "--json", "--uncensored", "--no-mtp",
                           "--model", other.as_posix(), "--port", str(self.port),
                           env={"QWEN4_MODEL": self.model.as_posix()})
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertIs(data["uncensored"], True)
        self.assertEqual(data["model_name"], "qwen4-35b-a3b-uncensored")
        self.assertEqual(data["model"], other.as_posix())
        self.assertIs(data["mtp"], False)
        self.assertNotIn("--spec-type", " ".join(data["command"]))

    def test_default_is_uncensored_model_at_256k(self):
        repo = helpers.copy_rtx_tree(self.tmp / "repo")
        model_dir = repo / "qwen4-uncensored"
        model_dir.mkdir()
        (model_dir / "model.gguf").write_bytes(b"")
        r = self.run_serve_script(repo / "rtx-3060" / "serve.sh", "--dry-run", "--json",
                                  "--stock", "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual((data["preset"], data["ctx"]), ("256k", 262144))
        self.assertEqual(data["model_name"], "qwen4-35b-a3b-uncensored")
        self.assertIs(data["uncensored"], True)
        self.assertTrue(data["model"].replace("\\", "/").endswith("/qwen4-uncensored/model.gguf"))

    def test_official_model_selection_restores_metadata(self):
        r = self.run_serve("--dry-run", "--json", "--stock", "--official",
                           "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["model_name"], "qwen4-35b-a3b")
        self.assertIs(data["uncensored"], False)
        repo = helpers.copy_rtx_tree(self.tmp / "official-repo")
        r = self.run_serve_script(repo / "rtx-3060" / "serve.sh", "--dry-run", "--stock",
                                  "--official", "--port", str(self.port))
        self.assertEqual(r.returncode, 1)
        self.assertIn("get it with:  ./rtx-3060/download.sh", r.stderr)
        self.assertNotIn("--uncensored", r.stderr)

    def test_readme_json_key_list_matches_dry_run_output(self):
        r = self.run_serve("--dry-run", "--json", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        keys = list(json.loads(r.stdout))
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        match = re.search(r"`--dry-run --json` prints one JSON object with keys (.+?) \(`--json` requires",
                          readme, re.S)
        self.assertIsNotNone(match)
        self.assertEqual(re.findall(r"`([a-z_]+)`", match.group(1)), keys)

    def test_dry_run_json_outputs_machine_config(self):
        r = self.run_serve("--dry-run", "--json", "--host", "0.0.0.0",
                           "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertNotIn("engine  ", r.stdout)
        self.assertNotIn("warning: ", r.stdout)
        data = json.loads(r.stdout)
        self.assertEqual(set(data), {
            "engine", "version", "gpu", "free_vram_mib", "model", "url", "preset", "ctx",
            "kv", "mtp", "n_max", "threads", "cache_mib", "fast_prefill", "stock", "mode",
            "switches", "warnings", "host", "port", "model_name", "uncensored",
            "api_key_source", "api_key_path", "api_key_env", "log_dir", "log_keep", "command"})
        self.assertEqual(data["engine"], (self.bin / "llama-server").as_posix())
        self.assertEqual(data["gpu"], "NVIDIA GeForce RTX 3060")
        self.assertEqual(data["free_vram_mib"], REF_FREE)
        self.assertEqual(data["model"], self.model.as_posix())
        self.assertEqual(data["url"], f"http://127.0.0.1:{self.port}")
        p = DEFAULT_PRESET
        self.assertEqual(data["preset"], p["name"])
        self.assertEqual(data["ctx"], p["ctx"])
        self.assertEqual(data["kv"], p["kv"])
        self.assertIs(data["mtp"], True)
        self.assertEqual(data["n_max"], p["nmax"])
        self.assertIsInstance(data["threads"], int)
        self.assertEqual(data["cache_mib"], p["cache"])
        self.assertIs(data["fast_prefill"], False)
        self.assertIs(data["stock"], False)
        expected_mode = "deep" if p["draft_ub"] else "short"
        self.assertEqual(data["mode"], f"patched (rtx-3060/env.sh {expected_mode})")
        self.assertEqual(data["switches"], helpers.switches(p))
        self.assertTrue(any("serving on 0.0.0.0 without a password" in w for w in data["warnings"]))
        self.assertEqual(data["host"], "0.0.0.0")
        self.assertEqual(data["port"], self.port)
        self.assertEqual(data["model_name"], "qwen4-35b-a3b-uncensored")
        self.assertIs(data["uncensored"], True)
        self.assertEqual(data["api_key_source"], "none")
        self.assertEqual(data["api_key_path"], "")
        self.assertEqual(data["api_key_env"], "")
        self.assertEqual(data["log_dir"], (self.tmp / "logs").as_posix())
        self.assertEqual(data["log_keep"], 10)
        self.assertIn("--spec-type", data["command"])
        self.assertIn("--moe-cache-mib", data["command"])
        self.assertFalse((self.tmp / "logs").exists())
        self.assertFalse((self.tmp / "starts.log").exists())

    def test_json_requires_dry_run(self):
        r = self.run_serve("--json", "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--json works only with --dry-run", r.stderr)
        self.assertFalse((self.tmp / "logs").exists())
        self.assertFalse((self.tmp / "starts.log").exists())

    def test_api_key_file_dry_run_and_runtime_redact_secret(self):
        keyfile = self.tmp / "api_key.txt"
        keyfile.write_text("super-secret-file-key\n", encoding="utf-8")
        secret = "super-secret-file-key"
        r = self.run_serve("--dry-run", "--api-key-file", keyfile.as_posix(),
                           "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("api     key file ", r.stdout)
        self.assertIn("--api-key-file", r.stdout)
        self.assertIn(keyfile.as_posix(), r.stdout.replace("\\ ", " "))
        self.assertNotIn(secret, r.stdout + r.stderr)

        rj = self.run_serve("--dry-run", "--json", "--api-key-file", keyfile.as_posix(),
                            "--host", "0.0.0.0", "--model", self.model.as_posix(),
                            "--port", str(self.port))
        self.assertEqual(rj.returncode, 0, rj.stderr)
        self.assertNotIn(secret, rj.stdout + rj.stderr)
        data = json.loads(rj.stdout)
        self.assertEqual(data["api_key_source"], "file")
        self.assertEqual(data["api_key_path"], keyfile.as_posix())
        self.assertEqual(data["api_key_env"], "")
        self.assertFalse(any("without a password" in w for w in data["warnings"]))
        self.assertIn("--api-key-file", data["command"])
        self.assertIn(keyfile.as_posix(), data["command"])

        rt = self.run_serve("--no-bs", "--api-key-file", keyfile.as_posix(),
                            "--model", self.model.as_posix(), "--port", str(self.port),
                            env={"STUB_MODE": "boom"})
        self.assertEqual(rt.returncode, 1, rt.stderr)
        args = (self.tmp / "args.log").read_text(encoding="utf-8")
        self.assertIn("--api-key-file", args)
        self.assertIn(keyfile.as_posix(), args)
        self.assertNotIn(secret, args + rt.stdout + rt.stderr)
        for log in (self.tmp / "logs").glob("*.log"):
            self.assertNotIn(secret, log.read_text(encoding="utf-8", errors="ignore"))

    def test_api_key_env_dry_run_and_runtime_redact_secret(self):
        secret = "super-secret-env-key"
        env = {"QWEN_TEST_API_KEY": secret}
        r = self.run_serve("--dry-run", "--api-key-env", "QWEN_TEST_API_KEY",
                           "--model", self.model.as_posix(), "--port", str(self.port), env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("api     key env QWEN_TEST_API_KEY", r.stdout)
        self.assertNotIn(secret, r.stdout + r.stderr)

        rj = self.run_serve("--dry-run", "--json", "--api-key-env", "QWEN_TEST_API_KEY",
                            "--host", "0.0.0.0", "--model", self.model.as_posix(),
                            "--port", str(self.port), env=env)
        self.assertEqual(rj.returncode, 0, rj.stderr)
        self.assertNotIn(secret, rj.stdout + rj.stderr)
        data = json.loads(rj.stdout)
        self.assertEqual(data["api_key_source"], "env")
        self.assertEqual(data["api_key_path"], "")
        self.assertEqual(data["api_key_env"], "QWEN_TEST_API_KEY")
        self.assertFalse(any("without a password" in w for w in data["warnings"]))
        self.assertNotIn(secret, " ".join(data["command"]))

        rt = self.run_serve("--no-bs", "--api-key-env", "QWEN_TEST_API_KEY",
                            "--model", self.model.as_posix(), "--port", str(self.port),
                            env=dict(env, STUB_MODE="boom"))
        self.assertEqual(rt.returncode, 1, rt.stderr)
        env_log = (self.tmp / "env.log").read_text(encoding="utf-8")
        self.assertIn(f"LLAMA_API_KEY={secret}", env_log)
        args = (self.tmp / "args.log").read_text(encoding="utf-8")
        self.assertNotIn(secret, args + rt.stdout + rt.stderr)
        for log in (self.tmp / "logs").glob("*.log"):
            self.assertNotIn(secret, log.read_text(encoding="utf-8", errors="ignore"))

    def test_api_key_option_errors(self):
        missing = self.tmp / "missing_key.txt"
        empty = self.tmp / "empty_key.txt"
        empty.write_text("", encoding="utf-8")
        good = self.tmp / "good_key.txt"
        good.write_text("secret\n", encoding="utf-8")
        cases = [
            (["--api-key-file", missing.as_posix()], "--api-key-file not found"),
            (["--api-key-file", empty.as_posix()], "--api-key-file is empty"),
            (["--api-key-file", good.as_posix(), "--api-key-env", "QWEN_TEST_API_KEY"],
             "use either --api-key-file or --api-key-env"),
            (["--api-key-env", "QWEN_MISSING_KEY"], "is not set or empty"),
            (["--api-key-env", "BAD-NAME"], "environment variable name"),
        ]
        for extra, text in cases:
            r = self.run_serve("--dry-run", *extra, "--model", self.model.as_posix(),
                               "--port", str(self.port),
                               env={"QWEN_TEST_API_KEY": "x", "QWEN_MISSING_KEY": ""})
            self.assertEqual(r.returncode, 1, (extra, r.stderr))
            self.assertIn(text, r.stderr)
            self.assertFalse((self.tmp / "logs").exists())
        r = self.run_serve("--api-key-file")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--api-key-file needs a path", r.stderr)

    def test_ambient_llama_api_key_env_is_cleared(self):
        ambient_file = self.tmp / "ambient_key.txt"
        ambient_file.write_text("ambient-secret\n", encoding="utf-8")
        env = {"LLAMA_API_KEY": "ambient-secret",
               "LLAMA_ARG_API_KEY_FILE": ambient_file.as_posix()}
        r = self.run_serve("--dry-run", "--json", "--host", "0.0.0.0",
                           "--model", self.model.as_posix(), "--port", str(self.port), env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("ambient-secret", r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["api_key_source"], "none")
        self.assertTrue(any("serving on 0.0.0.0 without a password" in w for w in data["warnings"]))
        self.assertNotIn("--api-key-file", data["command"])

        rt = self.run_serve("--no-bs", "--model", self.model.as_posix(),
                            "--port", str(self.port), env=dict(env, STUB_MODE="boom"))
        self.assertEqual(rt.returncode, 1, rt.stderr)
        env_log = (self.tmp / "env.log").read_text(encoding="utf-8")
        self.assertIn("LLAMA_API_KEY=unset", env_log)
        self.assertIn("LLAMA_ARG_API_KEY_FILE=unset", env_log)
        self.assertNotIn("ambient-secret", env_log + rt.stdout + rt.stderr)

    def test_leading_zero_option_values_are_rejected(self):
        for flag, value in (("--port", "08080"), ("--n-max", "04"),
                            ("--cache", "06000"), ("--threads", "08"),
                            ("--log-keep", "05")):
            with self.subTest(flag=flag, value=value):
                r = self.run_serve(flag, value)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("leading zero", r.stderr)
                self.assertIn(f"serve.sh: {flag}", r.stderr)

    def test_missing_and_option_looking_values_are_rejected(self):
        for flag in ("--port", "--host", "--model", "--n-max", "--cache",
                     "--threads", "--start-timeout", "--api-key-file",
                     "--api-key-env", "--log-keep"):
            for args in ((flag,), (flag, "")):
                r = self.run_serve(*args)
                self.assertEqual(r.returncode, 1, (args, r.stderr))
                self.assertIn(f"serve.sh: {flag} needs", r.stderr)
            r = self.run_serve(flag, "--json", "--dry-run", "--model", self.model.as_posix())
            self.assertEqual(r.returncode, 1, (flag, r.stderr))
            self.assertIn(f"serve.sh: {flag} needs", r.stderr)

    def test_bad_load_report_env_rejected(self):
        r = self.run_serve("--dry-run", "--model", self.model.as_posix(),
                           env={"QWEN4_LOAD_REPORT_SECS": "09"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("QWEN4_LOAD_REPORT_SECS", r.stderr)

    def test_same_second_retry_creates_distinct_logs(self):
        r = self.run_serve("32k", "--no-bs", "--cache", "300", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 1, r.stderr)
        logs = list((self.tmp / "logs").glob("serve3060_*.log"))
        self.assertGreaterEqual(len(logs), 2)
        self.assertEqual(len(logs), len({p.name for p in logs}))

    def test_custom_window_oom_clamps_to_16384(self):
        script = self.make_custom_serve("small 20000 f16 1 0 256 0 0 0\n")
        r = self.run_serve_script(script, "--no-bs", "--model", self.model.as_posix(),
                                  "--port", str(self.port))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("stepping the window down to 16,384", r.stdout)
        self.assertNotIn("3,616", r.stdout)

    def test_latest_copy_fallback_warns(self):
        self.write_stub("ln", "#!/bin/sh\nexit 1\n")
        r = self.run_serve("32k", "--no-bs", "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue((self.tmp / "logs" / "latest.log").is_file())
        self.assertIn("snapshot", r.stdout)

    def test_dry_run_json_escapes_control_bytes(self):
        self.write_stub("nvidia-smi", "#!/bin/sh\nprintf 'NVIDIA \"RTX\" \x013060, 12288, 10600\\n'\n")
        r = self.run_serve("--dry-run", "--json", "--stock", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["gpu"], 'NVIDIA "RTX" \x013060')

    def test_ipv6_port_probe_matches_host(self):
        if os.name == "nt":
            self.skipTest("IPv6 /dev/tcp probe is POSIX-only")
        try:
            sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            sock.bind(("::1", 0))
            sock.listen(1)
            port = sock.getsockname()[1]
        except OSError as exc:
            self.skipTest(f"IPv6 loopback unavailable: {exc}")
        with sock:
            self.write_stub("curl", "#!/bin/sh\ncat >/dev/null 2>&1 || true\nexit 0\n")
            r = self.run_serve("--host", "::1", "--model", self.model.as_posix(),
                               "--port", str(port))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn(f"port {port} is already taken", r.stderr)

    def test_remote_host_with_api_key_has_no_warning(self):
        keyfile = self.tmp / "api_key.txt"
        keyfile.write_text("secret\n", encoding="utf-8")
        r = self.run_serve("--dry-run", "--host", "0.0.0.0", "--api-key-file",
                           keyfile.as_posix(), "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("without a password", r.stdout + r.stderr)
        self.assertIn("api     key file ", r.stdout)

    def test_log_keep_prunes_old_logs_and_updates_latest(self):
        logs_dir = self.tmp / "logs"
        logs_dir.mkdir()
        now = time.time()
        for i, age in ((1, 300), (2, 200), (3, 100)):
            old = logs_dir / f"serve3060_old{i}.log"
            old.write_text(f"old{i}\n", encoding="utf-8")
            os.utime(old, (now - age, now - age))
        (logs_dir / "notes.log").write_text("keep me\n", encoding="utf-8")
        (logs_dir / "keep.txt").write_text("keep me\n", encoding="utf-8")
        r = self.run_serve("--no-bs", "--log-keep", "2", "--model", self.model.as_posix(),
                           "--port", str(self.port), env={"STUB_MODE": "boom"})
        self.assertEqual(r.returncode, 1, r.stderr)
        remaining = sorted(p.name for p in logs_dir.glob("serve3060_*.log"))
        self.assertEqual(len(remaining), 2, remaining)
        self.assertIn("serve3060_old3.log", remaining)
        self.assertNotIn("serve3060_old1.log", remaining)
        self.assertNotIn("serve3060_old2.log", remaining)
        self.assertTrue((logs_dir / "notes.log").is_file())
        self.assertTrue((logs_dir / "keep.txt").is_file())
        current_name = next(name for name in remaining if name != "serve3060_old3.log")
        latest = logs_dir / "latest.log"
        self.assertTrue(latest.is_file())
        self.assertTrue(os.path.samefile(latest, logs_dir / current_name))
        self.assertIn(env_log_first_line(DEFAULT_PRESET), latest.read_text(encoding="utf-8"))

    def test_start_timeout_loading_feedback(self):
        r = self.run_serve("--no-bs", "--start-timeout", "2", "--model", self.model.as_posix(),
                           "--port", str(self.port),
                           env={"STUB_MODE": "hang", "STUB_REAL_SLEEP": "1",
                                "QWEN4_LOAD_REPORT_SECS": "1"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("loading waiting for /health, up to 2 s, log:", r.stdout)
        self.assertRegex(r.stdout, r"loading [0-9]+s/2s: loading model test", r.stderr)
        self.assertIn("no /health after 2 seconds", r.stderr)

    def test_env_short_ignores_caller_deep(self):
        r = subprocess.run([BASH, "-c",
            'set -- deep; source rtx-3060/env.sh short; printf "%s|%s" '
            '"${LLAMA_KOPT_QSA_LIMIT:-}" "${LLAMA_KOPT_DRAFT_UB:-}"'],
            capture_output=True, text=True, cwd=str(ROOT), env=self.clean_env())
        self.assertEqual(r.stdout, "|")

    def test_env_deep_sets_switches(self):
        r = subprocess.run([BASH, "-c",
            'source rtx-3060/env.sh deep; printf "%s|%s" '
            '"${LLAMA_KOPT_QSA_LIMIT:-}" "${LLAMA_KOPT_DRAFT_UB:-}"'],
            capture_output=True, text=True, cwd=str(ROOT), env=self.clean_env())
        self.assertEqual(r.stdout, "1|512")


if __name__ == "__main__":
    unittest.main()
