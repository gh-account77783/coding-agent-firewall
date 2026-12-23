"""Process-owned native launcher/review locks; released by the OS on exit."""

import contextlib
import os

from ...contracts import LockBusy


def lock_file(path):
    """Open and exclusively lock path without waiting. Returns the open handle (closing it
    releases the lock) or None when another handle or process already holds it."""
    handle = path.open("a+b")
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt

            if handle.read(1) == b"":
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def in_use(directory, *, name="launcher.lock"):
    """Whether a running launcher holds this folder. A window that was closed or crashed holds nothing."""
    path = directory / name
    if not path.is_file():
        return False
    handle = lock_file(path)
    if handle is not None:
        handle.close()
    return handle is None


@contextlib.contextmanager
def run_lock(directory, *, name="launcher.lock"):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = lock_file(directory / name)
    if handle is None:
        raise LockBusy("This firewall conversation is already open in another launcher.")
    try:
        yield
    finally:
        handle.close()
