import io
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import probe


class ProbeTest(unittest.TestCase):
    def assert_usage_error(self, argv, text):
        with self.assertRaises(SystemExit) as cm:
            probe.parse_args(argv)
        self.assertIn(text, str(cm.exception))

    def test_parse_args_defaults(self):
        self.assertEqual(probe.parse_args([]), ("http://127.0.0.1:8080", 3))

    def test_parse_args_url_and_runs(self):
        self.assertEqual(probe.parse_args(["http://127.0.0.1:8090", "--runs", "5"]),
                         ("http://127.0.0.1:8090", 5))

    def test_parse_args_rejects_bad_values(self):
        self.assert_usage_error(["--runs"], "--runs needs a number")
        for value in ("abc", "0", "-1"):
            self.assert_usage_error(["--runs", value], "--runs takes a whole number of at least 1")
        self.assert_usage_error(["--foo"], "unknown argument --foo")

    def test_is_local(self):
        for url in ("http://127.0.0.1:8080", "http://localhost:8080",
                    "http://[::1]:8080", "http://127.0.0.2:8080"):
            self.assertTrue(probe.is_local(url), url)
        for url in ("http://localhost.example.com:8080", "http://127.example.com:8080",
                    "http://192.168.1.5:8080"):
            self.assertFalse(probe.is_local(url), url)

    def test_local_server_candidates_find_release_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = Path(tmp)
            exe = here / "llama.cpp-3060" / "build" / "bin" / "Release" / "llama-server.exe"
            exe.parent.mkdir(parents=True)
            exe.write_text("stub")
            clean = {k: v for k, v in os.environ.items() if k != "LLAMA_SERVER"}
            clean["PATH"] = ""
            with mock.patch.dict(os.environ, clean, clear=True):
                found = probe.local_server_candidates(str(here))
            self.assertIn(str(exe), [str(Path(p)) for p in found])

    def test_request_timings_errors(self):
        err = urllib.error.HTTPError("http://x", 500, "Server Error", {}, io.BytesIO(b"boom"))
        with mock.patch.object(probe, "call", side_effect=err):
            with self.assertRaises(SystemExit) as cm:
                probe.request_timings("http://x", {})
        self.assertIn("the server answered 500: boom", str(cm.exception))

        with mock.patch.object(probe, "call", side_effect=urllib.error.URLError("refused")):
            with self.assertRaises(SystemExit) as cm:
                probe.request_timings("http://x", {})
        self.assertIn("request to http://x failed", str(cm.exception))

        with mock.patch.object(probe, "call", return_value={"choices": []}):
            with self.assertRaises(SystemExit) as cm:
                probe.request_timings("http://x", {})
        self.assertIn("no timings", str(cm.exception))

        with mock.patch.object(probe, "call", return_value={"timings": {"predicted_n": 5}}):
            with self.assertRaises(SystemExit) as cm:
                probe.request_timings("http://x", {})
        self.assertIn("missing predicted_per_second", str(cm.exception))

        timings = {"predicted_n": 5, "predicted_per_second": 42.0}
        with mock.patch.object(probe, "call", return_value={"timings": timings}):
            self.assertEqual(probe.request_timings("http://x", {}), timings)

    def test_help_exits_zero(self):
        path = Path(probe.__file__).resolve()
        r = subprocess.run([sys.executable, str(path), "--help"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertIn("Usage:", r.stdout)
