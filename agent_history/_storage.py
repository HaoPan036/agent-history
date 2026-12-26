"""Small POSIX file operations for the local delivery library."""

import os
import stat
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

from .recovery import is_file_key


def excluded(path: Path) -> bool:
    return any(part.casefold() == "account" for part in path.parts)


@contextmanager
def directory(path: Path, *, create: bool = False, parent: int | None = None) -> Iterator[int]:
    """Open each component before using it. Only the last directory may be new."""
    parts = path.parts
    # macOS tools such as mktemp use these two system aliases for /private.
    if sys.platform == "darwin" and parts[:2] in (("/", "var"), ("/", "tmp")):
        parts = ("/", "private", *parts[1:])
    with ExitStack() as stack:
        for index, part in enumerate(parts or (".",)):
            if create and index == len(parts) - 1:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=parent)
                except FileExistsError:
                    pass
            parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
        yield parent


Stamp = tuple[int, int, int, int, int]


def file_stamp(info: os.stat_result) -> Stamp:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_file(folder: int, name: str, *, independent: bool = False,
              expected: Stamp | None = None) -> bytes:
    """Pin each directory, rejecting symlinks even in intermediate components."""
    if not is_file_key(name):
        raise ValueError("expected a canonical relative file path")
    path = Path(name)
    with directory(path.parent, parent=folder) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("expected a regular file")
            if independent and before.st_nlink != 1:
                raise ValueError("expected an independent copy")
            if expected is not None and file_stamp(before) != expected:
                raise ValueError("选择后文件已变化，请重新选择")
            data = stream.read()
            after = os.fstat(fd)
            if len(data) != before.st_size or file_stamp(before) != file_stamp(after):
                raise ValueError("file changed during capture")
            return data


def publish(folder: int, name: str, data: bytes, *, replace: bool = False) -> None:
    """Publish complete bytes atomically. Only the manifest may replace an old file."""
    if "/" in name or not is_file_key(name):
        raise ValueError("expected a single filename")
    tmp = f".pending-{uuid4().hex}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        if replace:
            os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
        else:
            # link fails if the destination already exists, even for a dangling link.
            os.link(tmp, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    finally:
        try:
            os.unlink(tmp, dir_fd=folder)
        except FileNotFoundError:
            pass
