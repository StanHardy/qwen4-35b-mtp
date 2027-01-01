import sys
import tempfile
import time
import unittest
from pathlib import Path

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

    def test_stop_popen_kills_children_when_parent_exited(self):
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


if __name__ == "__main__":
    unittest.main()
