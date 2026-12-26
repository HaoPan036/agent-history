"""Explicitly save a delivery and recover it from a portable local library."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict

from ._storage import Stamp, directory, publish, read_file
from .recovery import Turn, is_file_key, resolve_version
from .sessions import ParsedTurn, Session, Source, parse_session


class Entry(TypedDict):
    source: Source
    session_id: str
    turn_id: str
    ref: str
    question: str | None
    answer: str
    saved_path: str | None
    sha256: str | None
    evidence: str | None
    saved_at: str | None


class Result(Entry):
    delivery_id: str
    status: str
    reason: str | None


class TurnFile(TypedDict):
    ref: str
    status: str
    reason: str | None
    delivery_id: str | None
    saved_path: str | None


def _checksum(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _identity(entry: Entry) -> str:
    return _checksum([entry["source"], entry["session_id"], entry["turn_id"], entry["ref"]])


def _validate(key: str, entry: Entry) -> None:
    if not isinstance(entry, dict) or entry.keys() != Entry.__required_keys__:
        raise ValueError("invalid manifest entry")
    required = (entry["session_id"], entry["turn_id"], entry["answer"], entry["ref"])
    if (entry["source"] not in ("codex", "claude_code")
            or not all(isinstance(value, str) and value.strip() for value in required)
            or not isinstance(entry["question"], str | None)):
        raise ValueError("invalid delivery metadata")
    if key != _identity(entry) or not is_file_key(entry["ref"]):
        raise ValueError("invalid delivery identity")
    digest = entry["sha256"]
    if digest is None:
        if any(entry[k] is not None for k in ("saved_path", "evidence", "saved_at")):
            raise ValueError("incomplete delivery evidence")
    elif (not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
          or entry["saved_path"] != f"sha256-{digest}.blob"
          or entry["saved_path"] == entry["ref"] or entry["turn_id"].startswith("line:")
          or entry["evidence"] not in ("explicit_delivery", "hook_delivery")
          or not isinstance(entry["saved_at"], str) or not entry["saved_at"].strip()):
        raise ValueError("invalid delivery evidence")


def _read(folder: int) -> dict[str, Entry]:
    document = json.loads(read_file(folder, "manifest.json"))
    if not isinstance(document, dict) or document.get("schema") != 1:
        raise ValueError("unsupported delivery manifest")
    entries = document.get("deliveries")
    if not isinstance(entries, dict) or _checksum(entries) != document.get("manifest_sha256"):
        raise ValueError("invalid manifest checksum")
    for key, entry in entries.items():
        _validate(key, entry)
    return entries


def _verify(folder: int, key: str, entry: Entry) -> tuple[Result, bytes | None]:
    # Only verified bytes can become a bound copy. Restore those exact bytes.
    turn: Turn = {"id": entry["turn_id"], "ref": entry["ref"]}
    verified: dict[str, bytes] = {}
    reason = "not_captured"
    name = entry["saved_path"]
    if name:
        try:
            data = read_file(folder, name, independent=True)
        except FileNotFoundError:
            reason = "copy_missing"
        except (ValueError, OSError):
            return {**entry, "delivery_id": key, "status": "excluded",
                    "reason": "copy_unreadable", "saved_path": None}, None
        else:
            if hashlib.sha256(data).hexdigest() == entry["sha256"]:
                verified[name] = data
                turn["bound_copy"] = name
            else:
                reason = "checksum_mismatch"
    decision = resolve_version(turn, verified)
    path = decision["saved_path"]
    result: Result = {**entry, "delivery_id": key, "status": decision["status"],
                      "saved_path": path, "reason": None if path else reason}
    return result, verified[path] if path else None


def _mentions(turn: ParsedTurn, ref: str) -> bool:
    return any(r["role"] == "assistant" and r["ref"] == ref for r in turn["references"])


def _unbound(session: Session, turn: ParsedTurn, ref: str) -> Entry:
    return {
        "source": session["source"], "session_id": session["session_id"],
        "turn_id": turn["id"], "ref": ref, "question": turn["question"],
        "answer": turn["answer"] or "", "saved_path": None, "sha256": None,
        "evidence": None, "saved_at": None,
    }


def save_delivery(
    archive: Path, session: Session, *, turn_id: str, root: Path, ref: str,
    expected: Stamp | None = None, automatic: bool = False,
) -> Result:
    """Capture the explicitly selected file at the point of delivery."""
    turns = session["turns"]
    if not turns or turns[-1]["id"] != turn_id or turn_id.startswith("line:"):
        raise ValueError("select the current turn using its native ID")
    if len({t["id"] for t in turns}) != len(turns):
        raise ValueError("ambiguous turn IDs")
    if not turns[-1]["answer"] or not _mentions(turns[-1], ref):
        raise ValueError("file is not referenced in the current answer")
    with directory(root) as workspace:
        data = read_file(workspace, ref, independent=expected is not None, expected=expected)
    with directory(archive, create=True) as folder:
        fcntl.flock(folder, fcntl.LOCK_EX)
        return _capture(folder, session, ref, data, automatic)


def _capture(folder: int, session: Session, ref: str, data: bytes, automatic: bool) -> Result:
    digest = hashlib.sha256(data).hexdigest()
    turns = session["turns"]
    try:
        entries = _read(folder)
    except FileNotFoundError:
        if os.listdir(folder):
            raise ValueError("missing manifest in a non-empty library") from None
        entries = {}
    # Earlier mentions are searchable but cannot acquire today's bytes.
    for prior in turns[:-1]:
        if _mentions(prior, ref):
            old = _unbound(session, prior, ref)
            entries.setdefault(_identity(old), old)

    entry = _unbound(session, turns[-1], ref)
    key = _identity(entry)
    if key in entries:
        previous = entries[key]
        if (previous["sha256"] != digest or previous["answer"] != entry["answer"]
                or previous["question"] != entry["question"]):
            raise ValueError("cannot rebind a recorded or missed delivery")
        verified, _ = _verify(folder, key, previous)
        if verified["status"] != "saved":
            raise ValueError("stored delivery failed verification")
        return verified
    name = f"sha256-{digest}.blob"
    entry.update(sha256=digest, saved_path=name, evidence="hook_delivery" if automatic else "explicit_delivery",
                 saved_at=datetime.now(timezone.utc).isoformat())
    _validate(key, entry)
    entries[key] = entry
    try:
        publish(folder, name, data)
    except FileExistsError:
        if read_file(folder, name, independent=True) != data:
            raise ValueError("existing copy failed verification") from None
    document = {"schema": 1, "deliveries": entries, "manifest_sha256": _checksum(entries)}
    publish(folder, "manifest.json", json.dumps(document, ensure_ascii=False, indent=2).encode(),
            replace=True)
    return _verify(folder, key, entry)[0]


def search_deliveries(archive: Path, query: str) -> list[Result]:
    """Search the portable manifest directly, without a machine-local index."""
    with directory(archive) as folder:
        return [
            _verify(folder, key, entry)[0] for key, entry in _read(folder).items()
            if any(query in (text or "") for text in (entry["question"], entry["answer"], entry["ref"]))
        ]


def _excluded(ref: str, reason: str) -> TurnFile:
    return {"ref": ref, "status": "excluded", "reason": reason,
            "delivery_id": None, "saved_path": None}


def deliveries_for_turn(archive: Path | None, session: Session, turn: ParsedTurn) -> list[TurnFile]:
    """Look up only this answer's links, preserving their first occurrence."""
    refs = dict.fromkeys(r["ref"] for r in turn["references"] if r["role"] == "assistant")
    if not refs:
        return []
    if archive is None:
        return [{"ref": ref, "status": "unchecked", "reason": "no_archive",
                 "delivery_id": None, "saved_path": None} for ref in refs]
    if not turn["id"].strip() or turn["id"].startswith("line:"):
        return [_excluded(ref, "unstable_turn_id") for ref in refs]
    matching = [t for t in session["turns"] if t["id"] == turn["id"]]
    if len(matching) > 1:
        return [_excluded(ref, "ambiguous_turn_id") for ref in refs]
    if matching != [turn]:
        return [_excluded(ref, "transcript_mismatch") for ref in refs]
    files: list[TurnFile] = []
    with ExitStack() as stack:
        # A new workspace may have no library. A library with no manifest is damaged.
        try:
            folder = stack.enter_context(directory(archive))
        except FileNotFoundError:
            folder = None
        entries = _read(folder) if folder is not None else {}
        for ref in refs:
            if not is_file_key(ref):
                files.append(_excluded(ref, "invalid_ref"))
                continue
            original = _unbound(session, turn, ref)
            key = _identity(original)
            entry = entries.get(key)
            if folder is None or entry is None:
                files.append({"ref": ref, "status": "missing", "reason": "not_captured",
                              "delivery_id": None, "saved_path": None})
                continue
            if entry["question"] != original["question"] or entry["answer"] != original["answer"]:
                files.append(_excluded(ref, "transcript_mismatch"))
                continue
            result, _ = _verify(folder, key, entry)
            files.append({
                "ref": ref, "status": result["status"], "reason": result["reason"],
                "delivery_id": key if result["status"] == "saved" else None,
                "saved_path": result["saved_path"],
            })
    return files


def restore_delivery(
    archive: Path, delivery_id: str, output: Path, *,
    expected: tuple[str | None, str | None, str | None] | None = None,
    require_suffix: str | None = None,
) -> Result:
    with directory(archive) as folder:
        entry = _read(folder).get(delivery_id)
        if entry is None:
            raise ValueError("unknown delivery ID")
        if require_suffix is not None and Path(entry["ref"]).suffix.lower() != require_suffix.lower():
            raise ValueError("restore extension must match the saved file")
        if expected is not None and (entry["question"], entry["answer"], entry["saved_path"]) != expected:
            raise ValueError("交付记录与检索结果不再一致，请重新查询")
        result, data = _verify(folder, delivery_id, entry)
    if data is None:
        raise ValueError(result["reason"])
    with directory(output.parent) as destination:
        publish(destination, output.name, data)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Portable local delivery library")
    commands = parser.add_subparsers(dest="action", required=True)
    save = commands.add_parser("save", help="Capture the current delivery using JSONL on stdin")
    search = commands.add_parser("search", help="Find deliveries by question, answer or link")
    restore = commands.add_parser("restore", help="Verify and copy to a new file")
    for command in (save, search, restore):
        command.add_argument("archive", type=Path)
    save.add_argument("--source", choices=("codex", "claude_code"), required=True)
    save.add_argument("--turn", required=True)
    save.add_argument("--root", required=True, type=Path, help="Allowed workspace")
    save.add_argument("--ref", required=True, help="Exact relative link in the answer")
    search.add_argument("query")
    restore.add_argument("delivery_id")
    restore.add_argument("output", type=Path)
    args = parser.parse_args()

    try:
        if args.action == "save":
            session = parse_session(args.source, sys.stdin)
            result = save_delivery(args.archive, session, turn_id=args.turn,
                                   root=args.root, ref=args.ref)
        elif args.action == "search":
            result = search_deliveries(args.archive, args.query)
        else:
            result = restore_delivery(args.archive, args.delivery_id, args.output)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
