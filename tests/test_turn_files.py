import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.delivery import deliveries_for_turn, restore_delivery, save_delivery
from agent_history.sessions import parse_session
from benchmarks.fixture import create, session_id


class TurnFileTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.archive = self.work / "library"
        self.ref = "work/绿色 课件.txt"
        raw = (ROOT / "examples/claude_code.jsonl.example").read_text(encoding="utf-8")
        # Duplicate the link within the answer. The question links an earlier draft.
        link = "[第二版](<work/绿色 课件.txt>)"
        self.session = parse_session("claude_code", raw.replace(link, link + link))
        self.turn = self.session["turns"][0]
        path = self.work / self.ref
        path.parent.mkdir()
        path.write_bytes(b"green")
        self.saved = save_delivery(self.archive, self.session, turn_id="q1",
                                   root=self.work, ref=self.ref)

    def test_only_unique_assistant_links_receive_verified_restore_ids(self):
        (self.work / self.ref).unlink()
        hit, = deliveries_for_turn(self.archive, self.session, self.turn)
        self.assertEqual(hit, {
            "ref": self.ref, "status": "saved", "reason": None,
            "delivery_id": self.saved["delivery_id"], "saved_path": self.saved["saved_path"],
        })
        target = self.work / "restored"
        restore_delivery(self.archive, hit["delivery_id"], target)
        self.assertEqual(target.read_bytes(), b"green")

    def assert_unavailable(self, result, status, reason):
        self.assertEqual((result["status"], result["reason"]), (status, reason))
        self.assertIsNone(result["delivery_id"])
        self.assertIsNone(result["saved_path"])

    def test_same_text_and_link_cannot_match_a_different_source_session_or_turn(self):
        other_turn = {**self.turn, "id": "q2"}
        for session in (
            {**self.session, "source": "codex"},
            {**self.session, "session_id": "other-session"},
            {**self.session, "turns": [other_turn]},
        ):
            with self.subTest(source=session["source"], session_id=session["session_id"]):
                hit, = deliveries_for_turn(self.archive, session, session["turns"][0])
                self.assert_unavailable(hit, "missing", "not_captured")

    def test_changed_transcript_cannot_reuse_an_id_even_when_the_link_stays(self):
        for field in ("question", "answer"):
            with self.subTest(field=field):
                changed = {**self.turn, field: self.turn[field] + "修订"}
                session = {**self.session, "turns": [changed]}
                hit, = deliveries_for_turn(self.archive, session, changed)
                self.assert_unavailable(hit, "excluded", "transcript_mismatch")
                detached, = deliveries_for_turn(self.archive, session, self.turn)
                self.assert_unavailable(detached, "excluded", "transcript_mismatch")

    def test_only_unambiguous_native_turns_can_recover(self):
        for turns, reason in (
            ([self.turn, self.turn], "ambiguous_turn_id"),
            ([{**self.turn, "id": "line:4"}], "unstable_turn_id"),
        ):
            with self.subTest(reason=reason):
                session = {**self.session, "turns": turns}
                hit, = deliveries_for_turn(self.archive, session, turns[0])
                self.assert_unavailable(hit, "excluded", reason)

    def test_missing_library_and_unsafe_links_are_distinct_from_damaged_library(self):
        absent = self.work / "absent"
        extra = {"role": "assistant", "ref": "../sibling.txt"}
        turn = {**self.turn, "references": self.turn["references"] + [extra]}
        session = {**self.session, "turns": [turn]}
        missing, unsafe = deliveries_for_turn(absent, session, turn)
        self.assert_unavailable(missing, "missing", "not_captured")
        self.assert_unavailable(unsafe, "excluded", "invalid_ref")
        self.assertFalse(absent.exists())
        (self.archive / "manifest.json").unlink()
        with self.assertRaises(FileNotFoundError):
            deliveries_for_turn(self.archive, self.session, self.turn)
        no_link = {**self.turn, "references": [{"role": "user", "ref": self.ref}]}
        self.assertEqual(deliveries_for_turn(
            self.archive, {**self.session, "turns": [no_link]}, no_link), [])

    def test_only_late_version_can_be_recovered_when_original_was_never_saved(self):
        inputs = self.work / "inputs"
        create(inputs)
        source = inputs / "fresh"
        raw = next(source.rglob(f"*{session_id(3)}.jsonl")).read_text(encoding="utf-8")
        session = parse_session("codex", raw)
        early, late = session["turns"]
        saved = save_delivery(self.archive, session, turn_id="poster-2", root=source,
                              ref="work/海报.txt")
        missed, = deliveries_for_turn(self.archive, session, early)
        self.assert_unavailable(missed, "missing", "not_captured")
        available, = deliveries_for_turn(self.archive, session, late)
        self.assertEqual(available["delivery_id"], saved["delivery_id"])

    def test_damaged_or_removed_copy_hides_both_restore_id_and_path(self):
        copy = self.archive / self.saved["saved_path"]
        copy.write_bytes(b"wrong")
        damaged, = deliveries_for_turn(self.archive, self.session, self.turn)
        self.assert_unavailable(damaged, "missing", "checksum_mismatch")
        copy.unlink()
        removed, = deliveries_for_turn(self.archive, self.session, self.turn)
        self.assert_unavailable(removed, "missing", "copy_missing")
