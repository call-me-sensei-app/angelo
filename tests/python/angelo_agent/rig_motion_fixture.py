# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared skinned motion fixtures and evaluated joint measurements for the native auto-rig suites."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First, isolated provider profile.

import math
import tempfile
from pathlib import Path

import addon_utils
import bpy
import numpy as np
from mathutils import Matrix

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-rig-motion-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from angelo_agent import human_base_meshes  # noqa: E402


def body(name):
    folder = bpy.utils.system_resource("SCRIPTS", path=human_base_meshes.RELATIVE)
    with bpy.data.libraries.load(str(Path(folder) / ("body_%s_stylized.blend" % name))) as (source, dest):
        dest.objects = [n for n in source.objects if "body" in n.lower() and ".eye." not in n]
    obj = max((o for o in dest.objects if o and o.type == 'MESH'), key=lambda o: len(o.data.vertices))
    bpy.context.scene.collection.objects.link(obj)
    obj.animation_data_clear()  # The optional clothing masks have no outfit on these bare test meshes.
    obj.name = name
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    return obj


def update(rig):
    rig.update_tag(refresh={'DATA'})
    bpy.context.view_layer.update()


def local(rig, name):
    pb = rig.pose.bones[name]
    return rig.convert_space(pose_bone=pb, matrix=pb.matrix, from_space='POSE', to_space='LOCAL')


def rotate(pb, axis, degrees):
    pb.rotation_mode = 'QUATERNION'
    pb.rotation_quaternion = Matrix.Rotation(math.radians(degrees), 3, axis).to_quaternion()


def angle(rig, name, axis=0):
    order = 'YXZ' if name.startswith("ORG-hand.") else 'YZX'
    return math.degrees(local(rig, name).to_euler(order)[axis])


def skin(obj):
    verts = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices
    out = np.empty((len(verts), 3), dtype=np.float32)
    verts.foreach_get("co", out.ravel())
    return out


def render_body(recording, tag, focus, *, movements=None):
    """Optional Workbench frames of the recorded samples, with fixed camera and region colors."""
    from mathutils import Vector

    scene = bpy.context.scene
    for ob in scene.objects:
        if ob.type == 'MESH':
            ob.hide_render = True
    rest = recording["rest"] if "rest" in recording else recording["squat0"]
    height = float(np.ptp(rest[:, 2]))
    mesh = bpy.data.meshes.new("Motion surface")
    mesh.from_pydata(rest.tolist(), [], recording["triangles"].tolist())
    surface = bpy.data.objects.new(mesh.name, mesh)
    scene.collection.objects.link(surface)
    colors = ((0.26, 0.62, 0.76), (0.085, 0.245, 0.37), (0.052, 0.115, 0.18)) if tag == "male" else (
        (0.90, 0.58, 0.335), (0.60, 0.25, 0.13), (0.19, 0.083, 0.066))
    for color in colors:
        mat = bpy.data.materials.new("Review")
        mat.diffuse_color = (*color, 1.)
        mesh.materials.append(mat)
    for face, label in zip(mesh.polygons, recording["labels"]):
        face.use_smooth = True
        if label in (258, 259, 260, 263):
            face.material_index = 1
        if label in (256, 257):
            face.material_index = 2
    data = bpy.data.cameras.new("Motion camera")
    data.type = 'ORTHO'
    data.ortho_scale = height * 1.16
    cam = bpy.data.objects.new(data.name, data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_percentage = 100
    scene.render.resolution_x, scene.render.resolution_y = 768, 864
    scene.render.image_settings.file_format = 'PNG'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'MATERIAL'
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_type = 'BOTH'
    scene.world.color = (0.022, 0.031, 0.046)
    centre = Vector((0, 0, rest[:, 2].min() + height * 0.49))
    angles = {"squat": 64, "bend": 72, "reach": 15, "stride": 72, "turn": 18,
              "spread": 80, "roll": 90, "lift": 90}
    if movements is None:
        movements = {key: 17 for key in angles}
    for movement, count in movements.items():
        frames = [recording[movement + str(i)] for i in range(count)]
        azimuth = angles.get(movement, 75)
        a = math.radians(azimuth if tag == "male" else 0.42 * azimuth)
        toward = Vector((math.sin(a), -math.cos(a), 0.09)).normalized()
        if movement in focus:
            ids = focus[movement]
            points = np.concatenate([sample[ids] for sample in frames])
            centre = Vector((points.min(axis=0) + points.max(axis=0)) / 2)
            data.ortho_scale = 1.52 * np.max(np.ptp(points, axis=0))
            if movement == "spread":
                toward = Vector((1, -0.20, -0.38)).normalized()
            elif movement in {"curl", "big", "wave", "oppose"}:
                angles_by_view = {"male": (-0.86, -0.64, 0.33), "female": (1., -0.55, 0.36),
                                  "realistic": (0.30, -1., 1.10)}
                toward = Vector(angles_by_view[tag]).normalized()
            elif tag == "female":
                toward = Vector((0.62, -1, 0.60)).normalized()
        cam.location = centre + toward * (3 * height)
        cam.rotation_euler = (-toward).to_track_quat('-Z', 'Y').to_euler()
        for frame, sample in enumerate(frames):
            mesh.vertices.foreach_set("co", sample.ravel())
            mesh.update()
            scene.render.filepath = str(OUT / ("%s-%s-%02d.png" % (tag, movement, frame)))
            bpy.ops.render.render(write_still=True)
    bpy.data.objects.remove(cam, do_unlink=True)
    bpy.data.cameras.remove(data)
    bpy.data.objects.remove(surface, do_unlink=True)
    bpy.data.meshes.remove(mesh)
