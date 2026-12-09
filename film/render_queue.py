"""Optional process-wide render slots for a batch sharing an asset directory."""
from contextlib import contextmanager, ExitStack
import json
import subprocess
from pathlib import Path
import time

from .storage import file_lock, LockBusy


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
    settings = json.loads(config.read_text(encoding="utf8"))
    limit = settings["slots"]
    minimum = settings.get("available_mib", 0) * 1024**2
    if type(limit) is not int or not 1 <= limit <= 64 or minimum < 0:
        raise ValueError("Set 1–64 concurrent render slots and nonnegative available memory.")
    while True:
        free = memory_available()
        if free is None or free >= minimum:
            for index in range(limit):
                with ExitStack() as stack:
                    try:
                        stack.enter_context(file_lock(directory / f".render-slot-{index}", wait=False))
                    except LockBusy:
                        continue
                    yield
                    return
        time.sleep(2)


def render_timeline(directory, command, outputs):
    """Track completed setups and stop the child renderer if its caller is interrupted."""
    logfile = directory / "blender.log"
    cmd = [*command, str(directory / "timeline.json")]
    with logfile.open("w", encoding="utf8") as log:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
        try:
            last = -1
            while proc.poll() is None:
                done = sum(path.is_file() for path in outputs)
                if done != last:
                    print(f"  Rendered setups {done}/{len(outputs)}", flush=True)
                    last = done
                time.sleep(1)
        except BaseException:
            proc.terminate()
            proc.wait()
            raise
    if proc.returncode:
        raise RuntimeError(f"Blender stopped. See {logfile}.")
