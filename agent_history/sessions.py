"""Read one ordinary conversation from a caller-supplied JSONL stream."""

import argparse
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from io import StringIO
from typing import Any, Literal, TypedDict

Source = Literal["codex", "claude_code"]
Role = Literal["user", "assistant"]
Record = dict[str, Any]


class MixedSessionError(ValueError):
    """One file contains more than one native session ID."""


class Reference(TypedDict):
    role: Role
    ref: str


class ParsedTurn(TypedDict):
    id: str
    question: str | None
    answer: str | None
    references: list[Reference]
    issues: list[str]


class Session(TypedDict):
    source: Source
    session_id: str
    turns: list[ParsedTurn]


# Preserve link destinations verbatim. Never resolve or fetch a target here.
_LINK = re.compile(r"\[[^\[\]\n]*\]\((?:<([^<>\n]+)>|([^()\s]+))\)")


def _references(role: Role, text: str | None) -> list[Reference]:
    refs: list[Reference] = []
    for link in _LINK.finditer(text or ""):
        ref = link[1] or link[2]
        if not ref.lower().startswith(("https://", "http://", "#")):
            refs.append({"role": role, "ref": ref})
    return refs


def delivery_links(answer: str) -> set[str]:
    """Exclude example code and escaped Markdown from automatic file selection."""
    visible = []
    fence = ""
    for line in answer.splitlines():
        stripped = line.strip()
        if fence:
            if stripped.startswith(fence) and not stripped.rstrip(fence[0]):
                fence = ""
            continue
        marker = re.match(r"`{3,}|~{3,}", stripped)
        if marker:
            fence = marker[0]
        elif not line.startswith(("    ", "\t")):
            visible.append(line)
    text = re.sub(r"(?s)(`+).*?\1|<!--.*?-->|\\\[", " ", "\n".join(visible))
    return {item["ref"] for item in _references("assistant", text)}


@dataclass
class _Turn:
    id: str
    question: str | None = None
    answer: str | None = None
    cwd: str | None = None
    completed: bool = False

    def render(self) -> ParsedTurn:
        issues = []
        if self.question is None:
            issues.append("missing_question")
        if self.answer is None:
            issues.append("missing_answer")
        return {
            "id": self.id,
            "question": self.question,
            "answer": self.answer,
            "references": _references("user", self.question) + _references("assistant", self.answer),
            "issues": issues,
        }


def _text(content: Any, kind: str) -> str | None:
    if isinstance(content, list):
        content = "\n".join(
            block["text"] for block in content
            if isinstance(block, dict) and block.get("type") == kind
            and isinstance(block.get("text"), str)
        )
    return content if isinstance(content, str) and content.strip() else None


def _turn_id(value: object, line: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"line {line}: invalid turn identifier")
    return value


class _Transcript:
    def __init__(self) -> None:
        self.session_id: str | None = None
        self.turns: list[_Turn] = []

    def identify(self, value: Any, line: int) -> None:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"line {line}: missing session ID")
        if self.session_id is not None and value != self.session_id:
            raise MixedSessionError(f"line {line}: mixed session IDs")
        self.session_id = value


def _context(text: str) -> bool:
    stripped = text.strip().lower()
    if stripped.startswith(("# agents.md instructions", "<instructions>")):
        _, closing, rest = stripped.partition("</instructions>")
        if not closing:
            return False
        stripped = rest.strip()
        if not stripped:
            return True
    return any(
        stripped.startswith(f"<{tag}>") and stripped.endswith(f"</{tag}>")
        for tag in ("environment_context", "user_instructions", "turn_context",
                    "turn_aborted", "user_shell_command", "subagent_notification")
    )


@dataclass
class _CodexTurn(_Turn):
    provisional: bool = False
    question_sources: set[str] = field(default_factory=set)
    final: bool = False
    progress: set[str] = field(default_factory=set)
    response: str | None = None
    event_text: str | None = None
    mirrored: bool = False

    def starts_next(self, native_id: str | None, channel: str, question: str | None) -> bool:
        if native_id and not self.provisional:
            return native_id != self.id
        if channel in ("turn_started", "task_started"):
            return True
        if not question:
            return False
        # Without a native boundary, pair each question representation only once.
        return (
            self.answer is not None
            or channel in self.question_sources
            or (
                self.provisional and self.question is not None
                and self.question.strip() != question.strip()
            )
        )

    def reply(self, text: str, phase: str | None, channel: str) -> None:
        # An unphased event may mirror a phased response in either order.
        if phase == "final_answer":
            self.answer = text
            self.final = True
            self.completed = True
        elif phase:
            self.progress.add(text)
            if not self.final and self.answer == text:
                self.answer = None
        elif not self.final and text not in self.progress:
            # An event without a corresponding response can trail a complete pair.
            # Keep tracking events in case the next pair arrives event first.
            if channel == "response_item":
                self.response = text
                self.mirrored = self.event_text == text
            elif channel in ("item_completed", "agent_message"):
                self.event_text = text
                if self.mirrored and self.answer:
                    return
                self.mirrored = self.response == text
            self.answer = text


def _codex(records: Iterable[tuple[int, Record]]) -> _Transcript:
    transcript = _Transcript()
    cwd = None
    turn = None
    for line, row in records:
        kind = row.get("type")
        if kind not in ("session_meta", "event_msg", "turn_context", "response_item"):
            continue
        data = row.get("payload")
        if not isinstance(data, dict):
            raise ValueError(f"line {line}: invalid Codex payload")
        if kind in ("session_meta", "turn_context") and isinstance(data.get("cwd"), str):
            cwd = data["cwd"]
        if kind == "session_meta":
            transcript.identify(data.get("id"), line)
            continue

        event = data.get("type") if kind == "event_msg" else None
        start = kind == "turn_context" or event in ("task_started", "turn_started")
        end = event in ("task_complete", "turn_complete", "turn_aborted")
        phase = data.get("phase")
        if event in ("user_message", "agent_message"):
            role = "user" if event == "user_message" else "assistant"
            text = _text(data.get("message"), "text")
        elif event == "item_completed":
            item = data.get("item")
            if not isinstance(item, dict):
                raise ValueError(f"line {line}: invalid Codex item")
            if item.get("type") not in ("UserMessage", "AgentMessage"):
                continue
            role = "user" if item["type"] == "UserMessage" else "assistant"
            text = _text(item.get("content"), "text" if role == "user" else "Text")
            phase = item.get("phase")
        elif kind == "response_item" and data.get("type") == "message":
            role = data.get("role")
            if role not in ("user", "assistant"):
                continue
            text = _text(data.get("content"), "input_text" if role == "user" else "output_text")
            if role == "user" and text and _context(text):
                continue
        elif kind == "response_item" and data.get("type") in ("function_call", "custom_tool_call"):
            if turn and not turn.final and turn.answer:
                turn.progress.add(turn.answer)
                turn.answer = None
            continue
        elif start or end:
            role = None
            text = _text(data.get("last_agent_message"), "output_text")
        else:
            continue

        native_id = _turn_id(data.get("turn_id"), line)
        if not text and not start and not end:
            continue
        if turn is None and end and (
            not text or (transcript.turns and native_id == transcript.turns[-1].id)
        ):
            continue
        channel = event or kind
        question = text if role == "user" else None
        if turn is None or turn.starts_next(native_id, channel, question):
            turn = _CodexTurn(native_id or f"line:{line}", cwd=cwd, provisional=not native_id)
            transcript.turns.append(turn)
        elif turn.provisional and native_id:
            turn.id = native_id
            turn.provisional = False
        if kind == "turn_context":
            turn.cwd = cwd
        if end:
            turn.completed = event != "turn_aborted"
            if event == "turn_aborted" and not turn.final:
                turn.answer = None
            elif text:
                turn.reply(text, None, channel)
            turn = None
        elif role == "user" and text:
            if not turn.question or event == "user_message":
                turn.question = text
            turn.question_sources.add(channel)
        elif role == "assistant" and text:
            turn.reply(text, phase, channel)
    return transcript


@dataclass
class _ClaudeTurn(_Turn):
    response_id: str | None = None
    last_line: int = 0


_INTERRUPTIONS = {"[Request interrupted by user]", "[Request interrupted by user for tool use]"}


def _claude(records: Iterable[tuple[int, Record]]) -> _Transcript:
    transcript = _Transcript()
    owners: dict[str, _ClaudeTurn | None] = {}
    turns: list[_ClaudeTurn] = []
    latest: _ClaudeTurn | None = None
    for line, row in records:
        # Follow the branch across progress, metadata, tool and interruption nodes.
        # Use file order only for older records without a parent field.
        turn = latest
        if "parentUuid" in row:
            parent = row["parentUuid"]
            turn = owners.get(parent) if isinstance(parent, str) else None
        uuid = row.get("uuid")
        if isinstance(uuid, str):
            owners[uuid] = turn
        role = row.get("type")
        if role not in ("user", "assistant"):
            continue
        if any(row.get(flag) for flag in ("isMeta", "isSidechain", "isCompactSummary", "teamName")):
            continue
        transcript.identify(row.get("sessionId"), line)
        message = row.get("message")
        if not isinstance(message, dict) or message.get("role", role) != role:
            raise ValueError(f"line {line}: invalid Claude Code message")
        content = message.get("content")
        tool_step = isinstance(content, list) and any(
            isinstance(block, dict) and block.get("type") in ("tool_use", "tool_result")
            for block in content
        )
        text = _text(content, "text")
        notice = text.strip() if role == "user" and text else ""
        if notice.startswith("<task-notification>") and notice.endswith("</task-notification>"):
            continue
        stop = message.get("stop_reason")
        if tool_step or notice in _INTERRUPTIONS or stop not in (None, "end_turn", "stop_sequence"):
            if turn and not turn.completed:
                turn.answer = None
                turn.response_id = None
            continue
        if not text:
            continue
        same_response = (
            turn is not None and turn.response_id is not None and message.get("id") == turn.response_id
        )
        if role == "user" or not turn or (turn.completed and not same_response):
            turn = _ClaudeTurn(_turn_id(uuid, line) or f"line:{line}")
            turns.append(turn)
        turn.last_line = line
        if isinstance(row.get("cwd"), str):
            turn.cwd = row["cwd"]
        if isinstance(uuid, str):
            owners[uuid] = turn
        latest = turn
        if role == "user":
            turn.question = text
        else:
            # Claude may write one assistant record per block of a single reply.
            if same_response and turn.answer:
                turn.answer += "\n" + text
            else:
                turn.answer = text
            turn.response_id = message.get("id")
            turn.completed = turn.completed or stop is not None
    # A later question can finish first. Only the last visible turn may capture a file.
    transcript.turns.extend(sorted(turns, key=lambda t: t.last_line))
    return transcript


def _records(lines: Iterable[str]) -> Iterable[tuple[int, Record]]:
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"line {number}: invalid JSON at column {error.colno}") from None
        if not isinstance(row, dict) or not isinstance(row.get("type"), str):
            raise ValueError(f"line {number}: expected a record with a type")
        yield number, row


def parse_session(source: Source, lines: Iterable[str]) -> Session:
    """Parse one session from JSONL text or an iterable of lines, without file access."""
    return parse_with_context(source, lines)[0]


def parse_with_context(source: Source, lines: Iterable[str]) -> tuple[Session, str | None, bool]:
    """Return last-turn workspace and completion evidence outside the portable index."""
    records = _records(StringIO(lines) if isinstance(lines, str) else lines)
    if source == "codex":
        transcript = _codex(records)
    elif source == "claude_code":
        transcript = _claude(records)
    else:
        raise ValueError("unsupported source")
    if transcript.session_id is None:
        raise ValueError("missing session ID")
    last = transcript.turns[-1] if transcript.turns else None
    return {
        "source": source,
        "session_id": transcript.session_id,
        "turns": [turn.render() for turn in transcript.turns],
    }, last.cwd if last else None, bool(last and last.completed)


def main() -> None:
    parser = argparse.ArgumentParser(description="Read one JSONL session from stdin.")
    parser.add_argument("source", choices=("codex", "claude_code"))
    args = parser.parse_args()
    try:
        result = parse_session(args.source, sys.stdin)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
