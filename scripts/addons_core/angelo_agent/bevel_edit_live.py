# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Edit Bevels card's document binding and native operation lifecycle."""

from . import bevel_edit_logic as logic, mesh_buffers
from .bevel_edit_preview import detach_document_ids, scratch_object
from .bevel_edit_revision import BindingState, identity, mesh_backup, mesh_revision
from .bevel_edit_view import (HIDDEN_VIEW, STALE, EditSession, editable_mesh, leave_mesh_edit_mode, preview_refusal,
                             report, set_mode, view_space)
from .live_target import Gone, SceneAttribute, ViewLayerAttribute
from .ui_text import iface_, n_, rpt_

FACTS = "_angelo_bevel_edit"
MESH_CHANGED = n_("The mesh or its bindings changed outside Edit Bevels. Open the card again to edit it.")
ACTIVE_CHANGED = n_("Make the opening object active to finish Edit Bevels in Edit Mode.")
PARTICIPANTS_CHANGED = n_("The objects selected for Edit Mode changed. Open Edit Bevels again.")
DISPLACEMENT = n_("Edit Bevels does not change meshes with multiresolution displacement.")
READ_ONLY = n_("A linked mesh cannot be changed")
NATIVE_REFUSED = n_("The requested bevel settings could not be applied.")
EDIT_SESSION_LOST = n_("Edit Bevels could not restore the opening Edit Mode session.")
MODE_RESTORE_FAILED = n_("Edit Bevels could not return to Edit Mode. The original mesh was restored.")
COMMIT_REVERTED = n_("Edit Bevels could not finish. The original mesh was restored.")
ROLLBACK_UNVERIFIED = n_("Edit Bevels could not verify that the original mesh and bindings were restored.")


def _facts(obj):
    value = obj.get(FACTS)
    return value.to_dict() if value is not None else None


def _restore_facts(obj, before):
    if _facts(obj) != before:
        if before is None:
            del obj[FACTS]
        else:
            obj[FACTS] = before


class Live:
    scene = SceneAttribute()
    layer = ViewLayerAttribute()

    def __init__(self, obj, launch=None):
        self.name = obj.name if obj is not None else ""
        self.object_identity = identity(obj)
        self.mesh_identity = None
        self.launch = launch
        self.was_edit = obj is not None and obj.mode == 'EDIT'
        self.left_edit = False
        self.only_selected = False
        self.revision = None
        self.receipt_revision = None
        self.bindings = None
        self.select_mode = None
        self.edit_session = None
        self.measured = {}
        self.refused_settings = self.refused_unreproduced = 0
        self.refused_parents = 0
        self.width_scale, self.width_exact, self.segments, self.profile = 1.0, 0.0, 0, logic.OWN
        self.softened = False
        self.soften_width = 0.0
        self.preview = None
        self.preview_settings = None
        self.preview_scope = None
        self.preview_bounds = None
        self.hidden_settings = None
        self.admission = ""
        self.error = ""
        self.closed = False
        if not self.usable(obj):
            return
        self.mesh_identity = identity(obj.data)
        self._admit(obj)

    def _admit(self, obj):
        mesh = obj.data
        if not self._check_visible(obj):
            return
        if not editable_mesh(obj):
            self.admission = READ_ONLY
            return
        if mesh.shape_keys is not None or self.has_displacement():
            return
        if self.launch is not None:
            self.admission = preview_refusal(obj, self.launch)
            if self.admission:
                return
        try:
            self._measure(obj, mesh)
        except (Gone, RuntimeError, ReferenceError):
            self.admission = STALE if self._return_to_edit(obj, fallback=True) else EDIT_SESSION_LOST

    def _measure(self, obj, mesh):
        import bpy
        with self._window_override():
            self.scene, self.layer = bpy.context.scene, bpy.context.view_layer
            self.select_mode = tuple(self.scene.tool_settings.mesh_select_mode)
            if self.was_edit and not self.left_edit:
                if self.layer.objects.active != obj or obj.mode != 'EDIT':
                    self.admission = ACTIVE_CHANGED
                    return
                self.edit_session = EditSession(obj, self.layer)
                if not self.edit_session.matches_selection(obj, self.layer, view_space(bpy.context.area)):
                    self.admission = PARTICIPANTS_CHANGED
                    return
                self.only_selected = any((mesh.total_vert_sel, mesh.total_edge_sel, mesh.total_face_sel))
                self.left_edit = set_mode(obj, 'OBJECT')
                if not self.left_edit:
                    self.admission = ACTIVE_CHANGED
                    return
            if mesh.is_editmode or self.object() != obj or not self._check_visible(obj):
                return
            self.revision = mesh_revision(mesh)
            self.bindings = BindingState(mesh)
            self.receipt_revision = _facts(obj)
            with scratch_object(obj) as (work, _scope):
                self._run(action='MEASURE')
                self.measured = _facts(work) or {}

    @property
    def changed(self):
        return self.preview is not None

    @staticmethod
    def usable(obj):
        return obj is not None and obj.type == 'MESH' and obj.mode in {'OBJECT', 'EDIT'}

    def _bound_object(self):
        import bpy
        if self.mesh_identity is None:
            return None
        obj = bpy.data.objects.get(self.name)
        if identity(obj) != self.object_identity:
            obj = next((item for item in bpy.data.objects if identity(item) == self.object_identity), None)
            if obj is not None:
                self.name = obj.name
        return obj

    def object(self):
        obj = self._bound_object()
        return obj if obj is not None and identity(obj.data) == self.mesh_identity else None

    def _close_with_report(self, message):
        self.error = rpt_(message)
        self._close_card()
        report(self.launch, self.error, iface_(logic.TITLE))

    def _close_card(self):
        self.lost()
        if self.launch is not None:
            from . import card_host
            if getattr(card_host.active_card(), "source", None) is self:
                card_host.close("lost")

    def launch_lost(self):
        return self.launch is not None and self.launch.target_area(self.launch.window) is None

    def close_if_stale(self):
        if self.closed:
            return True
        if self.launch_lost():
            self.view_lost()
        elif self.mesh_identity is not None and self.object() is None:
            self._close_with_report(STALE)
        return self.closed

    def _check_visible(self, obj):
        if self.launch is None or self.launch.visible(obj):
            return True
        self.admission = HIDDEN_VIEW
        if self.changed:
            self.hidden_settings = self.preview_settings
            self._clear_preview()
        return False

    def revalidate(self):
        """Refresh a parked preview only after the original object and mesh pass all admission checks."""
        if self.admission == HIDDEN_VIEW:
            obj = self.object()
            if not self._check_visible(obj):
                return
            self.admission = ""
            if self.revision is None:
                self._admit(obj)
                return
        obj = self._write_target(evaluate=False)
        if obj is not None and self.hidden_settings is not None:
            settings, self.hidden_settings = self.hidden_settings, None
            self._stage(obj, settings)

    def _write_target(self, *, evaluate=True):
        import bpy
        if self.closed or self.close_if_stale() or self.revision is None:
            return None
        obj = self.object()
        if evaluate:
            with self._window_override():
                bpy.context.view_layer.update()
            if self.close_if_stale():
                return None
            obj = self.object()
        if obj.mode != 'OBJECT' or obj.data.is_editmode:
            if self.left_edit and self.edit_session is not None and self.edit_session.adopt(obj, self.layer,
                                                                                          self.select_mode):
                self.left_edit = False   # The person entered Edit Mode themselves (Tab elsewhere): end quietly.
                self._close_card()
            else:
                self._close_with_report(MESH_CHANGED)
            return None
        if not self._check_visible(obj) or self.admission == HIDDEN_VIEW:
            return None
        if obj.angelo_bevel_edit_has_displacement():
            self._return_to_edit(obj, restore_uv=False)
            self._close_with_report(DISPLACEMENT)
            return None
        with self._window_override():
            scene = bpy.context.scene
            layer = bpy.context.view_layer
            if (scene != self.scene or layer != self.layer or
                    (self.launch is None and layer.objects.get(obj.name) != obj)):
                self._close_with_report(STALE)
                return None
            select_mode = tuple(scene.tool_settings.mesh_select_mode)
        if self.was_edit and select_mode != self.select_mode:
            # The staged preview used the opening selection mode; Apply would read the new one. The person changed
            # it, so the card yields: back to Edit Mode with Blender's own selection state, without a report.
            self._return_to_edit(obj, restore_uv=False)
            self._close_card()
            return None
        if self.launch is not None and (reason := preview_refusal(obj, self.launch)):
            self._return_to_edit(obj, restore_uv=False)
            self._close_with_report(reason)
            return None
        if (not editable_mesh(obj) or obj.data.shape_keys is not None or
                not self.bindings.matches(obj.data, self.revision) or _facts(obj) != self.receipt_revision):
            self._return_to_edit(obj, restore_uv=False)
            self._close_with_report(MESH_CHANGED)
            return None
        return obj

    def shape_keys(self):
        obj = self.object()
        return obj is not None and obj.data.shape_keys is not None

    def has_displacement(self):
        obj = self.object()
        return obj is not None and obj.angelo_bevel_edit_has_displacement()

    def snapshot(self):
        import bpy
        obj = self.object()
        scene = self.launch.scene if self.launch is not None else bpy.context.scene
        units = scene.unit_settings if scene else None
        system = units.system if units else 'NONE'
        unit_scale = (units.scale_length or 1.0) if system != 'NONE' else 1.0
        m = self.measured
        width = m.get("measured_width", 0.0)
        return logic.Snapshot(
            name=obj.name if obj is not None else self.name, mesh=obj is not None,
            strips=m.get("strips", 0), refused_unreproduced=self.refused_unreproduced,
            refused=m.get("groups_refused", 0), refused_settings=self.refused_settings, measured_width=width,
            measured_width_min=m.get("measured_width_min", width), measured_width_max=m.get("measured_width_max", width),
            measured_segments_min=m.get("measured_segments_min", m.get("measured_segments", 0)),
            measured_segments_max=m.get("measured_segments_max", m.get("measured_segments", 0)),
            measured_profile_min=m.get("measured_profile_min", m.get("measured_profile", -1.0)),
            measured_profile_max=m.get("measured_profile_max", m.get("measured_profile", -1.0)),
            measured_segments=m.get("measured_segments", 0), measured_profile=m.get("measured_profile", -1.0),
            width=self.width_exact or width * self.width_scale, width_scale=self.width_scale,
            width_exact=self.width_exact, segments=self.segments, profile=self.profile, unit_scale=unit_scale,
            bare_unit=logic.bare_unit(system, units.length_unit if units else "", unit_scale),
            imperial=system == 'IMPERIAL', changed=self.changed, softened=self.softened,
            scaled=obj is not None and any(scale != 1.0 for scale in obj.matrix_world.to_scale()),
            faces=(m.get("faces_before", 0), len(self.preview.polygons) if self.changed else
                   len(obj.data.polygons) if obj is not None else 0))

    def set(self, width=None, width_scale=None, segments=None, profile=None):
        """Redo the preview from the same mesh, using the accumulated settings."""
        obj = self._write_target()
        if obj is None:
            return
        if width is not None:
            self.width_exact = width
        if width_scale is not None:
            self.width_scale, self.width_exact = width_scale, 0.0
        if segments is not None:
            self.segments = segments
        if profile is not None:
            self.profile = profile
        settings = self._settings()
        if settings != self.preview_settings:
            self._stage(obj, settings)

    def soften(self):
        """Preview a first bevel on sharp edges, then offer adjustments to that bevel."""
        obj = self._write_target()
        if obj is None:
            return
        self.softened = True
        self._stage(obj, self._settings(), first_soften=True)

    def _stage(self, obj, settings, *, first_soften=False):
        with self._window_override(), scratch_object(obj) as (work, scope):
            changed = self._run(**settings)
            facts = _facts(work) or {}
            self.refused_settings, self.refused_unreproduced, self.refused_parents = (facts.get(key, 0) for key in (
                "refused_rebuild_settings", "refused_not_reproduced", "refused_vertex_parent"))
            if not changed:
                self._clear_preview()
                return
            if first_soften:
                self.soften_width = facts["measured_width"]
                self._run(action='MEASURE')
                measured = _facts(work) or {}
                self.measured = measured if measured.get("strips") else facts
            self._show(obj, work.data, settings, scope)

    def _settings(self):
        if self.softened:
            return dict(action='SOFTEN', width=self.width_exact or self.soften_width * self.width_scale,
                        segments=self.segments, profile=self.profile)
        return dict(action='REBUILD', width=self.width_exact, width_scale=self.width_scale,
                    segments=self.segments, profile=self.profile)

    def commit(self, remove=False):
        """Apply one native operation to the original mesh inside the Undo-enabled card operator."""
        import bpy
        try:
            obj = self._write_target()
            if obj is None or (not remove and not self.changed) or (
                    remove and (self.softened or not self.measured.get("strips"))):
                return False
            if self.left_edit:
                with self._window_override():
                    viewport = view_space(bpy.context.area)
                    if self.layer.objects.active != obj:
                        self._close_with_report(ACTIVE_CHANGED)
                        return False
                    if not self.edit_session.matches_selection(obj, self.layer, viewport):
                        self._close_with_report(PARTICIPANTS_CHANGED)
                        return False
            return self._commit(obj, dict(action='REMOVE') if remove else self.preview_settings)
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            if not self.close_if_stale():
                restored = self._return_to_edit(self.object(), fallback=True, restore_uv=False)
                self._close_with_report(NATIVE_REFUSED if restored else EDIT_SESSION_LOST)
            return False

    def _commit(self, obj, settings):
        mesh = obj.data
        revision, bindings, receipt = self.revision, self.bindings, self.receipt_revision
        with mesh_backup(mesh) as backup:
            needs_rollback = False
            try:
                with self._override(obj):
                    # The live graph was refreshed before validating. No document writes or tags
                    # intervene before the native operator's own pre-call refresh.
                    if not self._check_visible(obj):
                        return False
                    needs_rollback = True
                    changed = self._run(**settings)
                if (not self.closed and self.object() == obj and not self.launch_lost() and
                        obj.mode == 'OBJECT' and not mesh.is_editmode and
                        (self.launch is None or self.launch.visible(obj))):
                    if not changed and bindings.matches(mesh, revision):
                        _restore_facts(obj, receipt)
                        needs_rollback = False
                        return False
                    if changed:
                        self._clear_preview()
                        bindings.tag_users()
                        obj.update_tag(refresh={'OBJECT'})
                        if self._return_to_edit(obj):
                            self.lost()
                            needs_rollback = False
                            return True
            finally:
                if needs_rollback:
                    self._rollback(backup, revision, bindings, receipt)
        return False

    def _rollback(self, backup, revision, bindings, receipt):
        import bpy
        restored = False
        try:
            self._clear_preview()
            # Roll back the Mesh ID validated for this write, even if the object now uses another mesh.
            mesh = next((mesh for mesh in bpy.data.meshes if identity(mesh) == self.mesh_identity), None)
            if mesh is not None and leave_mesh_edit_mode(mesh, self.scene, self.layer):
                backup.to_mesh(mesh)
                bindings.restore(mesh)
                mesh.update()
                restored = bindings.matches(mesh, revision)
            if (obj := self._bound_object()) is not None:
                _restore_facts(obj, receipt)
                restored &= _facts(obj) == receipt
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            restored = False
        if not restored:
            self._close_with_report(ROLLBACK_UNVERIFIED)
        elif not self._return_to_edit(self.object(), fallback=True):
            self._close_with_report(MODE_RESTORE_FAILED)
        else:
            self._close_with_report(COMMIT_REVERTED)

    def cancel(self):
        if self.closed or self.close_if_stale():
            return False
        obj = self.object()
        if obj is not None and obj.mode != 'OBJECT':
            self.lost()    # A mode entered outside the card already owns the selection and the live mesh.
            return False
        if self.changed:
            self._write_target(evaluate=False)
        return self._cancel_edit() if not self.closed else False

    def view_lost(self):
        if not self.closed:
            self._cancel_edit(fallback=True)

    def _cancel_edit(self, *, fallback=False):
        was_left = self.left_edit
        self._clear_preview()
        restored = self._return_to_edit(self.object(), fallback=fallback)
        if not restored:
            self._close_with_report(EDIT_SESSION_LOST)
        else:
            self._close_card()
        return restored and was_left

    def lost(self):
        """Drop the borrowed preview and forget the session without entering a mode."""
        self.closed = True
        self._clear_preview()
        self.hidden_settings = None
        self.bindings = self.revision = None

    def _show(self, obj, mesh, settings, scope):
        detach_document_ids(mesh)
        if self.launch is not None and not obj.angelo_preview_mesh_set(mesh, use_hide=self.was_edit):
            self._return_to_edit(obj)
            self._close_with_report(STALE)
            return
        previous = self.preview_scope
        self.preview, self.preview_settings = mesh, settings
        if self.launch is not None:
            import numpy as np
            from itertools import product

            points = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh_buffers.read_positions(mesh, points)
            points = points.reshape(-1, 3)
            self.preview_bounds = tuple(product(*zip(points.min(axis=0), points.max(axis=0))))
        self.preview_scope = scope.pop_all()
        if previous is not None:
            previous.close()

    def _clear_preview(self):
        if self.preview_scope is None:
            return
        obj = self._bound_object()
        try:
            if obj is not None and self.launch is not None:
                obj.angelo_preview_mesh_set(None)
        finally:
            scope, self.preview_scope = self.preview_scope, None
            self.preview = self.preview_settings = None
            self.preview_bounds = None
            scope.close()

    def _window_override(self, **kwargs):
        import bpy
        if self.launch is not None:
            return self.launch.override(**kwargs)
        return bpy.context.temp_override(**kwargs)

    def _override(self, obj):
        return self._window_override(active_object=obj, object=obj, selected_objects=[obj],
                                     selected_editable_objects=[obj])

    def _run(self, **properties):
        import bpy
        self.error = ""
        try:
            status = bpy.ops.mesh.bevel_edit('EXEC_DEFAULT', False, only_selected=self.only_selected,
                                             skip_hidden=self.was_edit, **properties)
            if 'FINISHED' not in status and properties.get("action") != 'MEASURE':
                self.error = rpt_(NATIVE_REFUSED)
            return 'FINISHED' in status
        except RuntimeError as error:
            self.error = str(error)
            return False

    def _return_to_edit(self, obj, *, restore_uv=True, fallback=False):
        if not self.left_edit:
            return True
        if obj is not None and obj == self.object() and self.edit_session.restore(
                obj, self.scene, self.layer, self.launch, self.select_mode if restore_uv else None, fallback=fallback):
            self.left_edit = False
            return True
        return False
