"""Geometry corrections shared by the ensemble stage and hand-directed takes (Blender)."""

import math
from itertools import combinations
import bpy
from mathutils import Matrix, Vector

UP = Vector((0, 0, 1))
DOWN = -UP


def clear_walkways(scene, bodies, allowed=()):
    """Bake a lateral detour around solid performers. Depth separation and lifts are preserved."""
    if len(bodies) < 2:
        return
    samples = []
    locals_by_frame = []
    for frame in range(1, scene.frame_end + 1):
        scene.frame_set(frame)
        locals_by_frame.append({k: o.location.copy() for k, (o, _) in bodies.items()})
        samples.append({k: o.matrix_world.translation.copy() for k, (o, _) in bodies.items()})
    memo = {k: [row[k].copy() for row in samples] for k in bodies}
    moving = {k: sum((r[k] - l[k]).length for l, r in zip(samples, samples[1:])) for k in bodies}
    changed = set()
    pairs = [p for p in combinations(bodies, 2) if frozenset(p) not in allowed]
    for _ in range(8):
        affected = False
        for a, b in pairs:
            if moving[a] > moving[b]:
                a, b = b, a
            _, ha = bodies[a]
            _, hb = bodies[b]
            radius = 0.51 * (ha + hb)
            for ix, (pa, pb) in enumerate(zip(memo[a], memo[b])):
                if pa.z + 2.36 * ha <= pb.z or pb.z + 2.36 * hb <= pa.z:
                    continue
                delta = (pb - pa).to_2d()
                if delta.length >= radius - 0.0001:
                    continue
                # Keep the same passing side before and after the point of closest approach.
                lo, hi = max(0, ix - 4), min(len(samples) - 1, ix + 4)
                travel = (samples[hi][b] - samples[lo][b]) - (samples[hi][a] - samples[lo][a])
                normal = Vector((-travel.y, travel.x))
                if normal.length < 0.001:
                    normal = delta.copy() if delta.length > 0.001 else Vector((1, 0))
                normal.normalize()
                if normal.dot(delta) < 0:
                    normal.negate()
                tangent2 = max(0, delta.length_squared - delta.dot(normal) ** 2)
                push = math.sqrt(max(0, radius**2 - tangent2)) - delta.dot(normal)
                pb.x += normal.x * push
                pb.y += normal.y * push
                changed.add(b)
                affected = True
        if not affected:
            break
    for a, b in pairs:
        _, ha = bodies[a]
        _, hb = bodies[b]
        for ix, (pa, pb) in enumerate(zip(memo[a], memo[b])):
            if (
                pa.z < pb.z + 2.36 * hb
                and pb.z < pa.z + 2.36 * ha
                and (pa - pb).to_2d().length < 0.51 * (ha + hb) - 0.001
            ):
                raise ValueError(f"Cannot clear {a} and {b} at frame {ix + 1}. Change the staging.")
    for ix, row in enumerate(samples):
        scene.frame_set(ix + 1)
        for key in changed:
            obj, _ = bodies[key]
            # Deltas are keyed independently of the original locomotion/parent tracks.
            shift = memo[key][ix] - row[key]
            if obj.parent:
                shift = obj.parent.matrix_world.to_3x3().inverted() @ shift
            obj.location = locals_by_frame[ix][key] + shift
            obj.keyframe_insert(data_path="location", frame=ix + 1)


def fit_headroom(scene, parts, objects, rigs):
    """Fit supported overhead geometry to the occupants of a raised deck in older native sets."""
    grouped = {}
    for part in parts:
        grouped.setdefault(part.get("parent"), []).append(part)
    for name, children in grouped.items():
        if name is None or name not in objects:
            continue
        decks = [
            p
            for p in children
            if p["kind"] == "box"
            and p["size"][2] < 0.26
            and min(p["size"][:2]) >= 1.05
            and abs(p["at"][2]) < 0.25
        ]
        struts = [
            p for p in children if p["kind"] == "box" and p["size"][2] > 1 and max(p["size"][:2]) < 0.16
        ]
        if len(decks) != 1 or len(struts) < 2:
            continue
        deck = decks[0]
        roof = [
            p
            for p in children
            if p["kind"] in ("box", "sphere", "cylinder") and p["at"][2] > 1.65 and min(p["size"][:2]) > 0.28
        ]
        if not roof:
            continue
        floor = deck["at"][2] + deck["size"][2] / 2
        ceiling = min(p["at"][2] - p["size"][2] / 2 for p in roof)
        required = ceiling
        for frame in range(1, scene.frame_end + 1):
            scene.frame_set(frame)
            inv = objects[name].matrix_world.inverted()
            for rig in rigs.values():
                feet = inv @ rig["root"].matrix_world.translation
                if abs(feet.z - floor) > 0.27 or any(
                    abs(feet[k] - deck["at"][k]) > deck["size"][k] / 2 for k in (0, 1)
                ):
                    continue
                head = rig["head"]
                for mesh in head.children_recursive:
                    if mesh.type == "MESH":
                        mat = inv @ mesh.matrix_world
                        required = max(required, max((mat @ Vector(c)).z for c in mesh.bound_box) + 0.23)
        extra = required - ceiling
        if extra <= 0.01:
            continue
        for p in roof:
            objects[p["id"]].delta_location.z += extra
        for p in struts:
            post = objects[p["id"]]
            post.delta_location.z += extra / 2
            post.delta_scale.z *= (p["size"][2] + extra) / p["size"][2]


def protect_hands(scene, rigs):
    """Swing a penetrating wrist outside the torso; measure the actual hand box in spine space."""
    arms = []
    for rig in rigs.values():
        torso = [
            o
            for o in rig["spine"].children
            if o.type == "MESH" and o.scale.x >= 0.69 and o.scale.y >= 0.46 and o.scale.z >= 0.68
        ]
        if not torso:
            continue
        for side in (-1, 1):
            wrist = rig[f"wrist{side}"]
            hand = next((o for o in wrist.children if o.get("shortfilm_hand") == side), None)
            if hand is not None:
                arms.append((rig[f"arm{side}"], hand, torso[0], side))
    # Read the authored matrices first so corrective keys do not leak into later measurements.
    corrections = {}
    for frame in range(1, scene.frame_end + 1):
        scene.frame_set(frame)
        for arm, hand, torso, side in arms:
            inv = arm.parent.matrix_world.inverted()
            m = inv @ hand.matrix_world
            corners = [m @ Vector(p) for p in hand.bound_box]
            body = [inv @ torso.matrix_world @ Vector(p) for p in torso.bound_box]
            lo = [min(p[i] for p in body) + 0.012 for i in range(3)]
            hi = [max(p[i] for p in body) - 0.012 for i in range(3)]

            def overlaps(points):
                return all(
                    max(p[i] for p in points) > lo[i] and min(p[i] for p in points) < hi[i] for i in range(3)
                )

            turn = Matrix.Identity(3)
            angle = 0
            pivot = (inv @ arm.matrix_world).translation
            if overlaps(corners):
                offset = sum(corners, Vector()) / len(corners) - pivot
                axes = [
                    offset.cross(v) for v in (Vector((side, 0, 0)), Vector((0, -1, 0)), Vector((0, 0, 1)))
                ]
                axes.extend(
                    [Vector((0, -side, 0)), Vector((0, side, 0)), Vector((1, 0, 0)), Vector((-1, 0, 0))]
                )
                candidates = [axis.normalized() for axis in axes if axis.length > 0.001]
                relative = [p - pivot for p in corners]
                for degrees in range(2, 181, 2):
                    angle = math.radians(degrees)
                    for axis in candidates:
                        turn = Matrix.Rotation(angle, 3, axis)
                        if not overlaps([pivot + turn @ p for p in relative]):
                            break
                    else:
                        continue
                    break
                else:
                    raise ValueError(f"Unreachable hand clearance for {arm.name} at frame {frame}")
            original = arm.delta_rotation_euler.copy()
            rotation = (turn @ original.to_matrix()).to_euler("XYZ", original)
            corrections.setdefault(arm, []).append((frame, angle, rotation))
    for arm, track in corrections.items():
        if any(angle for _, angle, _ in track):
            for frame, _, rotation in track:
                arm.delta_rotation_euler = rotation
                arm.keyframe_insert(data_path="delta_rotation_euler", frame=frame)


def pose_transfers(scene, contacts, rigs):
    """Bend the two elbows toward a common grasp during the ownership exchange."""
    tracks = {}
    for action in contacts:
        participants = [
            (rigs[action["actor"]], action["giver_joint"]),
            (rigs[action["target"]], action["receiver_joint"]),
        ]
        for frame in range(1, scene.frame_end + 1):
            scene.frame_set(frame)
            t = (frame - 1) / max(1, scene.frame_end - 1)
            u = (t - action["start"]) / (action["end"] - action["start"])
            reach = max(0, min(1, u / 0.32, (1 - u) / 0.28))
            reach *= reach * (3 - 2 * reach)
            shoulders = [r["arm" + j[5:]].matrix_world.translation for r, j in participants]
            center = (shoulders[0] + shoulders[1]) / 2
            center.y -= 0.32
            center.z -= 0.33
            for n, (rig, joint) in enumerate(participants):
                side = int(joint[5:])
                arm, elbow, wrist = [rig[k + str(side)] for k in ("arm", "elbow", "wrist")]
                inv = arm.parent.matrix_world.inverted()
                shoulder = (inv @ arm.matrix_world).translation
                goal = center + (shoulders[n] - center) * 0.16
                aim = (inv @ wrist.matrix_world).translation.lerp(inv @ goal, reach) - shoulder
                length = aim.length
                l1, l2 = elbow.location.length, wrist.location.length
                if reach and length > l1 + l2 + 0.05:
                    raise ValueError("The handoff contact cannot be reached. Move the two actors closer.")
                length = max(abs(l1 - l2) + 0.001, min(l1 + l2 - 0.001, length))
                direction = aim.normalized()
                pole = Vector((side * 0.65, 0.32, -1))
                pole = (pole - direction * pole.dot(direction)).normalized()
                proj = (length**2 + l1**2 - l2**2) / (2 * length)
                bend = proj * direction + math.sqrt(max(0, l1 * l1 - proj * proj)) * pole
                upper = DOWN.rotation_difference(bend.normalized())
                lower = upper.inverted() @ DOWN.rotation_difference((length * direction - bend).normalized())
                for joint_obj, q in ((arm, upper), (elbow, lower)):
                    base = joint_obj.rotation_euler.to_quaternion()
                    original = joint_obj.delta_rotation_euler.copy()
                    solved = (q @ base.inverted()).to_euler("XYZ", original)
                    # The position target already eases in. Blend pose twist at the ends.
                    rotation = (
                        original.to_quaternion()
                        .slerp(solved.to_quaternion(), reach)
                        .to_euler("XYZ", original)
                    )
                    track = tracks.setdefault(joint_obj, {})
                    if reach or frame not in track:
                        track[frame] = rotation
    for joint, keys in tracks.items():
        for frame, rotation in keys.items():
            joint.delta_rotation_euler = rotation
            joint.keyframe_insert(data_path="delta_rotation_euler", frame=frame)
