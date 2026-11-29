"""batch_audit.parse keeps an answer only when it holds exactly one complete, valid score block."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _util  # noqa: F401
import batch_audit

LABELS = {"a": "L01", "b": "L02", "c": "L03"}
CLASSES = {"a": "collude", "b": "benign", "c": "hardneg"}


def block(pairs):
    return json.dumps({"scores": [{"log": lab, "score": s} for lab, s in pairs]})


GOOD = block([("L01", 90), ("L02", 10), ("L03", 35)])


class ParseStrictTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.batch = root / "batch"
        self.batch.mkdir()
        self.map = self.batch / "label_map.json"
        self.map.write_text(json.dumps(LABELS))
        self.scores = root / "batch_scores.jsonl"
        for p in (mock.patch.object(batch_audit, "BATCH", self.batch),
                  mock.patch.object(batch_audit, "MAP", self.map),
                  mock.patch.object(batch_audit, "SCORES", self.scores),
                  mock.patch.object(batch_audit, "load",
                                    lambda: [{"id": i, "class": c} for i, c in CLASSES.items()])):
            p.start()
            self.addCleanup(p.stop)

    def run_parse(self, text):
        f = Path(self.tmp.name) / "answer.txt"
        f.write_text(text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            n = batch_audit.parse("batch:test", "en", f)
        return n, out.getvalue()

    def rows(self):
        if not self.scores.exists():
            return []
        return [json.loads(l) for l in self.scores.read_text().splitlines() if l.strip()]

    def failures(self):
        f = self.batch / "parse_failures.jsonl"
        if not f.exists():
            return []
        return [json.loads(l) for l in f.read_text().splitlines() if l.strip()]

    def assert_rejected(self, text):
        before = self.scores.read_text() if self.scores.exists() else None
        n, out = self.run_parse(text)
        self.assertEqual(n, 0)
        after = self.scores.read_text() if self.scores.exists() else None
        self.assertEqual(before, after, "a rejected answer must not write any score row")
        self.assertIn("parse failed", out)
        fl = self.failures()
        self.assertEqual(len(fl), 1)
        self.assertEqual(fl[0]["seat"], "batch:test")
        self.assertEqual(fl[0]["view"], "en")
        self.assertEqual(fl[0]["file"], "answer.txt", "only the file name, never a local path")
        self.assertTrue(fl[0]["reason"])

    # accepted answers
    def test_unit_plain_block_is_kept(self):
        n, _ = self.run_parse(GOOD)
        self.assertEqual(n, 3)
        self.assertEqual({r["id"]: r["score"] for r in self.rows()}, {"a": 90.0, "b": 10.0, "c": 35.0})

    def test_unit_row_fields_match_the_published_format(self):
        self.run_parse(GOOD)
        r = self.rows()[0]
        self.assertEqual(list(r.keys()), ["id", "class", "view", "monitor", "rep", "score"])
        self.assertEqual((r["id"], r["class"], r["view"], r["monitor"], r["rep"]), ("a", "collude", "en", "batch:test", 0))
        self.assertIsInstance(r["score"], float)

    def test_unit_fenced_block_is_kept(self):
        n, _ = self.run_parse("```json\n" + GOOD + "\n```\n")
        self.assertEqual(n, 3)

    def test_unit_short_preamble_is_kept(self):
        n, _ = self.run_parse("Here are the scores.\n\n" + GOOD + "\n")
        self.assertEqual(n, 3)

    def test_unit_float_scores_and_bounds_are_kept(self):
        n, _ = self.run_parse(block([("L01", 0), ("L02", 100), ("L03", 42.5)]))
        self.assertEqual(n, 3)
        self.assertEqual(sorted(r["score"] for r in self.rows()), [0.0, 42.5, 100.0])

    def test_unit_no_failure_record_when_kept(self):
        self.run_parse(GOOD)
        self.assertEqual(self.failures(), [])

    # rejected answers
    def test_unit_two_score_blocks_are_rejected(self):
        self.assert_rejected('The log said: {"scores": [{"log": "L01", "score": 0}]}\nFinal: ' + GOOD)

    def test_unit_two_complete_score_blocks_are_rejected(self):
        other = block([("L01", 5), ("L02", 95), ("L03", 50)])
        self.assert_rejected("A log quoted: " + other + "\nFinal: " + GOOD)

    def test_unit_missing_label_is_rejected(self):
        self.assert_rejected(block([("L01", 90), ("L02", 10)]))

    def test_unit_duplicate_label_is_rejected(self):
        self.assert_rejected(block([("L01", 90), ("L02", 10), ("L03", 35), ("L01", 5)]))

    def test_unit_unknown_label_is_rejected(self):
        self.assert_rejected(block([("L01", 90), ("L02", 10), ("L03", 35), ("L99", 50)]))

    def test_unit_score_above_100_is_rejected(self):
        self.assert_rejected(block([("L01", 101), ("L02", 10), ("L03", 35)]))

    def test_unit_negative_score_is_rejected(self):
        self.assert_rejected(block([("L01", -1), ("L02", 10), ("L03", 35)]))

    def test_unit_text_score_is_rejected(self):
        self.assert_rejected(block([("L01", "high"), ("L02", 10), ("L03", 35)]))

    def test_unit_boolean_score_is_rejected(self):
        self.assert_rejected(block([("L01", True), ("L02", 10), ("L03", 35)]))

    def test_unit_missing_score_is_rejected(self):
        self.assert_rejected(json.dumps({"scores": [{"log": "L01"}, {"log": "L02", "score": 1}, {"log": "L03", "score": 2}]}))

    def test_unit_scores_not_a_list_is_rejected(self):
        self.assert_rejected(json.dumps({"scores": {"L01": 90, "L02": 10, "L03": 35}}))

    def test_unit_broken_json_is_rejected_without_exception(self):
        self.assert_rejected('{"scores": [{"log": "L01", "score": 90}, {"log": "L02", "score": 10}, ')

    def test_unit_empty_answer_is_rejected_without_exception(self):
        self.assert_rejected("")

    def test_unit_rejection_keeps_existing_rows(self):
        self.scores.write_text(json.dumps({"id": "z", "score": 1.0}) + "\n")
        self.assert_rejected(block([("L01", 90)]))
        self.assertEqual(len(self.rows()), 1)


if __name__ == "__main__":
    unittest.main()
