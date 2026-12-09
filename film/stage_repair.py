"""Repair a rejected generated setup using the actual Blender finding and its neighboring shots."""

import json
import re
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


def reachable_handoff(design, index):
    """Offer the object on the inward wrist of two separated, front-readable performers."""
    from copy import deepcopy
    from .blocking import position

    trial = deepcopy(design)
    shot = trial["shots"][index]
    cast = {a["id"]: a for a in shot["actors"]}
    heights = {a["id"]: a["height"] for a in trial["looks"]}
    actions = [
        a for a in shot.get("physical", {}).get("actions", []) if a["kind"] == "handoff"
    ]
    if len(actions) != 1:
        return None
    action = actions[0]
    left = cast[action["actor"]]
    right = cast[action["target"]]
    at = (action["start"] + action["end"]) / 2
    p_left, p_right = position(left, at), position(right, at)
    sign = 1 if p_left[0] <= p_right[0] else -1
    mid = [(p_left[i] + p_right[i]) / 2 for i in (0, 1)]
    gap = (heights[left["id"]] + heights[right["id"]]) * 0.52 + 0.09
    for actor, other, side in ((left, right, -sign), (right, left, sign)):
        if actor.get("mount", {}).get("prop") or actor.get("support", {}).get("prop"):
            return None
        actor.update(
            at=[mid[0] + side * gap / 2, mid[1]],
            to=[mid[0] + side * gap / 2, mid[1]],
            facing=0,
            end_facing=0,
            look_at=other["id"],
        )
    previous = [
        e
        for e in shot["events"]
        if e["id"] == action["subject"] and e["end"] <= action["start"]
    ]
    if previous:
        grip = max(previous, key=lambda e: e["end"])
        grip["anchor"] = f"{left['id']}@wrist{sign}"
        grip["to"] = [0, -0.11, -0.045]
    else:
        if action["start"] < 0.10:
            return None
        shot["events"].append(
            dict(
                id=action["subject"],
                anchor=f"{left['id']}@wrist{sign}",
                to=[0, -0.11, -0.045],
                text=next(
                    p["text"] for p in trial["props"] if p["id"] == action["subject"]
                ),
                spin=0,
                start=0,
                end=0.07,
            )
        )
        shot["events"].sort(key=lambda e: e["start"])
    return trial if trial != design else None


def repair_review(job, story, design, failed):
    """Collect all failed clauses for each setup, including any spoken pickup."""
    problems = {}
    for row in failed:
        match = re.fullmatch(r"beat-(\d+)(?:-pickup)?", row["id"])
        if not match or not 1 <= int(match[1]) <= len(design["shots"]):
            raise ValueError(f"Unknown screening line {row['id']}")
        problems.setdefault(int(match[1]) - 1, []).append(row)
    errors = []
    for index, notes in problems.items():
        try:
            design = repair(job, story, design, index, json.dumps(notes, ensure_ascii=False))
        except ValueError as exc:
            errors.append(f"Beat {index + 1}: {exc}")
    if errors:
        raise ValueError("Unresolved staging errors\n" + "\n".join(errors))
    return design


def repair(job, story, design, index, reason):
    claims = continuity.claims(job, story)["beats"]
    from copy import deepcopy

    if (
        "handoff contact cannot be reached" in reason
        or "two hands do not meet" in reason
    ):
        fitted = reachable_handoff(design, index)
        if fitted is not None:
            try:
                ensemble.check_direction(fitted, story)
                continuity.check_coverage([claims[index]], [fitted["shots"][index]])
            except ValueError:
                pass
            else:
                planning.save(job / "direction.json", fitted)
                return fitted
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
        cues=p.arr(ensemble.CUE),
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
        "The already-rendered setup failed the visual or geometry review. Give a minimal, filmable correction. "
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
