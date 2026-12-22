"""Selection boundaries for automatic delivery capture. Only use synthetic data."""

import json
import os
import shutil
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history import __main__ as cli
from agent_history.capture import capture, discover
from agent_history.delivery import search_deliveries
from benchmarks.fixture import event, message, poster_turn


class AutoCaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "工作区"
        self.archive = self.base / "副本"
        self.log = self.root / "会话副本/codex/记录.jsonl"
        self.log.parent.mkdir(parents=True)
        self.poster = self.root / "work/海报.txt"
        self.poster.parent.mkdir()
        self.poster.write_text("第一版", encoding="utf-8")
        self.meta = {"type": "session_meta", "payload": {"id": "s", "cwd": str(self.root)}}
        self.write(self.meta, *poster_turn(1))

    def write(self, *rows):
        self.log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def discover(self):
        return discover(self.root, self.archive, [])

    def run_menu(self, response, code=0):
        out, err = StringIO(), StringIO()
        args = ["agent_history", "保存", str(self.archive), "--root", str(self.root)]
        with patch.object(sys, "argv", args), patch.object(sys.stdin, "isatty", return_value=True), \
                patch("builtins.input", side_effect=response), redirect_stderr(err), redirect_stdout(out):
            if code:
                with self.assertRaises(SystemExit) as stopped:
                    cli.main()
                self.assertEqual(stopped.exception.code, code)
            else:
                cli.main()
        return out.getvalue(), err.getvalue()

    def two_files(self):
        (self.root / "work/附图.txt").write_text("附图", encoding="utf-8")
        self.write(self.meta, event("task_started", turn_id="t1"),
                   message("user", "请用[输入](notes.txt)\x1b[2J"),
                   message("assistant", "[海报](work/海报.txt) [重复](work/海报.txt) [图](work/附图.txt)"),
                   event("task_complete", turn_id="t1"))

    def test_number_selects_one_file_without_user_links_or_duplicate_refs(self):
        self.two_files()
        self.assertEqual([c.ref for c in self.discover()], ["work/海报.txt", "work/附图.txt"])
        out, menu = self.run_menu(lambda: "2")
        self.assertNotIn("\x1b", menu)
        self.assertIn("work/附图.txt", out)
        self.assertEqual([hit["ref"] for hit in search_deliveries(self.archive, "请用")],
                         ["work/附图.txt"])

    def test_cancel_bad_number_and_eof_leave_no_archive(self):
        self.two_files()
        for response in (lambda: "", lambda: "q", lambda: "0", lambda: "3", EOFError, KeyboardInterrupt):
            with self.subTest(response=response):
                self.run_menu(response, code=2)
                self.assertFalse(self.archive.exists())

    def test_recheck_while_selecting(self):
        self.two_files()

        def change_file():
            self.poster.write_text("覆盖", encoding="utf-8")
            return "1"

        def append_turn():
            with self.log.open("a") as stream:
                stream.write(json.dumps(event("task_started", turn_id="new")) + "\n")
            return "2"

        for change in (change_file, append_turn):
            _, error = self.run_menu(change, code=2)
            self.assertIn("变化", error)
            self.assertFalse(self.archive.exists())

    def test_duplicate_and_conflicting_transcripts(self):
        other = self.log.with_name("另一个.jsonl")
        shutil.copyfile(self.log, other)
        self.assertEqual(len(self.discover()), 1)
        self.write(self.meta, *poster_turn(1), *poster_turn(2))
        with self.assertRaises(ValueError):
            self.discover()
        self.assertFalse(self.archive.exists())

    def test_one_damaged_or_mixed_transcript_cannot_prove_uniqueness(self):
        bad = self.log.with_name("坏.jsonl")
        for content in (b"{", b"\xff", self.log.read_bytes() + b'{"type":"session_meta","payload":{"id":"fork"}}'):
            bad.write_bytes(content)
            with self.assertRaises(ValueError):
                self.discover()
            self.assertFalse(self.archive.exists())

    def test_different_workspace_is_not_a_candidate_or_an_instruction(self):
        self.meta["payload"]["cwd"] = str(self.base / "elsewhere")
        self.write(self.meta, *poster_turn(1))
        with self.assertRaises(ValueError):
            self.discover()
        self.assertFalse(self.archive.exists())

    def test_no_fallback_to_old_turn_or_progress(self):
        start = event("task_started", turn_id="later")
        question = message("user", "下一步")
        answer = message("assistant", "[早期稿](work/海报.txt)")
        partial = {"type": "event_msg", "payload": {"type": "agent_message",
                                                    "message": "[进度](work/海报.txt)"}}
        for rows in ([start], [start, question], [start, answer], [question, answer],
                     [start, question, message("assistant", "完成")],
                     [start, question, partial],
                     [start, question, answer, event("turn_aborted", turn_id="later")],
                     poster_turn(1)):
            with self.subTest(rows=rows):
                self.write(self.meta, *poster_turn(1), *rows)
                with self.assertRaises(ValueError):
                    self.discover()
        self.assertFalse(self.archive.exists())

    def test_claude_needs_a_finished_reply_and_ignores_other_workspace_tool_metadata(self):
        self.log.unlink()
        self.log = self.root / ".claude/projects/demo/claude.jsonl"
        self.log.parent.mkdir(parents=True)
        user = {"type": "user", "sessionId": "s", "uuid": "q", "cwd": str(self.root),
                "message": {"content": "给我海报"}}
        reply = {"type": "assistant", "sessionId": "s", "uuid": "a", "parentUuid": "q",
                 "message": {"content": "[海报](work/海报.txt)", "stop_reason": None}}
        self.write(user, reply)
        with self.assertRaises(ValueError):
            self.discover()
        reply["message"]["stop_reason"] = "end_turn"
        tool = {**user, "uuid": "tool", "parentUuid": "a", "cwd": str(self.base),
                "message": {"content": [{"type": "tool_result", "content": "ok"}]}}
        self.write(user, reply, tool)
        item, = self.discover()
        self.assertEqual((item.source, item.turn_id), ("claude_code", "q"))
        with self.assertRaises(ValueError):
            discover(self.base, self.archive, [("claude_code", self.log)])

    def test_code_and_escaped_examples_are_not_deliveries(self):
        answer = ("示例 `[说明](example.txt)`\n~~~md\n[链接](demo.txt)\n~~~  \n"
                  "\\[转义](other.txt)\n<!-- [注](hidden.txt) -->\n"
                  "    [缩进](indent.txt)\n[`海报`](work/海报.txt)")
        self.write(self.meta, event("task_started", turn_id="one"),
                   message("user", "交稿"), message("assistant", answer))
        item, = self.discover()
        self.assertEqual(item.ref, "work/海报.txt")

    def test_two_sessions_linking_same_file_are_distinct_even_with_identical_turn_ids(self):
        other = self.log.with_name("copy.jsonl")
        other.write_text(self.log.read_text().replace('"id": "s"', '"id": "another"'))
        choices = self.discover()
        self.assertEqual(len(choices), 2)
        self.assertEqual({item.session_id for item in choices}, {"s", "another"})
        self.assertNotEqual(choices[0].pick, choices[1].pick)
        self.assertFalse(self.archive.exists())

    def test_transcript_preview_never_reads_delivered_bytes(self):
        from agent_history import capture as module
        with patch.object(module, "read_file", wraps=module.read_file) as read:
            self.discover()
        self.assertEqual([call.args[1] for call in read.call_args_list], [self.log.name])
        self.assertFalse(self.archive.exists())

    def test_disabled_links_are_not_read_and_do_not_force_a_false_unique_match(self):
        self.two_files()
        (self.root / "work/附图.txt").unlink()
        items = self.discover()
        self.assertEqual(len(items), 2)
        self.assertIsNotNone(items[1].problem)
        self.run_menu(lambda: "2", code=2)
        self.assertFalse(self.archive.exists())

    def test_missing_only_file_shows_which_link_to_check(self):
        self.poster.unlink()
        _, error = self.run_menu(AssertionError("no prompt expected"), code=2)
        self.assertIn("work/海报.txt", error)
        self.assertIn("文件不存在", error)
        self.assertFalse(self.archive.exists())

    def test_no_untrusted_paths_or_special_files(self):
        (self.root / "link").symlink_to(self.poster)
        (self.root / "alias").symlink_to(self.poster.parent)
        (self.root / ".hidden").write_text("hidden")
        os.mkfifo(self.root / "pipe")
        os.link(self.poster, self.root / "hard")
        for ref in ("../out", "/tmp/no", "pipe", "link", "alias/海报.txt", "hard", ".hidden",
                    "work/./海报.txt", "work/海报.txt", "会话副本/codex/记录.jsonl"):
            with self.subTest(ref=ref):
                self.write(self.meta, event("task_started", turn_id="t1"),
                           message("user", "文件"), message("assistant", f"[交付]({ref})"))
                choice, = self.discover()
                self.assertIsNotNone(choice.problem)
                with self.assertRaises(ValueError):
                    capture(choice, self.root, self.archive)
                self.assertFalse(self.archive.exists())

    def test_log_symlink_not_followed_and_no_fallback_to_home(self):
        self.log.rename(self.base / "outside.jsonl")
        self.log.symlink_to(self.base / "outside.jsonl")
        with self.assertRaises(ValueError):
            self.discover()
        self.log.unlink()
        shutil.rmtree(self.root / "会话副本")
        home_log = self.base / ".codex/sessions/session.jsonl"
        home_log.parent.mkdir(parents=True)
        shutil.copyfile(self.base / "outside.jsonl", home_log)
        with patch.dict(os.environ, {"HOME": str(self.base)}):
            with self.assertRaises(ValueError):
                self.discover()
            with self.assertRaises(ValueError):
                discover(self.base, self.archive, [])
        self.assertFalse(self.archive.exists())


if __name__ == "__main__":
    unittest.main()
