"""Publish a reusable file only after its contents have been written."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import tempfile


def copy_file(source, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        draft = Path(staging)/destination.name
        shutil.copyfile(source, draft)
        draft.replace(destination)


def restore_shot(spec):
    folder = Path(spec['folder'])
    clip, done, shared = folder/'clip.mp4', folder/'complete', Path(spec['shared_clip'])
    if done.is_file() and clip.is_file():
        if not shared.is_file():
            copy_file(clip, shared)
        return True
    if shared.is_file():
        copy_file(shared, clip)
        done.write_text(str(spec['frames']))
        return True
    return False


class LockBusy(RuntimeError):
    """Another worker owns the requested lock."""


@contextmanager
def file_lock(path, *, wait):
    """Lock the first byte on Windows and the file on Unix. Closing releases it."""
    with path.open("a+b") as handle:
        if handle.seek(0, 2) == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                flags = fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB
                fcntl.flock(handle, flags)
        except OSError as exc:
            if wait:
                raise
            raise LockBusy("Another process is working on this movie.") from exc
        yield


def job_lock(job):
    return file_lock(job / ".run-lock", wait=False)
