# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live scene selection bridge, Pose Mode toggle, and card handoffs for Rig & Skinning Transfer."""

import contextlib
import json

import bpy

from . import (
    card_identity,
    card_keep_clear as keep,
    card_scene,
    char_conform_ops as conform_ops,
    live_windows,
    rig_transfer_card as card_mod,
    rig_transfer_ops as ops_mod,
)
from .char_conform_spec import MAX_CASCADE_GARMENTS
from .cloth_refit_weights import find_body_armature
from .display_text import operator_reason
from .rig_transfer_spec import (
    RIG_TRANSFER_BACKUP_PROP,
    RIG_TRANSFER_JOINTS_PROP,
    RIG_TRANSFER_PROP,
    RIG_TRANSFER_REFIT_BACKUP_PROP,
)
from .ui_text import iface_, n_, plural_

FAILED = n_("Rig transfer action could not run")
JOINTS_STARTED = n_("Drag joints to adjust pivots (M: Mirror, G: Fingers, F: Hand, R: Reset, Enter: Refit, Esc: Cancel)")
TRANSFER_DONE = n_("Transferred '{rig}' onto '{target}' ({bones_text}, {keys_text})")
REFIT_DONE = n_("Refitted {bones_text} on '{target}' (max shift {mm} mm)")
RESTORE_DONE = n_("Reverted rig transfer on '{name}'")
UNDO_REFIT_DONE = n_("Undid last joint refit on '{name}'")
SWAPPED_DONE = n_("Swapped target to '{target}' and donor to '{donor}'")
STUDIO_BUILT_DONE = n_("Added Studio Donor '{mesh}' and '{rig}' ({bones} bones, {helpers} COR helpers, {keys} correctives)")
HANDOFF_CONFORM_DONE = n_("Opened Character Conform")
HANDOFF_ANIM_DONE = n_("Opened Animator Pack")
POSE_ENTER_DONE = n_("Switched '{rig}' to Pose Mode to test deformation")
POSE_EXIT_DONE = n_("Returned to Object Mode")
NEED_DONOR = n_("Select a second mesh to swap")


def _mesh_for_armature(view_layer, arm_obj):
    cands = [o for o in view_layer.objects if o.type == "MESH" and find_body_armature(o) == arm_obj]
    return max(cands, key=lambda o: len(getattr(o.data, "vertices", ()))) if cands else None


def detect_rig_transfer_selection(scene, view_layer, *, use_studio_donor=False):
    """Resolve ``(target_mesh, donor_mesh, garments)`` without flipping roles after transfer."""
    if view_layer is None:
        return None, None, ()
    raw_sel = [o for o in view_layer.objects if o.select_get(view_layer=view_layer)]
    active = getattr(view_layer.objects, "active", None)
    if active is not None and view_layer.objects.get(active.name) == active:
        if active in raw_sel:
            raw_sel.remove(active)
        raw_sel.insert(0, active)

    meshes = []
    for o in raw_sel:
        m = o if o.type == "MESH" else (_mesh_for_armature(view_layer, o) if o.type == "ARMATURE" else None)
        if m is not None and m not in meshes:
            meshes.append(m)
    if not meshes:
        return None, None, ()

    writable = [m for m in meshes if m.library is None and getattr(m, "override_library", None) is None]
    if len(meshes) == 1:
        return (meshes[0], None, ()) if meshes[0] in writable else (None, meshes[0], ())
    if use_studio_donor:
        target = writable[0] if writable else meshes[0]
        return target, None, tuple(m for m in meshes if m is not target and m in writable)

    transferred = [m for m in writable if RIG_TRANSFER_BACKUP_PROP in m.data or RIG_TRANSFER_PROP in m.data]
    rigged = [m for m in meshes if find_body_armature(m) is not None]
    unrigged_w = [m for m in writable if find_body_armature(m) is None]
    if transferred:
        target = transferred[0]
        donors = [m for m in rigged if m is not target] or [m for m in meshes if m is not target]
        donor = donors[0] if donors else None
    elif unrigged_w and rigged:
        target = unrigged_w[0]
        donor = max(rigged, key=lambda m: len(getattr(m.data, "vertices", ())))
    else:
        target = writable[0] if writable else meshes[0]
        rest = [m for m in meshes if m is not target]
        donor = rest[0] if rest else None
    return target, donor, tuple(m for m in writable if m not in (target, donor))


def _switch_pose_mode(window, scene, layer, tgt):
    t_arm = find_body_armature(tgt)
    if t_arm is None:
        return False, card_mod.ERROR_KIND, iface_(FAILED), ""
    outer = {"window": window} if window is not None else {}
    try:
        if t_arm.mode == "POSE":
            with bpy.context.temp_override(**outer, scene=scene, view_layer=layer, active_object=t_arm, object=t_arm):
                bpy.ops.object.mode_set(mode="OBJECT")
            return True, card_mod.INFO_KIND, iface_(POSE_EXIT_DONE), ""
        if bpy.context.mode != "OBJECT":
            with bpy.context.temp_override(**outer, scene=scene, view_layer=layer):
                bpy.ops.object.mode_set(mode="OBJECT")
        layer.objects.active = t_arm
        t_arm.select_set(True, view_layer=layer)
        with bpy.context.temp_override(**outer, scene=scene, view_layer=layer, active_object=t_arm, object=t_arm):
            bpy.ops.object.mode_set(mode="POSE")
        return True, card_mod.INFO_KIND, iface_(POSE_ENTER_DONE, rig=t_arm.name), ""
    except (ReferenceError, RuntimeError) as err:
        return False, card_mod.ERROR_KIND, operator_reason(err), ""


def _handoff_card(action, layer, tgt, don, garments):
    from . import card_host
    if action == "open_conform":
        want_sel = tuple(o for o in (don, tgt, *garments) if o is not None)
        for obj in layer.objects:
            obj.select_set(obj in want_sel, view_layer=layer)
        layer.objects.active = don if don is not None else tgt
        op_fn, done_msg = bpy.ops.angelo.char_conform_card, HANDOFF_CONFORM_DONE
    else:
        t_arm = find_body_armature(tgt)
        if t_arm is not None:
            for obj in layer.objects:
                obj.select_set(obj == t_arm, view_layer=layer)
            layer.objects.active = t_arm
        op_fn, done_msg = bpy.ops.angelo.animator_pack_card, HANDOFF_ANIM_DONE
    layer.update()
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    try:
        res = op_fn("EXEC_DEFAULT")
    except (ReferenceError, RuntimeError) as err:
        return False, card_mod.ERROR_KIND, operator_reason(err), ""
    return (True, card_mod.INFO_KIND, iface_(done_msg), "") if (res & {"FINISHED"}) else (False, card_mod.ERROR_KIND, iface_(FAILED), "")


class Live:
    """Reads live scene state and dispatches Undoable Rig & Skinning Transfer operators."""

    def __init__(self, target_obj, donor_obj, scope=None):
        self._target, self._donor = card_identity.Ref(target_obj), card_identity.Ref(donor_obj)
        self._pinned_sel, self.card, self.scope = None, None, scope

    def _scene_and_layer(self, host=None):
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def _selection_sig(self, layer):
        if layer is None:
            return ()
        act = getattr(layer.objects, "active", None)
        sel = sorted(int(getattr(o, "session_uid", 0)) for o in layer.objects if o.select_get(view_layer=layer))
        return (int(getattr(act, "session_uid", 0)) if act is not None else 0, tuple(sel))

    def _resolve(self, scene, layer):
        use_studio = bool(getattr(self.card, "use_studio_donor", False))
        sig = self._selection_sig(layer)
        tgt, don = self._target.get(), self._donor.get()
        ok_t = tgt is not None and tgt.type == "MESH" and (layer is None or layer.objects.get(tgt.name) == tgt)
        ok_d = don is not None and don.type == "MESH" and (layer is None or layer.objects.get(don.name) == don)
        lt, ld, garments = detect_rig_transfer_selection(scene, layer, use_studio_donor=use_studio)
        if self._pinned_sel is not None and self._pinned_sel == sig and ok_t and (use_studio or ok_d):
            return tgt, (None if use_studio else don), tuple(g for g in garments if g not in (tgt, don))
        self._pinned_sel = None
        if lt is not None:
            self._target, tgt = card_identity.Ref(lt), lt
        elif not ok_t:
            tgt = None
        if use_studio:
            don = None
        elif ld is not None:
            self._donor, don = card_identity.Ref(ld), ld
        elif not ok_d or don == tgt:
            don = None
        return tgt, don, garments

    def snapshot(self):
        _w, scene, layer = self._scene_and_layer()
        tgt, don, garments = self._resolve(scene, layer)
        tracked = [o for o in (tgt, don) if o is not None]
        d_arm, t_arm = (find_body_armature(don) if don else None), (find_body_armature(tgt) if tgt else None)
        t_data = getattr(tgt, "data", None)
        meta = conform_ops.parse_json_prop(t_data, RIG_TRANSFER_PROP, {})
        joints = conform_ops.parse_json_prop(t_data, RIG_TRANSFER_JOINTS_PROP, {})
        d_sk = getattr(getattr(don, "data", None), "shape_keys", None)
        d_keys = sum(1 for kb in d_sk.key_blocks[1:] if kb.name not in ops_mod._INTERNAL_KEYS) if d_sk is not None else 0
        return card_mod.Snapshot(
            target_name=tgt.name if tgt is not None else "",
            donor_name=don.name if don is not None else "",
            donor_armature=d_arm.name if d_arm is not None else "",
            target_armature=t_arm.name if t_arm is not None else "",
            donor_bones=len(d_arm.data.bones) if d_arm is not None else 0,
            donor_helpers=sum(1 for b in d_arm.data.bones if ops_mod.HELPER_BONE_RE.search(b.name)) if d_arm is not None else 0,
            donor_keys=d_keys,
            override_count=len(joints.get("overrides") or {}),
            dirty_overrides=bool(joints.get("dirty", False)),
            has_backup=bool(t_data is not None and RIG_TRANSFER_BACKUP_PROP in t_data),
            has_refit_backup=bool(t_arm is not None and RIG_TRANSFER_REFIT_BACKUP_PROP in t_arm.data),
            last_wrap_mm=float(meta["mean_wrap_mm"]) if isinstance(meta.get("mean_wrap_mm"), (int, float)) else -1.0,
            skipped_drivers=len(meta.get("skipped_scripted_drivers") or ()) if isinstance(meta, dict) else 0,
            in_pose_mode=bool(t_arm is not None and getattr(t_arm, "mode", "") == "POSE"),
            garment_count=len(garments),
            keep_clear=keep.view_screen(tracked) if tracked else keep.NOTHING,
        )

    def apply(self, action, options, host):
        from .rig_transfer_ui import last_rig_transfer_receipt

        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, card_mod.ERROR_KIND, iface_(card_scene.SCENE_GONE), ""
        tgt, don, garments = self._resolve(scene, layer)
        if action == "build_studio_donor":
            outer = {"window": window} if window is not None else {}
            with bpy.context.temp_override(**outer, scene=scene, view_layer=layer):
                try:
                    res = bpy.ops.angelo.rig_transfer_build_studio_donor("EXEC_DEFAULT", True)
                except (ReferenceError, RuntimeError) as err:
                    return False, card_mod.ERROR_KIND, operator_reason(err), ""
            if not (res & {"FINISHED"}):
                return False, card_mod.ERROR_KIND, iface_(FAILED), ""
            r = last_rig_transfer_receipt()
            return True, card_mod.SUCCESS_KIND, iface_(
                STUDIO_BUILT_DONE, mesh=r.get("mesh_name", ""), rig=r.get("rig_name", ""),
                bones=int(r.get("bone_count", 64)), helpers=int(r.get("helper_bone_count", 12)),
                keys=len(r.get("corrective_keys") or ()),
            ), ""
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_HINT), ""
        if action == "swap_targets":
            if don is None:
                return False, card_mod.ERROR_KIND, iface_(NEED_DONOR), ""
            self._target, self._donor = card_identity.Ref(don), card_identity.Ref(tgt)
            layer.objects.active = don
            layer.update()
            self._pinned_sel = self._selection_sig(layer)
            return True, card_mod.INFO_KIND, iface_(SWAPPED_DONE, target=don.name, donor=tgt.name), ""
        if action == "toggle_pose":
            return _switch_pose_mode(window, scene, layer, tgt)

        outer = {"window": window} if window is not None else {}
        area = (next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None)
                if (window is not None and not bpy.app.background) else None)
        if area is not None:
            outer["area"] = area
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(scene=scene, view_layer=layer, active_object=tgt, object=tgt))
        except TypeError as err:
            stack.close()
            return False, card_mod.ERROR_KIND, operator_reason(err), ""

        with stack:
            if action in ("open_conform", "open_animator_pack"):
                return _handoff_card(action, layer, tgt, don, garments)
            try:
                if action == "adjust_joints":
                    res = bpy.ops.angelo.rig_transfer_joints_modal(
                        "INVOKE_DEFAULT", True, target_name=tgt.name,
                        mirror_x=bool(options.get("symmetry_x", True)), show_fingers=False,
                    )
                    return ((True, card_mod.INFO_KIND, iface_(JOINTS_STARTED), "")
                            if (res & {"RUNNING_MODAL", "FINISHED"}) else (False, card_mod.ERROR_KIND, iface_(FAILED), ""))
                if action == "apply_refit":
                    res = bpy.ops.angelo.rig_transfer_refit(
                        "EXEC_DEFAULT", True, target_name=tgt.name,
                        symmetry_x=bool(options.get("symmetry_x", True)), smooth_iters=int(options.get("smooth_iters", 2)),
                    )
                elif action in ("undo_refit", "revert"):
                    res = bpy.ops.angelo.rig_transfer_restore(
                        "EXEC_DEFAULT", True, target_name=tgt.name,
                        restore_mode="LAST_REFIT" if action == "undo_refit" else "FULL",
                    )
                else:
                    g_json = json.dumps([g.name for g in garments[:MAX_CASCADE_GARMENTS]]) if options.get("refit_garments") and garments else ""
                    res = bpy.ops.angelo.rig_transfer_run(
                        "EXEC_DEFAULT", True, target_name=tgt.name, donor_name=don.name if don is not None else "",
                        use_studio_donor=bool(options.get("use_studio_donor", False)),
                        transfer_helpers=bool(options.get("transfer_helpers", True)),
                        transfer_shape_keys=bool(options.get("transfer_shape_keys", True)),
                        include_fingers=bool(options.get("include_fingers", True)),
                        cross_section_center=bool(options.get("cross_section_center", True)),
                        symmetry_x=bool(options.get("symmetry_x", True)),
                        preserve_volume=bool(options.get("preserve_volume", True)),
                        max_influences=int(options.get("max_influences", 0)),
                        smooth_iters=int(options.get("smooth_iters", 2)),
                        cascade_garments_json=g_json,
                    )
            except (ReferenceError, RuntimeError) as err:
                return False, card_mod.ERROR_KIND, operator_reason(err), ""

        if not (res & {"FINISHED"}):
            return False, card_mod.ERROR_KIND, iface_(FAILED), ""
        r = last_rig_transfer_receipt()
        if action == "revert":
            return True, card_mod.SUCCESS_KIND, iface_(RESTORE_DONE, name=tgt.name), ""
        if action == "undo_refit":
            return True, card_mod.SUCCESS_KIND, iface_(UNDO_REFIT_DONE, name=tgt.name), ""
        if action == "apply_refit":
            b_txt = plural_(int(r.get("moved_bones", 0)), "{count} bone", "{count} bones")
            return True, card_mod.SUCCESS_KIND, iface_(REFIT_DONE, bones_text=b_txt, target=tgt.name, mm="%.1f" % float(r.get("max_delta_mm", 0.0))), ""
        b_txt = plural_(int(r.get("bone_count", 0)), "{count} bone", "{count} bones")
        k_txt = plural_(int(r.get("shape_keys_transferred", 0)), "{count} corrective", "{count} correctives")
        title = iface_(TRANSFER_DONE, rig=r.get("rig_name", ""), target=tgt.name, bones_text=b_txt, keys_text=k_txt)
        skipped = list(r.get("skipped_scripted_drivers") or ())
        excluded_garments = (
            [g.name for g in garments[MAX_CASCADE_GARMENTS:]]
            if (options.get("refit_garments") and len(garments) > MAX_CASCADE_GARMENTS)
            else []
        )
        notes = []
        if skipped:
            notes.append(plural_(
                len(skipped),
                "Skipped {count} complex scripted driver: {names}",
                "Skipped {count} complex scripted drivers: {names}",
                names=", ".join(skipped[:4]),
            ))
        if excluded_garments:
            notes.append(plural_(
                len(excluded_garments),
                "Cascade garment limit ({limit}) reached; skipped {count} garment: {names}",
                "Cascade garment limit ({limit}) reached; skipped {count} garments: {names}",
                limit=MAX_CASCADE_GARMENTS, names=", ".join(excluded_garments[:4]),
            ))
        if notes:
            return True, card_mod.WARN_KIND, title, " ".join(notes)
        return True, card_mod.SUCCESS_KIND, title, ""
