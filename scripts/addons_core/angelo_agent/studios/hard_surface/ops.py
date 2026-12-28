# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hard-Surface Quick-Stack: CAD Basepoint Snapping, Live Boolean Cutters, Modifier Jump & Node Preview."""

from __future__ import annotations

import json
import math
import time

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ..dcc_parity.spec import DCC_PARITY_SCHEMA

CUTTER_COLLECTION = "Angelo_Boolean_Cutters"
CUTTER_META_PROP = "angelo_cutter_meta_v1"
MOD_ISOLATE_PROP = "angelo_mod_isolate_backup_v1"
NODE_PREVIEW_ORIG_PROP = "angelo_node_preview_orig_v1"
_ALLOWED_DCC_KEYS = frozenset(DCC_PARITY_SCHEMA["properties"].keys())
_REGISTERED_PREVIEW_CB = None


def compute_top_level_roots(objects):
    """Filter ``objects`` to top-level roots only so parented children NEVER move twice during basepoint snap."""
    obj_ids = {id(o) for o in objects}
    roots = []
    for o in objects:
        cur = getattr(o, "parent", None)
        has_anc = False
        while cur is not None:
            if id(cur) in obj_ids:
                has_anc = True
                break
            cur = getattr(cur, "parent", None)
        if not has_anc:
            roots.append(o)
    return roots


def _is_mesh_manifold(me):
    import bmesh

    if me is None or len(me.polygons) == 0:
        return False
    bm = bmesh.new()
    bm.from_mesh(me)
    ok = len(bm.edges) > 0 and all(e.is_manifold for e in bm.edges)
    bm.free()
    return ok


def _ensure_cutter_collection(scene):
    import bpy

    col = bpy.data.collections.get(CUTTER_COLLECTION)
    if col is None:
        col = bpy.data.collections.new(CUTTER_COLLECTION)
        scene.collection.children.link(col)
    elif col.name not in scene.collection.children:
        try:
            scene.collection.children.link(col)
        except RuntimeError:
            pass
    return col


def _is_angelo_hs_modifier(mod):
    return mod.name.startswith(("Angelo_Bool_", "Angelo_Slice_")) or mod.name in {"Angelo_AutoBevel", "Angelo_WeightedNormal"}


def _order_angelo_hardsurface_modifiers(obj):
    """Position ONLY Angelo's own hard-surface modifiers (Bool -> AutoBevel -> WeightedNormal) without re-sorting user modifiers!"""
    if not hasattr(obj.modifiers, "move"):
        return
    # Keep all user modifiers in their exact relative slots; order Angelo's own Bool < AutoBevel < WeightedNormal among themselves!
    angelo_slots = [idx for idx, m in enumerate(obj.modifiers) if _is_angelo_hs_modifier(m)]
    if len(angelo_slots) < 2:
        return
    tier_map = {"BOOLEAN": 1, "BEVEL": 2, "WEIGHTED_NORMAL": 3}
    angelo_mods = [obj.modifiers[idx] for idx in angelo_slots]
    desired = sorted(
        [(tier_map.get(m.type, 1), rank, m.name) for rank, m in enumerate(angelo_mods)],
        key=lambda t: (t[0], t[1]),
    )
    for target_slot, (_tier, _rank, mname) in zip(angelo_slots, desired):
        cur_idx = next((i for i, m in enumerate(obj.modifiers) if m.name == mname), target_slot)
        if cur_idx != target_slot:
            obj.modifiers.move(cur_idx, target_slot)


def _has_cutter_dependency_cycle(host, cutter):
    """Return True if adding a Boolean from ``cutter`` onto ``host`` would create a dependency cycle."""
    # Check if host is an ancestor of cutter? Actually cutter parented to host is OK in Blender only if cutter doesn't reference host via modifier.
    # Check if cutter is an ancestor of host? Wait: if host depends on cutter's world matrix, and cutter depends on host's mesh/world -> cycle!
    cur = getattr(cutter, "parent", None)
    while cur is not None:
        if cur == host:
            return True
        cur = getattr(cur, "parent", None)
    for mod in getattr(cutter, "modifiers", ()):
        if getattr(mod, "object", None) == host:
            return True
    return False


def _find_output_socket(node, socket_id, socket_name):
    if socket_id:
        for sock in node.outputs:
            if getattr(sock, "identifier", "") == socket_id:
                return sock
    return node.outputs.get(socket_name or "")


def restore_all_node_previews(_dummy=None):
    """Restore any active temporary shader node preview back to its original Material Output link (save_pre/render_pre)."""
    try:
        import bpy
    except ImportError:
        return 0
    restored = 0
    for mat in bpy.data.materials:
        raw = mat.get(NODE_PREVIEW_ORIG_PROP)
        if not raw or not mat.node_tree:
            continue
        try:
            orig = json.loads(raw)
        except Exception:
            continue
        nt = mat.node_tree
        out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) or next(
            (n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None
        )
        if out_node is not None:
            surf_in = out_node.inputs.get("Surface")
            if surf_in is not None:
                for lk in list(surf_in.links):
                    nt.links.remove(lk)
                src_node = nt.nodes.get(orig.get("node", ""))
                if src_node is not None:
                    sock = _find_output_socket(src_node, orig.get("socket_id", ""), orig.get("socket", ""))
                    if sock is not None:
                        nt.links.new(sock, surf_in)
        viewer = nt.nodes.get("_Angelo_NodePreview_Viewer")
        if viewer is not None:
            nt.nodes.remove(viewer)
        del mat[NODE_PREVIEW_ORIG_PROP]
        restored += 1
    return restored


def _ensure_preview_restore_handlers():
    global _REGISTERED_PREVIEW_CB
    if _REGISTERED_PREVIEW_CB is not None:
        return
    try:
        import bpy
        persistent = getattr(bpy.app.handlers, "persistent", lambda fn: fn)
        cb = persistent(restore_all_node_previews)
        for slot_name in ("save_pre", "render_pre"):
            lst = getattr(bpy.app.handlers, slot_name, None)
            if lst is not None and cb not in lst:
                lst.append(cb)
        _REGISTERED_PREVIEW_CB = cb
    except Exception:
        pass


def unregister_preview_handlers():
    """Remove save_pre/render_pre handlers and restore any active temporary previews on add-on unload."""
    global _REGISTERED_PREVIEW_CB
    restore_all_node_previews()
    cb = _REGISTERED_PREVIEW_CB
    _REGISTERED_PREVIEW_CB = None
    if cb is None:
        return
    try:
        import bpy
        for slot_name in ("save_pre", "render_pre"):
            lst = getattr(bpy.app.handlers, slot_name, None)
            if lst is not None:
                while cb in lst:
                    lst.remove(cb)
    except Exception:
        pass


def _is_node_wrangler_enabled():
    try:
        import bpy
        addons = getattr(bpy.context.preferences, "addons", {})
        return any("node_wrangler" in k for k in addons.keys())
    except Exception:
        return False


def has_active_node_preview():
    try:
        import bpy
        return any(NODE_PREVIEW_ORIG_PROP in m for m in bpy.data.materials)
    except Exception:
        return False


def apply_hard_surface_op(context, op, p):
    """Dispatch the 7 Hard-Surface Quick-Stack operations integrated into ``dcc_parity_tools``."""
    import bpy
    from mathutils import Vector

    t0 = time.perf_counter()
    key_err = validate_allowed_keys(p, _ALLOWED_DCC_KEYS, "dcc_parity_tools")
    if key_err is not None:
        return key_err
    scene = context.scene

    if op == "MOVE_BY_BASEPOINT":
        src_pt = p.get("source_point")
        tgt_pt = p.get("target_point")
        if not src_pt or not tgt_pt:
            return make_error_receipt("dcc_parity_tools", "VALIDATION", "MOVE_BY_BASEPOINT requires source_point and target_point", field="source_point")
        offset = p.get("offset") or [0.0, 0.0, 0.0]
        delta = Vector((
            float(tgt_pt[0]) - float(src_pt[0]) + float(offset[0]),
            float(tgt_pt[1]) - float(src_pt[1]) + float(offset[1]),
            float(tgt_pt[2]) - float(src_pt[2]) + float(offset[2]),
        ))
        names = list(p.get("target_objects") or [])
        if not names and p.get("target_object"):
            names = [p["target_object"]]
        if names:
            objs = [scene.objects[n] for n in names if n in scene.objects]
        else:
            objs = list(getattr(context, "selected_objects", ()) or ())
            if not objs and getattr(context, "active_object", None) is not None:
                objs = [context.active_object]
        if not objs:
            return make_error_receipt("dcc_parity_tools", "NOT_FOUND", "No objects specified or selected for MOVE_BY_BASEPOINT", field="target_object")
        if getattr(context, "view_layer", None) is not None:
            context.view_layer.update()
        roots = compute_top_level_roots(objs)
        for o in roots:
            o.matrix_world.translation = o.matrix_world.translation + delta
        return make_measured_receipt(
            "dcc_parity_tools", op,
            measured={
                "delta_m": [round(float(v), 5) for v in delta],
                "moved_roots": [o.name for o in roots],
                "skipped_children": [o.name for o in objs if o not in roots],
            },
            changed=[{"name": o.name, "type": o.type} for o in roots],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CUTTER_LIST":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        cutters = []
        if obj is not None and obj.type == "MESH":
            for mod in obj.modifiers:
                if mod.type == "BOOLEAN" and mod.object is not None:
                    cutters.append({
                        "modifier": mod.name,
                        "cutter": mod.object.name,
                        "boolean_op": str(mod.operation),
                        "solver": str(mod.solver),
                        "visible": not mod.object.hide_get(),
                        "enabled": bool(mod.show_viewport),
                    })
        return make_measured_receipt(
            "dcc_parity_tools", op,
            measured={"target": obj.name if obj else None, "cutters": cutters, "cutter_count": len(cutters)},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CUTTER_ADD":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        cname = p.get("cutter")
        cutter = scene.objects.get(cname) if cname else None
        if obj is None or obj.type != "MESH":
            return make_error_receipt("dcc_parity_tools", "MISSING_MESH", "CUTTER_ADD requires a target MESH object", field="target_object")
        if cutter is None or cutter.type != "MESH" or cutter == obj:
            return make_error_receipt("dcc_parity_tools", "MISSING_MESH", "CUTTER_ADD requires a distinct cutter MESH object", field="cutter")
        if _has_cutter_dependency_cycle(obj, cutter):
            return make_error_receipt(
                "dcc_parity_tools", "DEPENDENCY_CYCLE",
                f"Cannot use '{cutter.name}' as Boolean cutter on '{obj.name}' (cyclic parent/modifier dependency).",
                field="cutter",
            )

        mode = str(p.get("cutter_mode") or "DIFFERENCE").upper()
        # Snapshot cutter's original collections & display state before managing it
        orig_meta = {}
        if CUTTER_META_PROP in cutter:
            try:
                orig_meta = json.loads(cutter[CUTTER_META_PROP])
            except Exception:
                orig_meta = {}
        if "orig_collections" not in orig_meta:
            orig_meta["orig_collections"] = [c.name for c in cutter.users_collection]
            orig_meta["orig_display_type"] = str(cutter.display_type)
            orig_meta["orig_hide_render"] = bool(cutter.hide_render)
        orig_meta["host"] = obj.name
        orig_meta["mode"] = mode

        ccol = _ensure_cutter_collection(scene)
        if cutter.name not in ccol.objects:
            ccol.objects.link(cutter)
        for col in list(cutter.users_collection):
            if col != ccol:
                col.objects.unlink(cutter)
        cutter.display_type = "WIRE"
        cutter.hide_render = True
        cutter[CUTTER_META_PROP] = json.dumps(orig_meta)

        # Clean up panel-seam Solidify when switching away from INSET_PANEL
        if mode != "INSET_PANEL" and "Angelo_PanelSeam" in cutter.modifiers:
            cutter.modifiers.remove(cutter.modifiers["Angelo_PanelSeam"])

        solver = "MANIFOLD" if (_is_mesh_manifold(obj.data) and _is_mesh_manifold(cutter.data)) else "EXACT"
        created_objs = []

        if mode == "SLICE":
            # Clone full object (preserving existing modifiers & materials!) for the INTERSECT half
            sl_obj = obj.copy()
            sl_obj.name = f"{obj.name}_Slice"
            sl_obj.data = obj.data.copy()
            sl_obj.data.name = f"{sl_obj.name}_Mesh"
            scene.collection.objects.link(sl_obj)
            m_int = sl_obj.modifiers.new(f"Angelo_Slice_{cutter.name}", "BOOLEAN")
            m_int.operation = "INTERSECT"
            m_int.object = cutter
            m_int.solver = solver
            created_objs.append(sl_obj.name)
            bool_op = "DIFFERENCE"
        elif mode == "INSET_PANEL":
            sol = cutter.modifiers.get("Angelo_PanelSeam") or cutter.modifiers.new("Angelo_PanelSeam", "SOLIDIFY")
            sol.thickness = max(0.0005, float(p.get("bevel_width", 0.01)))
            bool_op = "DIFFERENCE"
        else:
            bool_op = mode if mode in {"DIFFERENCE", "UNION", "INTERSECT"} else "DIFFERENCE"

        bm_mod = obj.modifiers.new(f"Angelo_Bool_{cutter.name}", "BOOLEAN")
        bm_mod.operation = bool_op
        bm_mod.object = cutter
        bm_mod.solver = solver

        if bool(p.get("auto_bevel", True)):
            bev = next((m for m in obj.modifiers if m.type == "BEVEL" and m.name == "Angelo_AutoBevel"), None)
            if bev is None:
                bev = obj.modifiers.new("Angelo_AutoBevel", "BEVEL")
            bev.width = max(0.0002, float(p.get("bevel_width", 0.01)))
            bev.segments = max(1, min(8, int(p.get("bevel_segments", 2))))
            bev.limit_method = "ANGLE"
            bev.angle_limit = math.radians(30.0)
            bev.harden_normals = False
            wn = next((m for m in obj.modifiers if m.type == "WEIGHTED_NORMAL" and m.name == "Angelo_WeightedNormal"), None)
            if wn is None:
                wn = obj.modifiers.new("Angelo_WeightedNormal", "WEIGHTED_NORMAL")
            wn.keep_sharp = True

        _order_angelo_hardsurface_modifiers(obj)
        return make_measured_receipt(
            "dcc_parity_tools", op,
            measured={
                "target": obj.name, "cutter": cutter.name, "mode": mode, "solver": solver,
                "modifier": bm_mod.name, "cutter_collection": CUTTER_COLLECTION,
                "created_slices": created_objs,
                "modifier_order": [m.name for m in obj.modifiers],
            },
            changed=[{"name": obj.name, "type": "MESH"}, {"name": cutter.name, "type": "MESH"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CUTTER_SET":
        cname = p.get("cutter")
        cutter = scene.objects.get(cname) if cname else None
        if cutter is None:
            return make_error_receipt("dcc_parity_tools", "NOT_FOUND", "Cutter object not found", field="cutter")
        vis = bool(p.get("enabled", True))
        cutter.hide_set(not vis)
        return make_measured_receipt(
            "dcc_parity_tools", op,
            measured={"cutter": cutter.name, "visible": vis},
            changed=[{"name": cutter.name, "type": cutter.type}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CUTTER_APPLY":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        if obj is None or obj.type != "MESH":
            return make_error_receipt("dcc_parity_tools", "MISSING_MESH", "Target mesh not found", field="target_object")
        if getattr(obj, "mode", "OBJECT") == "EDIT":
            return make_error_receipt("dcc_parity_tools", "INVALID_MODE", f"Object '{obj.name}' is in Edit Mode; switch to Object Mode first.", field="target_object")
        if obj.data.shape_keys and len(obj.data.shape_keys.key_blocks) > 0:
            return make_error_receipt(
                "dcc_parity_tools", "VALIDATION",
                f"Object '{obj.name}' has shape keys; use APPLY_MODIFIERS_KEEP_SHAPE_KEYS to preserve them safely.",
                field="target_object",
            )

        # Apply ONLY the managed Boolean modifier(s) (or requested cutter/modifier), preserving Subsurf/Armature/Mirror/Nodes!
        req_mod = p.get("modifier_name")
        req_cutter = p.get("cutter")
        if req_mod:
            target_mods = [m for m in obj.modifiers if m.name == req_mod]
        elif req_cutter:
            target_mods = [m for m in obj.modifiers if m.type == "BOOLEAN" and getattr(m, "object", None) and m.object.name == req_cutter]
        else:
            target_mods = [m for m in obj.modifiers if m.type == "BOOLEAN" and m.name.startswith(("Angelo_Bool_", "Angelo_Slice_"))]
            if not target_mods:
                target_mods = [m for m in obj.modifiers if m.type == "BOOLEAN"]
        if not target_mods:
            return make_error_receipt("dcc_parity_tools", "NOT_FOUND", f"No Boolean cutter modifiers found to apply on '{obj.name}'", field="target_object")

        target_names = {m.name for m in target_mods}
        applied_names = [m.name for m in target_mods]
        temp_muted = []
        for m in obj.modifiers:
            if m.name not in target_names and m.show_viewport:
                temp_muted.append(m)
                m.show_viewport = False
        try:
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            baked_me = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        finally:
            for m in temp_muted:
                m.show_viewport = True

        old_me = obj.data
        obj.data = baked_me
        if obj.data != baked_me:
            bpy.data.meshes.remove(baked_me)
            return make_error_receipt("dcc_parity_tools", "INVALID_MODE", f"Could not swap mesh data on '{obj.name}'.")
        for m in list(target_mods):
            if m.name in obj.modifiers:
                obj.modifiers.remove(m)
        if old_me.users == 0:
            bpy.data.meshes.remove(old_me)

        return make_measured_receipt(
            "dcc_parity_tools", op,
            measured={
                "target": obj.name,
                "applied_modifiers": applied_names,
                "preserved_modifiers": [m.name for m in obj.modifiers],
                "verts": len(baked_me.vertices),
                "faces": len(baked_me.polygons),
            },
            changed=[{"name": obj.name, "type": "MESH"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "MODIFIER_MOVE":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        if obj is None:
            return make_error_receipt("dcc_parity_tools", "NOT_FOUND", "Target object not found", field="target_object")
        direction = str(p.get("modifier_move") or "TOP").upper()
        mname = p.get("modifier_name")
        if direction == "UNISOLATE":
            raw_bak = obj.get(MOD_ISOLATE_PROP)
            if isinstance(raw_bak, str) and raw_bak.startswith("{"):
                bak = json.loads(raw_bak)
                for m in obj.modifiers:
                    if m.name in bak:
                        m.show_viewport = bool(bak[m.name])
                del obj[MOD_ISOLATE_PROP]
            else:
                for m in obj.modifiers:
                    m.show_viewport = True
            return make_measured_receipt(
                "dcc_parity_tools", op,
                measured={"target": obj.name, "modifier": mname, "action": direction, "modifier_order": [m.name for m in obj.modifiers]},
                changed=[{"name": obj.name, "type": obj.type}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if not mname or mname not in obj.modifiers:
            return make_error_receipt("dcc_parity_tools", "NOT_FOUND", f"Modifier {mname!r} not found on '{obj.name}'", field="modifier_name")
        cur_idx = next(i for i, m in enumerate(obj.modifiers) if m.name == mname)
        n = len(obj.modifiers)
        if direction == "TOP":
            obj.modifiers.move(cur_idx, 0)
        elif direction == "BOTTOM":
            obj.modifiers.move(cur_idx, n - 1)
        elif direction == "UP" and cur_idx > 0:
            obj.modifiers.move(cur_idx, cur_idx - 1)
        elif direction == "DOWN" and cur_idx < n - 1:
            obj.modifiers.move(cur_idx, cur_idx + 1)
        elif direction == "ISOLATE":
            if MOD_ISOLATE_PROP not in obj:
                obj[MOD_ISOLATE_PROP] = json.dumps({m.name: bool(m.show_viewport) for m in obj.modifiers})
            for m in obj.modifiers:
                m.show_viewport = (m.name == mname)
        return make_measured_receipt(
            "dcc_parity_tools", op,
            measured={"target": obj.name, "modifier": mname, "action": direction, "modifier_order": [m.name for m in obj.modifiers]},
            changed=[{"name": obj.name, "type": obj.type}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "NODE_PREVIEW":
        _ensure_preview_restore_handlers()
        if not bool(p.get("enabled", True)):
            n_restored = restore_all_node_previews()
            return make_measured_receipt(
                "dcc_parity_tools", op,
                measured={"preview_active": False, "restored_materials": n_restored},
                scene_changed=bool(n_restored), undo_steps=1 if n_restored else 0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if _is_node_wrangler_enabled() and not bool(p.get("force_preview", False)):
            return make_measured_receipt(
                "dcc_parity_tools", op,
                measured={"preview_active": False, "passed_through_to": "node_wrangler"},
                warnings=[{"code": "NODE_WRANGLER_ACTIVE", "hint": "Node Wrangler is enabled; pass force_preview=True to override."}],
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        mname = p.get("material_name")
        mat = bpy.data.materials.get(mname) if mname else None
        if mat is None:
            act = getattr(context, "active_object", None)
            if act is not None and getattr(act, "active_material", None) is not None:
                mat = act.active_material
        if mat is None or not mat.node_tree:
            return make_error_receipt("dcc_parity_tools", "NOT_FOUND", "No node-based material found for NODE_PREVIEW", field="material_name")
        if getattr(mat, "library", None) is not None or getattr(mat, "override_library", None) is not None:
            return make_error_receipt("dcc_parity_tools", "READ_ONLY", f"Material '{mat.name}' is linked/overridden and cannot be modified for preview.", field="material_name")

        nt = mat.node_tree
        out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) or next(
            (n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None
        )
        if out_node is None:
            return make_error_receipt("dcc_parity_tools", "VALIDATION", f"Material '{mat.name}' has no Material Output node")
        node_name = p.get("node_name")
        target_node = nt.nodes.get(node_name) if node_name else next((n for n in nt.nodes if n.type != "OUTPUT_MATERIAL"), None)
        if target_node is None or not target_node.outputs:
            return make_error_receipt("dcc_parity_tools", "NOT_FOUND", f"Shader node {node_name!r} not found or has no outputs", field="node_name")

        surf_in = out_node.inputs["Surface"]
        if NODE_PREVIEW_ORIG_PROP not in mat:
            orig_rec = {}
            if surf_in.is_linked:
                lk = surf_in.links[0]
                orig_rec = {
                    "node": lk.from_node.name,
                    "socket_id": getattr(lk.from_socket, "identifier", ""),
                    "socket": lk.from_socket.name,
                }
            mat[NODE_PREVIEW_ORIG_PROP] = json.dumps(orig_rec)

        sock_idx = max(0, min(len(target_node.outputs) - 1, int(p.get("socket_index", 0))))
        out_sock = target_node.outputs[sock_idx]
        for lk in list(surf_in.links):
            nt.links.remove(lk)
        if out_sock.type == "SHADER":
            nt.links.new(out_sock, surf_in)
        else:
            viewer = nt.nodes.get("_Angelo_NodePreview_Viewer") or nt.nodes.new("ShaderNodeEmission")
            viewer.name = "_Angelo_NodePreview_Viewer"
            nt.links.new(out_sock, viewer.inputs["Color"])
            nt.links.new(viewer.outputs["Emission"], surf_in)

        return make_measured_receipt(
            "dcc_parity_tools", op,
            measured={
                "preview_active": True, "material": mat.name,
                "node": target_node.name,
                "socket": out_sock.name,
                "socket_id": getattr(out_sock, "identifier", out_sock.name),
                "auto_restore_on_save_render": True,
            },
            changed=[{"name": mat.name, "type": "MATERIAL"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("dcc_parity_tools", "UNSUPPORTED_OP", f"Unknown hard-surface op: {op}", field="operation")
