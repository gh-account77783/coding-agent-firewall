"""Process-owned native launcher/review locks; released by the OS on exit."""

import contextlib
import os

from ...contracts import LockBusy


@contextlib.contextmanager
def run_lock(directory, *, name="launcher.lock"):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = (directory / name).open("a+b")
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
    except OSError as exc:
        handle.close()
        raise LockBusy("This firewall conversation is already open in another launcher.") from exc
    try:
        yield
    finally:
        handle.close()
