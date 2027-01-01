import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import helpers

ROOT = Path(__file__).resolve().parent.parent
BASH = helpers.BASH


class LibTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()

    def run_lib(self, code, *args, env=None):
        script = self.tmp / "run.sh"
        lib = ROOT / "rtx-3060" / "lib.sh"
        script.write_text('. "' + lib.as_posix() + '"\n' + code + '\n', encoding="utf-8")
        full = {"PATH": os.environ.get("PATH", ""), "LC_ALL": "C.UTF-8"}
        full.update(env or {})
        return subprocess.run([BASH, str(script), *map(str, args)], capture_output=True,
                              text=True, env=full)

    def test_version_ge_boundaries(self):
        self.assertEqual(self.run_lib("version_ge 3.18 3.18 && echo yes").stdout.strip(), "yes")
        self.assertEqual(self.run_lib("version_ge 3.17.9 3.18 || echo no").stdout.strip(), "no")
        self.assertEqual(self.run_lib("version_ge 3.24.0 3.18 && echo yes").stdout.strip(), "yes")

    def test_load_card_conf_rejects_bad_values(self):
        bad = self.tmp / "card.conf"
        bad.write_text("REF_FREE_MIB=06000\nMIN_FREE_VRAM_MIB=0\n", encoding="utf-8")
        r = self.run_lib('load_card_conf "$1"', bad)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("card.conf", r.stderr)
        self.assertIn("REF_FREE_MIB", r.stderr)

    def test_find_nvcc_prefers_path(self):
        helpers.write_stub(self.bin, "nvcc", "#!/bin/sh\nexit 0\n")
        r = self.run_lib("find_nvcc", env={"PATH": str(self.bin)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip().endswith("/nvcc"), r.stdout)

    def test_find_nvcc_falls_back_to_windows_cuda_folder(self):
        cuda = self.tmp / "cuda"
        nvcc = helpers.write_stub(cuda / "v12.4" / "bin", "nvcc.exe", "#!/bin/sh\nexit 0\n")
        r = self.run_lib("find_nvcc", env={"PATH": str(self.bin), "QWEN4_CUDA_ROOT": cuda.as_posix()})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), nvcc.as_posix())
        r = self.run_lib("find_nvcc", env={"PATH": str(self.bin),
                                          "QWEN4_CUDA_ROOT": (self.tmp / "none").as_posix()})
        self.assertEqual(r.stdout, "")

    def test_ram_available_reads_powershell(self):
        helpers.write_stub(self.bin, "powershell.exe", "#!/bin/sh\necho 3145728\n")
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}"}
        self.assertEqual(self.run_lib("ram_available_mib", env=env).stdout.strip(), "3072")

    def test_ram_available_falls_back_to_wmic(self):
        helpers.write_stub(self.bin, "wmic.exe", "#!/bin/sh\necho 'FreePhysicalMemory=2097152'\n")
        self.assertEqual(self.run_lib("ram_available_mib", env={"PATH": str(self.bin)}).stdout.strip(),
                         "2048")

    def test_ram_available_empty_without_windows_tools(self):
        self.assertEqual(self.run_lib("ram_available_mib", env={"PATH": str(self.bin)}).stdout, "")

    def test_json_escape_controls_quotes_and_backslash(self):
        r = self.run_lib('json_escape "$1"', 'a"b\\c\n\t\x01')
        self.assertEqual(r.stdout, 'a\\"b\\\\c\\n\\t\\u0001')

    def test_moe_cache_rejects_bad_numbers(self):
        r = self.run_lib('REF_FREE_MIB=6000; . "$1/moe-cache.sh"; moe_cache_size x 100',
                         ROOT / "rtx-3060")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("whole number", r.stderr)

    def test_shared_test_helpers_are_hermetic(self):
        with mock.patch.dict(os.environ, {"QWEN4_PRESETS_FILE": "/missing"}):
            self.assertIn("REF_FREE_MIB", helpers.CARD_LIMITS)
        tree = helpers.copy_rtx_tree(self.tmp / "tree")
        self.assertTrue((tree / "rtx-3060" / "lib.sh").is_file())

    def test_shared_helpers_ignore_environment_presets(self):
        with mock.patch.dict(os.environ, {"QWEN4_PRESETS_FILE": "/does/not/exist"}):
            self.assertEqual(helpers.SHARED_PRESETS[0]["name"], helpers.DEFAULT_PRESET["name"])
            self.assertIn("REF_FREE_MIB", helpers.CARD_LIMITS)

    def test_copy_rtx_tree_includes_shared_lib(self):
        tree = helpers.copy_rtx_tree(self.tmp)
        self.assertTrue((tree / "rtx-3060" / "lib.sh").is_file())
        self.assertTrue((tree / "rtx-3060" / "serve.sh").is_file())

    def test_free_port_and_write_stub(self):
        port = helpers.free_port()
        self.assertGreater(port, 0)
        stub = helpers.write_stub(self.bin, "stub", "#!/bin/sh\necho ok\n")
        self.assertTrue(stub.is_file())
        self.assertEqual(stub.read_bytes(), b"#!/bin/sh\necho ok\n")
