import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import proctree


class ProctreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def wait_for_pid(self, path, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if path.is_file() and path.read_text(encoding="utf-8").strip():
                return int(path.read_text(encoding="utf-8").strip())
            time.sleep(0.05)
        self.fail(f"pid file {path} was not written")

    def kill_leftover(self, pid):
        if proctree.pid_alive(pid):
            proctree.stop_pid(pid, timeout=1)

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_posix_stop_popen_kills_group_after_leader_exits(self):
        script = self.root / "group.py"
        script.write_text(
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "open(sys.argv[1], 'w').write(str(child.pid))\n"
            "time.sleep(0.2)\n",
            encoding="utf-8")
        pidfile = self.root / "child.pid"
        proc = proctree.start_popen([sys.executable, str(script), str(pidfile)],
                                    cwd=str(self.root))
        self.assertEqual(proc.wait(timeout=5), 0)
        child = self.wait_for_pid(pidfile)
        self.addCleanup(self.kill_leftover, child)
        self.assertTrue(proctree.pid_alive(child))
        self.assertTrue(proctree.stop_popen(proc, timeout=3))
        self.assertFalse(proctree.pid_alive(child))

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_posix_stop_popen_kills_term_ignoring_group(self):
        script = self.root / "ignore.py"
        script.write_text(
            "import signal, subprocess, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "child = subprocess.Popen([sys.executable, '-c', "
            "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'])\n"
            "open(sys.argv[1], 'w').write(str(child.pid))\n"
            "time.sleep(60)\n",
            encoding="utf-8")
        pidfile = self.root / "child.pid"
        proc = proctree.start_popen([sys.executable, str(script), str(pidfile)],
                                    cwd=str(self.root))
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        child = self.wait_for_pid(pidfile)
        self.addCleanup(self.kill_leftover, child)
        self.assertTrue(proctree.pid_alive(proc.pid))
        self.assertTrue(proctree.pid_alive(child))
        self.assertTrue(proctree.stop_popen(proc, timeout=1))
        self.assertFalse(proctree.pid_alive(child))

    @unittest.skipUnless(os.name == "nt", "Windows job objects")
    def test_windows_stop_popen_kills_children_when_parent_exited(self):
        script = self.root / "win_parent.py"
        script.write_text(
            "import os, subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "open(sys.argv[1], 'w').write(str(child.pid))\n"
            "while not os.path.exists(sys.argv[2]):\n"
            "    time.sleep(0.05)\n",
            encoding="utf-8")
        pidfile = self.root / "child.pid"
        sentinel = self.root / "go"
        proc = proctree.start_popen([sys.executable, str(script), str(pidfile), str(sentinel)],
                                    cwd=str(self.root))
        child = self.wait_for_pid(pidfile)
        self.addCleanup(self.kill_leftover, child)
        known = proctree.snapshot_descendants(proc.pid)
        self.assertIn(child, known)
        sentinel.write_text("go", encoding="utf-8")
        self.assertEqual(proc.wait(timeout=5), 0)
        self.assertTrue(proctree.stop_popen(proc, timeout=5, known_pids=known))
        self.assertFalse(proctree.pid_alive(child))
        self.assertIsNone(getattr(proc, "_proctree_job", None))

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_stop_popen_returns_false_when_group_stays_alive(self):
        proc = mock.Mock(pid=4321)
        proc.poll.return_value = None
        proc.wait.side_effect = subprocess.TimeoutExpired([], 1)
        clock = [0.0]

        def tick():
            clock[0] += 10.0
            return clock[0]

        with mock.patch.object(proctree.os, "getpgid", return_value=4321), \
             mock.patch.object(proctree.os, "killpg") as killpg, \
             mock.patch.object(proctree, "pid_alive", return_value=True), \
             mock.patch.object(proctree.time, "sleep"), \
             mock.patch.object(proctree.time, "monotonic", side_effect=tick):
            self.assertFalse(proctree.stop_popen(proc, timeout=0.01))
        self.assertTrue(killpg.called)


if __name__ == "__main__":
    unittest.main()
