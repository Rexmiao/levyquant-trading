"""One at a time: a second collector or a second Telegram listener must not start beside the first.

Two collectors write every reading twice. Two listeners on the same bot take
each other's messages, and the owner gets no answer. The lock is held by the
operating system for as long as the process lives, so a process that dies
leaves nothing behind that would block the next start.
"""
from __future__ import annotations

import os
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


class Held:
    """Keeps the lock until closed or until the process ends."""

    def __init__(self, handle):
        self._handle = handle

    def close(self):
        if self._handle is not None:
            try:
                self._handle.close()               # closing the file releases the lock
            finally:
                self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def hold(path):
    """Take the lock at ``path`` or raise AlreadyRunning. The file itself holds nothing of interest."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise AlreadyRunning(str(path)) from None
    return Held(handle)
