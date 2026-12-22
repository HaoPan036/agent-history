import hashlib
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.delivery import restore_delivery, save_delivery, search_deliveries
from agent_history.sessions import parse_session
from benchmarks.fixture import create, session_id


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.inputs = self.home / "test-data"
        create(self.inputs)
        self.work = self.inputs / "first"
        self.archive = self.home / "library"
        self.ref = "work/海报.txt"
        self.log = next(self.work.rglob(f"*{session_id(3)}.jsonl"))

    def deliver(self, turn_id):
        with self.log.open(encoding="utf-8") as stream:
            session = parse_session("codex", stream)
        return save_delivery(self.archive, session, turn_id=turn_id, root=self.work, ref=self.ref)

    def overwrite(self):
        shutil.copytree(self.inputs / "delta", self.work, dirs_exist_ok=True)

    def test_recover_each_delivery_after_overwrite_and_migration(self):
        first = self.deliver("poster-1")
        self.overwrite()
        self.assertEqual((self.work / self.ref).read_bytes(), "蓝帆-9428\n".encode())
        second = self.deliver("poster-2")
        self.assertNotEqual(first["delivery_id"], second["delivery_id"])
        moved = self.home / "new-library"
        shutil.copytree(self.archive, moved)
        shutil.rmtree(self.inputs)
        shutil.rmtree(self.archive)
        raw = (moved / "manifest.json").read_text(encoding="utf-8")
        self.assertNotIn(str(self.home), raw)

        self.assertEqual(len(search_deliveries(moved, "海报.txt")), 2)
        for query, turn, content in (
            ("制作海报", "poster-1", "白帆-7351\n"),
            ("修改海报", "poster-2", "蓝帆-9428\n"),
        ):
            with self.subTest(turn=turn):
                hit, = search_deliveries(moved, query)
                self.assertEqual(hit["source"], "codex")
                self.assertEqual(hit["session_id"], session_id(3))
                self.assertEqual(hit["turn_id"], turn)
                self.assertEqual(hit["ref"], self.ref)
                self.assertEqual(hit["status"], "saved")
                self.assertIn("交付", hit["answer"])
                self.assertIn(query, hit["question"])
                self.assertEqual(hit["sha256"], hashlib.sha256(content.encode()).hexdigest())
                self.assertFalse(Path(hit["saved_path"]).is_absolute())
                self.assertEqual((moved / hit["saved_path"]).read_bytes(), content.encode())
                target = self.home / (turn + ".txt")
                restore_delivery(moved, hit["delivery_id"], target)
                self.assertEqual(target.read_bytes(), content.encode())

    def test_late_capture_keeps_old_link_unconfirmed(self):
        self.overwrite()
        with self.assertRaises(ValueError):
            self.deliver("poster-1")
        self.assertFalse(self.archive.exists())
        self.deliver("poster-2")
        first, = search_deliveries(self.archive, "制作海报")
        self.assertEqual(first["turn_id"], "poster-1")
        self.assertIn("第1版", first["answer"])
        self.assertEqual(first["status"], "missing")
        self.assertEqual(first["reason"], "not_captured")
        self.assertIsNone(first["saved_path"])
        self.assertIsNone(first["sha256"])
        target = self.home / "first.txt"
        with self.assertRaises(ValueError):
            restore_delivery(self.archive, first["delivery_id"], target)
        self.assertFalse(target.exists())
        second, = search_deliveries(self.archive, "修改海报")
        self.assertEqual(second["status"], "saved")

    def test_only_an_explicit_current_assistant_link_with_stable_id_can_be_saved(self):
        session = parse_session("codex", self.log.read_text(encoding="utf-8"))
        turn = session["turns"][0]
        for turns in (
            [], [turn, turn], [{**turn, "id": "line:2"}],
            [{**turn, "references": [{"role": "user", "ref": self.ref}]}],
            [{**turn, "references": []}],
        ):
            with self.subTest(turns=turns):
                with self.assertRaises(ValueError):
                    save_delivery(self.archive, {**session, "turns": turns}, root=self.work,
                                  turn_id=turns[-1]["id"] if turns else "absent", ref=self.ref)
                self.assertFalse(self.archive.exists())

    def test_interleaved_claude_replies_cannot_bind_new_bytes_to_an_older_answer(self):
        rows = []
        for uid, parent, role, text in (
            ("q1", None, "user", "先问"),
            ("q2", None, "user", "后问"),
            ("a2", "q2", "assistant", f"[早交付]({self.ref})"),
            ("a1", "q1", "assistant", f"[晚交付]({self.ref})"),
        ):
            message = {"role": role, "content": text}
            if role == "assistant":
                message["stop_reason"] = "end_turn"
            rows.append(json.dumps({"type": role, "sessionId": "s", "uuid": uid,
                                    "parentUuid": parent, "message": message}))
        session = parse_session("claude_code", rows)
        with self.assertRaises(ValueError):
            save_delivery(self.archive, session, turn_id="q2", root=self.work, ref=self.ref)
        self.assertFalse(self.archive.exists())
        saved = save_delivery(self.archive, session, turn_id="q1", root=self.work, ref=self.ref)
        self.assertEqual((saved["question"], saved["status"]), ("先问", "saved"))
        earlier, = search_deliveries(self.archive, "后问")
        self.assertEqual(earlier["reason"], "not_captured")

    def test_idempotent_retry_and_conflict_preserve_the_original(self):
        first = self.deliver("poster-1")
        snapshot = (self.archive / "manifest.json").read_bytes()
        self.assertEqual(self.deliver("poster-1"), first)
        (self.work / self.ref).write_bytes(b"a different version")
        with self.assertRaises(ValueError):
            self.deliver("poster-1")
        self.assertEqual((self.archive / "manifest.json").read_bytes(), snapshot)
        self.assertEqual((self.archive / first["saved_path"]).read_bytes(), "白帆-7351\n".encode())

    def test_damaged_or_missing_copy_is_never_restored(self):
        first = self.deliver("poster-1")
        self.overwrite()
        self.deliver("poster-2")
        copy = self.archive / first["saved_path"]
        target = self.home / "restored.txt"
        copy.write_bytes((self.work / self.ref).read_bytes())
        for reason in ("checksum_mismatch", "copy_missing"):
            with self.subTest(reason=reason):
                if reason == "copy_missing":
                    copy.unlink()
                hit, = search_deliveries(self.archive, "制作海报")
                self.assertEqual(hit["status"], "missing")
                self.assertEqual(hit["reason"], reason)
                self.assertIsNone(hit["saved_path"])
                with self.assertRaisesRegex(ValueError, reason):
                    restore_delivery(self.archive, first["delivery_id"], target)
                self.assertFalse(target.exists())
                second, = search_deliveries(self.archive, "修改海报")
                self.assertEqual(second["status"], "saved")

    def test_restore_verifies_again_and_never_overwrites_a_target(self):
        first = self.deliver("poster-1")
        hit, = search_deliveries(self.archive, "制作海报")
        target = self.home / "exists.txt"
        target.write_bytes(b"keep me")
        with self.assertRaises(FileExistsError):
            restore_delivery(self.archive, hit["delivery_id"], target)
        self.assertEqual(target.read_bytes(), b"keep me")
        (self.archive / first["saved_path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum_mismatch"):
            restore_delivery(self.archive, hit["delivery_id"], self.home / "new.txt")
        self.assertFalse((self.home / "new.txt").exists())

    def test_manifest_edits_are_rejected_before_restoring(self):
        first = self.deliver("poster-1")
        path = self.archive / "manifest.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["deliveries"][first["delivery_id"]]["saved_path"] = "../outside"
        path.write_text(json.dumps(document), encoding="utf-8")
        target = self.home / "new.txt"
        with self.assertRaises(ValueError):
            search_deliveries(self.archive, "海报")
        with self.assertRaises(ValueError):
            restore_delivery(self.archive, first["delivery_id"], target)
        self.assertFalse(target.exists())

    def test_capture_refuses_escape_and_symlinked_input_without_writing(self):
        outside = self.inputs / "outside.txt"
        outside.write_bytes(b"private")
        (self.work / "link").symlink_to(self.inputs, target_is_directory=True)
        (self.work / "work/link.txt").symlink_to(outside)
        session = parse_session("codex", self.log.read_text(encoding="utf-8"))
        for ref in ("../outside.txt", str(outside), "link/outside.txt", "work/link.txt"):
            with self.subTest(ref=ref):
                session["turns"][0]["references"] = [{"role": "assistant", "ref": ref}]
                with self.assertRaises((ValueError, OSError)):
                    save_delivery(self.archive, session, root=self.work, turn_id="poster-1", ref=ref)
                self.assertFalse(self.archive.exists())

    def test_symlink_cannot_stand_in_for_an_independent_copy(self):
        hit = self.deliver("poster-1")
        copy = self.archive / hit["saved_path"]
        copy.unlink()
        copy.symlink_to(self.work / self.ref)
        result, = search_deliveries(self.archive, "制作海报")
        self.assertEqual(result["status"], "excluded")
        self.assertIsNone(result["saved_path"])
        with self.assertRaises(ValueError):
            restore_delivery(self.archive, hit["delivery_id"], self.home / "copy.txt")
        self.assertFalse((self.home / "copy.txt").exists())

    def test_manifest_link_cannot_redirect_writes_or_reads(self):
        self.deliver("poster-1")
        manifest = self.archive / "manifest.json"
        outside = manifest.rename(self.home / "outside.json")
        before = outside.read_bytes()
        manifest.symlink_to(outside)
        self.overwrite()
        with self.assertRaises((ValueError, OSError)):
            self.deliver("poster-2")
        with self.assertRaises((ValueError, OSError)):
            search_deliveries(self.archive, "海报")
        self.assertEqual(outside.read_bytes(), before)

    def test_existing_objects_are_not_overwritten_through_a_link(self):
        first = self.deliver("poster-1")
        before = (self.archive / "manifest.json").read_bytes()
        self.overwrite()
        digest = hashlib.sha256((self.work / self.ref).read_bytes()).hexdigest()
        victim = self.home / "unrelated.txt"
        victim.write_bytes(b"preserve")
        (self.archive / f"sha256-{digest}.blob").symlink_to(victim)
        with self.assertRaises((OSError, ValueError)):
            self.deliver("poster-2")
        self.assertEqual(victim.read_bytes(), b"preserve")
        self.assertEqual(before, (self.archive / "manifest.json").read_bytes())
        self.assertEqual(first, search_deliveries(self.archive, "制作海报")[0])

    def test_symlinked_library_and_output_directory_are_rejected(self):
        other = self.home / "other"
        other.mkdir()
        self.archive.symlink_to(other, target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            self.deliver("poster-1")
        self.assertFalse(list(other.iterdir()))
        self.archive.unlink()
        entry = self.deliver("poster-1")
        alias = self.home / "alias"
        alias.symlink_to(other, target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            restore_delivery(self.archive, entry["delivery_id"], alias / "target")
        self.assertFalse(list(other.iterdir()))

    def test_new_process_demo_and_cli_conflict_leave_recovered_files_intact(self):
        output = self.home / "模拟换机"
        command = [sys.executable, "-IB", str(ROOT / "examples/delivery_demo.py"), str(output)]
        demo = subprocess.run(command, cwd=self.home, text=True, capture_output=True)
        self.assertEqual(demo.returncode, 0, demo.stderr)
        self.assertIn("玻璃杯", demo.stdout)
        self.assertIn("绿色", demo.stdout)
        first = output / "课件-v1.txt"
        second = output / "课件-v2.txt"
        before = first.read_bytes()
        self.assertIn("第一版", before.decode())
        self.assertIn("第二版", second.read_text(encoding="utf-8"))
        self.assertFalse((output / "search-cache.json").exists())
        cli = [sys.executable, "-B", "-m", "agent_history.delivery"]
        library = output / "library"
        report = subprocess.run(cli + ["search", library, "绿色"], cwd=ROOT,
                                capture_output=True, check=True)
        hit, = json.loads(report.stdout)
        failed = subprocess.run(cli + ["restore", library, hit["delivery_id"], first],
                                cwd=ROOT, capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(failed.stdout, b"")
        self.assertNotIn(b"Traceback", failed.stderr)
        self.assertEqual(first.read_bytes(), before)
        self.assertNotEqual(subprocess.run(command, cwd=self.home, capture_output=True).returncode, 0)

    def test_missing_manifest_does_not_reset_delivery_history(self):
        first = self.deliver("poster-1")
        (self.archive / "manifest.json").rename(self.home / "manifest-away.json")
        (self.work / self.ref).write_bytes(b"new version")
        with self.assertRaisesRegex(ValueError, "manifest"):
            self.deliver("poster-1")
        self.assertEqual(list(self.archive.iterdir()), [self.archive / first["saved_path"]])

    def test_hard_link_to_original_is_not_an_independent_copy(self):
        first = self.deliver("poster-1")
        copy = self.archive / first["saved_path"]
        copy.unlink()
        copy.hardlink_to(self.work / self.ref)
        hit, = search_deliveries(self.archive, "制作海报")
        self.assertEqual(hit["status"], "excluded")
        with self.assertRaises(ValueError):
            self.deliver("poster-1")
        with self.assertRaises(ValueError):
            restore_delivery(self.archive, first["delivery_id"], self.home / "restored")

    def test_intermediate_directory_link_cannot_redirect_writes(self):
        alias = self.home / "alias"
        alias.symlink_to(self.inputs, target_is_directory=True)
        self.archive = alias / "library"
        with self.assertRaises((OSError, ValueError)):
            self.deliver("poster-1")
        self.assertFalse((self.inputs / "library").exists())
        self.archive = self.home / "library"
        first = self.deliver("poster-1")
        with self.assertRaises((OSError, ValueError)):
            restore_delivery(self.archive, first["delivery_id"], alias / "first/new.txt")
        self.assertFalse((self.work / "new.txt").exists())

    def test_same_ids_across_sources_share_only_verified_content(self):
        ref = "work/绿色 课件.txt"
        payload = bytes(range(256))
        (self.work / ref).write_bytes(payload)
        claude = (ROOT / "examples/claude_code.jsonl.example").read_text(encoding="utf-8")
        session = parse_session("claude_code", claude)
        codex = (ROOT / "examples/codex.jsonl.example").read_text(encoding="utf-8")
        codex = codex.replace("turn-1", "q1").replace("work/课件.txt", f"<{ref}>")
        other = parse_session("codex", codex)
        other["session_id"] = session["session_id"]
        for record in (session, other):
            save_delivery(self.archive, record, turn_id="q1", root=self.work, ref=ref)
        hits = search_deliveries(self.archive, ref)
        self.assertEqual({hit["source"] for hit in hits}, {"claude_code", "codex"})
        self.assertEqual(len({hit["delivery_id"] for hit in hits}), 2)
        self.assertEqual(len(list(self.archive.glob("*.blob"))), 1)
        (self.work / ref).unlink()
        for hit in hits:
            target = self.home / hit["source"]
            restore_delivery(self.archive, hit["delivery_id"], target)
            self.assertEqual(target.read_bytes(), payload)

    def test_later_capture_cannot_rebind_a_previously_missed_turn(self):
        stale = parse_session("codex", self.log.read_text(encoding="utf-8"))
        self.overwrite()
        self.deliver("poster-2")
        with self.assertRaises(ValueError):
            save_delivery(self.archive, stale, turn_id="poster-1", root=self.work, ref=self.ref)
        hit, = search_deliveries(self.archive, "制作海报")
        self.assertEqual(hit["reason"], "not_captured")

    def test_valid_checksum_does_not_allow_malformed_entries(self):
        first = self.deliver("poster-1")
        manifest = self.archive / "manifest.json"
        original = manifest.read_bytes()
        for field, value in (("question", 7), ("answer", None), ("saved_path", "../other")):
            with self.subTest(field=field):
                document = json.loads(original)
                entries = document["deliveries"]
                entries[first["delivery_id"]][field] = value
                encoded = json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                document["manifest_sha256"] = hashlib.sha256(encoded.encode()).hexdigest()
                manifest.write_text(json.dumps(document), encoding="utf-8")
                with self.assertRaises(ValueError):
                    search_deliveries(self.archive, "海报")
