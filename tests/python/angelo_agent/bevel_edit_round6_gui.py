# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Edit Bevels admissions, real preview parity, card ownership and invalidation."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

import bevel_card_qa as qa
import qa_hit
from angelo_agent import bevel_edit_live, bevel_edit_view, card_host, card_kit
from angelo_agent.live_target import scene_ref, window_ref


def _set(source, **settings):
    with qa.override():
        source.set(**settings)


def _active(obj):
    bpy.context.view_layer.update()
    qa.activate(obj)


def refused_previews(check, fresh):
    class ExternalViewport(bpy.types.RenderEngine):
        bl_idname = 'ANGELO_QA_EXTERNAL_VIEWPORT'
        bl_label = 'QA External Viewport'

        def view_update(self, _context, _depsgraph):
            pass

        def view_draw(self, _context, _depsgraph):
            pass

    def modifier(obj, kind):
        mod = obj.modifiers.new("Viewport stack", kind)
        if kind == 'SIMPLE_DEFORM':
            mod.deform_method, mod.angle = 'TWIST', 0.6

    def shared(obj, linked):
        user = bpy.data.objects.new("Another mesh user", obj.data)
        if linked:
            bpy.context.scene.collection.objects.link(user)
        return user

    def nested_instance(obj):
        outer = bpy.data.collections.new("Instanced assembly")
        inner = bpy.data.collections.new("Assembly part")
        outer.children.link(inner)
        inner.objects.link(obj)
        instance = bpy.data.objects.new("Previewed through an instance", None)
        bpy.context.scene.collection.objects.link(instance)
        instance.instance_type, instance.instance_collection = 'COLLECTION', outer
        return (inner, outer)

    def geometry_reference(obj):
        group = bpy.data.node_groups.new("Geometry source prototype", 'GeometryNodeTree')
        group.nodes.new('GeometryNodeObjectInfo').inputs["Object"].default_value = obj
        return group

    cases = (
        ('array', lambda obj: modifier(obj, 'ARRAY'), bevel_edit_view.UNSUPPORTED_MODIFIERS),
        ('deform', lambda obj: modifier(obj, 'SIMPLE_DEFORM'), bevel_edit_view.UNSUPPORTED_MODIFIERS),
        ('linked_duplicate', lambda obj: shared(obj, True), bevel_edit_view.SHARED_MESH),
        ('data_only_user', lambda obj: shared(obj, False), bevel_edit_view.SHARED_MESH),
        ('nested_instance', nested_instance, bevel_edit_view.INSTANCED_MESH),
        ('node_geometry_source', geometry_reference, bevel_edit_view.INSTANCED_MESH),
        ('external_renderer', lambda _obj: None, bevel_edit_view.UNSUPPORTED_VIEW),
        ('wire_display', lambda obj: setattr(obj, "display_type", 'WIRE'), bevel_edit_view.UNSUPPORTED_VIEW),
    )
    for name, configure, reason in cases:
        fresh()
        obj = qa.make("Viewport surface", qa.crate_bm())
        _active(obj)
        resources = configure(obj)
        area, _ = qa.view3d()
        scene = scene_ref(bpy.context.scene)
        previous_engine, previous_shading = scene().render.engine, area.spaces.active.shading.type
        try:
            if name == 'external_renderer':
                bpy.utils.register_class(ExternalViewport)
                scene().render.engine = ExternalViewport.bl_idname
                area.spaces.active.shading.type = 'RENDERED'
            else:
                area.spaces.active.shading.type = 'SOLID'
            opening = qa.geometry_and_bindings(obj)
            qa.open_card(obj)
            source = qa.card().source
            _set(source, segments=1)
            with qa.override():
                result = bpy.ops.angelo.bevel_edit_commit(remove=True)
            after = qa.geometry_and_bindings(obj)
            check(f"truthful_preview_admission_{name}", source.admission == reason and not source.changed and
                  result == {'CANCELLED'} and opening == after,
                  expected=reason, observed=source.admission, status=sorted(result), unchanged=opening == after)
        finally:
            card_host.close("cancelled")
            area.spaces.active.shading.type = previous_shading
            if name == 'external_renderer':
                scene().render.engine = previous_engine
                bpy.utils.unregister_class(ExternalViewport)
            elif name == 'nested_instance':
                for collection in resources:
                    bpy.data.collections.remove(collection)
            elif name == 'node_geometry_source':
                bpy.data.node_groups.remove(resources)
            elif name == 'data_only_user':
                bpy.data.objects.remove(resources)


def _settled(pixels, render):
    """EEVEE compiles shaders in a background job and draws "Preparing the preview" until it ends: capture only
    after it has, redrawing meanwhile (bounded at 60 s)."""
    if not render:
        return pixels
    import time

    def capture(name, rect):
        deadline = time.monotonic() + 60.0
        while True:
            with qa.override():
                bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
            if not bpy.app.is_job_running('SHADER_COMPILATION') or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        with qa.override():
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        return pixels(name, rect)
    return capture


def preview_and_apply(check, fresh, pixels, inside, colour_mask):
    raw_pixels = pixels
    for render in (False, True):
        fresh()
        obj = qa.make("Preview subject", qa.crate_bm())
        _active(obj)
        area, region = qa.view3d()
        scene, space = scene_ref(bpy.context.scene), area.spaces.active
        previous = scene().render.engine, space.shading.type, space.overlay.show_overlays, space.show_gizmo
        label = 'eevee' if render else 'workbench'
        try:
            scene().render.engine = 'BLENDER_EEVEE'
            space.shading.type = 'RENDERED' if render else 'SOLID'
            space.shading.color_type = 'OBJECT'
            space.shading.light = 'FLAT'
            space.overlay.show_overlays = space.show_gizmo = False
            qa.frame([obj], zoom=-3)
            space.region_3d.view_perspective = 'ORTHO'
            rotation = space.region_3d.view_rotation.copy()
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=1.0)
            behind = qa.make("Revealed object", bm, rotation @ Vector((0, 0, -4)))
            behind.rotation_mode, behind.rotation_quaternion = 'QUATERNION', rotation
            behind.scale = (3, 3, 0.1)
            for item, colour in ((obj, (0.04, 0.10, 0.85, 1)), (behind, (0.04, 0.75, 0.05, 1))):
                item.color = colour
                if render:
                    material = bpy.data.materials.new(item.name + " emission")
                    material.use_nodes = True
                    shader = material.node_tree.nodes.get("Principled BSDF")
                    shader.inputs["Base Color"].default_value = (0, 0, 0, 1)
                    shader.inputs["Emission Color"].default_value = colour
                    shader.inputs["Emission Strength"].default_value = 1.0
                    item.data.materials.append(material)
            bpy.context.view_layer.update()
            pixels = _settled(raw_pixels, render)
            rect = qa.mesh_rect(obj)
            before = pixels(label + "-opening", rect)
            qa.open_card(obj)
            card = qa.card()
            source = card.source
            start = perf_counter()
            _set(source, width=0.42, segments=2, profile=0.5)
            elapsed = 1000 * (perf_counter() - start)
            if not card.fold.folded:
                card.fold.toggle()
            staged = pixels(label + "-staged", rect)
            uncovered = inside(colour_mask(before, 2) & colour_mask(staged, 1))
            points = np.argwhere(uncovered)
            picked = None
            if len(points):
                y, x = points[len(points) // 2]
                # The captured pixel's centre in window pixels, read back in the 3D view's own (raw) region space.
                window_xy = (rect[0] + (x + 0.5) * rect[2] / staged.shape[1],
                             rect[1] + (y + 0.5) * rect[3] / staged.shape[0])
                location = tuple(round(value) for value in qa_hit.from_window(qa_hit.RAW, region, *window_xy))
                with qa.override():
                    bpy.ops.view3d.select('EXEC_DEFAULT', location=location)
                    selected = bpy.context.view_layer.objects.active
                    picked = selected.name if selected is not None else None
            with qa.override():
                status = bpy.ops.angelo.bevel_edit_commit()
            card_host.close("applied" if 'FINISHED' in status else "cancelled")
            applied = pixels(label + "-applied", rect)
            compared = int(uncovered.sum())
            matches = int((np.max(abs(staged - applied), axis=2)[uncovered] < 0.035).sum())
            check(f"{label}_preview_matches_apply_and_pick", status == {'FINISHED'} and compared > 0 and
                  matches >= 0.93 * compared and picked == behind.name,
                  expected="same revealed viewport pixels before and after Apply, picked revealed object",
                  actual_pick=picked, expected_pick=behind.name, status=sorted(status), mask=compared, matched=matches,
                  preview_ms=elapsed)
        finally:
            card_host.close("cancelled")
            scene().render.engine, space.shading.type, space.overlay.show_overlays, space.show_gizmo = previous


class Notice(card_kit.BaseCard):
    kind, priority, modal = "fixture_notice", 80, False

    def layout(self, view, width, height, scale, ui):
        builder = card_kit.Builder(view, scale, 150 * scale, ui)
        builder.heading("Fixture notice", 14)
        return builder.place(20 * scale, height - 20 * scale, False, (width, height))


def queued_and_preempted(check, fresh):
    fresh()
    obj = qa.make("Queued edit", qa.crate_bm())
    companion = qa.make("Edit companion", qa.crate_bm(), (2.5, 0, 0))
    _active(obj)
    companion.select_set(True)
    with qa.override():
        bpy.ops.object.mode_set(mode='EDIT')
        opening = sorted(item.name for item in bpy.context.objects_in_mode)
        card_host.request(Notice())
        card_host.pump(lambda: True)
        bpy.ops.angelo.bevel_edit_tool()
        queued = card_host.queued('bevel_edit')[0]
        untouched_while_queued = obj.mode == 'EDIT' and queued.source is None
        card_host.close("done")
        card_host.pump(lambda: True)
        first_session = qa.card().source
        entered_only_when_shown = first_session.left_edit and obj.mode == 'OBJECT'
        card_host.request(Notice())
        requeued = card_host.queued('bevel_edit')[0]
        restored = sorted(item.name for item in bpy.context.objects_in_mode)
        waiting = first_session.closed and requeued.source is None and restored == opening
        card_host.pump(lambda: True)
        waiting &= obj.mode == 'EDIT' and qa.card() is None
        card_host.close("done")
        card_host.pump(lambda: True)
        reopened = qa.card().source
        host = card_host.Host(card_host._active)
        escaped = qa.card().key_event(SimpleNamespace(type='ESC', value='PRESS'), host)
        final = sorted(item.name for item in bpy.context.objects_in_mode)
    check("queued_preempted_and_recreated_edit_session", untouched_while_queued and entered_only_when_shown and
          waiting and reopened is not first_session and reopened.closed and escaped and final == opening,
          expected="both mesh bases untouched in the queue, restored on preemption and Escape, new Live on reopen",
          opening=opening, queued_untouched=untouched_while_queued, shown=entered_only_when_shown, waiting=waiting,
          restored=restored, final=final, escape_consumed=escaped)
    with qa.override():
        bpy.ops.object.mode_set(mode='OBJECT')


def second_window(check, fresh):
    fresh()
    primary = qa.make("Other window mesh", qa.crate_bm())
    _active(primary)
    original = qa.geometry_and_bindings(primary)
    before = {window.session_uid for window in bpy.context.window_manager.windows}
    with qa.override():
        created = bpy.ops.wm.window_new()
    second = window_ref(next(window for window in bpy.context.window_manager.windows if window.session_uid not in before))
    scene = scene_ref(bpy.data.scenes.new("Second bevel scene"))
    try:
        second().scene = scene()
        with bpy.context.temp_override(window=second()):
            target = qa.make("Second window mesh", qa.crate_bm(segments=4))
            bpy.context.view_layer.update()
            bpy.context.view_layer.objects.active = target
            target.select_set(True)
            area = max((a for a in second().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
            area.spaces.active.shading.type = 'SOLID'
            region = next(r for r in area.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(area=area, region=region):
                status = bpy.ops.angelo.bevel_edit_tool()
                source = qa.card().source
                source.set(segments=1)
                staged = source.changed
        correct = card_host._active.window == second().session_uid and source.object() == target
        with qa.override():
            denied = bpy.ops.angelo.bevel_edit_commit()
        with source.launch.override():
            applied = bpy.ops.angelo.bevel_edit_commit()
        check("commit_cannot_be_activated_from_another_window", 'FINISHED' in created and 'FINISHED' in status and
              staged and correct and denied == {'CANCELLED'} and applied == {'FINISHED'} and
              qa.geometry_and_bindings(primary) == original,
              expected="card and write in the second view; first view commit denied and mesh untouched",
              owner_correct=correct, staged=staged, wrong_window=sorted(denied), right_window=sorted(applied))
    finally:
        card_host.close("applied")
        if second() is not None:
            with bpy.context.temp_override(window=second()):
                bpy.ops.wm.window_close()
        if scene() is not None:
            bpy.data.scenes.remove(scene())


def local_view_and_read_only(check, fresh, directory):
    fresh()
    obj = qa.make("Local Edit Mode mesh", qa.crate_bm())
    outside = qa.make("Outside Local View", qa.crate_bm(), (3.0, 0, 0))
    _active(obj)
    with qa.override():
        bpy.ops.view3d.localview(frame_selected=False)
        outside.select_set(True)
        try:
            bpy.ops.object.mode_set(mode='EDIT')
            opened = sorted(item.name for item in bpy.context.objects_in_mode)
            bpy.ops.angelo.bevel_edit_tool()
            card = qa.card()
            card.source.set(segments=1)
            staged = card.source.changed
            consumed = card.key_event(SimpleNamespace(type='TAB', value='PRESS'), card_host.Host(card_host._active))
            ended = sorted(item.name for item in bpy.context.objects_in_mode)
            check("tab_restores_the_actual_local_view_participants", staged and consumed and opened == ended == [obj.name],
                  expected=[obj.name], opening=opened, participants=ended, staged=staged, consumed=consumed)
        finally:
            if obj.mode == 'EDIT':
                bpy.ops.object.mode_set(mode='OBJECT')
            bpy.ops.view3d.localview(frame_selected=False)

    fresh()
    obj = qa.make("Read-only preview target", qa.crate_bm())
    _active(obj)
    name = obj.data.name
    path = directory / "bevel-linked-mesh.blend"
    bpy.data.libraries.write(str(path), {obj.data})
    with bpy.data.libraries.load(str(path), link=True) as (_available, loaded):
        loaded.meshes = [name]
    obj.data = loaded.meshes[0]
    qa.open_card(obj)
    card = qa.card()
    reason = card.source.admission
    with qa.override():
        status = bpy.ops.angelo.bevel_edit_commit(remove=True)
    consumed = card.key_event(SimpleNamespace(type='TAB', value='PRESS'), card_host.Host(card_host._active))
    check("read_only_mesh_refusal_leaves_tab_for_blender", reason == bevel_edit_live.READ_ONLY and
          status == {'CANCELLED'} and obj.data.library is not None and not consumed and qa.card() is None,
          expected=bevel_edit_live.READ_ONLY, admission=reason, status=sorted(status), tab_consumed=consumed)


def invalidate_and_refuse(check, fresh):
    for change in ('mesh', 'layer'):
        fresh()
        obj = qa.make("Live dependency", qa.crate_bm())
        _active(obj)
        qa.open_card(obj)
        card = qa.card()
        with qa.override():
            card.source.set(segments=1)
            bpy.context.view_layer.update()
        yield f"settled own preview {change}"
        stayed = qa.card() is card and card.source.changed
        if change == 'mesh':
            point = min(obj.data.vertices, key=lambda v: tuple(v.co))
            point.co.x += 0.03125
            obj.data.update()
        else:
            scene = scene_ref(bpy.context.scene)
            original_name = qa.main_window().view_layer.name
            another = scene().view_layers.new("Bevel view-layer switch")
            qa.main_window().view_layer = another
        expected = qa.geometry_and_bindings(obj)
        with qa.override():
            bpy.context.view_layer.update()
            bpy.context.area.tag_redraw()
        yield f"invalidated preview {change}"
        check(f"watcher_retires_{change}_without_own_update_latch", stayed and card.source.closed and
              qa.card() is None and qa.geometry_and_bindings(obj) == expected,
              expected="own update keeps preview, foreign change retires it without a mesh write", after_own_update=stayed,
              after_foreign_update=qa.card() is None, closed=card.source.closed, error=card.source.error)
        if change == 'layer':
            qa.main_window().view_layer = scene().view_layers[original_name]
            scene().view_layers.remove(scene().view_layers["Bevel view-layer switch"])

    fresh()
    obj = qa.make("Remove refusal", qa.crate_bm())
    _active(obj)
    qa.open_card(obj)
    card = qa.card()
    before = qa.geometry_and_bindings(obj)
    with patch.object(bevel_edit_live.Live, "_run", return_value=False):
        card.act("remove", None, card_host.Host(card_host._active))
    check("cancelled_native_remove_leaves_card_and_mesh", qa.card() is card and qa.geometry_and_bindings(obj) == before,
          expected="card still available after a cancelled Remove", card_open=qa.card() is card,
          geometry_unchanged=qa.geometry_and_bindings(obj) == before)


def dense_preview_timings(check, fresh):
    for side in (4, 8):
        fresh()
        bm = bmesh.new()
        for y in range(side):
            for x in range(side):
                bmesh.ops.create_cube(bm, size=2.0, matrix=Matrix.Translation((2.5 * x, 2.5 * y, 0)))
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=0.12, offset_type='OFFSET', segments=4,
                        profile=0.5, affect='EDGES')
        obj = qa.make("Dense preview surface", bm)
        _active(obj)
        qa.view3d()[0].spaces.active.shading.type = 'SOLID'
        start = perf_counter()
        qa.open_card(obj)
        opening_ms = 1000 * (perf_counter() - start)
        source = qa.card().source
        durations = []
        for segments in (2, 3, 1):
            start = perf_counter()
            _set(source, segments=segments, profile=0.5)
            durations.append(1000 * (perf_counter() - start))
        check(f"dense_preview_timings_{side}", source.changed,
              expected="staged preview and timings for opening and three changes", opening_ms=opening_ms,
              setting_ms=durations, faces=len(obj.data.polygons), preview_faces=len(source.preview.polygons) if
              source.changed else None)
        card_host.close("cancelled")
