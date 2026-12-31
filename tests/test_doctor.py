import json
import os
import stat
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

DOCTOR = Path("rtx-3060/doctor.sh").resolve()
BASH = shutil.which("bash")

GOOD_STUBS = {
    "git": "#!/bin/sh\nexit 0\n",
    "curl": "#!/bin/sh\nexit 0\n",
    "python3": "#!/bin/sh\necho 'Python 3.11.9'\n",
    "cmake": "#!/bin/sh\necho 'cmake version 3.28.1'\n",
    "nvcc": "#!/bin/sh\necho 'Cuda compilation tools, release 12.4, V12.4.131'\n",
    "c++": "#!/bin/sh\nexit 0\n",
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
        self.meminfo = self.root / "meminfo"
        self.meminfo.write_text("MemTotal:       65536000 kB\nMemAvailable:   64000000 kB\n")

    def make_stubs(self, overrides=None, omit=()):
        for path in self.bin.iterdir():
            path.unlink()
        stubs = dict(GOOD_STUBS)
        stubs.update(overrides or {})
        for name, text in stubs.items():
            if name in omit:
                continue
            path = self.bin / name
            path.write_text(text)
            os.chmod(path, stat.S_IRWXU)

    def run_doctor(self, *args, env=None, system_path=True):
        e = dict(os.environ)
        e["PATH"] = str(self.bin) + (os.pathsep + e["PATH"] if system_path else "")
        e["QWEN4_DOCTOR_MEMINFO"] = str(self.meminfo)
        e.update(env or {})
        return subprocess.run([BASH, str(DOCTOR), *args], capture_output=True,
                              text=True, timeout=30, env=e)

    def test_help_is_clean(self):
        r = subprocess.run([BASH, str(DOCTOR), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("doctor.sh", r.stdout)
        self.assertIn("--json", r.stdout)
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
        self.meminfo.write_text("MemAvailable:   16000000 kB\n")
        self.make_stubs()
        r = self.run_doctor("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertIs(data["ok"], True)
        self.assertEqual((data["ok_count"], data["warn_count"], data["note_count"], data["fail_count"]),
                         (8, 1, 0, 0))
        ram = next(c for c in data["checks"] if c["name"] == "ram")
        self.assertEqual(ram["status"], "warn")
        self.assertIn("15625 MiB available", ram["message"])

    def test_json_missing_meminfo_note(self):
        self.make_stubs()
        r = self.run_doctor("--json", env={"QWEN4_DOCTOR_MEMINFO": str(self.root / "missing-meminfo")})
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
        self.assertIn("Python 3 not found", r.stdout)
        self.assertIn("Python 2.7.18", r.stdout)

    def test_missing_python_fails(self):
        self.make_stubs(omit=("python3", "python"))
        r = self.run_doctor(system_path=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Python 3 not found", r.stdout)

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
        self.assertIn("presets need about 11,500 MiB", r.stdout)

    def test_vram_between_9000_and_11500_warns(self):
        self.make_stubs({"nvidia-smi": "#!/bin/sh\necho 'NVIDIA GeForce RTX 3060, 12288, 10600'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warn  GPU:", r.stdout)
        self.assertIn("1 warning(s)", r.stdout)

    def test_low_ram_warns(self):
        self.meminfo.write_text("MemAvailable:   16000000 kB\n")
        self.make_stubs()
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warn  RAM: 15625 MiB available", r.stdout)

    def test_windows_ram_fallback_reads_powershell(self):
        self.meminfo.write_text("MemTotal:       65536000 kB\n")
        self.make_stubs({"powershell.exe": "#!/bin/sh\necho 64000000\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok    RAM: 62500 MiB available", r.stdout)

    def test_windows_ram_fallback_warns_below_28000(self):
        self.meminfo.write_text("MemTotal:       65536000 kB\n")
        self.make_stubs({"powershell.exe": "#!/bin/sh\necho 16000000\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warn  RAM: 15625 MiB available", r.stdout)

    def test_missing_compiler_fails(self):
        self.make_stubs(omit=("c++", "g++", "clang++", "cl", "cl.exe"))
        r = self.run_doctor(env={"QWEN4_DOCTOR_VSWHERE": str(self.root / "no-vswhere")},
                            system_path=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("C++ compiler not found", r.stdout)

    def test_msvc_build_tools_found_without_cl_on_path(self):
        vswhere = self.root / "vswhere"
        vswhere.write_text("#!/bin/sh\necho 'C:\\\\Program Files\\\\Microsoft Visual Studio\\\\2022\\\\BuildTools'\n")
        os.chmod(vswhere, stat.S_IRWXU)
        self.make_stubs(omit=("c++", "g++", "clang++", "cl", "cl.exe"))
        r = self.run_doctor(env={"QWEN4_DOCTOR_VSWHERE": str(vswhere)}, system_path=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok    C++ compiler: MSVC", r.stdout)

    def test_missing_meminfo_skips_ram(self):
        self.make_stubs()
        r = self.run_doctor(env={"QWEN4_DOCTOR_MEMINFO": str(self.root / "missing-meminfo")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("RAM skipped:", r.stdout)
        self.assertNotIn("fail  RAM", r.stdout)

    def test_low_disk_fails(self):
        self.make_stubs({"df": "#!/bin/sh\nprintf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\nfake 999999999 0 20000000 1%% /\\n'\n"})
        r = self.run_doctor()
        self.assertEqual(r.returncode, 1)
        self.assertIn("fail  disk:", r.stdout)
        self.assertIn("need about 32 GB", r.stdout)
        self.assertIn("52.6 GB", r.stdout)


if __name__ == "__main__":
    unittest.main()
