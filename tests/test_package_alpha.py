"""Check the release boundary both in the repository and in a source-only ZIP."""

import hashlib
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
NAME = "agent-history-0.1.0-alpha.4"


class PackageTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()

    def package(self, root, destination):
        return subprocess.run(
            [sys.executable, "-IB", root / "tools/package_alpha.py", destination],
            cwd=self.work, capture_output=True, text=True,
        )

    def test_export_excludes_unlisted_files_and_reproduces_from_a_clean_checkout(self):
        output = self.work / "初版"
        result = self.package(ROOT, output)
        self.assertEqual(result.returncode, 0, result.stderr)
        archive = output / f"{NAME}.zip"
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertEqual((output / f"{NAME}.zip.sha256").read_text(), f"{checksum}  {NAME}.zip\n")
        with ZipFile(archive) as files:
            self.assertIsNone(files.testzip())
            for member in files.namelist():
                self.assertTrue(member.startswith(NAME + "/"))
                self.assertNotIn("..", Path(member).parts)
            files.extractall(self.work)
        copy = self.work / NAME
        self.assertIn("Copyright (c) 2026 Agent History contributors", (copy / "LICENSE").read_text())
        self.assertNotIn("docs/HANDOFF", (copy / "README.md").read_text())
        for path in ("agent_history/capture.py", "tests/test_save_cli.py", "tests/test_capture.py",
                     "docs/GUIDE.md", "agent_history/catalog.py", "tests/test_catalog.py",
                     "tests/test_growth.py", "examples/catalog_demo.py",
                     "docs/SKILL.md", "agent_history/skill.py", "tools/install_skill.py",
                     "examples/skill_demo.py", "tests/test_skill.py",
                     "skills/agent-history/SKILL.md", "skills/agent-history/agents/openai.yaml",
                     "skills/agent-history/scripts/history.py"):
            self.assertTrue((copy / path).is_file(), path)
        for path in (".git/config", "local/index.db", "docs/internal.md", "docs/PILOT_ALPHA2.md",
                     "agent_history/leak.py",
                     "examples/private.jsonl", "tests/private.jsonl.example"):
            extra = copy / path
            extra.parent.mkdir(parents=True, exist_ok=True)
            extra.write_text("not for release")
        other = self.work / "再打包"
        rebuilt = self.package(copy, other)
        self.assertEqual(rebuilt.returncode, 0, rebuilt.stderr)
        self.assertEqual((other / archive.name).read_bytes(), archive.read_bytes())

    def test_existing_directory_is_never_reused(self):
        sentinel = self.work / f"{NAME}.zip"
        sentinel.write_bytes(b"previous")
        result = self.package(ROOT, self.work)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.work.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"previous")

    def test_unsafe_source_does_not_publish_a_partial_zip(self):
        published = self.work / "published"
        first = self.package(ROOT, published)
        self.assertEqual(first.returncode, 0, first.stderr)
        with ZipFile(published / f"{NAME}.zip") as files:
            files.extractall(self.work)
        copy = self.work / NAME
        readme = copy / "README.md"
        output = self.work / "other"
        readme.write_text(f"local artifact in {copy}/local/private")
        self.assertNotEqual(self.package(copy, output).returncode, 0)
        self.assertFalse(output.exists())
        readme.unlink()
        readme.symlink_to(ROOT / "README.md")
        self.assertNotEqual(self.package(copy, output).returncode, 0)
        self.assertFalse(output.exists())
