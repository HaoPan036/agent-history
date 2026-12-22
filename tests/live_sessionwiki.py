"""Opt-in smoke tests with the official binary and synthetic sessions only."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.catalog import search, sync
from agent_history.search import session_index
from benchmarks.fixture import create, session_id


class LiveSearchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.binary = Path(os.environ["AGENT_HISTORY_SESSIONWIKI"])
        create(self.home / "fixture")
        self.workspace = self.home / "fixture/fresh"
        self.inputs = [
            ("claude_code" if ".claude" in path.parts else "codex", path)
            for path in sorted(self.workspace.rglob("*.jsonl"))
        ]

    def test_matches_only_original_question_and_final_answer(self):
        before = {p: p.read_bytes() for _, p in self.inputs}
        library = self.home / "no-files-saved"
        with session_index(self.binary, self.inputs) as index:
            self.assertEqual(len(index.short_ids), 5)
            for text in ("为什么换成玻璃杯？", "水位"):
                answer, = index.search(text, library)
                self.assertEqual(answer["source"], "codex")
                self.assertEqual(answer["session_id"], session_id(1))
                self.assertEqual(answer["answer"], "方便看清水位。\n[第一版](work/课件.txt)")
            claude, = index.search("封面改成绿色。", library)
            self.assertEqual(claude["source"], "claude_code")
            self.assertEqual(claude["turn_id"], "q1")
            self.assertEqual(claude["answer"], "封面已改成绿色。\n[第二版](<work/绿色 课件.txt>)")
            for string in ("正在检查", "说明.txt", "白帆-7351", "不存在哦", "--help"):
                self.assertEqual(index.search(string, library), [])
            event, = index.search("单轨提问", library)
            self.assertEqual(event["answer"], "单轨回答")
            orphan, = index.search("孤立答复", library)
            self.assertIsNone(orphan["question"])
            self.assertIn("missing_question", orphan["issues"])
        self.assertEqual(before, {p: p.read_bytes() for _, p in self.inputs})
        self.assertFalse(library.exists())

    def test_cli_requires_unique_turn_and_file_and_preserves_existing_output(self):
        folder = self.home / "demo"
        subprocess.run(
            [sys.executable, "-IB", ROOT / "examples/search_demo.py", self.binary, folder],
            check=True, capture_output=True,
        )
        command = [
            sys.executable, "-B", "-m", "agent_history.search", "--sessionwiki", self.binary,
            "--codex", folder / "records/poster.jsonl", "--claude-code", folder / "records/claude.jsonl",
            "--archive", folder / "library",
        ]
        target = self.home / "restored.txt"

        def run(*args):
            return subprocess.run(command + list(args), capture_output=True, cwd=ROOT, text=True)

        report = run("海报.txt")
        self.assertEqual(report.returncode, 0, report.stderr)
        first, second = json.loads(report.stdout)
        self.assertEqual([first["turn_id"], second["turn_id"]], ["poster-1", "poster-2"])
        self.assertNotEqual(first["files"][0]["delivery_id"], second["files"][0]["delivery_id"])
        for quote in ("海报.txt", "没有这句话", "  "):
            stop = run(quote, "--restore", target)
            self.assertEqual(stop.returncode, 2)
            self.assertNotIn("Traceback", stop.stderr)
            self.assertFalse(target.exists())
        success = run("制作海报初版。", "--restore", target)
        self.assertEqual(success.returncode, 0, success.stderr)
        hit, = json.loads(success.stdout)
        self.assertEqual(hit["question"], "制作海报初版。")
        self.assertEqual(hit["files"][0]["status"], "saved")
        self.assertEqual(target.read_bytes(), "白帆-7351\n".encode())
        blocked = run("修改海报，覆盖原文件。", "--restore", target)
        self.assertEqual(blocked.returncode, 2)
        self.assertEqual(target.read_bytes(), "白帆-7351\n".encode())
        other = self.home / "other.txt"
        self.assertEqual(run("封面改成绿色", "--restore", other).returncode, 0)
        self.assertEqual(other.read_bytes(), (folder / "课件-绿色.txt").read_bytes())
        (folder / "library" / first["files"][0]["saved_path"]).write_bytes(b"changed")
        invalid = run("制作海报初版。", "--restore", self.home / "invalid.txt")
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("checksum_mismatch", invalid.stderr)
        self.assertFalse((self.home / "invalid.txt").exists())

    def test_more_than_default_result_limit_and_identical_ids_across_tools(self):
        first = next(path for _, path in self.inputs if session_id(1) in path.name)
        raw = first.read_text(encoding="utf-8")
        records = []
        for number in range(1, 23):
            path = self.home / f"{number}.log"
            path.write_text(raw.replace(session_id(1), session_id(number)), encoding="utf-8")
            records.append(("codex", path))
        records.append(next(pair for pair in self.inputs if pair[0] == "claude_code"))
        library = self.home / "absent"
        with session_index(self.binary, records) as index:
            self.assertEqual(len(index.short_ids), 23)
            hits = index.search("玻璃杯", library)
            self.assertEqual(len(hits), 22)
            self.assertEqual({hit["source"] for hit in hits}, {"codex"})
            claude, = index.search("绿色", library)
            self.assertEqual((claude["source"], claude["session_id"]), ("claude_code", session_id(2)))

    def test_quote_crossing_claude_blocks_still_finds_both_matching_sessions(self):
        codex = next(path for _, path in self.inputs if session_id(1) in path.name)
        text = codex.read_text(encoding="utf-8")
        codex.write_text(text.replace("方便看清水位。", "封面已改成绿色。")
                         .replace("第一版", "第二版"), encoding="utf-8")
        with session_index(self.binary, self.inputs) as index:
            hits = index.search("绿色。\n[第二版]", self.home / "absent")
            self.assertEqual({hit["source"] for hit in hits}, {"claude_code", "codex"})

    def test_directory_and_sessionwiki_agree_on_benchmark_quotes(self):
        catalog = self.home / "catalog"
        sync(catalog, [("codex", self.workspace / ".codex/sessions"),
                       ("claude_code", self.workspace / ".claude/projects")])
        library = self.home / "library"
        with session_index(self.binary, self.inputs) as index:
            for quote in ("玻璃杯", "水位", "绿色", "绿色。\n[第二版]", "单轨提问",
                          "孤立答复", "海报.txt", "修改海报", "说明.txt", "正在检查", "白帆-7351"):
                with self.subTest(quote=quote):
                    self.assertEqual(search(catalog, quote, library), index.search(quote, library))
