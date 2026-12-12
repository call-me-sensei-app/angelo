# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Combined poses and expressions on a generated body, using the evaluated skin."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  Isolate provider state first.

import bpy
import numpy as np
from mathutils import Matrix

from rig_motion_fixture import OUT, rotate, skin, update  # noqa: E402
from angelo_agent import face_rig_spec, rig_auto_skin  # noqa: E402


class Recording:
    """Optional numerical review data. All frames come from the evaluated mesh."""

    def __init__(self, surface, preview):
        self.enabled = bool(preview)
        self.render = preview == "render"
        self.frames = {"triangles": np.asarray(surface.faces, dtype=np.int32), "unbound": surface.source}
        self.focus = {"spread": np.union1d(surface.ids["palm.L"], surface.ids["digits.L"]),
                      "roll": np.union1d(surface.ids["heel.L"], surface.ids["toes.L"])}
        self.focus["lift"] = self.focus["roll"]

    def save(self, key, p):
        if self.enabled:
            self.frames[key] = p

    def transforms(self, key, rig):
        if self.enabled:
            self.frames[key + "_transforms"] = np.array([
                rig.pose.bones[n].matrix @ rig.data.bones[n].matrix_local.inverted() for n in self.frames["names"]])

    def binding(self, obj, rig):
        """Keep bone placement and the four influences for locating a stretched edge."""
        if not self.enabled:
            return
        bones = [b for b in rig.data.bones if b.use_deform]
        names = [b.name for b in bones]
        by_group = {g.index: names.index(g.name) for g in obj.vertex_groups if g.name in names}
        indices = np.full((len(obj.data.vertices), 4), -1, dtype=np.int32)
        weights = np.zeros_like(indices, dtype=np.float32)
        for vertex in obj.data.vertices:
            influences = [(by_group[g.group], g.weight) for g in vertex.groups if g.group in by_group and g.weight > 0.]
            for k, (index, weight) in enumerate(influences):
                indices[vertex.index, k] = index
                weights[vertex.index, k] = weight
        into = obj.matrix_world.inverted() @ rig.matrix_world
        self.frames.update(names=np.array(names), indices=indices, weights=weights,
                           edges=np.array([tuple(e.vertices) for e in obj.data.edges]),
                           heads=np.array([into @ b.head_local for b in bones]),
                           tails=np.array([into @ b.tail_local for b in bones]))

    def write(self, tag):
        if self.enabled:
            np.savez(OUT / (tag + "-poses.npz"), **self.frames)
            if self.render:
                from rig_motion_fixture import render_body
                render_body(self.frames, tag, self.focus)


def gestures():
    """Local FK rotations for independent and coupled movements."""
    yield "nod", {"neck": ("X", 12), "head": ("X", 22)}, "head", "thigh"
    yield "lookup", {"neck": ("X", -12), "head": ("X", -18)}, "head", "thigh"
    yield "bow", {"hips": ("X", 12), "spine_fk.001": ("X", 9), "chest": ("X", 16),
                  "neck": ("X", 8)}, "torso", None
    yield "arch", {"spine_fk.001": ("X", -8), "spine_fk.002": ("X", -7), "chest": ("X", -12)}, "torso", None
    for side, sign, opposite in (("L", 1, "R"), ("R", -1, "L")):
        yield "tilt" + side, {"neck": ("Z", 10 * sign), "head": ("Z", 14 * sign)}, "head", "shin"
        yield "look" + side, {"neck": ("Y", 18 * sign), "head": ("Y", 35 * sign)}, "head", "palm"
        yield "sidebend" + side, {"spine_fk.001": ("Z", sign * 7), "chest": ("Z", sign * 12),
                                   "head": ("Z", -sign * 10)}, "torso", None
        yield "shrug" + side, {"shoulder." + side: ("X", 18), "upper_arm_fk." + side: ("Z", sign * 15)}, (
            "shoulder." + side), "digits." + opposite
        yield "carry" + side, {"upper_arm_fk." + side: ("Z", 22 * sign),
                               "forearm_fk." + side: ("X", 78),
                               "hand_fk." + side: ("Z", 20 * sign)}, "palm." + side, "digits." + opposite
        yield "step" + side, {"thigh_fk." + side: ("X", -65), "shin_fk." + side: ("X", 75),
                              "foot_fk." + side: ("X", -12)}, "thigh." + side, "heel." + opposite
        yield "extend" + side, {"thigh_fk." + side: ("X", 17), "shin_fk." + side: ("X", 45),
                                "foot_fk." + side: ("X", 20)}, "shin." + side, "heel." + opposite
        yield "out" + side, {"thigh_fk." + side: ("Z", -28 * sign),
                             "foot_fk." + side: ("Z", 8 * sign)}, "thigh." + side, "heel." + opposite
        yield "point" + side, {"foot_fk." + side: ("X", 32), "toe_fk." + side: ("X", -8)}, (
            "toes." + side), "heel." + opposite


def compound(obj, rig, surface, tag, check, capture):
    bones = rig.pose.bones
    for name, pose, moving, still in gestures():
        for i in range(1, 6):
            for control, (axis, value) in pose.items():
                rotate(bones[control], axis, i * value / 5)
            update(rig)
            points = skin(obj)
            capture.save(name + str(i), points)
            metrics = surface.measure(points)
            displacement = np.linalg.norm(points - surface.rest, axis=1) / surface.height
            moved = float(np.percentile(displacement[surface.ids[moving]], 75))
            quiet = float(np.max(displacement[surface.ids[still]])) if still else 0.
            metrics.update(moved=moved, unrelated=quiet)
            check(f"{tag}_{name}_{i}", np.isfinite(points).all() and moved > 1e-4 and quiet < 0.001
                  and not metrics["crossings"], metrics)
        for control in pose:
            bones[control].matrix_basis = Matrix.Identity(4)
        update(rig)
        check(f"{tag}_{name}_rest", np.max(np.abs(skin(obj) - surface.rest)) < 1e-5)


def strain(tag, details, check):
    """Catch severe edge collapse or stretch anywhere in the sampled movement arcs."""
    for move in ["squat", "bend", "reach", "stride", "turn", "spread", "roll", "lift",
                 *(name for name, *_ in gestures())]:
        prefix = f"{tag}_{move}_"
        samples = {key: value["edge"] for key, value in details.items()
                   if key.startswith(prefix) and key[len(prefix):].isdigit()}
        shortest = min(samples, key=lambda key: samples[key][0])
        longest = max(samples, key=lambda key: samples[key][-1])
        check(prefix + "strain", samples[shortest][0] >= .25 and samples[longest][-1] <= 3.,
              {"compressed": shortest, "stretched": longest})


def expressions(obj, rig, surface, tag, check):
    """A blink, smile or opening jaw should travel with the head without pulling the body."""
    rig_auto_skin.select_only(bpy.context, obj)
    bpy.ops.angelo.face_markers('EXEC_DEFAULT')
    rig_auto_skin.select_only(bpy.context, obj)
    bpy.ops.angelo.face_expressions('EXEC_DEFAULT')
    keys = obj.data.shape_keys.key_blocks
    check(tag + "_face_keys", set(face_rig_spec.SHAPES) <= set(keys.keys()))
    neutral = skin(obj)
    check(tag + "_face_rest", np.max(abs(neutral - surface.rest)) < 1e-5)
    lower = np.unique(np.concatenate([surface.ids[r] for r in ("torso", "shoulder", "upper", "forearm",
                                                             "palm", "digits", "thigh", "shin", "heel", "toes")]))
    # Check all keys in local space, including optional eye and tongue keys
    # which can be empty on a mesh without separate moving parts.
    base = np.empty((len(neutral), 3), dtype=np.float32)
    keys[0].data.foreach_get("co", base.ravel())
    coords = np.empty_like(base)
    for name in face_rig_spec.SHAPES:
        keys[name].data.foreach_get("co", coords.ravel())
        drift = float(np.abs(coords[lower] - base[lower]).max())
        check(f"{tag}_isolate_{name}", np.isfinite(coords).all() and drift < 1e-6, drift)
    for key in ("eyeBlinkLeft", "eyeBlinkRight", "browInnerUp", "cheekPuff", "noseSneerLeft", "noseSneerRight",
                "jawOpen", "mouthSmileLeft", "mouthSmileRight", "mouthPucker"):
        keys[key].value = 1.
        update(rig)
        delta = skin(obj) - neutral
        keys[key].value = 0.
        rotate(rig.pose.bones["neck"], "Y", 12)
        rotate(rig.pose.bones["head"], "Y", 25)
        update(rig)
        turned = skin(obj)
        keys[key].value = 1.
        update(rig)
        actual = skin(obj) - turned
        head = rig.pose.bones["DEF-spine.006"]
        matrix = np.asarray(head.matrix @ head.bone.matrix_local.inverted())[:3, :3]
        amplitude = float(np.max(np.linalg.norm(delta, axis=1)))
        err = float(np.max(np.linalg.norm(actual - delta @ matrix.T, axis=1)) / max(1e-8, amplitude))
        unrelated = float(np.max(np.abs(actual[lower])))
        check(f"{tag}_turn_{key}", amplitude > 1e-6 and err < .05 and unrelated < 1e-6,
              {"peak": amplitude, "relative_error": err, "unrelated": unrelated})
        keys[key].value = 0.
        for name in ("head", "neck"):
            rig.pose.bones[name].matrix_basis = Matrix.Identity(4)
        update(rig)
    check(tag + "_face_reset", np.max(abs(skin(obj) - surface.rest)) < 1e-5)
