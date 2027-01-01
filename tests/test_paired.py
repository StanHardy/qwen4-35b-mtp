import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import paired
import presets
import table
from tests import helpers

ROOT = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash") or "bash"
SHARED_PRESETS = helpers.SHARED_PRESETS
PRESET_NAMES = helpers.PRESET_NAMES
DEFAULT_PRESET = helpers.DEFAULT_PRESET
NON_DEFAULT_PRESET = helpers.NON_DEFAULT_PRESET
FAST_PRESET = helpers.FAST_PRESET
SLOW_PRESET = helpers.SLOW_PRESET


class PairedUnitTest(unittest.TestCase):
    def assert_usage_error(self, argv, text):
        with self.assertRaises(SystemExit) as cm:
            paired.parse_args(argv)
        self.assertIn(text, str(cm.exception))

    def test_parse_args_defaults(self):
        o = paired.parse_args([])
        self.assertEqual((o.preset, o.port, o.runs, o.timeout, o.uncensored, o.fast_prefill,
                          o.model, o.json_output, o.json_out),
                         (DEFAULT_PRESET["name"], 8080, 3, 1800, True, False, None, False, None))

    def test_parse_args_values(self):
        o = paired.parse_args(["--preset", NON_DEFAULT_PRESET, "--port", "8090", "--runs", "5", "--timeout", "60",
                               "--uncensored", "--model", "m.gguf", "--json", "--json-out", "out.json"])
        self.assertEqual((o.preset, o.port, o.runs, o.timeout, o.uncensored, o.model,
                          o.json_output, o.json_out),
                         (NON_DEFAULT_PRESET, 8090, 5, 60, True, "m.gguf", True, "out.json"))
        for name in PRESET_NAMES:
            self.assertEqual(paired.parse_args(["--preset", name]).preset, name)

    def test_parse_args_rejects_bad_values(self):
        self.assert_usage_error(["--preset"], "--preset needs a name")
        self.assert_usage_error(["--preset", "not-a-preset"], "--preset must be one of")
        self.assert_usage_error(["--port", "abc"], "--port takes a whole number")
        self.assert_usage_error(["--port", "0"], "--port must be 1 to 65535")
        self.assert_usage_error(["--runs", "0"], "--runs must be at least 1")
        self.assert_usage_error(["--timeout", "0"], "--timeout must be at least 1")
        self.assert_usage_error(["--model"], "--model needs a value")
        self.assert_usage_error(["--json-out"], "--json-out needs a value")
        self.assert_usage_error(["--foo"], "unknown argument --foo")
        self.assert_usage_error(["extra"], "unexpected argument extra")
        self.assert_usage_error(["not-a-preset"], "unexpected argument not-a-preset")
        if FAST_PRESET and SLOW_PRESET:
            self.assert_usage_error(["--preset", SLOW_PRESET["name"], "--fast-prefill"],
                                    presets.fast_prefill_message(SHARED_PRESETS))

    def test_serve_and_probe_commands(self):
        p = FAST_PRESET or DEFAULT_PRESET
        argv = ["--preset", p["name"], "--port", "8090", "--runs", "5",
                "--uncensored", "--model", "m.gguf"]
        if FAST_PRESET:
            argv.append("--fast-prefill")
        o = paired.parse_args(argv)
        base = paired.serve_command(o, mtp=False)
        self.assertEqual(base[:3], [BASH, str(paired.SERVE), p["name"]])
        self.assertIn("--no-mtp", base)
        self.assertIn("--uncensored", base)
        if FAST_PRESET:
            self.assertIn("--fast-prefill", base)
        self.assertEqual(base[base.index("--model"):base.index("--model") + 2], ["--model", "m.gguf"])
        self.assertEqual(base[base.index("--port"):base.index("--port") + 2], ["--port", "8090"])
        self.assertNotIn("--no-mtp", paired.serve_command(o, mtp=True))
        official = paired.parse_args(["--official"])
        self.assertFalse(official.uncensored)
        self.assertIn("--official", paired.serve_command(official, mtp=False))
        self.assertEqual(paired.probe_command(o),
                         [sys.executable, str(paired.PROBE), "http://127.0.0.1:8090", "--runs", "5", "--json"])

    def test_summarize_and_format(self):
        argv = ["--runs", "2"]
        if FAST_PRESET:
            argv += ["--preset", FAST_PRESET["name"], "--fast-prefill"]
        o = paired.parse_args(argv)
        baseline = {"median_tok_s": 60.0, "mean_tok_s": 61.0, "acceptance": None}
        mtp = {"median_tok_s": 80.0, "mean_tok_s": 81.0, "acceptance": 0.75}
        result = paired.summarize(o, baseline, mtp)
        self.assertEqual(result["delta_tok_s"], 20.0)
        self.assertEqual(result["gain"], 1.333)
        self.assertEqual(result["baseline"], baseline)
        self.assertEqual(result["mtp"], mtp)
        text = paired.format_text(result)
        self.assertIn("baseline 60.0 tok/s (MTP off)", text)
        self.assertIn("mtp      80.0 tok/s, 75% drafts accepted", text)
        self.assertIn("gain     1.33x (+20.0 tok/s)", text)
        if FAST_PRESET:
            self.assertIn("fast-prefill", text)
        no_gain = dict(result, gain=None)
        self.assertIn("gain     n/a", paired.format_text(no_gain))
        with self.assertRaises(paired.PairedError) as cm:
            paired.summarize(o, {"median_tok_s": 0.0}, {"median_tok_s": 80.0})
        self.assertIn("greater than 0", str(cm.exception))

    def test_parse_card_markdown_options(self):
        o = paired.parse_args(["--card", "cards/test.md", "--markdown", "--by", "@me",
                               "--card-name", "Card", "--note", "hello"])
        self.assertEqual((o.card, o.markdown, o.by, o.card_name, o.note),
                         ("cards/test.md", True, "@me", "Card", "hello"))
        o = paired.parse_args([])
        self.assertEqual((o.card, o.markdown, o.by, o.card_name, o.note),
                         (None, False, "@your-handle", None, None))
        for flag in ("--card", "--by", "--card-name", "--note"):
            self.assert_usage_error([flag], f"{flag} needs a value")
        self.assert_usage_error(["--card", " "], "--card needs a file")
        self.assert_usage_error(["--by", " "], "--by needs a name")
        self.assert_usage_error(["--card-name", " "], "--card-name needs a name")
        self.assert_usage_error(["--note", " "], "--note needs text")
        self.assert_usage_error(["--markdown", "--json"], "use either --json or --markdown")

    def test_card_details_markdown_gain_none_and_card_validation(self):
        p = DEFAULT_PRESET
        switches = helpers.switches(p)
        cfg = {"n_max": p["nmax"], "ctx": p["ctx"], "kv": p["kv"], "cache_mib": p["cache"],
               "switches": switches, "preset": p["name"], "gpu": "cfg gpu"}
        o = paired.parse_args(["--runs", "2"])
        result = paired.summarize(o, {"median_tok_s": 60.0, "gpu": ""},
                                  {"median_tok_s": 80.0, "acceptance": 0.8, "gpu": "", "build": "b"})
        details = paired.card_details(o, result, cfg)
        self.assertEqual(details["name"], "RTX 3060 12GB")
        self.assertIn(f"| RTX 3060 12GB | 60.0 | 80.0 | 1.33x | {p['nmax']} | 0.80 | @your-handle |", details["markdown"])
        self.assertIn("\\* RTX 3060 12GB:", details["markdown"])
        no_gain = dict(result, gain=None)
        details = paired.card_details(o, no_gain, cfg)
        self.assertIn(f"| RTX 3060 12GB | 60.0 | 80.0 | n/a | {p['nmax']} | 0.80 | @your-handle |", details["markdown"])
        zero = dict(result, baseline={"median_tok_s": 0.0, "gpu": ""})
        with self.assertRaises(paired.PairedError) as cm:
            paired.card_details(paired.parse_args(["--card", "x.md", "--runs", "2"]), zero, cfg)
        self.assertIn("greater than 0", str(cm.exception))
        no_acc = paired.summarize(o, {"median_tok_s": 60.0}, {"median_tok_s": 80.0})
        with self.assertRaises(paired.PairedError) as cm:
            paired.card_details(paired.parse_args(["--markdown"]), no_acc, cfg)
        self.assertIn("no draft acceptance", str(cm.exception))

    def test_probe_timeout_parsing_and_finite_speed(self):
        self.assertEqual(paired.parse_args([]).probe_timeout, 3600)
        self.assertEqual(paired.parse_args(["--probe-timeout", "7"]).probe_timeout, 7)
        self.assert_usage_error(["--probe-timeout"], "--probe-timeout needs a value")
        self.assert_usage_error(["--probe-timeout", "0"], "--probe-timeout must be at least 1")
        self.assertEqual(paired.finite_speed(60.0, "median"), 60.0)
        for bad in (True, False, 0, -1.0, float("nan"), float("inf"), "60"):
            with self.subTest(bad=bad):
                with self.assertRaises(paired.PairedError):
                    paired.finite_speed(bad, "median")

    def test_probe_timeout_and_nonfinite_result(self):
        opts = paired.parse_args(["--probe-timeout", "7", "--runs", "1"])
        done = subprocess.CompletedProcess([], 0, stdout=json.dumps({"median_tok_s": 60.0}), stderr="")
        with mock.patch.object(paired.subprocess, "run", return_value=done) as run:
            self.assertEqual(paired.run_probe(opts)["median_tok_s"], 60.0)
        self.assertEqual(run.call_args.kwargs["timeout"], 7)
        for bad in ("NaN", "true", "0", "-1", '"60"'):
            done = subprocess.CompletedProcess([], 0, stdout='{"median_tok_s": %s}' % bad, stderr="")
            with mock.patch.object(paired.subprocess, "run", return_value=done):
                with self.assertRaises(paired.PairedError):
                    paired.run_probe(opts)
        with mock.patch.object(paired.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(["probe.py"], 7)):
            with self.assertRaises(paired.PairedError) as cm:
                paired.run_probe(opts)
        self.assertIn("probe.py timed out after 7 seconds", str(cm.exception))

    def test_cleanup_failure_keeps_primary_error(self):
        opts = paired.parse_args(["--runs", "1"])
        proc = mock.Mock(pid=4321)
        with mock.patch.object(paired.proctree, "start_popen", return_value=proc), \
             mock.patch.object(paired.proctree, "snapshot_descendants",
                               return_value={4321}) as snap, \
             mock.patch.object(paired, "wait_for_serving",
                               side_effect=paired.PairedError("serve.sh wasn't ready")), \
             mock.patch.object(paired, "stop_server", return_value=False) as stop:
            with self.assertRaises(paired.PairedError) as cm:
                paired.run_arm(opts, mtp=False)
        self.assertEqual(snap.call_args.args[0], proc.pid)
        self.assertEqual(stop.call_args.args, (proc, {4321}))
        self.assertIn("serve.sh wasn't ready", str(cm.exception))
        self.assertIn("serve.sh did not stop (pid 4321)", str(cm.exception))

    def test_hyphen_value_is_not_help(self):
        o = paired.parse_args(["--model", "-h"])
        self.assertEqual(o.model, "-h")
        self.assertFalse(o.help_requested)
        self.assertTrue(paired.parse_args(["--help"]).help_requested)

    def test_help_exits_zero(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            paired.main(["--help"])
        self.assertIn("Usage:", out.getvalue())
        for flag in ("--json-out", "--card", "--markdown", "--by", "--card-name", "--note"):
            self.assertIn(flag, out.getvalue())
        for name in PRESET_NAMES:
            self.assertIn(name, out.getvalue())

    def test_wait_for_serving_timeout_and_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "serve.log"
            log.write_text("starting\n")
            proc = mock.Mock()
            proc.poll.return_value = None
            with mock.patch.object(paired.time, "monotonic", side_effect=[0.0, 0.0, 0.2, 0.2, 0.2]):
                with mock.patch.object(paired.time, "sleep"):
                    with self.assertRaises(paired.PairedError) as cm:
                        paired.wait_for_serving(log, proc, 0.1)
            self.assertIn("wasn't ready", str(cm.exception))
            self.assertIn("starting", str(cm.exception))
            proc.poll.return_value = 2
            with self.assertRaises(paired.PairedError) as cm:
                paired.wait_for_serving(log, proc, 5)
            self.assertIn("exited with code 2", str(cm.exception))


class PairedLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "rtx-3060").mkdir()
        shutil.copy(ROOT / "paired.py", self.root / "paired.py")
        shutil.copy(ROOT / "presets.py", self.root / "presets.py")
        shutil.copy(ROOT / "proctree.py", self.root / "proctree.py")
        shutil.copy(ROOT / "rtx-3060" / "presets.conf", self.root / "rtx-3060" / "presets.conf")
        p = DEFAULT_PRESET
        mode = "deep" if p["draft_ub"] else "short"
        switches = helpers.switches(p)
        self.default_config = json.dumps({
            "engine": "fake", "version": "build 1, commit abcdef1", "gpu": "Fake GPU",
            "free_vram_mib": helpers.CARD_LIMITS["REF_FREE_MIB"],
            "model": "/fake/model.gguf", "url": "http://127.0.0.1:8080",
            "preset": p["name"], "ctx": p["ctx"], "kv": p["kv"], "mtp": True,
            "n_max": p["nmax"], "threads": 8, "cache_mib": p["cache"],
            "fast_prefill": False, "stock": False, "mode": f"patched (rtx-3060/env.sh {mode})",
            "switches": switches, "warnings": [], "host": "127.0.0.1",
            "port": 8080, "model_name": "qwen4-35b-a3b-uncensored", "uncensored": True,
            "api_key_source": "none", "api_key_path": "", "api_key_env": "",
            "log_dir": "/tmp", "log_keep": 10, "command": ["./rtx-3060/serve.sh"]})
        self.probe_counter = self.root / "probe.count"
        self.serve_log = self.root / "serve.args"
        self.serve_sh = self.root / "rtx-3060" / "serve.sh"
        self.serve_sh.write_text("""#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$PAIRED_TEST_SERVE_LOG"
case " $* " in
  *" --dry-run --json "*)
    if [ -n "${PAIRED_TEST_SERVE_CONFIG_FAIL:-}" ]; then
      echo "config broke" >&2
      exit 2
    fi
    if [ -n "${PAIRED_TEST_SERVE_CONFIG:-}" ]; then
      printf '%s\\n' "$PAIRED_TEST_SERVE_CONFIG"
    else
      echo "missing PAIRED_TEST_SERVE_CONFIG" >&2
      exit 2
    fi
    exit 0 ;;
esac
echo "engine  fake"
if [ -n "${PAIRED_TEST_NO_SERVING:-}" ]; then
  sleep 60
  exit 0
fi
echo "serving qwen4-35b-a3b at http://127.0.0.1:8080/v1 (OpenAI compatible)"
trap 'exit 0' INT TERM
while :; do sleep 0.2; done
""", encoding="utf-8")
        self.probe_py = self.root / "probe.py"
        self.probe_py.write_text("""import json, os, sys
from pathlib import Path
counter = Path(os.environ["PAIRED_TEST_PROBE_COUNT"])
n = int(counter.read_text()) if counter.exists() else 0
n += 1
counter.write_text(str(n))
base = {"url": sys.argv[1], "build": "fake build", "runs": 3, "speeds": [60.0, 60.0, 60.0],
        "median_tok_s": 60.0, "mean_tok_s": 60.0, "draft_n": 0, "draft_n_accepted": 0,
        "acceptance": None, "gpu": "Fake GPU", "prompt_source": "default"}
if n > 1:
    if os.environ.get("PAIRED_TEST_NO_ACCEPTANCE") == "1":
        base.update(speeds=[80.0, 80.0, 80.0], median_tok_s=80.0, mean_tok_s=80.0,
                    draft_n=0, draft_n_accepted=0, acceptance=None)
    else:
        base.update(speeds=[80.0, 80.0, 80.0], median_tok_s=80.0, mean_tok_s=80.0,
                    draft_n=30, draft_n_accepted=24, acceptance=0.8)
print(json.dumps(base))
""", encoding="utf-8")

    def run_paired(self, *args, env=None, timeout=60):
        e = dict(os.environ)
        e["PAIRED_TEST_SERVE_LOG"] = str(self.serve_log)
        e["PAIRED_TEST_PROBE_COUNT"] = str(self.probe_counter)
        e["PAIRED_TEST_SERVE_CONFIG"] = self.default_config
        e.update(env or {})
        return subprocess.run([sys.executable, str(self.root / "paired.py"), *args],
                              capture_output=True, text=True, timeout=timeout, env=e, cwd=str(self.root))

    def test_paired_runs_two_arms_and_prints_json(self):
        out_file = self.root / "result.json"
        r = self.run_paired("--json", "--json-out", str(out_file), "--runs", "2", "--port", "8091")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["preset"], DEFAULT_PRESET["name"])
        self.assertEqual(data["runs"], 2)
        self.assertEqual(data["port"], 8091)
        self.assertEqual(data["baseline"]["median_tok_s"], 60.0)
        self.assertEqual(data["mtp"]["median_tok_s"], 80.0)
        self.assertEqual(data["delta_tok_s"], 20.0)
        self.assertEqual(data["gain"], 1.333)
        self.assertEqual(json.loads(out_file.read_text()), data)
        calls = self.serve_log.read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertIn("--no-mtp", calls[0].split())
        self.assertIn(DEFAULT_PRESET["name"], calls[0].split())
        self.assertIn("--port 8091", calls[0])
        self.assertNotIn("--no-mtp", calls[1].split())
        self.assertIn("--port 8091", calls[1])

    def test_paired_text_output_and_flags(self):
        argv = ["--uncensored", "--model", "m.gguf"]
        if FAST_PRESET:
            argv = ["--preset", FAST_PRESET["name"], "--fast-prefill"] + argv
        r = self.run_paired(*argv)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("baseline 60.0 tok/s (MTP off)", r.stdout)
        self.assertIn("mtp      80.0 tok/s, 80% drafts accepted", r.stdout)
        self.assertIn("gain     1.33x (+20.0 tok/s)", r.stdout)
        self.assertIn("uncensored", r.stdout)
        if FAST_PRESET:
            self.assertIn("fast-prefill", r.stdout)
        calls = self.serve_log.read_text().splitlines()
        for call in calls:
            self.assertIn("--uncensored", call.split())
            if FAST_PRESET:
                self.assertIn("--fast-prefill", call.split())
            self.assertIn("--model m.gguf", call)
        self.assertIn("--no-mtp", calls[0].split())
        self.assertNotIn("--no-mtp", calls[1].split())

    def test_server_never_ready_fails_cleanly(self):
        r = self.run_paired("--timeout", "1", env={"PAIRED_TEST_NO_SERVING": "1"}, timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("paired.py: serve.sh wasn't ready", r.stderr)
        self.assertIn("--- serve.sh output ---", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_card_written_valid_with_table_loader(self):
        card = self.root / "cards" / "test-gpu.md"
        card.parent.mkdir()
        r = self.run_paired("--card", str(card), "--card-name", "Test GPU", "--by", "@tester",
                            "--note", "A test run on a 3060.")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = card.read_text(encoding="utf-8")
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(text.count("---\n"), 2)
        row = table.load(card)
        self.assertEqual((row["card"], row["baseline"], row["mtp"], row["n-max"],
                          row["acceptance"], row["by"], row["note"]),
                         ("Test GPU", "60.0", "80.0", str(DEFAULT_PRESET["nmax"]), "0.80",
                          "@tester", "A test run on a 3060."))
        calls = self.serve_log.read_text().splitlines()
        self.assertEqual(len(calls), 3)
        self.assertIn("--dry-run --json", calls[-1])
        self.assertNotIn("--no-mtp", calls[-1].split())

    def test_card_defaults_notes_and_json_combination(self):
        card = self.root / "default.md"
        r = self.run_paired("--card", str(card), "--json", "--by", "@tester")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["gain"], 1.333)
        row = table.load(card)
        self.assertEqual(row["card"], "Fake GPU")
        self.assertEqual(row["by"], "@tester")
        p = DEFAULT_PRESET
        switches = helpers.switches(p)
        for part in ("Fake GPU", f"{p['name']} preset", f"{p['ctx']:,} window",
                     f"{p['kv']} KV cache", f"MTP n-max {p['nmax']}",
                     f"MoE cache {p['cache']:,} MiB", switches,
                     "probe.py median of 3 runs", "fake build"):
            self.assertIn(part, row["note"])

    def test_card_missing_acceptance_writes_nothing(self):
        card = self.root / "no.md"
        r = self.run_paired("--card", str(card), env={"PAIRED_TEST_NO_ACCEPTANCE": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("paired.py: the MTP arm has no draft acceptance", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertFalse(card.exists())

    def test_card_config_failures_are_clean_and_write_nothing(self):
        cases = (
            ({"PAIRED_TEST_SERVE_CONFIG_FAIL": "1"}, "failed with code 2"),
            ({"PAIRED_TEST_SERVE_CONFIG": "not json"}, "did not print one JSON object"),
            ({"PAIRED_TEST_SERVE_CONFIG": '{"n_max": "4"}'}, "has no integer n_max"),
        )
        for env, expected in cases:
            self.probe_counter.unlink(missing_ok=True)
            card = self.root / "bad.md"
            r = self.run_paired("--card", str(card), env=env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(expected, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertFalse(card.exists())

    def test_preflight_rejects_bad_outputs_before_serving(self):
        missing = self.root / "missing"
        cases = (
            (["--model", " "], "--model needs a value"),
            (["--json-out", " "], "--json-out needs a value"),
            (["--by", "bad|name"], "--by must not contain '|' or a newline"),
            (["--card-name", "bad\nname"], "--card-name must not contain '|' or a newline"),
            (["--note", "bad|note"], "--note must not contain '|' or a newline"),
            (["--card", str(missing / "card.md")], "--card folder"),
            (["--json-out", str(missing / "out.json")], "--json-out folder"),
        )
        for args, expected in cases:
            with self.subTest(args=args):
                r = self.run_paired(*args)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("paired.py: ", r.stderr)
                self.assertIn(expected, r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertFalse(self.serve_log.exists())
                self.assertFalse(self.probe_counter.exists())

    def test_card_write_failure_is_clean(self):
        card = self.root / "missing" / "card.md"
        r = self.run_paired("--card", str(card), "--by", "@tester")
        self.assertEqual(r.returncode, 1)
        self.assertIn("paired.py: --card folder", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertFalse(card.exists())
        self.assertFalse(card.parent.exists())
        self.assertFalse(self.serve_log.exists())

    def test_markdown_output_row_and_footnote(self):
        r = self.run_paired("--markdown", "--card-name", "Test GPU", "--by", "@tester",
                            "--note", "A test run.")
        self.assertEqual(r.returncode, 0, r.stderr)
        nmax = DEFAULT_PRESET["nmax"]
        self.assertIn(f"| Test GPU | 60.0 | 80.0 | 1.33x | {nmax} | 0.80 | @tester |", r.stdout)
        self.assertIn("\\* Test GPU: A test run.", r.stdout)
        self.assertNotIn("baseline 60.0 tok/s (MTP off)", r.stdout)
        calls = self.serve_log.read_text().splitlines()
        self.assertEqual(len(calls), 3)
        self.assertIn("--dry-run --json", calls[-1])

    def test_markdown_with_json_fails_cleanly(self):
        r = self.run_paired("--markdown", "--json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("paired.py: use either --json or --markdown, not both", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_probe_failure_is_clean(self):
        self.probe_py.write_text("import sys\nprint('probe broke', file=sys.stderr)\nsys.exit(3)\n",
                                 encoding="utf-8")
        r = self.run_paired(timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("paired.py: probe.py failed with code 3: probe broke", r.stderr)
        self.assertIn("--- serve.sh output ---", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_custom_preset_default_is_used(self):
        (self.root / "rtx-3060" / "presets.conf").write_text(
            "custom 4096 f16 2 0 1000 0 0 0\n", encoding="utf-8")
        r = self.run_paired("--json", "--runs", "2")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["preset"], "custom")
        calls = self.serve_log.read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertIn("custom", calls[0].split())
        self.assertIn("custom", calls[1].split())

    def test_env_presets_file_override(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "other.conf"
            path.write_text("other 4096 f16 2 0 1000 0 0 0\n", encoding="utf-8")
            r = self.run_paired("--json", "--runs", "2", env={"QWEN4_PRESETS_FILE": path.as_posix()})
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["preset"], "other")
            calls = self.serve_log.read_text().splitlines()
            self.assertEqual(len(calls), 2)
            self.assertIn("other", calls[0].split())
            self.assertIn("other", calls[1].split())


if __name__ == "__main__":
    unittest.main()
