"""A rebuildable local index of explicitly selected transcript directories."""

import fcntl
import hashlib
import json
import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict

from ._storage import directory, file_stamp, publish, read_file
from .search import Match, matching_turns, restore_match
from .sessions import MixedSessionError, Session, Source, parse_session

Root = tuple[Source, Path]
DATABASE = "catalog.sqlite3"
MARKER = ".agent-history-index"
SIGNATURE = b"Agent History index v1\n"
SCHEMA = """
PRAGMA auto_vacuum = FULL;
CREATE TABLE roots (source TEXT, path TEXT, PRIMARY KEY(source, path));
-- A NULL native ID marks a mixed transcript. Remember its stamp, never index its text.
CREATE TABLE files (source TEXT, path TEXT, stamp TEXT, native TEXT, PRIMARY KEY(source, path));
CREATE INDEX skipped ON files(source, path) WHERE native IS NULL;
CREATE TABLE sessions (
    id INTEGER PRIMARY KEY, source TEXT, native TEXT, digest TEXT, body TEXT,
    turns INTEGER, size INTEGER,
    UNIQUE(source, native)
);
CREATE VIRTUAL TABLE quotes USING fts5(sid UNINDEXED, text, tokenize='trigram case_sensitive 1');
PRAGMA user_version = 2;
"""


class SyncReport(TypedDict):
    files: int
    indexed: int
    sessions: int
    turns: int
    parsed: int
    unchanged: int
    duplicates: int
    removed: int
    skipped: int
    skipped_files: list[dict[str, str]]


def transcript_files(root: Path, fd: int) -> Iterator[tuple[Path, int, str]]:
    """Yield the path, parent descriptor (until next iteration) and change stamp."""
    for name in sorted(os.listdir(fd)):
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            with directory(Path(name), parent=fd) as child:
                yield from transcript_files(root / name, child)
        elif stat.S_ISREG(info.st_mode) and name.endswith(".jsonl"):
            yield root / name, fd, json.dumps(file_stamp(info))


def _store(db: sqlite3.Connection, session: Session, digest: str, size: int) -> bool:
    """Index an unchanged prefix only once. Return whether old FTS rows were deleted."""
    key = session["source"], session["session_id"]
    old = db.execute("SELECT id,turns,size,body FROM sessions WHERE source=? AND native=?", key).fetchone()
    turns = session["turns"]
    appended = turns
    replaced = False
    if old:
        if len(turns) < old[1] or size < old[2]:
            raise ValueError("会话变短，可能仍在写入。请核对原始文件，确认为完整版本后再重建")
        # A valid JSONL rewrite can drop an answer yet grow by adding tool output.
        current = {turn["id"]: turn for turn in turns}
        previous = json.loads(old[3])["turns"]
        for prior in previous:
            after = current.get(prior["id"])
            if after is None or any(prior[k] and not after[k] for k in ("question", "answer")):
                raise ValueError("已有问答不完整，请核对会话后重试或明确重建")
        if turns[:len(previous)] == previous:
            appended = turns[len(previous):]
        else:
            db.execute("DELETE FROM quotes WHERE sid=?", (old[0],))
            replaced = True
    body = json.dumps(session, ensure_ascii=False)
    cursor = db.execute("""INSERT OR REPLACE INTO sessions(id,source,native,digest,body,turns,size)
                           VALUES (?,?,?,?,?,?,?)""", (old[0] if old else None, *key, digest, body, len(turns), size))
    if appended:
        text = "\n".join(t[k] or "" for t in appended for k in ("question", "answer"))
        db.execute("INSERT INTO quotes(sid,text) VALUES (?,?)", (cursor.lastrowid, text))
    return replaced


def _update(db: sqlite3.Connection, roots: list[Root]) -> SyncReport:
    rows = db.execute("SELECT source,path,stamp,native FROM files")
    stale = {(s, p): (stamp, native) for s, p, stamp, native in rows}
    previous = {(s, n): digest for s, n, digest in db.execute("SELECT source,native,digest FROM sessions")}
    seen: dict[tuple[Source, str], str] = {}
    files = parsed = 0
    compact = False
    if roots != _roots(db):
        db.execute("DELETE FROM roots")
        db.executemany("INSERT INTO roots VALUES (?,?)", [(s, str(p)) for s, p in roots])
    for source, root in roots:
        with directory(root) as fd:
            for path, parent, stamp in transcript_files(root, fd):
                files += 1
                old = stale.pop((source, str(path)), None)
                if old and old[0] == stamp:
                    native = old[1]
                    if native is None:
                        continue
                    if (source, native) not in previous:
                        raise ValueError("索引缺少会话记录，请重建")
                    digest = previous[source, native]
                else:
                    raw = read_file(parent, path.name)
                    parsed += 1
                    try:
                        session = parse_session(source, raw.decode())
                    except MixedSessionError:
                        db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,NULL)",
                                   (source, str(path), stamp))
                        continue
                    except ValueError as error:
                        raise ValueError(f"无法解析 {path}，本次更新未生效。{error}") from None
                    native = session["session_id"]
                    digest = hashlib.sha256(raw).hexdigest()
                    if (source, native) not in seen and previous.get((source, native)) != digest:
                        compact |= _store(db, session, digest, len(raw))
                    db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)",
                               (source, str(path), stamp, native))
                if seen.setdefault((source, native), digest) != digest:
                    raise ValueError("同一来源的会话 ID 对应多份不同内容，请检查重复文件")
    db.executemany("DELETE FROM files WHERE source=? AND path=?", stale.keys())
    for key in previous.keys() - seen.keys():
        db.execute("""DELETE FROM quotes WHERE sid IN
                      (SELECT id FROM sessions WHERE source=? AND native=?)""", key)
        db.execute("DELETE FROM sessions WHERE source=? AND native=?", key)
        compact = True
    # FTS retains deleted postings until a merge. Avoid a full merge for normal appends.
    if compact:
        db.execute("INSERT INTO quotes(quotes) VALUES ('optimize')")
    turns, = db.execute("SELECT coalesce(sum(turns),0) FROM sessions").fetchone()
    skipped = [
        {"source": source, "path": path, "reason": "mixed_session_ids"}
        for source, path in db.execute("SELECT source,path FROM files WHERE native IS NULL ORDER BY source,path")
    ]
    indexed = files - len(skipped)
    return SyncReport(files=files, indexed=indexed, sessions=len(seen), turns=turns, parsed=parsed,
                      unchanged=files-parsed, duplicates=indexed-len(seen), removed=len(stale),
                      skipped=len(skipped), skipped_files=skipped)


def _roots(db: sqlite3.Connection) -> list[Root]:
    return [(source, Path(path)) for source, path in db.execute("SELECT source,path FROM roots ORDER BY source,path")]


def _normalize(index: Path, roots: list[Root]) -> list[Root]:
    found: set[Root] = set()
    target = index.resolve()
    for source, root in roots:
        if source not in {"codex", "claude_code"}:
            raise ValueError("未知的会话来源")
        with directory(root):
            path = root.resolve(strict=True)
        if target.is_relative_to(path) or path.is_relative_to(target):
            raise ValueError("索引目录与来源目录须相互独立")
        found.add((source, path))
    result: list[Root] = []
    for source, path in sorted(found, key=lambda item: item[1]):
        for tool, parent in result:
            if path.is_relative_to(parent):
                if source != tool:
                    raise ValueError("不同来源不能使用重叠的目录")
                break
        else:
            result.append((source, path))
    return sorted(result)


def _check_directory(fd: int, *, initialize: bool = False) -> None:
    # Explicit rebuild may replace a corrupt database, but only in our own directory.
    names = set(os.listdir(fd))
    if initialize and not names:
        publish(fd, MARKER, SIGNATURE)
    elif MARKER not in names or read_file(fd, MARKER, independent=True) != SIGNATURE:
        raise ValueError("请选择新的空目录或已有的 Agent History 索引目录")
    for name in (DATABASE, DATABASE + "-journal", DATABASE + "-wal", DATABASE + "-shm"):
        if name in names:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("索引文件须为独立普通文件")


def _open(path: Path, *, write: bool = False) -> sqlite3.Connection:
    uri = path.absolute().as_uri() + ("?mode=rw" if write else "?mode=ro")
    db = sqlite3.connect(uri, uri=True)
    try:
        if db.execute("PRAGMA user_version").fetchone() != (2,):
            raise ValueError("索引格式不匹配，请指定全部来源目录重建")
        return db
    except Exception:
        db.close()
        raise


def sync(index: Path, roots: list[Root], *, rebuild: bool = False) -> SyncReport:
    roots = _normalize(index, roots)
    if not roots and not index.exists():
        raise ValueError("首次同步请指定来源目录")
    with directory(index, create=True) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        _check_directory(fd, initialize=bool(roots))
        path = index / DATABASE
        if path.exists() and not rebuild:
            with closing(_open(path, write=True)) as db, db:
                return _update(db, roots or _normalize(index, _roots(db)))
        if not roots and path.exists():
            with closing(_open(path)) as db:
                roots = _normalize(index, _roots(db))
        if not roots:
            raise ValueError("首次同步请指定来源目录")
        if any(name.startswith(DATABASE + "-") for name in os.listdir(fd)):
            raise ValueError("检测到尚未清理的数据库日志，请先同步或在新目录重建")
        with TemporaryDirectory(dir=index) as tmp:
            draft = Path(tmp) / DATABASE
            with closing(sqlite3.connect(draft)) as db, db:
                try:
                    db.executescript(SCHEMA)
                except sqlite3.OperationalError as error:
                    if "fts5" in str(error).lower() or "tokenizer" in str(error).lower():
                        raise ValueError("当前 Python 的 SQLite 需要支持 FTS5 trigram") from None
                    raise
                report = _update(db, roots)
            draft.chmod(0o600)
            os.replace(draft, path)
            return report


class SearchResults(list[Match]):
    """Keep coverage available even for an empty result, preserving the list API."""

    def __init__(self, matches: Iterator[Match], skipped: int):
        super().__init__(matches)
        self.skipped = skipped


def search(index: Path, query: str, archive: Path | None = None, *,
           restore: Path | None = None) -> SearchResults:
    if not query.strip() or "\0" in query:
        raise ValueError("请输入有效的原话")
    with directory(index) as fd:
        fcntl.flock(fd, fcntl.LOCK_SH)
        _check_directory(fd)
        with closing(_open(index / DATABASE)) as db:
            skipped, = db.execute("SELECT count(*) FROM files WHERE native IS NULL").fetchone()
            if skipped and restore is not None:
                raise ValueError(f"索引跳过了 {skipped} 份文件，无法确认唯一匹配。请先核对同步清单")
            # Trigram terms need three characters. instr also handles one-character Chinese.
            if len(query) < 3 or restore is not None:
                where, term = "instr(quotes.text, ?)", query
            else:
                where, term = "quotes MATCH ?", '"' + query.replace('"', '""') + '"'
            rows = db.execute(f"""SELECT body FROM sessions WHERE id IN
                                  (SELECT sid FROM quotes WHERE {where}) ORDER BY source, native""", (term,))
            hits = SearchResults((hit for (body,) in rows
                                  for hit in matching_turns(json.loads(body), query, archive)), skipped)
    if restore is not None:
        if archive is None or len(hits) != 1 or len(hits[0]["files"]) != 1:
            raise ValueError("恢复需要指定交付库，且原话只命中一轮、一份文件")
        restore_match(hits[0], archive, restore)
    return hits
