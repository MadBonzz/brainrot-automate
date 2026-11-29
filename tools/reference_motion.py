"""Read moving reference footage at the story events used for comparison."""

from pathlib import Path
from film import continuity, planning, screening, visual_review
from tools.compare_screening import matched_runs, model_reading, motion_strip, read


def samples_for_events(events, clock, duration):
    output = []
    full = clock.get("mode", "full") == "full"
    aligned = clock.get("time_samples")
    available = clock.get("file_seconds", duration)
    matched = matched_runs(aligned or [])
    for i, event in enumerate(events):
        t = min(max(float(event["at"]) + 0.25, 0), duration - 2.25)
        if full and aligned:
            options = [
                (source, local)
                for source, local, score in aligned
                if score >= 0.70 and local + 2 <= available
            ]
        elif full:
            options = [(t, t)]
        else:
            options = [
                p
                for run in matched
                for p in run
                if p[0] <= run[-1][0] - 2.5 and p[1] + 2 <= available
            ]
        if not options:
            continue
        original, local = min(options, key=lambda p: abs(t - p[0]))
        if abs(original - t) <= 3:
            output.append((i + 1, original, local))
    return output


def read_performance(outline_path, movie, clock):
    if not movie:
        return None
    original = read(outline_path)
    fingerprint = screening.movie_hash(movie)
    plan = samples_for_events(original["beats"], clock, original["duration"])
    identity = continuity.signature(
        [fingerprint, plan, screening.movie_hash(outline_path)]
    )
    folder = outline_path.parent / ("moving-" + identity)
    folder.mkdir(parents=True, exist_ok=True)
    result = folder / "observations.json"
    if result.exists():
        return read(result)
    readings = []
    schema = planning.obj(
        windows=planning.arr(
            planning.obj(id=planning.S, visible=planning.S, uncertain=planning.S)
        )
    )
    for i in range(0, len(plan), 4):
        subset = plan[i : i + 4]
        names = [f"event-{j:02}" for j, t, local in subset]
        pictures = [
            motion_strip(movie, local, folder, name, True)
            for name, (j, t, local) in zip(names, subset)
        ]

        def ordered(data):
            if [v["id"] for v in data["windows"]] != names:
                raise ValueError("Read each event ID in order, once.")

        prompt = (
            "Read these silent two-second strips of the original animation. Each strip contains sixteen "
            "successive pictures, in reading order. Describe exactly what changes, who holds what, "
            "what the camera reveals, and where the action is uncertain. Ignore all subtitles and "
            "watermarks. Distinguish actual object travel, cuts, camera movement and character contact. "
            "The images correspond to these IDs in order: " + ", ".join(names)
        )
        obs = model_reading(folder, names[0], prompt, schema, pictures, ordered)
        for entry, (_, canonical, local) in zip(obs["windows"], subset):
            readings.append(dict(entry, canonical_second=canonical, media_second=local))
    data = dict(source_sha256=fingerprint, coverage=clock["mode"], windows=readings)
    visual_review.save(result, data)
    return data
