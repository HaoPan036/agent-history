import os
import shutil
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.catalog import search, sync
from agent_history.delivery import save_delivery
from agent_history.search import restore_match
from agent_history.sessions import parse_session
from benchmarks.fixture import create, session_id


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.data = self.home / "input"
        create(self.data)
        self.work = self.data / "first"
        self.index = self.home / "catalog"
        self.roots = [("codex", self.work / ".codex/sessions"),
                      ("claude_code", self.work / ".claude/projects")]
        self.log = next(self.work.rglob(f"*{session_id(3)}.jsonl"))

    def test_directory_index_survives_offline_and_handles_literal_chinese(self):
        originals = {p: p.read_bytes() for p in self.work.rglob("*") if p.is_file()}
        stats = sync(self.index, self.roots)
        self.assertEqual((stats["files"], stats["sessions"], stats["turns"]), (5, 5, 5))
        self.assertEqual(originals, {p: p.read_bytes() for p in originals})
        self.work.rename(self.home / "offline")
        for quote in ("玻璃杯", "为什么换成玻璃杯？", "水", "水位", "玻璃杯？\n请给我"):
            match, = search(self.index, quote)
            self.assertEqual(match["source"], "codex")
            self.assertEqual(match["answer"], "方便看清水位。\n[第一版](work/课件.txt)")
            self.assertEqual(match["files"][0]["status"], "unchecked")
        green, = search(self.index, "绿色。\n[第二版]")
        self.assertEqual((green["source"], green["turn_id"]), ("claude_code", "q1"))
        self.assertEqual(search(self.index, "孤立答复")[0]["issues"], ["missing_question"])
        self.assertEqual(search(self.index, "单轨提问")[0]["answer"], "单轨回答")
        for phrase in ("正在检查", "说明.txt", "修改海报", '" OR "甲', "%_", "白帆-7351"):
            self.assertEqual(search(self.index, phrase), [])
        with self.assertRaises(ValueError):
            search(self.index, "  ")

    def test_only_new_or_changed_files_are_parsed_and_old_hits_are_removed(self):
        first = sync(self.index, self.roots)
        self.assertEqual(first["parsed"], 5)
        stats = sync(self.index, [])
        self.assertEqual((stats["parsed"], stats["unchanged"]), (0, 5))
        with self.log.open("ab") as stream:
            later = next((self.data / "delta").rglob("*.jsonl")).read_bytes()
            stream.write(later[self.log.stat().st_size:])
        updated = sync(self.index, [])
        self.assertEqual((updated["parsed"], updated["unchanged"], updated["turns"]), (1, 4, 6))
        hits = search(self.index, "海报.txt")
        self.assertEqual([m["turn_id"] for m in hits], ["poster-1", "poster-2"])
        self.assertEqual(sync(self.index, self.roots)["parsed"], 0)
        self.assertEqual(search(self.index, "海报.txt"), hits)
        old = self.log.stat()
        self.log.write_bytes(self.log.read_bytes().replace("制作海报".encode(), "生成海报".encode()))
        os.utime(self.log, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual(sync(self.index, [])["parsed"], 1)
        self.assertEqual(search(self.index, "制作海报"), [])
        self.assertEqual(len(search(self.index, "生成海报")), 1)
        self.log.unlink()
        report = sync(self.index, [])
        self.assertEqual((report["removed"], report["sessions"]), (1, 4))
        self.assertEqual(search(self.index, "海报.txt"), [])
        extra = self.log.parent / "new.jsonl"
        shutil.copyfile(next((self.data / "delta").rglob("*.jsonl")), extra)
        stats = sync(self.index, [])
        self.assertEqual((stats["parsed"], stats["sessions"]), (1, 5))
        self.assertEqual(len(search(self.index, "海报.txt")), 2)

    def test_restore_requires_exact_one_verified_turn_and_never_overwrites(self):
        archive = self.home / "library"
        ref = "work/海报.txt"
        for n in (1, 2):
            if n == 2:
                shutil.copytree(self.data / "delta", self.work, dirs_exist_ok=True)
            session = parse_session("codex", self.log.read_text(encoding="utf-8"))
            save_delivery(archive, session, turn_id=f"poster-{n}", root=self.work, ref=ref)
        sync(self.index, self.roots)
        out = self.home / "original"
        with self.assertRaises(ValueError):
            search(self.index, "海报.txt", archive, restore=out)
        self.assertFalse(out.exists())
        first, = search(self.index, "制作海报", archive, restore=out)
        with self.assertRaises(FileExistsError):
            search(self.index, "修改海报", archive, restore=out)
        self.assertEqual(out.read_bytes(), "白帆-7351\n".encode())
        (archive / first["files"][0]["saved_path"]).write_bytes(b"altered")
        with self.assertRaises(ValueError):
            search(self.index, "制作海报", archive, restore=self.home / "new")
        self.assertFalse((self.home / "new").exists())

    def test_duplicate_move_and_conflicting_copy_do_not_mix_sessions(self):
        sync(self.index, self.roots)
        copy = self.log.parent / "another.jsonl"
        shutil.copyfile(self.log, copy)
        stats = sync(self.index, [])
        self.assertEqual((stats["files"], stats["duplicates"], stats["sessions"]), (6, 1, 5))
        self.assertEqual(len(search(self.index, "制作海报")), 1)
        self.assertEqual(sync(self.index, [])["parsed"], 0)
        shutil.copyfile(next((self.data / "delta").rglob("*.jsonl")), copy)
        with self.assertRaisesRegex(ValueError, "不同内容"):
            sync(self.index, [])
        self.assertFalse(search(self.index, "修改海报"))
        self.log.unlink()
        self.assertEqual(sync(self.index, [])["sessions"], 5)
        copy.rename(self.log)
        self.assertEqual(sync(self.index, [])["duplicates"], 0)
        self.assertEqual(len(search(self.index, "海报.txt")), 2)

    def test_mixed_file_is_listed_and_retried_only_after_a_change(self):
        copy = self.log.parent / "branch.jsonl"
        copy.write_bytes(self.log.read_bytes() + b'{"type":"session_meta","payload":{"id":"fork"}}\n')
        for stats in (sync(self.index, self.roots), sync(self.index, [], rebuild=True)):
            self.assertEqual((stats["files"], stats["indexed"], stats["skipped"]), (6, 5, 1))
            self.assertEqual((stats["sessions"], stats["duplicates"]), (5, 0))
            self.assertEqual(stats["skipped_files"], [
                {"source": "codex", "path": str(copy), "reason": "mixed_session_ids"}
            ])
        unchanged = sync(self.index, [])
        self.assertEqual((unchanged["parsed"], unchanged["unchanged"]), (0, 6))
        self.assertEqual(unchanged["skipped_files"], stats["skipped_files"])
        self.assertEqual(len(search(self.index, "玻璃杯")), 1)
        shutil.copyfile(self.log, copy)
        repaired = sync(self.index, [])
        self.assertEqual((repaired["parsed"], repaired["duplicates"], repaired["skipped"]), (1, 1, 0))
        self.assertEqual(repaired["skipped_files"], [])

    def test_mixed_rewrite_hides_stale_results_and_prevents_false_unique_restore(self):
        archive, out = self.home / "library", self.home / "original"
        session = parse_session("codex", self.log.read_text())
        save_delivery(archive, session, turn_id="poster-1", root=self.work, ref="work/海报.txt")
        sync(self.index, self.roots)
        glass = next(self.work.rglob(f"*{session_id(1)}.jsonl"))
        with glass.open("ab") as stream:
            stream.write(b'{"type":"session_meta","payload":{"id":"second"}}\n')
        stats = sync(self.index, [])
        self.assertEqual((stats["skipped"], stats["sessions"]), (1, 4))
        self.assertEqual(search(self.index, "玻璃杯"), [])
        self.assertEqual(search(self.index, "玻璃杯").skipped, 1)
        self.assertEqual(len(search(self.index, "制作海报", archive)), 1)
        with self.assertRaisesRegex(ValueError, "跳过"):
            search(self.index, "制作海报", archive, restore=out)
        self.assertFalse(out.exists())
        glass.unlink()
        self.assertEqual(sync(self.index, [])["skipped"], 0)
        self.assertEqual(search(self.index, "制作海报", archive, restore=out).skipped, 0)
        self.assertTrue(out.is_file())

    def test_failed_sync_and_failed_rebuild_keep_the_entire_last_good_index(self):
        sync(self.index, self.roots)
        original = self.log.read_bytes()
        delta = next((self.data / "delta").rglob("*.jsonl")).read_bytes()
        self.log.write_bytes(delta)
        invalid = self.log.parent / "zzz-bad.jsonl"
        invalid.write_text('{"type":"session_meta"', encoding="utf-8")
        for rebuild in (False, True):
            with self.assertRaises(ValueError):
                sync(self.index, [], rebuild=rebuild)
            self.assertEqual(len(search(self.index, "海报.txt")), 1)
        invalid.unlink()
        self.assertEqual(sync(self.index, [])["parsed"], 1)
        self.log.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "变短"):
            sync(self.index, [])
        self.assertEqual(len(search(self.index, "海报.txt")), 2)
        self.log.write_bytes(delta)
        moved = self.work.rename(self.home / "moved")
        with self.assertRaises(FileNotFoundError):
            sync(self.index, [])
        self.assertEqual(len(search(self.index, "海报.txt")), 2)
        new_roots = [(s, moved / p.relative_to(self.work)) for s, p in self.roots]
        self.assertEqual(sync(self.index, new_roots)["sessions"], 5)
        before = search(self.index, "海报.txt")
        self.assertEqual(sync(self.index, [], rebuild=True)["parsed"], 5)
        self.assertEqual(search(self.index, "海报.txt"), before)
        self.assertEqual(sync(self.index, [])["unchanged"], 5)
        self.assertEqual(sync(self.index, new_roots[:1])["sessions"], 4)
        self.assertFalse(search(self.index, "绿色"))

    def test_no_links_or_unrelated_files_are_read_and_nested_roots_do_not_double_count(self):
        outside = self.data / "private.jsonl"
        outside.write_bytes(b"not a log")
        (self.log.parent / "not-a-log.txt").write_bytes(b"not a log")
        (self.log.parent / "link.jsonl").symlink_to(outside)
        (self.log.parent / "outside").symlink_to(self.data, target_is_directory=True)
        roots = [*self.roots, self.roots[0], ("codex", self.log.parent)]
        report = sync(self.index, roots)
        self.assertEqual((report["files"], report["parsed"], report["duplicates"]), (5, 5, 0))
        self.assertEqual(sync(self.index, [])["parsed"], 0)
        with self.assertRaises(OSError):
            sync(self.index, [("codex", self.log.parent / "outside")])

    def test_unrelated_directories_links_and_overlapping_sources_are_refused(self):
        with self.assertRaises(ValueError):
            sync(self.log.parent / "new", self.roots)
        self.assertFalse((self.log.parent / "new").exists())
        with self.assertRaises(ValueError):
            sync(self.index, [self.roots[0], ("claude_code", self.work)])
        self.index.mkdir(exist_ok=True)
        foreign = self.index / "catalog.sqlite3"
        foreign.write_bytes(b"precious database")
        with self.assertRaises(ValueError):
            sync(self.index, self.roots, rebuild=True)
        self.assertEqual(foreign.read_bytes(), b"precious database")
        foreign.unlink()
        sync(self.index, self.roots)
        other = foreign.rename(self.home / "outside")
        original = other.read_bytes()
        foreign.symlink_to(other)
        for action in (lambda: sync(self.index, []), lambda: search(self.index, "海报"),
                       lambda: sync(self.index, self.roots, rebuild=True)):
            with self.assertRaises((ValueError, OSError)):
                action()
            self.assertEqual(other.read_bytes(), original)

    def test_rebuild_can_replace_damaged_catalog_only_with_explicit_sources(self):
        sync(self.index, self.roots)
        original = search(self.index, "玻璃杯")
        db = self.index / "catalog.sqlite3"
        db.write_bytes(b"bad index")
        for action in (lambda: sync(self.index, []), lambda: sync(self.index, [], rebuild=True)):
            with self.assertRaises((ValueError, sqlite3.DatabaseError)):
                action()
            self.assertEqual(db.read_bytes(), b"bad index")
        sync(self.index, self.roots, rebuild=True)
        self.assertEqual(search(self.index, "玻璃杯"), original)
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)

    def test_previous_parser_cache_is_never_silently_reused(self):
        sync(self.index, self.roots)
        db = self.index / "catalog.sqlite3"
        connection = sqlite3.connect(db)
        try:
            connection.execute("PRAGMA user_version = 1")
        finally:
            connection.close()
        before = db.read_bytes()
        for attempt in (lambda: sync(self.index, []), lambda: search(self.index, "海报")):
            with self.assertRaisesRegex(ValueError, "重建"):
                attempt()
            self.assertEqual(db.read_bytes(), before)
        self.assertEqual(sync(self.index, self.roots, rebuild=True)["parsed"], 5)
        self.assertEqual(len(search(self.index, "海报")), 1)

    def test_rewritten_session_must_not_silently_lose_existing_answers(self):
        sync(self.index, self.roots)
        lines = self.log.read_bytes().splitlines(keepends=True)
        self.log.write_bytes(b"".join(lines[:-2]) + b" " * 2048)
        with self.assertRaisesRegex(ValueError, "问答"):
            sync(self.index, [])
        match, = search(self.index, "制作海报")
        self.assertIn("第1版", match["answer"])

    def test_a_different_library_cannot_substitute_a_different_answer_or_file(self):
        sync(self.index, self.roots)
        session = parse_session("codex", self.log.read_text(encoding="utf-8"))
        archive = self.home / "original"
        ref = "work/海报.txt"
        save_delivery(archive, session, turn_id="poster-1", root=self.work, ref=ref)
        hit, = search(self.index, "制作海报", archive)
        target = self.home / "target"
        for field in ("question", "answer", "file"):
            other = self.home / field
            revised = parse_session("codex", self.log.read_text(encoding="utf-8"))
            if field == "file":
                (self.work / ref).write_bytes(b"substitution")
            else:
                revised["turns"][0][field] += "修订"
            alternate = save_delivery(other, revised, turn_id="poster-1", root=self.work, ref=ref)
            self.assertEqual(alternate["delivery_id"], hit["files"][0]["delivery_id"])
            with self.assertRaises(ValueError):
                restore_match(hit, other, target)
            self.assertFalse(target.exists())
