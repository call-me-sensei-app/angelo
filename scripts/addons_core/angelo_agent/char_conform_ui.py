# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Conform UI bridge, corner card launcher, restore logic, and + menu / F3 registration."""

import contextlib, json

import bpy, numpy as np
from mathutils import Vector

from . import (
    action_char_conform_ops as action_conform, action_edit_context, card_identity,
    card_keep_clear as keep, card_scene, char_conform_card as card_mod,
    char_conform_mesh3d as mesh3d, char_conform_ops as conform_ops,
    char_conform_overlay as overlay, char_conform_pin_modal as pin_modal,
    char_conform_transfer as xfer, live_windows, policy_deny_read, rig_edit,
)
from .char_conform_spec import BACKUP_SHAPE_KEY, CONFORM_PROP, CONFORM_SHAPE_KEY, STIFFNESS_PRESETS
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .cloth_refit_pipeline import _mesh_world_arrays
from .cloth_refit_weights import find_body_armature
from .display_text import operator_reason, error_message
from .ui_text import iface_, n_, plural_, rpt_
from . import mesh_buffers

TITLE = n_("Character Conform")
WHY = n_("Wrap any clean head or body mesh, rig and shape keys to a 3D target or 2D turnaround silhouette")
GLYPH = "char_conform"
FAILED = n_("Character Conform action could not run")
PIN_STARTED = n_("Click source then target to pin landmarks (M: Mirror, H: Solo, X: X-Ray, Backspace: Undo, Enter: Save, Esc: Cancel)")
CONFORM_DONE = n_("Conformed '{name}': IoU {iou}, p95 {p95} mm, {keys_text}")
CONFORM_KEY_DONE = n_("Wrote conform shape key on '{name}': IoU {iou}, p95 {p95} mm")
RESTORE_DONE = n_("Restored pre-conform geometry on '{name}'")
SWAPPED_DONE = n_("Swapped base to '{base}' and target to '{target}'")
HEATMAP_ON, HEATMAP_OFF = n_("Error heatmap overlay enabled"), n_("Error heatmap overlay hidden")
HEATMAP_UNAVAILABLE = n_("Run Conform first to generate an error heatmap")
NEED_TARGET = n_("Select a second target mesh first")
HANDOFF_BAKE_DONE = n_("Opened Bake Maps (High to Low: '{target}' onto '{base}')")
HANDOFF_FACE_DONE = n_("Opened Face Expressions for '{name}'")
HANDOFF_RIG_TRANSFER_DONE = n_("Opened Transfer Rig & Skinning")

_REF_VIEW_ORDER = ("FRONT", "BACK", "LEFT", "RIGHT", "TOP")
_LAST_RECEIPT = {}

_MODE_ITEMS = (
    ("MESH_3D", n_("3D Mesh"), n_("Conform to a 3D target mesh")),
    ("SILHOUETTE_2D", n_("2D Silhouette"), n_("Conform to 2D orthographic turnaround silhouettes")),
    ("HYBRID", n_("Hybrid"), n_("Conform to a 3D target mesh refined against 2D turnaround silhouettes")),
)
_REGION_ITEMS = (
    ("AUTO", n_("Auto"), n_("Automatically classify head, body, or full body")),
    ("FULL_BODY", n_("Full Body"), n_("Full humanoid body with head")),
    ("HEAD", n_("Head"), n_("Head or bust mesh")),
    ("BODY", n_("Body"), n_("Body mesh without head")),
)
_PROJECTION_ITEMS = (
    ("SOFT", n_("Soft"), n_("Gentle elastic wrap preserving base surface flow")),
    ("BALANCED", n_("Balanced"), n_("Balanced smoothness and surface fit")),
    ("TIGHT_SCULPT", n_("Tight Sculpt"), n_("Close surface detail projection onto target")),
)
_FREEZE_ITEMS = (
    ("NONE", n_("None"), n_("Conform the entire mesh without locked regions")),
    ("HANDS", n_("Hands"), n_("Keep hand shapes intact while conforming body")),
    ("FACE", n_("Face"), n_("Keep face likeness intact while conforming head/body")),
    ("HANDS_FEET", n_("Hands & Feet"), n_("Keep hands and feet shapes intact")),
    ("LOCK_GROUP", n_("Lock Group"), n_("Freeze vertices painted in the angelo_conform_lock vertex group")),
)
_STIFFNESS_ITEMS = (
    ("SOFT", n_("Soft"), n_("Lower regularization for closer detail fit")),
    ("BALANCED", n_("Balanced"), n_("Balanced smoothness and surface fit")),
    ("FIRM", n_("Firm"), n_("Stronger shape regularization")),
)
_FREEZE_MAP = {
    "NONE": ((), None), "HANDS": (("HANDS",), None), "FACE": (("FACE",), None),
    "HANDS_FEET": (("HANDS", "FEET"), None), "LOCK_GROUP": ((), conform_ops.DEFAULT_LOCK_VG),
}


def last_conform_receipt():
    return dict(_LAST_RECEIPT)


def _detect_ref_views(scene):
    return () if scene is None else tuple(vid for vid in _REF_VIEW_ORDER if conform_ops.find_ref_empty(scene, vid) is not None)


def _detect_conform_targets(scene, view_layer):
    if view_layer is None:
        return None, None, None, ()
    sel = [o for o in view_layer.objects if o.type == "MESH" and o.library is None and o.select_get(view_layer=view_layer)]
    active = getattr(view_layer.objects, "active", None)
    if active is not None and active.type == "MESH" and active.library is None:
        if active in sel: sel.remove(active)
        sel.insert(0, active)
    if not sel:
        return None, None, None, ()
    source, target = sel[0], (sel[1] if len(sel) > 1 else None)
    arm = find_body_armature(source)
    extra = tuple(o for o in sel[2:] if o != source and o != target and not conform_ops._ATTACH_NAME_RE.search(o.name))
    if not extra and scene is not None and arm is not None:
        extra = tuple(
            o for o in scene.objects
            if o.type == "MESH" and o.library is None and o != source and o != target
            and find_body_armature(o) == arm and o.parent != source and not conform_ops._ATTACH_NAME_RE.search(o.name)
        )
    return source, target, arm, extra


class Live:
    """Reads live scene state and dispatches Undoable Character Conform operators."""

    def __init__(self, source_obj, target_obj, scope=None):
        self._source, self._target = card_identity.Ref(source_obj), card_identity.Ref(target_obj)
        self.card, self.scope = None, scope

    def _scene_and_layer(self, host=None):
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def _resolve(self, scene, layer):
        ls, lt, _la, garments = _detect_conform_targets(scene, layer)
        src, tgt = self._source.get(), self._target.get()
        ok_s = src is not None and src.type == "MESH" and (layer is None or layer.objects.get(src.name) == src)
        ok_t = tgt is not None and tgt.type == "MESH" and (layer is None or layer.objects.get(tgt.name) == tgt)
        if ls is not None: self._source, src = card_identity.Ref(ls), ls
        elif not ok_s: src = None
        if lt is not None: self._target, tgt = card_identity.Ref(lt), lt
        elif not ok_t or tgt == src: tgt = None
        return src, tgt, (find_body_armature(src) if src is not None else None), garments

    def snapshot(self):
        _w, scene, layer = self._scene_and_layer()
        src, tgt, arm, garments = self._resolve(scene, layer)
        tracked, src_data = [o for o in (src, tgt) if o is not None], getattr(src, "data", None)
        meta, pins = conform_ops.parse_json_prop(src_data, CONFORM_PROP, {}), pin_modal.load_pins(src_data)
        sk = getattr(src_data, "shape_keys", None)
        key_count = sum(1 for kb in sk.key_blocks[1:] if kb.name not in (BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY)) if sk is not None else 0
        col_attrs = getattr(src_data, "color_attributes", None)
        return card_mod.Snapshot(
            source_name=src.name if src is not None else "",
            target_name=tgt.name if tgt is not None else "",
            ref_views=_detect_ref_views(scene),
            region=str(meta.get("region") or "AUTO"),
            armature_name=arm.name if arm is not None else "",
            shape_key_count=key_count,
            pin_count=len(pins),
            has_backup=bool(sk is not None and BACKUP_SHAPE_KEY in sk.key_blocks),
            last_iou=float(meta["min_iou"]) if isinstance(meta.get("min_iou"), (int, float)) else -1.0,
            last_p95_mm=float(meta["worst_p95_mm"]) if isinstance(meta.get("worst_p95_mm"), (int, float)) else -1.0,
            garment_count=len(garments),
            has_lock_group=bool(src is not None and conform_ops.DEFAULT_LOCK_VG in src.vertex_groups),
            has_heatmap=bool(col_attrs is not None and overlay.HEATMAP_COLOR_ATTR in col_attrs),
            heatmap_visible=overlay.is_heatmap_visible(src) if src is not None else False,
            worst_region=str(meta.get("worst_region") or ""),
            keep_clear=keep.view_screen(tracked) if tracked else keep.NOTHING,
        )

    def apply(self, action, options, host):
        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, card_mod.ERROR_KIND, iface_(card_scene.SCENE_GONE), ""
        src, tgt, _arm, garments = self._resolve(scene, layer)
        if src is None:
            return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_BASE_HINT), ""
        if action == "swap_targets":
            if tgt is None: return False, card_mod.ERROR_KIND, iface_(NEED_TARGET), ""
            src.select_set(True, view_layer=layer); tgt.select_set(True, view_layer=layer)
            layer.objects.active = tgt
            self._source, self._target = card_identity.Ref(tgt), card_identity.Ref(src)
            layer.update()
            return True, card_mod.INFO_KIND, iface_(SWAPPED_DONE, base=tgt.name, target=src.name), ""
        if action == "clear_pins":
            cleared = pin_modal.clear_pins(src.data)
            return True, card_mod.INFO_KIND, plural_(cleared, "Cleared {count} landmark pin", "Cleared {count} landmark pins"), ""

        outer = {"window": window} if window is not None else {}
        area = (next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None)
                if (window is not None and not bpy.app.background) else None)
        if area is not None: outer["area"] = area
        inner = {"scene": scene, "view_layer": layer, "active_object": src, "object": src}
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as err:
            stack.close(); return False, card_mod.ERROR_KIND, operator_reason(err), ""

        with stack:
            if action == "toggle_heatmap":
                want = not overlay.is_heatmap_visible(src)
                col_attrs = getattr(src.data, "color_attributes", None)
                if want and (col_attrs is None or overlay.HEATMAP_COLOR_ATTR not in col_attrs):
                    return False, card_mod.INFO_KIND, iface_(HEATMAP_UNAVAILABLE), ""
                now_on = overlay.set_heatmap_visible(bpy.context, src, want)
                meta = conform_ops.parse_json_prop(src.data, CONFORM_PROP, {})
                if now_on: overlay.set_conform_overlay(meta.get("top_hotspots"), meta)
                else: overlay.clear_conform_overlay()
                return True, card_mod.INFO_KIND, iface_(HEATMAP_ON if now_on else HEATMAP_OFF), ""
            if action in ("bake_textures", "open_face_rig", "open_rig_transfer"):
                if action in ("bake_textures", "open_rig_transfer") and tgt is None:
                    return False, card_mod.ERROR_KIND, iface_(NEED_TARGET), ""
                want_sel = (src, tgt, *garments) if action == "open_rig_transfer" else ((src, tgt) if action == "bake_textures" else (src,))
                for obj in layer.objects:
                    obj.select_set(obj in want_sel, view_layer=layer)
                layer.objects.active = tgt if action == "open_rig_transfer" else src
                layer.update()
                from . import card_host
                if card_host.is_active(card_mod.KIND): card_host.close("done")
                if action == "open_rig_transfer":
                    try:
                        res = bpy.ops.angelo.rig_transfer_card("EXEC_DEFAULT")
                    except (ReferenceError, RuntimeError) as err:
                        return False, card_mod.ERROR_KIND, operator_reason(err), ""
                    return ((True, card_mod.INFO_KIND, iface_(HANDOFF_RIG_TRANSFER_DONE), "")
                            if (res & {"FINISHED"}) else (False, card_mod.ERROR_KIND, iface_(FAILED), ""))
                if action == "bake_textures":
                    bk = scene.render.bake
                    if bk.cage_extrusion == 0.0 and bk.max_ray_distance == 0.0 and not bk.use_cage:
                        p95_mm = float(conform_ops.parse_json_prop(src.data, CONFORM_PROP, {}).get("worst_p95_mm") or 0.0)
                        if p95_mm > 0.0:
                            bk.cage_extrusion = round(max(0.0034, min(0.014, 0.85 * p95_mm / 1000.0)), 4)
                            bk.max_ray_distance = round(max(0.022, min(0.065, 5.0 * p95_mm / 1000.0)), 4)
                    try:
                        from . import bake_maps_card
                        if not card_host.is_active("bake_maps"):
                            b_scope = card_scene.resolve(bpy.context)
                            meshes, active = bake_maps_card.selection(b_scope)
                            b_scope.take(meshes)
                            bc = bake_maps_card.BakeMapsCard(meshes, active)
                            if len(bc.objects) > 1: bc.high_to_low = True
                            card_host.request(bc, scope=b_scope); card_host.pump(lambda: True)
                    except (card_scene.Refused, ReferenceError, RuntimeError) as err:
                        return False, card_mod.ERROR_KIND, operator_reason(err), ""
                    return True, card_mod.INFO_KIND, iface_(HANDOFF_BAKE_DONE, target=tgt.name, base=src.name), ""
                try:
                    res = bpy.ops.angelo.face_card("EXEC_DEFAULT")
                except (ReferenceError, RuntimeError) as err:
                    return False, card_mod.ERROR_KIND, operator_reason(err), ""
                if not (res & {"FINISHED"}):
                    return False, card_mod.ERROR_KIND, iface_(FAILED), ""
                return True, card_mod.INFO_KIND, iface_(HANDOFF_FACE_DONE, name=src.name), ""
            try:
                if action == "pin_landmarks":
                    if tgt is None: return False, card_mod.ERROR_KIND, iface_(NEED_TARGET), ""
                    res = bpy.ops.angelo.char_conform_pin_modal(
                        "INVOKE_DEFAULT", True, source_name=src.name, target_name=tgt.name,
                        mirror_x=bool(options.get("symmetry_x", True)),
                    )
                    return ((True, card_mod.INFO_KIND, iface_(PIN_STARTED), "") if (res & {"RUNNING_MODAL", "FINISHED"})
                            else (False, card_mod.ERROR_KIND, iface_(FAILED), ""))
                if action == "restore":
                    res = bpy.ops.angelo.char_conform_restore("EXEC_DEFAULT", True, object_name=src.name)
                else:
                    g_json = json.dumps([g.name for g in garments]) if options.get("refit_garments") and garments else ""
                    res = bpy.ops.angelo.char_conform_run(
                        "EXEC_DEFAULT", True, source_name=src.name, target_name=tgt.name if tgt is not None else "",
                        mode=str(options.get("mode", "MESH_3D")), region=str(options.get("region", "AUTO")),
                        rig_fit=bool(options.get("rig_fit", True)),
                        transfer_shape_keys=bool(options.get("transfer_shape_keys", True)),
                        preserve_loops=bool(options.get("preserve_loops", True)),
                        match_by_uv=bool(options.get("match_by_uv", False)),
                        symmetry_x=bool(options.get("symmetry_x", True)),
                        auto_attachments=bool(options.get("auto_attachments", True)),
                        projection_mode=str(options.get("projection_mode", "BALANCED")),
                        freeze_region=str(options.get("freeze_region", "NONE")),
                        iterations=int(options.get("iterations", 4)),
                        write_as_shape_key=bool(options.get("write_as_shape_key", False)),
                        cascade_garments_json=g_json,
                    )
            except (ReferenceError, RuntimeError) as err:
                return False, card_mod.ERROR_KIND, operator_reason(err), ""

        if not (res & {"FINISHED"}):
            return False, card_mod.ERROR_KIND, iface_(FAILED), ""
        if action == "restore":
            return True, card_mod.SUCCESS_KIND, iface_(RESTORE_DONE, name=src.name), ""
        r = last_conform_receipt()
        iou_s, p95_s = "%.3f" % float(r.get("min_iou", 0.0)), "%.1f" % float(r.get("worst_p95_mm", 0.0))
        if r.get("write_as_shape_key"):
            return True, card_mod.SUCCESS_KIND, iface_(CONFORM_KEY_DONE, name=src.name, iou=iou_s, p95=p95_s), ""
        keys_txt = plural_(int(r.get("shape_keys_transferred", 0)), "{count} shape key", "{count} shape keys")
        return True, card_mod.SUCCESS_KIND, iface_(CONFORM_DONE, name=src.name, iou=iou_s, p95=p95_s, keys_text=keys_txt), ""


class ANGELO_OT_char_conform_card(bpy.types.Operator):
    bl_idname = "angelo.char_conform_card"
    bl_label = "Character Conform"
    bl_description = "Wrap any clean head or body mesh, rig and shape keys to a 3D target or 2D turnaround silhouette"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import card_host

        if card_host.is_active(card_mod.KIND): return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
            src, tgt, _arm, _garms = _detect_conform_targets(scope.scene, scope.view_layer())
            scope.take([o for o in (src, tgt) if o is not None])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why)); return {"CANCELLED"}
        source = Live(src, tgt, scope); card = card_mod.CharConformCard(source)
        if tgt is None and _detect_ref_views(scope.scene): card.mode = "SILHOUETTE_2D"
        source.card = card
        card_host.request(card, scope=scope); card_host.pump(lambda: True)
        return {"FINISHED"}


def _resolve_scope(context):
    return card_scene.resolve(context)


class ANGELO_OT_char_conform_run(bpy.types.Operator):
    bl_idname = "angelo.char_conform_run"
    bl_label = "Conform Character"
    bl_description = "Wrap source character mesh, rig, shape keys and attachments to a 3D target or 2D turnaround"
    bl_options = {"REGISTER", "UNDO"}

    source_name: bpy.props.StringProperty(name="Source Mesh", default="")
    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    mode: bpy.props.EnumProperty(name="Mode", items=_MODE_ITEMS, default="MESH_3D")
    region: bpy.props.EnumProperty(name="Region", items=_REGION_ITEMS, default="AUTO")
    projection_mode: bpy.props.EnumProperty(name="Surface Fit", items=_PROJECTION_ITEMS, default="BALANCED")
    freeze_region: bpy.props.EnumProperty(name="Freeze Region", items=_FREEZE_ITEMS, default="NONE")
    stiffness_preset: bpy.props.EnumProperty(name="Stiffness", items=_STIFFNESS_ITEMS, default="BALANCED")
    iterations: bpy.props.IntProperty(name="Iterations", default=4, min=1, max=8)
    rig_fit: bpy.props.BoolProperty(name="Fit Rig Joints", default=True)
    transfer_shape_keys: bpy.props.BoolProperty(name="Transfer Shape Keys", default=True)
    preserve_loops: bpy.props.BoolProperty(name="Preserve Eye/Lip Loops", default=True)
    match_by_uv: bpy.props.BoolProperty(name="Match by UVs", default=False)
    symmetry_x: bpy.props.BoolProperty(name="Mirror L/R", default=True)
    auto_attachments: bpy.props.BoolProperty(name="Seat Eyes & Lashes", default=True)
    write_as_shape_key: bpy.props.BoolProperty(name="Write as Shape Key", default=False)
    cascade_garments_json: bpy.props.StringProperty(name="Cascade Garments JSON", default="")

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            scene, layer = scope.scene, scope.view_layer()
            src = scene.objects.get(self.source_name) if self.source_name else scope.active()
            if src is None or src.type != "MESH":
                raise ValueError(rpt_("Select a base character mesh first"))
            tgt = scene.objects.get(self.target_name) if self.target_name else next(
                (o for o in scope.selected() if o.type == "MESH" and o != src), None,
            )
            garments = [go for gname in (json.loads(self.cascade_garments_json) if self.cascade_garments_json.strip() else ())
                        for go in (scene.objects.get(str(gname)),) if go is not None and go.type == "MESH" and go not in (src, tgt)]
            scope.take([src] + ([tgt] if tgt is not None else []) + garments)
            check_writable_targets([src] + garments)
            if tgt is not None: check_readable_meshes([tgt])
            lock_regs, lock_vg = _FREEZE_MAP.get(self.freeze_region, ((), None))
            res = conform_ops.run_character_conform(
                src, target_obj=tgt, scene=scene, view_layer=layer, mode=self.mode, region=self.region,
                match_by_uv=self.match_by_uv, symmetry_x=self.symmetry_x, preserve_loops=self.preserve_loops,
                rig_fit=self.rig_fit, transfer_shape_keys=self.transfer_shape_keys, auto_attachments=self.auto_attachments,
                cascade_garments=garments, stiffness=float(STIFFNESS_PRESETS.get(self.stiffness_preset, 1.0)),
                projection_mode=self.projection_mode, lock_regions=lock_regs, lock_vertex_group=lock_vg,
                iterations=self.iterations, write_as_shape_key=self.write_as_shape_key, write_heatmap=True,
                depsgraph=layer.depsgraph if layer is not None else context.evaluated_depsgraph_get(),
            )
        except (ValueError, OverflowError, policy_deny_read.Denied, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err)); return {"CANCELLED"}
        _LAST_RECEIPT.clear(); _LAST_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Conformed '{name}' (IoU {iou})", name=src.name, iou="%.3f" % res["min_iou"]))
        return {"FINISHED"}


class ANGELO_OT_char_conform_detect_landmarks(bpy.types.Operator):
    bl_idname = "angelo.char_conform_detect_landmarks"
    bl_label = "Detect Character Conform Landmarks"
    bl_description = "Inspect anatomical head and body landmarks on the active character mesh"
    bl_options = {"REGISTER"}

    object_name: bpy.props.StringProperty(name="Mesh", default="")
    region: bpy.props.EnumProperty(name="Region", items=_REGION_ITEMS, default="AUTO")

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            obj = scope.scene.objects.get(self.object_name) if self.object_name else scope.active()
            if obj is None or obj.type != "MESH":
                raise ValueError(rpt_("Select a character mesh first"))
            check_readable_meshes([obj])
            res = action_conform.detect_character_landmarks(obj, region=self.region)
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err)); return {"CANCELLED"}
        _LAST_RECEIPT.clear(); _LAST_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Detected {found} found, {guessed} guessed landmarks ({region})",
                                   found=res["found_count"], guessed=res["guessed_count"], region=res["region"]))
        return {"FINISHED"}


def _restore_mesh_backup(obj, *, pre_world=None, pre_mw=None):
    sk = getattr(obj.data, "shape_keys", None)
    if sk is None or BACKUP_SHAPE_KEY not in sk.key_blocks:
        return None
    mesh, n = obj.data, len(obj.data.vertices)
    cur_w, _e, tris = _mesh_world_arrays(obj) if pre_world is None else (pre_world, None, _mesh_world_arrays(obj)[2])
    edges, buf = mesh3d.build_mesh_edges(tris), np.empty(n * 3, dtype=np.float32)
    sk.key_blocks[BACKUP_SHAPE_KEY].data.foreach_get("co", buf)
    mw_post, inv_post = np.array(obj.matrix_world, dtype=np.float64), np.array(obj.matrix_world.inverted(), dtype=np.float64)
    backup_w = buf.reshape(n, 3).astype(np.float64) @ mw_post[:3, :3].T + mw_post[:3, 3]
    kbs = [kb for kb in sk.key_blocks[1:] if kb.name not in (BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY)]
    if kbs and len(edges):
        mw_r = mw_post if pre_mw is None else pre_mw
        kb_buf, stack_w = np.empty(n * 3, dtype=np.float32), np.empty((len(kbs), n, 3), dtype=np.float64)
        for i, kb in enumerate(kbs):
            kb.data.foreach_get("co", kb_buf)
            stack_w[i] = kb_buf.reshape(n, 3).astype(np.float64) @ mw_r[:3, :3].T + mw_r[:3, 3]
        rev_w = xfer.transfer_shape_key_deltas(cur_w, backup_w, edges, stack_w)
        for i, kb in enumerate(kbs):
            kb.data.foreach_set("co", (rev_w[i] @ inv_post[:3, :3].T + inv_post[:3, 3]).astype(np.float32).ravel())
    sk.key_blocks[0].data.foreach_set("co", buf); mesh_buffers.write_positions(mesh, buf); mesh.update()
    return len(kbs)


def restore_pre_conform(source_obj, *, scene=None, view_layer=None, armature_obj=None, attachments=None, stage_context=None):
    """Restore exact pre-conform mesh, reverse-transferred shape keys, rig bones, attachments, and clear heatmap."""
    sk = getattr(source_obj.data, "shape_keys", None)
    if sk is None or BACKUP_SHAPE_KEY not in sk.key_blocks:
        raise ValueError(rpt_("No pre-conform backup shape key found on '{name}'", name=source_obj.name))
    meta = conform_ops.parse_json_prop(source_obj.data, CONFORM_PROP, {})
    att_objs = list(attachments) if attachments is not None else []
    if not att_objs and scene is not None:
        att_objs = [ao for aname in (meta.get("attachments") or ()) for ao in (scene.objects.get(str(aname)),)
                    if ao is not None and ao.type == "MESH" and ao != source_obj and ao.library is None]
    att_snap = [(ao, _mesh_world_arrays(ao)[0], np.array(ao.matrix_world, dtype=np.float64)) for ao in att_objs]

    keys_restored = _restore_mesh_backup(source_obj) or 0
    bones_restored = 0
    arm = armature_obj if armature_obj is not None else find_body_armature(source_obj)
    saved = conform_ops.parse_json_prop(arm.data, conform_ops.RIG_BACKUP_PROP, {}) if (arm is not None and arm.library is None) else {}
    if saved:
        order = sorted(list(arm.data.bones), key=lambda b: len(b.parent_recursive))
        ctx = action_edit_context._edit_override(stage_context, arm) if stage_context is not None else rig_edit.edit_bones(arm)
        with ctx:
            ebones = arm.data.edit_bones
            for b in order:
                pair, eb = saved.get(b.name), ebones.get(b.name)
                if eb is not None and isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    roll = float(pair[2]) if len(pair) >= 3 else eb.roll
                    if eb.use_connect and eb.parent is not None: eb.tail = Vector(pair[1])
                    else: eb.head, eb.tail = Vector(pair[0]), Vector(pair[1])
                    eb.roll = roll; bones_restored += 1
        if getattr(arm, "pose", None) is not None:
            for pb in arm.pose.bones:
                for con in pb.constraints:
                    if con.type == "STRETCH_TO": con.rest_length = 0.0
        vl_upd = view_layer or getattr(bpy.context, "view_layer", None)
        if vl_upd is not None: vl_upd.update()

    att_restored = [conform_ops.clean_name(ao.name) for ao, pre_w, pre_mw in att_snap
                    if _restore_mesh_backup(ao, pre_world=pre_w, pre_mw=pre_mw) is not None]
    if stage_context is None:
        overlay.set_heatmap_visible(bpy.context, source_obj, False); overlay.clear_conform_overlay()
    return {"source": conform_ops.clean_name(source_obj.name), "restored": True, "bones_restored": bones_restored,
            "shape_keys_restored": keys_restored, "attachments_restored": att_restored}


class ANGELO_OT_char_conform_restore(bpy.types.Operator):
    bl_idname = "angelo.char_conform_restore"
    bl_label = "Restore Pre-Conform Character"
    bl_description = "Restore exact pre-conform mesh geometry, expression shape keys, attachments, and armature rest bones"
    bl_options = {"REGISTER", "UNDO"}

    object_name: bpy.props.StringProperty(name="Mesh", default="")

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            obj = scope.scene.objects.get(self.object_name) if self.object_name else scope.active()
            if obj is None or obj.type != "MESH":
                raise ValueError(rpt_("Select a character mesh first"))
            scope.take([obj]); check_writable_targets([obj])
            res = restore_pre_conform(obj, scene=scope.scene, view_layer=scope.view_layer())
            if scope.view_layer() is not None: scope.view_layer().update()
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err)); return {"CANCELLED"}
        _LAST_RECEIPT.clear(); _LAST_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Restored pre-conform geometry on '{name}'", name=obj.name))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_char_conform_run, ANGELO_OT_char_conform_detect_landmarks,
           ANGELO_OT_char_conform_restore, ANGELO_OT_char_conform_card)


def register():
    from . import chat_destinations
    for cls in CLASSES: bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "char_conform", TITLE, WHY, glyph=GLYPH, order=58,
        operator="angelo.char_conform_card", owner="char_conform_ui", opens="card",
        keywords=("conform", "wrap", "scan", "turnaround", "silhouette", "head", "body", "retopologize"),  # i18n: search keywords
    ))


def unregister():
    from . import card_host, chat_destinations
    chat_destinations.unregister("char_conform")
    if card_host.is_active(card_mod.KIND): card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES): bpy.utils.unregister_class(cls)
