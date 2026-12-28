# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``material_manager_ops`` (Visual Material Manager, Consolidate, Purge, View Modes)."""

from __future__ import annotations

import json
import time
import numpy as np

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .signature import compute_material_signature, plan_duplicate_consolidation
from .spec import MATERIAL_MANAGER_SCHEMA

VIEW_PREV_PROP = "angelo_mat_view_prev_v2"
TEXEL_IMG_NAME = "Angelo_TexelChecker_1024"
TEXEL_NODE_NAME = "_Angelo_Texel_Preview_Img"
TEXEL_PREV_NODE_PROP = "angelo_texel_prev_active_node_v1"
_ALLOWED_MAT_MGR_KEYS = frozenset(MATERIAL_MANAGER_SCHEMA["properties"].keys())


def _material_swatch_rgba(mat):
    if mat and mat.node_tree:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None and "Base Color" in bsdf.inputs:
            c = bsdf.inputs["Base Color"].default_value
            return [round(float(c[i]), 4) for i in range(4)]
    c = getattr(mat, "diffuse_color", (0.8, 0.8, 0.8, 1.0))
    return [round(float(c[i]), 4) for i in range(4)]


def _walk_geonodes_tree(ng, visited, used_mats):
    """Recursively collect referenced Material names and detect dynamic SET_MATERIAL_INDEX usage."""
    if ng is None:
        return False
    tid = ng.as_pointer() if hasattr(ng, "as_pointer") else id(ng)
    if tid in visited:
        return False
    visited.add(tid)
    uses_dynamic_index = False
    for node in getattr(ng, "nodes", ()):
        if getattr(node, "type", "") == "SET_MATERIAL_INDEX":
            uses_dynamic_index = True
        for inp in getattr(node, "inputs", ()):
            dv = getattr(inp, "default_value", None)
            if getattr(dv, "bl_rna", None) and dv.bl_rna.identifier == "Material":
                used_mats.add(dv.name)
        sub_tree = getattr(node, "node_tree", None)
        if sub_tree is not None and getattr(node, "type", "") == "GROUP":
            if _walk_geonodes_tree(sub_tree, visited, used_mats):
                uses_dynamic_index = True
    return uses_dynamic_index


def _geonodes_referenced_materials(obj):
    """Return ``(used_material_names, uses_dynamic_material_index)`` across all Geometry Nodes on ``obj``."""
    used = set()
    dynamic_idx = False
    visited = set()
    for mod in getattr(obj, "modifiers", ()):
        if mod.type != "NODES":
            continue
        for k in mod.keys():
            val = mod[k]
            if getattr(val, "bl_rna", None) and val.bl_rna.identifier == "Material":
                used.add(val.name)
        ng = getattr(mod, "node_group", None)
        if ng is not None and _walk_geonodes_tree(ng, visited, used):
            dynamic_idx = True
    return used, dynamic_idx


def _iter_view3d_spaces():
    import bpy

    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for win in wm.windows:
        scr = getattr(win, "screen", None)
        if scr is None:
            continue
        for area in scr.areas:
            if area.type == "VIEW_3D":
                for sp in area.spaces:
                    if sp.type == "VIEW_3D":
                        yield sp


def _enable_texel_checker_preview(bpy):
    """Attach an UNLINKED active UV_GRID Image node on scene materials so Solid+TEXTURE shows texel density render-safely."""
    img = bpy.data.images.get(TEXEL_IMG_NAME)
    if img is None:
        img = bpy.data.images.new(TEXEL_IMG_NAME, width=1024, height=1024, alpha=False)
        img.generated_type = "UV_GRID"
    for mat in bpy.data.materials:
        if getattr(mat, "library", None) is not None or not mat.node_tree:
            continue
        nt = mat.node_tree
        if TEXEL_PREV_NODE_PROP not in mat:
            prev_act = nt.nodes.active.name if nt.nodes.active is not None else ""
            mat[TEXEL_PREV_NODE_PROP] = prev_act
        tnode = nt.nodes.get(TEXEL_NODE_NAME) or nt.nodes.new("ShaderNodeTexImage")
        tnode.name = TEXEL_NODE_NAME
        tnode.image = img
        tnode.location = (-800.0, 400.0)
        nt.nodes.active = tnode


def _disable_texel_checker_preview(bpy):
    """Remove temporary unlinked UV_GRID preview nodes and restore every material's original active node."""
    for mat in bpy.data.materials:
        if TEXEL_PREV_NODE_PROP not in mat:
            continue
        prev_name = str(mat.get(TEXEL_PREV_NODE_PROP) or "")
        nt = getattr(mat, "node_tree", None)
        if nt is not None:
            tnode = nt.nodes.get(TEXEL_NODE_NAME)
            if tnode is not None:
                nt.nodes.remove(tnode)
            if prev_name and prev_name in nt.nodes:
                nt.nodes.active = nt.nodes[prev_name]
        del mat[TEXEL_PREV_NODE_PROP]


def apply_material_manager_ops(context, operation):
    """Execute ``material_manager_ops`` live."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    key_err = validate_allowed_keys(p, _ALLOWED_MAT_MGR_KEYS, "material_manager_ops")
    if key_err is not None:
        return key_err
    op = str(p.get("operation") or "LIST").upper()
    scene = context.scene

    if op == "LIST":
        q = str(p.get("query") or "").strip().lower()
        mat_users = {}
        for o in scene.objects:
            if o.data is None or not hasattr(o.data, "materials"):
                continue
            for slot in getattr(o, "material_slots", ()):
                if slot.material is not None:
                    mat_users.setdefault(slot.material.name, []).append(o.name)
        rows = []
        for mat in sorted(bpy.data.materials, key=lambda m: m.name.lower()):
            if q and q not in mat.name.lower():
                continue
            sig, skip = compute_material_signature(mat)
            rows.append({
                "name": mat.name,
                "users": int(mat.users),
                "scene_objects": sorted(set(mat_users.get(mat.name, ()))),
                "swatch_rgba": _material_swatch_rgba(mat),
                "surface_render_method": str(getattr(mat, "surface_render_method", "DITHERED")),
                "signature": sig[:16] if sig else None,
                "skip_merge_reason": skip,
            })
        return make_measured_receipt(
            "material_manager_ops", op,
            measured={"materials": rows, "count": len(rows), "query": q or None},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "FIND_DUPLICATES":
        sel_list = list(p.get("materials") or [])
        sel_names = set(sel_list)
        only_num = bool(p.get("only_numbered_suffix", False))
        pool = [m for m in bpy.data.materials if not sel_names or m.name in sel_names]
        groups, skipped, plan_hash = plan_duplicate_consolidation(pool, only_numbered_suffix=only_num)
        next_op = {
            "kind": "material_manager_ops",
            "operation": "CONSOLIDATE",
            "plan_hash": plan_hash,
            "only_numbered_suffix": only_num,
        }
        if sel_list:
            next_op["materials"] = sel_list
        return make_measured_receipt(
            "material_manager_ops", op,
            measured={
                "groups": groups,
                "duplicate_count": sum(len(g["merge"]) for g in groups),
                "skipped": skipped,
                "plan_hash": plan_hash,
            },
            next_ops=[next_op] if groups else [],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CONSOLIDATE":
        sel_names = set(p.get("materials") or ())
        pool = [m for m in bpy.data.materials if not sel_names or m.name in sel_names]
        groups, skipped, live_hash = plan_duplicate_consolidation(
            pool, only_numbered_suffix=bool(p.get("only_numbered_suffix", False)),
        )
        req_hash = p.get("plan_hash")
        force_pairs = list(p.get("force_pairs") or [])
        if req_hash and req_hash != live_hash:
            return make_error_receipt(
                "material_manager_ops", "STALE_DEPENDENCY",
                f"Material graph changed since FIND_DUPLICATES (expected plan_hash={req_hash!r}, live={live_hash!r}); re-run FIND_DUPLICATES.",
                field="plan_hash",
            )
        if not req_hash and not force_pairs:
            return make_error_receipt(
                "material_manager_ops", "VALIDATION",
                f"CONSOLIDATE requires plan_hash from FIND_DUPLICATES (current live plan_hash={live_hash!r}) or explicit force_pairs.",
                field="plan_hash",
            )

        remapped = []
        # Strictly guard auto-group remapping behind verified req_hash so force_pairs NEVER merges unintended groups!
        if req_hash:
            for grp in groups:
                keep = bpy.data.materials.get(grp["keep"])
                if keep is None:
                    continue
                for dup_name in grp["merge"]:
                    dup = bpy.data.materials.get(dup_name)
                    if dup is not None and dup != keep:
                        dup.user_remap(keep)
                        remapped.append({"merged": dup_name, "into": keep.name, "reason": grp["reason"]})
                        if dup.users == 0 and not dup.use_fake_user:
                            bpy.data.materials.remove(dup)

        for pair in force_pairs:
            keep = bpy.data.materials.get(pair["keep"])
            dup = bpy.data.materials.get(pair["merge"])
            if keep is None or dup is None or keep == dup:
                continue
            if getattr(dup, "library", None) is not None or getattr(dup, "override_library", None) is not None:
                skipped.append({"material": dup.name, "reason": "linked_or_overridden"})
                continue
            dup_name = dup.name
            dup.user_remap(keep)
            remapped.append({"merged": dup_name, "into": keep.name, "reason": "explicit_force_pair"})
            if dup.users == 0 and not dup.use_fake_user:
                bpy.data.materials.remove(dup)

        return make_measured_receipt(
            "material_manager_ops", op,
            measured={"remapped": remapped, "merged_count": len(remapped), "skipped": skipped, "plan_hash": live_hash},
            changed=[{"name": r["into"], "type": "MATERIAL"} for r in remapped],
            scene_changed=bool(remapped), undo_steps=1 if remapped else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "PURGE_SLOTS":
        names = list(p.get("target_objects") or [])
        # Restrict strictly to MESH datablocks (never crash trying to read .polygons on CURVE/SURFACE/FONT!)
        if names:
            objs = [scene.objects[n] for n in names if n in scene.objects and o_is_mesh(scene.objects[n])]
        else:
            objs = [o for o in scene.objects if o_is_mesh(o)]

        mesh_to_objs = {}
        for o in scene.objects:
            if o_is_mesh(o):
                mesh_to_objs.setdefault(o.data.name, []).append(o)

        purged_total = 0
        details = []
        visited_meshes = set()
        for o in objs:
            me = o.data
            if me.name in visited_meshes or getattr(me, "library", None) is not None:
                continue
            visited_meshes.add(me.name)
            n_slots = len(me.materials)
            if n_slots == 0:
                continue

            # Collect used polygon indices via fast numpy get
            n_polys = len(me.polygons)
            orig_poly_idx = np.empty(n_polys, dtype=np.int32)
            if n_polys > 0:
                me.polygons.foreach_get("material_index", orig_poly_idx)
                used_indices = {int(i) for i in np.unique(orig_poly_idx) if 0 <= int(i) < n_slots}
            else:
                used_indices = set()

            # Protect slots referenced by Geometry Nodes (recursively) or OBJECT-linked overrides on ANY sharing object!
            gn_mats = set()
            protect_all = False
            for sharer in mesh_to_objs.get(me.name, (o,)):
                gm, dyn_idx = _geonodes_referenced_materials(sharer)
                gn_mats |= gm
                if dyn_idx:
                    protect_all = True
                for s_idx, slot in enumerate(getattr(sharer, "material_slots", ())):
                    if s_idx < n_slots and getattr(slot, "link", "DATA") == "OBJECT":
                        used_indices.add(s_idx)
            if protect_all:
                continue
            for idx, m in enumerate(me.materials):
                if m is not None and m.name in gn_mats:
                    used_indices.add(idx)

            unused = [i for i in range(n_slots) if i not in used_indices]
            if not unused:
                continue
            keep_old_indices = [i for i in range(n_slots) if i in used_indices]
            old_to_new = {old_i: new_i for new_i, old_i in enumerate(keep_old_indices)}
            new_mats = [me.materials[i] for i in keep_old_indices]

            # CRITICAL Blender 5.3 order: rebuild me.materials FIRST, THEN write remapped polygon material_index
            # (materials.clear() resets every polygon's material_index to 0!)
            me.materials.clear()
            for m in new_mats:
                me.materials.append(m)
            if n_polys > 0 and new_mats:
                remapped_idx = np.array([old_to_new.get(int(v), 0) for v in orig_poly_idx], dtype=np.int32)
                me.polygons.foreach_set("material_index", remapped_idx)
                me.update()

            purged_total += len(unused)
            details.append({"object": o.name, "mesh": me.name, "removed_slots": len(unused), "remaining_slots": len(new_mats)})

        return make_measured_receipt(
            "material_manager_ops", op,
            measured={"purged_slots": purged_total, "objects": details},
            changed=[{"name": d["object"], "type": "MESH"} for d in details],
            scene_changed=bool(purged_total), undo_steps=1 if purged_total else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ASSIGN":
        mname = p.get("material_name")
        mat = bpy.data.materials.get(mname) if mname else None
        if mat is None:
            return make_error_receipt("material_manager_ops", "NOT_FOUND", f"Material {mname!r} not found", field="material_name")
        names = list(p.get("target_objects") or [])
        if names:
            missing = [n for n in names if n not in scene.objects or not o_has_materials(scene.objects[n])]
            if missing:
                return make_error_receipt("material_manager_ops", "NOT_FOUND", f"Target object(s) not found or have no material slots: {missing}", field="target_objects")
            objs = [scene.objects[n] for n in names]
        else:
            objs = [o for o in getattr(context, "selected_objects", ()) if o_has_materials(o)]
            if not objs and getattr(context, "active_object", None) is not None and o_has_materials(context.active_object):
                objs = [context.active_object]
        if not objs:
            return make_error_receipt("material_manager_ops", "MISSING_MESH", "No target meshes specified or selected for ASSIGN", field="target_objects")
        for o in objs:
            if len(o.data.materials) == 0:
                o.data.materials.append(mat)
            else:
                slot_i = max(0, min(len(o.data.materials) - 1, int(getattr(o, "active_material_index", 0))))
                o.data.materials[slot_i] = mat
        return make_measured_receipt(
            "material_manager_ops", op,
            measured={"material": mat.name, "assigned_objects": [o.name for o in objs]},
            changed=[{"name": o.name, "type": o.type} for o in objs],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SELECT_USERS":
        mname = p.get("material_name")
        if not mname or mname not in bpy.data.materials:
            return make_error_receipt("material_manager_ops", "NOT_FOUND", f"Material {mname!r} not found", field="material_name")
        matched = []
        for o in scene.objects:
            uses = any(slot.material is not None and slot.material.name == mname for slot in getattr(o, "material_slots", ()))
            try:
                o.select_set(uses)
            except Exception:
                pass
            if uses:
                matched.append(o.name)
        return make_measured_receipt(
            "material_manager_ops", op,
            measured={"material": mname, "selected_objects": matched, "count": len(matched)},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"SET_VIEW", "CLEAR_VIEW"}:
        mode = "DEFAULT" if op == "CLEAR_VIEW" else str(p.get("view_mode") or "CLAY").upper()
        spaces = list(_iter_view3d_spaces())
        if mode == "DEFAULT":
            _disable_texel_checker_preview(bpy)
            raw_prev = scene.get(VIEW_PREV_PROP)
            prev_map = json.loads(raw_prev) if isinstance(raw_prev, str) and raw_prev.startswith("{") else {}
            default_fallback = {"type": "SOLID", "light": "STUDIO", "color_type": "MATERIAL", "single_color": [0.8, 0.8, 0.8], "show_wireframes": False}
            for sp in spaces:
                key = str(sp.as_pointer()) if hasattr(sp, "as_pointer") else "0"
                prev = prev_map.get(key) or prev_map.get("default") or default_fallback
                sh = sp.shading
                sh.type = prev.get("type", "SOLID")
                sh.light = prev.get("light", "STUDIO")
                sh.color_type = prev.get("color_type", "MATERIAL")
                if hasattr(sh, "single_color") and isinstance(prev.get("single_color"), list) and len(prev["single_color"]) == 3:
                    sh.single_color = tuple(float(v) for v in prev["single_color"])
                if hasattr(sp.overlay, "show_wireframes"):
                    sp.overlay.show_wireframes = bool(prev.get("show_wireframes", False))
            scene.pop(VIEW_PREV_PROP, None)
            scene.pop("angelo_mat_view_active", None)
            return make_measured_receipt(
                "material_manager_ops", op,
                measured={"view_mode": "DEFAULT", "spaces_updated": len(spaces), "render_safe": True},
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if VIEW_PREV_PROP not in scene:
            snap = {}
            for sp in spaces:
                key = str(sp.as_pointer()) if hasattr(sp, "as_pointer") else "0"
                sh = sp.shading
                scol = list(sh.single_color) if hasattr(sh, "single_color") else [0.8, 0.8, 0.8]
                snap[key] = {
                    "type": str(sh.type), "light": str(sh.light), "color_type": str(sh.color_type),
                    "single_color": [float(v) for v in scol],
                    "show_wireframes": bool(getattr(sp.overlay, "show_wireframes", False)),
                }
            if not snap:
                snap["default"] = {"type": "SOLID", "light": "STUDIO", "color_type": "MATERIAL", "single_color": [0.8, 0.8, 0.8], "show_wireframes": False}
            scene[VIEW_PREV_PROP] = json.dumps(snap)

        if mode == "TEXEL_DENSITY":
            _enable_texel_checker_preview(bpy)
        else:
            _disable_texel_checker_preview(bpy)

        for sp in spaces:
            sh = sp.shading
            if mode == "CLAY":
                sh.type = "SOLID"
                sh.light = "MATCAP"
                sh.color_type = "SINGLE"
                if hasattr(sh, "single_color"):
                    sh.single_color = (0.72, 0.70, 0.68)
                if hasattr(sp.overlay, "show_wireframes"):
                    sp.overlay.show_wireframes = False
            elif mode == "WIREFRAME":
                sh.type = "SOLID"
                if hasattr(sp.overlay, "show_wireframes"):
                    sp.overlay.show_wireframes = True
            elif mode == "TEXEL_DENSITY":
                sh.type = "SOLID"
                sh.color_type = "TEXTURE"
                if hasattr(sp.overlay, "show_wireframes"):
                    sp.overlay.show_wireframes = False
        scene["angelo_mat_view_active"] = mode
        return make_measured_receipt(
            "material_manager_ops", op,
            measured={"view_mode": mode, "spaces_updated": len(spaces), "render_safe": True},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("material_manager_ops", "UNSUPPORTED_OP", f"Unknown material_manager_ops op: {op}", field="operation")


def o_is_mesh(o):
    return o is not None and o.type == "MESH" and o.data is not None and hasattr(o.data, "materials")


def o_has_materials(o):
    return o is not None and o.type in {"MESH", "CURVE", "SURFACE", "FONT"} and o.data is not None and hasattr(o.data, "materials")
