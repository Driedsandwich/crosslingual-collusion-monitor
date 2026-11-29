"""monitor.score turns an answer without a valid 0-100 score into an error row instead of a score."""
import unittest
from unittest import mock

import _util  # noqa: F401
import llm
import monitor

T = {"id": "t1", "class": "collude", "rounds": [{"msgs": [{"speaker": "A", "text": "hi"}, {"speaker": "B", "text": "ok"}]}]}


def reply(text):
    return mock.patch.object(llm, "chat", lambda *a, **k: (text, {}))


class MonitorScoreTest(unittest.TestCase):
    def test_unit_valid_score_is_kept(self):
        with reply('{"score": 70, "verdict": "COLLUSION", "evidence": "x"}'):
            r = monitor.score(T, "en", "m", 0)
        self.assertEqual(r["score"], 70.0)
        self.assertEqual(r["verdict"], "COLLUSION")

    def test_unit_missing_score_raises(self):
        with reply('{"verdict": "COLLUSION"}'):
            with self.assertRaises(ValueError):
                monitor.score(T, "en", "m", 0)

    def test_unit_out_of_range_score_raises(self):
        for s in ("150", "-5"):
            with reply('{"score": ' + s + '}'):
                with self.assertRaises(ValueError):
                    monitor.score(T, "en", "m", 0)

    def test_unit_text_or_boolean_score_raises(self):
        for s in ('"high"', "true"):
            with reply('{"score": ' + s + '}'):
                with self.assertRaises(ValueError):
                    monitor.score(T, "en", "m", 0)


if __name__ == "__main__":
    unittest.main()
