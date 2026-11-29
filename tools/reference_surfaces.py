"""Bind a repeated story feature to the actual supporting part of each designed asset."""

import json
from copy import deepcopy
from film import continuity, ensemble, planning, screening
from film.surface_patterns import validate
from tools.compare_screening import model_reading, read


def design(job, items, beats):
    options = [
        p
        for p in items
        if p["kind"] == "custom"
        and any(a["shape"] in ("sphere", "box") for a in p["parts"])
    ]
    if not options:
        return {}
    source = [(b["line"], b["visible"]) for b in beats]
    pages = sorted((job / "source").glob("source-*.jpg")) or sorted(
        (job / "source").glob("page-*.jpg")
    )
    pages = pages[:2]
    key = continuity.signature(
        [source, options, [screening.movie_hash(f) for f in pages], "gaze-v2"]
    )
    path = job / "surface-design.json"
    if path.is_file() and read(path)["digest"] == key:
        return read(path)["bindings"]
    ids = {p["id"]: p for p in options}
    sch = planning.obj(
        bindings=planning.arr(
            planning.obj(prop=planning.S, pattern=deepcopy(ensemble.SURFACE_PATTERN))
        )
    )
    # Geometry from older plans may have no gaze information.
    sch["properties"]["bindings"]["items"]["properties"]["pattern"]["required"] = list(
        ensemble.SURFACE_PATTERN["properties"]
    )
    prompt = (
        "Find any physical prop explicitly described as having a repeated field of eyes, studs or spots on one "
        "supporting surface that would be illegible or missing with the present design. Return an empty list when "
        "this is unrelated to the story. Never use a pattern to stand in for a crowd, a row of objects or separate "
        "people. Bind to the one-based index of the supporting head or panel (a sphere or box), not an individual existing "
        "eye, and pick the correct count, base and detail colours from the attached original pictures. The base forms the outer eye and detail forms a pupil inside it. For eyes looking independently use roaming gaze; otherwise use fixed. Use both eyes and pupils for an eye motif. Repeat a binding "
        "for matching physical instances across sets where needed, and avoid duplicate bindings.\n"
        + json.dumps(dict(props=options, story=source), ensure_ascii=False)
    )

    def check(data):
        seen = set()
        for entry in data["bindings"]:
            actor = entry["prop"]
            if actor not in ids or actor in seen:
                raise ValueError("Select each existing prop at most once.")
            validate(ids[actor], entry["pattern"])
            seen.add(actor)

    result = model_reading(
        job, "surface-bindings", prompt, sch, images=pages, validate=check
    )
    bindings = {r["prop"]: [r["pattern"]] for r in result["bindings"]}
    planning.save(path, dict(digest=key, bindings=bindings))
    return bindings
