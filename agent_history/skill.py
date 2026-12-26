"""Opt-in, per-workspace Stop capture and bounded recall for the agent skill."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from ._storage import directory, excluded, publish, read_file
from .capture import inspect_delivery
from .delivery import deliveries_for_turn, restore_delivery, save_delivery
from .recovery import is_file_key
from .sessions import Session, Source, delivery_links

SOURCES = ("codex", "claude_code")
EXTENSIONS = {".pptx", ".pdf", ".docx", ".xlsx", ".csv", ".md", ".txt", ".png", ".jpg", ".jpeg"}
MAX_BYTES = 64 * 1024 * 1024


def vault(root: Path) -> Path:
    if not root.is_absolute() or ".." in root.parts or excluded(root):
        raise ValueError("invalid workspace")
    return Path.home() / ".agent-history" / hashlib.sha256(os.fsencode(root)).hexdigest()


def _policy(folder: int, source: Source) -> dict | None:
    try:
        return json.loads(read_file(folder, f"{source}.json", independent=True))
    except FileNotFoundError:
        return None


def _required(event: dict, name: str) -> str:
    field = event.get(name)
    if not isinstance(field, str) or not field.strip():
        raise ValueError("missing hook field")
    return field


def _key(*items: str) -> str:
    return hashlib.sha256(json.dumps(items).encode()).hexdigest() + ".json"


def _paths(answer: str, root: Path, allowed: Path) -> list[str]:
    refs = set()
    for link in delivery_links(answer):
        ref = unquote(link, errors="strict")
        if ref.startswith("/"):
            if not ref.startswith(str(root) + "/"):
                continue
            ref = ref[len(str(root)) + 1 :]
        path = Path(ref)
        if (
            is_file_key(ref)
            and ref.isprintable()
            and not excluded(path)
            and not any(part.startswith(".") for part in path.parts)
            and path.is_relative_to(allowed)
            and path.suffix.lower() in EXTENSIONS
            and path.parts[0].casefold() != "recovered"
        ):
            refs.add(ref)
    return sorted(refs)


def _save(root: Path, store: Path, session: Session, allowed: Path, started: int, stopped: int) -> int:
    turn = session["turns"][0]
    refs = _paths(turn["answer"] or "", root, allowed)
    turn["references"] = [{"role": "assistant", "ref": ref} for ref in refs]
    key = _key(session["source"], session["session_id"], turn["id"])
    library = store / "library"
    with directory(store / "turns", create=True) as receipts:
        try:
            record = json.loads(read_file(receipts, key, independent=True))
        except FileNotFoundError:
            stamps = {}
            with directory(root) as workspace:
                for ref in refs:
                    stamp, _ = inspect_delivery(workspace, ref, root, library)
                    if stamp and stamp[2] <= MAX_BYTES and started <= stamp[3] <= stopped:
                        stamps[ref] = stamp
            record = {
                "session": session,
                "stamps": stamps,
                "at": datetime.now(timezone.utc).isoformat(),
            }
            # Persist the original fingerprints before the first copy. A delayed Stop
            # or interrupted run can never backfill a different version into this turn.
            publish(receipts, key, json.dumps(record, ensure_ascii=False).encode())
    if record["session"] != session:
        raise ValueError("conflicting turn")
    already = {f["ref"] for f in deliveries_for_turn(library, session, turn) if f["status"] == "saved"}
    missed = 0
    for ref in refs:
        if ref in already:
            continue
        stamp = record["stamps"].get(ref)
        if not stamp:
            missed += 1
            continue
        try:
            save_delivery(
                library,
                session,
                turn_id=turn["id"],
                root=root,
                ref=ref,
                expected=tuple(stamp),
                automatic=True,
            )
        except (ValueError, OSError):
            missed += 1
    return missed


def _event(folder: int, source: Source, event: dict, root: Path, policy: dict, now: int) -> dict:
    sid = _required(event, "session_id")
    tid = _required(event, "turn_id" if source == "codex" else "prompt_id")
    pending = "pending-" + _key(source, sid)
    if event["hook_event_name"] == "UserPromptSubmit":
        question = _required(event, "prompt")
        state = {"id": tid, "question": question, "scope": policy["scope"]}
        try:
            previous = json.loads(read_file(folder, pending, independent=True))
        except FileNotFoundError:
            previous = None
        if previous == state:
            return {}
        if previous and previous["id"] == tid and previous["scope"] == policy["scope"]:
            raise ValueError("conflicting prompt")
        publish(folder, pending, json.dumps(state, ensure_ascii=False).encode(), replace=True)
        return {}
    # The session file can lag behind Stop. Pair the two client-supplied payloads
    # directly. Never try to recover an absent prompt by reading other sessions.
    answer = _required(event, "last_assistant_message")
    try:
        prompt = json.loads(read_file(folder, pending, independent=True))
    except FileNotFoundError:
        with directory(vault(root) / "turns") as receipts:
            saved = json.loads(read_file(receipts, _key(source, sid, tid), independent=True))
        if saved["session"]["turns"][0]["answer"] == answer:
            return {}
        raise ValueError("no corresponding prompt") from None
    if prompt["id"] != tid or prompt["scope"] != policy["scope"]:
        raise ValueError("out of order or stale Stop")
    started = os.stat(pending, dir_fd=folder, follow_symlinks=False).st_mtime_ns
    session: Session = {
        "source": source,
        "session_id": sid,
        "turns": [
            {
                "id": tid,
                "question": prompt["question"],
                "answer": answer,
                "issues": [],
                "references": [],
            }
        ],
    }
    missed = _save(root, vault(root), session, Path(policy["files"]), started, now)
    os.unlink(pending, dir_fd=folder)
    if missed:
        return {"systemMessage": f"Agent History 已记录问答，{missed} 份文件未能保存。"}
    return {}


def handle(source: Source, event: dict) -> dict:
    now = time.time_ns()
    if event.get("hook_event_name") not in ("UserPromptSubmit", "Stop") or event.get("agent_id"):
        return {}
    root = Path(event["cwd"])
    if excluded(root):
        return {}
    store = vault(root)
    with ExitStack() as stack:
        try:
            folder = stack.enter_context(directory(store))
        except FileNotFoundError:
            return {}
        fcntl.flock(folder, fcntl.LOCK_EX)
        policy = _policy(folder, source)
        if not policy or policy.get("workspace") != str(root) or not policy["enabled"]:
            return {}
        return _event(folder, source, event, root, policy, now)


def _snippet(value: str, terms: list[str]) -> str:
    if len(value) <= 260:
        return value
    pos = min((value.casefold().find(t) for t in terms if t in value.casefold()), default=0)
    start = max(0, pos - 88)
    return (
        ("…" if start else "") + value[start : start + 260] + ("…" if start + 260 < len(value) else "")
    )


def find(store: Path, terms: list[str], source: str | None, limit: int, files_only: bool) -> dict:
    terms = [part.strip().casefold() for part in terms]
    if not all(terms) or not 1 <= limit <= 20:
        raise ValueError("invalid query")
    hits = []
    skipped = 0
    with ExitStack() as stack:
        try:
            receipts = stack.enter_context(directory(store / "turns"))
        except FileNotFoundError:
            return {"total": 0, "skipped": 0, "results": []}
        for name in os.listdir(receipts):
            if not re.fullmatch(r"[a-f0-9]{64}\.json", name):
                continue
            try:
                record = json.loads(read_file(receipts, name, independent=True))
                session = record["session"]
                (turn,) = session["turns"]
                if (
                    name != _key(session["source"], session["session_id"], turn["id"])
                    or session["source"] not in SOURCES
                    or not isinstance(record["at"], str)
                ):
                    raise ValueError("inconsistent record")
                if source and session["source"] != source:
                    continue
                if files_only and not turn["references"]:
                    continue
                fields = [turn["question"], turn["answer"], *(r["ref"] for r in turn["references"])]
                if all(any(t in v.casefold() for v in fields) for t in terms):
                    hits.append((record["at"], session))
            except (OSError, KeyError, TypeError, AttributeError, ValueError):
                skipped += 1
    hits.sort(key=lambda h: h[0], reverse=True)
    results = []
    for at, session in hits[:limit]:
        turn = session["turns"][0]
        files = deliveries_for_turn(store / "library", session, turn)
        results.append(
            {
                "captured_at": at,
                "source": session["source"],
                "session_id": session["session_id"],
                "turn_id": turn["id"],
                "question": _snippet(turn["question"], terms),
                "answer": _snippet(turn["answer"], terms),
                "files": [{k: v for k, v in file.items() if k != "saved_path"} for file in files],
            }
        )
    return {"total": len(hits), "skipped": skipped, "results": results}


def recall(args: argparse.Namespace) -> dict:
    root = Path.cwd()
    store = vault(root)
    with directory(store) as folder:
        fcntl.flock(folder, fcntl.LOCK_SH)
        policies = {s: _policy(folder, s) for s in SOURCES}
        if not any(p and p.get("workspace") == str(root) for p in policies.values()):
            raise ValueError("unknown workspace")
        if args.action == "status":
            return {
                "enabled": [s for s, p in policies.items() if p and p["enabled"]],
                "scope": "current_workspace",
            }
        if args.action == "find":
            return find(store, args.terms, args.source, args.limit, args.files)
        name = args.name
        if (
            not is_file_key(name)
            or "/" in name
            or name.startswith(".")
            or not name.isprintable()
            or Path(name).suffix.lower() not in EXTENSIONS
        ):
            raise ValueError("invalid restore destination")
        dest = root / "Recovered" / name
        with directory(dest.parent, create=True):
            restored = restore_delivery(
                store / "library", args.delivery_id, dest, require_suffix=dest.suffix
            )
        return {
            "file": str(dest),
            "sha256": restored["sha256"],
            "source": restored["source"],
            "session_id": restored["session_id"],
            "turn_id": restored["turn_id"],
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    hook = commands.add_parser("hook")
    hook.add_argument("source", choices=SOURCES)
    query = commands.add_parser("find")
    query.add_argument("terms", nargs="+")
    query.add_argument("--files", action="store_true")
    query.add_argument("--source", choices=SOURCES)
    query.add_argument("--limit", type=int, default=5)
    recover = commands.add_parser("restore")
    recover.add_argument("delivery_id")
    recover.add_argument("name")
    args = parser.parse_args()
    if args.action == "hook":
        try:
            event = json.load(sys.stdin)
            result = handle(args.source, event)
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            result = {"systemMessage": "Agent History 无法确认本轮交付，未保证保存。"}
        print(json.dumps(result, ensure_ascii=False))
        return
    try:
        print(json.dumps(recall(args), ensure_ascii=False))
    except FileExistsError:
        raise SystemExit("恢复目标已存在，请另选文件名。") from None
    except FileNotFoundError:
        raise SystemExit("当前项目没有可用记录，请核对启用状态和本地副本。") from None
    except (OSError, ValueError, TypeError, KeyError):
        raise SystemExit("查询或恢复未完成，请核对范围、文件名和副本完整性。") from None
