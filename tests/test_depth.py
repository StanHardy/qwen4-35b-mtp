import os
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
