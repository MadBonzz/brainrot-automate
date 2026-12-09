"""Compile spoken physical relationships into reusable, timed stage instructions."""

from copy import deepcopy
from math import dist, hypot
from .blocking import position
from . import cargo


def movement_fraction(actor, t):
    start, end = actor["start"], actor["end"]
    u = max(0, min(1, (t - start) / (end - start)))
    return u * u * (3 - 2 * u)


def check_space(actors, heights, rules, props):
    # Include action endpoints and intermediate positions even on very short moves.
    times = {0, 1}
    for a in actors:
        times.update(a["start"] + (a["end"] - a["start"]) * i / 64 for i in range(65))
    for t in sorted(times):
        marks = []
        for a in actors:
            x, y = position(a, t)
            low, high = a.get("lift", (0, 0))
            z = low + movement_fraction(a, t) * (high - low)
            h = heights[a["id"]]
            if a.get("mount", {}).get("prop"):
                continue  # The carrier's evaluated trajectory is checked after baking the mount.
            marks.append((a["id"], x, y, z, h))
        check_marks(marks, rules, props, t)


def check_marks(marks, rules, props, t):
    earlier = []
    for name, x, y, z, h in marks:
        for other, ox, oy, oz, oh in earlier:
            if z + 2.42 * h <= oz or oz + 2.42 * oh <= z:
                continue
            if hypot(ox - x, oy - y) < 0.46 * (h + oh):
                raise ValueError(f"{name} and {other} overlap near {t:.2f}. Separate their marks or paths.")
        earlier.append((name, x, y, z, h))
        for rule in rules:
            if name in rule["exceptions"]:
                continue
            p = props[rule["boundary"]]
            px, py = p["at"][:2]
            scale = p["scale"]
            if p["kind"] == "ring_boundary":
                clearance = 3 * scale - hypot(x - px, y - py)
            else:
                clearance = y - py
            if rule["side"] in ("outside", "front"):
                clearance *= -1
            if clearance < 0.52 * h + 0.09 * scale:
                raise ValueError(
                    f"{name} touches or crosses {p['id']} at {t:.2f}; keep the whole footprint on the {rule['side']} side."
                )


def mounts(shot, props, before, heights):
    result = []
    for actor in shot["actors"]:
        mount = actor.get("mount", {})
        name, socket = mount.get("prop", ""), mount.get("socket", "")
        if not name and not socket:
            continue
        prop = props.get(name)
        if not prop or prop["place"] != shot["place"] or not socket:
            raise ValueError("Mount needs a local carrier and a named socket.")
        sockets = {entry["id"]: entry for entry in prop.get("sockets", [])}
        if prop["kind"] == "balloon":
            sockets["basket"] = dict(at=[0, 0, 0.13], size=[1.59, 1.26, 3.05])
        if socket not in sockets:
            raise ValueError(f"Missing passenger space {name}.{socket}")
        entry = sockets[socket]
        if (
            len(entry["size"]) != 3
            or len(entry["at"]) != 3
            or any(
                d * prop["scale"] < bound * heights[actor["id"]]
                for d, bound in zip(entry["size"], (1.18, 0.71, 2.57))
            )
        ):
            raise ValueError(f"{name}.{socket} has insufficient space for {actor['id']}.")
        if before[name]["anchor"] or any(e["anchor"] for e in shot["events"] if e["id"] == name):
            raise ValueError("An occupied carrier needs an independent world-space trajectory.")
        if any(m["prop"] == name and m["socket"] == socket for m in result):
            raise ValueError("Two passengers cannot occupy the same socket.")
        if actor["at"] != actor["to"] or actor.get("lift", [0, 0]) != [0, 0]:
            raise ValueError("Passenger travel is driven by the carrier.")
        result.append(
            dict(actor=actor["id"], prop=name, socket=socket, offset=[x * prop["scale"] for x in entry["at"]])
        )
    return result


def compile_shot(shot, heights, props, before):
    if "physical" not in shot:
        return shot
    shot = deepcopy(shot)
    spec = shot["physical"]
    actors = {a["id"]: a for a in shot["actors"]}
    if not actors.keys() <= heights.keys():
        raise ValueError("Every onstage performer needs a known cast identity.")
    shot["mounts"] = mounts(shot, props, before, heights)
    rules = spec["boundaries"]
    for rule in rules:
        prop = props.get(rule["boundary"], {})
        expected = "ring_boundary" if rule["side"] in ("inside", "outside") else "straight_boundary"
        if prop.get("kind") != expected or prop.get("place") != shot["place"]:
            raise ValueError(f"Boundary {rule['boundary']} must use {expected} in the current set.")
        state = before[prop["id"]]
        if (
            state["anchor"]
            or state["spin"]
            or state["to"] != prop["at"]
            or any(e["id"] == prop["id"] for e in shot["events"])
        ):
            raise ValueError("A marked zone needs a stationary, unrotated boundary.")
        if not set(rule["exceptions"]) <= actors.keys():
            raise ValueError("Identify the onstage actor whose crossing is permitted.")
    check_space(shot["actors"], heights, rules, props)
    links = []
    contacts = []
    previous_end = 0
    for action in sorted(spec["actions"], key=lambda a: a["start"]):
        kind = action["kind"]
        actor, subject, target = action["actor"], action["subject"], action["target"]
        start, end = action["start"], action["end"]
        if not 0 <= start < end <= 1:
            raise ValueError("A physical action needs increasing times within its shot.")
        # A spontaneous disappearance needs a subject, but no second person to cause it.
        performer_vanish = kind == "vanish" and subject in actors
        if (
            (kind not in ("convey", "vanish") and actor not in actors)
            or (kind == "vanish" and actor and actor not in actors)
            or (not performer_vanish and (subject not in props or props[subject]["place"] != shot["place"]))
        ):
            raise ValueError(f"Unknown performer or local evidence object for {kind}.")
        if start < previous_end:
            raise ValueError("Stage compound claims in order so each has a readable camera interval.")
        previous_end = end
        seen = {actor, subject}
        if kind == "convey":
            cargo.configure(shot, action, props, before)
            seen.add(target)
        elif kind == "handoff":
            if target not in actors or target == actor:
                raise ValueError("A handoff needs two different onstage owners.")
            events = [e for e in shot["events"] if e["id"] == subject and e["end"] <= start]
            old = events[-1] if events else before[subject]
            if old["anchor"].partition("@")[0] != actor or "wrist" not in old["anchor"]:
                raise ValueError(f"{actor} must visibly hold {subject} before handing it over.")
            if any(
                e["id"] == subject and max(start, e["start"]) < min(end, e["end"]) for e in shot["events"]
            ):
                raise ValueError("An item cannot have conflicting owners during a transfer.")
            side = 1 if position(actors[actor], end)[0] >= position(actors[target], end)[0] else -1
            shot["events"].append(
                dict(
                    id=subject,
                    anchor=f"{target}@wrist{side}",
                    to=[0, -0.12, -0.05],
                    start=start,
                    end=end,
                    spin=0,
                    text=old["text"],
                )
            )
            if dist(position(actors[actor], end), position(actors[target], end)) > 1.9 * max(
                heights[actor], heights[target]
            ):
                raise ValueError("Bring both performers within arm's reach for the handoff.")
            contacts.append(
                dict(action, giver_joint=old["anchor"].split("@")[1], receiver_joint=f"wrist{side}")
            )
            seen.add(target)
        elif kind == "tether":
            if target not in props or target == subject or props[target]["place"] != shot["place"]:
                raise ValueError(
                    "Stage a distinct anchor and the visible destination/environment of the pull."
                )
            a = actors[actor]
            z0, z1 = a.get("lift", (0, 0))
            travel = dist(
                [*position(a, start), z0 + (z1 - z0) * movement_fraction(a, start)],
                [*position(a, end), z0 + (z1 - z0) * movement_fraction(a, end)],
            )
            if travel < 0.45 * heights[actor]:
                raise ValueError("A pulled performer must actually travel during the tether action.")
            links.append(action)
            seen.add(target)
        elif kind == "display":
            if (
                props[subject]["kind"] != "video_display"
                or not props[subject].get("depicts")
                or props[subject]["depicts"] != target
            ):
                raise ValueError("The screen must contain the named cast member's likeness.")
            seen = {subject}
        elif performer_vanish:
            shot.setdefault("hidden_after", {})[subject] = (start + end) / 2
            seen = {subject}
        elif kind in ("vanish", "inscribe", "append"):
            prior = [e for e in shot["events"] if e["id"] == subject and e["end"] <= start]
            state = prior[-1] if prior else before[subject]
            if state.get("absent") or (
                kind in ("inscribe", "append")
                and (
                    not target.strip()
                    or state["text"] == target
                    or props[subject]["kind"] not in ("board", "scoreboard", "paper", "signal", "skytype", "parcel", "elevator")
                )
            ):
                raise ValueError(
                    "The prop must start visible and the new inscription must change readable lettering."
                )
            if any(
                e["id"] == subject and max(start, e["start"]) < min(end, e["end"]) for e in shot["events"]
            ):
                raise ValueError("Remove the overlapping physical change.")
            change = dict(id=subject, **{k: state[k] for k in ("to", "spin", "text", "anchor")})
            change.update(start=start + (end - start) * 0.40, end=start + (end - start) * 0.55)
            if kind == "append":
                if "\n" in target or target.strip() in state["text"].splitlines():
                    raise ValueError("Append needs one new entry that is absent from the panel.")
                change["text"] = "\n".join(filter(None, (state["text"], target.strip())))
            elif kind == "vanish":
                change["absent"] = True
            else:
                change["text"] = target
            shot["events"].append(change)
            seen = {subject}
        cover_start = start if start > 0.12 else 0
        cover_end = end if end < 0.88 else 1
        for at in (cover_start, cover_end):
            if 0 < at < 1 and not any(abs(c["start"] - at) < 1e-7 for c in shot["cameras"]):
                active = next(c for c in reversed(shot["cameras"]) if c["start"] < at)
                shot["cameras"].append(dict(active, start=at))
                shot["cameras"].sort(key=lambda c: c["start"])
        for cam, stop in zip(shot["cameras"], [c["start"] for c in shot["cameras"][1:]] + [1]):
            if min(stop, cover_end) <= max(cam["start"], cover_start):
                continue
            if cam.get("vista", "stage") != "stage":
                raise ValueError(f"A cutaway replaces the evidence for {kind}.")
            cam.update(
                focus=list(dict.fromkeys([subject, *sorted(seen - {subject})])), move="follow", reactions=[]
            )
            if kind == "tether":
                cam["detail"] = dict(kind="tether", subject=subject, actor=actor)
            if kind == "handoff":
                cam.update(
                    detail=dict(kind="grasp", wrists=[old["anchor"], f"{target}@wrist{side}"]),
                    size=1.48,
                    angle=0,
                    elevation=5,
                    drift=0,
                )
            if kind == "vanish":
                cam.update(move="hold", drift=0, detail=dict(kind="vanish", subject=subject))
            if kind in ("inscribe", "append"):
                cam.update(size=max(1.4, 2.65 * props[subject]["scale"]), angle=0, elevation=2, drift=0)
            if kind == "display":
                cam.update(
                    detail=dict(kind="panel"),
                    size=max(0.48, 2.03 * props[subject]["scale"]),
                    angle=0,
                    elevation=0,
                    drift=0,
                )
    shot["events"].sort(key=lambda e: e["start"])
    shot["contacts"] = contacts
    shot["links"] = links
    return shot


def compile_direction(direction):
    heights = {a["id"]: a["height"] for a in direction["looks"]}
    props = {p["id"]: p for p in direction["props"]}
    before = {p["id"]: dict(to=p["at"], anchor="", spin=0, text=p["text"]) for p in direction["props"]}
    shots = []
    active = {}
    called = {
        a["subject"]
        for sh in direction["shots"]
        for a in sh.get("physical", {}).get("actions", [])
        if a["kind"] == "display"
    }
    connected = set()
    for shot in direction["shots"]:
        if "physical" in shot:
            zone = active.setdefault(shot["place"], {})
            for boundary in shot["physical"].get("retire_boundaries", []):
                zone.pop(boundary, None)
            # Exceptions apply only to the named shot; the geography survives cuts away.
            current = {r["boundary"]: r for r in shot["physical"]["boundaries"]}
            zone.update({k: dict(r, exceptions=[]) for k, r in current.items()})
            shot = dict(shot, physical=dict(shot["physical"], boundaries=list((zone | current).values())))
        staged = compile_shot(shot, heights, props, before)
        power = {
            p: (dict(start=0) if p in connected else None)
            for p in called
            if p in props and props[p]["place"] == shot["place"]
        }
        for action in staged.get("physical", {}).get("actions", []):
            name = action["subject"]
            if action["kind"] == "display" and name not in connected:
                power[name] = dict(start=action["start"] + 0.15 * (action["end"] - action["start"]))
                connected.add(name)
        if power:
            staged = dict(staged, screen_power=power)
        existing = {
            k: v["dock"] for k, v in before.items() if v.get("dock") and props[k]["place"] == shot["place"]
        }
        if existing:
            staged = dict(staged, initial_cargo=existing)
        shots.append(staged)
        for event in staged["events"]:
            before[event["id"]] = event
        for item, route in staged.get("cargo_routes", {}).items():
            before[item] = dict(before[item], dock=route[-1]["target"])
    return dict(direction, shots=shots)
