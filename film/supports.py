"""Compile named furniture relationships into rest poses in the same coordinates as its mesh."""
from copy import deepcopy

SURFACES = {"bed": .85, "bench": .595, "schooldesk": .98, "stand": .915}
POSES = ("free", "under", "seated", "standing", "lying")


def apply(direction):
    bindings = [(s, a, a["support"]) for s in direction["shots"] for a in s["actors"] if a.get("support", {}).get("prop")]
    if not bindings:
        return direction
    result = deepcopy(direction)
    props = {p["id"]: p for p in result["props"]}
    heights = {a["id"]: a["height"] for a in result["looks"]}
    for shot, actor, binding in bindings:
        p = props.get(binding["prop"])
        if not p or p["place"] != shot["place"] or p["kind"] not in SURFACES:
            raise ValueError("Furniture support must name a local bed, desk, bench or stand.")
        if any(e["id"] == p["id"] and (e["anchor"] or e["to"] != p["at"] or e["spin"]) for s in direction["shots"] for e in s["events"]):
            raise ValueError("Moving supports need a carrier socket and passenger mount.")
        if "under" in (binding["from_pose"], binding["to_pose"]):
            if p["kind"] != "bed":
                raise ValueError("The under pose needs a raised bed with an open front.")
            # Make room for this character before designing the sightline. The dimensions
            # stay the same through all cuts, including those that show the bed unoccupied.
            h = heights[actor["id"]]
            p["platform_rise"] = max(p.get("platform_rise", 0), 1.12*h/p["scale"] - .255)
    for shot in result["shots"]:
        for actor in shot["actors"]:
            binding = actor.get("support", {})
            if not binding.get("prop"):
                continue
            p = props[binding["prop"]]
            h = heights[actor["id"]]
            px, py, pz = p["at"]
            scale = p["scale"]
            top = pz + (SURFACES[p["kind"]] + p.get("platform_rise", 0)) * scale
            actor.setdefault("pitch", [0, 0])
            actor.setdefault("lift", [0, 0])
            for i,(field,state) in enumerate(zip(("at","to"),(binding["from_pose"],binding["to_pose"]))):
                if state == "free":
                    continue
                if state not in POSES:
                    raise ValueError(f"Unknown supported posture {state}")
                width = .48 * scale if p["kind"] == "bed" else .62 * scale
                x = px + max(-width*.50, min(width*.50, actor[field][0]-px))
                if state == "under":
                    # Head points to the front opening and feet stay inside the frame.
                    actor[field] = [x, py - 1.13*scale + 1.91*h]
                    actor["pitch"][i] = 86
                    actor["lift"][i] = pz + .40*h
                    actor["facing" if i==0 else "end_facing"] = 0
                elif state == "seated":
                    actor[field] = [x, py - (.83 if p["kind"]=="bed" else .34)*scale]
                    actor["pitch"][i] = 0
                    actor["lift"][i] = top - .89*h
                elif state == "lying":
                    actor[field] = [x, py-.86*scale]
                    actor["pitch"][i] = -86
                    actor["lift"][i] = top + .39*h
                else:
                    actor[field] = [x, py-.24*scale]
                    actor["pitch"][i] = 0
                    actor["lift"][i] = top
    return result
