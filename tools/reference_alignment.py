"""Match retold actions to the pictured original events before directing their cameras."""

import json
from film import continuity, planning
from tools.compare_screening import model_reading, read


def check_map(data, count, events):
    entries = data["mapping"]
    if [entry["line"] for entry in entries] != list(range(1, count + 1)):
        raise ValueError("Give exactly one mapping for each retold line in order.")
    for entry in entries:
        keys = entry["events"]
        if (
            len(keys) > 3
            or len(keys) != len(set(keys))
            or any(n < 1 or n > events for n in keys)
        ):
            raise ValueError(
                "Choose up to three distinct existing source event numbers."
            )


def align(job, outline, beats, motion=None):
    narrative = [(i + 1, b["line"], b["visible"]) for i, b in enumerate(beats)]
    key = continuity.signature(
        [narrative, outline["beats"], (motion or {}).get("source_sha256")]
    )
    target = job / "source-event-map.json"
    if target.is_file() and read(target).get("digest") == key:
        return read(target)["mapping"]
    sch = planning.obj(
        mapping=planning.arr(
            planning.obj(line=planning.I, events=planning.arr(planning.I))
        )
    )
    prompt = (
        "Align each retold line with up to three actual events in the creator's story, in the order "
        "their actions happen. Use identities, props, decisions and the reveal to match their meaning, "
        "including a flashback or a repeated location. Never align by proportional row numbers. A new "
        "detail with no corresponding source event gets an empty array. Each supplied story event "
        "has a one-based position. Return every line in the retelling exactly once.\n"
        + json.dumps(
            dict(original=list(enumerate(outline["beats"], 1)), retelling=narrative),
            ensure_ascii=False,
        )
    )
    result = model_reading(
        job,
        "source-events",
        prompt,
        sch,
        validate=lambda v: check_map(v, len(beats), len(outline["beats"])),
    )
    planning.save(target, dict(digest=key, **result))
    return result["mapping"]


def shot_reference(outline, events, motion):
    observed = {w["id"]: w for w in (motion or {}).get("windows", [])}
    return [
        dict(outline["beats"][n - 1], motion=observed.get(f"event-{n:02}"))
        for n in events
    ]
