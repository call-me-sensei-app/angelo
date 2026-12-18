# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional renderable accents for a pose sequence. Sample only the isolated rig. Publish fresh IDs with its Undo step."""

import math

import bpy
from mathutils import Vector

from . import anim_channels, motion_combo_spec as spec, timer_jobs
from .rig_pose_write import PlainPoses


def sample(rig, roles, frames, fps, combo, to_rig):
    """Track the evaluated bones in rig space. The resulting objects inherit the rig's placement."""
    wanted = ("Hips", "Head", "Chest", "Spine", "Neck") + tuple(
        side + part for side in ("Left", "Right")
        for part in ("UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes"))
    names = {key: roles[key] for key in wanted if key in roles}
    if "Head" not in names:
        raise ValueError("A pose effect needs the head and limbs of a humanoid")
    scene = bpy.context.scene
    reader = PlainPoses(rig) if PlainPoses.plain(rig) else None
    current = scene.frame_current
    poses, offsets = [], []
    # A ribbon records the hand's past positions. Parenting the whole path to a moving rig drags its past
    # along with the character. Sample in the frame of the first pose, including parent-local translation.
    travel = [c for c in anim_channels.channelbag(rig).fcurves if c.data_path == "location"]
    origin = {c.array_index: c.evaluate(frames[0]) for c in travel}
    try:
        for frame in frames:
            if reader:
                matrices = reader(frame)
                poses.append({key: matrices[bone].translation.copy() for key, bone in names.items()})
            else:
                scene.frame_set(frame)
                poses.append({key: rig.pose.bones[bone].head.copy() for key, bone in names.items()})
            if travel:
                delta = Vector((0., 0., 0.))
                for curve in travel:
                    delta[curve.array_index] = curve.evaluate(frame) - origin[curve.array_index]
                offset = to_rig @ delta
                offsets.append(offset)
                for point in poses[-1].values():
                    point += offset
            yield
    finally:
        if not reader and not timer_jobs.leaving():
            scene.frame_set(current)
    return Shot(rig, names, poses, frames[0], fps, combo, offsets)


class Shot:
    """No data blocks are created during sampling. The short hand-over owns every ID that publication creates."""

    def __init__(self, rig, names, poses, first, fps, combo, offsets):
        self.offsets = offsets
        rest = {k: rig.data.bones[name].head_local.copy() for k, name in names.items()}
        self.up = (rest["Head"] - rest["Hips"]).normalized()
        self.left = (rest["LeftUpperLeg"] - rest["RightUpperLeg"]).normalized()
        self.front = self.left.cross(self.up).normalized()
        self.height = (rest["Head"] - rest["LeftFoot"]).length * 1.2
        if self.front.length < .99 or self.height < 1e-7:
            raise ValueError("The rig has no usable coordinate frame for pose effects")
        self.poses, self.first, self.fps = poses, first, fps
        self.effects = combo["effects"]
        times = list(spec.timing(combo["poses"], first))
        self.spans = [(a[1] - first, b[0] - first) for a, b in zip(times, times[1:])]
        self.ids, self.materials = [], {}

    def _new(self, data):
        self.ids.append(data)
        return data

    def rollback(self):
        try:
            if self.ids:
                bpy.data.batch_remove(ids=self.ids)
                self.ids.clear()
            return []
        except (ReferenceError, TypeError, RuntimeError) as error:
            return ["pose effects: %s" % error]

    def _object(self, data):
        obj = self._new(bpy.data.objects.new(data.name, data))
        obj.parent = self.target
        self.collection.objects.link(obj)
        return obj

    def _material(self, kind):
        if kind not in self.materials:
            mat = self._new(bpy.data.materials.new("Pose " + kind))
            tint = {"Trail": (.08, .87, 1, 1), "Echo": (.11, .32, .69, 1), "Accent": (1, .53, .09, 1)}[kind]
            mat.diffuse_color = tint
            mat.use_nodes = True
            tree = mat.node_tree
            tree.nodes.clear()
            emission = tree.nodes.new("ShaderNodeEmission")
            emission.inputs["Color"].default_value = tint
            emission.inputs["Strength"].default_value = 2.5 if kind != "Echo" else .8
            output = tree.nodes.new("ShaderNodeOutputMaterial")
            tree.links.new(emission.outputs[0], output.inputs["Surface"])
            self.materials[kind] = mat
        return self.materials[kind]

    def _curve(self, kind, lines, radius):
        data = self._new(bpy.data.curves.new("Pose " + kind, "CURVE"))
        data.dimensions = "3D"
        data.bevel_depth = radius * self.height
        data.bevel_resolution = 2
        data.materials.append(self._material(kind))
        for line in lines:
            spline = data.splines.new("POLY")
            spline.points.add(len(line) - 1)
            spline.points.foreach_set("co", [n for p in line for n in (*p, 1.0)])
        return self._object(data)

    def _keys(self, owner, path, samples, index=0, constant=False):
        if owner.animation_data is None:
            action = self._new(bpy.data.actions.new(owner.name))
            ad = owner.animation_data_create()
            ad.action = action
            ad.action_slot = action.slots.new(id_type=owner.id_type, name=owner.name)
        curve = anim_channels.channelbag(owner, ensure=True).fcurves.new(data_path=path, index=index)
        points = curve.keyframe_points
        points.add(len(samples))
        points.foreach_set("co", [n for frame, value in samples for n in (self.first + frame, value)])
        for kp in points:
            kp.interpolation = "CONSTANT" if constant else "LINEAR"
        curve.update()

    def _visible(self, obj, start, end):
        for path in ("hide_render", "hide_viewport"):
            self._keys(obj, path, [(start - 1, 1), (start, 0), (end + 1, 1)], constant=True)

    def _trail(self, side, start, end):
        points = [p[side + "Hand"] for p in self.poses[start:end + 1]]
        if len(points) < 2 or all((p - points[0]).length < self.height * .001 for p in points):
            return
        # Preserve the sample times while rounding the corners of a fast arc at film frame rates.
        path = []
        for i, (a, b) in enumerate(zip(points, points[1:])):
            m = (b - points[max(0, i - 1)]) / 2
            n = (points[min(i + 2, len(points) - 1)] - a) / 2
            for u in (0, .25, .5, .75):
                path.append(a.lerp(b, u * u * (3 - 2 * u)) + u * (1 - u) * ((1 - u) * m - u * n))
        path.append(points[-1])
        obj = self._curve("Trail", [path], .009)
        for i, point in enumerate(obj.data.splines[0].points):
            point.radius = .12 + .88 * math.sin(math.pi * i / (len(path) - 1))
        delay = max(2, round(.13 * self.fps))
        self._keys(obj.data, "bevel_factor_end", [(start, 0), (end, 1)])
        self._keys(obj.data, "bevel_factor_start", [(start + delay, 0), (end + delay, 1)])
        self._visible(obj, start, end + delay - 1)

    def _echo(self, at, lifetime):
        pose = self.poses[at]
        lines = [[pose[k] for k in ("Hips", "Spine", "Chest", "Neck", "Head") if k in pose],
                 [pose["LeftUpperArm"], pose["RightUpperArm"]], [pose["LeftUpperLeg"], pose["RightUpperLeg"]]]
        for side in ("Left", "Right"):
            for parts in (("UpperArm", "LowerArm", "Hand"), ("UpperLeg", "LowerLeg", "Foot", "Toes")):
                lines.append([pose[side + key] for key in parts if side + key in pose])
        obj = self._curve("Echo", lines, .008)
        self._visible(obj, at + 1, at + lifetime)
        self._keys(obj.data, "bevel_depth", [(at, .011 * self.height), (at + lifetime + 1, .0001 * self.height)])

    def _ring(self, at):
        pose = self.poses[at]
        base = pose.get("LeftToes", pose["LeftFoot"])
        center = pose["Hips"] + self.up * ((base - pose["Hips"]).dot(self.up) + .008 * self.height)
        points = [self.height * (math.sin(i * math.tau / 48) * self.left + math.cos(i * math.tau / 48) * self.front)
                  for i in range(49)]
        obj = self._curve("Accent", [points], .012)
        obj.location = center
        end = at + max(3, round(.19 * self.fps))
        self._visible(obj, at, end)
        for axis in range(3):
            self._keys(obj, "scale", [(at, .08), (end, .74)], axis)
        self._keys(obj.data, "bevel_depth", [(at, .044 * self.height), (end, .0002 * self.height)])

    def _camera(self, scene):
        camera = self._object(self._new(bpy.data.cameras.new("Pose Follow")))
        camera.data.lens = 42
        camera.data.display_size = self.height * .15
        aspect = (scene.render.resolution_x * scene.render.pixel_aspect_x /
                  (scene.render.resolution_y * scene.render.pixel_aspect_y))
        distance = self.height * 1.72 * max(aspect, 1 / aspect)
        # Fixed look direction prevents horizon flips while the body turns. Dolly toward the landing.
        direction = (.77 * self.front - .65 * self.left + .235 * self.up).normalized()
        camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
        points = []
        center = self.poses[0]["Hips"]
        for i, pose in enumerate(self.poses):
            aim = pose["Hips"] * .6 + (pose["Head"] + pose["LeftFoot"] + pose["RightFoot"]) * (.4 / 3)
            # Let the character rise within the frame. Tracking the full jump would hide the size of the arc.
            aim -= self.up * ((aim - center).dot(self.up) * .21)
            points.append(aim + direction * distance * (1.08 - .12 * i / len(self.poses)))
        radius = max(1, round(.1 * self.fps))
        times = list(range(0, len(points) - 1, max(1, round(self.fps / 15)))) + [len(points) - 1]
        for axis in range(3):
            smooth = []
            for i in times:
                window = points[max(0, i - radius):i + radius + 1]
                smooth.append((i, sum(p[axis] for p in window) / len(window)))
            self._keys(camera, "location", smooth, axis)
        return camera

    def publish(self, scene, target):
        self.target = target
        self.collection = self._new(bpy.data.collections.new("Pose Effects · " + target.name))
        if self.offsets:
            # Cancel just the recorded travel, preserving the rig's placement, parent and scale.
            space = self._new(bpy.data.objects.new("Pose Effects Space", None))
            space.parent = target
            space.empty_display_size = .03 * self.height
            self.collection.objects.link(space)
            for axis in range(3):
                self._keys(space, "location", [(i, -v[axis]) for i, v in enumerate(self.offsets)], axis)
            self.target = space
        for a, b in self.spans:
            if "TRAILS" in self.effects:
                for hand in ("Left", "Right"):
                    self._trail(hand, a, b)
            if "ECHOES" in self.effects:
                self._echo(round(.4 * a + .6 * b), max(2, round(.13 * self.fps)))
            if "ACCENTS" in self.effects:
                self._ring(b)
        info = {"collection": self.collection.name}
        if "CAMERA" in self.effects:
            info["camera"] = self._camera(scene).name
        info["objects"] = list(self.collection.objects.keys())
        scene.collection.children.link(self.collection)
        return info
