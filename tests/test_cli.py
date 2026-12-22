"""Run the public directory commands in independent processes."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.delivery import save_delivery
from agent_history.sessions import parse_session
from benchmarks.fixture import create, session_id


class CatalogCommandTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.index = self.home / "私有索引"
        create(self.home / "fixture")
        self.inputs = self.home / "fixture/first"

    def command(self, *args, code=0):
        result = subprocess.run([sys.executable, "-B", "-m", "agent_history", *args],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        if code:
            self.assertEqual(result.stdout, "")
            self.assertNotIn("Traceback", result.stderr)
            return result.stderr
        return result.stdout

    def test_chinese_help_and_explicit_inputs(self):
        self.assertEqual(self.command("--version").strip(), "0.1.0-alpha.3")
        help_text = self.command("--help")
        for name in ("同步", "搜索", "重建", "保存"):
            self.assertIn(name, help_text)
        self.assertIn("目录", self.command("同步", "--help"))
        self.assertIn("原话", self.command("搜索", "--help"))
        self.assertIn("错误", self.command("同步", self.index, code=2))

    def test_sync_search_and_rebuild_in_separate_processes(self):
        root = self.inputs / ".codex/sessions"
        summary = self.command("同步", self.index, "--codex", root,
                               "--claude-code", self.inputs / ".claude/projects")
        self.assertIn("5 个会话", summary)
        report = json.loads(self.command("sync", self.index, "--json"))
        self.assertEqual((report["parsed"], report["unchanged"]), (0, 5))
        glass = self.command("搜索", self.index, "玻璃杯")
        for expected in ("Codex", "turn-1", session_id(1), "为什么换成玻璃杯", "未指定交付库"):
            self.assertIn(expected, glass)
        self.assertEqual(glass.count("方便看清水位。"), 1)
        self.assertIn("Claude Code", self.command("搜索", self.index, "绿色"))
        self.assertIn("未找到", self.command("搜索", self.index, "不存在"))
        self.assertIn("重建完成", self.command("重建", self.index))
        hit, = json.loads(self.command("search", self.index, "玻璃杯", "--json"))
        self.assertEqual(hit["source"], "codex")
        self.assertEqual(hit["files"][0]["status"], "unchecked")

    def test_delivery_verification_and_non_destructive_restore(self):
        archive = self.home / "library"
        output = self.home / "找回的海报.txt"
        log = next(self.inputs.rglob(f"*{session_id(3)}.jsonl"))
        session = parse_session("codex", log.read_text(encoding="utf-8"))
        saved = save_delivery(archive, session, turn_id="poster-1", root=self.inputs,
                              ref="work/海报.txt")
        self.command("rebuild", self.index, "--codex", self.home / "fixture/fresh/.codex/sessions")
        self.command("搜索", self.index, "制作海报", "--restore", output, code=2)
        options = ["--archive", archive, "--restore", output]
        self.command("搜索", self.index, "海报.txt", *options, code=2)
        self.assertFalse(output.exists())
        report = self.command("搜索", self.index, "制作海报", *options)
        self.assertIn("已校验", report)
        self.assertIn(saved["delivery_id"], report)
        self.assertIn(str(output), report)
        self.command("搜索", self.index, "制作海报", *options, code=2)
        self.assertEqual(output.read_bytes(), "白帆-7351\n".encode())

    def test_terminal_controls_do_not_execute_or_change_json_values(self):
        log = next(self.inputs.rglob(f"*{session_id(4)}.jsonl"))
        original = log.read_text(encoding="utf-8")
        log.write_text(original.replace("单轨回答", r"单轨回答\u001b[2J"), encoding="utf-8")
        self.command("同步", self.index, "--codex", log.parent)
        answer = self.command("搜索", self.index, "单轨提问")
        self.assertNotIn("\x1b", answer)
        hit, = json.loads(self.command("搜索", self.index, "单轨提问", "--json"))
        self.assertEqual(hit["answer"], "单轨回答\x1b[2J")

    def test_partial_index_reports_mixed_paths_and_warns_even_on_no_matches(self):
        root = self.home / "input"
        root.mkdir()
        branch = root / "分支\x1b.jsonl"
        branch.write_text('{"type":"session_meta","payload":{"id":"original"}}\n'
                          '{"type":"session_meta","payload":{"id":"fork"}}\n')
        report = self.command("同步", self.index, "--codex", root)
        for expected in ("入库 0", "跳过 1", "分支", "多个会话 ID"):
            self.assertIn(expected, report)
        self.assertNotIn("\x1b", report)
        report = json.loads(self.command("sync", self.index, "--json"))
        self.assertEqual(report["skipped_files"][0]["path"], str(branch))
        for options in ([], ["--json"]):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "agent_history", "搜索", self.index, "无匹配", *options],
                cwd=ROOT, check=True, capture_output=True, text=True)
            self.assertIn("跳过 1 份", result.stderr)
            if options:
                self.assertEqual(json.loads(result.stdout), [])
