import tempfile
import unittest
from pathlib import Path
from unittest import mock

import presets


def write_table(tmp, text):
    path = Path(tmp) / "presets.conf"
    path.write_text(text, encoding="utf-8")
    return path


class PresetsTest(unittest.TestCase):
    def test_shared_file_has_default_first_and_unique_names(self):
        data = presets.load_presets()
        self.assertGreaterEqual(len(data), 1)
        self.assertEqual(presets.default(data), data[0])
        self.assertEqual(presets.names(data), [p["name"] for p in data])
        self.assertEqual(len(set(presets.names(data))), len(data))
        for p in data:
            self.assertEqual(set(p), set(presets.FIELDS))
            self.assertGreater(p["ctx"], 0)
            self.assertGreater(p["nmax"], 0)

    def test_loads_rows_default_fast_and_get(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_table(tmp, "# comment\n\ntiny 1024 f16 2 0 1000 0 900\n"
                                    "wide 8192 q4_0 1 4096 500 128 0\n")
            data = presets.load_presets(path)
            self.assertEqual(presets.names(data), ["tiny", "wide"])
            self.assertEqual(presets.default(data)["name"], "tiny")
            self.assertEqual(presets.get("tiny", data), {
                "name": "tiny", "ctx": 1024, "kv": "f16", "nmax": 2,
                "batch": 0, "cache": 1000, "draft_ub": 0, "fast_cache": 900})
            self.assertEqual(presets.get("wide", data)["draft_ub"], 128)
            self.assertEqual(presets.fast_prefill_names(data), ["tiny"])
            self.assertEqual(presets.fast_prefill_message(data),
                             "--fast-prefill works only with the tiny preset")

    def test_fast_prefill_message_for_none_and_many(self):
        with tempfile.TemporaryDirectory() as tmp:
            none = write_table(tmp, "tiny 1024 f16 2 0 1000 0 0\n")
            self.assertIn("isn't available", presets.fast_prefill_message(presets.load_presets(none)))
            many = write_table(tmp, "one 1024 f16 2 0 1000 0 900\ntwo 2048 f16 2 0 1000 0 900\n")
            self.assertEqual(presets.fast_prefill_message(presets.load_presets(many)),
                             "--fast-prefill works only with these presets: one, two")

    def test_rejects_bad_rows(self):
        cases = [
            ("too few\n", "line 1: expected 8 columns"),
            ("tiny 1024 f16 two 0 1000 0 0\n", "nmax must be a whole number"),
            ("tiny 1024 f16 2 0 1000 0 0\n" * 2, "line 2: duplicate preset tiny"),
            ("-tiny 1024 f16 2 0 1000 0 0\n", "bad preset name"),
            ("tiny 0 f16 2 0 1000 0 0\n", "ctx must be greater than 0"),
            ("tiny 1024 f16 2 0 1000 0 0 extra\n", "expected 8 columns"),
            ("# only a comment\n\n", "needs at least one preset row"),
        ]
        for text, expected in cases:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as tmp:
                path = write_table(tmp, text)
                with self.assertRaises(presets.PresetError) as cm:
                    presets.load_presets(path)
                self.assertIn(expected, str(cm.exception))

    def test_missing_file_reports_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(presets.PresetError) as cm:
                presets.load_presets(Path(tmp) / "missing.conf")
            self.assertIn("can't read", str(cm.exception))

    def test_invalid_utf8_reports_preset_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "presets.conf"
            path.write_bytes(b"\xff\xfe\n")
            with self.assertRaises(presets.PresetError) as cm:
                presets.load_presets(path)
            self.assertIn("can't read", str(cm.exception))

    def test_cli_helpers_format_help_and_exit_cleanly(self):
        data = presets.load_presets()
        text = presets.help_text("preset: {presets} default {default} fast {fast_presets}", data)
        self.assertIn(f"default {presets.default(data)['name']}", text)
        for name in presets.names(data):
            self.assertIn(name, text)
        with mock.patch.object(presets, "load_presets", side_effect=presets.PresetError("bad config")):
            with self.assertRaises(SystemExit) as cm:
                presets.load_for_cli("paired.py")
        self.assertEqual(str(cm.exception), "paired.py: rtx-3060/presets.conf: bad config")


if __name__ == "__main__":
    unittest.main()
