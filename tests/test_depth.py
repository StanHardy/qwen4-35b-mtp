import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import depth


def fake_tree(root: Path, name: str) -> Path:
    tree = root / name
    (tree / "ggml" / "src").mkdir(parents=True)
    return tree.resolve()


class FindCorpusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def find_without_env(self, here: Path, env=None):
        clean = {k: v for k, v in os.environ.items() if k != "LLAMA_SERVER"}
        clean["PATH"] = ""
        clean.update(env or {})
        with mock.patch.object(depth, "__file__", str(here / "depth.py")), \
             mock.patch.dict(os.environ, clean, clear=True), \
             mock.patch.object(depth.os.path, "expanduser", lambda p: p):
            return depth.find_corpus(None)

    def test_finds_repo_llama_cpp_3060(self):
        here = self.root / "repo"
        tree = fake_tree(here, "llama.cpp-3060")
        self.assertEqual(self.find_without_env(here), str(tree))

    def test_finds_parent_llama_cpp_3060(self):
        here = self.root / "repo"
        here.mkdir()
        tree = fake_tree(self.root, "llama.cpp-3060")
        self.assertEqual(self.find_without_env(here), str(tree))

    def test_finds_tree_from_windows_release_server(self):
        tree = fake_tree(self.root, "tree")
        srv = tree / "build" / "bin" / "Release" / "llama-server.exe"
        srv.parent.mkdir(parents=True)
        srv.write_text("stub")
        here = self.root / "empty"
        here.mkdir()
        self.assertEqual(self.find_without_env(here, {"LLAMA_SERVER": str(srv)}), str(tree))

    def test_finds_tree_from_linux_server(self):
        tree = fake_tree(self.root, "tree")
        srv = tree / "build" / "bin" / "llama-server"
        srv.parent.mkdir(parents=True)
        srv.write_text("stub")
        here = self.root / "empty"
        here.mkdir()
        self.assertEqual(self.find_without_env(here, {"LLAMA_SERVER": str(srv)}), str(tree))

    def test_invalid_given_exits_clearly(self):
        with self.assertRaises(SystemExit) as cm:
            depth.find_corpus(str(self.root / "nope"))
        self.assertIn("isn't a llama.cpp source tree", str(cm.exception))

    def test_no_tree_message_mentions_build_and_corpus(self):
        here = self.root / "empty"
        here.mkdir()
        with self.assertRaises(SystemExit) as cm:
            self.find_without_env(here)
        msg = str(cm.exception)
        self.assertIn("./rtx-3060/build.sh", msg)
        self.assertIn("--corpus", msg)


class FakeResponse:
    def __init__(self, lines):
        self.lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(self.lines)


class StreamAndCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_depth(self, payload):
        with mock.patch.object(depth, "call", return_value=FakeResponse(payload)):
            return depth.run("http://x", 1, [1])

    def test_run_without_stop_chunk_raises(self):
        with self.assertRaises(depth.StreamError) as cm:
            self.run_depth([b'data: {"content": "x"}\n', b"\n"])
        self.assertIn("stop chunk", str(cm.exception))

    def test_run_without_timings_raises(self):
        with self.assertRaises(depth.StreamError) as cm:
            self.run_depth([b'data: {"content": "x"}\n', b'data: {"stop": true}\n'])
        self.assertIn("no timings", str(cm.exception))

    def test_run_with_null_timings_raises(self):
        with self.assertRaises(depth.StreamError) as cm:
            self.run_depth([b'data: {"content": "x"}\n', b'data: {"stop": true, "timings": null}\n'])
        self.assertIn("no timings", str(cm.exception))

    def test_run_reads_timings(self):
        payload = [
            b'data: {"content": "a"}\n',
            b'data: {"stop": true, "tokens_predicted": 2, "timings": {"prompt_n": 1, '
            b'"predicted_n": 2, "prompt_per_second": 100.0, "predicted_per_second": 50.0, '
            b'"draft_n": 2, "draft_n_accepted": 1}}\n',
        ]
        r = self.run_depth(payload)
        self.assertEqual(r["prefill_tok_s"], 100.0)
        self.assertEqual(r["decode_tok_s"], 50.0)
        self.assertEqual(r["draft_n_accepted"], 1)

    def test_window_error_boundary(self):
        self.assertIsNone(depth.window_error(768, 1024))
        self.assertIn("go 768 deep at most", depth.window_error(769, 1024))
        self.assertIsNone(depth.window_error(5, None))

    def cli(self, *args):
        path = Path(depth.__file__).resolve()
        return subprocess.run([sys.executable, str(path), *args],
                              capture_output=True, text=True, timeout=30)

    def test_cli_rejects_zero_depth(self):
        r = self.cli("0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("at least 1", r.stderr)

    def test_cli_rejects_missing_out_parent(self):
        out = Path(self.tmp.name) / "missing" / "d.jsonl"
        r = self.cli("1", "--out", str(out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("output folder", r.stderr)

    def test_cli_rejects_out_directory(self):
        r = self.cli("1", "--out", self.tmp.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn("is a directory", r.stderr)

    def test_cli_help_documents_options(self):
        r = self.cli("--help")
        self.assertEqual(r.returncode, 0)
        for flag in ("--corpus", "--out", "--label"):
            self.assertIn(flag, r.stdout)
