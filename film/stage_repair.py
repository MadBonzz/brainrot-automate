"""Repair a rejected generated setup using the actual Blender finding and its neighboring shots."""

import json
from pathlib import Path

from . import continuity, ensemble, ensemble_movie, planning, screening


def render(
    job,
    story,
    design,
    quality,
    blender,
    ffmpeg,
    assets,
    directory,
    names,
    storyboard=False,
    prepare_only=False,
    generated=False,
):
    for attempt in range(3):
        try:
            return ensemble_movie.render(
                job,
                story,
                design,
                quality,
                blender,
                ffmpeg,
                assets,
                directory,
                names,
                storyboard,
                prepare_only,
            )
        except RuntimeError as error:
            output = job / quality
            log = output / "blender.log"
            if not str(error).startswith("Blender stopped.") or not log.exists():
                raise
            lines = log.read_text(encoding="utf8", errors="replace").splitlines()
            reason = next((s for s in reversed(lines[-32:]) if s.startswith("ValueError: ")), None)
            if reason is None:
                raise
            # A previous encode may predate the plan that just failed.
            old = output / "movie.mp4"
            if old.is_file():
                old.replace(output / ("previous-" + screening.movie_hash(old)[:16] + ".mp4"))
            timeline = json.loads((output / "timeline.json").read_text(encoding="utf8"))
            failed = next((i for i, s in enumerate(timeline["shots"]) if not Path(s["clip"]).is_file()), None)
            if failed is None or attempt == 2 or not generated or storyboard or prepare_only:
                raise ValueError(f"{reason} See {log}") from error
            design = repair(job, story, design, failed, reason)


def repair(job, story, design, index, reason):
    claims = continuity.claims(job, story)["beats"]
    prompt = (
        "Blender evaluated this shot and found a physical or camera obstruction. "
        "Repair the failing shot and its supporting prop layout. Keep all prop IDs, cast, text, "
        "world rules and narration. Leave unrelated props at their current positions. "
        "Honor physical claims at the spoken instant. Give a screen or text panel a clear "
        "line of sight without putting the camera inside objects. Return props and the corrected shot.\n"
        + json.dumps(
            dict(
                failure=reason,
                beat=story["beats"][index],
                required=claims[index],
                props=design["props"],
                places=design["places"],
                looks=design["looks"],
                previous=design["shots"][index - 1] if index else None,
                shot=design["shots"][index],
                following=design["shots"][index + 1 : index + 2],
            )
        )
    )

    def patched(result):
        shots = list(design["shots"])
        shots[index] = result["shot"]
        return dict(design, props=result["props"], shots=shots)

    def validate(result):
        if {p["id"] for p in result["props"]} != {p["id"] for p in design["props"]}:
            raise ValueError("Preserve the existing prop identities.")
        trial = patched(result)
        ensemble.check_direction(trial, story)
        continuity.check_coverage(claims, trial["shots"])

    result = planning.stage(
        job,
        "reblock-" + continuity.signature(prompt),
        planning.obj(props=planning.arr(ensemble.PROP), shot=ensemble.SHOT),
        prompt,
        validate,
    )
    design = patched(result)
    planning.save(job / "direction.json", design)
    return design
