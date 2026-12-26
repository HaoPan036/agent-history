"""Build a deterministic, source-only Alpha ZIP without reading Git metadata."""

import hashlib
import os
import sys
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history import __version__
from agent_history._storage import directory, publish, read_file

NAME = f"agent-history-{__version__}"
# Exact paths only. Future files require an explicit release decision.
FILES = """
.gitignore
CHANGELOG.md
LICENSE
README.md
agent_history/__init__.py
agent_history/__main__.py
agent_history/_storage.py
agent_history/capture.py
agent_history/catalog.py
agent_history/delivery.py
agent_history/recovery.py
agent_history/search.py
agent_history/sessions.py
agent_history/skill.py
benchmarks/fixture.py
benchmarks/observations.json
docs/COMPARISON.md
docs/EVALUATION.md
docs/GUIDE.md
docs/PLAN.md
docs/SKILL.md
examples/catalog_demo.py
examples/claude_code.expected.json
examples/claude_code.jsonl.example
examples/codex.expected.json
examples/codex.jsonl.example
examples/delivery_demo.py
examples/recovery-cases.json
examples/search_demo.py
examples/skill_demo.py
skills/agent-history/SKILL.md
skills/agent-history/agents/openai.yaml
skills/agent-history/scripts/history.py
tests/live_sessionwiki.py
tests/test_capture.py
tests/test_catalog.py
tests/test_cli.py
tests/test_comparison.py
tests/test_delivery.py
tests/test_growth.py
tests/test_package_alpha.py
tests/test_recovery.py
tests/test_save_cli.py
tests/test_search.py
tests/test_sessions.py
tests/test_skill.py
tests/test_turn_files.py
tools/install_skill.py
tools/package_alpha.py
""".split()


def package(destination: Path) -> None:
    content = BytesIO()
    private_paths = (str(ROOT), str(Path.home()))
    with directory(ROOT) as root, ZipFile(content, "w") as archive:
        for name in FILES:
            text = read_file(root, name, independent=True).decode("utf-8")
            if name == "README.md":
                text = "".join(line for line in text.splitlines(keepends=True)
                               if not (line.startswith("|") and "](docs/HANDOFF" in line))
            if "\0" in text or any(path != "/" and path in text for path in private_paths):
                raise ValueError(f"请检查文件中的本机路径或二进制内容　{name}")
            # ZipInfo defaults to 1980-01-01 and uncompressed entries, with no uid or gid.
            entry = ZipInfo(f"{NAME}/{name}")
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, text.encode("utf-8"))

    data = content.getvalue()
    filename = f"{NAME}.zip"
    checksum = f"{hashlib.sha256(data).hexdigest()}  {filename}\n"
    with directory(destination.parent) as parent:
        os.mkdir(destination.name, mode=0o700, dir_fd=parent)
        with directory(Path(destination.name), parent=parent) as output:
            publish(output, filename, data)
            publish(output, f"{filename}.sha256", checksum.encode("ascii"))
    print(destination / filename)
    print(checksum, end="")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("用法　python3 -IB tools/package_alpha.py <全新目录>")
    try:
        package(Path(sys.argv[1]))
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
