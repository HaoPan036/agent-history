"""Check the shared inputs and our own interpretation, without third-party tools."""

import hashlib
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.recovery import resolve_version
from agent_history.sessions import parse_session
from benchmarks.fixture import create, session_id


def hashes(folder):
    return {
        file.relative_to(folder).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in folder.rglob("*") if file.is_file()
    }


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "synthetic"
        create(self.root)

    def test_reproduces_benchmarked_bytes_without_overwriting_existing_homes(self):
        record = ROOT / "benchmarks/observations.json"
        results = json.loads(record.read_text(encoding="utf-8"))
        first = results["input_sha256_first"]
        changes = results["input_sha256_changes"]
        with self.assertRaises(FileExistsError):
            create(self.root)
        self.assertEqual(hashes(self.root / "first"), first)
        self.assertEqual(hashes(self.root / "delta"), changes)
        self.assertEqual(hashes(self.root / "fresh"), first | changes)

    def parsed_turns(self):
        turns = {}
        for file in (self.root / "fresh").rglob("*.jsonl"):
            source = "codex" if ".codex" in file.parts else "claude_code"
            with file.open(encoding="utf-8") as stream:
                session = parse_session(source, stream)
            turns[source, session["session_id"]] = session["turns"]
        return turns

    def test_original_records_recover_the_event_only_question_and_flag_the_orphan(self):
        turns = self.parsed_turns()
        self.assertEqual(len(turns), 5)
        self.assertEqual(sum(map(len, turns.values())), 6)
        self.assertEqual(turns["codex", session_id(4)][0]["question"], "单轨提问")
        self.assertEqual(turns["codex", session_id(5)][0]["issues"], ["missing_question"])
        posters = turns["codex", session_id(3)]
        self.assertEqual([t["id"] for t in posters], ["poster-1", "poster-2"])

    def test_two_copies_and_a_shared_link_still_need_turn_bindings(self):
        ref = "work/海报.txt"
        files = {ref: (self.root / "fresh" / ref).read_text(encoding="utf-8")}
        for i, stage in enumerate(("first", "fresh"), 1):
            files[f"v{i}/海报.txt"] = (self.root / stage / ref).read_text(encoding="utf-8")

        posters = self.parsed_turns()["codex", session_id(3)]
        # Only the experiment knows which copy was taken at each delivery.
        bindings = {"poster-1": "v1/海报.txt", "poster-2": "v2/海报.txt"}
        for record, original in zip(posters, ("白帆-7351\n", "蓝帆-9428\n"), strict=True):
            turn = {"id": record["id"], "ref": record["references"][0]["ref"]}
            self.assertEqual(turn["ref"], ref)
            self.assertEqual(resolve_version(turn, files)["status"], "current_only")
            result = resolve_version({**turn, "bound_copy": bindings[turn["id"]]}, files)
            self.assertEqual(result["status"], "saved")
            self.assertEqual(files[result["saved_path"]], original)
