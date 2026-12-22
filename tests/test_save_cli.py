"""Exercise delivery selection and recovery through the public CLI."""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.fixture import create, session_id


class SaveCommandTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.archive = self.home / "交付库"
        create(self.home / "fixture")
        self.first = self.home / "fixture/first"
        self.delta = self.home / "fixture/delta"
        (self.first / "work/课件.txt").write_text("初稿", encoding="utf-8")
        (self.first / "work/绿色 课件.txt").write_text("绿色封面", encoding="utf-8")

    def command(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "agent_history", *args], cwd=ROOT,
            env={"HOME": str(self.home), "PYTHONUTF8": "1"}, stdin=subprocess.DEVNULL,
            capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        if "--json" in args:
            self.assertTrue(result.stdout.strip(), result.stderr)
        return result.stdout

    def save(self, root, *args, code=0):
        return json.loads(self.command("保存", self.archive, "--root", root, *args,
                                       "--json", code=code))

    def test_only_latest_codex_turn_is_saved_and_repeat_shows_delivery_id(self):
        saved = self.save(self.delta)
        self.assertEqual(saved["status"], "saved")
        self.assertEqual((saved["source"], saved["session_id"], saved["turn_id"]),
                         ("codex", session_id(3), "poster-2"))
        self.assertEqual(saved["ref"], "work/海报.txt")
        self.assertTrue(saved["delivery_id"])
        report = self.command("save", self.archive, "--root", self.delta)
        self.assertIn(saved["ref"], report)
        self.assertIn(saved["delivery_id"], report)

    def test_explicit_claude_directory_replaces_defaults_and_uses_answer_link(self):
        options = ["--claude-code", self.first / ".claude/projects"]
        saved = self.save(self.first, *options)
        self.assertEqual(saved["status"], "saved")
        self.assertEqual((saved["source"], saved["session_id"], saved["turn_id"]),
                         ("claude_code", session_id(2), "q1"))
        self.assertEqual(saved["ref"], "work/绿色 课件.txt")
        self.assertTrue(saved["delivery_id"])
        again = self.save(self.first, *options)
        self.assertEqual(again["delivery_id"], saved["delivery_id"])

    def test_file_requires_exact_relative_path(self):
        self.command("保存", self.archive, "--root", self.first, "--file", "海报.txt", code=2)
        self.assertFalse(self.archive.exists())
        saved = self.save(self.first, "--file", "work/海报.txt")
        self.assertEqual((saved["status"], saved["turn_id"]), ("saved", "poster-1"))

    def test_multiple_candidates_in_session_copies_require_explicit_pick(self):
        copies = self.first / "会话副本"
        copies.mkdir()
        (self.first / ".codex/sessions").rename(copies / "codex")
        (self.first / ".claude/projects").rename(copies / "claude")
        candidates = self.save(self.first, code=2)["candidates"]
        self.assertFalse(self.archive.exists())
        self.assertCountEqual(
            [(c["source"], c["session_id"], c["turn_id"], c["ref"]) for c in candidates],
            [("codex", session_id(1), "turn-1", "work/课件.txt"),
             ("codex", session_id(3), "poster-1", "work/海报.txt"),
             ("claude_code", session_id(2), "q1", "work/绿色 课件.txt")])
        self.assertEqual(len({c["pick"] for c in candidates}), 3)
        chosen = candidates[-1]
        saved = self.save(self.first, "--pick", chosen["pick"])
        self.assertEqual(saved["status"], "saved")
        for key in ("source", "session_id", "turn_id", "ref"):
            self.assertEqual(saved[key], chosen[key])

    def test_dry_run_token_expires_if_only_file_bytes_change(self):
        candidate, = self.save(self.delta, "--dry-run")["candidates"]
        self.assertFalse(self.archive.exists())
        self.assertEqual(candidate["turn_id"], "poster-2")
        (self.delta / candidate["ref"]).write_bytes(b"replacement")
        self.command("保存", self.archive, "--root", self.delta,
                     "--pick", candidate["pick"], code=2)
        self.assertFalse(self.archive.exists())
        fresh, = self.save(self.delta, "--dry-run")["candidates"]
        self.assertEqual(self.save(self.delta, "--pick", fresh["pick"])["status"], "saved")

    def test_pick_does_not_fall_back_to_the_only_remaining_turn(self):
        options = ["--file", "work/海报.txt"]
        candidate, = self.save(self.first, *options, "--dry-run")["candidates"]
        self.assertFalse(self.archive.exists())
        self.assertEqual(candidate["turn_id"], "poster-1")
        shutil.copytree(self.delta / ".codex", self.first / ".codex", dirs_exist_ok=True)
        self.command("保存", self.archive, "--root", self.first, *options,
                     "--pick", candidate["pick"], code=2)
        self.assertFalse(self.archive.exists())

    def test_sync_and_restore_each_version_after_overwriting_the_same_path(self):
        log = next(self.first.rglob(f"*{session_id(3)}.jsonl"))
        first = self.save(self.first, "--codex", log)
        shutil.copytree(self.delta, self.first, dirs_exist_ok=True)
        second = self.save(self.first, "--codex", log)
        self.assertNotEqual(first["delivery_id"], second["delivery_id"])
        index = self.home / "索引"
        self.command("同步", index, "--codex", self.first / ".codex/sessions")
        for query, saved, expected in (("制作海报初版", first, "白帆-7351\n"),
                                       ("修改海报", second, "蓝帆-9428\n")):
            output = self.home / f"{query}.txt"
            report = self.command("搜索", index, query, "--archive", self.archive,
                                  "--restore", output)
            self.assertIn(saved["delivery_id"], report)
            self.assertEqual(output.read_bytes(), expected.encode())
        self.assertEqual((self.first / "work/海报.txt").read_bytes(), "蓝帆-9428\n".encode())
