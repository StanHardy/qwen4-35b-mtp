import os
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVE = ROOT / "rtx-3060" / "serve.sh"
BASH = shutil.which("bash") or "bash"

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
fi
if [ -n "${STUB_ARGS:-}" ]; then printf '%s\n' "$*" >> "$STUB_ARGS"; fi
case "${STUB_MODE:-oom}" in
  boom)
    echo boom >&2 ;;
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
"""

NVIDIA_SMI_STUB = """#!/bin/sh
echo "NVIDIA GeForce RTX 3060, 12288, ${STUB_FREE:-11962}"
"""

SLEEP_STUB = """#!/bin/sh
exit 0
"""

CURL_STUB = """#!/bin/sh
exit 1
"""


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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
        path = self.bin / name
        path.write_bytes(text.encode("utf-8"))
        os.chmod(path, 0o755)
        subprocess.run([BASH, "-c", 'chmod +x "$1" 2>/dev/null || true', "chmod",
                        path.as_posix()], capture_output=True, text=True, timeout=15)

    def run_serve(self, *args, env=None):
        e = dict(os.environ)
        e["PATH"] = str(self.bin) + os.pathsep + e.get("PATH", "")
        e["LLAMA_SERVER"] = (self.bin / "llama-server").as_posix()
        e["QWEN4_LOG_DIR"] = (self.tmp / "logs").as_posix()
        e["STUB_STARTS"] = (self.tmp / "starts.log").as_posix()
        e["STUB_ENV_LOG"] = (self.tmp / "env.log").as_posix()
        e["STUB_ARGS"] = (self.tmp / "args.log").as_posix()
        e.update(env or {})
        return subprocess.run([BASH, SERVE.as_posix(), *args], capture_output=True,
                              text=True, timeout=60, env=e, cwd=str(ROOT))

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
        self.assertIn("min(nproc, 8)", r.stdout)
        self.assertIn("--fast-prefill", r.stdout)
        self.assertIn("--dry-run", r.stdout)

    def test_rejects_bad_option_values(self):
        for flag, value in (("--port", "0"), ("--port", "65536"), ("--n-max", "0"),
                            ("--threads", "0"), ("--threads", "abc"), ("--cache", "65537")):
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
        self.assertEqual(len(starts), 16)  # 1 + 14 cache steps + 1 window step
        self.assertEqual(r.stdout.count("stepping the MoE cache down"), 14)
        self.assertEqual(r.stdout.count("stepping the window down"), 1)
        self.assertIn("stepping the MoE cache down to 256 MiB", r.stdout)
        self.assertIn("stepping the window down to 16,384", r.stdout)
        self.assertIn("still out of GPU memory", r.stderr)
        logs = list((self.tmp / "logs").glob("*.log"))
        self.assertTrue(logs)
        first_line = logs[0].read_text(encoding="utf-8", errors="ignore").splitlines()[0]
        self.assertEqual(first_line, "# source rtx-3060/env.sh short")

    def test_bs_retry_does_not_consume_a_step(self):
        r = self.run_serve("--cache", "300", "--model", self.model.as_posix(),
                           "--port", str(self.port),
                           env={"STUB_BS": "1", "STUB_MODE": "bsfail"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(len((self.tmp / "starts.log").read_text().splitlines()), 4)
        self.assertEqual(r.stdout.count("stepping the MoE cache down"), 1)
        self.assertEqual(r.stdout.count("stepping the window down"), 1)
        self.assertIn("still out of GPU memory", r.stderr)

    def test_extra_deep_does_not_enable_deep_env(self):
        r = self.run_serve("--model", self.model.as_posix(), "--port", str(self.port),
                           "--", "deep", env={"STUB_MODE": "boom"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("LLAMA_KOPT_QSA_LIMIT=unset",
                      (self.tmp / "env.log").read_text())

    def test_dry_run_prints_resolved_config_without_starting(self):
        r = self.run_serve("--dry-run", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        for text in ("engine  ", "gpu     NVIDIA GeForce RTX 3060, 11,962 MiB free",
                     f"model   {self.model.as_posix()}", "preset  32k", "window 32,768",
                     "f16 cache", "MTP on (n-max 4)", "cache   7,424 MiB MoE cache",
                     "mode    patched (rtx-3060/env.sh short)",
                     "switches source rtx-3060/env.sh short", "command ",
                     "--spec-type draft-mtp", "--moe-cache-mib 7424", "--parallel 1",
                     "--fit off"):
            self.assertIn(text, out)
        self.assertFalse((self.tmp / "starts.log").exists())
        self.assertFalse((self.tmp / "logs").exists())
        self.assertFalse((self.tmp / "args.log").exists())

    def test_fast_prefill_dry_run_sets_cache_and_batch_args(self):
        r = self.run_serve("--dry-run", "--fast-prefill", "--model", self.model.as_posix(),
                           "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("cache   4,200 MiB MoE cache", r.stdout)
        self.assertIn("--moe-cache-mib 4200", r.stdout)
        self.assertIn("-b 4096", r.stdout)
        self.assertIn("-ub 4096", r.stdout)
        self.assertNotIn("--moe-cache-mib 7424", r.stdout)
        self.assertFalse((self.tmp / "starts.log").exists())
        self.assertFalse((self.tmp / "logs").exists())

    def test_fast_prefill_shrinks_base_cache_with_free_vram(self):
        r = self.run_serve("--dry-run", "--fast-prefill", "--model", self.model.as_posix(),
                           "--port", str(self.port), env={"STUB_FREE": "10600"})
        self.assertEqual(r.returncode, 0, r.stderr)
        # 4200 - (11962 - 10600) = 2838, rounded down to a 64 MiB step
        self.assertIn("cache   2,816 MiB MoE cache", r.stdout)
        self.assertIn("--moe-cache-mib 2816", r.stdout)
        self.assertIn("-b 4096", r.stdout)
        self.assertIn("-ub 4096", r.stdout)

    def test_fast_prefill_respects_explicit_cache(self):
        r = self.run_serve("--dry-run", "--fast-prefill", "--cache", "4500",
                           "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--moe-cache-mib 4500", r.stdout)
        self.assertIn("-b 4096", r.stdout)
        self.assertIn("-ub 4096", r.stdout)

    def test_fast_prefill_rejected_with_other_presets(self):
        r = self.run_serve("256k", "--fast-prefill", "--dry-run",
                           "--model", self.model.as_posix(), "--port", str(self.port))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--fast-prefill", r.stderr)
        self.assertIn("32k preset", r.stderr)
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
