# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Launch viewport visibility, Edit Mode view loss and the native card's write transaction."""

import suite_isolation  # noqa: F401  First: the suite never sees provider logins.

from contextlib import contextmanager
from unittest.mock import patch

import bpy

import bevel_card_qa as qa
from angelo_agent import bevel_edit_live, bevel_edit_view, card_host
from angelo_agent.bevel_edit_revision import mesh_revision


def _change_visibility(kind, hidden, obj, other, collection):
    layer = bpy.context.view_layer
    if kind == "eye":
        obj.hide_set(hidden, view_layer=layer)
    elif kind == "collection":
        collection.hide_viewport = hidden
    elif kind == "excluded":
        collection.exclude = hidden
    else:
        if hidden:
            qa.activate(other)
        assert bpy.ops.view3d.localview('EXEC_DEFAULT', False, frame_selected=False) == {'FINISHED'}
    layer.update()


def _actions():
    plan = qa.plan()
    return {action for _rect, action, _value in plan.hits} if plan is not None else set()


def launch_visibility(check, fresh):
    for kind in ("eye", "collection", "excluded", "local_view"):
        fresh()
        obj = qa.make("Visibility target", qa.crate_bm())
        other = qa.make("Local View companion", qa.crate_bm(), (3.5, 0, 0))
        root = bpy.context.scene.collection
        collection = bpy.data.collections.new("Visibility group")
        root.children.link(collection)
        collection.objects.link(obj)
        root.objects.unlink(obj)
        layer = qa.main_window().view_layer
        layer.update()
        layer_collection = layer.layer_collection.children[collection.name]
        obj[bevel_edit_live.FACTS] = {"previous_commit": 7}
        before = mesh_revision(obj.data)
        qa.open_card(obj)
        card = qa.card()
        card.fold.folded = False
        source = card.source
        source.set(segments=1, profile=0.5)
        settings = source.preview_settings
        preview_geometry = qa.preview_geometry()
        denied_early = True
        with source.launch.override():
            _change_visibility(kind, True, obj, other, layer_collection)
            if kind in {"eye", "excluded"}:
                apply = bpy.ops.angelo.bevel_edit_commit()
                remove = bpy.ops.angelo.bevel_edit_commit(remove=True)
                denied_early = apply == remove == {'CANCELLED'}
        yield f"{kind} hidden from launch view"
        for _ in range(12):
            if source.admission == bevel_edit_view.HIDDEN_VIEW and not source.changed and "cancel" in _actions():
                break
            yield f"watch {kind} visibility"
        missing_actions = not (_actions() & {"apply", "remove", "soften"}) and "cancel" in _actions()
        with source.launch.override():
            source.soften()
            denied = bpy.ops.angelo.bevel_edit_commit(remove=True)
            hidden = not source.launch.visible(obj)
        check(f"hidden_{kind}_retires_preview_and_blocks_writes",
              settings is not None and denied_early and qa.card() is card and missing_actions and hidden and
              denied == {'CANCELLED'} and not source.softened and source.preview_scope is None and
              source.admission == bevel_edit_view.HIDDEN_VIEW and mesh_revision(obj.data) == before and
              obj[bevel_edit_live.FACTS].to_dict() == {"previous_commit": 7},
              denied_early=denied_early, status=sorted(denied), hidden=hidden, actions=sorted(_actions()),
              admission=source.admission, has_preview=source.changed)
        with source.launch.override():
            _change_visibility(kind, False, obj, other, layer_collection)
        for _ in range(12):
            if source.changed and not source.admission:
                break
            yield f"readmit the {kind} preview"
        check(f"visible_{kind}_restages_the_same_preview",
              qa.card() is card and source.launch.visible(obj) and not source.admission and source.changed and
              source.preview_settings == settings and qa.preview_geometry() == preview_geometry and
              mesh_revision(obj.data) == before, readmitted=source.changed, admission=source.admission)
        card_host.close("done")
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(collection)

    fresh()
    obj = qa.make("Hidden sharp target", qa.crate_bm(width=0))
    qa.activate(obj)
    opening = qa.geometry_and_bindings(obj)
    with qa.override():
        obj.hide_set(True)
        result = bpy.ops.angelo.bevel_edit_tool()
    if qa.card() is None:
        # Not showing a card on a hidden object is as safe as deferring: nothing was measured or written there.
        check("opening_on_hidden_object_defers_measurement_and_soften", qa.geometry_and_bindings(obj) == opening,
              result=sorted(result), opened=False)
        obj.hide_set(False)
        card_host.close("done")
        bpy.data.objects.remove(obj, do_unlink=True)
        return
    with qa.override():
        source = qa.card().source
        source.soften()
        hidden_admission = source.admission == bevel_edit_view.HIDDEN_VIEW and source.revision is None
        refused_soften = not source.softened and not source.changed
        obj.hide_set(False)
    for _ in range(12):
        if source.revision is not None:
            break
        yield "admit initially hidden sharp mesh"
    with qa.override():
        source.soften()
    check("opening_on_hidden_object_defers_measurement_and_soften",
          result == {'FINISHED'} and hidden_admission and refused_soften and source.changed and source.softened,
          hidden_admission=hidden_admission, refused_soften=refused_soften, softened_on_reveal=source.changed)


def visibility_at_write_boundary(check, fresh):
    fresh()
    obj = qa.make("Visibility changed at Apply", qa.crate_bm())
    qa.open_card(obj)
    source = qa.card().source
    source.set(segments=1, profile=0.5)
    before = mesh_revision(obj.data)
    backup_mesh = bevel_edit_live.mesh_backup

    @contextmanager
    def hide_after_preflight(mesh):
        with backup_mesh(mesh) as backup:
            obj.hide_set(True, view_layer=source.layer)
            yield backup

    with source.launch.override(), patch.object(bevel_edit_live, "mesh_backup", hide_after_preflight):
        result = bpy.ops.angelo.bevel_edit_commit()
    check("apply_rechecks_launch_visibility_after_commit_preflight",
          result == {'CANCELLED'} and not source.changed and source.admission == bevel_edit_view.HIDDEN_VIEW and
          obj.hide_get(view_layer=source.layer) and mesh_revision(obj.data) == before,
          status=sorted(result), admission=source.admission, has_preview=source.changed)


def _override(window, area):
    region = next((region for region in area.regions if region.type == 'WINDOW'), None)
    return bpy.context.temp_override(window=window, area=area, region=region)


def view_loss(check, fresh):
    for loss in ("closed_area", "changed_editor", "no_viewport", "changed_participants"):
        fresh()
        obj = qa.make("Opening bevel target", qa.crate_bm())
        companion = qa.make("Opening edit companion", qa.crate_bm(), (3.5, 0, 0))
        other = qa.make("Newly selected companion", qa.crate_bm(), (7, 0, 0))
        qa.activate(obj)
        companion.select_set(True)
        window = qa.main_window()
        area, _region = qa.view3d()
        before = {a.session_uid for a in window.screen.areas}
        changed_editors = []
        if loss == "closed_area":
            with _override(window, area):
                assert bpy.ops.screen.area_split(direction='VERTICAL', factor=0.45) == {'FINISHED'}
            area = next(a for a in window.screen.areas if a.session_uid not in before)
            yield "split launch viewport"
        elif loss == "changed_editor":
            alternate = next(a for a in window.screen.areas if a != area and a.type == 'CONSOLE')
            changed_editors.append((alternate, alternate.ui_type))
            alternate.type = 'VIEW_3D'
            yield "open alternate viewport"
        try:
            with _override(window, area):
                assert bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='EDIT') == {'FINISHED'}
                opening = sorted(item.name for item in bpy.context.objects_in_mode)
                before_geometry = qa.geometry_and_bindings(obj)
                bpy.ops.angelo.bevel_edit_tool()
                source = qa.card().source
                source.set(segments=1, profile=0.5)
            staged = source.changed and source.left_edit
            if loss == "changed_participants":
                companion.select_set(False)
                other.select_set(True)
            with patch.object(bevel_edit_live, "report") as report:
                if loss == "closed_area":
                    with _override(window, area):
                        assert bpy.ops.screen.area_close() == {'FINISHED'}
                else:
                    views = [a for a in window.screen.areas if a.type == 'VIEW_3D'] if loss == "no_viewport" else [area]
                    for view in views:
                        changed_editors.append((view, view.ui_type))
                        view.type = 'OUTLINER'
                yield f"launch lost by {loss}"
                for _ in range(12):
                    if source.closed:
                        break
                    yield f"restore opening participants after {loss}"
                yield "check for duplicate reports"
                reports = report.call_count
            actual = sorted(item.name for item in (obj, companion, other) if item.mode == 'EDIT')
            expected = [] if loss == "changed_participants" else opening
            message = bevel_edit_live.EDIT_SESSION_LOST if loss == "changed_participants" else ""
            check(f"launch_loss_{loss}_restores_only_opening_edit_participants",
                  opening == sorted([obj.name, companion.name]) and staged and source.closed and qa.card() is None and
                  actual == expected and reports == int(bool(message)) and source.error == message and
                  source.preview_scope is None and qa.geometry_and_bindings(obj) == before_geometry,
                  opening=opening, actual=actual, expected=expected, reports=reports, message=source.error,
                  staged=staged, closed=source.closed)
        finally:
            for changed, editor in reversed(changed_editors):
                changed.ui_type = editor


def rollback_after_write(check, fresh):
    for action in ('REBUILD', 'REMOVE', 'SOFTEN'):
        fresh()
        obj = qa.make("Transaction target", qa.crate_bm(width=0 if action == 'SOFTEN' else 0.12))
        companion = qa.make("Transaction companion", qa.crate_bm(), (3.5, 0, 0))
        qa.author_values(obj)
        qa.bind_vertices(obj)
        receipt = {"previous_commit": 7}
        obj[bevel_edit_live.FACTS] = receipt
        qa.activate(obj)
        companion.select_set(True)
        with qa.override():
            bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='EDIT')
            opening = sorted(item.name for item in bpy.context.objects_in_mode)
            bpy.ops.angelo.bevel_edit_tool()
            source = qa.card().source
            if action == 'SOFTEN':
                source.soften()
            else:
                source.set(segments=1, profile=0.5)
        staged = source.changed and source.left_edit
        before = qa.geometry_and_bindings(obj)
        companion_before = qa.geometry_and_bindings(companion)
        revision = mesh_revision(obj.data)
        faces = len(obj.data.polygons)
        entered = []

        def enter_edit_after_write(scene, depsgraph):
            facts = obj.get(bevel_edit_live.FACTS)
            if (not entered and scene == source.scene and depsgraph.view_layer == source.layer and
                    facts is not None and facts.get("action") == action and len(obj.data.polygons) != faces):
                entered.append(False)  # mode_set can evaluate the graph again.
                with source.launch.override():
                    bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='EDIT')
                    entered[0] = obj.data.is_editmode and companion.mode == 'EDIT'

        handlers = bpy.app.handlers.depsgraph_update_post
        handlers.append(enter_edit_after_write)
        try:
            with source.launch.override(), patch.object(bevel_edit_live, "report") as report:
                result = bpy.ops.angelo.bevel_edit_commit('EXEC_DEFAULT', True, remove=action == 'REMOVE')
                observed = sorted(item.name for item in bpy.context.objects_in_mode)
            reports = report.call_count
        finally:
            handlers.remove(enter_edit_after_write)
        with qa.override():
            if obj.mode == 'EDIT':
                bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='OBJECT')
        restored = mesh_revision(obj.data) == revision and qa.geometry_and_bindings(obj) == before
        check(f"{action.lower()}_rolls_back_after_handler_enters_edit_mode",
              staged and entered == [True] and result == {'CANCELLED'} and source.closed and qa.card() is None and
              reports == 1 and source.error == bevel_edit_live.COMMIT_REVERTED and opening == observed and
              restored and qa.geometry_and_bindings(companion) == companion_before and
              obj[bevel_edit_live.FACTS].to_dict() == receipt,
              staged=staged, handler_entered_edit=entered, status=sorted(result), participants=observed,
              opening=opening, restored=restored, reports=reports, message=source.error)
