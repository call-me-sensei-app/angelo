# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real viewport pixels, displaced meshes, edit-session guards and Save/Reopen for Edit Bevels."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import time
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

import bevel_card_qa as qa
import bevel_edit_round6_gui as round6
import bevel_edit_round7_gui as round7
import qa_boot
from bevel_edit_mixed_scene import set_uv_selection, uv_selection
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

product_env.clear('DISABLE_DEFAULT_CHAT')   # Its startup waits for Angelo's default chat (as the card suites).

OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
STATE = {"phase": "boot", "success": False, "checks": {}, "observed": {}, "screenshots": []}
START = time.monotonic()


def check(name, condition, **observed):
    STATE["checks"][name] = bool(condition)
    STATE["observed"][name] = observed


def fresh():
    from angelo_agent import card_host

    card_host.close("lost", wake=False)
    with qa.override():
        if bpy.context.mode == 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='OBJECT')
    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def pixels(name, rect, *, redraw=True):
    path = qa.capture(OUT, STATE["screenshots"], name + ".png", redraw=redraw)
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        data = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(data)
    finally:
        bpy.data.images.remove(image)
    scale_x, scale_y = width / qa.main_window().width, height / qa.main_window().height
    x, y, w, h = rect
    return data.reshape(height, width, 4)[round(y * scale_y):round((y + h) * scale_y),
                                          round(x * scale_x):round((x + w) * scale_x), :3]


def colour_mask(image, channel):
    other = np.delete(image, channel, axis=2).max(axis=2)
    return image[:, :, channel] > other + 0.12


def inside(mask):
    """Avoid antialiasing when testing the faces and background on either side of a silhouette."""
    result = mask.copy()
    for axis in (0, 1):
        for shift in (-2, -1, 1, 2):
            result &= np.roll(mask, shift, axis=axis)
    result[:2, :] = result[-2:, :] = result[:, :2] = result[:, -2:] = False
    return result


def pixel_scene(label, scale, yaw):
    fresh()
    obj = qa.make("Original", qa.crate_bm())
    reference = qa.make("Wider reference", qa.crate_bm(width=0.46, segments=1))
    obj.scale = reference.scale = scale
    obj.color = reference.color = (0.03, 0.16, 0.85, 1.0)
    reference.hide_set(True)
    qa.frame([obj], zoom=-2)
    with qa.override():
        if yaw:
            bpy.ops.view3d.view_orbit(angle=yaw, type='ORBITLEFT')
    area, _region = qa.view3d()
    space = area.spaces.active
    space.overlay.show_overlays = False
    space.show_gizmo = False
    space.shading.type = 'SOLID'
    space.shading.color_type = 'OBJECT'
    space.shading.light = 'FLAT'
    space.shading.background_type = 'WORLD'
    space.region_3d.view_perspective = 'ORTHO'
    space.region_3d.update()
    rotation = space.region_3d.view_rotation.copy()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1)
    occluder = qa.make("Foreground", bm, rotation @ Vector((0, 0, 3)))
    occluder.rotation_mode = 'QUATERNION'
    occluder.rotation_quaternion = rotation
    occluder.scale = (0.68, 0.42, 0.12)
    occluder.color = (0.9, 0.035, 0.045, 1)
    if label != "cube":
        blue, red = (bpy.data.materials.new(name) for name in ("Bevel surface paint", "Foreground paint"))
        blue.diffuse_color, red.diffuse_color = obj.color, occluder.color
        for item, material in ((obj, blue), (reference, blue), (occluder, red)):
            item.data.materials.append(material)
        space.shading.color_type = 'MATERIAL'
    qa.main_window().view_layer.update()
    rect = qa.mesh_rect(obj)

    original = pixels(label + "-original", rect)
    obj.hide_set(True)
    reference.hide_set(False)
    expected = pixels(label + "-reference", rect)
    occluder.hide_set(True)
    exposed = pixels(label + "-reference-unoccluded", rect)
    occluder.hide_set(False)
    reference.hide_set(True)
    obj.hide_set(False)
    occlusion = inside(colour_mask(expected, 0) & colour_mask(exposed, 2))
    behind = inside(colour_mask(original, 2) & ~colour_mask(expected, 2) & ~colour_mask(expected, 0))
    qa.open_card(obj)
    with qa.override():
        source = qa.card().source
        source.set(width=0.46, segments=1, profile=0.5)
    if not qa.card().fold.folded:
        qa.card().fold.toggle()
    actual = pixels(label + "-preview", rect)
    check(label + "_staged_mesh_exists", source.changed and qa.equals_bevel(None, 0.46, 1, 0.5),
          expected="a private one-segment bevel at width 0.46", observed_faces=len(qa.preview_geometry()[2]))
    for name, mask in (("foreground_occlusion", occlusion), ("receding_silhouette", behind)):
        count = int(mask.sum())
        matched = int((np.max(abs(actual - expected), axis=2)[mask] < 0.035).sum())
        check(f"{label}_{name}", count >= 24 and matched >= 0.93 * count,
              expected="at least 93% match with independently beveled reference", sampled=count, matched=matched)
    from angelo_agent import card_host

    card_host.close("done")
    if label == "cube":
        from angelo_agent.detail_insert_stage import private_mesh

        # Drop the actual borrowed Mesh without explicitly clearing the override. The old silhouette returns.
        with bpy.data.temp_data() as data, qa.override(), bpy.context.temp_override(blend_data=data, view_layer=None):
            bm = qa.crate_bm(width=0.46, segments=1)
            try:
                mesh = private_mesh(data, bm)
                installed = obj.angelo_preview_mesh_set(mesh)
            finally:
                bm.free()
            # Screenshot uses the document context, while the borrow is still live.
            with bpy.context.temp_override(blend_data=bpy.data, view_layer=qa.main_window().view_layer):
                borrowed = pixels(label + "-borrowed", rect)
        yield "automatic viewport refresh after private mesh release"
        rc = pixels(label + "-after-private-free", rect, redraw=False)
        compare = lambda first, second: float(np.mean(np.max(abs(first - second), axis=2)[behind] < 0.035))
        shown, restored = (compare(borrowed, expected), compare(rc, original)) if behind.any() else (0, 0)
        check("freeing_private_mesh_clears_native_override", installed and min(shown, restored) > 0.93,
              expected="preview, then original pixels", shown=shown, restored=restored)

        with qa.override():
            bpy.ops.ed.undo_push(message="Before unrelated scene property")
            bpy.context.scene["bevel fixture revision"] = 1
            bpy.ops.ed.undo_push(message="After unrelated scene property")
        with bpy.data.temp_data() as data:
            bm = qa.crate_bm(width=0.46, segments=1)
            try:
                with qa.override(), bpy.context.temp_override(blend_data=data, view_layer=None):
                    mesh = private_mesh(data, bm)
                    installed = obj.angelo_preview_mesh_set(mesh)
            finally:
                bm.free()
            before_undo = pixels(label + "-raw-borrow-before-undo", rect)
            with qa.override():
                status = bpy.ops.ed.undo()
            after_undo = pixels(label + "-raw-borrow-after-undo", rect)
            back = compare(after_undo, original) if behind.any() else 0
            visible = compare(before_undo, expected) if behind.any() else 0
            check("raw_native_borrow_retires_on_undo_while_mesh_still_exists", installed and status == {'FINISHED'} and
                  min(back, visible) > 0.93 and len(mesh.polygons) > 0 and qa.card() is None,
                  expected="Undo discards the borrowed draw mesh with its private Main still open", before=visible,
                  after=back, private_faces=len(mesh.polygons), undo_status=sorted(status))


def multires_case(already_present):
    from angelo_agent.bevel_edit_live import DISPLACEMENT

    fresh()
    obj = qa.make("Displaced bevel mesh", qa.crate_bm())

    def add_grids():
        modifier = obj.modifiers.new("Stored sculpt grids", 'MULTIRES')
        with qa.override():
            status = bpy.ops.object.multires_subdivide(modifier=modifier.name, mode='SIMPLE')
        return status == {'FINISHED'} and obj.angelo_bevel_edit_has_displacement()

    qa.activate(obj)
    grids = add_grids() if already_present else False
    qa.open_card(obj)
    source = qa.card().source
    with qa.override():
        source.set(segments=1, profile=0.5)
    ready = source.changed
    if not already_present:
        grids = add_grids()
    before = qa.geometry_and_bindings(obj)
    with qa.override():
        status = bpy.ops.angelo.bevel_edit_commit(remove=True)
    message = source.error
    check(f"displacement_guard_{already_present}", grids and ready != already_present and status == {'CANCELLED'}
          and source.has_displacement() and qa.geometry_and_bindings(obj) == before and
          (already_present or message == DISPLACEMENT),
          expected="refusal with the native grids and their base geometry intact", has_grids=grids,
          preview_before_grids=ready, status=sorted(status), message=message)


def participants(*, linked_mesh=False):
    from angelo_agent.bevel_edit_live import PARTICIPANTS_CHANGED
    from angelo_agent.bevel_edit_view import SHARED_MESH

    fresh()
    obj = qa.make("Opening active", qa.crate_bm())
    if linked_mesh:
        second = bpy.data.objects.new("Opening companion", obj.data)
        bpy.context.scene.collection.objects.link(second)
        second.location.x = 3
    else:
        second = qa.make("Opening companion", qa.crate_bm(), (3, 0, 0))
    third = qa.make("Replacement companion", qa.crate_bm(), (6, 0, 0))
    qa.activate(obj)
    bpy.context.view_layer.update()
    second.select_set(True)
    with qa.override():
        bpy.ops.object.mode_set(mode='EDIT')
        opening = sorted(o.name for o in bpy.context.objects_in_mode)
        bpy.ops.angelo.bevel_edit_tool()
        source = qa.card().source
        source.set(segments=1, profile=0.5)
    before = qa.geometry_and_bindings(obj)
    if linked_mesh:
        with qa.override():
            status = bpy.ops.angelo.bevel_edit_commit()
            final = sorted(o.name for o in bpy.context.objects_in_mode)
        check("shared_mesh_preview_refusal_preserves_the_actual_edit_base",
              status == {'CANCELLED'} and opening == final == [obj.name] and source.admission == SHARED_MESH and
              obj.data == second.data and qa.geometry_and_bindings(obj) == before,
              expected="no Edit Mode transition or mesh write for a linked duplicate", opening=opening, after=final,
              status=sorted(status), reason=source.admission)
        return
    second.select_set(False)
    third.select_set(True)
    with qa.override():
        status = bpy.ops.angelo.bevel_edit_commit()
        selected = sorted(o.name for o in bpy.context.selected_objects)
    check("changed_edit_participants_refuse_apply", opening == sorted([obj.name, second.name]) and
          status == {'CANCELLED'} and selected == sorted([obj.name, third.name]) and obj.mode == 'OBJECT' and
          source.error == PARTICIPANTS_CHANGED and qa.geometry_and_bindings(obj) == before,
          expected="preserve the new selection and opening geometry", opening=opening, selected=selected,
          status=sorted(status), message=source.error)


def deferred_face_mode(opening_mode):
    fresh()
    obj = qa.make("Synced UV selection", qa.crate_bm())
    qa.activate(obj)
    with qa.override():
        bpy.context.scene.tool_settings.mesh_select_mode = opening_mode
        bpy.ops.object.mode_set(mode='EDIT')
        uv_before = set_uv_selection(obj)[0]
        bpy.ops.angelo.bevel_edit_tool()
        source = qa.card().source
        source.set(segments=1, profile=0.5)
        previewed = source.changed
        bpy.context.scene.tool_settings.mesh_select_mode = (False, False, True)
    window = qa.main_window()
    owner, _region = qa.view3d()
    other = next(area for area in window.screen.areas if area != owner and area.type == 'CONSOLE')
    previous = other.ui_type
    other.type = 'VIEW_3D'
    try:
        yield "second viewport"
        region = next(r for r in other.regions if r.type == 'WINDOW')
        x, y = region.x + region.width // 2, region.y + region.height // 2
        window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
        for value in ('PRESS', 'RELEASE'):
            window.event_simulate(type='TAB', value=value, x=x, y=y)
        for _ in range(20):
            if qa.card() is None and obj.mode == 'EDIT':
                break
            yield "deferred close"
        uv_after = uv_selection(obj)[0] if obj.mode == 'EDIT' else None
        label = "vertex" if opening_mode[0] else "edge"
        check(f"foreign_face_selection_leaves_blenders_uv_state_{label}", uv_before and previewed and uv_after is False and
              qa.card() is None, expected_uv_sync=False, opening_uv_sync=uv_before, observed_uv_sync=uv_after,
              mode=obj.mode, previewed=previewed, closed=qa.card() is None)
    finally:
        other.ui_type = previous


def soften_card():
    fresh()
    obj = qa.make("Sharp cube", qa.crate_bm(width=0))
    corner = min(obj.data.vertices, key=lambda v: tuple(v.co))
    expected = tuple(corner.co)
    child = bpy.data.objects.new("Corner child", None)
    bpy.context.scene.collection.objects.link(child)
    child.parent = obj
    child.parent_type = 'VERTEX'
    child.parent_vertices = (corner.index, 0, 0)
    qa.frame([obj])
    qa.open_card(obj)
    yield "draw Bevel the Sharp Edges"
    if qa.card().fold.folded:
        qa.click("collapse")
        yield "open the card"
    qa.click("soften")
    yield "preview sharp edges around the bound corner"
    source = qa.card().source
    kept = source.changed and expected in qa.preview_geometry()[0]
    refused = source.refused_parents
    qa.click("apply")
    yield "apply Soften"
    actual = tuple(obj.data.vertices[child.parent_vertices[0]].co)
    facts = obj.get("_angelo_bevel_edit")
    check("soften_card_keeps_the_bound_cube_corner", kept and actual == expected and refused == 3 and
          facts is not None and facts.get("softened_edges", 0) == 9 and qa.card() is None,
          expected_point=expected, observed_point=actual, visible_in_preview=kept, refused_edges=refused,
          facts=facts.to_dict() if facts is not None else {}, closed=qa.card() is None)


def saved_scene():
    fresh()
    # Earlier cases leave orphan objects in other scenes; a saved file drops them, which is not this case's subject.
    bpy.data.orphans_purge(do_recursive=True)
    bm = qa.crate_bm()
    # A separate triangle carries the Hook and vertex-parent bindings: every crate vertex is a bevel rail, and the
    # native protection rightly refuses to rebuild a bevel whose rail is bound.
    far = [bm.verts.new(co) for co in ((3.0, 0.0, 0.0), (3.2, 0.0, 0.0), (3.0, 0.2, 0.0))]
    bm.faces.new(far)
    bm.verts.index_update()
    bound = tuple(vert.index for vert in far)
    obj = qa.make("Saved bevel base", bm)
    name = obj.name
    qa.author_values(obj)
    qa.bind_vertices(obj, bound, hook_indices=bound)
    obj["_angelo_bevel_edit"] = {"previous_commit": 7}

    def signature(current):
        return (qa.geometry_and_bindings(current), qa.authored_values(current, None),
                current["_angelo_bevel_edit"].to_dict(), sorted(o.name for o in bpy.data.objects),
                sorted(mesh.name for mesh in bpy.data.meshes))

    before = signature(obj)
    qa.open_card(obj)
    with qa.override():
        source = qa.card().source
        source.set(segments=1, profile=0.5)
    staged = source.changed and qa.preview_geometry() != before[0][:3]
    path = str(OUT / "active-preview.blend")
    saved = bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    still_open = qa.card() is not None and source.changed and signature(obj) == before
    opened = bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    yield "reopen the blend file"
    after = signature(bpy.data.objects[name])
    same = [old == new for old, new in zip(before, after, strict=True)]
    check("save_reopen_excludes_the_staged_mesh", staged and still_open and saved == opened == {'FINISHED'} and
          all(same) and qa.card() is None and source.closed,
          expected="original geometry, authored values, bindings, receipt and Main IDs", same=same,
          preview_before_save=staged, still_open_after_save=still_open, closed_at_load=source.closed,
          admission=source.admission, error=source.error, before_objects=before[3], after_objects=after[3],
          save_status=sorted(saved), open_status=sorted(opened))


def cases():
    while not qa_boot.started():
        yield "startup"
    yield from pixel_scene("cube", (1, 1, 1), 0)
    yield "second pixel scene"
    yield from pixel_scene("scaled_crate", (1.3, 0.7, 1.5), 0.36)
    multires_case(True)
    multires_case(False)
    participants()
    participants(linked_mesh=True)
    yield from deferred_face_mode((True, False, False))
    yield from deferred_face_mode((False, True, False))
    yield from soften_card()
    round6.refused_previews(check, fresh)
    round6.queued_and_preempted(check, fresh)
    round6.second_window(check, fresh)
    round6.local_view_and_read_only(check, fresh, OUT)
    yield from round6.invalidate_and_refuse(check, fresh)
    yield from round7.launch_visibility(check, fresh)
    round7.visibility_at_write_boundary(check, fresh)
    yield from round7.view_loss(check, fresh)
    round7.rollback_after_write(check, fresh)
    round6.preview_and_apply(check, fresh, pixels, inside, colour_mask)
    round6.dense_preview_timings(check, fresh)
    yield from saved_scene()


STEPS = cases()


def tick():
    try:
        assert time.monotonic() - START < 200, STATE["phase"]
        STATE["phase"] = next(STEPS)
        return 0.3
    except StopIteration:
        STATE.update(phase="complete", success=bool(STATE["checks"]) and all(STATE["checks"].values()))
    except Exception:
        STATE["error"] = traceback.format_exc()
    (OUT / "bevel-edit-preview-gui.json").write_text(json.dumps(STATE, indent=2))
    bpy.ops.wm.quit_blender()
    return None


bpy.context.preferences.use_preferences_save = False
bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
