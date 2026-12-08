# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera autofocus in the running app (doc/angelo/camera_look.rst, "Autofocus" and "Validation").

Background. Every expectation is computed independently of the native pass: Blender's own ``Scene.ray_cast`` from the
camera through the frame point, placed with ``Camera.view_frame`` (the camera's own frame corners), and the hit's
depth along the view axis. Held-out scenes (none was used to
develop the pass): a plane at an odd distance, an off-centre sphere seen by a rolled and pitched camera, a collection
instance, an orthographic camera with a shifted lens in a portrait frame, a shifted long lens, an object hidden from
the camera in front of the subject, an instancer whose own surface is hidden, faces hidden in Edit Mode, and the sky.

* Engines: a render with autofocus equals, pixel for pixel, a render focused by hand at the ray-cast depth, in Cycles
  (CPU); a render focused elsewhere differs, so the comparison can fail. Animation renders of a subject walking towards
  the camera equal hand-keyed focus frame by frame (and with motion blur, which focuses at the frame's centre). The
  same renders in EEVEE are test_blender_autofocus_eevee's (needs_opengl, run on a GPU machine): this suite renders
  only with Cycles on the CPU, so it runs on the GPU-less builders too. Which surfaces take the focus under Cycles,
  EEVEE and Workbench is read from the evaluated camera here, with no render.
* Following: scrubbing out of order follows the subject with no keyframe, and a frame focuses the same however it is
  reached, whatever the rack time (Bake's keys: test_blender_autofocus_bake). Modes, refusals and Undo of the
  operator; Off refusing wherever keys or a driver name autofocus, in any state, each refusal proved by the next
  frame where Blender plays them, and warning where they name Focus Distance.
Older files are checked outside this suite, since they need the base app to save one (gap-lane proof on Mac 1).
Writes autofocus.json under ANGELO_QA_DIR (REPORT_NAME).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Euler, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-autofocus"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}
DEPTH_TOLERANCE = 1e-3     # Relative: float ray casts against the same triangles.
PIXEL_TOLERANCE = 2e-3     # Same engine, samples and seed; the hand focus differs from the pass in float rounding.
APART = 1e-2               # A focus at 0.3 times the depth must change some pixel by more than this.


def write_report():
    (OUT / REPORT_NAME).write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)[:400]


def close(a, b, tolerance=DEPTH_TOLERANCE):
    return a is not None and b is not None and abs(a - b) <= tolerance * max(1.0, abs(b))


# The engines this run renders with, declared by the suite that runs it, never probed: a render of a GPU-drawn engine
# needs OpenGL, so it belongs to a needs_opengl suite (test_native_suite_opengl), which a GPU-less machine skips
# rather than passes. test_blender_autofocus_eevee sets ("BLENDER_EEVEE",) and its own REPORT_NAME.
ENGINES = ("CYCLES",)
REPORT_NAME = "autofocus.json"
# Engines whose eligibility rules (which surfaces the camera sees) are read here without a render.
ELIGIBILITY_ENGINES = ("CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH")


def clear_scene():
    """Empties the one scene, keeping the session (a factory reset per scene would unregister Angelo's add-on's
    operators until it is enabled again)."""
    if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.cameras, bpy.data.materials, bpy.data.actions,
                       bpy.data.worlds, bpy.data.lights, bpy.data.images):
        for item in list(collection):
            collection.remove(item)
    for collection in list(bpy.data.collections):
        bpy.data.collections.remove(collection)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end, scene.frame_step = 1, 250, 1
    scene.frame_set(1)
    scene.render.use_motion_blur = False
    scene.render.use_persistent_data = False
    return scene


def new_scene(engine="CYCLES", width=64, height=36):
    scene = clear_scene()
    scene.render.engine = engine
    if engine == "CYCLES":
        scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", 16, False
        scene.cycles.seed = 7
    else:
        scene.eevee.taa_render_samples = 16
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = width, height, 100
    if engine == "BLENDER_EEVEE":   # EEVEE's depth of field blurs by pixels: give it room to show.
        scene.render.resolution_percentage = 200
    scene.render.fps, scene.render.fps_base = 24, 1.0
    scene.view_settings.view_transform = "Standard"
    scene.world = bpy.data.worlds.new("Grey")
    scene.world.color = (0.3, 0.3, 0.3)
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.dof.use_dof = True
    camera.data.dof.aperture_fstop = 0.5
    return scene, camera


def checker_material():
    material = bpy.data.materials.new("Checker")
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    checker = nodes.new("ShaderNodeTexChecker")
    checker.inputs["Scale"].default_value = 40.0
    links.new(checker.outputs["Color"], nodes["Principled BSDF"].inputs["Base Color"])
    links.new(checker.outputs["Color"], nodes["Principled BSDF"].inputs["Emission Color"])
    nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 1.0
    return material


def add_mesh(name, operator, material=None, **kw):
    operator(**kw)
    obj = bpy.context.active_object
    obj.name = name
    if material:
        obj.data.materials.append(material)
    return obj


def expected_depth(scene, camera, point):
    """Blender's own ray cast through the frame point: independent of the native pass."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    frame = [Vector(corner) for corner in camera.data.view_frame(scene=scene)]   # Top-right, bottom-right, ...
    right, left = frame[0].x, frame[2].x
    top, bottom = frame[0].y, frame[1].y
    local = Vector(((left + right) / 2 + (right - left) * point[0], (bottom + top) / 2 + (top - bottom) * point[1],
                    frame[0].z))
    matrix = camera.matrix_world.normalized()
    location = matrix.translation
    forward = -(matrix.to_3x3() @ Vector((0, 0, 1))).normalized()
    if camera.data.type == "ORTHO":
        origin, direction = matrix @ Vector((local.x, local.y, 0.0)), forward
    else:
        origin, direction = location, ((matrix @ local) - location).normalized()
    origin = origin + direction * (camera.data.clip_start / max(direction.dot(forward), 1e-6))
    hit, where, *_ = scene.ray_cast(depsgraph, origin, direction)
    return (where - location).dot(forward) if hit else None


def focus(camera):
    """The distance the evaluated camera focuses at (the evaluated object holds autofocus's result)."""
    return camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).angelo_focus_distance


def read_image(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    pixels = np.array(image.pixels[:], dtype=np.float32).reshape(image.size[1], image.size[0], 4)
    bpy.data.images.remove(image)
    return pixels


def render(scene, name):
    path = OUT / ("%s.exr" % name)
    scene.render.filepath = str(path)
    scene.render.image_settings.file_format, scene.render.image_settings.color_depth = "OPEN_EXR", "32"
    bpy.ops.render.render(write_still=True)
    return read_image(path)


def render_animation(scene, name):
    """An animation render (the render job's own graph across frames), one EXR per frame."""
    scene.render.filepath = str(OUT / (name + "_"))
    scene.render.image_settings.file_format, scene.render.image_settings.color_depth = "OPEN_EXR", "32"
    bpy.ops.render.render(animation=True)
    return {frame: read_image(OUT / ("%s_%04d.exr" % (name, frame)))
            for frame in range(scene.frame_start, scene.frame_end + 1, scene.frame_step)}


def fcurve(data, path):
    """The curve on ``path`` in the slot the data plays, or None (no action, no slot assigned, no such curve)."""
    from bpy_extras import anim_utils
    animation = data.animation_data
    if animation is None or animation.action is None or animation.action_slot is None:
        return None
    bag = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot)
    return bag.fcurves.find(path) if bag is not None else None


def differs(a, b):
    return float(np.max(np.abs(a - b)))


# ------------------------------------------------------------------------------------------------------------------
# Held-out scenes.

def scene_plane(engine):
    scene, camera = new_scene(engine)
    camera.location = (0.3, -6.37, 1.1)
    camera.rotation_euler = Euler((math.radians(85), 0, math.radians(3)))
    add_mesh("Card", bpy.ops.mesh.primitive_plane_add, checker_material(), size=3, location=(0.2, 0, 0.9),
             rotation=(math.radians(90), 0, 0))
    add_mesh("Back", bpy.ops.mesh.primitive_plane_add, checker_material(), size=40, location=(0, 25, 0),
             rotation=(math.radians(90), 0, 0))
    return scene, camera, (0.0, 0.0)


def scene_sphere_rolled(engine):
    scene, camera = new_scene(engine)
    camera.location = (-2.0, -5.0, 3.0)
    camera.rotation_euler = Euler((math.radians(65), math.radians(12), math.radians(-25)))
    camera.data.lens = 35.0
    target = Vector((-0.4, 0.2, 0.6))
    add_mesh("Ball", bpy.ops.mesh.primitive_uv_sphere_add, checker_material(), radius=0.7, location=target,
             segments=48, ring_count=24)
    add_mesh("Floor", bpy.ops.mesh.primitive_plane_add, checker_material(), size=30)
    from bpy_extras.object_utils import world_to_camera_view
    bpy.context.view_layer.update()
    seen = world_to_camera_view(scene, camera, target)   # Blender's own projection of the ball's centre.
    return scene, camera, (seen.x - 0.5, seen.y - 0.5)


def scene_instance(engine):
    scene, camera = new_scene(engine)
    camera.location = (0, -7.3, 1.0)
    camera.rotation_euler = Euler((math.radians(90), 0, 0))
    collection = bpy.data.collections.new("Prop")
    cube = bpy.data.objects.new("PropCube", bpy.data.meshes.new("PropCube"))
    import bmesh
    mesh = bmesh.new()
    bmesh.ops.create_cube(mesh, size=1.2)
    mesh.to_mesh(cube.data)
    mesh.free()
    cube.data.materials.append(checker_material())
    collection.objects.link(cube)
    instance = bpy.data.objects.new("PropInstance", None)
    instance.instance_type, instance.instance_collection = "COLLECTION", collection
    instance.location = (0.1, 0.0, 1.0)
    scene.collection.objects.link(instance)
    return scene, camera, (0.0, 0.0)


def scene_ortho_shifted(engine):
    scene, camera = new_scene(engine, 36, 64)   # Portrait frame.
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 6.0
    camera.data.shift_x = 0.08
    camera.location = (0, -9.0, 1.0)
    camera.rotation_euler = Euler((math.radians(90), 0, 0))
    add_mesh("Wedge", bpy.ops.mesh.primitive_plane_add, checker_material(), size=8, location=(0, 0, 1.0),
             rotation=(math.radians(70), 0, math.radians(20)))
    return scene, camera, (0.2, -0.3)


def scene_perspective_shifted(engine):
    scene, camera = new_scene(engine)
    camera.data.shift_y = -0.12
    camera.data.lens = 85.0
    camera.location = (0, -11.0, 2.0)
    camera.rotation_euler = Euler((math.radians(92), 0, 0))
    add_mesh("Slope", bpy.ops.mesh.primitive_plane_add, checker_material(), size=12, location=(0, 0, 1.0),
             rotation=(math.radians(60), 0, 0))
    return scene, camera, (-0.3, 0.25)


SCENES = (scene_plane, scene_sphere_rolled, scene_instance, scene_ortho_shifted, scene_perspective_shifted)


def engines_agree():
    """Autofocus renders exactly as a hand focus at Blender's own ray-cast depth."""
    REPORT["facts"]["engines"] = list(ENGINES)
    for builder in SCENES:
        for engine in ENGINES:
            name = "%s_%s" % (builder.__name__, engine.lower())
            scene, camera, point = builder(engine)
            dof = camera.data.dof
            depth = expected_depth(scene, camera, point)
            dof.use_autofocus, dof.autofocus_point = True, point
            got = focus(camera)
            check("depth_" + name, close(got, depth), "native %s, ray_cast %s" % (got, depth))
            auto = render(scene, name + "_auto")
            dof.use_autofocus, dof.focus_distance = False, depth   # The independent depth, never the pass's.
            hand = render(scene, name + "_hand")
            dof.focus_distance = depth * 0.3   # Far off the subject: the control that the comparison can fail.
            elsewhere = render(scene, name + "_elsewhere")
            # The same picture: no farther from hand focus than float rounding of the depth moves it, which is a
            # small share of how far a wrong focus moves it (EEVEE's blur math reacts to the last bits).
            same = differs(auto, hand) <= max(PIXEL_TOLERANCE, differs(hand, elsewhere) / 50.0)   # Both manual.
            check("render_" + name, same and differs(auto, elsewhere) > APART,
                  "autofocus vs hand %.2e, vs elsewhere %.2e" % (differs(auto, hand), differs(auto, elsewhere)))
            REPORT["facts"]["depth_" + name] = got


def walking_subject(engine):
    """A checkered card walking from 14 to 3 units in front of the camera over frames 1 to 9, before a far wall."""
    scene, camera = new_scene(engine)
    camera.location, camera.rotation_euler = (0, -10, 1), Euler((math.radians(90), 0, 0))
    add_mesh("Wall", bpy.ops.mesh.primitive_plane_add, checker_material(), size=60, location=(0, 30, 1),
             rotation=(math.radians(90), 0, 0))
    card = add_mesh("Walker", bpy.ops.mesh.primitive_plane_add, checker_material(), size=2.5, location=(0, 4, 1),
                    rotation=(math.radians(90), 0, 0))
    card.keyframe_insert("location", frame=1)
    card.location = (0, -7, 1)
    card.keyframe_insert("location", frame=9)
    scene.frame_start, scene.frame_end, scene.frame_step = 1, 9, 4
    return scene, camera


def animation_renders():
    """Animation renders with autofocus equal hand-keyed focus at the ray-cast depth of each frame."""
    # Cycles with Persistent Data off (its graph freed every frame) and on (kept), and with motion blur.
    variants = {"CYCLES": ((False, False), (False, True), (True, False)), "BLENDER_EEVEE": ((False, False),)}
    for engine in ENGINES:
        for blur, persistent in variants[engine]:
            name = "walk_%s%s%s" % (engine.lower(), "_blur" if blur else "", "_persistent" if persistent else "")
            scene, camera = walking_subject(engine)
            scene.render.use_motion_blur = blur   # Cycles focuses a blurred frame at its centre's distance.
            scene.render.use_persistent_data = persistent
            depths = {}
            for frame in range(1, 10, 4):
                scene.frame_set(frame)
                depths[frame] = expected_depth(scene, camera, (0, 0))
            camera.data.dof.use_autofocus = True
            auto = render_animation(scene, name + "_auto")
            dof = camera.data.dof
            dof.use_autofocus = False
            for frame, depth in depths.items():
                dof.focus_distance = depth
                dof.keyframe_insert("focus_distance", frame=frame)
            for point in fcurve(camera.data, "dof.focus_distance").keyframe_points:
                point.interpolation = "CONSTANT"
            hand = render_animation(scene, name + "_hand")
            worst = max(differs(auto[f], hand[f]) for f in auto)
            check("animation_" + name, worst <= PIXEL_TOLERANCE and len(auto) == 3,
                  "frames %s, worst %.2e" % (sorted(auto), worst))


def hidden_surfaces():
    scene, camera, point = scene_plane("CYCLES")
    dof = camera.data.dof
    dof.use_autofocus = True
    behind = focus(camera)
    blocker = add_mesh("Glass", bpy.ops.mesh.primitive_plane_add, None, size=4, location=(0.3, -4.0, 1.1),
                       rotation=(math.radians(90), 0, 0))
    blocked = focus(camera)
    check("a_surface_in_front_takes_the_focus",
          close(blocked, expected_depth(scene, camera, point)) and blocked < behind,
          "%s in front of %s" % (blocked, behind))
    blocker.visible_camera = False
    check("an_object_the_camera_cannot_see_is_ignored", close(focus(camera), behind))
    blocker.visible_camera = True
    blocker.hide_viewport = True
    check("a_hidden_object_is_ignored", close(focus(camera), behind))
    blocker.hide_viewport = False
    # An instancer whose own surface is hidden (Show Instancer off) is not a surface, as Cycles does not render it.
    child = add_mesh("Pebble", bpy.ops.mesh.primitive_ico_sphere_add, None, radius=0.05, location=(9, 9, 9))
    child.parent = blocker
    blocker.instance_type = "VERTS"
    blocker.show_instancer_for_viewport = blocker.show_instancer_for_render = False
    check("a_hidden_instancer_surface_is_ignored", close(focus(camera), behind), focus(camera))
    blocker.instance_type = "NONE"
    blocker.show_instancer_for_viewport = blocker.show_instancer_for_render = True
    bpy.data.objects.remove(child)
    # Faces hidden in Edit Mode are not drawn there, so they take no focus; back in Object Mode they do.
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = blocker
    blocker.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.hide()
    hidden_in_edit = focus(camera)
    bpy.ops.object.mode_set(mode="OBJECT")
    check("faces_hidden_in_edit_mode_are_ignored", close(hidden_in_edit, behind) and close(focus(camera), blocked),
          "edit %s, object %s" % (hidden_in_edit, focus(camera)))
    for name in ("Card", "Back", "Glass"):
        bpy.data.objects.remove(bpy.data.objects[name])
    dof.focus_distance = 2.75
    evaluated = camera.evaluated_get(bpy.context.evaluated_depsgraph_get())
    check("the_sky_uses_the_focus_distance",
          close(evaluated.angelo_focus_distance, 2.75) and evaluated.angelo_autofocus_missed,
          "%s missed=%s" % (evaluated.angelo_focus_distance, evaluated.angelo_autofocus_missed))


def following_without_keys():
    """Scrubbing out of order follows the subject with no keyframe; a frame focuses the same however it is reached,
    with a rack time set (it applies to Bake's keys only)."""
    scene, camera = walking_subject("CYCLES")
    scene.frame_start, scene.frame_end, scene.frame_step = 1, 24, 1
    dof = camera.data.dof
    dof.use_autofocus = True
    dof.autofocus_rack_time = 1.0   # Live focus must ignore it: a frame focuses the same however it is reached.
    wrong = []
    for frame in (1, 7, 3, 9, 2, 8, 7):   # Scrubbing out of order, frame 7 twice from different neighbours.
        scene.frame_set(frame)
        want, got = expected_depth(scene, camera, (0, 0)), focus(camera)
        if not close(got, want):
            wrong.append((frame, got, want))
    check("scrubbing_follows_without_keys", not wrong and camera.data.animation_data is None, wrong)


def eligibility_by_engine():
    """An instancer with camera visibility off, and an Indirect Only collection: Cycles' camera rays pass both,
    EEVEE and Workbench draw both (Workbench has no camera visibility); autofocus follows the scene's engine. Expected
    depths are the planes' analytic distances."""
    for engine in ELIGIBILITY_ENGINES:   # No render: the evaluated camera's focus only.
        scene, camera = new_scene(engine)
        camera.location, camera.rotation_euler = (0, -10, 1), Euler((math.radians(90), 0, 0))
        camera.data.dof.use_autofocus = True
        add_mesh("Wall", bpy.ops.mesh.primitive_plane_add, None, size=30, location=(0, 8, 1),
                 rotation=(math.radians(90), 0, 0))
        collection = bpy.data.collections.new("Card")
        card = bpy.data.objects.new("CardMesh", bpy.data.meshes.new("CardMesh"))
        import bmesh
        mesh = bmesh.new()
        bmesh.ops.create_grid(mesh, x_segments=1, y_segments=1, size=1.5)
        mesh.to_mesh(card.data)
        mesh.free()
        card.rotation_euler = Euler((math.radians(90), 0, 0))
        collection.objects.link(card)
        holder = bpy.data.objects.new("Holder", None)
        holder.instance_type, holder.instance_collection = "COLLECTION", collection
        holder.location = (0, -4, 1)   # The card 6 units in front of the camera, the wall 18.
        scene.collection.objects.link(holder)
        check("instance_takes_focus_%s" % engine.lower(), close(focus(camera), 6.0), focus(camera))
        holder.visible_camera = False
        want = 18.0 if engine == "CYCLES" else 6.0
        check("instancer_camera_visibility_%s" % engine.lower(), close(focus(camera), want), focus(camera))
        holder.visible_camera = True
        inner = bpy.data.collections.new("Indirect")
        scene.collection.children.link(inner)
        scene.collection.objects.unlink(holder)
        inner.objects.link(holder)
        layer_collection = bpy.context.view_layer.layer_collection.children["Indirect"]
        layer_collection.indirect_only = True
        check("indirect_only_%s" % engine.lower(), close(focus(camera), want), focus(camera))
        layer_collection.holdout = True   # A holdout's surface is still in front: Cycles' exception, as EEVEE.
        check("indirect_only_holdout_%s" % engine.lower(), close(focus(camera), 6.0), focus(camera))


def two_view_layers_share_a_camera():
    """One camera, two view layers that show different subjects: each layer's graph focuses on its own."""
    scene, camera = new_scene("CYCLES")
    camera.location, camera.rotation_euler = (0, -10, 1), Euler((math.radians(90), 0, 0))
    camera.data.dof.use_autofocus = True
    near = bpy.data.collections.new("Near")
    scene.collection.children.link(near)
    add_mesh("Wall", bpy.ops.mesh.primitive_plane_add, None, size=30, location=(0, 8, 1),
             rotation=(math.radians(90), 0, 0))
    card = add_mesh("NearCard", bpy.ops.mesh.primitive_plane_add, None, size=2, location=(0, -6, 1),
                    rotation=(math.radians(90), 0, 0))
    for owner in list(card.users_collection):
        owner.objects.unlink(card)
    near.objects.link(card)
    second = scene.view_layers.new("Wall Only")
    second.layer_collection.children["Near"].exclude = True
    first = camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).angelo_focus_distance
    with bpy.context.temp_override(view_layer=second):   # The second layer's own graph, evaluated for it.
        other = camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).angelo_focus_distance
    again = camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).angelo_focus_distance   # The first, reread.
    check("each_view_layer_focuses_on_its_own_subject", close(first, 4.0) and close(other, 18.0)
          and close(again, 4.0), (first, other, again))
    scene.view_layers.remove(second)


def modes_operator_and_undo():
    scene, camera, point = scene_plane("CYCLES")
    bpy.ops.ed.undo_push(message="start")
    dof = camera.data.dof
    result = bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE", point=(0.0, 0.0), rack_time=0.0)
    check("operator_surface", result == {"FINISHED"} and dof.use_autofocus and dof.use_dof
          and close(focus(camera), expected_depth(scene, camera, (0, 0))))
    bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="OBJECT", target="Back", rack_time=0.0)
    back = bpy.data.objects["Back"]
    view = (camera.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()
    want = abs((back.matrix_world.translation - camera.matrix_world.translation).dot(view))
    check("operator_object", dof.focus_object == back and not dof.use_autofocus and close(focus(camera), want))
    bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE")
    held = focus(camera)
    bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="OFF")
    check("operator_off_holds_the_distance", not dof.use_autofocus and dof.focus_object is None
          and close(dof.focus_distance, held))
    for name, props in (("not_a_camera", {"mode": "SURFACE", "camera": "Card"}),
                        ("no_target", {"mode": "OBJECT", "target": "Nothing"}),
                        ("self", {"mode": "OBJECT", "target": "Camera"})):
        before = (dof.use_autofocus, dof.focus_object, round(dof.focus_distance, 5))
        try:
            refused = bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", **props) == {"CANCELLED"}
            said = ""
        except RuntimeError as error:
            refused, said = True, str(error).strip()
        check("refuses_" + name, refused and before == (dof.use_autofocus, dof.focus_object,
                                                         round(dof.focus_distance, 5)) and "Traceback" not in said,
              said)
    # Audit #308: a named camera this view layer does not show (its collection excluded) has no evaluated result;
    # the operator refuses it before any change, while an in-layer camera (the control) applies.
    hidden = bpy.data.collections.new("Elsewhere")
    scene.collection.children.link(hidden)
    excluded = bpy.data.objects.new("Excluded Camera", bpy.data.cameras.new("Excluded Camera"))
    hidden.objects.link(excluded)
    bpy.context.view_layer.layer_collection.children["Elsewhere"].exclude = True
    before = (excluded.data.dof.use_autofocus, excluded.data.dof.use_dof)
    try:
        refused = bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE", camera=excluded.name) == {"CANCELLED"}
        said = ""
    except RuntimeError as error:
        refused, said = True, str(error).strip()
    control = bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE", camera="Camera")
    check("a_camera_outside_the_view_layer_is_refused", refused and "is not in this view layer" in said
          and (excluded.data.dof.use_autofocus, excluded.data.dof.use_dof) == before and control == {"FINISHED"}
          and close(focus(camera), expected_depth(scene, camera, (0, 0))), said)
    bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="OFF", camera="Camera")   # The control turned it on.
    bpy.ops.ed.undo_push(message="before surface")
    bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE", point=(0.1, 0.0), rack_time=1.0)
    # A background run pushes no step for an operator called from Python; push it here as the window would.
    bpy.ops.ed.undo_push(message="Camera Autofocus")
    bpy.ops.ed.undo()
    camera = bpy.data.objects["Camera"]
    check("undo_restores", not camera.data.dof.use_autofocus and camera.data.dof.autofocus_rack_time == 0.0
          and tuple(round(v, 4) for v in camera.data.dof.autofocus_point) == (0.0, 0.0))


# ------------------------------------------------------------------------------------------------------------------
# Off reads the animation Blender plays (review r6): the action NLA Tweak Mode sets aside, muted curves and strips.

def _keyed_action(data, name, path, keys):
    """A new action keying ``path`` on ``data`` at ``keys`` ((frame, value) pairs), left unassigned."""
    animation = data.animation_data_create()
    animation.action = bpy.data.actions.new(name)
    owner, _, prop = path.rpartition(".")
    for frame, value in keys:
        setattr(data.path_resolve(owner) if owner else data, prop, value)
        data.keyframe_insert(path, frame=frame)
    action = animation.action
    animation.action = None
    return action


def _action_curve(action, path):
    from bpy_extras import anim_utils
    return anim_utils.action_get_channelbag_for_slot(action, action.slots[0]).fcurves.find(path)


def _strip(data, action):
    track = data.animation_data.nla_tracks.new()
    strip = track.strips.new(action.name, 1, action)
    data.animation_data.nla_tracks.active = track
    track.select = strip.select = True
    return track, strip


def _nla_editor(operator, **props):
    """Runs an NLA editor operator as the editor would (an area of the startup screen shown as the NLA editor)."""
    window = bpy.context.window_manager.windows[0]
    area = window.screen.areas[0]
    kind, area.ui_type = area.ui_type, "NLA_EDITOR"
    region = next(item for item in area.regions if item.type == "WINDOW")
    try:
        with bpy.context.temp_override(window=window, area=area, region=region):
            return operator(**props) if operator.poll() else {"CANCELLED"}
    finally:
        area.ui_type = kind


def _enter_tweak(camera, upper_stack):
    """NLA Tweak Mode on the active strip through the NLA editor's operator (full stack or lower stack)."""
    for item in bpy.context.scene.objects:
        item.select_set(item == camera)
    bpy.context.view_layer.objects.active = camera
    result = _nla_editor(bpy.ops.nla.tweakmode_enter, use_upper_stack_evaluation=upper_stack)
    return result == {"FINISHED"} and camera.data.animation_data.use_tweak_mode


def _leave_tweak():
    """Leaves Tweak Mode as the editor does (the scene's own tweak flag too, or the next entry's poll refuses)."""
    _nla_editor(bpy.ops.nla.tweakmode_exit)


HOLD = "Off cannot hold it"   # In Off's refusal (look_autofocus.KEYED_TOGGLE, mode Off).


def _off(camera):
    try:
        return bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="OFF", camera=camera.name) == {"FINISHED"}, ""
    except RuntimeError as error:
        return False, str(error).strip()


def _evaluated_dof(camera):
    return camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.dof


def off_reads_the_animation_that_plays():
    from angelo_agent import look_autofocus
    on_keys = ((1, True), (10, True))
    # Autofocus keyed on in the camera's action, then Tweak Mode on a lens-only strip sets that action aside. With
    # the full stack Blender still plays it, so Off must refuse; with the lower stack it plays again on leaving Tweak
    # Mode, so Off refuses too. Proof either way: autofocus turned off by hand comes back on at the next frame.
    for upper_stack in (True, False):
        label = "full_stack" if upper_stack else "lower_stack"
        scene, camera, _point = scene_plane("CYCLES")
        data = camera.data
        lens = _keyed_action(data, "Lens", "lens", ((1, 50.0), (10, 50.0)))
        follow = _keyed_action(data, "Follow", "dof.use_autofocus", on_keys)
        _strip(data, lens)
        data.animation_data.action = follow
        entered = _enter_tweak(camera, upper_stack)
        refused, said = _off(camera)
        kept = data.dof.use_autofocus
        if not upper_stack:
            _leave_tweak()
        data.dof.use_autofocus = False
        scene.frame_set(6)
        check("off_refuses_the_tweak_saved_autofocus_" + label,
              entered and not refused and HOLD in said and kept and _evaluated_dof(camera).use_autofocus,
              said)
        _leave_tweak()
    # Focus Distance keyed in the set-aside action (full stack): Off holds the distance but must report that the
    # animation replaces it; the next frame shows it does.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    _strip(data, _keyed_action(data, "Lens", "lens", ((1, 50.0), (10, 50.0))))
    data.animation_data.action = _keyed_action(data, "Pull", "dof.focus_distance", ((1, 2.0), (10, 9.0)))
    entered = _enter_tweak(camera, True)
    bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE", camera=camera.name)
    held = focus(camera)
    done, said = _off(camera)
    receipt = look_autofocus.state(camera, bpy.context.evaluated_depsgraph_get())
    scene.frame_set(6)
    check("off_reports_the_tweak_saved_focus_distance", entered and done and receipt["focus_animated"]
          and not close(_evaluated_dof(camera).focus_distance, held), said)
    _leave_tweak()
    # Focus Distance keyed in a strip on a playing track: keys in any state count, so Off warns in each case; a muted
    # curve neither plays nor is reset (the held distance stays), a muted strip's curves are reset to the default
    # where no strip plays, and the unmuted control plays its keys.
    for case in ("muted_curve", "muted_strip", "playing"):
        scene, camera, _point = scene_plane("CYCLES")
        data = camera.data
        pull = _keyed_action(data, "Pull", "dof.focus_distance", ((1, 2.0), (10, 9.0)))
        _track, strip = _strip(data, pull)
        _action_curve(pull, "dof.focus_distance").mute = case == "muted_curve"
        strip.mute = case == "muted_strip"
        bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE", camera=camera.name)
        scene.frame_set(1)
        held = focus(camera)
        done, said = _off(camera)
        receipt = look_autofocus.state(camera, bpy.context.evaluated_depsgraph_get())
        scene.frame_set(6)
        after = _evaluated_dof(camera).focus_distance
        moved = not close(after, held)
        check("off_focus_distance_" + case, done and strip.action_slot is not None
              and receipt["focus_animated"] and moved == (case != "muted_curve")
              and close(receipt["focus_distance"], held),
              f"animated={receipt['focus_animated']} held={held:.3f} after={after:.3f} {said}")



def _generator_action(data, name, path, coefficients):
    """A new action whose one curve on ``path`` has no keys, only a Generator modifier (``coefficients``), unassigned:
    Blender evaluates it (BKE_fcurve_is_empty), though it has nothing to count."""
    animation = data.animation_data_create()
    action = animation.action = bpy.data.actions.new(name)
    curve = action.fcurve_ensure_for_datablock(data, path)
    generator = curve.modifiers.new("GENERATOR")
    generator.coefficients = coefficients
    animation.action = None
    return action, curve


def off_follows_blenders_curve_rules():
    """Curves in every state Blender treats differently (Generator-only, group mute under each evaluator, other
    indices, drivers, Tweak Mode with the NLA off, isolation, other spellings, a soloed track): Off counts them all,
    and where Blender plays them the next frame proves the refusal was needed."""
    from angelo_agent import look_autofocus
    # A Generator-only Focus Distance curve in an enabled strip: Off holds the distance but must say the animation
    # replaces it, and the next frame does.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    action, curve = _generator_action(data, "Ramp", "dof.focus_distance", (2.0, 0.5))
    _strip(data, action)
    bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE", camera=camera.name)
    scene.frame_set(1)
    held = focus(camera)
    done, said = _off(camera)
    receipt = look_autofocus.state(camera, bpy.context.evaluated_depsgraph_get())
    scene.frame_set(6)
    after = _evaluated_dof(camera).focus_distance
    check("off_generator_only_focus_distance_is_animated", done and curve.is_empty is False
          and len(curve.keyframe_points) == 0 and receipt["focus_animated"] and not close(after, held),
          f"animated={receipt['focus_animated']} held={held:.3f} after={after:.3f} {said}")
    # A Generator-only autofocus curve (constant 1: on) in the active action: Off must refuse; proof, autofocus turned
    # off by hand is on again at the next frame.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    action, _curve = _generator_action(data, "AlwaysOn", "dof.use_autofocus", (1.0, 0.0))
    data.animation_data.action = action
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    scene.frame_set(6)
    check("off_refuses_a_generator_only_autofocus", not refused and HOLD in said
          and _evaluated_dof(camera).use_autofocus, said)
    # The active action alone (no NLA) with autofocus keyed on in a muted group: Blender still plays it.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    follow = _keyed_action(data, "Grouped", "dof.use_autofocus", ((1, True), (10, True)))
    curve = _action_curve(follow, "dof.use_autofocus")
    if curve.group is None:
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(follow, follow.slots[0])
        curve.group = bag.groups.new("Focus")
    curve.group.mute = True
    data.animation_data.action = follow
    data.animation_data.action_slot = follow.slots[0]
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    scene.frame_set(6)
    check("off_refuses_a_group_muted_curve_of_the_action_alone", not refused and HOLD in said
          and _evaluated_dof(camera).use_autofocus, said)
    # The same muted group with an enabled lens strip: Blender plays the action as the NLA's action track, which
    # skips a muted group, yet Off refuses (keys in any state count) and nothing plays the toggle back on; with the NLA
    # off the action plays alone, so the refusal is proved: the curve turns autofocus back on after it is cleared by
    # hand. A non-default Focus Distance keyed in the same muted group tells a skipped curve from a reset.
    for nla_on in (True, False):
        scene, camera, _point = scene_plane("CYCLES")
        data = camera.data
        _strip(data, _keyed_action(data, "Lens", "lens", ((1, 50.0), (10, 50.0))))
        follow = _keyed_action(data, "Grouped", "dof.use_autofocus", ((1, True), (10, True)))
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(follow, follow.slots[0])
        group = bag.groups.new("Focus")
        curve = _action_curve(follow, "dof.use_autofocus")
        curve.group = group
        pull = bag.fcurves.new("dof.focus_distance")
        pull.keyframe_points.insert(1, 3.75)
        pull.keyframe_points.insert(10, 3.75)
        pull.group = group
        group.mute = True
        data.animation_data.action = follow
        data.animation_data.action_slot = follow.slots[0]
        data.animation_data.use_nla = nla_on
        data.dof.use_autofocus = True
        held = focus(camera)   # The surface distance in focus before Off: what Off must hold.
        done, said = _off(camera)
        receipt = look_autofocus.state(camera, bpy.context.evaluated_depsgraph_get())
        if not done:
            data.dof.use_autofocus = False   # By hand: only a curve that plays turns it back on at the next frame.
        scene.frame_set(6)
        dof = _evaluated_dof(camera)
        label = "nla_on" if nla_on else "nla_off"
        if nla_on:   # Refused, conservatively: the muted group plays nothing, so the toggle stays as set by hand.
            passed = not done and HOLD in said and not dof.use_autofocus and not close(dof.focus_distance, 3.75)
        else:   # Plays alone: Off refused, the toggle is on again and the keyed distance is what plays.
            passed = not done and HOLD in said and dof.use_autofocus and close(dof.focus_distance, 3.75)
        check("off_group_muted_action_with_a_strip_" + label, passed,
              f"{said} following={dof.use_autofocus} distance={dof.focus_distance:.3f} held={held:.3f}")
    # A curve on a single-value property with array index 1 (the channelbag API accepts it): Blender writes the
    # property from it all the same, so Off must refuse, and autofocus cleared by hand is on again at the next frame.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    action = bpy.data.actions.new("Indexed")
    slot = action.slots.new(id_type="CAMERA", name="Indexed")
    from bpy_extras import anim_utils
    indexed = anim_utils.action_ensure_channelbag_for_slot(action, slot).fcurves.new("dof.use_autofocus", index=1)
    indexed.keyframe_points.insert(1, 1.0)
    indexed.keyframe_points.insert(10, 1.0)
    data.animation_data_create().action = action
    data.animation_data.action_slot = slot
    data.dof.use_autofocus = True
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    scene.frame_set(6)
    check("off_refuses_a_single_value_curve_at_array_index_1", not refused and HOLD in said
          and _evaluated_dof(camera).use_autofocus, said)
    # A driver at array index 1 on autofocus (written all the same): Off refused, autofocus back on at the next frame.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    driver = data.animation_data_create().drivers.new("dof.use_autofocus", index=1).driver
    driver.type, driver.expression = "SCRIPTED", "1"
    data.dof.use_autofocus = True
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    scene.frame_set(6)
    check("off_refuses_a_driver_at_array_index_1", not refused and HOLD in said
          and _evaluated_dof(camera).use_autofocus, said)
    # Focus Distance: a muted curve at index 0 before a playing one at index 1 (3.75): Off holds but reports the
    # animation, and the next frame plays 3.75.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    action = bpy.data.actions.new("Pulls")
    slot = action.slots.new(id_type="CAMERA", name="Pulls")
    from bpy_extras import anim_utils
    bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
    muted = bag.fcurves.new("dof.focus_distance", index=0)
    muted.keyframe_points.insert(1, 9.0)
    muted.mute = True
    playing = bag.fcurves.new("dof.focus_distance", index=1)
    playing.keyframe_points.insert(1, 3.75)
    playing.keyframe_points.insert(10, 3.75)
    data.animation_data_create().action = action
    data.animation_data.action_slot = slot
    bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode="SURFACE", camera=camera.name)
    done, said = _off(camera)
    receipt = look_autofocus.state(camera, bpy.context.evaluated_depsgraph_get())
    scene.frame_set(6)
    check("off_reports_a_focus_distance_curve_after_a_muted_one", done and receipt["focus_animated"]
          and close(_evaluated_dof(camera).focus_distance, 3.75), f"{said} {receipt['focus_animated']}")
    # Tweak Mode with the NLA off (review of the fallback head): Blender evaluates the tweaked strip's action alone,
    # ignoring its group's mute, so Off is refused, and the toggle cleared by hand comes back at the next frame.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    follow = _keyed_action(data, "Grouped", "dof.use_autofocus", ((1, True), (10, True)))
    curve = _action_curve(follow, "dof.use_autofocus")
    from bpy_extras import anim_utils
    curve.group = anim_utils.action_get_channelbag_for_slot(follow, follow.slots[0]).groups.new("Focus")
    curve.group.mute = True
    _strip(data, follow)
    entered = _enter_tweak(camera, True)
    data.animation_data.use_nla = False
    data.dof.use_autofocus = True
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    scene.frame_set(6)
    check("off_refuses_a_tweaked_group_muted_curve_with_the_nla_off", entered and not refused
          and HOLD in said and _evaluated_dof(camera).use_autofocus, said)
    data.animation_data.use_nla = True
    _leave_tweak()
    # Editing a stashed action (Tweak Mode with isolation: the track soloed) while the active action keys autofocus
    # on (review r5): leaving restores that action with the solo cleared, so it plays again; Off is refused, and
    # autofocus cleared by hand is on again after leaving.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    lens = _keyed_action(data, "Lens", "lens", ((1, 50.0), (10, 50.0)))
    follow = _keyed_action(data, "Follow", "dof.use_autofocus", ((1, True), (10, True)))
    data.animation_data.action = follow
    _strip(data, lens)
    for item in scene.objects:
        item.select_set(item == camera)
    bpy.context.view_layer.objects.active = camera
    entered = _nla_editor(bpy.ops.nla.tweakmode_enter, isolate_action=True,
                          use_upper_stack_evaluation=True) == {"FINISHED"} and data.animation_data.use_tweak_mode
    data.dof.use_autofocus = True
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    _nla_editor(bpy.ops.nla.tweakmode_exit, isolate_action=True)
    scene.frame_set(6)
    check("off_refuses_an_action_that_resumes_after_an_isolated_edit", entered and not refused
          and HOLD in said and not data.animation_data.use_tweak_mode
          and _evaluated_dof(camera).use_autofocus, said)
    # A curve stored under another spelling of the same property ("dof.use_autofocus.", which Blender's path parser
    # resolves to it): Off must see it; autofocus cleared by hand is on again at the next frame.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    action = bpy.data.actions.new("Spelled")
    slot = action.slots.new(id_type="CAMERA", name="Spelled")
    from bpy_extras import anim_utils
    spelled = anim_utils.action_ensure_channelbag_for_slot(action, slot).fcurves.new("dof.use_autofocus.")
    spelled.keyframe_points.insert(1, 1.0)
    spelled.keyframe_points.insert(10, 1.0)
    data.animation_data_create().action = action
    data.animation_data.action_slot = slot
    data.dof.use_autofocus = True
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    scene.frame_set(6)
    played = _evaluated_dof(camera).use_autofocus
    check("off_refuses_another_spelling_of_the_autofocus_path", not refused and HOLD in said and played,
          f"{said} played={played}")   # Blender's parser takes the trailing "." (rna_path.cc), so it plays.
    # Tweak Mode on a lens-only strip with the NLA off (review r10): the action set aside (autofocus keyed on) does not
    # play now, but it is the active action again on leaving Tweak Mode and then plays alone, so Off is refused; proof,
    # autofocus cleared by hand is on again after leaving Tweak Mode with the NLA still off.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    lens = _keyed_action(data, "Lens", "lens", ((1, 50.0), (10, 50.0)))
    aside = _keyed_action(data, "Aside", "dof.use_autofocus", ((1, True), (10, True)))
    data.animation_data.action = aside
    _strip(data, lens)
    entered = _enter_tweak(camera, True)
    data.animation_data.use_nla = False
    data.dof.use_autofocus = True
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    _leave_tweak()
    scene.frame_set(6)
    check("off_refuses_a_set_aside_action_that_resumes_with_the_nla_off", entered and not refused
          and HOLD in said and not data.animation_data.use_tweak_mode
          and _evaluated_dof(camera).use_autofocus, said)
    data.animation_data.use_nla = True
    # Autofocus keyed on in the active action while a lens-only track is soloed: the action track does not play now,
    # but its keys can play again once the solo is cleared, so Off refuses and changes nothing.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    track, _lens = _strip(data, _keyed_action(data, "Lens", "lens", ((1, 50.0), (10, 50.0))))
    follow = _keyed_action(data, "Follow", "dof.use_autofocus", ((1, True), (10, True)))
    data.animation_data.action = follow
    data.animation_data.action_slot = follow.slots[0]
    track.is_solo = True
    scene.frame_set(1)
    data.dof.use_autofocus = True
    done, said = _off(camera)
    check("off_refused_while_a_lens_track_is_soloed", not done and HOLD in said and track.is_solo
          and data.dof.use_autofocus, said)
    track.is_solo = False


def off_reads_every_curve_that_names_it():
    """Review r6 of the fallback: Off reads every curve and driver that can reach the camera, by text, in any state.
    Each refusal is proved by the next frame where Blender plays the keys, and graph admission (deg_builder_nodes.cc)
    follows the same rule, so a curve that turns autofocus on gets the autofocus pass: the camera focuses on the
    surface, not at its stale Focus Distance."""
    from bpy_extras import anim_utils

    def surface_then_off(camera):
        """The surface distance with autofocus on, then Off; autofocus is then cleared by hand, with a stale Focus
        Distance far from the surface, so only keys that play turn it on and only the pass focuses on the surface."""
        scene = bpy.context.scene
        camera.data.dof.use_autofocus = True
        scene.frame_set(1)
        surface = focus(camera)
        refused, said = _off(camera)
        camera.data.dof.use_autofocus = False
        camera.data.dof.focus_distance = surface + 20.0
        return surface, refused, said

    def proved(camera, surface):
        """The keys turn autofocus on and the pass runs: the card moves closer first, so only a fresh autofocus result
        matches Blender's own ray cast at frame 6 (never a distance cached before, nor the stale Focus Distance)."""
        scene = bpy.context.scene
        card = next(item for item in scene.objects if item.name.startswith("Card"))
        card.location.y -= 0.5
        scene.frame_set(6)
        want = expected_depth(scene, camera, (0.0, 0.0))
        return _evaluated_dof(camera).use_autofocus and close(focus(camera), want) and not close(want, surface)

    # Editing a stashed lens action in isolation (its track soloed) while another track's strip keys autofocus on:
    # leaving clears the solo, and that track plays again.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    _strip(data, _keyed_action(data, "Follow", "dof.use_autofocus", ((1, True), (10, True))))
    lens_track, _lens = _strip(data, _keyed_action(data, "Lens", "lens", ((1, 50.0), (10, 50.0))))
    for item in scene.objects:
        item.select_set(item == camera)
    bpy.context.view_layer.objects.active = camera
    data.dof.use_autofocus = True
    entered = _nla_editor(bpy.ops.nla.tweakmode_enter, isolate_action=True,
                          use_upper_stack_evaluation=True) == {"FINISHED"} and data.animation_data.use_tweak_mode
    soloed = lens_track.is_solo
    refused, said = _off(camera)
    data.dof.use_autofocus = False
    _nla_editor(bpy.ops.nla.tweakmode_exit, isolate_action=True)
    scene.frame_set(6)
    check("off_refuses_a_track_that_resumes_after_an_isolated_edit", entered and soloed and not lens_track.is_solo
          and not refused and HOLD in said and _evaluated_dof(camera).use_autofocus,
          f"{said} entered={entered} soloed={soloed}")
    # A path that runs through another property before naming autofocus ("dof.focus_distance.use_autofocus"):
    # refused; where Blender plays it, the graph admits the camera and it focuses on the surface.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    action = bpy.data.actions.new("Through")
    slot = action.slots.new(id_type="CAMERA", name="Through")
    through = anim_utils.action_ensure_channelbag_for_slot(action, slot).fcurves.new("dof.focus_distance.use_autofocus")
    through.keyframe_points.insert(1, 1.0)
    through.keyframe_points.insert(10, 1.0)
    data.animation_data_create().action = action
    data.animation_data.action_slot = slot
    surface, refused, said = surface_then_off(camera)
    played = proved(camera, surface)
    check("off_refuses_a_path_through_another_property", not refused and HOLD in said and played,
          f"{said} played={played} surface={surface:.3f} now={focus(camera):.3f}")
    # The camera object's own action keying its data's autofocus ("data.dof.use_autofocus"): refused, proved.
    scene, camera, _point = scene_plane("CYCLES")
    action = bpy.data.actions.new("ObjectFollow")
    slot = action.slots.new(id_type="OBJECT", name="ObjectFollow")
    curve = anim_utils.action_ensure_channelbag_for_slot(action, slot).fcurves.new("data.dof.use_autofocus")
    curve.keyframe_points.insert(1, 1.0)
    curve.keyframe_points.insert(10, 1.0)
    camera.animation_data_create().action = action
    camera.animation_data.action_slot = slot
    surface, refused, said = surface_then_off(camera)
    check("off_refuses_the_camera_objects_own_autofocus_keys", not refused and HOLD in said
          and proved(camera, surface), f"{said} surface={surface:.3f} now={focus(camera):.3f}")
    # The trailing-"." spelling in the action Tweak Mode set aside (lens strip tweaked, upper stack): refused, and the
    # set-aside action turns autofocus back on after leaving Tweak Mode.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    lens = _keyed_action(data, "Lens", "lens", ((1, 50.0), (10, 50.0)))
    aside = bpy.data.actions.new("AsideSpelled")
    aside_slot = aside.slots.new(id_type="CAMERA", name="AsideSpelled")
    spelled = anim_utils.action_ensure_channelbag_for_slot(aside, aside_slot).fcurves.new("dof.use_autofocus.")
    spelled.keyframe_points.insert(1, 1.0)
    spelled.keyframe_points.insert(10, 1.0)
    data.animation_data.action = aside
    data.animation_data.action_slot = aside_slot
    _strip(data, lens)
    entered = _enter_tweak(camera, True)
    surface, refused, said = surface_then_off(camera)
    _leave_tweak()
    check("off_refuses_a_set_aside_spelling_that_plays_after_tweak_mode", entered and not refused and HOLD in said
          and not data.animation_data.use_tweak_mode and proved(camera, surface),
          f"{said} entered={entered} now={focus(camera):.3f} surface={surface:.3f}")
    # Focus Object and Surface Under Point write the toggle too: with autofocus keyed, each is refused before any
    # change, naming its mode, and the camera keeps its settings.
    scene, camera, _point = scene_plane("CYCLES")
    data = camera.data
    data.animation_data_create().action = _keyed_action(data, "Follow", "dof.use_autofocus", ((1, True), (10, True)))
    data.animation_data.action_slot = data.animation_data.action.slots[0]
    data.dof.use_autofocus = True
    data.dof.use_dof = False   # Surface and Focus Object would turn it on: a refusal must not.
    for mode, label, props in (("OBJECT", "Focus Object", {"target": "Card"}), ("SURFACE", "Surface Under Point",
                                                                                   {"point": (0.1, 0.0)})):
        before = (data.dof.use_dof, data.dof.use_autofocus, data.dof.focus_object, tuple(data.dof.autofocus_point))
        try:
            result, said = bpy.ops.angelo.camera_autofocus("EXEC_DEFAULT", mode=mode, camera=camera.name, **props), ""
        except RuntimeError as error:
            result, said = {"CANCELLED"}, str(error).strip()
        after = (data.dof.use_dof, data.dof.use_autofocus, data.dof.focus_object, tuple(data.dof.autofocus_point))
        check("refuses_%s_while_autofocus_is_keyed" % mode.lower(), result != {"FINISHED"}
              and f"{label} cannot hold it" in said and after == before, f"{result} {said} {before} {after}")
    # A muted curve on an add-on's camera property whose name only begins like autofocus's: another identifier, so
    # Off is allowed, and the property's getter never runs while Off reads the animation.
    calls = []
    bpy.types.Camera.use_autofocus_weights = bpy.props.FloatVectorProperty(
        size=2, get=lambda _self: calls.append("get") or (0.0, 0.0))
    try:
        scene, camera, _point = scene_plane("CYCLES")
        data = camera.data
        action = bpy.data.actions.new("Weights")
        slot = action.slots.new(id_type="CAMERA", name="Weights")
        weights = anim_utils.action_ensure_channelbag_for_slot(action, slot).fcurves.new("use_autofocus_weights[0]")
        weights.keyframe_points.insert(1, 1.0)
        weights.mute = True
        data.animation_data_create().action = action
        data.animation_data.action_slot = slot
        data.dof.use_autofocus = True
        scene.frame_set(1)
        calls.clear()
        done, said = _off(camera)
        check("off_reads_no_addon_getter_and_tells_identifiers_apart", done and calls == [], f"{said} calls={calls}")
    finally:
        del bpy.types.Camera.use_autofocus_weights


def off_and_look_read_every_layer():
    """Animation Layers (r40 MUST 2): keys on a lower layer play while an empty layer above is active. Off's text rule,
    Camera Look's counts and paths, and the file scan read every layer, not only the active one (which editing and
    keying use). Negative control: with the active-layer lookup these all miss the keys and Off is accepted."""
    from angelo_agent import look_autofocus_anim, look_scan
    scene, camera = new_scene()
    data = camera.data
    data.dof.use_autofocus = True
    data.keyframe_insert("dof.use_autofocus", frame=1)
    data.keyframe_insert("lens", frame=1)
    action = data.animation_data.action
    top = action.layers.new("Top")
    action.layers.active = top
    check("layers_two_top_active", len(action.layers) == 2 and action.layers.active == top
          and len(top.strips) == 0, str([layer.name for layer in action.layers]))
    check("lower_layer_toggle_counts", look_autofocus_anim.can_set(camera, look_autofocus_anim.AUTOFOCUS))
    check("lower_layer_lens_counted", look_autofocus_anim.count_naming(camera, "lens") == 1)
    check("lower_layer_paths_listed", {"dof.use_autofocus", "lens"} <= set(look_autofocus_anim.animation_paths(data)),
          str(look_autofocus_anim.animation_paths(data)))
    scanned = {(kind, text) for kind, block, text in look_scan._scan() if block == action}
    check("lower_layer_scanned", ("path", "lens") in scanned and ("path", "dof.use_autofocus") in scanned,
          str(sorted(scanned)))
    done, message = _off(camera)
    check("off_refused_over_lower_layer_keys", not done and HOLD in message, message)
    check("off_changed_nothing", data.dof.use_autofocus)


def run(phases):
    """Runs ``phases`` in order, writes the report and exits 0 only when every check ran and passed."""
    bpy.context.preferences.edit.use_global_undo = True   # Undo in a background run (as test_blender_anim_keys).
    if not hasattr(bpy.types, "ANGELO_OT_camera_autofocus"):
        from angelo_agent import look_ui
        look_ui.register()   # The add-on is not enabled in a factory-startup background run (as test_blender_look).
    try:
        for phase in phases:
            REPORT["phase"] = phase.__name__
            phase()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    write_report()
    print("ANGELO_AUTOFOCUS", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":   # Blender's --python runs this file as __main__; the EEVEE suite imports it.
    run((engines_agree, animation_renders, hidden_surfaces, eligibility_by_engine, two_view_layers_share_a_camera,
         following_without_keys, modes_operator_and_undo, off_reads_the_animation_that_plays,
         off_follows_blenders_curve_rules, off_reads_every_curve_that_names_it, off_and_look_read_every_layer))
