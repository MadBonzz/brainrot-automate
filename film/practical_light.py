"""Render a pool of light on the surfaces it strikes, including legacy animated targets."""

import math
import bpy
from mathutils import Vector
from surface_art import finish


def light_targets(parts):
    targets = {o["id"] for o in parts if o["kind"] == "light_target"}
    hidden = set()
    for parent in parts:
        words = parent["id"].lower().replace("_", "-").split("-")
        children = [o for o in parts if o.get("parent") == parent["id"]]
        # Migrate old flat two-disc lighting rigs while preserving legitimate stage platforms.
        if (
            parent["kind"] == "group"
            and "pool" in words
            and {"beam", "torch", "light"}.intersection(words)
            and children
            and all(o["kind"] == "cylinder" and o["size"][2] < 0.035 for o in children)
        ):
            targets.add(parent["id"])
            hidden.update(o["id"] for o in children)
    return targets, hidden


def illuminate(scene, targets, objects):
    if not targets:
        return
    finish(scene)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 6
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 2
    scene.world = bpy.data.worlds.new("Room ambience")
    scene.world.color = (0.25, 0.27, 0.31)
    fill = bpy.data.lights.new("Ambient key", "AREA")
    fill.energy, fill.size = 375, 6
    obj = bpy.data.objects.new(fill.name, fill)
    scene.collection.objects.link(obj)
    obj.location = (-2, -3, 5)
    obj.rotation_euler = (Vector((0, 1, 1)) - obj.location).to_track_quat("-Z", "Y").to_euler()
    for name in targets:
        data = bpy.data.lights.new("Torch", "SPOT")
        data.spot_size, data.spot_blend = math.radians(27), 0.79
        lamp = bpy.data.objects.new("Torch source", data)
        scene.collection.objects.link(lamp)
        for frame in range(1, scene.frame_end + 1):
            scene.frame_set(frame)
            lamp.location = scene.camera.matrix_world @ Vector((0.18, -0.21, -0.12))
            target = objects[name]
            lamp.rotation_euler = (
                (target.matrix_world.translation - lamp.location).to_track_quat("-Z", "Y").to_euler()
            )
            data.energy = 155 * min(1, max(0, target.scale.length / 1.732)) ** 2
            lamp.keyframe_insert(data_path="location", frame=frame)
            lamp.keyframe_insert(data_path="rotation_euler", frame=frame)
            data.keyframe_insert(data_path="energy", frame=frame)
