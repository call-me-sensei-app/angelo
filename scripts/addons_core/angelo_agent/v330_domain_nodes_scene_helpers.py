# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared staging helpers for Angelo v3.3.0 Nodes, Shading, Images, Attributes & GP kernels."""

import math
import bpy

from . import node_edit_spec, rna_rules, stage_names
from .program_object_clones import MATERIAL_SOURCE
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path


def gn_entry(mod, sid):
    imap = getattr(getattr(mod, "properties", None), "inputs", None)
    if imap is None:
        return None
    ent = getattr(imap, sid, None)
    if ent is not None:
        return ent
    try:
        return imap[sid] if sid in imap else None
    except Exception:
        return None


def gn_set(entry, field, value):
    if isinstance(entry, dict):
        entry[field] = value
    elif hasattr(entry, field):
        setattr(entry, field, value)
    else:
        entry[field] = value


def gn_socket_id(mod, key):
    if gn_entry(mod, key) is not None:
        return key
    tree = getattr(mod, "node_group", None)
    for it in (tree.interface.items_tree if tree and hasattr(tree, "interface") else ()):
        if getattr(it, "in_out", None) == "INPUT" and (it.name == key or it.identifier == key):
            return it.identifier
    raise RefusalError(f"Geometry Nodes modifier '{mod.name}' has no input '{key}'", code="VALIDATION")


def mark_staged_tree_edited(block):
    """Clear MATERIAL_SOURCE and mark node_edit_spec.EDITED so commit retains the patched tree."""
    if block is None:
        return False
    if MATERIAL_SOURCE in block.keys():
        src_uid = int(block[MATERIAL_SOURCE])
        del block[MATERIAL_SOURCE]
        block[node_edit_spec.EDITED] = src_uid
        block[node_edit_spec.MODE] = "ASSIGN"
        return True
    return node_edit_spec.is_edited(block)


def resolve_patch_tree(context, obj, p, *, layout_only=False):
    dom = p["domain"]
    if dom == "COMPOSITOR":
        want_ng = p.get("node_group")
        seeded = context.extras.get("v330_compositor_seeded") or []
        active_idx = int(context.extras.get("v330_compositor_active_index", 0) or 0)
        picked = None
        if seeded:
            if want_ng:
                picked = next((e for e in seeded if e["orig_name"] == want_ng or e["name"] == want_ng), None)
            elif 0 <= active_idx < len(seeded):
                picked = seeded[active_idx]
            else:
                picked = seeded[0]
        if picked is not None:
            tree = picked["tree"]
            context.extras["v330_compositor"] = {"tree": tree, "effect_index": picked["index"], "effect_name": picked["name"]}
            return tree, False
        from . import compositor_stack
        existing_groups = compositor_stack.groups(context.scene)
        tree = next((g for g in existing_groups if not want_ng or g.name == want_ng), None)
        if tree is None:
            if layout_only:
                raise RefusalError("No existing compositor node tree found to arrange", code="VALIDATION")
            tree = context.track_id(bpy.data.node_groups.new(name=want_ng or "AngeloCompositor", type="CompositorNodeTree"))
        elif tree not in context.owned_ids:
            tree = context.track_id(tree.copy())
        context.extras["v330_compositor"] = {"tree": tree, "effect_index": None, "effect_name": want_ng or ""}
        return tree, False
    if dom == "WORLD":
        w = context.scene.world
        if w is None:
            if layout_only:
                raise RefusalError("No existing World node tree found to arrange", code="VALIDATION")
            w = context.track_id(bpy.data.worlds.new(name="AngeloWorld"))
            context.scene.world = w
        elif w not in context.owned_ids:
            w = context.track_id(w.copy())
            context.scene.world = w
        if getattr(w, "node_tree", None) is None:
            if layout_only:
                raise RefusalError("World has no editable node tree to arrange", code="VALIDATION")
            w.use_nodes = True
        if w.node_tree is not None:
            context.owned_ids.add(w.node_tree)
        return w.node_tree, mark_staged_tree_edited(w)
    if dom == "LIGHT":
        if obj is None or obj.type != "LIGHT":
            raise RefusalError("LIGHT patch requires a LIGHT object", code="VALIDATION")
        context.require_private(obj.data)
        if getattr(obj.data, "node_tree", None) is None:
            if layout_only:
                raise RefusalError("Light has no editable node tree to arrange", code="VALIDATION")
            obj.data.use_nodes = True
        if obj.data.node_tree is not None:
            context.owned_ids.add(obj.data.node_tree)
        return obj.data.node_tree, False
    if dom == "GEOMETRY":
        if obj is None:
            raise RefusalError("GEOMETRY patch requires a staged target object", code="VALIDATION")
        mod = obj.modifiers.get(p["modifier"]) if p.get("modifier") else next((m for m in obj.modifiers if m.type == "NODES"), None)
        if mod is None:
            if layout_only:
                raise RefusalError("No existing Geometry Nodes modifier found to arrange", code="VALIDATION")
            mod = obj.modifiers.new(name=p.get("modifier") or "GeometryNodes", type="NODES")
        ng = mod.node_group
        if ng is None:
            if layout_only:
                raise RefusalError("Geometry Nodes modifier has no node group to arrange", code="VALIDATION")
            src_ng = bpy.data.node_groups.get(p["node_group"]) if p.get("node_group") else None
            ng = (src_ng if src_ng in context.owned_ids else context.track_id(src_ng.copy())) if src_ng is not None else context.track_id(bpy.data.node_groups.new(name=p.get("node_group") or f"{obj.name}_GN", type="GeometryNodeTree"))
            mod.node_group = ng
        elif ng not in context.owned_ids:
            src_uid = int(ng.session_uid)
            ng = context.track_id(ng.copy())
            ng[MATERIAL_SOURCE] = src_uid
            mod.node_group = ng
        return ng, mark_staged_tree_edited(ng)
    if obj is None:
        raise RefusalError("MATERIAL patch requires a staged target object", code="VALIDATION")
    mat, want = None, p.get("material")
    if want:
        for sl in getattr(obj, "material_slots", ()):
            if sl.material is not None and (sl.material.name == want or stage_names.public(context.extras, sl.material.name) == want):
                mat = sl.material
                break
        if mat is None and want in bpy.data.materials:
            src_m = bpy.data.materials[want]
            mat = src_m if src_m in context.owned_ids else context.track_id(src_m.copy())
            if not layout_only and hasattr(obj.data, "materials"):
                obj.data.materials.append(mat)
    else:
        mat = obj.active_material
    if mat is None:
        if layout_only:
            raise RefusalError("No existing material node tree found to arrange", code="VALIDATION")
        mat = context.track_id(bpy.data.materials.new(name=want or "AngeloMat"))
        if hasattr(obj.data, "materials"):
            obj.data.materials.append(mat)
    elif mat not in context.owned_ids:
        src_uid = int(mat.session_uid)
        clone = context.track_id(mat.copy())
        clone[MATERIAL_SOURCE] = src_uid
        for sl in obj.material_slots:
            if sl.material == mat:
                sl.material = clone
        mat = clone
    if getattr(mat, "node_tree", None) is None:
        if layout_only:
            raise RefusalError("Material has no editable node tree to arrange", code="VALIDATION")
        mat.use_nodes = True
    if mat.node_tree is not None:
        context.owned_ids.add(mat.node_tree)
    return mat.node_tree, mark_staged_tree_edited(mat)


def check_patch_socket(sock):
    if getattr(sock, "type", "") != "STRING":
        return
    if getattr(sock, "subtype", "NONE") in rna_rules.FILE_SUBTYPES:
        raise RefusalError(f"Refusing file-path socket '{sock.identifier}'", code="UNSUPPORTED")
    bl_rna = getattr(sock, "bl_rna", None)
    dv = bl_rna.properties.get("default_value") if bl_rna is not None else None
    if dv is not None and getattr(dv, "subtype", "NONE") in rna_rules.FILE_SUBTYPES:
        raise RefusalError(f"Refusing file-path socket '{sock.identifier}'", code="UNSUPPORTED")
    if "filepath" in getattr(sock, "bl_idname", "").lower():
        raise RefusalError(f"Refusing file-path socket '{sock.identifier}'", code="UNSUPPORTED")
    ident = str(getattr(sock, "identifier", "") or "").strip().lower().replace(" ", "_")
    try:
        rna_rules.screen_path(ident, struct="NODE")
    except rna_rules.PropertyPathError as exc:
        raise RefusalError(str(exc), code="UNSUPPORTED") from exc


def load_or_find_image(context, ref, colorspace="sRGB"):
    img = bpy.data.images.get(ref)
    if img is None:
        safe = require_read_path(ref, forbid_symlinks=True)
        if not safe.is_file():
            raise RefusalError(f"Image '{ref}' not found at '{safe}'", code="VALIDATION")
        pre_uids = {int(i.session_uid) for i in bpy.data.images}
        img = bpy.data.images.load(str(safe), check_existing=True)
        if int(img.session_uid) not in pre_uids:
            context.track_id(img)
            context.extras.setdefault("v330_keep_images", []).append(int(img.session_uid))
            try:
                img.colorspace_settings.name = colorspace
            except (AttributeError, TypeError, ValueError):
                pass
    return img


def write_attr(item, dtype, val, ca, cb):
    if dtype in ("FLOAT_COLOR", "BYTE_COLOR"):
        item.color = val if isinstance(val, list) else [ca[c] + (cb[c] - ca[c]) * max(0.0, min(1.0, float(val))) for c in range(4)]
    elif dtype == "FLOAT_VECTOR":
        item.vector = val if isinstance(val, list) else [float(val)] * 3
    elif dtype == "INT":
        item.value = int(round(val))
    elif dtype == "BOOLEAN":
        item.value = bool(val > 0.5) if isinstance(val, (int, float)) else bool(val)
    else:
        item.value = float(val)


def domain_vids(mesh, dom, i):
    if dom == "POINT": return (i,) if i < len(mesh.vertices) else ()
    if dom == "CORNER": return (mesh.loops[i].vertex_index,) if i < len(mesh.loops) else ()
    if dom == "EDGE": return tuple(mesh.edges[i].vertices) if i < len(mesh.edges) else ()
    if dom == "FACE": return tuple(mesh.polygons[i].vertices) if i < len(mesh.polygons) else ()
    return ()


def shape_points(p):
    sh, c, seg = p["shape"], p["center"], int(p["segments"])
    if sh == "LINE": return p["points"][:2] if len(p["points"]) >= 2 else [c, [c[0] + p["size"][0], c[1], c[2]]]
    if sh == "BOX":
        hw, hh = 0.5 * p["size"][0], 0.5 * p["size"][1]
        return [[c[0] - hw, c[1] - hh, c[2]], [c[0] + hw, c[1] - hh, c[2]], [c[0] + hw, c[1] + hh, c[2]], [c[0] - hw, c[1] + hh, c[2]]]
    if sh == "CIRCLE": return [[c[0] + p["radius"] * math.cos(2 * math.pi * i / seg), c[1] + p["radius"] * math.sin(2 * math.pi * i / seg), c[2]] for i in range(seg)]
    if sh == "ARC":
        a0, a1 = math.radians(p["start_angle_deg"]), math.radians(p["end_angle_deg"])
        return [[c[0] + p["radius"] * math.cos(a0 + (a1 - a0) * i / seg), c[1] + p["radius"] * math.sin(a0 + (a1 - a0) * i / seg), c[2]] for i in range(seg + 1)]
    return p["points"] if len(p["points"]) >= 2 else [c, [c[0] + 1.0, c[1], c[2]]]


_PBR_VALUE_KEYS = frozenset({
    "base_color", "metallic", "roughness", "alpha", "emission", "normal", "displacement", "mapping",
})


def _find_local_material(bpy_mod, mat_name):
    mats = getattr(getattr(bpy_mod, "data", None), "materials", None)
    if mats is None:
        return None
    if isinstance(mats, dict):
        cand = mats.get(mat_name)
        return cand if (cand is not None and getattr(cand, "library", None) is None) else None
    for m in mats:
        if getattr(m, "name", None) == mat_name and getattr(m, "library", None) is None:
            return m
    return None


def resolve_existing_pbr_material(bpy_mod, obj, p, *, context=None, target=None):
    """Guard ``material_pbr_setup`` against silent ``.001`` local material collisions; returns reused material or None."""
    mat_name = p["material_name"]
    on_exists = str(p.get("on_exists") or "ERROR").upper()
    existing = _find_local_material(bpy_mod, mat_name)
    if existing is None or mat_name == "AngeloPBR" or on_exists == "RENAME":
        return None
    if on_exists == "ERROR":
        raise RefusalError(
            f"Material {mat_name!r} already exists; pass on_exists='REUSE' to assign it, "
            "'RENAME' to create a numbered copy, or edit via material_principled/node_graph_patch.",
            code="VALIDATION",
        )
    if str(existing.name).startswith("__angelo_"):
        raise RefusalError(f"Material {mat_name!r} is private and cannot be reused", code="UNSUPPORTED")
    supplied_pbr = sorted(k for k in _PBR_VALUE_KEYS if p.get(k) is not None)
    if supplied_pbr:
        raise RefusalError(
            f"on_exists='REUSE' assigns existing material {mat_name!r} unchanged and cannot accept PBR value overrides "
            f"({', '.join(supplied_pbr)}); omit those fields to reuse as-is, or edit via material_principled/node_graph_patch.",
            code="VALIDATION",
        )
    if not hasattr(getattr(obj, "data", None), "materials"):
        raise RefusalError(f"Target '{getattr(obj, 'name', obj)}' has no material slots", code="VALIDATION")
    chosen = existing
    if context is not None and hasattr(context, "owned_ids"):
        from . import action_materials
        chosen = action_materials._find(context, obj, {"material": mat_name, "source": None}, target)
        if chosen not in context.owned_ids:
            raise RefusalError(f"Material {mat_name!r} is not a staged copy in this program", code="UNSUPPORTED")
    idx = p.get("slot_index")
    if idx is not None and 0 <= idx < len(obj.data.materials):
        obj.data.materials[idx] = chosen
    elif chosen not in list(obj.data.materials):
        obj.data.materials.append(chosen)
    return chosen
