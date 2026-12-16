"""Reading a file that the agent may have placed or replaced.

The hook and the broker run outside every sandbox, so a file they read must not be a way in:
`read_text` opens it once, without blocking (a FIFO or a device never stalls the reader), as a
regular file of bounded size, and, unless `follow` is set, without following a link in its last
part. The caller checks where it may be.
"""

import errno
import os
import shlex
import stat
from typing import Callable, Optional, Tuple, Union

LIMIT = 16 * 1024 * 1024


class UnsafeFile(OSError):
    pass


class Changed(OSError):
    """The file is no longer what was read before a rewrite of it (`replace_checked`)."""


class CheckFailed(OSError):
    """The new text did not pass its check (`replace_checked`); the file was not changed."""


class NoHardLinks(OSError):
    """A file that was not there could not be made: its file system has no hard links
    (`replace_checked`). Its text says why and how to make the file; the caller adds what to
    run then. Nothing was written."""


def read_text(path: str, limit: int = LIMIT, follow: bool = False) -> str:
    return _read_bytes(path, limit, follow).decode("utf-8")


def _read_bytes(path: str, limit: int = LIMIT, follow: bool = False) -> bytes:
    flags = os.O_RDONLY | os.O_NONBLOCK | (0 if follow else os.O_NOFOLLOW)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if not follow and os.path.islink(path):
            raise UnsafeFile("it is a link") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeFile("it is not a regular file")
        if st.st_size > limit:
            raise UnsafeFile("it is too large")
        chunks = []
        size = 0
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            size += len(b)
            if size > limit:
                raise UnsafeFile("it is too large")
            chunks.append(b)
    finally:
        os.close(fd)
    return b"".join(chunks)


def snapshot(path: str) -> Optional[bytes]:
    """What `path` holds, as `replace_checked` compares it: its bytes (never through a link in
    its last part, a regular file only), or None when there is no file."""
    try:
        return _read_bytes(path)
    except FileNotFoundError:
        return None


def _temp_beside(path: str, data: bytes, mode: int) -> str:
    """A new file beside `path` that holds `data`, flushed to the disk; its name. Never
    followed as a link; removed again on any failure (a caller does not know it)."""
    import secrets
    # a hidden name beside the file: a walk that skips dot names never takes it for a file
    folder, name = os.path.split(path)
    tmp = os.path.join(folder, f".{name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            view = memoryview(data)
            while view:  # a short write (a size limit) never leaves a partial file in place
                view = view[fh.write(view):]
            fh.flush()
            os.fsync(fh.fileno())
            mine = os.fstat(fh.fileno())
        now = os.lstat(tmp)
        if (now.st_dev, now.st_ino) != (mine.st_dev, mine.st_ino):
            raise OSError("the new file was replaced before it was moved into place")
    except BaseException:
        _unlink_quietly(tmp)
        raise
    return tmp


def _unlink_quietly(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def write_new(path: str, text: str, mode: int = 0o600) -> Tuple[int, int]:
    """Write `text` to `path` in place of what is there: through a fresh name that is never
    followed as a link, flushed to the disk, and only when the file moved into place is the
    one written. On any failure the fresh name is removed. For the operator's own folders: a
    folder the agent can write needs dir_fd-based writes (broker.Spool). The written file's
    (device, inode), to know it again (broker.remove_status)."""
    tmp = _temp_beside(path, text.encode("utf-8"), mode)
    try:
        st = os.lstat(tmp)
        os.replace(tmp, path)
    except BaseException:
        _unlink_quietly(tmp)
        raise
    return st.st_dev, st.st_ino


def replace_checked(path: str, seen: Optional[bytes], text: Union[str, bytes],
                    check: Optional[Callable[[str], str]] = None, backup: bool = False,
                    mode: int = 0o600) -> None:
    """Rewrite `path`, a file read before as `seen` (`snapshot`; None: there was none), with
    `text`, the one way every rewrite of a file read earlier is done:
    1. `text` goes to a new file beside `path`, flushed to the disk;
    2. `check(new file)` says why it may not be used, or "" (CheckFailed);
    3. with `backup`, `seen` goes to a new file too (what was read, never read again);
    4. the file must still be `seen` (Changed): another program, or another phiward run that
       waited at a question, wrote it since; a missing file must still be missing;
    5. the backup becomes `path.bak` (the file before this write), and the new file takes the
       place of `path` (os.replace: a reader sees the old file or the whole new one). Where
       there was no file, the new one gets the name only while it is still free (os.link
       refuses a name that exists: Changed), so a file made since step 4 is never replaced.
       That needs a file system with hard links: on one without (FAT, some network shares),
       writing a file that is not there yet fails (NoHardLinks) and nothing is written.
    On any failure the new files are removed and `path` is as it was (its `.bak` may already
    hold `seen`, which is what `path` holds), except a failure to remove the temp name after
    the link: `path` is written then, and the error is raised. Over an existing file, another writer can still
    slip in between steps 4 and 5 (no lock): the window is a few system calls long."""
    tmp = _temp_beside(path, text if isinstance(text, bytes) else text.encode("utf-8"), mode)
    bak = ""
    try:
        why = check(tmp) if check is not None else ""
        if why:
            raise CheckFailed(why)
        if backup and seen is not None:
            bak = _temp_beside(path + ".bak", seen, mode)
        if snapshot(path) != seen:
            raise Changed(f"{path} changed since it was read")
        if bak:
            os.replace(bak, path + ".bak")
        if seen is None:
            try:
                # whole, never over a file made since the look, and the temp name itself
                # (a link put in its place is not followed)
                os.link(tmp, path, follow_symlinks=False)
            except FileExistsError:
                raise Changed(f"{path} was made since it was read") from None
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS):
                    raise
                raise NoHardLinks(
                    f"{path}: its file system has no hard links, which phiward needs to make a "
                    "file that is not there yet (so it never writes over one another program "
                    "makes at the same moment). The file was not written. Make an empty file "
                    f"there first (`touch {shlex.quote(path)}`): phiward writes over a file that "
                    "is there.") from None
            os.unlink(tmp)  # one name left; a failure here is raised, never hidden
        else:
            os.replace(tmp, path)  # whole or not at all: a reader never sees a part
    except BaseException:
        _unlink_quietly(tmp)
        if bak:
            _unlink_quietly(bak)
        raise


def append_line(path: str, text: str) -> None:
    """Add `text` at the end of the operator's own file `path` (a shell start file): never
    through a link in its last part, and only to a regular file with one name. A FIFO is
    refused without waiting for a reader (O_NONBLOCK)."""
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
                 | getattr(os, "O_CLOEXEC", 0))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise UnsafeFile("it is not a regular file with one name")
        data = text.encode("utf-8")
        while data:
            data = data[os.write(fd, data):]
    finally:
        os.close(fd)


def remove_tree(path: str) -> bool:
    """Remove `path` (a folder of any depth, or a file), never through a link: carryover's remover,
    which goes down by descriptor without recursion (shutil.rmtree recurses before Python 3.12,
    and its ignore_errors does not catch RecursionError). False when something stayed."""
    from phiward import carryover
    try:
        carryover._remove(path)
    except (OSError, RecursionError, carryover.CarryoverError):
        return False
    return True
