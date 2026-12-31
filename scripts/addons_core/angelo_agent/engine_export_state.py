# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keep the bound scene's interaction state through export and import operators."""

import re
import uuid
from collections import defaultdict
from contextlib import ExitStack, contextmanager, nullcontext
from itertools import chain

from . import live_target
from .rna_fields import property_declarations


_GLTF_SKIPPED_TRACK = re.compile(
    r"NLA track '(.*)' has (\d+) strips, but only single-strip tracks are supported in 'actions' mode\.", re.DOTALL
)


class UnsupportedMode(RuntimeError):
    """The requested operator cannot run in the current mode."""


def _mode_set(bpy, mode):
    if not bpy.ops.object.mode_set.poll() or "FINISHED" not in bpy.ops.object.mode_set(mode=mode):
        raise UnsupportedMode(mode)


def _restore_view(bpy, layer, active, mode, selected, editing):
    current = layer.objects.active
    if current is not None and current.mode != "OBJECT" and (current != active or current.mode != mode):
        _mode_set(bpy, "OBJECT")
    if layer.objects.active != active:
        layer.objects.active = active
    enter = active is not None and active.mode != mode
    if enter and editing:
        _select(layer, editing)
    try:
        if enter:
            _mode_set(bpy, mode)
    finally:
        _select(layer, selected)


def _select(layer, wanted):
    for obj in layer.objects:
        select = obj in wanted
        if obj.select_get(view_layer=layer) != select:
            obj.select_set(select, view_layer=layer)


def preserve_window(window):
    """Keep the window binding across exporters that gather more than one scene."""
    if window is None:
        return nullcontext()
    return _preserve_window(live_target.window_ref(window), *_window_contents(window))


def _window_contents(window):
    return live_target.scene_ref(window.scene), live_target.view_layer_ref(window.view_layer)


@contextmanager
def _preserve_window(window_at, scene_at, layer_at):
    try:
        yield
    finally:
        _restore_window(window_at(), scene_at(), layer_at())


def is_camera_flatten_modifier(mod) -> bool:
    """True when ``mod`` is an Angelo Camera-Axis Perspective Flatten GN modifier (view-dependent, never bake on export)."""
    if mod is None or getattr(mod, "type", None) != "NODES":
        return False
    if getattr(mod, "name", "") == "Angelo_CameraFlatten_GN":
        return True
    ng = getattr(mod, "node_group", None)
    if ng is not None and hasattr(ng, "get"):
        raw = ng.get("_angelo_gn_manifest")
        if isinstance(raw, str) and '"camera_flatten"' in raw:
            return True
    return False


def is_through_bangs_helper(obj) -> bool:
    """Return True if ``obj`` is a Blender-only Through-Bangs overlay or hair-raycast proxy."""
    if obj is None:
        return False
    return ("angelo_through_bangs_overlay_v1" in obj) or (str(obj.get("angelo_through_bangs_role", "")) in ("overlay", "hair_proxy"))


@contextmanager
def suppress_camera_flatten(scene=None):
    """Temporarily mute ``Angelo_CameraFlatten_GN`` and hide Blender-only Through-Bangs overlays during mesh/engine exports."""
    try:
        import bpy
    except ImportError:
        yield
        return
    objs = getattr(scene, "objects", None) if scene is not None else getattr(bpy.data, "objects", ())
    saved = []
    saved_helpers = []
    touched = set()
    vl = getattr(bpy.context, "view_layer", None)
    for obj in objs or ():
        if getattr(obj, "type", None) != "MESH":
            continue
        if is_through_bangs_helper(obj):
            was_vp = bool(getattr(obj, "hide_viewport", False))
            was_ren = bool(getattr(obj, "hide_render", False))
            was_sel = False
            if vl is not None:
                try:
                    was_sel = bool(obj.select_get(view_layer=vl))
                    if was_sel:
                        obj.select_set(False, view_layer=vl)
                except Exception:
                    was_sel = False
            saved_helpers.append((obj, was_vp, was_ren, was_sel))
            obj.hide_viewport = True
            obj.hide_render = True
            touched.add(obj)
        for mod in getattr(obj, "modifiers", ()) or ():
            is_tb_mod = (getattr(mod, "type", None) == "NODES" and getattr(mod, "name", "") == "Angelo_ThroughBangs_GN")
            if (is_camera_flatten_modifier(mod) or is_tb_mod) and (getattr(mod, "show_viewport", False) or getattr(mod, "show_render", False)):
                saved.append((obj, mod, bool(mod.show_viewport), bool(mod.show_render)))
                mod.show_viewport = False
                mod.show_render = False
                touched.add(obj)
    for obj in touched:
        obj.update_tag()
    if touched and vl is not None:
        vl.update()
    try:
        yield
    finally:
        for obj, mod, was_vp, was_ren in saved:
            try:
                mod.show_viewport = was_vp
                mod.show_render = was_ren
                obj.update_tag()
            except ReferenceError:
                pass
        for obj, was_vp, was_ren, was_sel in saved_helpers:
            try:
                obj.hide_viewport = was_vp
                obj.hide_render = was_ren
                if was_sel and vl is not None:
                    obj.select_set(True, view_layer=vl)
                obj.update_tag()
            except Exception:
                pass
        if touched and vl is not None:
            try:
                vl.update()
            except Exception:
                pass


def _restore_window(window, scene, layer):
    if window is not None and scene is not None:
        if window.scene != scene:
            window.scene = scene
        if layer is not None and window.view_layer != layer:
            window.view_layer = layer


def _restore_value(owner, name, saved):
    current = getattr(owner, name)
    if isinstance(saved, tuple):
        current = tuple(current)
    if current != saved:
        setattr(owner, name, saved)


def _restore_transform(owner, mode, channels):
    _restore_value(owner, "rotation_mode", mode)
    for name, value in channels:
        _restore_value(owner, name, value)


def _keep_transform(restore, owner):
    # Restore the channels that compose matrix_basis. A matrix setter would decompose them, losing such details
    # as Euler winding and the signs of individual scale axes.
    channels = ("location", "scale", "rotation_euler", "rotation_quaternion", "rotation_axis_angle")
    restore.callback(_restore_transform, owner, owner.rotation_mode,
                     [(name, tuple(getattr(owner, name))) for name in channels])


def _set_binding(data, action, slot):
    _restore_value(data, "action", action)
    if action is not None:
        _restore_value(data, "action_slot", slot)


@contextmanager
def _preserve_gltf_binding(data):
    """Keep the active binding and the action parked by NLA tweak mode."""
    action, slot = data.action, data.action_slot
    tweak = data.use_tweak_mode
    stored_action = data.action_tweak_storage
    stored_handle = data.action_slot_handle_tweak_storage
    tweaked_strips = []
    with ExitStack() as restore:
        restore.callback(_restore_value, data, "last_slot_identifier", data.last_slot_identifier)
        restore.callback(_restore_value, data, "use_nla", data.use_nla)
        for track in data.nla_tracks:
            if track.is_solo:
                restore.callback(_restore_value, track, "is_solo", True)
            if tweak:
                for strip in track.strips:
                    if strip.action != action:
                        continue
                    tweaked_strips.append((strip, strip.action_slot, strip.last_slot_identifier))
                    if strip.use_sync_length:
                        # Leaving tweak mode can recalculate a strip's bounds even if its action was never edited.
                        restore.callback(_restore_value, strip, "use_sync_length", True)
                        strip.use_sync_length = False
        try:
            yield
        finally:
            if data.use_tweak_mode and (not tweak or data.action != action
                                        or data.action_tweak_storage != stored_action
                                        or data.action_slot_handle_tweak_storage != stored_handle):
                data.use_tweak_mode = False
            for strip, strip_slot, identifier in tweaked_strips:
                _restore_value(strip, "action_slot", strip_slot)
                _restore_value(strip, "last_slot_identifier", identifier)
            if tweak:
                if not data.use_tweak_mode:
                    # Entering tweak mode parks the current action. Put back the pre-tweak binding first.
                    stored_slot = None
                    if stored_action is not None:
                        stored_slot = next((slot for slot in stored_action.slots if slot.handle == stored_handle), None)
                    _set_binding(data, stored_action, stored_slot)
                    data.use_tweak_mode = True
                if not data.use_tweak_mode or data.action != action:
                    raise RuntimeError("Could not restore the NLA tweak action after glTF export")
                _restore_value(data, "action_slot", slot)
            else:
                _set_binding(data, action, slot)


class _GltfSnapshot:
    def __init__(self, values, bindings):
        self.values, self.bindings = values, bindings
        self.saved_properties = set()
        self.paths = defaultdict(set)
        self.bound_owners = set()
        self.slots = set()

    def keep_current(self):
        """Snapshot existing animation inputs before save() sets the initial frame."""
        import bpy
        from io_scene_fbx.export_fbx_bin import _animation_paths, _nla_strips

        # The tree follows children from all of Main and uses the evaluated depsgraph. It is built after
        # frame evaluation, so include existing bindings and drivers on objects and keys across scenes.
        for owner in chain(bpy.data.objects, bpy.data.shape_keys):
            data = owner.animation_data
            if data is None:
                continue
            if owner.id_type == "OBJECT":
                _keep_transform(self.values, owner)  # The writer can reassign matrix_world after gathering.
                if owner.type == "ARMATURE":
                    for bone in owner.pose.bones:
                        _keep_transform(self.values, bone)
            else:
                for block in owner.key_blocks:
                    self.values.callback(_restore_value, block, "value", block.value)
            strips = (strip for track in data.nla_tracks for strip in _nla_strips(track.strips))
            self._keep_paths(owner, _animation_paths(data, strips, None))

    def keep_actions(self, obj, actions):
        """The writer gathers these bindings for its ranges before it starts switching or sampling them."""
        from io_scene_fbx.export_fbx_bin import action_slot_curves

        if obj is None or not actions:
            return
        owners = {"OBJECT": obj, "KEY": getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None}
        for entry in actions.values():
            for binding in entry.slots:
                owner = owners.get(binding.target_id_type)
                if owner is None:
                    continue
                action_slot = owner, entry.action, binding.slot.handle
                if action_slot not in self.slots:
                    self.slots.add(action_slot)
                    self._keep_paths(owner, (curve.data_path for curve in action_slot_curves(entry.action, binding.slot)))
        for owner in owners.values():
            if owner is not None and owner not in self.bound_owners and owner.animation_data is not None:
                self.bindings.enter_context(_preserve_gltf_binding(owner.animation_data))
                self.bound_owners.add(owner)

    def _keep_paths(self, owner, paths):
        from idprop.types import IDPropertyArray
        from io_scene_fbx.export_fbx_bin import _copy_property, _resolved_property, _restore_property

        seen = self.paths[owner]
        for path in paths:
            if path in seen:
                continue
            seen.add(path)
            prop = _resolved_property(owner, path)
            if prop is None or prop in self.saved_properties:
                continue
            parent, name, custom = prop
            # Only snapshot the kinds of values Blender's animation evaluator can write.
            if custom:
                if not isinstance(parent[name], (bool, int, float, IDPropertyArray)):
                    continue
            else:
                rna = property_declarations(parent.bl_rna).get(name)
                if rna is None or not rna.is_animatable or rna.type not in {"BOOLEAN", "INT", "FLOAT", "ENUM"}:
                    continue
            self.saved_properties.add(prop)
            self.values.callback(_restore_property, *prop, _copy_property(*prop))


@contextmanager
def _observe_gltf_writer(snapshot):
    from io_scene_gltf2.blender.exp.animation import action
    from .engine_reimport_channels import skipped_gltf_track

    export_id = "angelo.engine_export." + uuid.uuid4().hex
    findings, reported, observed = [], set(), set()
    node_tree_materials = None
    get_actions = action.__get_obj_blender_actions
    extract_tracks = action.__track_extract

    def get_and_keep_actions(obj_uuid, export_settings):
        actions = get_actions(obj_uuid, export_settings)
        if export_settings.get("gltf_export_id") == export_id and obj_uuid not in observed:
            observed.add(obj_uuid)
            snapshot.keep_actions(export_settings["vtree"].nodes[obj_uuid].blender_object, actions)
        return actions

    def extract_and_report_tracks(tracks, actions, blender_obj, export_settings):
        nonlocal node_tree_materials
        if export_settings.get("gltf_export_id") != export_id:
            return extract_tracks(tracks, actions, blender_obj, export_settings)
        log = export_settings["log"]
        first = len(log.messages())
        result = extract_tracks(tracks, actions, blender_obj, export_settings)
        # The writer logs its decision with the track name and total strip count. Count repeated
        # warnings within one call so same-named tracks survive deduplication across instances.
        occurrences = defaultdict(int)
        for level, message in log.messages()[first:]:
            if level != "WARNING" or (match := _GLTF_SKIPPED_TRACK.fullmatch(message)) is None:
                continue
            occurrences[message] += 1
            key = blender_obj, message, occurrences[message]
            if key in reported:
                continue
            reported.add(key)
            subject = blender_obj.name
            if blender_obj.id_type == "NODETREE":
                if node_tree_materials is None:
                    materials = (entry["blender"] for entry in export_settings.get("material_identifiers", {}).values())
                    node_tree_materials = {mat.node_tree: mat.name for mat in materials if mat.node_tree is not None}
                if material := node_tree_materials.get(blender_obj):
                    subject = material + " / " + subject
            findings.append(skipped_gltf_track(subject, match[1], int(match[2])))
        return result

    # The operator runs synchronously on the main thread. Match its caller ID even during nested exports.
    try:
        action.__get_obj_blender_actions = get_and_keep_actions
        action.__track_extract = extract_and_report_tracks
        yield export_id, findings
    finally:
        action.__get_obj_blender_actions = get_actions
        action.__track_extract = extract_tracks


def preserve_gltf_export(window, *, animated):
    """Restore bindings before the frame, and live values after frame evaluation, on either exit."""
    return _preserve_gltf_export(live_target.window_ref(window) if window is not None else None, animated)


@contextmanager
def _preserve_gltf_export(window_at, animated):
    import bpy
    from .web_export import _addon

    override = {} if window_at is None else {"window": live_target.require(window_at, "The export window closed")}
    # The live-value callbacks also need the bound window, after preserve() puts its frame and mode back.
    with bpy.context.temp_override(**override), ExitStack() as values, preserve(), ExitStack() as bindings:
        del override
        _addon()
        if not animated:
            yield "", []
            return
        snapshot = _GltfSnapshot(values, bindings)
        snapshot.keep_current()
        with _observe_gltf_writer(snapshot) as observed:
            yield observed


def preserve(window=None, *, object_mode=False, modes=None, animation=False):
    """Yield the operator context, restoring even when changing modes or an operator raises."""
    return _preserve(live_target.window_ref(window) if window is not None else None,
                     object_mode, modes, animation)


@contextmanager
def _preserve(override_window, object_mode, modes, animation):
    import bpy
    override = {} if override_window is None else {"window": live_target.require(override_window,
                                                                                "The export window closed")}
    with bpy.context.temp_override(**override):
        del override
        context = bpy.context
        scene, layer = context.scene, context.view_layer
        active = layer.objects.active
        mode = active.mode if active is not None else "OBJECT"
        if modes is not None and mode not in modes:
            raise UnsupportedMode(context.mode)
        frame = scene.frame_current, scene.frame_subframe
        selected = {obj for obj in layer.objects if obj.select_get(view_layer=layer)}
        editing = set(context.objects_in_mode or ()) if mode in {"EDIT", "POSE"} else set()
        window = context.window
        window_at = override_window if override_window is not None else live_target.window_ref(window)
        window_contents = _window_contents(window) if window is not None else None
        scene_at, layer_at = live_target.scene_ref(scene), live_target.view_layer_ref(layer)
        with ExitStack() as values:
            if animation:
                from io_scene_fbx.export_fbx_bin import TakeEvaluation
                values.enter_context(TakeEvaluation(scene).preserve_values({}, reevaluate=False))
            del window, scene, layer
            try:
                if object_mode and mode != "OBJECT":
                    _mode_set(bpy, "OBJECT")
                yield context
            finally:
                window = window_at()
                if window is not None and window_contents is not None:
                    window_scene_at, window_layer_at = window_contents
                    _restore_window(window, window_scene_at(), window_layer_at())
                if window is not None or window_contents is None:
                    scene, layer = scene_at(), layer_at()
                    try:
                        if scene is not None and (scene.frame_current, scene.frame_subframe) != frame:
                            scene.frame_set(frame[0], subframe=frame[1])
                    finally:
                        if layer is not None:
                            _restore_view(bpy, layer, active, mode, selected, editing)
