import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import helpers

DOCTOR = Path("rtx-3060/doctor.sh").resolve()
LIMITS = helpers.CARD_LIMITS
BASH = helpers.BASH
REAL_PYTHON = shlex.quote(Path(sys.executable).as_posix())

GOOD_STUBS = {
    "git": "#!/bin/sh\nexit 0\n",
    "curl": "#!/bin/sh\nexit 0\n",
    "python3": "#!/bin/sh\n"
               "if [ \"${1:-}\" = \"--version\" ]; then echo 'Python 3.11.9'; exit 0; fi\n"
               f"exec {REAL_PYTHON} \"$@\"\n",
    "cmake": "#!/bin/sh\necho 'cmake version 3.28.1'\n",
    "nvcc": "#!/bin/sh\necho 'Cuda compilation tools, release 12.4, V12.4.131'\n",
    "cl": "#!/bin/sh\nexit 0\n",
    "powershell.exe": "#!/bin/sh\necho 64000000\n",
    "nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, 12000'\n",
    "df": "#!/bin/sh\nprintf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\nfake 999999999 0 500000000 1%% /\\n'\n",
}


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()

    def make_stubs(self, overrides=None, omit=()):
        for path in self.bin.iterdir():
            path.unlink()
        stubs = dict(GOOD_STUBS)
        stubs.update(overrides or {})
        for name, text in stubs.items():
            if name in omit:
                continue
            helpers.write_stub(self.bin, name, text)

    def run_doctor(self, *args, env=None, system_path=True):
        e = dict(os.environ)
        e["PATH"] = str(self.bin) + (os.pathsep + e["PATH"] if system_path else "")
        e.update(env or {})
        return subprocess.run([BASH, str(DOCTOR), *args], capture_output=True,
                              text=True, timeout=30, env=e)

    def test_help_is_clean(self):
        r = subprocess.run([BASH, str(DOCTOR), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("doctor.sh", r.stdout)
        self.assertIn("--json", r.stdout)
        self.assertIn("--preset NAME", r.stdout)
        self.assertNotIn("set -u", r.stdout)
        self.assertNotIn("pipefail", r.stdout)

    def test_json_all_good(self):
        self.make_stubs()
        r = self.run_doctor("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("ok    ", r.stdout)
        data = json.loads(r.stdout)
        self.assertIs(data["ok"], True)
        self.assertEqual((data["ok_count"], data["warn_count"], data["note_count"], data["fail_count"]),
                         (9, 0, 0, 0))
        self.assertEqual([c["name"] for c in data["checks"]],
                         ["git", "curl", "python", "cmake", "nvcc", "compiler", "gpu", "ram", "disk"])
        self.assertTrue(all(c["status"] == "ok" for c in data["checks"]))
        checks = {c["name"]: c["message"] for c in data["checks"]}
        for text in ("git: ", "curl: ", "python: python3 3.11", "cmake: 3.28.1", "nvcc: 12.4",
                     "C++ compiler", "GPU: NVIDIA GeForce RTX 3060, 12000 MiB", "RAM:", "disk:"):
            self.assertTrue(any(text in msg for msg in checks.values()), text)

    def test_json_low_vram_fails(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, 8000'\n"})
        r = self.run_doctor("--json")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertIs(data["ok"], False)
        self.assertEqual((data["ok_count"], data["warn_count"], data["note_count"], data["fail_count"]),
                         (8, 0, 0, 1))
        gpu = next(c for c in data["checks"] if c["name"] == "gpu")
        self.assertEqual(gpu["status"], "fail")
        self.assertIn("8000 MiB free of 12288 MiB", gpu["message"])
        self.assertNotIn("fail  GPU", r.stdout)

    def test_json_low_ram_warning(self):
        self.make_stubs({"powershell.exe": "#!/bin/sh\necho 16000000\n"})
        r = self.run_doctor("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertIs(data["ok"], True)
        self.assertEqual((data["ok_count"], data["warn_count"], data["note_count"], data["fail_count"]),
                         (8, 1, 0, 0))
        ram = next(c for c in data["checks"] if c["name"] == "ram")
        self.assertEqual(ram["status"], "warn")
        self.assertIn("15625 MiB available", ram["message"])

    def test_json_missing_ram_tools_note(self):
        self.make_stubs(omit=("powershell.exe", "wmic.exe"))
        r = self.run_doctor("--json", system_path=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["note_count"], 1)
        self.assertEqual((data["ok_count"], data["warn_count"], data["fail_count"]), (8, 0, 0))
        ram = next(c for c in data["checks"] if c["name"] == "ram")
        self.assertEqual(ram["status"], "note")
        self.assertIn("RAM skipped:", ram["message"])

    def test_json_escapes_quotes_and_backslashes(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\nprintf '%s\\n' "
                                       + repr('NVIDIA "RTX" \\3060, 12288, N/A') + "\n"})
        r = self.run_doctor("--json")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        gpu = next(c for c in data["checks"] if c["name"] == "gpu")
        self.assertEqual(gpu["status"], "fail")
        self.assertIn('NVIDIA "RTX"', gpu["message"])
        self.assertIn("\\", gpu["message"])
        self.assertIn("no usable VRAM numbers", gpu["message"])

    def test_json_unknown_arg_still_exits_two(self):
        self.make_stubs()
        r = self.run_doctor("--json", "--bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown argument", r.stderr)

    def test_all_good(self):
        self.make_stubs()
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for text in ("ok    git", "ok    curl", "ok    python: python3 3.11",
                     "ok    cmake: 3.28.1", "ok    nvcc: 12.4", "ok    C++ compiler",
                     "ok    GPU: NVIDIA GeForce RTX 3060, 12000 MiB",
                     "ok    RAM:", "ok    disk:", "0 failed"):
            self.assertIn(text, r.stdout)

    def test_old_nvcc_fails(self):
        self.make_stubs({"nvcc": "#!/bin/sh\necho 'Cuda compilation tools, release 12.3, V12.3.0'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 1)
        self.assertIn("nvcc 12.3 is too old", r.stdout)
        self.assertIn("12.4 or newer", r.stdout)

    def test_nvcc_found_in_windows_cuda_folder_when_not_on_path(self):
        cuda = self.root / "cuda"
        nvcc = cuda / "v12.4" / "bin" / "nvcc.exe"
        helpers.write_stub(nvcc.parent, "nvcc.exe",
                           "#!/bin/sh\necho 'Cuda compilation tools, release 12.4, V12.4.131'\n")
        self.make_stubs(omit=("nvcc",))
        r = self.run_doctor(env={"QWEN4_CUDA_ROOT": cuda.as_posix()}, system_path=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok    nvcc: 12.4 (", r.stdout)
        self.assertIn(nvcc.as_posix(), r.stdout)

    def test_old_cmake_fails(self):
        self.make_stubs({"cmake": "#!/bin/sh\necho 'cmake version 3.10.2'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 1)
        self.assertIn("cmake 3.10.2 is too old", r.stdout)
        self.assertIn("3.18 or newer", r.stdout)

    def test_old_python_fails(self):
        self.make_stubs({"python3": "#!/bin/sh\necho 'Python 2.7.18'\n",
                         "python": "#!/bin/sh\necho 'Python 2.7.18'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 1)
        self.assertIn("Python 3.7 or newer not found", r.stdout)
        self.assertIn("Python 2.7.18", r.stdout)

    def test_missing_python_fails(self):
        self.make_stubs(omit=("python3", "python"))
        r = self.run_doctor(system_path=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Python 3.7 or newer not found", r.stdout)

    def test_missing_gpu_fails(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\nexit 1\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 1)
        self.assertIn("nvidia-smi sees no GPU", r.stdout)

    def test_bad_vram_value_fails(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, N/A'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 1)
        self.assertIn("no usable VRAM numbers", r.stdout)

    def test_low_vram_fails(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, 8000'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 1)
        self.assertIn("8000 MiB free of 12288 MiB", r.stdout)
        self.assertIn(f"presets need about {LIMITS['WARN_FREE_VRAM_MIB']:,} MiB", r.stdout)

    def test_vram_between_9000_and_11500_warns(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, 10600'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warn  GPU:", r.stdout)
        self.assertIn("1 warning(s)", r.stdout)

    def test_low_ram_warns(self):
        self.make_stubs({"powershell.exe": "#!/bin/sh\necho 16000000\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warn  RAM: 15625 MiB available", r.stdout)

    def test_ram_reads_powershell(self):
        self.make_stubs({"powershell.exe": "#!/bin/sh\necho 64000000\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok    RAM: 62500 MiB available", r.stdout)

    def test_ram_warns_below_28000(self):
        self.make_stubs({"powershell.exe": "#!/bin/sh\necho 16000000\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warn  RAM: 15625 MiB available", r.stdout)

    def test_missing_compiler_fails(self):
        self.make_stubs(omit=("cl", "cl.exe"))
        r = self.run_doctor(env={"QWEN4_DOCTOR_VSWHERE": str(self.root / "no-vswhere")},
                            system_path=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("C++ compiler not found", r.stdout)

    def test_msvc_build_tools_found_without_cl_on_path(self):
        vswhere = self.root / "vswhere"
        vswhere.write_text("#!/bin/sh\necho 'C:\\\\Program Files\\\\Microsoft Visual Studio\\\\2022\\\\BuildTools'\n")
        os.chmod(vswhere, stat.S_IRWXU)
        self.make_stubs(omit=("cl", "cl.exe"))
        r = self.run_doctor(env={"QWEN4_DOCTOR_VSWHERE": str(vswhere)}, system_path=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok    C++ compiler: MSVC", r.stdout)

    def test_missing_ram_tools_skips_ram(self):
        self.make_stubs(omit=("powershell.exe", "wmic.exe"))
        r = self.run_doctor(system_path=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("RAM skipped:", r.stdout)
        self.assertNotIn("fail  RAM", r.stdout)

    def test_low_disk_fails(self):
        self.make_stubs({"df": "#!/bin/sh\nprintf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\nfake 999999999 0 20000000 1%% /\\n'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 1)
        self.assertIn("fail  disk:", r.stdout)
        self.assertIn("need at least 40 GB", r.stdout)
        self.assertIn("60 GB", r.stdout)

    def test_preset_json_ok_and_order(self):
        self.make_stubs()
        r = self.run_doctor("--json", "--preset", "32k")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertIs(data["ok"], True)
        self.assertEqual((data["ok_count"], data["warn_count"], data["note_count"], data["fail_count"]),
                         (10, 0, 0, 0))
        self.assertEqual([c["name"] for c in data["checks"]],
                         ["git", "curl", "python", "cmake", "nvcc", "compiler", "gpu", "ram", "preset", "disk"])
        preset = next(c for c in data["checks"] if c["name"] == "preset")
        self.assertEqual(preset["status"], "ok")
        for text in ("preset 32k: 32,768 window", "f16 KV cache", "MTP n-max 4",
                     "llama.cpp default batch", "MoE cache 7,424 MiB",
                     "fast-prefill 4,200 MiB cache with -b/-ub 4,096",
                     "12,000 MiB free VRAM keeps the MoE cache at 7,424 MiB and the fast-prefill cache at 4,200 MiB"):
            self.assertIn(text, preset["message"])

    def test_preset_json_warns_with_lower_free_vram(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, 10600'\n"})
        r = self.run_doctor("--json", "--preset", "32k")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertIs(data["ok"], True)
        self.assertEqual((data["warn_count"], data["fail_count"]), (2, 0))
        preset = next(c for c in data["checks"] if c["name"] == "preset")
        self.assertEqual(preset["status"], "warn")
        self.assertIn("10,600 MiB free VRAM makes serve.sh shrink the MoE cache to 6,016 MiB",
                      preset["message"])
        self.assertIn("the fast-prefill cache shrinks to 2,816 MiB", preset["message"])

    def test_preset_json_fails_below_vram_minimum(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, 8000'\n"})
        r = self.run_doctor("--json", "--preset", "32k")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["fail_count"], 2)
        preset = next(c for c in data["checks"] if c["name"] == "preset")
        self.assertEqual(preset["status"], "fail")
        self.assertIn(f"below the {LIMITS['MIN_FREE_VRAM_MIB']:,} MiB minimum so serve.sh will refuse to start",
                      preset["message"])

    def test_preset_json_unknown_name_fails(self):
        self.make_stubs()
        r = self.run_doctor("--json", "--preset", "nope")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        preset = next(c for c in data["checks"] if c["name"] == "preset")
        self.assertEqual(preset["status"], "fail")
        self.assertIn("preset nope: ", preset["message"])
        self.assertIn("unknown preset nope", preset["message"])

    def test_preset_text_mode_and_ram_warning(self):
        self.make_stubs({"powershell.exe": "#!/bin/sh\necho 16000000\n"})
        r = self.run_doctor("--preset", "64k")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warn  preset 64k:", r.stdout)
        self.assertIn(f"15,625 MiB RAM available is below the {LIMITS['MIN_RAM_AVAIL_MIB']:,} MiB warning",
                      r.stdout)

    def test_shared_moe_cache_size_helper(self):
        r = subprocess.run(
            [BASH, "-c",
             'set -eu; . "$1"; . "$2"; printf "%s " "$(moe_cache_size 7424 12000)" '
             '"$(moe_cache_size 7424 10600)" "$(moe_cache_size 1000 11900)" '
             '"$(moe_cache_size 500 9000)" "$(moe_cache_size 500 11962)"; '
             'if moe_cache_shrinks 11962; then printf "bad "; fi; '
             'if moe_cache_shrinks 11961; then printf "shrink"; fi',
             "x", str(DOCTOR.parent / "card.conf"), str(DOCTOR.parent / "moe-cache.sh")],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["7424", "6016", "896", "256", "500", "shrink"])

    def test_doctor_preset_cache_sizing_matches_serve_dry_run(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, 10600'\n"})
        llama = self.bin / "llama-server"
        llama.write_text("#!/bin/sh\n"
                         "case \"${1:-}\" in\n"
                         "  --help) echo '--spec-type draft-mtp'; echo '--moe-cache-mib N'; exit 0 ;;\n"
                         "  --version) echo 'version: 1 (build 1, commit abcdef1)'; exit 0 ;;\n"
                         "esac\nexit 0\n", encoding="utf-8", newline="\n")
        os.chmod(llama, stat.S_IRWXU)
        model = self.root / "model.gguf"
        model.write_bytes(b"")
        env = dict(os.environ)
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["LLAMA_SERVER"] = str(llama)
        env["QWEN4_LOG_DIR"] = str(self.root / "logs")
        env.pop("QWEN4_PRESETS_FILE", None)
        serve = DOCTOR.parent / "serve.sh"

        def serve_cache(*args):
            r = subprocess.run([BASH, str(serve), *args, "--dry-run", "--json",
                                "--model", str(model), "--port", "18080"],
                               capture_output=True, text=True, timeout=30, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)["cache_mib"]

        r = self.run_doctor("--json", "--preset", "32k")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        preset = next(c for c in data["checks"] if c["name"] == "preset")
        base = serve_cache("32k")
        fast = serve_cache("32k", "--fast-prefill")
        self.assertEqual((base, fast), (6016, 2816))
        self.assertIn(f"MoE cache to {base:,} MiB", preset["message"])
        self.assertIn(f"fast-prefill cache shrinks to {fast:,} MiB", preset["message"])

    def test_preset_needs_a_name(self):
        self.make_stubs()
        for args in (("--preset",), ("--preset", "")):
            with self.subTest(args=args):
                r = self.run_doctor(*args)
                self.assertEqual(r.returncode, 2)
                self.assertIn("--preset needs a name", r.stderr)

    def test_preset_uses_env_presets_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "other.conf"
            path.write_text("other 4096 f16 2 0 1000 0 0 0\n", encoding="utf-8")
            self.make_stubs()
            r = self.run_doctor("--json", "--preset", "other",
                                env={"QWEN4_PRESETS_FILE": path.as_posix()})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        preset = next(c for c in data["checks"] if c["name"] == "preset")
        self.assertEqual(preset["status"], "ok")
        self.assertIn("preset other: 4,096 window", preset["message"])
        self.assertIn("MoE cache 1,000 MiB", preset["message"])

    def test_preset_rejects_option_looking_value(self):
        self.make_stubs()
        r = self.run_doctor("--preset", "--json")
        self.assertEqual(r.returncode, 2)
        self.assertIn("--preset needs a name", r.stderr)

    def test_disk_uses_card_floors(self):
        df = ("#!/bin/sh\nprintf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n"
              "fake 999999999 0 39000000 1%% /\\n'\n")
        self.make_stubs({"df": df})
        low = self.run_doctor("--json")
        disk = next(c for c in json.loads(low.stdout)["checks"] if c["name"] == "disk")
        self.assertEqual(disk["status"], "fail")
        self.assertIn(f"{LIMITS['MIN_FREE_DISK_GB']} GB", disk["message"])
        high = df.replace("39000000", "41000000")
        self.make_stubs({"df": high})
        self.assertEqual(self.run_doctor("--json").returncode, 0)

    def test_python_36_is_rejected_and_python_fallback_works(self):
        self.make_stubs({"python3": "#!/bin/sh\necho 'Python 3.6.8'\n",
                         "python": "#!/bin/sh\necho 'Python 3.11.9'\n"})
        r = self.run_doctor("--json")
        py = next(c for c in json.loads(r.stdout)["checks"] if c["name"] == "python")
        self.assertEqual(py["status"], "ok")
        self.assertIn("3.11.9", py["message"])

    def test_bad_card_conf_fails_cleanly_without_json_traceback(self):
        tree = helpers.copy_rtx_tree(self.root / "bad-card")
        (tree / "rtx-3060" / "card.conf").write_text("REF_FREE_MIB=06000\n", encoding="utf-8")
        r = subprocess.run([BASH, str(tree / "rtx-3060" / "doctor.sh"), "--json"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("card.conf", r.stderr)

    def test_json_escaping_handles_control_bytes(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\nprintf 'NVIDIA \"RTX\" \x013060, 12288, N/A\\n'\n"})
        r = self.run_doctor("--json")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        gpu = next(c for c in data["checks"] if c["name"] == "gpu")
        self.assertEqual(gpu["status"], "fail")
        self.assertIn('NVIDIA "RTX"', gpu["message"])
        self.assertIn("\x01", gpu["message"])


if __name__ == "__main__":
    unittest.main()
