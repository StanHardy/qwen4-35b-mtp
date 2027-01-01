import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests import helpers

SRC = Path("rtx-3060/download.sh").resolve()
BASH = helpers.BASH
PYTHON = shlex.quote(Path(sys.executable).as_posix())
MODEL_REL = Path("qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf")
TABLE_REL = Path("qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf")
OTHER_REL = Path("qwen4-uncensored/Qwen4-35B-A3B-Uncensored-Heretic-v3-UD-IQ4_XS-00002-of-00002.gguf")
PATTERN = b"0123456789abcdef"
GOOD_SHA = hashlib.sha256(PATTERN).hexdigest()


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.script = self.root / "rtx-3060" / "download.sh"
        self.script.parent.mkdir(parents=True)
        body = SRC.read_text(encoding="utf-8")
        body = re.sub(r"MODEL_SIZE=\d+", "MODEL_SIZE=16", body)
        body = re.sub(r"TABLE_SIZE=\d+", "TABLE_SIZE=16", body)
        self.script.write_text(body, encoding="utf-8")
        self.stub("curl", """#!/bin/sh
case " $* " in
  *" -w "*) ;;
  *) echo "$*" >> "$CURL_LOG" ;;
esac
out=""
range=""
write_out=""
max_filesize=""
while [ $# -gt 0 ]; do
  case $1 in
    -o) out=$2; shift 2 ;;
    --range) range=$2; shift 2 ;;
    -w) write_out=$2; shift 2 ;;
    --max-filesize) max_filesize=$2; shift 2 ;;
    *) shift ;;
  esac
done
pattern=0123456789abcdef
if [ -n "$write_out" ]; then
  if [ "$range" = "0-0" ] && [ "${RANGE_IGNORED:-0}" = 1 ]; then
    if [ -z "$max_filesize" ]; then
      # Model curl without a size cap reading the whole oversized 200 body.
      i=0
      while [ "$i" -lt 20000 ]; do printf '%s' "$pattern" > /dev/null; i=$((i + 1)); done
      echo preflight-streamed-oversized-body >> "$CURL_LOG"
      printf '200'
      exit 0
    fi
    # A Content-Length larger than --max-filesize aborts before any body arrives.
    printf '200'
    exit 63
  else
    printf '206'
  fi
  exit 0
fi
if [ -n "$out" ]; then
  if [ -n "${SINGLE_FAIL_TIMES:-}" ]; then
    n=0
    [ -f "${SINGLE_FAIL_FILE:-}" ] && n=$(cat "$SINGLE_FAIL_FILE")
    if [ "$n" -lt "$SINGLE_FAIL_TIMES" ]; then
      echo $((n + 1)) > "$SINGLE_FAIL_FILE"
      printf '0123' > "$out"
      printf 'curl: (18) transfer closed with outstanding read data remaining\n' >&2
      exit 18
    fi
  fi
  printf '%s' "$pattern" > "$out"
  exit 0
fi
if [ -n "$range" ]; then
  if [ "${CURL_WAIT:-0}" = 1 ]; then
    echo "$$" >> "$CURL_PIDS"
    touch "$CURL_READY"
    exec __PY__ -c 'import time; time.sleep(60)'
  fi
  if [ -n "${RANGE_PARTIAL_FILE:-}" ]; then
    end=${range#*-}
    if [ "$end" = 3 ]; then
      n=0
      [ -f "$RANGE_PARTIAL_FILE" ] && n=$(cat "$RANGE_PARTIAL_FILE")
      if [ "$n" -lt 1 ]; then
        echo 1 > "$RANGE_PARTIAL_FILE"
        printf '01'
        exit 18
      fi
    fi
  fi
  if [ "${RANGE_FAIL:-0}" = 1 ]; then exit 1; fi
  if [ "${RANGE_IGNORED:-0}" = 1 ] || [ "${RANGE_IGNORED_AFTER_PROBE:-0}" = 1 ]; then
    if [ "${RANGE_BIG:-0}" = 1 ]; then
      i=0
      while [ "$i" -lt 20000 ]; do printf '%s' "$pattern"; i=$((i + 1)); done
      echo full >> "$CURL_LOG"
    else
      printf '%s' "$pattern"
    fi
    exit 0
  fi
  start=${range%-*}
  end=${range#*-}
  printf '%s' "$pattern" | awk -v s="$start" -v e="$end" '{ printf "%s", substr($0, s + 1, e - s + 1) }'
  exit 0
fi
exit 0
""")
        self.stub("df", """#!/bin/sh
if [ "${DF_BAD:-0}" = 1 ]; then
  echo "garbage"
else
  printf '%s\\n' 'Filesystem 1024-blocks Used Available Capacity Mounted on' 'fake 999999999 0 500000000 1% /'
fi
""")
        self.stub("sleep", """#!/bin/sh
if [ -n "${SLEEP_LOG:-}" ]; then printf '%s\\n' "$*" >> "$SLEEP_LOG"; fi
exit 0
""")
        real_ln = shlex.quote(shutil.which("ln") or "ln")
        self.stub("ln", f"""#!/bin/sh
if [ "${{LN_FAIL:-0}}" = 1 ]; then
  echo "$*" >> "$LN_LOG"
  exit 1
fi
exec {real_ln} "$@"
""")

    def stub(self, name, text):
        return helpers.write_stub(self.bin, name, text.replace("__PY__", PYTHON))

    def set_valid_sha(self):
        text = self.script.read_text(encoding="utf-8")
        text = re.sub(r"MODEL_SHA=\w+", f"MODEL_SHA={GOOD_SHA}", text)
        text = re.sub(r"TABLE_SHA=\w+", f"TABLE_SHA={GOOD_SHA}", text)
        self.script.write_text(text, encoding="utf-8")

    def install_bad_sha(self):
        zeros = "0" * 64
        self.stub("sha256sum", f"""#!/bin/sh
echo called >> "$SHA_CALLED"
printf '%s  %s\\n' '{zeros}' "$1"
""")

    def run_small(self, *args, env=None):
        e = dict(os.environ)
        e["PATH"] = str(self.bin) + os.pathsep + e["PATH"]
        e["CURL_LOG"] = str(self.root / "curl.log")
        e["LN_LOG"] = str(self.root / "ln.log")
        e.update(env or {})
        return subprocess.run([BASH, str(self.script), *args], capture_output=True,
                              text=True, timeout=30, env=e)

    def test_help_clean(self):
        r = subprocess.run([BASH, str(SRC), "--help"], capture_output=True,
                           text=True, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("set -u", r.stdout)
        self.assertIn("--progress-interval", r.stdout)
        self.assertIn("--quiet", r.stdout)

    def test_oversized_part_rejected(self):
        part = self.root / (str(MODEL_REL) + ".part")
        part.parent.mkdir(parents=True)
        part.write_bytes(b"x" * 20)
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("delete it and run this again", r.stderr)
        self.assertFalse((self.root / "curl.log").exists())

    def test_bad_df_rejected(self):
        r = self.run_small("--no-check", env={"DF_BAD": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't read the free space", r.stderr)

    def test_small_download_succeeds(self):
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ready", r.stdout)
        self.assertEqual((self.root / MODEL_REL).read_bytes(), PATTERN)
        self.assertEqual((self.root / TABLE_REL).read_bytes(), PATTERN)
        self.assertFalse(list(self.root.rglob("*.verified")))
        self.assertFalse(list(self.root.rglob("*.part*")))
        log = (self.root / "curl.log").read_text().splitlines()
        self.assertEqual(len(log), 8)  # 4 range chunks per file
        for byte_range in ("0-3", "4-7", "8-11", "12-15"):
            self.assertTrue(any(f"--range {byte_range}" in line for line in log), byte_range)

    def test_bad_sha_removes_part_and_fails(self):
        r = self.run_small()
        self.assertEqual(r.returncode, 1)
        self.assertIn("came down damaged", r.stderr)
        self.assertFalse((self.root / (str(MODEL_REL) + ".part")).exists())
        self.assertFalse((self.root / MODEL_REL).exists())
        self.assertFalse(list(self.root.rglob("*.part.[0-9]*")))

    @unittest.skipIf(os.name == "nt" and not shutil.which("ln"), "needs ln")
    def test_shared_table_is_hardlink(self):
        other = self.root / OTHER_REL
        other.parent.mkdir(parents=True)
        other.write_bytes(b"y" * 16)
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("table   shared with", r.stdout)
        self.assertTrue(os.path.samefile(self.root / TABLE_REL, other))
        self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 4)

    @unittest.skipIf(os.name == "nt" and not shutil.which("ln"), "needs ln")
    def test_hardlink_failure_never_symlinks(self):
        other = self.root / OTHER_REL
        other.parent.mkdir(parents=True)
        other.write_bytes(b"y" * 16)
        r = self.run_small("--no-check", env={"LN_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        table = self.root / TABLE_REL
        self.assertFalse(table.is_symlink())
        self.assertEqual(table.read_bytes(), b"y" * 16)
        self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 4)
        tokens = [tok for line in (self.root / "ln.log").read_text().splitlines() for tok in line.split()]
        self.assertNotIn("-s", tokens)

    def test_ranged_download_writes_verified_markers(self):
        self.set_valid_sha()
        r = self.run_small()
        self.assertEqual(r.returncode, 0, r.stderr)
        for rel in (MODEL_REL, TABLE_REL):
            path = self.root / rel
            self.assertEqual(path.read_bytes(), PATTERN)
            marker = self.root / (str(rel) + ".verified")
            self.assertTrue(marker.is_file())
            fields = marker.read_text().rstrip("\n").split("\t")
            self.assertEqual(len(fields), 4)
            self.assertEqual(fields[0], GOOD_SHA)
            self.assertEqual(fields[1], "16")
            self.assertEqual(fields[2], str(int(path.stat().st_mtime)))
            self.assertTrue(fields[3].endswith(path.name), fields[3])

    def test_verified_marker_skips_hash_until_mtime_changes(self):
        self.set_valid_sha()
        first = self.run_small()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.install_bad_sha()
        sha_called = self.root / "sha_called"
        second = self.run_small(env={"SHA_CALLED": str(sha_called)})
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("already verified", second.stdout)
        self.assertFalse(sha_called.exists())
        self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 8)

        model = self.root / MODEL_REL
        st = model.stat()
        os.utime(model, (st.st_atime, st.st_mtime + 10))
        third = self.run_small(env={"SHA_CALLED": str(sha_called)})
        self.assertEqual(third.returncode, 1)
        self.assertIn("isn't the version this repo was tested with", third.stderr)
        self.assertTrue(sha_called.exists())

    def test_stale_marker_fields_force_rehash(self):
        self.set_valid_sha()
        first = self.run_small()
        self.assertEqual(first.returncode, 0, first.stderr)
        marker = self.root / (str(MODEL_REL) + ".verified")
        fields = marker.read_text().split("\t")
        fields[0] = "0" * 64
        fields[3] = "/somewhere/else"
        marker.write_text("\t".join(fields))
        self.install_bad_sha()
        sha_called = self.root / "sha_called"
        r = self.run_small(env={"SHA_CALLED": str(sha_called)})
        self.assertEqual(r.returncode, 1)
        self.assertTrue(sha_called.exists())
        self.assertIn("isn't the version this repo was tested with", r.stderr)

    def test_chunked_resume_uses_existing_chunks(self):
        model = self.root / MODEL_REL
        model.parent.mkdir(parents=True)
        (model.parent / (model.name + ".part.0")).write_bytes(b"0123")
        (model.parent / (model.name + ".part.1")).write_bytes(b"45")
        (model.parent / (model.name + ".part.2")).write_bytes(b"89ab")
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(model.read_bytes(), PATTERN)
        self.assertFalse(list(self.root.rglob("*.part*")))
        log = (self.root / "curl.log").read_text().splitlines()
        self.assertEqual(len(log), 6)  # 2 ranges for model + 4 for table
        model_log = [line for line in log if MODEL_REL.name in line]
        self.assertEqual(len(model_log), 2)
        self.assertTrue(any("--range 6-7" in line for line in model_log))
        self.assertTrue(any("--range 12-15" in line for line in model_log))
        for unused in ("0-3", "4-7", "8-11"):
            self.assertFalse(any(f"--range {unused}" in line for line in model_log), unused)

    def test_preflight_fallback_removes_stale_chunks(self):
        model = self.root / MODEL_REL
        model.parent.mkdir(parents=True)
        (model.parent / (model.name + ".part.0")).write_bytes(b"stale")
        r = self.run_small("--no-check", env={"RANGE_IGNORED": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(model.read_bytes(), PATTERN)
        self.assertFalse(list(self.root.rglob("*.part*")))

    def test_partial_single_stream_removes_stale_chunks(self):
        model = self.root / MODEL_REL
        model.parent.mkdir(parents=True)
        (model.parent / (model.name + ".part")).write_bytes(b"0123")
        (model.parent / (model.name + ".part.0")).write_bytes(b"stale")
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(model.read_bytes(), PATTERN)
        self.assertFalse(list(self.root.rglob("*.part*")))

    def test_progress_lines_show_total_chunks_speed_and_eta(self):
        model = self.root / MODEL_REL
        model.parent.mkdir(parents=True)
        (model.parent / (model.name + ".part.0")).write_bytes(b"01")
        (model.parent / (model.name + ".part.1")).write_bytes(b"45")
        r = self.run_small("--no-check", "--progress-interval", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(model.read_bytes(), PATTERN)
        pattern = re.compile(
            r"^model\s+\d+\.\d+% \(\d+\.\d+ / \d+\.\d+ GB\), "
            r"\d+\.\d+ MB/s, .*left.*, chunks \d+% \d+% \d+% \d+%$")
        lines = [line for line in r.stdout.splitlines() if line.startswith("model")]
        self.assertTrue(any(pattern.match(line) for line in lines), lines)
        self.assertTrue(any("100.0%" in line and "chunks 100% 100% 100% 100%" in line
                            for line in lines), lines)

    def test_progress_interval_zero_prints_start_and_finish(self):
        r = self.run_small("--no-check", "--progress-interval", "0")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [line for line in r.stdout.splitlines() if line.startswith("model")]
        self.assertGreaterEqual(len(lines), 2, lines)
        self.assertIn("100.0%", lines[-1])

    def test_quiet_hides_progress_and_single_stream_curl_bar(self):
        r = self.run_small("--no-check", "--quiet", env={"RANGE_IGNORED": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("falling back", r.stdout)
        self.assertNotIn("chunks ", r.stdout)
        self.assertIsNone(re.search(r"^\w+\s+\d+\.\d+%", r.stdout, re.M), r.stdout)
        log = (self.root / "curl.log").read_text().splitlines()
        single = [line for line in log if " -o " in f" {line} "]
        self.assertEqual(len(single), 2)
        for line in single:
            self.assertNotIn("--progress-bar", line)
            self.assertIn("-sS", line)

    def test_bad_progress_interval_rejected(self):
        for value in ("abc", "-1", "3601"):
            r = self.run_small("--no-check", "--progress-interval", value)
            self.assertEqual(r.returncode, 1)
            self.assertIn("--progress-interval", r.stderr)
            self.assertFalse((self.root / "curl.log").exists())
        r = self.run_small("--no-check", "--progress-interval")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--progress-interval", r.stderr)
        self.assertFalse((self.root / "curl.log").exists())

    @unittest.skipIf(os.name == "nt" and not shutil.which("ln"), "needs ln")
    def test_hardlink_race_does_not_delete_concurrent_destination(self):
        other = self.root / OTHER_REL
        other.parent.mkdir(parents=True)
        other.write_bytes(b"y" * 16)
        table = (self.root / TABLE_REL).as_posix()
        self.stub("ln", f"""#!/bin/sh
printf 'RRRRRRRRRRRRRRRR' > "{table}"
exit 1
""")
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / TABLE_REL).read_bytes(), b"R" * 16)

    def test_single_stream_retries_with_backoff_and_reports_resume(self):
        model = self.root / MODEL_REL
        model.parent.mkdir(parents=True)
        (model.parent / (model.name + ".part")).write_bytes(b"0123")
        sleep_log = self.root / "sleeps.log"
        fail_count = self.root / "fails"
        r = self.run_small("--no-check", env={
            "SINGLE_FAIL_TIMES": "2", "SINGLE_FAIL_FILE": str(fail_count),
            "SLEEP_LOG": str(sleep_log),
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(model.read_bytes(), PATTERN)
        self.assertIn("model connection dropped", r.stdout)
        self.assertIn("try 3 of 5", r.stdout)
        delays = [value for value in sleep_log.read_text(encoding="utf-8").split()
                  if value.isdigit()]
        self.assertEqual(delays, ["3", "6"])

    def test_parallel_chunk_partial_progress_reports_bytes_and_backs_off(self):
        sleep_log = self.root / "sleeps.log"
        r = self.run_small("--no-check", env={
            "RANGE_PARTIAL_FILE": str(self.root / "partial"),
            "SLEEP_LOG": str(sleep_log),
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / MODEL_REL).read_bytes(), PATTERN)
        self.assertIn("chunk 0 stopped at 2/4 bytes; retrying in 3 s (try 2 of 5)", r.stderr)
        self.assertIn("3", sleep_log.read_text(encoding="utf-8").split())

    def test_single_stream_exhaustion_reports_bytes_and_tries(self):
        model = self.root / MODEL_REL
        model.parent.mkdir(parents=True)
        (model.parent / (model.name + ".part")).write_bytes(b"0123")
        sleep_log = self.root / "sleeps.log"
        r = self.run_small("--no-check", env={
            "SINGLE_FAIL_TIMES": "5",
            "SINGLE_FAIL_FILE": str(self.root / "single-fails"),
            "SLEEP_LOG": str(sleep_log),
        })
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("model stopped at", r.stderr)
        self.assertIn("after 5 tries", r.stderr)
        self.assertIn("run the same command again", r.stderr)
        delays = [value for value in sleep_log.read_text(encoding="utf-8").split()
                  if value.isdigit()]
        self.assertEqual(delays, ["3", "6", "12", "24"])

    def test_parallel_chunk_retry_uses_backoff_and_reports_chunk(self):
        sleep_log = self.root / "sleeps.log"
        r = self.run_small("--no-check", env={"RANGE_FAIL": "1", "SLEEP_LOG": str(sleep_log)})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("range download stopped; run again to resume", r.stderr)
        self.assertIn("chunk 0", r.stderr)
        self.assertIn("try 5 of 5", r.stderr)
        words = sleep_log.read_text(encoding="utf-8").split()
        delays = {int(value) for value in words if value.isdigit()}
        self.assertEqual(delays, {3, 6, 12, 24})

    def test_parallel_transient_failure_keeps_chunks_and_asks_to_resume(self):
        r = self.run_small("--no-check", env={"RANGE_FAIL": "1"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("download.sh: range download stopped; run again to resume", r.stderr)
        self.assertTrue(list((self.root / "qwen4").rglob("*.part.*")))

    def test_parallel_ignored_range_falls_back_to_single_stream(self):
        r = self.run_small("--no-check", env={"RANGE_IGNORED_AFTER_PROBE": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("falling back", r.stdout)
        self.assertEqual((self.root / MODEL_REL).read_bytes(), PATTERN)
        self.assertEqual((self.root / TABLE_REL).read_bytes(), PATTERN)
        self.assertFalse(list((self.root / "qwen4").rglob("*.part.*")))

    def test_uncensored_download_path_and_verified_marker(self):
        self.set_valid_sha()
        r = self.run_small("--uncensored")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / OTHER_REL).read_bytes(), PATTERN)
        markers = list((self.root / "qwen4-uncensored").glob("*.gguf.verified"))
        self.assertEqual(len(markers), 2)

    def test_paths_with_spaces(self):
        out = self.root / "dir with spaces"
        self.set_valid_sha()
        r = self.run_small("--dir", out.as_posix())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((out / MODEL_REL).read_bytes(), PATTERN)
        self.assertEqual((out / TABLE_REL).read_bytes(), PATTERN)
        marker = out / (str(MODEL_REL) + ".verified")
        fields = marker.read_text(encoding="utf-8").rstrip("\n").split("\t")
        self.assertEqual(fields[3], (out / MODEL_REL).as_posix())

    @unittest.skipIf(os.name == "nt", "POSIX signal cleanup")
    def test_sigterm_stops_workers_and_keeps_chunks(self):
        ready, pid_log = self.root / "worker.ready", self.root / "curl.pids"
        env = dict(os.environ)
        env.update({
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "CURL_LOG": str(self.root / "curl.log"),
            "LN_LOG": str(self.root / "ln.log"),
            "CURL_WAIT": "1",
            "CURL_READY": str(ready),
            "CURL_PIDS": str(pid_log),
        })
        proc = subprocess.Popen([BASH, str(self.script), "--no-check"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env)
        pids = []
        try:
            deadline = time.time() + 10
            while time.time() < deadline and not (ready.exists() and pid_log.exists()
                                                   and len(pid_log.read_text().split()) >= 4):
                if proc.poll() is not None:
                    self.fail("download.sh exited early: " + proc.stderr.read())
                time.sleep(0.05)
            self.assertTrue(pid_log.exists() and len(pid_log.read_text().split()) >= 4,
                            "four range workers did not start")
            pids = [int(value) for value in pid_log.read_text().split()]
            proc.terminate()
            out, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 130, out + err)
            self.assertTrue(list((self.root / "qwen4").rglob("*.part.*")))
            for pid in pids:
                with self.assertRaises(OSError):
                    os.kill(pid, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for pid in pids:
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass

    def test_ignored_ranges_fall_back_to_single_stream(self):
        r = self.run_small("--no-check", env={"RANGE_IGNORED": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("falling back", r.stdout)
        self.assertEqual((self.root / MODEL_REL).read_bytes(), PATTERN)
        self.assertEqual((self.root / TABLE_REL).read_bytes(), PATTERN)
        self.assertFalse(list(self.root.rglob("*.part*")))
        log = (self.root / "curl.log").read_text().splitlines()
        self.assertFalse(any("--range" in line for line in log))
        self.assertEqual(sum(1 for line in log if " -o " in f" {line}"), 2)

    def test_preflight_does_not_stream_oversized_ignored_range_response(self):
        r = self.run_small("--no-check", env={"RANGE_IGNORED": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("falling back", r.stdout)
        self.assertEqual((self.root / MODEL_REL).read_bytes(), PATTERN)
        self.assertEqual((self.root / TABLE_REL).read_bytes(), PATTERN)
        self.assertFalse(list(self.root.rglob("*.part*")))
        log = (self.root / "curl.log").read_text()
        self.assertNotIn("preflight-streamed-oversized-body", log)
        self.assertFalse(any("--range" in line for line in log.splitlines()))

    def test_ignored_range_after_probe_is_capped_and_falls_back(self):
        r = self.run_small("--no-check", env={"RANGE_IGNORED_AFTER_PROBE": "1", "RANGE_BIG": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("falling back", r.stdout)
        self.assertEqual((self.root / MODEL_REL).read_bytes(), PATTERN)
        self.assertEqual((self.root / TABLE_REL).read_bytes(), PATTERN)
        self.assertFalse(list(self.root.rglob("*.part*")))
        log = (self.root / "curl.log").read_text()
        lines = log.splitlines()
        self.assertNotIn("full", log)
        self.assertEqual(len([line for line in lines if "--range" in line]), 8)
        self.assertEqual(sum(1 for line in lines if " -o " in f" {line} "), 2)
