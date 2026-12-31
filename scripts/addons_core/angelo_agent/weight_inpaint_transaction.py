# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transactional commit/rollback, unified selection resolution, and mask discovery for Weight Transfer.

Extracted from ``weight_inpaint_blender.py`` so every module stays well below 500 lines while keeping
selection semantics, diagnostic group writing, and multi-target rollback consistent across cards,
operators, and staged actions.
"""

import bpy
import numpy as np

from .cloth_body_eval import find_body_armature, score_body_candidate
from .cloth_refit_weights import _ensure_armature_modifier
from .cloth_weight_sampling import is_utility_group

DIAG_INPAINTED_VGROUP = "_angelo_wt_inpainted"

_LAST_TRANSFER_RECEIPT = {}


def record_last_transfer_receipt(receipt):
    """Store a bounded copy of the latest weight transfer receipt (success or failure)."""
    _LAST_TRANSFER_RECEIPT.clear()
    if isinstance(receipt, dict):
        _LAST_TRANSFER_RECEIPT.update(receipt)


def last_weight_transfer_receipt():
    """Return a copy of the most recent weight transfer receipt."""
    return dict(_LAST_TRANSFER_RECEIPT)


def has_usable_source_weights(obj):
    """True when ``obj`` has at least one non-utility deform vertex group with positive vertex weights."""
    if obj is None or getattr(obj, "type", None) != "MESH" or obj.data is None:
        return False
    if len(obj.vertex_groups) == 0 or len(obj.data.vertices) == 0:
        return False
    arm = find_body_armature(obj)
    deform_names = (
        {b.name for b in arm.data.bones if b.use_deform}
        if (arm is not None and arm.type == "ARMATURE")
        else None
    )
    elig_idx = {
        vg.index for vg in obj.vertex_groups
        if not is_utility_group(vg.name) and (deform_names is None or vg.name in deform_names)
    }
    if not elig_idx:
        return False
    verts = obj.data.vertices
    step = max(1, len(verts) // 512)
    for i in range(0, len(verts), step):
        for g in verts[i].groups:
            if g.group in elig_idx and g.weight > 1e-6:
                return True
    for v in verts:
        for g in v.groups:
            if g.group in elig_idx and g.weight > 1e-6:
                return True
    return False


def list_eligible_mask_groups(targets, source_obj=None):
    """Return sorted non-deform, non-utility mask vertex groups common to all ``targets`` (no 24-group cliff)."""
    t_list = [t for t in (targets or ()) if t is not None and getattr(t, "type", None) == "MESH"]
    if not t_list:
        return ()
    deform_names = set()
    for o in ([source_obj] if source_obj is not None else []) + t_list:
        arm = find_body_armature(o)
        if arm is not None and arm.type == "ARMATURE":
            deform_names.update(b.name for b in arm.data.bones if b.use_deform)
    if source_obj is not None and getattr(source_obj, "type", None) == "MESH":
        for vg in source_obj.vertex_groups:
            if not is_utility_group(vg.name):
                deform_names.add(vg.name)

    common = None
    for t in t_list:
        names = {
            vg.name for vg in t.vertex_groups
            if not is_utility_group(vg.name) and vg.name not in deform_names
        }
        common = names if common is None else (common & names)
    return tuple(sorted(common or ()))


def infer_weight_paint_source(scene, target_obj, selected_meshes=()):
    """Auto-detect the best weighted source mesh for ``target_obj`` in Weight Paint mode."""
    cands = [o for o in selected_meshes if o != target_obj and has_usable_source_weights(o)]
    if cands:
        return max(cands, key=score_body_candidate)
    if scene is None:
        return None
    tgt_arm = find_body_armature(target_obj)
    same_arm = []
    any_weighted = []
    for o in scene.objects:
        if o == target_obj or o.type != "MESH" or o.hide_viewport or not has_usable_source_weights(o):
            continue
        if tgt_arm is not None and find_body_armature(o) == tgt_arm:
            same_arm.append(o)
        any_weighted.append(o)
    pool = same_arm or any_weighted
    return max(pool, key=score_body_candidate) if pool else None


def resolve_mode_aware_pair(scope, *, swapped=False):
    """Shared mode-aware (source, targets) resolver used by both cards and standalone operators."""
    if scope is None:
        return None, []
    sel = [o for o in scope.selected() if o.type == "MESH" and o.library is None]
    act = scope.active()
    if act is not None and act.type == "MESH" and act.library is None and act not in sel:
        sel.insert(0, act)
    in_wp = bool(act is not None and act.type == "MESH" and getattr(act, "mode", "OBJECT") == "WEIGHT_PAINT")
    if in_wp:
        tgts = [act]
        src = infer_weight_paint_source(scope.scene, act, selected_meshes=sel)
        if swapped and src is not None and len(sel) == 2 and has_usable_source_weights(act):
            src, tgts = act, [src]
        return src, tgts
    if len(sel) < 2:
        return None, []
    weighted = [o for o in sel if has_usable_source_weights(o)]
    if len(weighted) == 1:
        src = weighted[0]
    elif len(weighted) >= 2:
        src = max(weighted, key=score_body_candidate)
    else:
        src = max(sel, key=score_body_candidate)
    tgts = [o for o in sel if o != src]
    if swapped and len(sel) == 2 and tgts:
        src, tgts = tgts[0], [src]
    return src, tgts


def journal_target_state(obj):
    """Snapshot exact vertex groups, locks, memberships, active group, and Armature modifier fields."""
    vg_order = [(vg.name, bool(getattr(vg, "lock_weight", False))) for vg in obj.vertex_groups]
    vg_members = {vg.index: [] for vg in obj.vertex_groups}
    for v in obj.data.vertices:
        vi = v.index
        for g in v.groups:
            if g.group in vg_members:
                vg_members[g.group].append((vi, float(g.weight)))
    arm_mods = [
        (
            m.name, m.object, bool(m.use_deform_preserve_volume),
            bool(m.use_vertex_groups), bool(m.use_bone_envelopes),
            str(m.vertex_group or ""), bool(m.invert_vertex_group),
            bool(m.show_viewport), bool(m.show_render),
        )
        for m in obj.modifiers if m.type == "ARMATURE"
    ]
    return {
        "vg_order": vg_order,
        "vg_by_name": {vg.name: vg_members[vg.index] for vg in obj.vertex_groups},
        "active_idx": int(obj.vertex_groups.active_index),
        "arm_mods": arm_mods,
    }


def restore_target_state(obj, journal):
    """Restore a dirty target object cleanly from ``journal``."""
    obj.vertex_groups.clear()
    for name, locked in journal["vg_order"]:
        vg = obj.vertex_groups.new(name=name)
        for vi, w in journal["vg_by_name"].get(name, ()):
            vg.add([vi], w, "REPLACE")
        vg.lock_weight = locked
    if len(obj.vertex_groups) > 0:
        obj.vertex_groups.active_index = max(0, min(len(obj.vertex_groups) - 1, journal["active_idx"]))
    orig_mods = {entry[0]: entry[1:] for entry in journal["arm_mods"]}
    for m in list(obj.modifiers):
        if m.type == "ARMATURE":
            if m.name in orig_mods:
                arm_o, pv, uvg, ube, vgn, ivg, svp, srn = orig_mods[m.name]
                m.object = arm_o
                m.use_deform_preserve_volume = pv
                m.use_vertex_groups = uvg
                m.use_bone_envelopes = ube
                m.vertex_group = vgn
                m.invert_vertex_group = ivg
                m.show_viewport = svp
                m.show_render = srn
            else:
                obj.modifiers.remove(m)


def commit_target_weights(snap, prepared_source, final_w, opts, *, write_diagnostic_vgroup=False, diag_inpainted=None):
    """Write finalized float32 weights, optional diagnostic mask, and approved Armature binding."""
    obj = snap["obj"]
    bone_names = prepared_source.bone_names
    protected = snap["protected_names"]
    t_mask = snap["transfer_mask"]
    n_t, _n_b = final_w.shape
    mask_names = {nm for nm in (opts.transfer_mask, opts.inpaint_mask) if nm}
    prev_active_name = (
        obj.vertex_groups.active.name if obj.vertex_groups.active is not None else ""
    )

    touched = np.ones(n_t, dtype=bool) if t_mask is None else (t_mask > 0.0)
    touched_ids = np.flatnonzero(touched).tolist()
    if not touched_ids:
        return {
            "bone_groups_written": 0, "vertices_written": 0, "vertices_changed": 0,
            "armature_bound": False, "preserved_groups": len(protected), "noop_empty_mask": True,
        }

    eligible_names = {bn for bn in bone_names if bn not in protected and bn not in mask_names}
    for vg in obj.vertex_groups:
        if vg.name in eligible_names and not is_utility_group(vg.name):
            vg.remove(touched_ids)

    groups_written = 0
    weighted = np.zeros(n_t, dtype=bool)
    for col, bname in enumerate(bone_names):
        if bname not in eligible_names:
            continue
        col_w = final_w[:, col]
        # finalize_masks_and_limits already pruned & rescued positive residuals -> write every positive entry!
        nz = np.flatnonzero(touched & (col_w > 0.0))
        if len(nz) == 0:
            continue
        vg = obj.vertex_groups.get(bname) or obj.vertex_groups.new(name=bname)
        groups_written += 1
        weighted[nz] = True
        w_f32 = col_w[nz].astype(np.float32)
        order = np.argsort(w_f32, kind="mergesort")
        ws = w_f32[order]
        vs = nz[order]
        breaks = np.concatenate(([0], np.flatnonzero(ws[1:] != ws[:-1]) + 1, [len(ws)]))
        for b0, b1 in zip(breaks[:-1], breaks[1:]):
            vg.add(vs[b0:b1].tolist(), float(ws[b0]), "REPLACE")

    if write_diagnostic_vgroup and diag_inpainted is not None and len(diag_inpainted) == n_t:
        dvg = obj.vertex_groups.get(DIAG_INPAINTED_VGROUP) or obj.vertex_groups.new(name=DIAG_INPAINTED_VGROUP)
        dvg.remove(list(range(n_t)))
        inp_ids = np.flatnonzero(diag_inpainted > 0.5).tolist()
        if inp_ids:
            dvg.add(inp_ids, 1.0, "REPLACE")

    if prev_active_name and prev_active_name in obj.vertex_groups:
        obj.vertex_groups.active_index = obj.vertex_groups[prev_active_name].index

    arm = prepared_source.armature_obj
    is_full = (t_mask is None) or bool(np.all(t_mask >= 1.0 - 1e-6))
    arm_bound = False
    if arm is not None and opts.bind_armature != "WEIGHTS_ONLY":
        existing = next((m for m in obj.modifiers if m.type == "ARMATURE"), None)
        if opts.bind_armature == "MATCH_SOURCE":
            arm_bound = _ensure_armature_modifier(obj, arm, prepared_source.source_obj)
            mod = next((m for m in obj.modifiers if m.type == "ARMATURE"), None)
            if mod is not None:
                for sm in prepared_source.source_obj.modifiers:
                    if sm.type == "ARMATURE" and sm.object == arm:
                        mod.use_deform_preserve_volume = sm.use_deform_preserve_volume
                        break
        elif opts.bind_armature == "AUTO" and is_full:
            if existing is None or existing.object is None or existing.object == arm:
                arm_bound = _ensure_armature_modifier(obj, arm, prepared_source.source_obj)

    return {
        "bone_groups_written": groups_written,
        "vertices_written": int(np.count_nonzero(weighted)),
        "vertices_changed": len(touched_ids),
        "armature_bound": arm_bound,
        "preserved_groups": len(protected),
        "noop_empty_mask": False,
    }
