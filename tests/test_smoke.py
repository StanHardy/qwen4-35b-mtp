import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import presets
import smoke
from tests import helpers

ROOT = Path(__file__).resolve().parent.parent
SMOKE = ROOT / "smoke.py"
SHARED_PRESETS = helpers.SHARED_PRESETS
PRESET_NAMES = helpers.PRESET_NAMES
DEFAULT_PRESET = helpers.DEFAULT_PRESET
OTHER_PRESET = helpers.OTHER_PRESET
FAST_PRESET = helpers.FAST_PRESET
SLOW_PRESET = helpers.SLOW_PRESET

FAKE_SERVE_PY = r'''import http.server
import json
import os
import signal
import sys
import threading
import time


def stop(signum, frame):
    os._exit(0)


for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
    if hasattr(signal, name):
        try:
            signal.signal(getattr(signal, name), stop)
        except (OSError, ValueError, RuntimeError):
            pass

args = sys.argv[1:]
port = 8080
for i, a in enumerate(args):
    if a == "--port" and i + 1 < len(args):
        port = int(args[i + 1])
if os.environ.get("FAKE_SERVE_ARGS"):
    with open(os.environ["FAKE_SERVE_ARGS"], "w", encoding="utf-8") as fh:
        fh.write(json.dumps(args))
if os.environ.get("FAKE_PID_FILE"):
    with open(os.environ["FAKE_PID_FILE"], "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))
mode = os.environ.get("FAKE_MODE", "ok")
print("starting fake server", flush=True)
if mode == "exit_early":
    print("fatal load error", file=sys.stderr, flush=True)
    sys.exit(2)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health" and mode != "no_health":
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(503 if mode == "no_health" else 404)
            self.end_headers()

    def log_message(self, fmt, *args):
        pass


if mode != "no_health":
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
    except OSError as e:
        print(f"bind failed: {e}", flush=True)
        sys.exit(3)
if mode != "no_serving":
    print(f"serving qwen4-35b-a3b at http://127.0.0.1:{port}/v1 (OpenAI compatible)",
          flush=True)
while True:
    time.sleep(0.2)
'''

FAKE_PROBE_PY = r'''import json
import os
import sys
from pathlib import Path

if os.environ.get("FAKE_PROBE_ARGS"):
    Path(os.environ["FAKE_PROBE_ARGS"]).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
mode = os.environ.get("FAKE_PROBE_MODE", "ok")
if mode == "fail":
    print("probe broke", file=sys.stderr)
    sys.exit(3)
if mode == "slow":
    import time
    time.sleep(30)
    sys.exit(0)
if mode == "bad_json":
    print("not json")
    sys.exit(0)
if mode == "zero":
    print(json.dumps({"median_tok_s": 0.0}))
    sys.exit(0)
if mode == "non_numeric":
    print(json.dumps({"median_tok_s": "fast"}))
    sys.exit(0)
print(json.dumps({
    "url": sys.argv[1], "build": "fake build", "gpu": "Fake GPU", "runs": 1,
    "speeds": [60.0], "median_tok_s": 60.0, "mean_tok_s": 61.0,
    "draft_n": 10, "draft_n_accepted": 8, "acceptance": 0.8,
    "prompt_source": "default",
}))
'''


free_port = helpers.free_port


def pid_alive(pid):
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                           capture_output=True, text=True, timeout=15)
        for line in r.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit() and int(parts[1]) == int(pid):
                return True
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copy(SMOKE, self.root / "smoke.py")
        shutil.copy(ROOT / "presets.py", self.root / "presets.py")
        shutil.copy(ROOT / "proctree.py", self.root / "proctree.py")
        (self.root / "rtx-3060").mkdir()
        shutil.copy(ROOT / "rtx-3060" / "presets.conf", self.root / "rtx-3060" / "presets.conf")
        (self.root / "rtx-3060" / "fake_serve.py").write_text(FAKE_SERVE_PY, encoding="utf-8")
        self.serve_sh = self.root / "rtx-3060" / "serve.sh"
        py = shlex.quote(Path(sys.executable).as_posix())
        self.serve_sh.write_text(
            "#!/usr/bin/env bash\n"
            'HERE=$(cd "$(dirname "$0")" && pwd)\n'
            f'exec {py} "$HERE/fake_serve.py" "$@"\n',
            encoding="utf-8", newline="\n")
        os.chmod(self.serve_sh, 0o755)
        (self.root / "probe.py").write_text(FAKE_PROBE_PY, encoding="utf-8")
        self.pid_file = self.root / "fake.pid"
        self.serve_args = self.root / "serve.args"
        self.probe_args = self.root / "probe.args"
        self.tempbox = self.root / "smoketmp"
        self.tempbox.mkdir()

    def run_smoke(self, *args, env=None):
        e = dict(os.environ)
        e.update({
            "FAKE_PID_FILE": str(self.pid_file),
            "FAKE_SERVE_ARGS": str(self.serve_args),
            "FAKE_PROBE_ARGS": str(self.probe_args),
            "TMPDIR": str(self.tempbox),
            "TEMP": str(self.tempbox),
            "TMP": str(self.tempbox),
        })
        e.update(env or {})
        return subprocess.run([sys.executable, str(self.root / "smoke.py"), *args],
                              capture_output=True, text=True, timeout=40, env=e, cwd=str(self.root))

    def server_pid(self):
        self.assertTrue(self.pid_file.exists(), "fake server did not write its pid file")
        return int(self.pid_file.read_text(encoding="utf-8").strip())

    def assert_dead(self, pid):
        for _ in range(50):
            if not pid_alive(pid):
                return
            time.sleep(0.1)
        self.fail(f"fake server pid {pid} is still alive")

    def assert_clean(self):
        self.assertEqual(list(self.tempbox.iterdir()), [],
                         "smoke.py left its temporary log directory behind")

    def test_parse_accepts_shared_presets(self):
        self.assertEqual(smoke.parse_args([]).preset, DEFAULT_PRESET["name"])
        for name in PRESET_NAMES:
            self.assertEqual(smoke.parse_args(["--preset", name]).preset, name)
        official = smoke.parse_args(["--official"])
        self.assertFalse(official.uncensored)
        self.assertIn("--official", smoke.serve_command(official))

    def test_help_and_validation(self):
        r = self.run_smoke("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        for text in ("Usage:", "--preset", "--port", "--runs", "--uncensored",
                     "--fast-prefill", "--model", "--timeout", "--json"):
            self.assertIn(text, r.stdout)
        for name in PRESET_NAMES:
            self.assertIn(name, r.stdout)
        cases = [
            (("--preset",), "--preset needs a name"),
            (("--preset", "not-a-preset"), "--preset must be one of"),
            (("--port", "0"), "--port must be 1 to 65535"),
            (("--port", "abc"), "--port takes a whole number"),
            (("--runs", "0"), "--runs must be at least 1"),
            (("--timeout", "0"), "--timeout must be at least 1"),
            (("--model",), "--model needs a value"),
            (("--bogus",), "unknown argument --bogus"),
            (("extra",), "unexpected argument extra"),
        ]
        if FAST_PRESET and SLOW_PRESET:
            cases.append((("--preset", SLOW_PRESET["name"], "--fast-prefill"),
                          presets.fast_prefill_message(SHARED_PRESETS)))
        for argv, expected in cases:
            r = self.run_smoke(*argv)
            self.assertEqual(r.returncode, 1, (argv, r.stderr))
            self.assertIn("smoke.py: ", r.stderr)
            self.assertIn(expected, r.stderr)
            self.assertFalse(self.serve_args.exists(), argv)
            self.assertFalse(self.probe_args.exists(), argv)

    def test_success_text_runs_probe_and_cleans_up(self):
        port = free_port()
        p = OTHER_PRESET
        r = self.run_smoke("--preset", p["name"], "--port", str(port), "--runs", "2",
                           "--uncensored", "--model", "m.gguf", "--timeout", "10")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"smoke   ok: http://127.0.0.1:{port}", r.stdout)
        self.assertIn(f"preset  {p['name']}, 2 runs, median 60.0 tok/s", r.stdout)
        self.assertIn("build   fake build", r.stdout)
        self.assertIn("gpu     Fake GPU", r.stdout)
        self.assertEqual(r.stderr, "")
        self.assertEqual(json.loads(self.probe_args.read_text(encoding="utf-8")),
                         [f"http://127.0.0.1:{port}", "--runs", "2", "--json"])
        serve_args = json.loads(self.serve_args.read_text(encoding="utf-8"))
        for token in (p["name"], "--uncensored", "--model", "m.gguf", "--port", str(port)):
            self.assertIn(token, serve_args)
        self.assertNotIn("--no-mtp", serve_args)
        self.assertNotIn("--fast-prefill", serve_args)
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_json_output_is_one_object(self):
        if FAST_PRESET is None:
            self.skipTest("no shared preset supports --fast-prefill")
        port = free_port()
        r = self.run_smoke("--preset", FAST_PRESET["name"], "--fast-prefill", "--json",
                           "--port", str(port), "--timeout", "10")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, r.stdout)
        data = json.loads(lines[0])
        self.assertTrue(data["ok"])
        self.assertEqual(data["url"], f"http://127.0.0.1:{port}")
        self.assertEqual(data["preset"], FAST_PRESET["name"])
        self.assertEqual(data["runs"], 1)
        self.assertTrue(data["uncensored"])
        self.assertTrue(data["fast_prefill"])
        self.assertEqual(data["probe"]["median_tok_s"], 60.0)
        serve_args = json.loads(self.serve_args.read_text(encoding="utf-8"))
        self.assertIn("--fast-prefill", serve_args)
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_hyphen_model_value_is_not_help(self):
        port = free_port()
        r = self.run_smoke("--model", "-h", "--port", str(port), "--timeout", "10")
        self.assertEqual(r.returncode, 0, r.stderr)
        serve_args = json.loads(self.serve_args.read_text(encoding="utf-8"))
        self.assertEqual(serve_args[serve_args.index("--model") + 1], "-h")
        self.assert_dead(self.server_pid())

    def test_custom_preset_default_flows_to_serve(self):
        (self.root / "rtx-3060" / "presets.conf").write_text(
            "custom 4096 f16 2 0 1000 0 0 0\n", encoding="utf-8")
        port = free_port()
        r = self.run_smoke("--port", str(port), "--timeout", "10")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("preset  custom, 1 run, median 60.0 tok/s", r.stdout)
        serve_args = json.loads(self.serve_args.read_text(encoding="utf-8"))
        self.assertIn("custom", serve_args)
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_env_presets_file_override(self):
        path = self.root / "other.conf"
        path.write_text("other 4096 f16 2 0 1000 0 0 0\n", encoding="utf-8")
        port = free_port()
        r = self.run_smoke("--json", "--port", str(port), "--timeout", "10",
                           env={"QWEN4_PRESETS_FILE": str(path)})
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["preset"], "other")
        serve_args = json.loads(self.serve_args.read_text(encoding="utf-8"))
        self.assertIn("other", serve_args)
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_exit_before_ready_reports_log_tail(self):
        r = self.run_smoke("--port", str(free_port()), "--timeout", "10",
                           env={"FAKE_MODE": "exit_early"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("smoke.py: serve.sh exited with code 2 before it was ready", r.stderr)
        self.assertIn("--- serve.sh output ---", r.stderr)
        self.assertIn("starting fake server", r.stderr)
        self.assertIn("fatal load error", r.stderr)
        self.assertFalse(self.probe_args.exists())
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_timeout_without_serving_line_stops_server(self):
        r = self.run_smoke("--port", str(free_port()), "--timeout", "1",
                           env={"FAKE_MODE": "no_serving"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("smoke.py: serve.sh wasn't ready after 1 seconds", r.stderr)
        self.assertIn("--- serve.sh output ---", r.stderr)
        self.assertIn("starting fake server", r.stderr)
        self.assertFalse(self.probe_args.exists())
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_timeout_without_health_stops_server(self):
        r = self.run_smoke("--port", str(free_port()), "--timeout", "1",
                           env={"FAKE_MODE": "no_health"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("smoke.py: serve.sh wasn't ready after 1 seconds", r.stderr)
        self.assertIn("serving qwen4-35b-a3b", r.stderr)
        self.assertFalse(self.probe_args.exists())
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_probe_timeout_stops_server(self):
        r = self.run_smoke("--port", str(free_port()), "--timeout", "10", "--probe-timeout", "1",
                           env={"FAKE_PROBE_MODE": "slow"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("smoke.py: probe.py timed out after 1 seconds", r.stderr)
        self.assertIn("--- serve.sh output ---", r.stderr)
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_probe_timeout_is_separate_from_ready_timeout(self):
        r = self.run_smoke("--port", str(free_port()), "--timeout", "2",
                           "--probe-timeout", "1", env={"FAKE_PROBE_MODE": "slow"})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("smoke.py: probe.py timed out after 1 seconds", r.stderr)
        self.assertIn("--- serve.sh output ---", r.stderr)
        self.assert_dead(self.server_pid())
        self.assert_clean()

    def test_probe_timeout_help_and_validation(self):
        h = self.run_smoke("--help")
        self.assertEqual(h.returncode, 0, h.stderr)
        self.assertIn("--probe-timeout", h.stdout)
        r = self.run_smoke("--probe-timeout", "0")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("smoke.py: --probe-timeout must be at least 1", r.stderr)
        self.assertFalse(self.serve_args.exists())
        self.assertFalse(self.probe_args.exists())

    def test_tail_file_is_bounded(self):
        log = self.root / "big.log"
        log.write_text("".join(f"line {i}\n" for i in range(80000)), encoding="utf-8")
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("read full log")):
            self.assertEqual(smoke.tail_file(log, 2), "line 79998\nline 79999")
        size = log.stat().st_size
        with open(log, "a", encoding="utf-8") as fh:
            fh.write("after\n")
        self.assertEqual(smoke.read_new_log(log, size), ("after\n", log.stat().st_size))
        self.assertEqual(smoke.read_new_log(log, log.stat().st_size), ("", log.stat().st_size))

    def test_wait_for_ready_failure_reads_incrementally_and_tails(self):
        log = self.root / "serve.log"
        lines = ["serving qwen4-35b-a3b at http://127.0.0.1:8080/v1"]
        lines += [f"line {i}" for i in range(5000)]
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = mock.Mock()
        proc.poll.return_value = 3
        with mock.patch.object(smoke, "health_ok", return_value=False), \
             mock.patch.object(Path, "read_text", side_effect=AssertionError("read full log")):
            with self.assertRaises(smoke.SmokeError) as cm:
                smoke.wait_for_ready(log, proc, 8080, 1)
        self.assertIn("exited with code 3", str(cm.exception))
        self.assertIn("line 4999", str(cm.exception))
        self.assertNotIn("line 100\n", str(cm.exception))

    def test_cleanup_failure_reports_pid(self):
        opts = smoke.parse_args(["--runs", "1"])
        proc = mock.Mock(pid=4321)
        with mock.patch.object(smoke.proctree, "start_popen", return_value=proc), \
             mock.patch.object(smoke.proctree, "snapshot_descendants",
                               return_value={4321}) as snap, \
             mock.patch.object(smoke, "wait_for_ready"), \
             mock.patch.object(smoke, "run_probe", return_value={"median_tok_s": 60.0}), \
             mock.patch.object(smoke, "stop_server", return_value=False) as stop:
            with self.assertRaises(smoke.SmokeError) as cm:
                smoke.run_smoke(opts)
        self.assertEqual(snap.call_args.args[0], proc.pid)
        self.assertEqual(stop.call_args.args, (proc, {4321}))
        self.assertIn("serve.sh did not stop after kill (pid 4321)", str(cm.exception))

    def test_probe_failures_stop_server(self):
        cases = [
            ("fail", "probe.py failed with code 3: probe broke"),
            ("bad_json", "probe.py did not print one JSON object"),
            ("zero", "probe.py JSON has no positive numeric median_tok_s"),
            ("non_numeric", "probe.py JSON has no positive numeric median_tok_s"),
        ]
        for mode, expected in cases:
            with self.subTest(mode=mode):
                for path in (self.pid_file, self.serve_args, self.probe_args):
                    if path.exists():
                        path.unlink()
                r = self.run_smoke("--port", str(free_port()), "--timeout", "10",
                                   env={"FAKE_PROBE_MODE": mode})
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("smoke.py: " + expected, r.stderr)
                self.assertIn("--- serve.sh output ---", r.stderr)
                self.assert_dead(self.server_pid())
                self.assert_clean()


class LiveSmokeTest(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("QWEN4_LIVE_SMOKE") == "1",
                         "set QWEN4_LIVE_SMOKE=1 to run the real GPU/model smoke test")
    def test_live_smoke(self):
        r = subprocess.run([sys.executable, str(SMOKE), "--timeout", "1800", "--runs", "1"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=3600)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("smoke   ok:", r.stdout)


if __name__ == "__main__":
    unittest.main()
