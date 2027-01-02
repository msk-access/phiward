"""The receiving side of a pull: a tar stream on stdin, unpacked under argv[1]. One file that has the name of argv[1] is
argv[1] itself, as with `cp`, when that is no folder yet and is not written with a `/` at its end.

Run by path, in the gateway profile: `<python> -I <PKG>/phiward/tar_extract.py DEST` (`-I` keeps
this file's folder off `sys.path`). It is not imported. Standard library only. What exists is
kept; links, special files, `..` and what Claude Code or git reads from a folder (SKIP_NAMES)
are skipped; nothing is followed through a link.
Each file is written under a hidden name (`.phiward-part-<hex>`), then linked to its own name
once whole, never over a name that exists: a pull killed partway leaves that hidden file, not a
partial file under the name. A file system without hard links fails each file.
A file or folder it cannot make or write in full (no permission, no space) fails the pull
(exit 1): a partly written file is removed, and the rest is still written. A stream that ends
early or is broken (a dropped connection, a killed remote tar) stops the pull (exit 1, one line
on stderr): the file it was writing is removed, and what came whole before it stays.
"""
import os
import stat
import sys
import tarfile
dest = os.path.realpath(sys.argv[1])
NF = os.O_NOFOLLOW | os.O_CLOEXEC
# confine.GATEWAY_READ_ONLY, written out (this file imports nothing of phiward; a test compares
# them): Claude Code's settings, instructions and MCP servers, and git's folder or file
SKIP_NAMES = (".claude", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json", ".git")
SKIP = {n.casefold() for n in SKIP_NAMES}
PART = ".phiward-part-"  # a file while it is written (a pull killed partway leaves it)
def folder(parts):
    """The folder's descriptor, made where it is missing. FileExistsError: a step exists and is
    not a folder (a file, a link), so it is kept; any other OSError: it cannot be made."""
    fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | NF)
    try:
        for p in parts:
            try:
                os.mkdir(p, 0o755, dir_fd=fd)
            except FileExistsError:
                if not stat.S_ISDIR(os.stat(p, dir_fd=fd, follow_symlinks=False).st_mode):
                    raise
            nfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | NF, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return fd
    except BaseException:
        os.close(fd)
        raise
kept = skipped = failed = 0
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as t:
    first = t.next()
    if first is not None and first.isreg() and first.name == os.path.basename(sys.argv[1]) and not os.path.isdir(dest):
        dest = os.path.dirname(dest)
    os.makedirs(dest, mode=0o755, exist_ok=True)
    try:
        for m in t:
            parts = [p for p in m.name.split("/") if p not in ("", ".")]
            if not parts or ".." in parts or any(p.casefold() in SKIP for p in parts):
                skipped += 1
                continue
            if not m.isdir() and not m.isreg():
                skipped += 1
                continue
            try:
                fd = folder(parts if m.isdir() else parts[:-1])
            except FileExistsError:
                kept += 1
                continue
            except OSError:
                failed += 1
                continue
            if m.isdir():
                os.close(fd)
                continue
            try:
                try:  # what exists is kept: never read, written or replaced
                    os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
                    kept += 1
                    continue
                except FileNotFoundError:
                    pass
                except OSError:
                    failed += 1
                    continue
                # written under a hidden name of its own, then linked to its name once whole:
                # a pull killed partway (a cancel, a broker stop) leaves no partial file under
                # the name, which a later pull would keep as if it were whole
                part = PART + os.urandom(8).hex()
                try:
                    out = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NF, 0o644,
                                  dir_fd=fd)
                except OSError:  # also a name that exists: that is not this file, never kept
                    failed += 1
                    continue
                try:
                    src = t.extractfile(m)
                    with os.fdopen(out, "wb") as fh:
                        out = None  # the file object owns the descriptor now
                        while True:
                            b = src.read(1 << 20)
                            if not b:
                                break
                            fh.write(b)
                    # never replaces: a name made meanwhile (another pull) is kept
                    os.link(part, parts[-1], src_dir_fd=fd, dst_dir_fd=fd,
                            follow_symlinks=False)
                except FileExistsError:
                    kept += 1
                except BaseException as e:
                    if out is not None:
                        os.close(out)
                    failed += 1  # also a file system without hard links
                    if not isinstance(e, OSError):
                        raise  # the stream itself is broken: stop
                finally:
                    try:
                        os.unlink(part, dir_fd=fd)
                    except OSError:
                        pass
            finally:
                os.close(fd)
    except (tarfile.TarError, EOFError) as e:
        sys.stderr.write(f"the stream ended early or is broken ({e}): stopped; kept {kept} "
                         f"existing, skipped {skipped}, failed {failed}\n")
        sys.exit(1)
sys.stdout.write(f"kept {kept} existing, skipped {skipped}, failed {failed}\n")
sys.exit(1 if failed else 0)
