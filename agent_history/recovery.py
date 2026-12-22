"""Resolve one delivery against an in-memory tree of relative paths."""

from collections.abc import Mapping
from typing import Literal, NotRequired, TypedDict


class Turn(TypedDict):
    id: str
    ref: str
    quote: NotRequired[str]
    bound_copy: NotRequired[str]
    candidates: NotRequired[list[str]]


class RecoveryResult(TypedDict):
    id: str
    status: Literal["saved", "current_only", "ambiguous", "missing", "excluded"]
    saved_path: str | None


def is_file_key(path: str) -> bool:
    # Exact tree keys keep aliases like work/./a from passing the independence check.
    if "\\" in path or ":" in path or "\0" in path:
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def resolve_version(turn: Turn, files: Mapping[str, object]) -> RecoveryResult:
    """Only a pre-verified binding can establish which version was delivered."""
    ref = turn["ref"]
    bound = turn.get("bound_copy")
    candidates = turn.get("candidates", [])

    paths = [ref, *candidates]
    if bound is not None:
        paths.append(bound)
    if not all(is_file_key(path) for path in paths):
        return {"id": turn["id"], "status": "excluded", "saved_path": None}
    if bound is not None and bound != ref and bound in files:
        return {"id": turn["id"], "status": "saved", "saved_path": bound}
    if ref in files:
        return {"id": turn["id"], "status": "current_only", "saved_path": None}
    if len({path for path in candidates if path in files}) > 1:
        return {"id": turn["id"], "status": "ambiguous", "saved_path": None}
    return {"id": turn["id"], "status": "missing", "saved_path": None}
