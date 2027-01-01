import contextlib
import io
import json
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

    def test_cli_json_outputs_only_rows_and_writes_out(self):
        tree = fake_tree(Path(self.tmp.name), "tree")
        (tree / "src").mkdir()
        (tree / "src" / "x.cpp").write_text("int x;\n", encoding="utf-8")
        stop = [b'data: {"content": "a"}\n',
                b'data: {"stop": true, "tokens_predicted": 2, "timings": {"prompt_n": 4, '
                b'"predicted_n": 2, "prompt_per_second": 100.0, "predicted_per_second": 50.0, '
                b'"draft_n": 2, "draft_n_accepted": 1}}\n']

        def fake_call(url, body=None, timeout=None):
            if url.endswith("/props"):
                return io.BytesIO(json.dumps({"build_info": "build json",
                    "default_generation_settings": {"n_ctx": 4096}}).encode())
            if url.endswith("/tokenize"):
                return io.BytesIO(json.dumps({"tokens": [1, 2, 3, 4]}).encode())
            return FakeResponse(stop)

        out_file = Path(self.tmp.name) / "rows.jsonl"
        out = io.StringIO()
        argv = ["depth.py", "4", "--corpus", str(tree), "--label", "lab",
                "--out", str(out_file), "--json"]
        with mock.patch.object(depth, "call", side_effect=fake_call), \
             mock.patch.object(depth, "git_rev", return_value="rev1"), \
             mock.patch.object(sys, "argv", argv), \
             contextlib.redirect_stdout(out):
            depth.main()
        lines = out.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        for key in ("depth", "time", "url", "build", "n_ctx", "corpus", "corpus_rev", "label"):
            self.assertIn(key, row)
        self.assertEqual(row["depth"], 4)
        self.assertEqual(row["build"], "build json")
        self.assertEqual(row["n_ctx"], 4096)
        self.assertEqual(row["corpus"], str(tree.resolve()))
        self.assertEqual(row["corpus_rev"], "rev1")
        self.assertEqual(row["label"], "lab")
        self.assertEqual(row["prompt_n"], 4)
        file_lines = out_file.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(file_lines), 1)
        self.assertEqual(json.loads(file_lines[0]), row)

    def test_corpus_tokens_deduplicates_overlapping_patterns(self):
        tree = fake_tree(Path(self.tmp.name), "dedup")
        for rel, text in (("tools/server/a.cpp", "// a\n"), ("tools/other/b.cpp", "// b\n")):
            path = tree / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        contents = []
        def fake_call(url, body=None, timeout=None):
            contents.append(body["content"])
            return io.StringIO(json.dumps({"tokens": [1] * 10}))
        with mock.patch.object(depth, "call", side_effect=fake_call):
            toks = depth.corpus_tokens("http://x", str(tree), 10)
        self.assertEqual(toks, [1] * 10)
        headers = [line for line in "".join(contents).splitlines() if line.startswith("// file: ")]
        self.assertEqual(headers, ["// file: tools/other/b.cpp", "// file: tools/server/a.cpp"])

    def test_run_rejects_malformed_sse_and_error_chunk(self):
        for payload, needle in (
            ([b"data: not-json\n\n"], "not-json"),
            ([b'data: {"error": "boom"}\n\n'], "boom"),
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(depth.StreamError) as cm:
                    self.run_depth(payload)
                self.assertIn(needle, str(cm.exception))
                self.assertNotIn("Traceback", str(cm.exception))

    def test_props_and_tokenize_bad_payloads_exit_cleanly(self):
        tree = fake_tree(Path(self.tmp.name), "badjson")
        (tree / "src").mkdir()
        (tree / "src" / "x.cpp").write_text("int x;\n", encoding="utf-8")
        def bad_props(url, body=None, timeout=None):
            return io.BytesIO(b"[]")
        def bad_tokens(url, body=None, timeout=None):
            if url.endswith("/props"):
                return io.BytesIO(json.dumps({"build_info": "b",
                    "default_generation_settings": {"n_ctx": 4096}}).encode())
            return io.BytesIO(json.dumps({"tokens": "nope"}).encode())
        for fake_call, needle in ((bad_props, "props"), (bad_tokens, "token")):
            with self.subTest(payload=needle):
                err = io.StringIO()
                argv = ["depth.py", "4", "--corpus", str(tree)]
                with mock.patch.object(depth, "call", side_effect=fake_call), \
                     mock.patch.object(depth, "git_rev", return_value="rev1"), \
                     mock.patch.object(sys, "argv", argv), \
                     contextlib.redirect_stdout(io.StringIO()), \
                     contextlib.redirect_stderr(err):
                    with self.assertRaises(SystemExit) as cm:
                        depth.main()
                message = str(cm.exception)
                self.assertTrue(message.startswith("depth.py:"), message)
                self.assertIn(needle, message.lower())
                self.assertNotIn("Traceback", err.getvalue())

    def test_cli_rejects_bad_urls_options_and_depths(self):
        for args, needle in (
            (("1", "--corpus", "--json"), "--corpus needs a value"),
            (("httpfoo://127.0.0.1:8080", "4"), "http://"),
            (("http://", "4"), "host"),
            (("http://127.0.0.1:8080", "http://127.0.0.1:8080", "4"), "one url"),
            (("01",), "depth"),
            (("-1",), "depth"),
            (("١٢",), "depth"),
        ):
            with self.subTest(args=args):
                r = self.cli(*args)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn(needle, r.stderr.lower())
                self.assertNotIn("Traceback", r.stderr)

    def test_cli_help_documents_options(self):
        r = self.cli("--help")
        self.assertEqual(r.returncode, 0)
        for flag in ("--corpus", "--out", "--label", "--json"):
            self.assertIn(flag, r.stdout)
