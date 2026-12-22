"""Rebuild a sessionwiki index from five synthetic sessions and recover deliveries."""

import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.delivery import restore_delivery, save_delivery
from agent_history.search import session_index
from agent_history.sessions import Source, parse_session
from benchmarks.fixture import create, session_id

RECORDS: dict[str, Source] = {
    "glass": "codex", "claude": "claude_code", "poster": "codex",
    "event": "codex", "orphan": "codex",
}
GLASS = "水位实验 · 用透明玻璃杯标出水位线。\n"
GREEN = "水位实验 · 绿色封面\n"


def demo(executable: Path, destination: Path) -> None:
    try:
        destination.mkdir(mode=0o700)
    except FileExistsError:
        raise SystemExit("演示目录已存在，请指定一个新目录。") from None
    destination = destination.resolve(strict=True)
    archive = destination / "library"
    records = destination / "records"
    records.mkdir()

    with TemporaryDirectory() as tmp:
        old = Path(tmp).resolve()
        create(old / "samples")
        work = old / "samples/first"
        logs = {name: next(work.rglob(f"*{session_id(n)}.jsonl"))
                for n, name in enumerate(RECORDS, 1)}

        def save(name: str, turn: str, ref: str, library: str = "library") -> None:
            session = parse_session(RECORDS[name], logs[name].read_text(encoding="utf-8"))
            save_delivery(old / library, session, turn_id=turn, root=work, ref=ref)

        (work / "work/课件.txt").write_bytes(GLASS.encode())
        save("glass", "turn-1", "work/课件.txt")
        (work / "work/绿色 课件.txt").write_bytes(GREEN.encode())
        save("claude", "q1", "work/绿色 课件.txt")
        save("poster", "poster-1", "work/海报.txt")
        shutil.copytree(old / "samples/delta", work, dirs_exist_ok=True)
        save("poster", "poster-2", "work/海报.txt")
        save("poster", "poster-2", "work/海报.txt", "late")

        inputs = [(source, logs[name]) for name, source in RECORDS.items()]
        with session_index(executable, inputs) as index:
            previous = index.short_ids.copy()
            missed, = index.search("制作海报初版。", old / "late")
            first, = missed["files"]
            if (first["status"] != "missing" or first["reason"] != "not_captured"
                    or first["delivery_id"] is not None):
                raise SystemExit("晚保存时错误关联了原版。")
            print("覆盖后才开始保存的对照组只能找到初版问答，原版文件缺失。")

        for name, path in logs.items():
            shutil.copyfile(path, records / f"{name}.jsonl")
        shutil.copytree(old / "library", archive)

    inputs = [(source, records / f"{name}.jsonl") for name, source in RECORDS.items()]
    with session_index(executable, inputs) as index:
        if (len(previous) != 5 or previous.keys() != index.short_ids.keys()
                or any(previous[key] == index.short_ids[key] for key in previous)):
            raise SystemExit("未能确认五份会话的原生 ID 保持不变且短 ID 均已改变。")
        print("已移除旧工作区和索引。用五份会话重建索引后，五个短 ID 全部改变。")
        event, = index.search("单轨提问", archive)
        orphan, = index.search("孤立答复", archive)
        if event["answer"] != "单轨回答" or "missing_question" not in orphan["issues"]:
            raise SystemExit("事件提问或缺题答复的解析与预期不符。")

        for query, source, turn, name, expected in (
            ("制作海报初版。", "codex", "poster-1", "海报-v1.txt", "白帆-7351\n"),
            ("修改海报，覆盖原文件。", "codex", "poster-2", "海报-v2.txt", "蓝帆-9428\n"),
            ("为什么换成玻璃杯？", "codex", "turn-1", "课件-玻璃杯.txt", GLASS),
            ("封面改成绿色", "claude_code", "q1", "课件-绿色.txt", GREEN),
        ):
            hit, = index.search(query, archive)
            file, = hit["files"]
            delivery_id = file["delivery_id"]
            if (hit["source"] != source or hit["turn_id"] != turn
                    or query not in (hit["question"] or "") or file["status"] != "saved"
                    or not delivery_id):
                raise SystemExit(f"“{query}”没有定位到预期的交付轮次。")
            if turn == "turn-1" and (hit["answer"] or "").count("方便看清水位。") != 1:
                raise SystemExit("重复记录的回答应当只显示一次。")
            output = destination / name
            restore_delivery(archive, delivery_id, output)
            if output.read_bytes() != expected.encode():
                raise SystemExit(f"{name} 与交付时内容不符。")
            print(f"\n搜索“{query}” → {source} / {turn}")
            print(f"问　{hit['question']}\n答　{hit['answer']}")
            print(f"已恢复并逐字节核对　{output}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("用法　python3 -IB examples/search_demo.py <sessionwiki 程序路径> <全新目录>")
    try:
        demo(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, OSError) as error:
        raise SystemExit(str(error)) from None
