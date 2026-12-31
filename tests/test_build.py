import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

BUILD = Path("rtx-3060/build.sh").resolve()
BASH = shutil.which("bash")
SHA = "8326b562193de2755c46e908ac4809fec089aa58"


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.git_log = self.root / "git.log"
        self.status_count = self.root / "status.count"
        self.cmake_log = self.root / "cmake.log"
        self.stub("cmake", """#!/bin/sh
[ -n "${CMAKE_LOG:-}" ] && echo "$*" >> "$CMAKE_LOG"
if [ "${1:-}" = "-S" ]; then
  prev=''
  build=''
  for a in "$@"; do
    if [ "$prev" = "-B" ]; then build=$a; fi
    prev=$a
  done
  if [ -n "$build" ]; then
    mkdir -p "$build/bin"
    printf '%s\\n' '#!/bin/sh' 'echo --spec-type draft-mtp' > "$build/bin/llama-server"
    chmod +x "$build/bin/llama-server"
  fi
fi
exit 0
""")
        self.stub("nvcc", '#!/bin/sh\necho "Cuda compilation tools, release 12.4, V12.4.131"\n')
        # Force the Windows/MSVC branch (USE_PATCH=1) on every test OS.
        self.stub("uname", '#!/bin/sh\necho "MINGW64_NT-10.0"\n')
        self.stub("git", """#!/bin/sh
[ -n "${GIT_LOG:-}" ] && echo "$*" >> "$GIT_LOG"
case " $* " in
  *" status "*)
    n=$(cat "$GIT_STATUS_COUNT" 2>/dev/null || echo 0)
    n=$((n + 1))
    echo "$n" > "$GIT_STATUS_COUNT"
    if [ "$n" = 1 ]; then
      printf '%s\\n' "${GIT_FIRST_STATUS- M ggml/src/ggml-cuda/mmvq.cu}"
    else
      printf '%s\\n' "${GIT_SECOND_STATUS- M other.txt}"
    fi ;;
  *" cat-file "*) exit "${GIT_CATFILE_RC:-0}" ;;
  *" rev-parse "*)
    found=0
    for a in "$@"; do
      case "$a" in *"^{commit}"*) found=1 ;; esac
    done
    if [ "$found" = 1 ]; then
      printf '%s\\n' "${GIT_TARGET:-$GIT_HEAD}"
    else
      printf '%s\\n' "$GIT_HEAD"
    fi ;;
  *" log "*) printf '%s\\n' "${GIT_LOG_LINE:-8326b56 2026-12-22 tested commit}" ;;
  *" apply "*) exit 0 ;;
  *" fetch "*|*" checkout "*|*" clone "*) exit 0 ;;
esac
exit 0
""")

    def stub(self, name, text):
        path = self.bin / name
        path.write_text(text)
        os.chmod(path, 0o755)

    def make_clone(self, name="clone"):
        clone = self.root / name
        clone.mkdir()
        (clone / ".git").mkdir()
        return clone

    def run_build(self, *args, env=None):
        e = dict(os.environ)
        e.update({
            "GIT_LOG": str(self.git_log),
            "GIT_STATUS_COUNT": str(self.status_count),
            "CMAKE_LOG": str(self.cmake_log),
            "GIT_HEAD": SHA,
            "GIT_TARGET": SHA,
            "GIT_CATFILE_RC": "0",
            "GIT_FIRST_STATUS": " M ggml/src/ggml-cuda/mmvq.cu",
            "GIT_SECOND_STATUS": " M other.txt",
            "GIT_LOG_LINE": "8326b56 2026-12-22 tested commit",
        })
        e.update(env or {})
        e["PATH"] = str(self.bin) + os.pathsep + os.environ["PATH"]
        return subprocess.run([BASH, str(BUILD), *args], capture_output=True,
                              text=True, timeout=30, env=e)

    def configure_line(self):
        lines = self.cmake_log.read_text().splitlines()
        configure = next((line for line in lines if line.startswith("-S ")), "")
        self.assertTrue(configure, lines)
        return configure

    def test_jobs_zero_and_non_numeric_rejected(self):
        clone = self.root / "clone"
        for value in ("0", "00", "abc"):
            r = self.run_build("--jobs", value, "--dir", str(clone))
            self.assertEqual(r.returncode, 1)
            self.assertIn("--jobs takes a whole number of at least 1", r.stderr)
            self.assertFalse(clone.exists())
        self.assertFalse(self.git_log.exists())  # rejected before any git call

    def test_dirty_clone_rejected_before_fetch(self):
        clone = self.make_clone()
        r = self.run_build("--jobs", "1", "--dir", str(clone))
        self.assertEqual(r.returncode, 1)
        self.assertIn("has local changes", r.stderr)
        self.assertEqual(self.status_count.read_text().strip(), "2")
        log = self.git_log.read_text()
        self.assertIn("apply -R", log)
        self.assertNotIn(" fetch ", log)

    def test_current_commit_skips_fetch_checkout_and_builds(self):
        clone = self.make_clone()
        r = self.run_build("--jobs", "1", "--dir", str(clone),
                           env={"GIT_SECOND_STATUS": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already at", r.stdout)
        self.assertIn("source  ", r.stdout)
        self.assertIn("patch   msvc-fixes.patch", r.stdout)
        self.assertIn("built   ", r.stdout)
        log = self.git_log.read_text()
        self.assertNotIn(" fetch ", log)
        self.assertNotIn(" checkout ", log)
        self.assertIn("apply -R", log)
        self.assertIn("apply --check", log)

    def test_clean_current_commit_applies_patch_without_fetch(self):
        clone = self.make_clone()
        r = self.run_build("--jobs", "1", "--dir", str(clone),
                           env={"GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already at", r.stdout)
        self.assertIn("patch   msvc-fixes.patch", r.stdout)
        self.assertIn("built   ", r.stdout)
        log = self.git_log.read_text()
        self.assertNotIn(" fetch ", log)
        self.assertNotIn(" checkout ", log)
        self.assertNotIn("apply -R", log)
        self.assertIn("apply --check", log)

    def test_branch_ref_still_fetches(self):
        clone = self.make_clone()
        r = self.run_build("--jobs", "1", "--dir", str(clone), "--ref", "@",
                           env={"GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("already at", r.stdout)
        self.assertIn("built   ", r.stdout)
        log = self.git_log.read_text()
        self.assertIn(" fetch ", log)
        self.assertIn(" checkout ", log)
        self.assertIn("FETCH_HEAD", log)

    def test_different_head_fetches_and_checkouts(self):
        clone = self.make_clone()
        r = self.run_build(
            "--jobs", "1", "--dir", str(clone),
            env={"GIT_HEAD": "1111111111111111111111111111111111111111",
                 "GIT_TARGET": "2222222222222222222222222222222222222222",
                 "GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("already at", r.stdout)
        self.assertIn("not the tested commit", r.stdout)
        log = self.git_log.read_text()
        self.assertIn(" fetch ", log)
        self.assertIn(" checkout -q --detach", log)

    def test_ccache_launchers_when_ccache_exists(self):
        self.stub("ccache", "#!/bin/sh\nexit 0\n")
        clone = self.make_clone()
        r = self.run_build("--jobs", "1", "--dir", str(clone),
                           env={"GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        configure = self.configure_line()
        for flag in ("-DCMAKE_C_COMPILER_LAUNCHER=ccache",
                     "-DCMAKE_CXX_COMPILER_LAUNCHER=ccache",
                     "-DCMAKE_CUDA_COMPILER_LAUNCHER=ccache"):
            self.assertIn(flag, configure)

    def test_no_ccache_launchers_when_ccache_missing(self):
        if shutil.which("ccache"):
            self.skipTest("system ccache is installed")
        clone = self.make_clone()
        r = self.run_build("--jobs", "1", "--dir", str(clone),
                           env={"GIT_FIRST_STATUS": "", "GIT_SECOND_STATUS": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("ccache", self.configure_line())

    def test_help_clean(self):
        r = subprocess.run([BASH, str(BUILD), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("set -u", r.stdout)
        self.assertIn("--jobs N", r.stdout)

    def test_next_hint_uses_download_script(self):
        text = BUILD.read_text(encoding="utf-8")
        self.assertIn("./rtx-3060/download.sh", text)
        self.assertNotIn("hf download", text)
