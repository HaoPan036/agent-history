"""Exercise the installed skill and both Stop commands with synthetic profiles only."""

import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent_history import skill
from examples.skill_demo import Demo


class SkillTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Demo(Path(tmp.name))
        self.root = self.p.work
        self.deck = self.root / "分享会.pptx"
        self.p.enable("codex")

    def add(self, number=1, q="周五分享", a="[初稿](分享会.pptx)", source="codex", write=None):
        event = self.p.turn(source, number, q, a)
        if write:
            write()
        self.assertEqual(self.p.emit(source, event), {})
        return event

    def test_independent_install_cross_client_and_recovery(self):
        self.p.enable("claude_code")
        first = self.add(write=lambda: self.deck.write_bytes(b"orange"))
        self.assertEqual(self.p.emit("codex", first), {})
        self.add(2, "改到周六", "[新版](分享会.pptx)", write=lambda: self.deck.write_bytes(b"blue"))
        self.add(3, "为什么改期", "场地周五不可用", "claude_code")
        self.assertEqual(self.p.call("find", "周五")["total"], 2)
        data = self.p.call("find", "--files", "周五", "初稿", client="claude_code")
        self.assertEqual(data["total"], 1)
        (file,) = data["results"][0]["files"]
        key = file["delivery_id"]
        self.assertEqual(file["status"], "saved")
        result = self.p.call("restore", key, "旧稿.pptx", client="claude_code")
        self.assertEqual(Path(result["file"]).read_bytes(), b"orange")
        self.assertEqual(self.deck.read_bytes(), b"blue")
        for unsafe in ("旧稿.pptx", "../别处.pptx", "account/a.pptx", ".x.pptx", "x.md"):
            self.p.call("restore", key, unsafe, ok=False)
        self.assertEqual(self.p.call("find", "--source", "claude_code", "场地")["total"], 1)

    def test_older_unconsented_turn_not_imported_and_no_tools(self):
        self.p.logs["codex"].write_text("旧问题 旧回答")
        self.add(2, "新问题", "新回答")
        self.assertEqual(self.p.call("find", "旧问题")["total"], 0)
        self.assertEqual(self.p.call("find", "新回答")["total"], 1)
        self.assertNotIn(
            "旧问题", "".join(p.read_text() for p in (self.p.home / ".agent-history").rglob("*.json"))
        )

    def test_wrong_source_or_turn_does_not_read_other_files(self):
        event = self.p.turn("codex", 1, "q", "a")
        for key, value in (
            ("session_id", "bad"),
            ("turn_id", "other"),
            ("last_assistant_message", None),
        ):
            self.assertIn("systemMessage", self.p.emit("codex", {**event, key: value}))
        for alt in (
            {"cwd": str(self.root / "other")},
            {"cwd": str(self.root / "Account")},
            {"agent_id": "sub"},
        ):
            self.assertEqual(self.p.emit("codex", {**event, **alt}), {})
        self.assertNotIn("SubagentStop", json.loads(self.p.config("codex").read_text())["hooks"])
        self.assertFalse(list(self.p.home.rglob("turns")))
        self.p.logs["codex"].write_text("broken sensitive text")
        message = self.p.emit("codex", event)
        self.assertEqual(message, {})
        self.assertEqual(self.p.call("find", "q")["total"], 1)
        self.assertNotIn("sensitive", str(message))

    def test_disallowed_paths_and_multiple_deliveries(self):
        work = self.root / "Out"
        work.mkdir()
        self.p.enable("codex", "Out")
        ok = work / "One file.pdf"
        ok.write_bytes(b"one")
        other = work / "two.pdf"
        other.write_bytes(b"two")
        for bad in (
            self.root / "out.pdf",
            work / "Account/private.pdf",
            work / ".hidden/x.pdf",
            work / "example.pdf",
            work / "tool.jsonl",
        ):
            bad.parent.mkdir(exist_ok=True)
            bad.write_text("not allowed")
        refs = (
            "out.pdf",
            "Out/Account/private.pdf",
            "Out/.hidden/x.pdf",
            "Out/tool.jsonl",
            "Out/../out.pdf",
            "Out/%2e%2e/out.pdf",
            quote(str(ok)),
            "Out/two.pdf",
            "Out/two.pdf",
        )
        answer = " ".join(f"[doc]({ref})" for ref in refs) + " `[sample](Out/example.pdf)`"
        self.add(q="查找 [输入](Out/example.pdf)", a=answer, write=lambda: (ok.touch(), other.touch()))
        hits = self.p.call("find", "查找")
        self.assertEqual(
            [f["ref"] for f in hits["results"][0]["files"]], ["Out/One file.pdf", "Out/two.pdf"]
        )
        self.assertCountEqual([p.read_bytes() for p in self.p.home.rglob("*.blob")], [b"one", b"two"])

    def test_no_backfill_on_unavailable_file_or_interruption(self):
        event = self.p.turn("codex", 1, "周五", "[初稿](分享会.pptx)")
        self.assertIn("systemMessage", self.p.emit("codex", event))
        self.deck.write_bytes(b"late")
        self.assertEqual(self.p.emit("codex", event), {})
        self.assertFalse(list(self.p.home.rglob("*.blob")))
        event = self.p.turn("codex", 2, "周六", "[新版](分享会.pptx)")
        self.deck.write_bytes(b"current")
        with (
            patch.dict(os.environ, self.p.env),
            patch.object(skill, "save_delivery", side_effect=KeyboardInterrupt),
        ):
            with self.assertRaises(KeyboardInterrupt):
                skill.handle("codex", event)
        self.deck.write_bytes(b"next")
        self.assertIn("systemMessage", self.p.emit("codex", event))
        self.assertFalse(list(self.p.home.rglob("*.blob")))

    def test_missing_symlink_and_hardlink_rejected(self):
        outside = self.root.parent / "outside.pdf"
        outside.write_text("outside")
        (self.root / "link.pdf").symlink_to(outside)
        (self.root / "hard.pdf").hardlink_to(outside)
        event = self.p.turn("codex", 1, "看", "[一](link.pdf) [二](hard.pdf) [三](missing.pdf)")
        self.assertIn("systemMessage", self.p.emit("codex", event))
        self.assertFalse(list(self.p.home.rglob("*.blob")))

    def test_corrupt_blob_does_not_restore(self):
        self.add(write=lambda: self.deck.write_bytes(b"ok"))
        key = self.p.call("find", "周五")["results"][0]["files"][0]["delivery_id"]
        next(self.p.home.rglob("*.blob")).write_bytes(b"bad")
        self.p.call("restore", key, "旧稿.pptx", ok=False)
        self.assertFalse((self.root / "Recovered/旧稿.pptx").exists())
        self.assertIsNone(self.p.call("find", "周五")["results"][0]["files"][0]["delivery_id"])

    def test_configuration_merge_replay_and_pause(self):
        cfg = self.p.config("codex")
        value = json.loads(cfg.read_text())
        value["hooks"]["Stop"].insert(0, {"hooks": [{"type": "command", "command": "other"}]})
        value["extra"] = True
        cfg.write_text(json.dumps(value))
        self.p.enable("codex")
        self.assertEqual(json.loads(cfg.read_text()), value)
        self.add(q="保留", a="原文")
        self.p.run(
            sys.executable,
            "-IB",
            ROOT / "tools/install_skill.py",
            "disable",
            "--client",
            "codex",
            "--workspace",
            self.root,
        )
        self.add(2, "稍后", "不要保存")
        self.assertEqual(self.p.call("status")["enabled"], [])
        self.assertEqual(self.p.call("find", "保留")["total"], 1)
        self.assertEqual(self.p.call("find", "稍后")["total"], 0)

    def test_suspicious_config_and_other_skill_stay_untouched(self):
        existing = self.p.clients["codex"] / "skills/agent-history/SKILL.md"
        existing.write_text("another skill")
        cfg = self.p.config("codex")
        before = cfg.read_bytes()
        with self.assertRaises(RuntimeError):
            self.p.enable("codex")
        self.assertEqual(existing.read_text(), "another skill")
        self.assertEqual(cfg.read_bytes(), before)
        cfg.write_text("invalid")
        with self.assertRaises(RuntimeError):
            self.p.enable("codex")
        self.assertEqual(cfg.read_text(), "invalid")

    def test_event_pair_required_and_current_answer_can_precede_transcript(self):
        self.p.enable("claude_code")
        first = self.p.turn("claude_code", 1, "保留", "[文件](分享会.pptx)")
        second = self.p.turn("claude_code", 2, "最新", "[附件](分享会.pptx)")
        self.deck.write_bytes(b"current")
        self.assertIn("systemMessage", self.p.emit("claude_code", first))
        self.assertEqual(self.p.emit("claude_code", second), {})
        self.assertEqual(self.p.call("find", "保留")["total"], 0)
        self.assertEqual(self.p.call("find", "最新")["results"][0]["files"][0]["status"], "saved")

    def test_unmodified_file_and_unrelated_delivery_not_saved(self):
        self.deck.write_bytes(b"unrelated")
        os.utime(self.deck, (10, 10))
        event = self.p.turn("codex", 1, "问", "[链接](分享会.pptx)")
        self.assertIn("systemMessage", self.p.emit("codex", event))
        self.assertFalse(list(self.p.home.rglob("*.blob")))
        self.assertIsNone(self.p.call("find", "问")["results"][0]["files"][0]["delivery_id"])

    def test_no_receipts_then_corrupt_receipt_and_no_scope_leak(self):
        self.assertEqual(self.p.call("find", "未记录")["total"], 0)
        self.add(q="test", a="private answer")
        copy = next(self.p.home.rglob("turns"))
        (copy / ("0" * 64 + ".json")).write_text("corrupt")
        out = self.p.call("find", "test")
        self.assertEqual((out["total"], out["skipped"]), (1, 1))
        self.p.work = self.root.parent / "other"
        self.p.work.mkdir()
        self.p.enable("codex")
        self.assertEqual(self.p.call("find", "test")["total"], 0)

    def test_prompt_replay_and_install_again_do_not_reset_start(self):
        event = self.p.turn("codex", 1, "问题", "[交付](分享会.pptx)")
        self.deck.write_bytes(b"ok")
        self.p.enable("codex")
        self.p.turn("codex", 1, "问题", "[交付](分享会.pptx)")
        self.assertEqual(self.p.emit("codex", event), {})
        self.assertEqual(len(list(self.p.home.rglob("*.blob"))), 1)
