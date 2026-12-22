import json
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest.mock import MagicMock

# With -I and discovery rooted at tests/, the checkout itself is off sys.path.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.recovery import resolve_version


class RecoveryTests(unittest.TestCase):
    def test_recovery_cases(self):
        fixture = ROOT / "examples" / "recovery-cases.json"
        cases = json.loads(fixture.read_text(encoding="utf-8"))["cases"]
        self.assertGreaterEqual(len(cases), 6)
        self.assertGreaterEqual(sum(len(case["turns"]) for case in cases), 7)
        statuses = set()
        for case in cases:
            self.assertTrue(case["turns"], case["id"])
            for turn, expected in zip(case["turns"], case["expected"], strict=True):
                with self.subTest(case=case["id"], turn=turn["id"]):
                    actual = resolve_version(turn, case["files"])
                    self.assertEqual(actual, expected)
                    statuses.add(actual["status"])
        self.assertEqual(
            statuses, {"saved", "current_only", "ambiguous", "missing", "excluded"}
        )

    def test_excluded_before_any_tree_access(self):
        valid = {"id": "t", "ref": "work/a", "bound_copy": "archive/a"}
        invalid_paths = (
            "../a", "dir/../a", "/a", "C:/a", r"..\a", "file:///a",
            "", "work/./a", "work//a", "work/a/", "a\0b",
        )
        for path in invalid_paths:
            for field in ("ref", "bound_copy", "candidates"):
                with self.subTest(path=path, field=field):
                    value = ["safe/a", path] if field == "candidates" else path
                    files = MagicMock(spec=Mapping)
                    result = resolve_version({**valid, field: value}, files)
                    self.assertEqual(files.mock_calls, [])
                    self.assertEqual(
                        result, {"id": "t", "status": "excluded", "saved_path": None}
                    )

    def test_saved_path_opens_the_same_text_after_replacement_and_removal(self):
        turn = {"id": "旧版", "ref": "演示.txt", "bound_copy": "副本/1.txt"}
        files = {"副本/1.txt": "第一版", "演示.txt": "第二版"}
        for tree in (files, {"副本/1.txt": "第一版"}):
            with self.subTest(source_present="演示.txt" in tree):
                result = resolve_version(turn, tree)
                self.assertEqual(result["status"], "saved")
                self.assertEqual(tree[result["saved_path"]], "第一版")

    def test_current_file_cannot_serve_as_its_own_history(self):
        files = {"work/a": "已覆盖"}
        for bound in ("work/a", "gone/a"):
            with self.subTest(bound=bound):
                turn = {"id": "t", "ref": "work/a", "bound_copy": bound}
                self.assertEqual(
                    resolve_version(turn, files),
                    {"id": "t", "status": "current_only", "saved_path": None},
                )

    def test_only_distinct_existing_candidates_create_ambiguity(self):
        files = {"one/a": "", "two/a": "", "work/b": "当前文件"}
        for ref, candidates, status in (
            ("work/a", ["one/a"], "missing"),
            ("work/a", ["one/a", "one/a"], "missing"),
            ("work/a", ["one/a", "gone/a"], "missing"),
            ("work/a", ["one/a", "two/a"], "ambiguous"),
            ("work/b", ["one/a", "two/a"], "current_only"),
        ):
            with self.subTest(ref=ref, candidates=candidates):
                turn = {"id": "t", "ref": ref, "candidates": candidates}
                self.assertEqual(
                    resolve_version(turn, files),
                    {"id": "t", "status": status, "saved_path": None},
                )
