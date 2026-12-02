"""Reading an operator config file only when nothing but the current user could have written it."""

import os
import stat
from pathlib import Path


def read_trusted(path: Path, what: str, error: type[Exception]) -> bytes:
    """The file's bytes, or ``error`` unless it is ours, unshared and not a symlink.

    The file must be a regular file owned by the current user that group and others cannot
    write, in a directory that is likewise ours and not writable by others.
    """
    try:
        parent = path.parent.stat()
    except OSError as exc:
        raise error(f"{what} directory is unreadable: {path.parent}") from exc
    _check_owner_and_mode(parent, f"{what} directory", path.parent, error)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError as exc:
        raise error(f"no {what} at {path}") from exc
    except OSError as exc:
        raise error(f"{what} cannot be opened (symlink?): {path}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise error(f"{what} is not a regular file: {path}")
        _check_owner_and_mode(st, what, path, error)
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read()
    finally:
        os.close(fd)


def _check_owner_and_mode(
    st: os.stat_result, what: str, path: Path, error: type[Exception]
) -> None:
    if st.st_uid != os.geteuid():
        raise error(f"{what} is not owned by the current user: {path}")
    if stat.S_IMODE(st.st_mode) & 0o022:
        raise error(f"{what} is writable by group or others: {path}")
