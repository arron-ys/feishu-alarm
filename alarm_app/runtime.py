"""Files shared by the window, scheduler and read-only device tools."""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import sys
import tempfile
import time

WINDOWS = sys.platform == "win32"
RESOURCES = Path(__file__).resolve().parents[1]
HIDDEN = {"creationflags": 0x08000000} if WINDOWS else {}


def user_root():
    if not WINDOWS:
        return RESOURCES
    local = Path(os.environ["LOCALAPPDATA"])
    if not local.is_absolute():
        raise OSError("无法确定当前用户的本地数据目录。")
    # Temporary/redirected profile paths may use a Windows 8.3 alias.
    return local.resolve() / "FeishuAlarm"


def acquire(handle, *, wait=True, timeout=None):
    """Lock byte zero on Windows, retain the original flock protocol on Mac.

    A lock covers the lifetime of the open handle, including a Mac script
    explicitly inheriting it. Lock files are never unlinked while in use.
    """
    if not WINDOWS:
        import fcntl
        if not wait or timeout is None:
            return fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    else:
        import msvcrt
        handle.seek(0)
    end = time.monotonic() + timeout if timeout is not None else None
    while True:
        try:
            if WINDOWS:
                return msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            if not wait or (end is not None and time.monotonic() >= end):
                raise BlockingIOError("文件正由其他任务使用。") from exc
            time.sleep(.05)


def in_use(path):
    with path.open("a+b") as handle:
        try:
            acquire(handle, wait=False)
        except BlockingIOError:
            return True
        return False


def write_json(path, payload):
    """Commit only closed files. Windows can briefly deny replacement during a read."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(5):
            try:
                os.replace(name, path)
                return
            except PermissionError:
                if not WINDOWS or attempt == 4:
                    raise
                time.sleep(.025)
    finally:
        Path(name).unlink(missing_ok=True)
