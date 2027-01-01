import contextlib
import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import proctree
import serverctl
from tests import helpers

ROOT = Path(__file__).resolve().parent.parent
BASH = helpers.BASH
free_port = helpers.free_port


def bash_path(path):
    raw = str(Path(path).resolve())
    if os.name == "nt" and len(raw) > 1 and raw[1] == ":":
        return "/" + raw[0].lower() + raw[2:].replace("\\", "/")
    return raw


HELPER = """import http.server
import os
import sys

if len(sys.argv) > 2 and sys.argv[2]:
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass

class Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = True

Server(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""

FAKE_SERVE = """#!/usr/bin/env bash
port=8080
while [ $# -gt 0 ]; do
  case $1 in
    --port) port=$2; shift 2 ;;
    *) shift ;;
  esac
done
mode=${FAKE_SERVE_MODE:-serve}
echo "fake serve start mode=$mode port=$port"
if [ "$mode" = exit ]; then
  echo "fake serve failed to start" >&2
  exit 7
fi
if [ "$mode" = never ]; then
  echo "fake serve loading"
  sleep 40
  exit 0
fi
"${FAKE_PY:?}" "${FAKE_HELPER:?}" "$port" "${FAKE_CHILD_PID_FILE:-}" &
child=$!
trap 'kill "$child" 2>/dev/null; wait "$child" 2>/dev/null; exit 0' TERM INT
echo "serving qwen4-35b-a3b at http://127.0.0.1:$port/v1 (OpenAI compatible), window 32,768"
wait "$child"
"""


class ServerctlTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copy(ROOT / "serverctl.py", self.root / "serverctl.py")
        shutil.copy(ROOT / "proctree.py", self.root / "proctree.py")
        self.state_dir = self.root / "state"
        self.helper = self.root / "fake_http.py"
        self.helper.write_text(HELPER, encoding="utf-8")
        (self.root / "rtx-3060").mkdir()
        self.serve = self.root / "rtx-3060" / "serve.sh"
        self.serve.write_text(FAKE_SERVE, encoding="utf-8")
        os.chmod(self.serve, 0o755)
        self.addCleanup(self.cleanup_server)

    def env(self, **extra):
        e = dict(os.environ)
        e.update({
            "QWEN4_SERVERCTL_DIR": str(self.state_dir),
            "FAKE_PY": bash_path(sys.executable),
            "FAKE_HELPER": str(self.helper),
            "FAKE_SERVE_MODE": "serve",
        })
        e.update(extra)
        return e

    def run_ctl(self, *args, env=None, timeout=30, script=None):
        return subprocess.run(
            [sys.executable, str(script or self.root / "serverctl.py"), *args],
            capture_output=True, text=True, timeout=timeout,
            env=self.env(**(env or {})),
        )

    def cleanup_server(self):
        try:
            subprocess.run(
                [sys.executable, str(self.root / "serverctl.py"), "stop", "--timeout", "2"],
                capture_output=True, text=True, timeout=15, env=self.env(),
            )
        except Exception:
            pass

    def start(self, *extra, env=None, wait="15"):
        port = str(free_port())
        r = self.run_ctl("start", "--wait-timeout", wait, "--port", port, *extra, env=env)
        return r, port

    def write_state(self, data):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / "server.json").write_text(json.dumps(data), encoding="utf-8")

    def test_start_status_stop_lifecycle(self):
        r, port = self.start("--uncensored")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("running pid", r.stdout)
        self.assertIn(f"http://127.0.0.1:{port}/v1", r.stdout)
        state = json.loads((self.state_dir / "server.json").read_text(encoding="utf-8"))
        pid = state["pid"]
        self.assertTrue(serverctl.pid_alive(pid))
        self.assertEqual(state["url"], f"http://127.0.0.1:{port}/v1")
        self.assertEqual(state["port"], int(port))
        self.assertEqual(state["health_url"], f"http://127.0.0.1:{port}/health")
        self.assertTrue(state["identity"])
        self.assertIn("--uncensored", state["command"])
        self.assertTrue(state["started"])
        self.assertTrue(Path(state["log"]).is_file())

        st = self.run_ctl("status")
        self.assertEqual(st.returncode, 0, st.stdout + st.stderr)
        self.assertIn(f"running pid {pid}", st.stdout)
        self.assertIn(f"http://127.0.0.1:{port}/v1", st.stdout)
        self.assertIn(state["log"], st.stdout)

        stop = self.run_ctl("stop")
        self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
        self.assertIn("stopped", stop.stdout)
        self.assertFalse((self.state_dir / "server.json").exists())
        self.assertFalse(serverctl.pid_alive(pid))

        st2 = self.run_ctl("status")
        self.assertEqual(st2.returncode, 1)
        self.assertIn("stopped", st2.stdout)

    @unittest.skipUnless(os.name == "nt", "Windows process tree")
    def test_stop_kills_child_process_on_windows(self):
        child_file = self.root / "child.pid"
        r, port = self.start(env={"FAKE_CHILD_PID_FILE": str(child_file)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        deadline = time.time() + 5
        while time.time() < deadline and not (child_file.is_file() and child_file.read_text().strip()):
            time.sleep(0.05)
        self.assertTrue(child_file.is_file() and child_file.read_text().strip(),
                        "child pid was not written")
        child_pid = int(child_file.read_text().strip())

        def stop_child():
            if proctree.pid_alive(child_pid):
                proctree.stop_pid(child_pid, 2)

        self.addCleanup(stop_child)
        self.assertTrue(proctree.pid_alive(child_pid))
        stop = self.run_ctl("stop")
        self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
        self.assertFalse(proctree.pid_alive(child_pid))

    def test_start_refuses_when_already_running(self):
        first, port = self.start()
        self.assertEqual(first.returncode, 0, first.stderr)
        second, other_port = self.start()
        self.assertEqual(second.returncode, 1)
        self.assertIn("already running", second.stderr)
        state = json.loads((self.state_dir / "server.json").read_text(encoding="utf-8"))
        self.assertEqual(state["port"], int(port))
        self.assertNotEqual(state["port"], int(other_port))
        st = self.run_ctl("status")
        self.assertEqual(st.returncode, 0, st.stdout + st.stderr)

    def test_start_timeout_stops_process_and_cleans_state(self):
        r, _ = self.start(env={"FAKE_SERVE_MODE": "never"}, wait="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("wasn't ready after 1 seconds", r.stderr)
        self.assertIn("fake serve loading", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertFalse((self.state_dir / "server.json").exists())
        st = self.run_ctl("status")
        self.assertEqual(st.returncode, 1)
        self.assertIn("stopped", st.stdout)

    def test_start_early_exit_reports_code_and_log(self):
        r, _ = self.start(env={"FAKE_SERVE_MODE": "exit"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("exited with code 7 before it was ready", r.stderr)
        self.assertIn("fake serve failed to start", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertFalse((self.state_dir / "server.json").exists())

    def test_stop_is_idempotent_and_cleans_stale_state(self):
        r = self.run_ctl("stop")
        self.assertEqual(r.returncode, 0)
        self.assertIn("not running", r.stdout)

        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait(timeout=10)
        self.write_state({"pid": dead.pid, "command": [BASH], "log": str(self.state_dir / "server.log"),
                          "started": "today", "url": None, "port": None, "health_url": None})
        r2 = self.run_ctl("stop")
        self.assertEqual(r2.returncode, 0)
        self.assertIn("not running", r2.stdout)
        self.assertFalse((self.state_dir / "server.json").exists())

        self.write_state({"pid": dead.pid, "command": [BASH], "log": str(self.state_dir / "server.log"),
                          "started": "today", "url": None, "port": None, "health_url": None})
        st = self.run_ctl("status")
        self.assertEqual(st.returncode, 1)
        self.assertIn("stopped", st.stdout)
        self.assertFalse((self.state_dir / "server.json").exists())

    def test_stale_pid_identity_is_not_treated_as_running(self):
        port = free_port()
        state = {
            "pid": os.getpid(),
            "identity": "win:1",
            "command": [BASH],
            "log": str(self.state_dir / "server.log"),
            "started": "today",
            "url": f"http://127.0.0.1:{port}/v1",
            "port": port,
            "health_url": f"http://127.0.0.1:{port}/health",
        }
        self.write_state(state)
        st = self.run_ctl("status")
        self.assertEqual(st.returncode, 1)
        self.assertIn("stopped", st.stdout)
        self.assertFalse((self.state_dir / "server.json").exists())
        self.write_state(state)
        sp = self.run_ctl("stop")
        self.assertEqual(sp.returncode, 0)
        self.assertIn("not running", sp.stdout)
        self.assertTrue(serverctl.pid_alive(os.getpid()))

    def test_status_reports_unhealthy_without_killing_process(self):
        port = free_port()
        self.write_state({
            "pid": os.getpid(),
            "command": [BASH],
            "log": str(self.state_dir / "server.log"),
            "started": "today",
            "url": f"http://127.0.0.1:{port}/v1",
            "port": port,
            "health_url": f"http://127.0.0.1:{port}/health",
        })
        try:
            st = self.run_ctl("status")
            self.assertEqual(st.returncode, 1)
            self.assertIn("unhealthy", st.stdout)
            self.assertIn(f"pid {os.getpid()}", st.stdout)
            self.assertNotIn("Traceback", st.stderr)
            self.assertTrue(serverctl.pid_alive(os.getpid()))
        finally:
            (self.state_dir / "server.json").unlink(missing_ok=True)

    def test_logs_prints_path_and_tail(self):
        r, _ = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        log_path = self.state_dir / "server.log"
        r_all = self.run_ctl("logs")
        self.assertEqual(r_all.returncode, 0, r_all.stderr)
        self.assertIn(str(log_path), r_all.stdout)
        self.assertIn("serving qwen4-35b-a3b", r_all.stdout)
        r_one = self.run_ctl("logs", "--lines", "1")
        self.assertEqual(r_one.returncode, 0, r_one.stderr)
        self.assertIn(str(log_path), r_one.stdout)
        self.assertIn("serving qwen4-35b-a3b", r_one.stdout)
        self.assertNotIn("fake serve start", r_one.stdout)
        r_zero = self.run_ctl("logs", "--lines", "0")
        self.assertEqual(r_zero.returncode, 0, r_zero.stderr)
        self.assertEqual(r_zero.stdout.strip(), f"log     {log_path}")
        self.run_ctl("stop")
        self.assertEqual(self.run_ctl("logs", "--lines", "1").returncode, 0)

    def test_corrupt_state_is_cleaned(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / "server.json").write_text("{bad json", encoding="utf-8")
        st = self.run_ctl("status")
        self.assertEqual(st.returncode, 1)
        self.assertIn("stopped", st.stdout)
        self.assertFalse((self.state_dir / "server.json").exists())

    def test_help_and_bad_arguments_are_clean(self):
        h = self.run_ctl("--help")
        self.assertEqual(h.returncode, 0)
        self.assertIn("Usage:", h.stdout)
        for word in ("start", "status", "stop", "logs", "--wait-timeout"):
            self.assertIn(word, h.stdout)
        h2 = self.run_ctl("start", "--help")
        self.assertEqual(h2.returncode, 0)
        self.assertIn("Usage:", h2.stdout)
        bad = [
            ([], "missing command"),
            (["bogus"], "unknown command bogus"),
            (["start", "--wait-timeout"], "--wait-timeout needs SECS"),
            (["start", "--wait-timeout", "abc"], "--wait-timeout takes a whole number"),
            (["start", "--wait-timeout", "0"], "--wait-timeout must be at least 1"),
            (["stop", "--timeout", "0"], "--timeout must be at least 1"),
            (["stop", "--timeout"], "--timeout needs SECS"),
            (["logs", "--lines", "-1"], "--lines must be 0 to 1000000"),
            (["logs", "--lines"], "--lines needs a number"),
            (["status", "extra"], "status takes no arguments"),
        ]
        for args, text in bad:
            r = self.run_ctl(*args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(text, r.stderr, args)
            self.assertNotIn("Traceback", r.stderr, args)

    def test_wait_ready_rejects_health_then_exit(self):
        log = self.root / "serve.log"
        log.write_text("serving qwen4-35b-a3b at http://127.0.0.1:1234/v1 (OpenAI compatible)\n",
                       encoding="utf-8")
        proc = mock.Mock()
        proc.poll.side_effect = [None, 1]
        with mock.patch.object(serverctl, "http_ok", return_value=True), \
             mock.patch.object(serverctl.time, "sleep"):
            with self.assertRaises(serverctl.CtlError) as cm:
                serverctl.wait_ready(log, proc, 5)
        self.assertIn("exited with code 1", str(cm.exception))

    def test_start_lock_rejects_concurrent_and_recovers_stale(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        lock = self.state_dir / "start.lock"
        lock.write_text(str(os.getpid()), encoding="utf-8")
        r = self.run_ctl("start", "--wait-timeout", "1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("another serverctl.py start is in progress", r.stderr)
        self.assertTrue(lock.exists())
        self.assertFalse((self.state_dir / "server.log").exists())
        self.assertFalse((self.state_dir / "server.json").exists())
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait(timeout=10)
        lock.write_text(str(dead.pid), encoding="utf-8")
        r, port = self.start(wait="10")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(lock.exists())
        self.run_ctl("stop")

    def test_state_alive_requires_identity_match_when_recorded(self):
        state = {"pid": os.getpid(), "identity": "win:1"}
        with mock.patch.object(serverctl.proctree, "process_start_stamp", return_value=None):
            self.assertFalse(serverctl.state_alive(state))
        with mock.patch.object(serverctl.proctree, "process_start_stamp", return_value="win:1"):
            self.assertTrue(serverctl.state_alive(state))
        with mock.patch.object(serverctl.proctree, "process_start_stamp", return_value="win:2"):
            self.assertFalse(serverctl.state_alive(state))

    def test_cleanup_failure_keeps_state_and_http_exception_is_unhealthy(self):
        state_file = self.state_dir / "server.json"
        proc = mock.Mock(pid=4242)
        err = io.StringIO()
        with mock.patch.object(serverctl, "SERVE", self.serve), \
             mock.patch.dict(os.environ, {"QWEN4_SERVERCTL_DIR": str(self.state_dir)}), \
             mock.patch.object(serverctl.subprocess, "Popen", return_value=proc), \
             mock.patch.object(serverctl.proctree, "process_start_stamp", return_value="id1"), \
             mock.patch.object(serverctl, "wait_ready",
                               side_effect=serverctl.CtlError("serve.sh wasn't ready after 1 seconds")), \
             mock.patch.object(serverctl, "stop_proc", return_value=False), \
             contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                serverctl.cmd_start(["--wait-timeout", "1"])
        self.assertEqual(cm.exception.code, 1)
        self.assertTrue(state_file.exists())
        self.assertIn("process 4242 did not stop", err.getvalue())
        self.assertIn("wasn't ready after 1 seconds", err.getvalue())
        with mock.patch.object(serverctl.urllib.request, "urlopen",
                               side_effect=http.client.HTTPException("bad status")):
            self.assertFalse(serverctl.http_ok("http://127.0.0.1:1/health", timeout=0.1))

    def test_wait_timeout_after_serve_args_is_extracted(self):
        self.assertEqual(
            serverctl.parse_start(["--port", "8080", "--wait-timeout", "10", "--uncensored"]),
            (10, ["--port", "8080", "--uncensored"]))
        self.assertEqual(serverctl.parse_start(["--wait-timeout", "10", "--", "--wait-timeout", "5"]),
                         (10, ["--", "--wait-timeout", "5"]))
        with self.assertRaises(SystemExit) as cm:
            serverctl.parse_start(["--wait-timeout", "5", "--port", "8080", "--wait-timeout", "6"])
        self.assertEqual(cm.exception.code, 2)

    def test_wait_ready_and_cmd_logs_avoid_full_reads(self):
        log = self.root / "ready.log"
        log.write_text("serving qwen4-35b-a3b at http://127.0.0.1:1/v1\n", encoding="utf-8")
        proc = mock.Mock()
        proc.poll.return_value = None
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("read whole log")), \
             mock.patch.object(serverctl, "http_ok", return_value=True):
            found = serverctl.wait_ready(log, proc, 1)
        self.assertEqual(found[0], "http://127.0.0.1:1/v1")
        logs_dir = self.root / "logs_only_state"
        logs_dir.mkdir()
        big = logs_dir / "server.log"
        big.write_text("".join(f"line {i}\n" for i in range(1, 60001)), encoding="utf-8")
        real_read_text = Path.read_text
        def read_text_except_log(path, *args, **kwargs):
            if path.name == "server.log":
                raise AssertionError("read whole log")
            return real_read_text(path, *args, **kwargs)
        out = io.StringIO()
        with mock.patch.object(Path, "read_text", read_text_except_log), \
             mock.patch.dict(os.environ, {"QWEN4_SERVERCTL_DIR": str(logs_dir)}), \
             contextlib.redirect_stdout(out):
            code = serverctl.cmd_logs(["--lines", "2"])
        self.assertEqual(code, 0)
        self.assertIn("line 59999\nline 60000", out.getvalue())

    def test_incremental_log_helpers(self):
        log = self.root / "big.log"
        log.write_text("".join(f"line {i}\n" for i in range(1, 60001)), encoding="utf-8")
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("read whole log")):
            self.assertEqual(serverctl.tail_file(log, 2), "line 59999\nline 60000")
        size = log.stat().st_size
        self.assertEqual(serverctl.read_new_log(log, size), ("", size))
        with open(log, "a", encoding="utf-8") as fh:
            fh.write("line 60001\n")
        text, offset = serverctl.read_new_log(log, size)
        self.assertEqual(text, "line 60001\n")
        self.assertGreater(offset, size)

    def test_logs_missing_and_missing_serve_are_clean(self):
        r = self.run_ctl("logs")
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't read log", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

        lonely = self.root / "lonely"
        lonely.mkdir()
        shutil.copy(ROOT / "serverctl.py", lonely / "serverctl.py")
        shutil.copy(ROOT / "proctree.py", lonely / "proctree.py")
        r2 = self.run_ctl("start", script=lonely / "serverctl.py")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("serve.sh not found", r2.stderr)
        self.assertNotIn("Traceback", r2.stderr)


if __name__ == "__main__":
    unittest.main()
