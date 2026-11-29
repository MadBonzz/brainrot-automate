"""Optional process-wide render slots for a batch sharing an asset directory."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import time


def memory_available():
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


@contextmanager
def slot(directory):
    config = directory / "render-slots.json"
    if not config.is_file():
        yield
        return
    settings=json.loads(config.read_text(encoding="utf8"))
    limit=settings["slots"]
    minimum=settings.get("available_mib",0)*1024**2
    if type(limit) is not int or not 1 <= limit <= 64 or minimum < 0:
        raise ValueError("Set 1–64 concurrent render slots and nonnegative available memory.")
    while True:
        free=memory_available()
        if free is None or free >= minimum:
            for index in range(limit):
                handle=(directory/f".render-slot-{index}").open("a+b")
                try:
                    if os.name == "nt":
                        import msvcrt
                        if handle.seek(0,2)==0:
                            handle.write(b"0");handle.flush()
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
                    else:
                        import fcntl
                        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except OSError:
                    handle.close()
                    continue
                try:
                    yield
                finally:
                    handle.close()
                return
        time.sleep(2)
