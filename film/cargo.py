"""Stage and carry a visible item between the loading points on two props."""

from math import cos, sin, radians, dist


def socket(prop):
    for s in prop.get("sockets", []):
        if s["id"] == "cargo":
            return s["at"]
    defaults = {"stand": (0, 0, 0.915), "bench": (0, 0, 0.595), "balloon": (0, -0.61, 0.715)}
    if prop["kind"] in defaults:
        return defaults[prop["kind"]]
    raise ValueError(f"Give {prop['id']} a cargo socket on its visible loading surface.")


def configure(shot, action, props, before):
    src, item, dst = (action[k] for k in ("actor", "subject", "target"))
    if len({src, item, dst}) != 3 or any(
        k not in props or props[k]["place"] != shot["place"] for k in (src, item, dst)
    ):
        raise ValueError("A cargo transfer needs three distinct, local props.")
    for k in (src, dst):
        if (
            before[k]["anchor"]
            or before[k].get("absent")
            or any(e["anchor"] or e.get("absent") for e in shot["events"] if e["id"] == k)
        ):
            raise ValueError("Keep the two cargo supports visible on independent world-space paths.")
    if any(e["id"] == item for e in shot["events"]):
        raise ValueError("The cargo action controls the item throughout its shot.")
    prior = shot.get("cargo_routes", {}).get(item, [])
    previous = prior[-1]["target"] if prior else before[item].get("dock")
    if previous and previous != src:
        raise ValueError("The cargo must leave the support that received it.")
    if not previous:
        s = before[src]
        x, y, z = socket(props[src])
        u = radians(s["spin"])
        scale = props[src]["scale"]
        at = [
            s["to"][0] + scale * (x * cos(u) - y * sin(u)),
            s["to"][1] + scale * (x * sin(u) + y * cos(u)),
            s["to"][2] + scale * z,
        ]
        if (
            before[item]["anchor"]
            or before[item].get("absent")
            or dist(at, before[item]["to"]) > 0.22 * scale
        ):
            raise ValueError(f"Place {item} at the cargo socket of {src} before moving it.")
    shot.setdefault("cargo_sockets", {}).update({k: socket(props[k]) for k in (src, dst)})
    shot.setdefault("cargo_routes", {}).setdefault(item, []).append(action)
