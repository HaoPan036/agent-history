"""Exercise failure cases at the external executable boundary, without sessionwiki."""

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.delivery import save_delivery
from agent_history.search import session_index
from agent_history.sessions import parse_session

INPUT = ROOT / "examples/codex.jsonl.example"
ROW = '{"tool":"codex","native_id":"00000000-0000-4000-8000-000000000001","id":"current"}'


class SearchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.binary = self.root / "test executable"
        self.archive = self.root / "archive"
        self.inputs = [("codex", INPUT)]

    def program(self, search, inventory=f"[{ROW}]"):
        self.binary.write_text(
            '#!/bin/sh\nset -eu\n'
            'test "$HOME" = "$PWD" && test "$CODEX_HOME" = "$HOME/.codex" || exit 7\n'
            'test -z "${UNWANTED_SETTING-}" || exit 8\n'
            'printf "%s" "$HOME" > "$(dirname "$0")/indexed-home"\n'
            'case "$1" in\n'
            'sync) exit 0 ;;\n'
            f"list) echo '{inventory}' ;;\n"
            f"search) {search} ;;\n"
            "*) exit 9 ;;\nesac\n", encoding="utf-8",
        )
        self.binary.chmod(0o700)

    def test_exact_quote_uses_only_candidates_and_never_returns_an_index_snippet(self):
        row = ROW[:-1] + ',"snippet":"different text"}'
        self.program(f"echo '[{row},{row}]'")
        with patch.dict(os.environ, {"UNWANTED_SETTING": "do not pass"}):
            with session_index(self.binary, self.inputs) as index:
                home = Path((self.root / "indexed-home").read_text())
                self.assertEqual(len(list(home.rglob("*.jsonl"))), 1)
                hit, = index.search("玻璃杯", self.archive)
                self.assertEqual(hit["question"], "为什么换成玻璃杯？\n请给我课件。")
                self.assertEqual(hit["files"][0]["reason"], "not_captured")
                self.assertEqual(index.search("different text", self.archive), [])
                with self.assertRaises(ValueError):
                    index.search(" ", self.archive)
        self.assertFalse(home.exists())
        self.program("echo '[]'")
        with session_index(self.binary, self.inputs) as index:
            self.assertEqual(index.search("玻璃杯", self.archive), [])

    def test_incomplete_inventory_or_bad_results_are_errors_not_empty_hits(self):
        self.program("exit 1", inventory="[]")
        with self.assertRaisesRegex(ValueError, "index every"):
            with session_index(self.binary, self.inputs):
                self.fail()
        for data in ("bad", "{}", "[null]", "[{}]", "[" + ROW.replace("codex", "unknown") + "]",
                     "[" + ROW.replace("current", "different") + "]",
                     "[" + ROW.replace("000001", "000009") + "]"):
            with self.subTest(data=data):
                self.program(f"echo '{data}'")
                with session_index(self.binary, self.inputs) as index:
                    with self.assertRaises(ValueError):
                        index.search("玻璃杯", self.archive)

    def test_external_failure_hides_raw_output_and_cleans_up(self):
        self.program("echo private-marker >&2; exit 9")
        with self.assertRaisesRegex(ValueError, "exit 9") as error:
            with session_index(self.binary, self.inputs) as index:
                index.search("玻璃杯", self.archive)
        self.assertNotIn("private-marker", str(error.exception))
        self.assertFalse(Path((self.root / "indexed-home").read_text()).exists())

    def test_duplicate_bad_or_linked_inputs_fail_before_invoking_executable(self):
        self.program("exit 1")
        link = self.root / "alias"
        link.symlink_to(INPUT)
        malformed = self.root / "invalid"
        malformed.write_text(INPUT.read_text().replace("00000000-0000", "../unsafe"))
        for inputs in ([], self.inputs * 2, [("codex", link)], [("codex", malformed)]):
            with self.subTest(inputs=inputs):
                with self.assertRaises((ValueError, OSError)):
                    with session_index(self.binary, inputs):
                        self.fail()
                self.assertFalse((self.root / "indexed-home").exists())

    def test_partial_candidates_do_not_prove_a_unique_delivery(self):
        other = self.root / "other.jsonl"
        raw = INPUT.read_text(encoding="utf-8")
        other.write_text(raw.replace("000001", "000002"), encoding="utf-8")
        second = ROW.replace("000001", "000002").replace("current", "second")
        self.program(f"echo '[{ROW}]'", inventory=f"[{ROW},{second}]")
        (self.root / "work").mkdir()
        (self.root / "work/课件.txt").write_bytes(b"first")
        save_delivery(self.archive, parse_session("codex", raw), turn_id="turn-1",
                      root=self.root, ref="work/课件.txt")
        with session_index(self.binary, [*self.inputs, ("codex", other)]) as index:
            hit, = index.search("玻璃杯", self.archive)
            self.assertEqual(hit["files"][0]["status"], "saved")
            output = self.root / "result"
            with self.assertRaisesRegex(ValueError, "unique"):
                index.restore("玻璃杯", self.archive, output)
            self.assertFalse(output.exists())
