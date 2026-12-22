"""Find literal quotes in supplied transcripts using a disposable sessionwiki index."""

import argparse
import json
import subprocess
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict
from uuid import UUID

from ._storage import directory, read_file
from .delivery import TurnFile, deliveries_for_turn, restore_delivery
from .sessions import ParsedTurn, Session, Source, parse_session

Key = tuple[Source, str]
TOOLS: dict[Source, str] = {"codex": "codex", "claude_code": "claude-code"}
SOURCES = {tool: source for source, tool in TOOLS.items()}


class Match(TypedDict):
    source: Source
    session_id: str
    turn_id: str
    question: str | None
    answer: str | None
    issues: list[str]
    files: list[TurnFile]


def _contains(turn: ParsedTurn, query: str) -> bool:
    return query in (turn["question"] or "") or query in (turn["answer"] or "")


def matching_turns(session: Session, query: str, archive: Path | None) -> Iterator[Match]:
    """Verify the complete quote against each original question or final reply."""
    for turn in session["turns"]:
        if _contains(turn, query):
            yield {
                "source": session["source"], "session_id": session["session_id"],
                "turn_id": turn["id"], "question": turn["question"],
                "answer": turn["answer"], "issues": turn["issues"],
                "files": deliveries_for_turn(archive, session, turn),
            }


def restore_match(hit: Match, archive: Path, output: Path) -> None:
    """Pin both the transcript and the digest-bearing filename across the two reads."""
    if len(hit["files"]) != 1:
        raise ValueError("请指定只关联一份文件的问答")
    file = hit["files"][0]
    if not file["delivery_id"]:
        raise ValueError(f"无法恢复该副本 ({file['reason']})")
    expected = hit["question"], hit["answer"], file["saved_path"]
    restore_delivery(archive, file["delivery_id"], output, expected=expected)


class SessionIndex:
    def __init__(self, executable: Path, home: Path, sessions: dict[Key, Session]):
        self._binary = executable
        self._home = home
        self._sessions = sessions
        for source in sorted({key[0] for key in sessions}):
            self._run("sync", "--tool", TOOLS[source])
        self.short_ids = self._rows("list")
        if self.short_ids.keys() != sessions.keys():
            raise ValueError("sessionwiki did not index every supplied session")

    def _run(self, command: str, *args: str) -> bytes:
        home = self._home
        env = {
            "HOME": str(home), "CODEX_HOME": str(home / ".codex"),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "XDG_DATA_HOME": str(home / "data"), "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_CACHE_HOME": str(home / "cache"), "TMPDIR": str(home),
            "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8",
        }
        try:
            return subprocess.run(
                [self._binary, command, *args], cwd=home, env=env, stdin=subprocess.DEVNULL,
                capture_output=True, check=True, timeout=60,
            ).stdout
        except subprocess.CalledProcessError as error:
            raise ValueError(f"sessionwiki {command} failed (exit {error.returncode})") from None
        except subprocess.TimeoutExpired:
            raise ValueError(f"sessionwiki {command} timed out") from None

    def _rows(self, command: str, *args: str) -> dict[Key, str]:
        # Ask for one extra row to detect unexpected inputs, beyond CLI defaults.
        output = self._run(command, "--json", "--no-sync", "--limit",
                           str(len(self._sessions) + 1), *args)
        rows = json.loads(output)
        if not isinstance(rows, list):
            raise ValueError("expected a sessionwiki JSON array")
        result: dict[Key, str] = {}
        for row in rows:
            if not isinstance(row, dict) or not all(
                isinstance(row.get(field), str) and row[field] for field in ("id", "native_id", "tool")
            ):
                raise ValueError("missing sessionwiki identifiers")
            source = SOURCES.get(row["tool"])
            if source is None or (source, row["native_id"]) not in self._sessions:
                raise ValueError("unexpected sessionwiki source or session ID")
            key = (source, row["native_id"])
            if key in result and result[key] != row["id"]:
                raise ValueError("conflicting sessionwiki identifiers")
            result[key] = row["id"]
        return result

    def search(self, query: str, archive: Path) -> list[Match]:
        if not query.strip():
            raise ValueError("provide a non-empty quote")
        # The index can split a multi-block answer across messages. Search one
        # line, then verify the entire quote against our joined transcript.
        needle = max((line.strip() for line in query.splitlines()), key=len)
        candidates = self._rows("search", "--role", "user,assistant", "--", needle)
        matches: list[Match] = []
        for key, short_id in candidates.items():
            if self.short_ids[key] != short_id:
                raise ValueError("sessionwiki index changed during search")
            matches.extend(matching_turns(self._sessions[key], query, archive))
        return matches

    def restore(self, query: str, archive: Path, output: Path) -> Match:
        """An incomplete candidate list must never choose between matching turns."""
        hits = self.search(query, archive)
        if len(hits) != 1 or len(hits[0]["files"]) != 1:
            raise ValueError("restore requires exactly one matching turn and one assistant link")
        count = sum(_contains(turn, query) for session in self._sessions.values()
                    for turn in session["turns"])
        if count != 1:
            raise ValueError("quote is not unique in the supplied records, narrow the selection")
        restore_match(hits[0], archive, output)
        return hits[0]


@contextmanager
def session_index(executable: Path, inputs: Iterable[tuple[Source, Path]]) -> Iterator[SessionIndex]:
    """Index only named files. Keep the parse and the indexed bytes from the same read."""
    binary = executable.resolve(strict=True)
    with TemporaryDirectory(prefix="agent-history-") as tmp:
        home = Path(tmp).resolve()
        sessions: dict[Key, Session] = {}
        for source, path in inputs:
            with directory(path.parent) as folder:
                raw = read_file(folder, path.name)
            session = parse_session(source, raw.decode("utf-8"))
            native = session["session_id"]
            # sessionwiki infers native IDs from client filenames. Never use a raw path from a log.
            if str(UUID(native)) != native:
                raise ValueError("expected a canonical session UUID")
            key = (source, native)
            if key in sessions:
                raise ValueError("duplicate source and session ID")
            sessions[key] = session
            if source == "codex":
                target = home / ".codex/sessions" / f"rollout-{native}.jsonl"
            else:
                target = home / ".claude/projects/-selected" / f"{native}.jsonl"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        if not sessions:
            raise ValueError("supply at least one session file")
        yield SessionIndex(binary, home, sessions)


def main() -> None:
    parser = argparse.ArgumentParser(description="Find a quote and its verified delivery")
    parser.add_argument("query", help="Literal text from a question or final answer")
    parser.add_argument("--sessionwiki", type=Path, required=True, help="Trusted sessionwiki executable")
    parser.add_argument("--archive", type=Path, required=True, help="Local delivery library")
    parser.add_argument("--codex", action="append", type=Path, default=[], help="One Codex JSONL file")
    parser.add_argument("--claude-code", action="append", type=Path, default=[],
                        help="One Claude Code JSONL file")
    parser.add_argument("--restore", type=Path, help="Write a unique verified match to a new file")
    args = parser.parse_args()
    inputs: list[tuple[Source, Path]] = [("codex", path) for path in args.codex]
    inputs.extend(("claude_code", path) for path in args.claude_code)
    try:
        with session_index(args.sessionwiki, inputs) as index:
            if args.restore:
                hits = [index.restore(args.query, args.archive, args.restore)]
            else:
                hits = index.search(args.query, args.archive)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(hits, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
