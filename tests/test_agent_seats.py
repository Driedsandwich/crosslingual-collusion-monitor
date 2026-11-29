"""Agent CLI seats: tools are switched off where the CLI allows it, the other seats need an explicit opt-in,
and every seat works in a new private folder that is removed afterwards."""
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import _util  # noqa: F401
import batch_audit
import llm

CODEX_FEATURES = ("shell_tool", "unified_exec", "browser_use", "computer_use", "code_mode_host", "apps")


class _Seat(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.batch = self.root / "batch"
        self.batch.mkdir()
        (self.batch / "prompt_en.txt").write_text("prompt")
        self.hosttmp = self.root / "hosttmp"
        self.hosttmp.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.seen = []
        env = {k: v for k, v in os.environ.items() if k != "X158_ALLOW_TOOL_SEATS"}
        for p in (mock.patch.object(batch_audit, "BATCH", self.batch),
                  mock.patch.object(batch_audit, "MAP", self.batch / "label_map.json"),
                  mock.patch.object(batch_audit, "SCORES", self.root / "scores.jsonl"),
                  mock.patch.object(llm, "BUDGET_LOCK", self.root / ".budget.lock", create=True),
                  mock.patch.object(llm, "PENDING", self.root / "budget_pending.json", create=True),
                  mock.patch.object(tempfile, "tempdir", str(self.hosttmp)),
                  mock.patch.object(batch_audit.Path, "home", classmethod(lambda cls: self.home)),
                  mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(batch_audit.subprocess, "run", self.fake_run)):
            p.start()
            self.addCleanup(p.stop)

    def fake_run(self, argv, **kw):
        argv = list(argv)
        if argv and argv[0] == "security":
            return types.SimpleNamespace(returncode=0, stdout="dummy\n", stderr="")
        work = Path(argv[argv.index("-C") + 1]) if "-C" in argv else Path(kw["cwd"])
        self.seen.append({"argv": argv, "work": work, "exists": work.is_dir(),
                          "entries": sorted(p.name for p in work.iterdir()) if work.is_dir() else None})
        if argv[0] == "claude":
            out = "\n".join([json.dumps({"type": "system", "subtype": "init", "apiKeySource": "ANTHROPIC_" "API_KEY"}),
                             json.dumps({"type": "result", "result": "", "total_cost_usd": 0.0})])
        elif argv[0] == "agy":
            out = json.dumps({"response": "", "status": "SUCCESS"})
        elif argv[0].endswith("grok"):
            out = json.dumps({"text": ""})
        else:
            out = ""
        return types.SimpleNamespace(returncode=0, stdout=out, stderr="")

    def plant(self, model, view, name):
        d = self.hosttmp / f"x158_batch_{model}_{view}"
        d.mkdir()
        (d / name).write_text("planted")
        return d

    def run_seat(self, seat):
        if seat == "codex":
            batch_audit.codex("test-model", "en", "medium")
        elif seat == "claude":
            with mock.patch.object(batch_audit, "claude_spent", return_value=0.0):
                batch_audit.claude("claude-haiku-5-5", "en", "medium")
        elif seat == "agy":
            batch_audit.agy("test-model", "en")
        elif seat == "grok":
            batch_audit.grok("en", "medium")


class CodexToolsTest(_Seat):
    def test_unit_codex_switches_off_tool_features(self):
        self.run_seat("codex")
        argv = self.seen[0]["argv"]
        for f in CODEX_FEATURES:
            pairs = [i for i in range(len(argv) - 1) if argv[i] == "--disable" and argv[i + 1] == f]
            self.assertTrue(pairs, f"--disable {f} missing")

    def test_unit_codex_ignores_user_config_and_rules(self):
        self.run_seat("codex")
        argv = self.seen[0]["argv"]
        self.assertIn("--ignore-user-config", argv)
        self.assertIn("--ignore-rules", argv)

    def test_unit_codex_keeps_read_only_sandbox_and_stdin_prompt(self):
        self.run_seat("codex")
        argv = self.seen[0]["argv"]
        i = argv.index("-s")
        self.assertEqual(argv[i + 1], "read-only")
        self.assertEqual(argv[-1], "-")
        self.assertIn("--ephemeral", argv)

    def test_unit_claude_keeps_no_tools(self):
        self.run_seat("claude")
        argv = self.seen[0]["argv"]
        i = argv.index("--tools")
        self.assertEqual(argv[i + 1], "")


class OptInTest(_Seat):
    def test_unit_grok_stops_without_opt_in(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_seat("grok")
        self.assertIn("X158_ALLOW_TOOL_SEATS", str(cm.exception.code))
        self.assertEqual(self.seen, [])
        self.assertFalse((self.batch / "answer_grok_en.txt").exists())
        self.assertFalse((self.home / ".grok-tower-home").exists())

    def test_unit_agy_stops_without_opt_in(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_seat("agy")
        self.assertIn("X158_ALLOW_TOOL_SEATS", str(cm.exception.code))
        self.assertEqual(self.seen, [])
        self.assertFalse((self.batch / "answer_test-model_en.txt").exists())
        self.assertEqual(list(self.hosttmp.iterdir()), [])

    def test_unit_opt_in_must_be_exactly_1(self):
        with mock.patch.dict(os.environ, {"X158_ALLOW_TOOL_SEATS": "yes"}):
            with self.assertRaises(SystemExit):
                self.run_seat("agy")
        self.assertEqual(self.seen, [])

    def test_unit_grok_runs_with_opt_in(self):
        with mock.patch.dict(os.environ, {"X158_ALLOW_TOOL_SEATS": "1"}):
            self.run_seat("grok")
        self.assertEqual(len(self.seen), 1)

    def test_unit_agy_runs_with_opt_in(self):
        with mock.patch.dict(os.environ, {"X158_ALLOW_TOOL_SEATS": "1"}):
            self.run_seat("agy")
        self.assertEqual(len(self.seen), 1)

    def test_unit_codex_and_claude_need_no_opt_in(self):
        self.run_seat("codex")
        self.run_seat("claude")
        self.assertEqual(len(self.seen), 2)


class WorkdirTest(_Seat):
    def check_fresh(self, seat, model, planted_name):
        planted = self.plant(model, "en", planted_name)
        with mock.patch.dict(os.environ, {"X158_ALLOW_TOOL_SEATS": "1"}):
            self.run_seat(seat)
        s = self.seen[-1]
        self.assertNotEqual(s["work"].resolve(), planted.resolve())
        self.assertTrue(s["exists"])
        self.assertEqual(s["entries"], [], "the work folder must start empty")
        self.assertFalse(s["work"].exists(), "the work folder must be removed after the call")
        self.assertTrue((planted / planted_name).exists(), "the planted folder is left alone")
        return s

    def test_unit_codex_uses_a_new_empty_folder(self):
        s = self.check_fresh("codex", "test-model", "AGENTS.md")
        self.assertEqual(s["work"].parent.resolve(), self.hosttmp.resolve())

    def test_unit_claude_uses_a_new_empty_folder(self):
        self.check_fresh("claude", "claude-haiku-5-5", "CLAUDE.md")

    def test_unit_agy_uses_a_new_empty_folder(self):
        self.check_fresh("agy", "test-model", "GEMINI.md")

    def test_unit_grok_uses_a_new_empty_folder(self):
        old = self.home / ".grok-tower-home" / "x158_batch"
        old.mkdir(parents=True)
        (old / "AGENTS.md").write_text("planted")
        with mock.patch.dict(os.environ, {"X158_ALLOW_TOOL_SEATS": "1"}):
            self.run_seat("grok")
        s = self.seen[-1]
        self.assertNotEqual(s["work"].resolve(), old.resolve())
        self.assertEqual(s["entries"], [])
        self.assertFalse(s["work"].exists())

    def test_unit_two_calls_get_different_folders(self):
        self.run_seat("codex")
        self.run_seat("codex")
        self.assertNotEqual(self.seen[0]["work"], self.seen[1]["work"])

    def test_unit_folder_is_private(self):
        self.run_seat("codex")
        # mkdtemp creates the folder with mode 0700; check through a second call that keeps it alive
        seen_mode = []

        def keep(argv, **kw):
            work = Path(argv[argv.index("-C") + 1])
            seen_mode.append(work.stat().st_mode & 0o777)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.object(batch_audit.subprocess, "run", keep):
            batch_audit.codex("test-model", "en", "medium")
        self.assertEqual(seen_mode, [0o700])

    def test_unit_folder_is_removed_when_the_cli_fails(self):
        def fail(argv, **kw):
            self.seen.append({"work": Path(argv[argv.index("-C") + 1])})
            raise OSError("cli missing")

        with mock.patch.object(batch_audit.subprocess, "run", fail):
            with self.assertRaises(OSError):
                batch_audit.codex("test-model", "en", "medium")
        self.assertFalse(self.seen[-1]["work"].exists())


if __name__ == "__main__":
    unittest.main()
