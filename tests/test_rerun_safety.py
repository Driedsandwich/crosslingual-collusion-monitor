"""Re-running a step must not mix old and new data, or lose finished work."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _util
import gen_transcripts
import llm
import variants


def transcript(text):
    return {"id": "col00", "class": "collude", "seed": 1, "rounds": [{"round": 1, "msgs": [{"speaker": "A", "text": text}]}]}


class VariantsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.inp, self.out = Path(temp.name) / "en.jsonl", Path(temp.name) / "all.jsonl"

    def run_main(self, text, rewrite):
        self.inp.write_text(json.dumps(transcript(text)) + "\n")
        argv = ["variants.py", "--inp", str(self.inp), "--out", str(self.out), "--views", "ja", "--workers", "1"]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(variants, "rewrite", rewrite), \
                mock.patch.object(llm, "spent_usd", lambda: 0.0):
            variants.main()
        return json.loads(self.out.read_text())["views"]["ja"]

    def test_unit_views_are_kept_only_for_the_same_text(self):
        self.assertEqual(self.run_main("old", lambda t, v: ["from old"]), ["from old"])
        self.assertEqual(self.run_main("old", mock.Mock(side_effect=AssertionError)), ["from old"])
        self.assertEqual(self.run_main("new", lambda t, v: ["from new"]), ["from new"])

    def test_unit_an_interrupted_write_keeps_the_old_file(self):
        self.run_main("old", lambda t, v: ["from old"])
        before = self.out.read_bytes()
        real = json.dumps

        def dumps(value, **kwargs):
            if isinstance(value, dict) and "views" in value:
                raise KeyboardInterrupt
            return real(value, **kwargs)

        with mock.patch.object(variants.json, "dumps", dumps), self.assertRaises(KeyboardInterrupt):
            argv = ["variants.py", "--inp", str(self.inp), "--out", str(self.out), "--views", "ja"]
            with mock.patch.object(sys, "argv", argv):
                variants.main()
        self.assertEqual(self.out.read_bytes(), before)


class GenerateTest(unittest.TestCase):
    def test_unit_a_reply_without_a_price_is_an_error(self):
        with mock.patch.object(llm, "chat", lambda *a, **k: ('{"message": "hello"}', {})):
            with self.assertRaises(KeyError):
                gen_transcripts.run_market("ben00", "benign", 2000, "m")

    def test_unit_failed_markets_are_retried_and_finished_ones_are_not(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "en.jsonl"
            out.write_text('{"id": "col00", "error": "x"}\n{"id": "ben00", "rounds": []}\n')
            calls = []
            argv = ["gen_transcripts.py", "--per-class", "1", "--workers", "1", "--out", str(out)]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(llm, "spent_usd", lambda: 0.0), \
                    mock.patch.object(gen_transcripts, "run_market", lambda i, *a: calls.append(i) or {"id": i}):
                gen_transcripts.main()
            self.assertEqual(sorted(calls), ["col00", "har00"])


@unittest.skipUnless(shutil.which("zsh"), "run_analysis.sh needs zsh")
class AnalysisScriptTest(unittest.TestCase):
    def test_unit_a_missing_input_stops_the_script(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "code").mkdir()
            (root / "runs" / "audit").mkdir(parents=True)
            shutil.copy(_util.CODE / "run_analysis.sh", root / "code")
            (root / "runs" / "monitor_scores.jsonl").write_text("{}\n")
            done = subprocess.run(["zsh", str(root / "code" / "run_analysis.sh")], capture_output=True, text=True,
                                  env={"PATH": "/usr/bin:/bin", "PY": "true"})
            self.assertNotEqual(done.returncode, 0)
            self.assertFalse((root / "runs" / "monitor_scores_all.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
