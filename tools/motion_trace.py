"""Measure temporal change in the decoded, caption-free upper picture across an entire movie."""

from pathlib import Path
import re
import statistics
import subprocess
import tempfile


def measurements(path):
    values = []
    time = None
    for line in path.read_text(encoding="utf8").splitlines():
        if line.startswith("frame:"):
            time = float(re.search(r"pts_time:([^ ]+)", line).group(1))
        elif time is not None and "=" in line:
            values.append((time, float(line.rsplit("=", 1)[1])))
            time = None
    return values


def trace(movie):
    with tempfile.TemporaryDirectory(prefix="film-trace-") as scratch:
        folder = Path(scratch)
        filters = (
            "scale=72:128,crop=72:84:0:0,format=yuv420p,signalstats,"
            "metadata=print:key=lavfi.signalstats.YDIF:file=changes.txt,"
            "scdet=threshold=12,metadata=print:key=lavfi.scd.score:file=cuts.txt"
        )
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-i",
                str(movie.resolve()),
                "-an",
                "-vf",
                filters,
                "-f",
                "null",
                "-",
            ],
            cwd=folder,
            check=True,
        )
        changes = measurements(folder / "changes.txt")
        scores = measurements(folder / "cuts.txt")
    if len(changes) < 2 or len(scores) != len(changes):
        raise ValueError("Failed to measure the complete video stream.")
    times = [time for time, _ in changes]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("Decoded presentation times must increase.")
    # Weight by elapsed time. A 60 fps copy should not double count a static second.
    weights = [b - a for a, b in zip(times, times[1:])]
    weights.append(statistics.median(weights))
    still = longest = elapsed = 0.0
    for (t, difference), weight in zip(changes[1:], weights[1:]):
        if difference < 1.0:
            elapsed += weight
            still += weight
            longest = max(longest, elapsed)
        else:
            elapsed = 0.0
    cuts = [round(t, 3) for t, score in scores if t > 0 and score >= 12]
    return dict(
        frames=len(changes),
        seconds=round(sum(weights), 3),
        near_static_seconds=round(still, 3),
        longest_near_static_seconds=round(longest, 3),
        large_picture_changes=cuts,
    )
