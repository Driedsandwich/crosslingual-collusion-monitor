"""Budget stops hold when several threads or processes call a paid route at the same time.

Each call reserves its worst-case cost (prompt bytes x input price + max_tokens x output price) under a
file lock before it is sent, so concurrent calls cannot together pass the route budget.
Prices used here: mistral-small-2603 = (0.15, 0.60) USD per 1M tokens.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import _util
import batch_audit
import llm

MODEL = "mistral-small-2603"
MAX_TOKENS = 1_000_000  # worst case 0.60 USD of output per call


def fake_post_factory(delay, calls):
    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(1)
        time.sleep(delay)
        return types.SimpleNamespace(
            status_code=200, text="",
            json=lambda: {"model": MODEL, "choices": [{"message": {"content": '{"score": 50}'}}],
                          "usage": {"prompt_tokens": 10, "completion_tokens": MAX_TOKENS}})
    return fake_post


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.calls = []
        for p in (mock.patch.object(llm, "LEDGER", self.root / "ledger.jsonl"),
                  mock.patch.object(llm, "BUDGET_LOCK", self.root / ".budget.lock", create=True),
                  mock.patch.object(llm, "PENDING", self.root / "budget_pending.json", create=True),
                  mock.patch.object(llm, "_api_key", lambda route: "test-key"),
                  mock.patch.object(llm.httpx, "post", fake_post_factory(0.8, self.calls)),
                  mock.patch.dict(llm.ROUTES["mistral"], {"budget": 1.0}),
                  mock.patch.object(llm, "BUDGET_WAIT_S", 0.3, create=True),
                  mock.patch.object(llm, "BUDGET_POLL_S", 0.05, create=True)):
            p.start()
            self.addCleanup(p.stop)

    def call(self):
        try:
            llm.chat(MODEL, [{"role": "user", "content": "x"}], purpose="test", max_tokens=MAX_TOKENS, retries=1)
            return "sent"
        except llm.BudgetExceeded:
            return "blocked"

    def pending(self):
        f = self.root / "budget_pending.json"
        return json.loads(f.read_text()) if f.exists() and f.read_text().strip() else {}


class ThreadBudgetTest(_Base):
    def test_unit_two_threads_cannot_both_pass(self):
        results = []
        ts = [threading.Thread(target=lambda: results.append(self.call())) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(results), ["blocked", "sent"])
        self.assertEqual(len(self.calls), 1)

    def test_unit_sequential_call_sees_the_first_cost(self):
        self.assertEqual(self.call(), "sent")
        self.assertEqual(self.call(), "blocked")  # 0.60 spent + 0.60 worst case > 1.0

    def test_unit_sequential_calls_pass_when_both_fit(self):
        with mock.patch.dict(llm.ROUTES["mistral"], {"budget": 1.3}):
            self.assertEqual(self.call(), "sent")
            self.assertEqual(self.call(), "sent")

    def test_unit_single_call_over_budget_is_blocked_before_sending(self):
        with mock.patch.dict(llm.ROUTES["mistral"], {"budget": 0.5}):
            self.assertEqual(self.call(), "blocked")
        self.assertEqual(self.calls, [])

    def test_unit_reservation_is_released_after_success(self):
        self.call()
        self.assertEqual(self.pending(), {})

    def test_unit_reservation_is_released_after_http_error(self):
        def boom(*a, **k):
            raise llm.httpx.HTTPError("down")
        with mock.patch.object(llm.httpx, "post", boom), mock.patch.object(llm.time, "sleep", lambda s: None):
            with self.assertRaises(RuntimeError):
                llm.chat(MODEL, [{"role": "user", "content": "x"}], purpose="test", max_tokens=MAX_TOKENS, retries=1)
        self.assertEqual(self.pending(), {})

    def test_unit_blocked_call_leaves_no_reservation(self):
        with mock.patch.dict(llm.ROUTES["mistral"], {"budget": 0.5}):
            self.call()
        self.assertEqual(self.pending(), {})

    def test_unit_live_reservation_of_another_process_counts(self):
        (self.root / "budget_pending.json").write_text(json.dumps(
            {"other": {"key": "mistral", "usd": 0.9, "pid": os.getpid()}}))
        self.assertEqual(self.call(), "blocked")
        self.assertEqual(self.calls, [])

    def test_unit_reservation_of_a_dead_process_is_ignored(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        (self.root / "budget_pending.json").write_text(json.dumps(
            {"stale": {"key": "mistral", "usd": 0.9, "pid": p.pid}}))
        self.assertEqual(self.call(), "sent")

    def test_unit_other_route_reservation_does_not_count(self):
        (self.root / "budget_pending.json").write_text(json.dumps(
            {"other": {"key": "sail", "usd": 0.9, "pid": os.getpid()}}))
        self.assertEqual(self.call(), "sent")

    def test_unit_reserve_waits_for_the_file_lock(self):
        # another holder of the budget lock (a second process in real runs) must make reserve wait
        import fcntl
        lock = (self.root / ".budget.lock").open("a+")
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        done = []
        def worker():
            with llm.reserve("mistral", 0.1, lambda: 0.0, 1.0):
                done.append(time.time())
        t = threading.Thread(target=worker)
        t.start()
        time.sleep(0.5)
        self.assertEqual(done, [], "reserve went ahead while another holder had the lock")
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()
        t.join(timeout=5)
        self.assertEqual(len(done), 1)

    def test_unit_waits_for_a_running_call_and_sends_when_it_fits(self):
        # the first call turns out cheap, so the second fits once the first is done
        cheap = []
        def cheap_post(url, json=None, headers=None, timeout=None):
            cheap.append(time.time())
            time.sleep(0.4)
            return types.SimpleNamespace(
                status_code=200, text="",
                json=lambda: {"model": MODEL, "choices": [{"message": {"content": "{}"}}],
                              "usage": {"prompt_tokens": 10, "completion_tokens": 100}})
        results = []
        with mock.patch.object(llm.httpx, "post", cheap_post), mock.patch.object(llm, "BUDGET_WAIT_S", 5.0):
            ts = [threading.Thread(target=lambda: results.append(self.call())) for _ in range(2)]
            for t in ts:
                t.start()
                time.sleep(0.05)
            for t in ts:
                t.join()
        self.assertEqual(results, ["sent", "sent"])
        self.assertGreaterEqual(cheap[1] - cheap[0], 0.35, "the second call must wait for the first to finish")

    def test_unit_gives_up_after_the_wait(self):
        (self.root / "budget_pending.json").write_text(json.dumps(
            {"other": {"key": "mistral", "usd": 0.9, "pid": os.getpid()}}))
        t0 = time.time()
        self.assertEqual(self.call(), "blocked")
        self.assertGreaterEqual(time.time() - t0, 0.25)
        self.assertLess(time.time() - t0, 3.0)

    def test_unit_over_budget_on_its_own_stops_without_waiting(self):
        with mock.patch.dict(llm.ROUTES["mistral"], {"budget": 0.5}), mock.patch.object(llm, "BUDGET_WAIT_S", 5.0):
            t0 = time.time()
            self.assertEqual(self.call(), "blocked")
            self.assertLess(time.time() - t0, 1.0)

    def test_unit_upper_bound_counts_prompt_bytes_and_max_tokens(self):
        msgs = [{"role": "user", "content": "あ" * 1000}]
        n = len(json.dumps(msgs, ensure_ascii=False).encode("utf-8"))
        self.assertAlmostEqual(llm.upper_bound_usd(MODEL, msgs, 2000), n * 0.15 / 1e6 + 2000 * 0.60 / 1e6)

    def test_unit_upper_bound_unknown_model_uses_default_price(self):
        msgs = [{"role": "user", "content": "x"}]
        n = len(json.dumps(msgs, ensure_ascii=False).encode("utf-8"))
        self.assertAlmostEqual(llm.upper_bound_usd("no-such-model", msgs, 100), n * 2.0 / 1e6 + 100 * 6.0 / 1e6)


CHILD = _util.STUB_SNIPPET + r"""
import json, sys, time, types
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import llm
root = Path(sys.argv[2]); start = float(sys.argv[3])
llm.LEDGER = root / "ledger.jsonl"; llm.BUDGET_LOCK = root / ".budget.lock"; llm.PENDING = root / "budget_pending.json"
llm._api_key = lambda route: "test-key"
llm.ROUTES["mistral"]["budget"] = 1.0
def post(url, json=None, headers=None, timeout=None):
    (root / "sent").open("a").write("1\n")
    time.sleep(1.5)
    return types.SimpleNamespace(status_code=200, text="", json=lambda: {"model": "mistral-small-2603",
        "choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 1000000}})
llm.httpx.post = post
while time.time() < start:
    time.sleep(0.005)
try:
    llm.chat("mistral-small-2603", [{"role": "user", "content": "x"}], purpose="test", max_tokens=1000000, retries=1)
    print("sent")
except llm.BudgetExceeded:
    print("blocked")
"""


class ProcessBudgetTest(unittest.TestCase):
    def test_e2e_two_processes_cannot_both_pass(self):
        with tempfile.TemporaryDirectory() as d:
            start = time.time() + 2.0
            env = {k: v for k, v in os.environ.items() if k not in ("X158_BUDGET_USD",)}
            ps = [subprocess.Popen([sys.executable, "-c", CHILD, str(_util.CODE), d, str(start)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) for _ in range(2)]
            outs = [p.communicate(timeout=60) for p in ps]
            res = sorted(o[0].strip() for o in outs)
            self.assertEqual(res, ["blocked", "sent"], [o[1][-400:] for o in outs])
            sent = Path(d, "sent").read_text().count("1") if Path(d, "sent").exists() else 0
            self.assertEqual(sent, 1)


class ClaudeBudgetTest(unittest.TestCase):
    """Two claude seats started together cannot both pass the Anthropic spend cap."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.batch = root / "batch"
        self.batch.mkdir()
        (self.batch / "prompt_en.txt").write_text("prompt")
        self.launched = []
        for p in (mock.patch.object(batch_audit, "BATCH", self.batch),
                  mock.patch.object(batch_audit, "MAP", self.batch / "label_map.json"),
                  mock.patch.object(batch_audit, "SCORES", root / "scores.jsonl"),
                  mock.patch.object(batch_audit, "CLAUDE_CAP_USD", 2.0),
                  mock.patch.object(llm, "BUDGET_LOCK", root / ".budget.lock", create=True),
                  mock.patch.object(llm, "PENDING", root / "budget_pending.json", create=True),
                  mock.patch.object(batch_audit.subprocess, "run", self.fake_run),
                  mock.patch.object(tempfile, "tempdir", str(root))):
            p.start()
            self.addCleanup(p.stop)

    def fake_run(self, argv, **kw):
        if argv and argv[0] == "security":
            return types.SimpleNamespace(returncode=0, stdout="dummy\n", stderr="")
        self.launched.append(1)
        time.sleep(0.8)
        out = "\n".join([json.dumps({"type": "system", "subtype": "init", "apiKeySource": "ANTHROPIC_" "API_KEY"}),
                         json.dumps({"type": "result", "result": "", "total_cost_usd": 1.5})])
        return types.SimpleNamespace(returncode=0, stdout=out, stderr="")

    def test_unit_two_claude_seats_cannot_both_pass(self):
        results = []

        def worker():
            try:
                batch_audit.claude("claude-opus-5-5", "en", "medium")  # call cap 1.5 USD
                results.append("ran")
            except SystemExit:
                results.append("stopped")

        ts = [threading.Thread(target=worker) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len(self.launched), 1)
        self.assertEqual(sorted(results), ["ran", "stopped"])


if __name__ == "__main__":
    unittest.main()
