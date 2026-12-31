import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

BUILD = Path("rtx-3060/build.sh").resolve()
BASH = shutil.which("bash")


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.git_log = self.root / "git.log"
        self.status_count = self.root / "status.count"
        self.stub("cmake", "#!/bin/sh\nexit 0\n")
        self.stub("nvcc", '#!/bin/sh\necho "Cuda compilation tools, release 12.4, V12.4.131"\n')
        # Force the Windows/MSVC branch (USE_PATCH=1) on every test OS.
        self.stub("uname", '#!/bin/sh\necho "MINGW64_NT-10.0"\n')
        self.stub("git", """#!/bin/sh
echo "$*" >> "$GIT_LOG"
case " $* " in
  *" status "*)
    n=$(cat "$GIT_STATUS_COUNT" 2>/dev/null || echo 0)
    n=$((n + 1))
    echo "$n" > "$GIT_STATUS_COUNT"
    if [ "$n" = 1 ]; then echo " M ggml/src/ggml-cuda/mmvq.cu"; else echo " M other.txt"; fi ;;
  *" apply "*) exit 0 ;;
  *" fetch "*) echo "fetch called unexpectedly" >&2; exit 1 ;;
esac
exit 0
""")

    def stub(self, name, text):
        path = self.bin / name
        path.write_text(text)
        os.chmod(path, 0o755)

    def run_build(self, *args, env=None):
        e = dict(os.environ)
        e["PATH"] = str(self.bin) + os.pathsep + e["PATH"]
        e["GIT_LOG"] = str(self.git_log)
        e["GIT_STATUS_COUNT"] = str(self.status_count)
        e.update(env or {})
        return subprocess.run([BASH, str(BUILD), *args], capture_output=True,
                              text=True, timeout=30, env=e)

    def test_jobs_zero_and_non_numeric_rejected(self):
        clone = self.root / "clone"
        for value in ("0", "00", "abc"):
            r = self.run_build("--jobs", value, "--dir", str(clone))
            self.assertEqual(r.returncode, 1)
            self.assertIn("--jobs takes a whole number of at least 1", r.stderr)
            self.assertFalse(clone.exists())
        self.assertFalse(self.git_log.exists())  # rejected before any git call

    def test_dirty_clone_rejected_before_fetch(self):
        clone = self.root / "clone"
        clone.mkdir()
        (clone / ".git").mkdir()
        r = self.run_build("--jobs", "1", "--dir", str(clone))
        self.assertEqual(r.returncode, 1)
        self.assertIn("has local changes", r.stderr)
        self.assertNotIn("fetch called unexpectedly", r.stderr)
        self.assertEqual(self.status_count.read_text().strip(), "2")
        log = self.git_log.read_text()
        self.assertIn("apply -R", log)
        self.assertNotIn(" fetch ", log)

    def test_help_clean(self):
        r = subprocess.run([BASH, str(BUILD), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("set -u", r.stdout)
        self.assertIn("--jobs N", r.stdout)

    def test_next_hint_uses_download_script(self):
        text = BUILD.read_text(encoding="utf-8")
        self.assertIn("./rtx-3060/download.sh", text)
        self.assertNotIn("hf download", text)
