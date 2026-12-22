"""Save two synthetic deliveries, move only the archive, then recover both."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
REF = "work/课件.txt"
VERSIONS = (
    ("玻璃杯", "水位实验 · 第一版\n用透明玻璃杯装水，标出水位线。\n"),
    ("绿色", "水位实验 · 第二版\n绿色封面\n观察水位变化并记录。\n"),
)
SECOND_TURN = """\
{"type":"event_msg","payload":{"type":"task_started","turn_id":"turn-2"}}
{"type":"event_msg","payload":{"type":"user_message","message":"请把封面改成绿色。"}}
{"type":"event_msg","payload":{"type":"agent_message","phase":"final_answer","message":"已改为绿色。[第二版](work/课件.txt)"}}
{"type":"event_msg","payload":{"type":"task_complete","turn_id":"turn-2"}}
"""


def delivery(*args: str | Path, transcript: str = "") -> str:
    result = subprocess.run(
        [sys.executable, "-B", "-m", "agent_history.delivery", *args],
        cwd=ROOT, input=transcript, encoding="utf-8", stdout=subprocess.PIPE,
    )
    if result.returncode:
        raise SystemExit(result.returncode)
    return result.stdout


def demo(destination: Path) -> None:
    try:
        destination.mkdir(mode=0o700)
    except FileExistsError:
        raise SystemExit("演示目录已存在，请指定一个新目录。") from None

    destination = destination.resolve(strict=True)
    archive = destination / "library"
    with TemporaryDirectory() as tmp:
        old = Path(tmp).resolve()
        workspace = old / "workspace"
        original = workspace / REF
        original.parent.mkdir(parents=True)
        first = (ROOT / "examples/codex.jsonl.example").read_text(encoding="utf-8")
        transcripts = (first, first.rstrip("\n") + "\n" + SECOND_TURN)
        for n, (_, text) in enumerate(VERSIONS, 1):
            original.write_bytes(text.encode("utf-8"))
            delivery(
                "save", old / "library", "--source", "codex", "--turn", f"turn-{n}",
                "--root", workspace, "--ref", REF, transcript=transcripts[n - 1],
            )

        cached = delivery("search", old / "library", "玻璃杯")
        (old / "search-cache.json").write_text(cached, encoding="utf-8")
        shutil.copytree(old / "library", archive)

    print("已覆盖同名课件，只迁移了交付库。临时旧工作区和查询缓存已移除。")
    for n, (query, expected) in enumerate(VERSIONS, 1):
        hits = json.loads(delivery("search", archive, query))
        if len(hits) != 1 or hits[0]["turn_id"] != f"turn-{n}" or hits[0]["status"] != "saved":
            raise SystemExit(f"未能通过“{query}”唯一定位第 {n} 版。")
        hit = hits[0]
        output = destination / f"课件-v{n}.txt"
        delivery("restore", archive, hit["delivery_id"], output)
        if output.read_bytes() != expected.encode("utf-8"):
            raise SystemExit(f"第 {n} 版的恢复内容与原件不同。")
        print(f"\n搜索“{query}” → {hit['source']} / {hit['turn_id']}")
        print(f"问　{hit['question']}\n答　{hit['answer']}")
        print(f"第 {n} 版已逐字节核对　{output}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("用法　python3 -IB examples/delivery_demo.py <全新目录>")
    demo(Path(sys.argv[1]))
