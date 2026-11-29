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
    attempts = {}
    while True:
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
            reason = next(
                (s for s in reversed(lines[-32:]) if s.startswith("ValueError: ")), None
            )
            if reason is None:
                raise
            # A previous encode may predate the plan that just failed.
            old = output / "movie.mp4"
            if old.is_file():
                old.replace(
                    output / ("previous-" + screening.movie_hash(old)[:16] + ".mp4")
                )
            timeline = json.loads((output / "timeline.json").read_text(encoding="utf8"))
            failed = next(
                (
                    i
                    for i, s in enumerate(timeline["shots"])
                    if not Path(s["clip"]).is_file()
                ),
                None,
            )
            if (
                failed is None
                or attempts.get(failed, 0) >= 3
                or not generated
                or storyboard
                or prepare_only
            ):
                raise ValueError(f"{reason} See {log}") from error
            attempts[failed] = attempts.get(failed, 0) + 1
            design = repair(job, story, design, failed, reason)


def repair(job, story, design, index, reason):
    claims = continuity.claims(job, story)["beats"]
    from copy import deepcopy

    p = planning
    original = design["shots"][index]
    local = [prop for prop in design["props"] if prop["place"] == original["place"]]
    actors = [a["id"] for a in original["actors"]]
    cast = [a["id"] for a in design["looks"]]
    names = [a["id"] for a in local]
    enum = lambda values: {"type": "string", "enum": list(dict.fromkeys(values))}
    obs = p.obj(
        id=enum(names or [""]),
        at=p.arr(p.N),
        depicts=enum(["", *[x["id"] for x in design["looks"]]]),
    )
    position = p.obj(
        id=enum(cast),
        at=p.arr(p.N),
        to=p.arr(p.N),
        lift=p.arr(p.N),
        pitch=p.arr(p.N),
        look_at=enum(["", *cast, *names]),
    )
    event = p.obj(
        id=enum(names or [""]),
        anchor=p.S,
        to=p.arr(p.N),
        text=p.S,
        spin=p.N,
        start=p.N,
        end=p.N,
    )
    camera = p.obj(
        start=p.N,
        focus=p.arr(enum(cast + names)),
        size=p.N,
        angle=p.N,
        elevation=p.N,
        drift=p.N,
        move=p.choices("hold follow punch reveal arc"),
    )
    physical = ensemble.SHOT["properties"]["physical"]["properties"]["actions"]
    schema = p.obj(
        prop_edits=p.arr(obs),
        marks=p.arr(position),
        events=p.arr(event),
        cameras=p.arr(camera),
        actions=physical,
    )
    context = dict(
        failure=reason,
        spoken=story["beats"][index],
        required=claims[index],
        props=local,
        cast=design["looks"],
        shot=original,
        prior=design["shots"][index - 1] if index else None,
        following=design["shots"][index + 1 : index + 2],
    )
    prompt = (
        "The already-rendered setup failed a real geometry check. Give a minimal, filmable correction. "
        "Retain the evidence for the actual spoken words. A disappearance may target a present person "
        "as well as a local object. Film the person leaving or disappearing, not their blanket. "
        "An uncaused disappearance may have an empty actor. Use a tether only when the words or "
        "picture require a real pull line. Show a wagon actually traveling using a prop motion event. "
        "Move a blocking prop or actor apart, turn the set or change camera composition, and allow "
        "at least 0.12 of the passage for the before and after of each change. "
        "A known cast member who was missing can be added via marks. The geometry and identity must match the spoken subject. For a creature climbing from one person to another, animate the same creature between distinct head or spine anchors with consecutive events and a camera on the transfer. "
        "Only list edited existing props and actor marks. Reproduce the entire corrected events, cameras "
        "and actions list for this single setup. No invented labels. Do not modify the story. "
        "For handoffs, start the object on the giving wrist, bring marks within physical reach, "
        "clear both hands in the insert, end in the other wrist. Use sorted non-overlapping cues. "
        "For an inscription, supply literal new lettering and a board that actually starts in its former state. "
        "Durations are fractions 0 <= start < end <= 1. Actor at/to are 2D; prop positions are 3D. "
        "Use no imaginary subjects or placeholder actions. Empty arrays are valid.\n"
        + json.dumps(context)
    )

    def patched(result):
        trial = deepcopy(design)
        shot = trial["shots"][index]
        for edit in result["prop_edits"]:
            target = next(x for x in trial["props"] if x["id"] == edit["id"])
            target["at"] = edit["at"]
            if edit["depicts"]:
                target["depicts"] = edit["depicts"]
        edits = {a["id"]: a for a in result["marks"]}
        for actor in shot["actors"]:
            actor.update(edits.get(actor["id"], {}))
        for name, mark in edits.items():
            if name not in actors:
                shot["actors"].append(
                    dict(
                        mark,
                        start=0,
                        end=1,
                        facing=0,
                        end_facing=0,
                        mood="calm",
                        cues=[],
                    )
                )
        shot["events"] = result["events"]
        shot["cameras"] = result["cameras"]
        if result["actions"] or "physical" in shot:
            shot["physical"] = dict(
                shot.get("physical", {"boundaries": []}), actions=result["actions"]
            )
        return trial

    def validate(result):
        trial = patched(result)
        ensemble.check_direction(trial, story)
        # An unaffected passage cannot be repaired by modifying this setup.
        continuity.check_coverage([claims[index]], [trial["shots"][index]])

    result = planning.stage(
        job,
        "reblock-" + continuity.signature([schema, prompt]),
        schema,
        prompt,
        validate,
        attempts=5,
    )
    design = patched(result)
    planning.save(job / "direction.json", design)
    return design
