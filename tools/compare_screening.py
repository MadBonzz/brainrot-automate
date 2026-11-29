"""Compare an encoded episode with a timestamped reference outline, including failed candidates."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from film import continuity, planning, screening, visual_review


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def model_reading(folder, stem, prompt, schema, images=(), validate=None):
    key = continuity.signature(
        [prompt, schema, [screening.movie_hash(p) for p in images]]
    )
    path = folder / f"{stem}-{key}.json"
    if path.exists():
        return read(path)
    instruction = prompt
    for attempt in range(3):
        value = planning.generate(instruction, schema, folder, images=images)
        try:
            planning.check(value, schema)
            if validate:
                validate(value)
        except ValueError as error:
            if attempt == 2:
                raise
            instruction = prompt + "\nCorrect this validation error: " + str(error)
            continue
        visual_review.save(path, value)
        return value


def motion_strip(movie, start, folder, name, mask_captions):
    """Two seconds at 8 Hz retain the path into and out of a gesture. Label the clip start separately."""
    path = folder / (name + ".jpg")
    if path.exists():
        return path
    mask = (
        ",drawbox=x=0:y=ih*.68:w=iw:h=ih*.25:color=black:t=fill"
        if mask_captions
        else ""
    )
    filt = "fps=8,scale=135:240" + mask + ",tile=8x2:nb_frames=16:padding=1"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-threads",
            "1",
            "-ss",
            str(start),
            "-i",
            str(movie),
            "-vf",
            filt,
            "-frames:v",
            "1",
            "-threads",
            "1",
            "-q:v",
            "3",
            "-y",
            str(path),
        ],
        check=True,
    )
    return path


def motion_evidence(sources, key):
    """Only treat a substitute stream as continuous when its identity and coverage are verified."""
    main = sources / (key + ".mp4")
    folder = sources / key
    proof = folder / "alignment.json"
    if not proof.exists():
        return (
            (main, {"mode": "full"})
            if main.is_file()
            else (None, {"mode": "storyboards"})
        )
    alignment = read(proof)
    if (
        main.is_file()
        and alignment.get("accepted")
        and screening.movie_hash(main) == alignment.get("sha256")
    ):
        return main, dict(alignment, mode="full")
    partial = folder / "partial.mp4"
    if partial.is_file() and screening.movie_hash(partial) == alignment.get("sha256"):
        triples = alignment.get("time_samples", [])
        # A different animation using the same speech can match a single frame by chance.
        # Require an unbroken run of high-confidence matches spanning at least twelve source seconds.
        if matched_runs(triples):
            return partial, dict(alignment, mode="partial")
    return None, {"mode": "storyboards"}


def matched_runs(samples):
    spans = []
    run = []
    for src, local, score in samples:
        if run and (
            score < 0.75 or src - run[-1][0] > 2.5 or not 0 < local - run[-1][1] <= 3.5
        ):
            if run[-1][0] - run[0][0] >= 12:
                spans.append(run)
            run = []
        if score >= 0.75:
            run.append((src, local))
    if run and run[-1][0] - run[0][0] >= 12:
        spans.append(run)
    return spans


def source_windows(duration, clock, fractions, rate=1, offset=0):
    times = []
    runs = matched_runs(clock.get("time_samples", []))
    for fraction in fractions:
        target = fraction * duration
        if clock.get("mode") == "partial":
            points = [pt for run in runs for pt in run if pt[0] <= run[-1][0] - 2.5]
            if not points:
                continue
            pair = min(points, key=lambda point: abs(point[0] - target))
            if abs(pair[0] - target) > duration * 0.13:
                continue
        elif clock.get("time_samples"):
            safe = [
                pt for pt in clock["time_samples"] if pt[1] + 2 <= clock["file_seconds"]
            ]
            pair = min(safe, key=lambda point: abs(point[0] - target))[:2]
        else:
            pair = target, max(0, target * rate + offset)
        if pair in times:
            continue
        times.append(pair)
    return times


def compare(
    candidate, outline_path, reference=None, rate=1, offset=0, assets=None, clock=None
):
    candidate = candidate.resolve()
    source = read(outline_path)
    manifest = read(candidate.parent / "screening.json")
    ident = screening.movie_hash(candidate)
    if manifest.get("sha256") and manifest["sha256"] != ident:
        raise ValueError("The narration manifest is for a different encode")
    root = candidate.parent / "comparison" / ident[:16]
    root.mkdir(parents=True, exist_ok=True)
    audio = candidate.parent / "audio-checks.json"
    if not audio.exists() or read(audio)["sha256"] != ident:
        screening.inspect(candidate, assets)
    lines = manifest["lines"]
    readings = []
    for i in range(0, len(lines), 3):
        group = lines[i : i + 3]
        pictures = []
        keys = []
        for j, line in enumerate(group, i):
            folder = root / f"line-{j+1:02}"
            folder.mkdir(exist_ok=True)
            jpg = folder / "frames.jpg"
            pictures.append(
                jpg
                if jpg.exists()
                else visual_review.sheet(candidate, line, folder, "ffmpeg")
            )
            keys.append(f"line-{j+1:02}")

        def check(observation):
            if [r["id"] for r in observation["lines"]] != keys:
                raise ValueError(
                    "Give a separate silent observation for each requested ID, in order."
                )

        schema = planning.obj(
            lines=planning.arr(
                planning.obj(id=planning.S, visible=planning.S, unclear=planning.S)
            )
        )
        obs = model_reading(
            root,
            keys[0],
            visual_review.OBSERVE
            + "\nEach attached sheet is one successive narrated interval, in this order: "
            + ", ".join(keys)
            + ". You do not have the script. Report each sheet separately.",
            schema,
            pictures,
            check,
        )
        for line, row in zip(group, obs["lines"]):
            readings.append(
                dict(**row, start=line["start"], end=line["end"], spoken=line["say"])
            )
    visual_review.save(root / "silent-observations.json", readings)
    anchors = [0.13, 0.48, 0.83]
    candidate_seconds = manifest["frames"] / manifest["fps"]
    strips = []
    for index, fraction in enumerate(anchors):
        at = round(fraction * candidate_seconds, 2)
        strips.append(motion_strip(candidate, at, root, f"candidate-{index}", True))
    source_hash = screening.movie_hash(reference) if reference else None
    clock = clock or {"mode": "full" if reference else "storyboards"}
    windows = (
        source_windows(source["duration"], clock, anchors, rate, offset)
        if reference
        else []
    )
    for index, (canonical, at) in enumerate(windows):
        strips.append(
            motion_strip(
                reference, at, root, f"source-{source_hash[:10]}-{index}-{at:.2f}", True
            )
        )
    motion_context = (
        (
            "The remaining sheets are genuine reference moving footage at original seconds "
            + ", ".join(f"{original:.1f}" for original, _ in windows)
            + "."
        )
        if windows
        else "Only candidate moving footage is available."
    )
    prompt = (
        "Compare the motion in these chronological strips. Each sheet is two seconds at eight "
        "samples per second, across then down. The first three are the candidate near 13%, 48% and "
        "83% of its runtime. "
        + motion_context
        + " Comparable fractions can depict different events. "
        "Identify observable poses, pauses, changes of direction, occlusion and cutting. Never infer "
        "a contact or between-sample smoothness."
    )
    from tools.motion_trace import trace

    def temporal(path, fingerprint):
        receipt = root / ("trace-" + fingerprint[:16] + ".json")
        if not receipt.exists():
            visual_review.save(receipt, trace(path))
        return read(receipt)

    traces = {"candidate": temporal(candidate, ident)}
    if reference:
        traces["reference"] = temporal(reference, source_hash)
    motion = model_reading(
        root,
        "motion",
        prompt,
        planning.obj(candidate=planning.S, reference=planning.S, limits=planning.S),
        strips,
    )

    def one(r):
        if [a["id"] for a in r["lines"]] != [a["id"] for a in readings]:
            raise ValueError(
                "Assess every supplied interval, in order, using its exact ID."
            )
        if r["verdict"] == "meets_reference" and (
            clock["mode"] != "full"
            or any(a["status"] != "supported" for a in r["lines"])
            or r["main_gaps"]
        ):
            raise ValueError(
                "A film with missing or unclear evidence requires revision."
            )
        if any(
            a["source_second"] < 0
            or a["source_second"] > source["duration"]
            or not 0 <= a["candidate_second"] <= candidate_seconds
            for a in r["examples"]
        ):
            raise ValueError("Use real source times for your examples.")
        if len(r["examples"]) < 2:
            raise ValueError("Identify at least two timecoded comparisons.")

    from tools.reference_motion import read_performance

    source_action = read_performance(outline_path, reference, clock)
    info = dict(
        source=source,
        moving_reference_readings=source_action,
        candidate=readings,
        motion=motion,
        reference_motion_coverage=clock["mode"],
        reference_motion_source_seconds=[a for a, b in windows],
    )
    schema = planning.obj(
        verdict=planning.choices("meets_reference needs_revision"),
        lines=planning.arr(
            planning.obj(
                id=planning.S,
                status=planning.choices("supported unclear conflicting"),
                reason=planning.S,
            )
        ),
        narrative=planning.S,
        blocking_and_props=planning.S,
        sets_and_camera=planning.S,
        performance=planning.S,
        examples=planning.arr(
            planning.obj(
                source_second=planning.N,
                candidate_second=planning.N,
                observation=planning.S,
            )
        ),
        main_gaps=planning.arr(planning.S),
    )
    instruction = (
        "Judge the finished movie as a skeptical animation editor. The candidate entries each pair a "
        "blind observation with what the viewer hears at that exact time. Compare the 12–18 ordered source "
        "events to the entire candidate. Test the rule, motive, links, ending, comic callbacks; observer "
        "must see any key handover, disappearance, change of location or writing. Fail an illustrated "
        "reaction when narration promises a specific action. Grade each candidate interval. Report at "
        "least two real timed source/candidate comparisons, exact object or visual discrepancy. Flag "
        "sources of uncertainty. Use needs_revision for unreadable staging, omitted plot or insufficient "
        "motion evidence. A partial reference cannot confirm performance across the entire film. State when a new setting is a purposeful adaptation.\n"
        + json.dumps(info, ensure_ascii=False)
    )
    result = model_reading(root, "verdict", instruction, schema, validate=one)
    if screening.movie_hash(candidate) != ident:
        raise ValueError("The candidate changed during comparison.")
    data = dict(
        result,
        source_sha256=source_hash,
        source_outline_sha256=screening.movie_hash(outline_path),
        candidate_sha256=ident,
        source_motion_line_windows=(
            len(source_action["windows"]) if source_action else 0
        ),
        source_motion_available=bool(windows),
        source_motion_coverage=clock["mode"],
        motion_windows=windows,
        lines_reviewed=len(lines),
        seconds=candidate_seconds,
        frame_count=manifest["frames"],
        fps=manifest["fps"],
        motion=motion,
        temporal=traces,
    )
    visual_review.save(root / "result.json", data)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("movie", type=Path)
    parser.add_argument("outline", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--rate", type=float, default=1)
    parser.add_argument("--offset", type=float, default=0)
    parser.add_argument("--assets", type=Path)
    a = parser.parse_args()
    print(
        compare(a.movie, a.outline, a.reference, a.rate, a.offset, a.assets)["verdict"]
    )
