"""An OS file lock shared by local GUI and scheduled writers."""
import os
import threading
from contextlib import contextmanager


@contextmanager
def exclusive_file(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield  # The OS unlocks on close, including after process termination.


class StoreLock:
    """Backup, restore and reload can nest on the same DataManager."""
    def __init__(self, path):
        self.path = path
        self._threads = threading.RLock()
        self._active = False

    @contextmanager
    def hold(self):
        with self._threads:
            if self._active:
                yield
                return
            with exclusive_file(self.path):
                self._active = True
                try:
                    yield
                finally:
                    self._active = False
