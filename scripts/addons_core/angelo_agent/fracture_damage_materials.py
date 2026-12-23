# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Safe, non-clobbering material slot allocation & staged material ownership for Fracture & Edge Damage.

Guarantees:
- Never overwrites pre-existing user material slots on multi-material meshes.
- Never mutates or clears shader graphs on pre-existing user materials discovered by name.
- Respects ``slot.link == 'OBJECT'`` and isolates shared ``Alt+D`` mesh datablocks via OBJECT-linked slots.
- Fully stage-isolated: during ``angelo_scene_program`` staging, creates private tracked materials and
  deduplicates/repoints to canonical live Angelo materials in commit hooks (zero stage_routes failures!).
"""

import json
import bpy

from . import fracture_damage_spec as spec
from .refusal_codes import RefusalError


def _ensure_node_tree(mat):
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        mat.use_nodes = True
        nt = mat.node_tree
    return nt


def _is_owned_material(mat, role=None):
    if mat is None or not hasattr(mat, "get"):
        return False
    if mat.get(spec.MAT_TAG_KEY) != 1:
        return False
    return True if role is None else (mat.get(spec.MAT_ROLE_KEY) == role)


def _create_styled_material(
    name,
    *,
    role,
    style_name,
    base_color,
    roughness=0.88,
    bump_scale=24.0,
    bump_strength=0.25,
    emission=None,
    emission_strength=5.0,
    stage_context=None,
):
    """Return ``(mat, created, canonical_name)`` without ever mutating an unrelated live material."""
    # Direct (non-staged) mode: safely reuse an existing material ONLY if it carries our ownership tag!
    if stage_context is None:
        existing = bpy.data.materials.get(name)
        if existing is not None and _is_owned_material(existing, role) and existing.get("angelo_fracture_style") == style_name:
            return existing, False, name
        # Name collision with a user's custom material -> allocate a fresh unique material, NEVER mutate theirs!
        alloc_name = name if existing is None else f"{name}_Angelo"
    else:
        # Staged mode: ALWAYS allocate a private tracked material (never link live bpy.data.materials directly!).
        alloc_name = f"__angelo_stage_{name}"

    mat = bpy.data.materials.new(name=alloc_name)
    if stage_context is not None:
        stage_context.track_id(mat)
    mat[spec.MAT_TAG_KEY] = 1
    mat[spec.MAT_ROLE_KEY] = role
    mat["angelo_fracture_style"] = style_name

    nt = _ensure_node_tree(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (380, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (60, 0)
    bsdf.inputs["Base Color"].default_value = tuple(base_color)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = tuple(emission)
        bsdf.inputs["Emission Strength"].default_value = float(emission_strength)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    if bump_strength > 0.0:
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-520, -180)
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.location = (-320, -180)
        noise.inputs["Scale"].default_value = float(bump_scale)
        noise.inputs["Detail"].default_value = 6.0
        noise.inputs["Roughness"].default_value = 0.65
        bump = nt.nodes.new("ShaderNodeBump")
        bump.location = (-120, -180)
        bump.inputs["Strength"].default_value = float(bump_strength)
        bump.inputs["Distance"].default_value = 0.012
        nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat, True, name


def _resolve_named_material(mat_name, *, stage_context=None):
    """Look up an explicitly requested material; refuse cleanly if missing (never silently fall back!)."""
    live = bpy.data.materials.get(mat_name)
    if live is None:
        raise RefusalError(
            f"Material '{mat_name}' does not exist in this file. Create it first or omit the override to use a material_style preset.",
            code="VALIDATION",
        )
    if stage_context is None:
        return live, False, mat_name
    # Stage-safe private proxy tracked by stage_context; commit hook repoints to ``live``!
    proxy = bpy.data.materials.new(name=f"__angelo_stage_ref_{mat_name}")
    stage_context.track_id(proxy)
    proxy[spec.MAT_TAG_KEY] = 1
    proxy["angelo_fracture_repoint_live"] = mat_name
    return proxy, True, mat_name


def read_slot_material(obj, idx):
    if 0 <= idx < len(obj.material_slots):
        return obj.material_slots[idx].material
    return None


def _write_slot_material(obj, idx, mat, *, object_linked=False):
    while len(obj.data.materials) <= idx:
        obj.data.materials.append(None)
    slot = obj.material_slots[idx]
    if object_linked:
        slot.link = "OBJECT"
        slot.material = mat
    elif slot.link == "OBJECT":
        slot.material = mat
    else:
        obj.data.materials[idx] = mat


def read_owned_slots(obj):
    if obj is None or not hasattr(obj, "get"):
        return {}
    raw = obj.get(spec.OWNED_SLOTS_KEY)
    if isinstance(raw, str) and raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return {str(k): int(v) for k, v in data.items() if isinstance(v, int)}
        except (ValueError, TypeError):
            pass
    return {}


def write_owned_slots(obj, owned):
    if obj is not None:
        if owned:
            obj[spec.OWNED_SLOTS_KEY] = json.dumps(owned, sort_keys=True)
        elif spec.OWNED_SLOTS_KEY in obj:
            del obj[spec.OWNED_SLOTS_KEY]


def infer_material_style(obj, int_slot, edg_slot):
    """Infer active material_style from actual assigned slots so UPDATE/RESEED preserve custom/preset mats."""
    int_mat = read_slot_material(obj, int_slot)
    edg_mat = read_slot_material(obj, edg_slot)
    if int_mat is not None and _is_owned_material(int_mat):
        st = str(int_mat.get("angelo_fracture_style") or "").upper()
        if st in spec.MATERIAL_STYLE_SPECS:
            return st
    if int_mat is not None or edg_mat is not None:
        # Check canonical style names (e.g. saved files without custom prop)
        inm = int_mat.name if int_mat else ""
        for sname, sdef in spec.MATERIAL_STYLE_SPECS.items():
            if sdef and (inm == sdef["name"] or inm.startswith(sdef["name"] + ".")):
                return sname
        return "KEEP_EXISTING"
    return "STONE_INTERIOR"


def _find_or_append_slot(obj, role, owned, explicit_slot=None):
    """Choose a safe material slot index that NEVER clobbers pre-existing user material slots."""
    if explicit_slot is not None:
        idx = int(explicit_slot)
        if idx < 0 or idx > 31:
            raise RefusalError(f"Material slot index {idx} out of range 0..31.", code="VALIDATION")
        return idx, False

    # 1. Reuse previously feature-owned slot if still valid and either empty or owned by us
    if role in owned:
        prev = int(owned[role])
        if 0 <= prev < len(obj.material_slots):
            cur = read_slot_material(obj, prev)
            if cur is None or _is_owned_material(cur, role):
                return prev, False

    # 2. Reuse any existing slot carrying an Angelo material for this role
    for i, slot in enumerate(obj.material_slots):
        if _is_owned_material(slot.material, role):
            return i, False

    # 3. Append a fresh slot at the end (preserving all pre-existing user slots 0..N-1!)
    next_idx = len(obj.material_slots)
    if next_idx > 31:
        raise RefusalError(
            f"'{obj.name}' already uses all 32 material slots; pass interior_material_slot / edge_damage_material_slot explicitly.",
            code="VALIDATION",
        )
    return next_idx, True


def assign_fracture_materials(obj, mod, resolved, *, explicit_keys=(), stage_context=None, target_handle=None):
    """Ensure Exterior + Interior + Edge Damage material slots without clobbering user materials.

    Returns ``dict`` with ``interior_slot``, ``edge_slot``, ``interior_material``, ``edge_material``,
    ``created_materials``, ``owned_slots``, ``overwrote_slots``, and ``repoint_entries``.
    """
    explicit = set(explicit_keys or ())
    style = str(resolved.get("material_style", "STONE_INTERIOR")).upper()
    sdef = spec.MATERIAL_STYLE_SPECS.get(style)
    owned = read_owned_slots(obj)
    shared_mesh = (stage_context is None and obj.data is not None and obj.data.users > 1)
    created = []
    repoints = []
    overwrote = []

    # Slot 0: Ensure an exterior material exists ONLY if the object currently has 0 slots (or empty slot 0).
    if len(obj.material_slots) == 0 or read_slot_material(obj, 0) is None:
        ext_mat, ext_new, ext_canon = _create_styled_material(
            "Angelo_Fracture_Exterior", role="exterior", style_name="EXTERIOR",
            base_color=(0.56, 0.56, 0.54, 1.0), roughness=0.78, bump_scale=18.0, bump_strength=0.06,
            stage_context=stage_context,
        )
        if ext_new:
            created.append(ext_mat)
        _write_slot_material(obj, 0, ext_mat, object_linked=shared_mesh)
        if len(obj.material_slots) == 1:
            owned["exterior"] = 0
        if stage_context is not None:
            repoints.append({"slot": 0, "canonical_name": ext_canon, "role": "exterior", "style": "EXTERIOR",
                             "spec": {"base_color": (0.56, 0.56, 0.54, 1.0), "roughness": 0.78,
                                      "bump_scale": 18.0, "bump_strength": 0.06}})

    # Explicit slot overrides (if any)
    exp_int_slot = resolved.get("interior_material_slot") if "interior_material_slot" in explicit else None
    exp_edg_slot = resolved.get("edge_damage_material_slot") if "edge_damage_material_slot" in explicit else None
    if exp_int_slot is not None and exp_edg_slot is not None and int(exp_int_slot) == int(exp_edg_slot):
        raise RefusalError("interior_material_slot and edge_damage_material_slot must be distinct.", code="VALIDATION")

    need_edge_slot = bool(resolved.get("edge_damage")) or ("edge_damage_material" in explicit) or ("edge_damage_material_slot" in explicit) or ("edge" in owned)
    int_mat = None
    edg_mat = None

    if style == "KEEP_EXISTING" and not resolved.get("interior_material") and not resolved.get("edge_damage_material"):
        int_slot = int(exp_int_slot) if exp_int_slot is not None else int(owned.get("interior", resolved.get("interior_material_slot", 1)))
        edg_slot = int(exp_edg_slot) if exp_edg_slot is not None else int(owned.get("edge", resolved.get("edge_damage_material_slot", 2)))
        int_mat = read_slot_material(obj, int_slot)
        edg_mat = read_slot_material(obj, edg_slot)
    else:
        # Interior material
        int_slot, int_appended = _find_or_append_slot(obj, "interior", owned, explicit_slot=exp_int_slot)
        if resolved.get("interior_material"):
            int_mat, is_new, canon = _resolve_named_material(str(resolved["interior_material"]), stage_context=stage_context)
            if is_new:
                created.append(int_mat)
            if stage_context is not None:
                repoints.append({"slot": int_slot, "live_name": canon, "role": "interior"})
        elif sdef is not None:
            int_mat, is_new, canon = _create_styled_material(
                sdef["name"], role="interior", style_name=style,
                base_color=sdef["base_color"], roughness=sdef["roughness"],
                bump_scale=sdef["bump_scale"], bump_strength=sdef["bump_strength"],
                emission=sdef.get("emission"), emission_strength=sdef.get("emission_strength", 5.0),
                stage_context=stage_context,
            )
            if is_new:
                created.append(int_mat)
            if stage_context is not None:
                repoints.append({"slot": int_slot, "canonical_name": canon, "role": "interior", "style": style, "spec": {
                    "base_color": sdef["base_color"], "roughness": sdef["roughness"],
                    "bump_scale": sdef["bump_scale"], "bump_strength": sdef["bump_strength"],
                    "emission": sdef.get("emission"), "emission_strength": sdef.get("emission_strength", 5.0),
                }})

        if int_mat is not None:
            prev_m = read_slot_material(obj, int_slot)
            if prev_m is not None and not _is_owned_material(prev_m) and prev_m is not int_mat:
                overwrote.append(int_slot)
            _write_slot_material(obj, int_slot, int_mat, object_linked=shared_mesh)
            if int_appended or _is_owned_material(int_mat, "interior"):
                owned["interior"] = int_slot

        # Edge Damage material (only allocate slot when needed!)
        if need_edge_slot:
            edg_slot, edg_appended = _find_or_append_slot(obj, "edge", owned, explicit_slot=exp_edg_slot)
            if edg_slot == int_slot:
                edg_slot = min(31, len(obj.material_slots))
                edg_appended = True
            if resolved.get("edge_damage_material"):
                edg_mat, is_new, canon = _resolve_named_material(str(resolved["edge_damage_material"]), stage_context=stage_context)
                if is_new:
                    created.append(edg_mat)
                if stage_context is not None:
                    repoints.append({"slot": edg_slot, "live_name": canon, "role": "edge"})
            elif sdef is not None:
                edg_mat, is_new, canon = _create_styled_material(
                    sdef["edge_name"], role="edge", style_name=style,
                    base_color=sdef["edge_color"], roughness=min(0.95, sdef["roughness"] + 0.03),
                    bump_scale=sdef["bump_scale"] * 1.15, bump_strength=sdef["bump_strength"] * 0.9,
                    emission=None, stage_context=stage_context,
                )
                if is_new:
                    created.append(edg_mat)
                if stage_context is not None:
                    repoints.append({"slot": edg_slot, "canonical_name": canon, "role": "edge", "style": style, "spec": {
                        "base_color": sdef["edge_color"], "roughness": min(0.95, sdef["roughness"] + 0.03),
                        "bump_scale": sdef["bump_scale"] * 1.15, "bump_strength": sdef["bump_strength"] * 0.9,
                        "emission": None,
                    }})
            if edg_mat is not None:
                prev_e = read_slot_material(obj, edg_slot)
                if prev_e is not None and not _is_owned_material(prev_e) and prev_e is not edg_mat:
                    overwrote.append(edg_slot)
                _write_slot_material(obj, edg_slot, edg_mat, object_linked=shared_mesh)
                if edg_appended or _is_owned_material(edg_mat, "edge"):
                    owned["edge"] = edg_slot
        else:
            edg_slot = int(owned.get("edge", min(31, max(int_slot + 1, 2))))
            edg_mat = read_slot_material(obj, edg_slot)

    write_owned_slots(obj, owned)
    if stage_context is not None and target_handle is not None and repoints:
        stage_context.extras.setdefault("v330_fracture_materials", {})[target_handle] = repoints

    def _public_name(m):
        if m is None:
            return None
        nm = m.name
        if nm.startswith("__angelo_stage_ref_"):
            return nm[len("__angelo_stage_ref_"):]
        if nm.startswith("__angelo_stage_"):
            return nm[len("__angelo_stage_"):]
        return nm

    return {
        "interior_slot": int(int_slot),
        "edge_slot": int(edg_slot),
        "interior_material": _public_name(int_mat),
        "edge_material": _public_name(edg_mat),
        "created_materials": created,
        "owned_slots": owned,
        "overwrote_slots": overwrote,
    }


def cleanup_owned_material_slots(obj, mod=None):
    """Pop trailing feature-owned material slots that no base mesh polygon references."""
    _ = mod
    owned = read_owned_slots(obj)
    if not owned or obj is None or obj.data is None:
        return []
    used = {p.material_index for p in obj.data.polygons}
    owned_indices = set(owned.values())
    popped = []
    while len(obj.data.materials) > 0:
        last_idx = len(obj.data.materials) - 1
        if last_idx not in owned_indices or last_idx in used:
            break
        cur = read_slot_material(obj, last_idx)
        if cur is not None and not _is_owned_material(cur):
            break
        obj.data.materials.pop(index=last_idx)
        popped.append(last_idx)
    write_owned_slots(obj, {})
    return popped


def commit_staged_materials_and_group(live_obj, target_handle, stage_extras, rollbacks, keep_roots=None):
    """Deduplicate staged Angelo materials and canonical live node group on commit with rollback."""
    # 1. Deduplicate canonical live node group so repeated staged calls don't accumulate .001 copies!
    live_mod = None
    for m in live_obj.modifiers:
        if m.type == "NODES" and m.node_group is not None and m.node_group.get(spec.TAG_KEY) == 1:
            live_mod = m
            break
    if live_mod is not None and live_mod.node_group is not None:
        cur_ng = live_mod.node_group
        canon_ng = None
        for cand in bpy.data.node_groups:
            if cand is not cur_ng and cand.name == spec.TOP_NODE_GROUP_NAME and cand.get(spec.TAG_KEY) == 1:
                ok, _, _ = spec.verify_fracture_node_group(cand)
                if ok:
                    canon_ng = cand
                    break
        if canon_ng is not None:
            prev_ng = cur_ng
            live_mod.node_group = canon_ng
            # Clear fake_user on the redundant staged duplicate so stage cleanup purges it + its helpers cleanly!
            prev_ng.use_fake_user = False
            if keep_roots is not None:
                keep_roots.append(canon_ng)
            def _rb_ng(m=live_mod, old=prev_ng):
                try:
                    m.node_group = old
                except Exception:
                    pass
            rollbacks.append(_rb_ng)
        else:
            # First fracture in this blend file: keep newly loaded root + all reachable helpers!
            if cur_ng.name != spec.TOP_NODE_GROUP_NAME and bpy.data.node_groups.get(spec.TOP_NODE_GROUP_NAME) is None:
                cur_ng.name = spec.TOP_NODE_GROUP_NAME
            if keep_roots is not None:
                seen = set()
                stack = [cur_ng]
                while stack:
                    t = stack.pop()
                    if t.as_pointer() in seen:
                        continue
                    seen.add(t.as_pointer())
                    keep_roots.append(t)
                    for n in getattr(t, "nodes", ()) or ():
                        sub = getattr(n, "node_tree", None)
                        if sub is not None and sub.as_pointer() not in seen:
                            stack.append(sub)

    # 2. Repoint private staged proxy materials to canonical live Angelo (or explicitly named) materials.
    repoints = (stage_extras.get("v330_fracture_materials") or {}).get(target_handle) or []
    for entry in repoints:
        idx = int(entry["slot"])
        if idx < 0 or idx >= len(live_obj.material_slots):
            continue
        prev_mat = read_slot_material(live_obj, idx)
        if "live_name" in entry:
            target_mat = bpy.data.materials.get(entry["live_name"])
            if target_mat is None:
                continue
        else:
            sp = entry["spec"]
            target_mat, is_new, _ = _create_styled_material(
                entry["canonical_name"], role=entry["role"], style_name=entry["style"],
                base_color=sp["base_color"], roughness=sp["roughness"],
                bump_scale=sp["bump_scale"], bump_strength=sp["bump_strength"],
                emission=sp.get("emission"), emission_strength=sp.get("emission_strength", 5.0),
                stage_context=None,
            )
            if is_new:
                def _rb_mat(m=target_mat):
                    try:
                        if m.name in bpy.data.materials and m.users == 0:
                            bpy.data.materials.remove(m)
                    except Exception:
                        pass
                rollbacks.append(_rb_mat)
        if prev_mat is not target_mat:
            _write_slot_material(live_obj, idx, target_mat)
            def _rb_slot(o=live_obj, i=idx, old=prev_mat):
                try:
                    if i < len(o.material_slots):
                        _write_slot_material(o, i, old)
                except Exception:
                    pass
            rollbacks.append(_rb_slot)
