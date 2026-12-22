"""Create disposable, synthetic agent homes. Never pass a real client directory."""

import json
import shutil
import sys
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def example(source: str) -> list[dict]:
    raw = (EXAMPLES / f"{source}.jsonl.example").read_text(encoding="utf-8")
    return [json.loads(line) for line in raw.splitlines()]


def session_id(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def write_session(root: Path, n: int, rows: list[dict]) -> None:
    date = "2026-01-15"
    clock = f"12:{n:02d}"
    if n == 2:
        path = root / ".claude/projects/-synthetic" / f"{session_id(n)}.jsonl"
    else:
        folder = root / ".codex/sessions/2026/01/15"
        path = folder / f"rollout-{date}T{clock.replace(':', '-')}-00-{session_id(n)}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        for offset, row in enumerate(rows):
            timestamp = f"{date}T{clock}:{offset:02d}.000Z"
            if row["type"] == "session_meta":
                row["payload"].update(id=session_id(n), timestamp=timestamp, cwd=".")
            if n == 2:
                row["cwd"] = "."
            record = {"timestamp": timestamp, **row}
            print(json.dumps(record, ensure_ascii=False, separators=(",", ":")), file=stream)


def event(kind: str, **fields) -> dict:
    return {"type": "event_msg", "payload": {"type": kind, **fields}}


def message(role: str, text: str) -> dict:
    kind = "input_text" if role == "user" else "output_text"
    payload = {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}
    if role == "assistant":
        payload["phase"] = "final_answer"
    return {"type": "response_item", "payload": payload}


def poster_turn(n: int) -> list[dict]:
    turn_id = f"poster-{n}"
    prompt = "制作海报初版。" if n == 1 else "修改海报，覆盖原文件。"
    answer = f"交付第{n}版。[海报](work/海报.txt)"
    rows = [event("task_started", turn_id=turn_id), message("user", prompt)]
    if n == 1:
        # A tool-recorded edit is a positive control for file tracing. The poster
        # itself only appears as a link, and its bytes never occur in the log.
        rows.extend([
            {"type": "response_item", "payload": {
                "type": "custom_tool_call", "name": "apply_patch", "call_id": "edit1",
                "input": "*** Begin Patch\n*** Add File: work/说明.txt\n+说明\n*** End Patch",
            }},
            {"type": "response_item", "payload": {
                "type": "custom_tool_call_output", "call_id": "edit1",
                "output": "Success. Updated the following files:\nA work/说明.txt\n",
            }},
        ])
    return rows + [message("assistant", answer), event("task_complete", turn_id=turn_id)]


def create(dest: Path) -> None:
    dest.mkdir(mode=0o700, exist_ok=False)
    first, delta, fresh = (dest / name for name in ("first", "delta", "fresh"))
    meta = {"type": "session_meta", "payload": {}}
    write_session(first, 1, example("codex"))
    write_session(first, 2, example("claude_code"))
    write_session(first, 3, [meta, *poster_turn(1)])
    write_session(first, 4, [
        meta, event("task_started", turn_id="event-only"),
        event("user_message", message="单轨提问"), message("assistant", "单轨回答"),
        event("task_complete", turn_id="event-only"),
    ])
    write_session(first, 5, [
        meta, event("task_started", turn_id="orphan"), message("assistant", "孤立答复"),
        event("task_complete", turn_id="orphan"),
    ])
    write_session(delta, 3, [meta, *poster_turn(1), *poster_turn(2)])
    for folder, contents in ((first, "白帆-7351\n"), (delta, "蓝帆-9428\n")):
        (folder / "work").mkdir()
        (folder / "work/海报.txt").write_text(contents, encoding="utf-8", newline="\n")
    (first / "work/说明.txt").write_text("说明\n", encoding="utf-8", newline="\n")
    shutil.copytree(first, fresh)
    shutil.copytree(delta, fresh, dirs_exist_ok=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 -IB benchmarks/fixture.py NEW_DIRECTORY")
    create(Path(sys.argv[1]))
