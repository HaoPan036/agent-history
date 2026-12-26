"""Discover current deliveries in a bounded set of local session copies."""

import hashlib
import json
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ._storage import Stamp, directory, excluded, file_stamp, read_file
from .catalog import Root, transcript_files
from .delivery import Result, save_delivery
from .recovery import is_file_key
from .sessions import Session, Source, delivery_links, parse_session, parse_with_context


@dataclass(frozen=True)
class Candidate:
    source: Source
    session_id: str
    turn_id: str
    ref: str
    question: str
    log: Path
    digest: str
    stamp: Stamp | None
    problem: str | None
    pick: str

    def preview(self) -> dict[str, str | None]:
        return {"source": self.source, "session_id": self.session_id,
                "turn_id": self.turn_id, "ref": self.ref, "question": self.question,
                "problem": self.problem, "pick": self.pick if not self.problem else None}


def _defaults(root: Path) -> list[Root]:
    # Never fall back to a client's global history if the workspace is empty.
    folders: list[Root] = [("codex", root / "会话副本/codex"),
                           ("claude_code", root / "会话副本/claude")]
    if root != Path.home().resolve():
        folders.extend([("codex", root / ".codex/sessions"),
                        ("claude_code", root / ".claude/projects")])
    found = []
    for source, path in folders:
        try:
            with directory(path):
                found.append((source, path))
        except FileNotFoundError:
            continue
    if not found:
        raise ValueError("工作区未找到会话副本。请用 --codex 或 --claude-code 指定目录或 .jsonl 文件")
    return found


def _logs(path: Path) -> Iterator[tuple[Path, bytes]]:
    if path.suffix == ".jsonl":
        with directory(path.parent) as parent:
            yield path, read_file(parent, path.name, independent=True)
    else:
        with directory(path) as folder:
            for log, parent, _ in transcript_files(path, folder):
                yield log, read_file(parent, log.name, independent=True)


def inspect_delivery(folder: int, ref: str, root: Path, archive: Path) -> tuple[Stamp | None, str | None]:
    # A transcript is untrusted. Inspect metadata only until a candidate is selected.
    if (not is_file_key(ref) or not ref.isprintable()
            or any(part.startswith(".") for part in Path(ref).parts)
            or excluded(Path(ref)) or ref.lower().endswith((".jsonl", ".jsonl.zst"))
            or (root / ref).is_relative_to(archive)):
        return None, "自动保存不接受该路径"
    try:
        with directory(Path(ref).parent, parent=folder) as parent:
            info = os.stat(Path(ref).name, dir_fd=parent, follow_symlinks=False)
    except OSError:
        return None, "文件不存在或目录不可用"
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return None, "需要独立的普通文件"
    return file_stamp(info), None


def _refs(session: Session) -> list[str]:
    turns = session["turns"]
    if not turns or turns[-1]["issues"]:
        return []
    last = turns[-1]
    if last["id"].startswith("line:") or len({t["id"] for t in turns}) != len(turns):
        return []
    visible = delivery_links(last["answer"] or "")
    return list(dict.fromkeys(r["ref"] for r in last["references"]
                              if r["role"] == "assistant" and r["ref"] in visible))


def discover(root: Path, archive: Path, sources: list[Root],
             file: str | None = None) -> list[Candidate]:
    """Only the last visible turn of each session can refer to today's bytes."""
    found = []
    seen: dict[tuple[Source, str], str] = {}
    with directory(root) as folder:
        requested = root.absolute()
        root = root.resolve(strict=True)
        if archive.is_symlink():
            raise ValueError("交付库不能是符号链接")
        archive = archive.resolve()
        for source, path in sources or _defaults(root):
            for log, raw in _logs(path):
                try:
                    session, cwd, completed = parse_with_context(source, raw.decode())
                except UnicodeDecodeError:
                    raise ValueError(f"会话不是 UTF-8 文件：{log}") from None
                except ValueError as error:
                    raise ValueError(f"无法确认候选范围，请检查 {log} 或单独指定会话。{error}") from None
                key = (source, session["session_id"])
                digest = hashlib.sha256(raw).hexdigest()
                if key in seen:
                    if seen[key] != digest:
                        raise ValueError("同一来源的会话 ID 对应不同内容，请明确指定一份完整会话")
                    continue
                seen[key] = digest
                # A recorded path is a filter, never permission to open another root.
                if not completed or (cwd and cwd != "." and Path(cwd) not in (requested, root)):
                    continue
                for ref in _refs(session):
                    if file is not None and ref != file:
                        continue
                    last = session["turns"][-1]
                    stamp, problem = inspect_delivery(folder, ref, root, archive)
                    identity = [source, digest, str(root), str(archive), last["id"], ref, stamp]
                    pick = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:16]
                    found.append(Candidate(source, key[1], last["id"], ref,
                                           (last["question"] or "")[:72], log, digest,
                                           stamp, problem, pick))
    if not found:
        raise ValueError("没有匹配的交付。请检查工作区、最后一轮完整问答的原始编号和助手文件链接")
    return found


def capture(choice: Candidate, root: Path, archive: Path) -> Result:
    """Do not bind a stale answer or replaced file after the user spent time choosing."""
    if choice.problem or choice.stamp is None:
        raise ValueError(f"{choice.problem or '文件不可保存'}　{choice.ref}")
    with directory(choice.log.parent) as parent:
        data = read_file(parent, choice.log.name, independent=True)
    if hashlib.sha256(data).hexdigest() != choice.digest:
        raise ValueError("选择后会话已变化，请重新选择")
    return save_delivery(archive, parse_session(choice.source, data.decode()),
                         turn_id=choice.turn_id, root=root, ref=choice.ref,
                         expected=choice.stamp)
