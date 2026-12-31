import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SRC = Path("rtx-3060/download.sh").resolve()
BASH = shutil.which("bash")
MODEL_REL = Path("qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf")
TABLE_REL = Path("qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf")
OTHER_REL = Path("qwen4-uncensored/Qwen4-35B-A3B-Uncensored-Heretic-v3-UD-IQ4_XS-00002-of-00002.gguf")


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.script = self.root / "rtx-3060" / "download.sh"
        self.script.parent.mkdir(parents=True)
        body = SRC.read_text(encoding="utf-8")
        body = re.sub(r"MODEL_SIZE=\d+", "MODEL_SIZE=16", body)
        body = re.sub(r"TABLE_SIZE=\d+", "TABLE_SIZE=16", body)
        self.script.write_text(body, encoding="utf-8")
        self.stub("curl", """#!/bin/sh
echo "$*" >> "$CURL_LOG"
out=""
while [ $# -gt 0 ]; do
  if [ "$1" = "-o" ]; then
    out=$2
    shift 2
  else
    shift
  fi
done
if [ -n "$out" ]; then
  printf '0123456789abcdef' > "$out"
fi
exit 0
""")
        self.stub("df", """#!/bin/sh
if [ "${DF_BAD:-0}" = 1 ]; then
  echo "garbage"
else
  printf '%s\\n' 'Filesystem 1024-blocks Used Available Capacity Mounted on' 'fake 999999999 0 500000000 1% /'
fi
""")
        real_ln = shlex.quote(shutil.which("ln"))
        self.stub("ln", f"""#!/bin/sh
if [ "${{LN_FAIL:-0}}" = 1 ]; then
  echo "$*" >> "$LN_LOG"
  exit 1
fi
exec {real_ln} "$@"
""")

    def stub(self, name, text):
        path = self.bin / name
        path.write_text(text)
        os.chmod(path, 0o755)

    def run_small(self, *args, env=None):
        e = dict(os.environ)
        e["PATH"] = str(self.bin) + os.pathsep + e["PATH"]
        e["CURL_LOG"] = str(self.root / "curl.log")
        e["LN_LOG"] = str(self.root / "ln.log")
        e.update(env or {})
        return subprocess.run([BASH, str(self.script), *args], capture_output=True,
                              text=True, timeout=30, env=e)

    def test_help_clean(self):
        r = subprocess.run([BASH, str(SRC), "--help"], capture_output=True,
                           text=True, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("set -u", r.stdout)

    def test_oversized_part_rejected(self):
        part = self.root / (str(MODEL_REL) + ".part")
        part.parent.mkdir(parents=True)
        part.write_bytes(b"x" * 20)
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("delete it and run this again", r.stderr)
        self.assertFalse((self.root / "curl.log").exists())

    def test_bad_df_rejected(self):
        r = self.run_small("--no-check", env={"DF_BAD": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't read the free space", r.stderr)

    def test_small_download_succeeds(self):
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ready", r.stdout)
        self.assertEqual((self.root / MODEL_REL).stat().st_size, 16)
        self.assertEqual((self.root / TABLE_REL).stat().st_size, 16)
        self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 2)

    def test_bad_sha_removes_part_and_fails(self):
        r = self.run_small()
        self.assertEqual(r.returncode, 1)
        self.assertIn("came down damaged", r.stderr)
        self.assertFalse((self.root / (str(MODEL_REL) + ".part")).exists())
        self.assertFalse((self.root / MODEL_REL).exists())

    def test_shared_table_is_hardlink(self):
        other = self.root / OTHER_REL
        other.parent.mkdir(parents=True)
        other.write_bytes(b"y" * 16)
        r = self.run_small("--no-check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("table   shared with", r.stdout)
        self.assertTrue(os.path.samefile(self.root / TABLE_REL, other))
        self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 1)

    def test_hardlink_failure_never_symlinks(self):
        other = self.root / OTHER_REL
        other.parent.mkdir(parents=True)
        other.write_bytes(b"y" * 16)
        r = self.run_small("--no-check", env={"LN_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        table = self.root / TABLE_REL
        self.assertFalse(table.is_symlink())
        self.assertEqual(len((self.root / "curl.log").read_text().splitlines()), 2)
        tokens = [tok for line in (self.root / "ln.log").read_text().splitlines() for tok in line.split()]
        self.assertNotIn("-s", tokens)
