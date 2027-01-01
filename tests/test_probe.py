import contextlib
import io
import json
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
        o = probe.parse_args([])
        self.assertEqual((o.url, o.runs, o.prompt, o.messages, o.json_output),
                         ("http://127.0.0.1:8080", 3, None, None, False))

    def test_parse_args_url_and_runs(self):
        o = probe.parse_args(["http://127.0.0.1:8090", "--runs", "5", "--prompt", "hello", "--json"])
        self.assertEqual((o.url, o.runs, o.prompt, o.json_output),
                         ("http://127.0.0.1:8090", 5, "hello", True))
        o = probe.parse_args(["--messages", "chat.json"])
        self.assertEqual((o.messages, o.json_output), ("chat.json", False))

    def test_parse_args_rejects_bad_values(self):
        self.assert_usage_error(["--runs"], "--runs needs a number")
        for value in ("abc", "0", "-1"):
            self.assert_usage_error(["--runs", value], "--runs takes a whole number of at least 1")
        self.assert_usage_error(["--foo"], "unknown argument --foo")
        self.assert_usage_error(["--prompt"], "--prompt needs text")
        self.assert_usage_error(["--messages"], "--messages needs a file")
        self.assert_usage_error(["--prompt", "hi", "--messages", "chat.json"],
                                "use either --prompt or --messages")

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

    def test_load_messages_list_and_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.json"
            msgs = [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]
            path.write_text(json.dumps(msgs), encoding="utf-8")
            self.assertEqual(probe.load_messages(str(path)), msgs)
            path.write_text(json.dumps({"messages": msgs}), encoding="utf-8")
            self.assertEqual(probe.load_messages(str(path)), msgs)

    def test_load_messages_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(SystemExit) as cm:
                probe.load_messages(str(root / "missing.json"))
            self.assertIn("can't read messages file", str(cm.exception))
            bad = root / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(SystemExit) as cm:
                probe.load_messages(str(bad))
            self.assertIn("isn't valid JSON", str(cm.exception))
            for content in ("[]", "{}", '{"messages": []}', '"not a list"'):
                bad.write_text(content, encoding="utf-8")
                with self.assertRaises(SystemExit) as cm:
                    probe.load_messages(str(bad))
                self.assertIn("needs a non-empty list", str(cm.exception))
            for item in ([{"role": "user"}], [{"role": "user", "content": 5}],
                         ["hello"], [{"content": "hi"}]):
                bad.write_text(json.dumps(item), encoding="utf-8")
                with self.assertRaises(SystemExit) as cm:
                    probe.load_messages(str(bad))
                self.assertIn("needs string 'role' and 'content'", str(cm.exception))

    def test_json_output_prompt(self):
        seen = []

        def fake_call(url, body=None, timeout=900):
            if url.endswith("/props"):
                return {"build_info": "build test"}
            seen.append(body)
            if body["max_tokens"] == 32:
                return {"timings": {"predicted_n": 32, "predicted_per_second": 1.0}}
            speed = 50.0 if len(seen) == 2 else 70.0
            return {"timings": {"predicted_n": 512, "predicted_per_second": speed,
                                "draft_n": 4, "draft_n_accepted": 3}}

        out = io.StringIO()
        with mock.patch.object(probe, "call", side_effect=fake_call), \
             mock.patch.object(probe, "gpu_name", return_value="RTX 3060"), \
             mock.patch.object(sys, "argv", ["probe.py", "--runs", "2", "--prompt", "hello", "--json"]), \
             contextlib.redirect_stdout(out):
            probe.main()
        lines = out.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        data = json.loads(lines[0])
        self.assertEqual(set(data), {"url", "build", "runs", "speeds", "median_tok_s", "mean_tok_s",
                                     "draft_n", "draft_n_accepted", "acceptance", "gpu", "prompt_source"})
        self.assertEqual(data["url"], "http://127.0.0.1:8080")
        self.assertEqual(data["build"], "build test")
        self.assertEqual(data["runs"], 2)
        self.assertEqual(data["speeds"], [50.0, 70.0])
        self.assertEqual(data["median_tok_s"], 60.0)
        self.assertEqual(data["mean_tok_s"], 60.0)
        self.assertEqual(data["draft_n"], 8)
        self.assertEqual(data["draft_n_accepted"], 6)
        self.assertAlmostEqual(data["acceptance"], 0.75)
        self.assertEqual(data["gpu"], "RTX 3060")
        self.assertEqual(data["prompt_source"], "prompt")
        self.assertEqual(seen[-1]["messages"], [{"role": "user", "content": "hello"}])

    def test_validate_timings_rejects_bad_types_and_accepts_valid(self):
        good = {"predicted_n": 10, "predicted_per_second": 42.5,
                "draft_n": 8, "draft_n_accepted": 5}
        self.assertEqual(probe.validate_timings(good)["predicted_per_second"], 42.5)
        for bad in (
            {"predicted_n": 10, "predicted_per_second": float("nan")},
            {"predicted_n": 10, "predicted_per_second": True},
            {"predicted_n": 10, "predicted_per_second": "4.2"},
            {"predicted_n": -1, "predicted_per_second": 4.2},
            {"predicted_n": 10, "predicted_per_second": 4.2,
             "draft_n": 2, "draft_n_accepted": 3},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    probe.validate_timings(bad)

    def test_request_timings_reads_and_closes_http_error(self):
        fp = io.BytesIO(b"boom")
        err = urllib.error.HTTPError("http://x", 500, "Server Error", {}, fp)
        with mock.patch.object(probe, "call", side_effect=err):
            with self.assertRaises(SystemExit) as cm:
                probe.request_timings("http://x", {})
        self.assertIn("the server answered 500: boom", str(cm.exception))
        self.assertTrue(fp.closed)

    def test_main_rejects_nan_timings_without_json_output(self):
        def fake_call(url, body=None, timeout=900):
            if url.endswith("/props"):
                return {"build_info": "build test"}
            if body["max_tokens"] == 32:
                return {"timings": {"predicted_n": 32, "predicted_per_second": 1.0}}
            return {"timings": {"predicted_n": 10, "predicted_per_second": float("nan")}}
        out = io.StringIO()
        with mock.patch.object(probe, "call", side_effect=fake_call), \
             mock.patch.object(sys, "argv", ["probe.py", "--runs", "1", "--prompt", "hi", "--json"]), \
             contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as cm:
                probe.main()
        self.assertIn("server timings are invalid", str(cm.exception))
        self.assertNotIn("Traceback", str(cm.exception))
        self.assertEqual(out.getvalue(), "")

    def test_human_output_reports_draft_acceptance(self):
        def fake_call(url, body=None, timeout=900):
            if url.endswith("/props"):
                return {"build_info": "build test"}
            if body["max_tokens"] == 32:
                return {"timings": {"predicted_n": 32, "predicted_per_second": 1.0}}
            return {"timings": {"predicted_n": 128, "predicted_per_second": 42.5,
                                "draft_n": 8, "draft_n_accepted": 6}}
        out = io.StringIO()
        with mock.patch.object(probe, "call", side_effect=fake_call), \
             mock.patch.object(probe, "gpu_name", return_value="RTX 3060"), \
             mock.patch.object(sys, "argv", ["probe.py", "--runs", "1", "--prompt", "hi"]), \
             contextlib.redirect_stdout(out):
            probe.main()
        text = out.getvalue()
        self.assertIn("run 1   128 tokens, 42.50 tok/s, drafts accepted 6/8 (75%)", text)
        self.assertIn("median  42.5 tok/s (mean 42.5) over 1 runs, MTP on, 75% of drafts accepted", text)

    def test_gpu_name_parses_device_prefix(self):
        output = subprocess.CompletedProcess([], 0,
            "  device 0: NVIDIA GeForce RTX 3060 (12288 MiB, 12000 MiB free)\n", "")
        with mock.patch.object(probe, "is_local", return_value=True), \
             mock.patch.object(probe, "local_server_candidates", return_value=["/fake/llama-server"]), \
             mock.patch.object(probe.subprocess, "run", side_effect=[OSError("no nvidia-smi"), output]):
            self.assertEqual(probe.gpu_name("http://127.0.0.1:8080"),
                             "NVIDIA GeForce RTX 3060")

    def test_hyphen_value_is_not_help(self):
        o = probe.parse_args(["--prompt", "-h"])
        self.assertEqual(o.prompt, "-h")
        self.assertFalse(o.help_requested)
        o = probe.parse_args(["--messages", "--help"])
        self.assertEqual(o.messages, "--help")
        self.assertTrue(probe.parse_args(["--help"]).help_requested)

    def test_help_exits_zero(self):
        path = Path(probe.__file__).resolve()
        r = subprocess.run([sys.executable, str(path), "--help"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertIn("Usage:", r.stdout)
        for flag in ("--prompt", "--messages", "--json"):
            self.assertIn(flag, r.stdout)
