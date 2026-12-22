"""Sync two synthetic client directories and recover two versions of a poster."""

import shlex
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.catalog import SyncReport, search, sync
from agent_history.delivery import save_delivery
from agent_history.sessions import Source, parse_session
from benchmarks.fixture import create, session_id


def demo(destination: Path) -> None:
    try:
        create(destination)
    except FileExistsError:
        raise SystemExit("演示目录已存在，请指定一个新目录。") from None
    destination = destination.resolve(strict=True)
    work = destination / "first"
    delta = destination / "delta"
    index = destination / "index"
    archive = destination / "library"
    roots: list[tuple[Source, Path]] = [
        ("codex", work / ".codex/sessions"),
        ("claude_code", work / ".claude/projects"),
    ]
    log, = work.rglob(f"*{session_id(3)}.jsonl")
    ref = "work/海报.txt"

    def save(turn: str) -> None:
        session = parse_session("codex", log.read_text(encoding="utf-8"))
        save_delivery(archive, session, turn_id=turn, root=work, ref=ref)

    def check(label: str, result: SyncReport, parsed: int, turns: int) -> None:
        if (result["sessions"], result["parsed"], result["turns"]) != (5, parsed, turns):
            raise SystemExit(f"{label}统计与预期不符，实际为 {result}")
        print(f"{label}　共 {result['sessions']} 个会话、{result['turns']} 轮问答，"
              f"本次解析 {result['parsed']} 个文件。")

    save("poster-1")
    check("首次同步", sync(index, roots), 5, 5)
    update = (delta / log.relative_to(work)).read_bytes()
    original = log.read_bytes()
    if not update.startswith(original):
        raise SystemExit("合成增量与首轮记录不一致。")
    with log.open("ab") as stream:
        stream.write(update[len(original):])
    shutil.copyfile(delta / ref, work / ref)
    save("poster-2")
    check("追加一轮", sync(index, []), 1, 6)
    check("重复同步", sync(index, []), 0, 6)
    before = search(index, "海报.txt", archive)
    if len(before) != 2:
        raise SystemExit("同一链接应准确找到两轮交付。")
    check("重建索引", sync(index, [], rebuild=True), 5, 6)
    if search(index, "海报.txt", archive) != before:
        raise SystemExit("重建前后两轮交付的查询结果不一致。")

    claude, = search(index, "封面改成绿色")
    if claude["source"] != "claude_code" or claude["turn_id"] != "q1":
        raise SystemExit("未能定位 Claude Code 的绿色封面提问。")
    print(f"Claude Code · {claude['turn_id']}　{claude['question']}")
    for n, (quote, expected) in enumerate((
        ("制作海报初版。", "白帆-7351\n"),
        ("修改海报，覆盖原文件。", "蓝帆-9428\n"),
    ), 1):
        target = destination / f"海报-v{n}.txt"
        hit, = search(index, quote, archive, restore=target)
        if (hit["source"] != "codex" or hit["turn_id"] != f"poster-{n}"
                or target.read_bytes() != expected.encode()):
            raise SystemExit(f"第 {n} 版海报的来源或内容与交付时不符。")
        print(f"Codex · {hit['turn_id']}　{quote} → 已恢复并核对 {target}")

    print("\n在仓库根目录运行以下命令，可一起查看两轮交付。")
    print(shlex.join(["python3", "-B", "-m", "agent_history", "搜索",
                      str(index), "海报.txt", "--archive", str(archive)]))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("用法　python3 -IB examples/catalog_demo.py <全新目录>")
    try:
        demo(Path(sys.argv[1]))
    except (ValueError, OSError, sqlite3.Error) as error:
        raise SystemExit(str(error)) from None
