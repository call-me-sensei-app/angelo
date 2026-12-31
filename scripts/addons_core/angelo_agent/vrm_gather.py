# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender scene gathering for VRM 1.0 / VRM 0.x / VRMA export (visibility-safe, non-destructive)."""

import json
import math

import bpy

from . import skeleton_facts, skeleton_roles, vrm_coords
from .vrm_mapping import (
    auto_detect_spring_bones,
    auto_first_person_annotations,
    auto_map_expressions,
    auto_map_humanoid_bones,
)
from .vrm_materials import (  # noqa: F401
    bridged_toon_materials,
    extract_material_mtoon,
    image_to_png_bytes,
)
from .vrm_spec import (
    HUMANOID_BONE_NAMES,
    VRM1_DEFAULT_LICENSE_URL,
    VRM1_EXPRESSION_PRESETS,
    vrm0_to_vrm1_bone_name,
)


def _is_visible(obj, view_layer):
    try:
        return bool(obj.visible_get(view_layer=view_layer))
    except Exception:
        return not getattr(obj, "hide_viewport", False)


def find_target_armature(context, selection_only=False):
    """Resolve the active/selected armature, the armature of a skinned mesh, or the scene's first visible armature."""
    scene = context.scene
    layer = context.view_layer
    active = getattr(context, "active_object", None) or getattr(layer.objects, "active", None)
    if active is not None:
        if active.type == "ARMATURE":
            return active
        if active.type == "MESH":
            for mod in active.modifiers:
                if mod.type == "ARMATURE" and mod.object is not None:
                    return mod.object
    selected = [o for o in (getattr(context, "selected_objects", None) or ()) if o.type == "ARMATURE"]
    if selected:
        return selected[0]
    if selection_only:
        for obj in getattr(context, "selected_objects", None) or ():
            if obj.type == "MESH":
                for mod in obj.modifiers:
                    if mod.type == "ARMATURE" and mod.object is not None:
                        return mod.object
        return None
    arms = [o for o in scene.objects if o.type == "ARMATURE" and _is_visible(o, layer)]
    return arms[0] if arms else next((o for o in scene.objects if o.type == "ARMATURE"), None)


def _has_ancestor(obj, ancestor):
    cur, seen = obj.parent, set()
    while cur is not None and cur not in seen:
        if cur == ancestor:
            return True
        seen.add(cur)
        cur = cur.parent
    return False


def _export_meshes(scene, view_layer, armature, selection_only, selected_set):
    out = []
    for obj in scene.objects:
        if obj.type != "MESH" or not _is_visible(obj, view_layer):
            continue
        if selection_only and obj not in selected_set:
            continue
        if armature is None:
            out.append(obj)
            continue
        skinned = any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers)
        if skinned or _has_ancestor(obj, armature):
            out.append(obj)
    return out


def _read_third_party_vrm_bones(armature):
    """Interoperability: read bone mappings from files previously configured with Blender VRM Add-on."""
    ext = getattr(armature.data, "vrm_addon_extension", None)
    if ext is None:
        return {}
    out = {}
    vrm1 = getattr(ext, "vrm1", None)
    if vrm1 is not None and hasattr(vrm1, "humanoid"):
        hb = getattr(vrm1.humanoid, "human_bones", None)
        if hb is not None:
            for slot in HUMANOID_BONE_NAMES:
                snake = "".join(("_" + c.lower() if c.isupper() else c) for c in slot)
                bname = getattr(getattr(getattr(hb, snake, None), "node", None), "bone_name", "")
                if bname:
                    out[slot] = bname
    if not out:
        vrm0 = getattr(ext, "vrm0", None)
        if vrm0 is not None and hasattr(vrm0, "humanoid"):
            for hb in getattr(vrm0.humanoid, "human_bones", ()) or ():
                b, bname = getattr(hb, "bone", ""), getattr(getattr(hb, "node", None), "bone_name", "")
                v1 = vrm0_to_vrm1_bone_name(b) if b else None
                if v1 and bname:
                    out[v1] = bname
    return out


def _read_user_humanoid(armature):
    cfg = getattr(armature.data, "angelo_vrm", None)
    if cfg is None:
        return _read_third_party_vrm_bones(armature)
    out = {slot: val for slot in HUMANOID_BONE_NAMES if (val := getattr(cfg.humanoid, slot, ""))}
    return out or _read_third_party_vrm_bones(armature)


def _geometric_roles_and_facing(scene, armature):
    try:
        from .vrm_mapping import _match_spring_preset
        rig = skeleton_facts.gather(scene, armature)["rig"]
        # Secondary soft-tissue/hair/skirt spring bones must not hijack core humanoid spine/limb detection.
        if hasattr(rig, "deform") and hasattr(rig, "names"):
            for i, bname in enumerate(rig.names):
                if rig.deform[i] and _match_spring_preset(bname) is not None:
                    rig.deform[i] = False
        mapping = skeleton_roles.map_roles(rig)
        roles = {role: rig.names[idx] for role, idx in mapping.roles.items()}
        facing_y = float(mapping.forward[1]) if mapping.forward is not None else -1.0
        zs = [float(h[2]) for h in rig.heads] + [float(t[2]) for t in rig.tails]
        return roles, facing_y, (max(zs) - min(zs)) if zs else 0.0
    except Exception:
        return {}, -1.0, 0.0


def gather_vrm_humanoid(context, armature=None, *, auto_map=True):
    """Lightweight humanoid bone & facing resolver for VRMA animation export."""
    armature = armature or find_target_armature(context)
    if armature is None:
        return None, {}, -1.0
    bones = list(armature.data.bones)
    bone_names = [b.name for b in bones]
    parent_map = {b.name: (b.parent.name if b.parent else None) for b in bones}
    geo_roles, facing_y, _ = _geometric_roles_and_facing(context.scene, armature)
    existing_hb = _read_user_humanoid(armature)
    humanoid = auto_map_humanoid_bones(bone_names, parent_map, geo_roles, existing_hb) if auto_map else existing_hb
    return armature, humanoid, facing_y


def _blender_axis_to_gltf_cardinal(armature, bone, local_axis_vec, *, yaw_radians=0.0, normalize_bones=True, signed=False):
    """Transform a Blender bone-local axis into the exported glTF bone frame and snap to nearest cardinal axis."""
    from mathutils import Vector

    v = Vector(local_axis_vec)
    if normalize_bones:
        w = (armature.matrix_world @ bone.matrix_local).to_3x3() @ v
        gx, gy, gz = float(w.x), float(w.z), float(-w.y)
        if abs(yaw_radians) > 1e-7:
            c, s = math.cos(yaw_radians), math.sin(yaw_radians)
            gx, gz = c * gx + s * gz, -s * gx + c * gz
    else:
        gx, gy, gz = float(v.x), float(v.z), float(-v.y)

    comps = ((abs(gx), gx, "X"), (abs(gy), gy, "Y"), (abs(gz), gz, "Z"))
    _, val, label = max(comps, key=lambda item: item[0])
    if not signed:
        return label
    return f"{'Positive' if val >= 0.0 else 'Negative'}{label}"


def _extract_node_constraints(armature, *, yaw_radians=0.0, normalize_bones=True):
    out = []
    if armature is None or armature.pose is None:
        return out
    track_vecs = {
        "TRACK_X": (1.0, 0.0, 0.0), "TRACK_NEGATIVE_X": (-1.0, 0.0, 0.0),
        "TRACK_Y": (0.0, 1.0, 0.0), "TRACK_NEGATIVE_Y": (0.0, -1.0, 0.0),
        "TRACK_Z": (0.0, 0.0, 1.0), "TRACK_NEGATIVE_Z": (0.0, 0.0, -1.0),
    }
    local_spaces = {"LOCAL", "LOCAL_WITH_PARENT", "POSE"}
    for pb in armature.pose.bones:
        bone = armature.data.bones.get(pb.name)
        if bone is None:
            continue
        for con in pb.constraints:
            if con.mute or con.influence <= 1e-4 or getattr(con, "target", None) != armature:
                continue
            src = getattr(con, "subtarget", "")
            if not src or src == pb.name or src not in armature.data.bones:
                continue
            if con.type == "COPY_ROTATION":
                if getattr(con, "invert_x", False) or getattr(con, "invert_y", False) or getattr(con, "invert_z", False):
                    continue
                os_sp = getattr(con, "owner_space", "LOCAL")
                ts_sp = getattr(con, "target_space", "LOCAL")
                if not ((os_sp in local_spaces and ts_sp in local_spaces) or (os_sp == "WORLD" and ts_sp == "WORLD")):
                    continue
                if getattr(con, "mix_mode", "REPLACE") not in ("REPLACE", "ADD", "AFTER", "BEFORE"):
                    continue
                axes = (bool(con.use_x), bool(con.use_y), bool(con.use_z))
                if sum(axes) == 1:
                    local_v = (1.0, 0.0, 0.0) if axes[0] else ((0.0, 1.0, 0.0) if axes[1] else (0.0, 0.0, 1.0))
                    axis = _blender_axis_to_gltf_cardinal(
                        armature, bone, local_v, yaw_radians=yaw_radians, normalize_bones=normalize_bones, signed=False,
                    )
                    out.append({"node": pb.name, "source": src, "kind": "roll", "rollAxis": axis, "weight": float(con.influence)})
                    break
                if all(axes):
                    out.append({"node": pb.name, "source": src, "kind": "rotation", "weight": float(con.influence)})
                    break
            elif con.type in ("DAMPED_TRACK", "TRACK_TO"):
                local_v = track_vecs.get(getattr(con, "track_axis", "TRACK_Y"), (0.0, 1.0, 0.0))
                aim_axis = _blender_axis_to_gltf_cardinal(
                    armature, bone, local_v, yaw_radians=yaw_radians, normalize_bones=normalize_bones, signed=True,
                )
                out.append({"node": pb.name, "source": src, "kind": "aim", "aimAxis": aim_axis, "weight": float(con.influence)})
                break
    return out


def _walk_spring_bones(armature, root_bone, humanoid_set):
    if root_bone not in armature.data.bones or root_bone in humanoid_set:
        return []
    chain, cur = [root_bone], armature.data.bones[root_bone]
    while True:
        kids = [c for c in cur.children if c.name not in humanoid_set]
        if not kids:
            break
        chain.append(kids[0].name)
        cur = kids[0]
    return chain


def _walk_spring_branches(armature, root_bone, humanoid_set):
    """Expand a spring root into one or more linear VRM 1.0 chains without dropping branched children."""
    if root_bone not in armature.data.bones or root_bone in humanoid_set:
        return []
    chains = []

    def _dfs(bone, prefix):
        cur_chain = prefix + [bone.name]
        kids = [c for c in sorted(bone.children, key=lambda ch: ch.name) if c.name not in humanoid_set]
        if not kids:
            chains.append(cur_chain)
            return
        # First child continues this chain; extra siblings spawn their own rooted branch chain!
        _dfs(kids[0], cur_chain)
        for extra in kids[1:]:
            _dfs(extra, [])

    _dfs(armature.data.bones[root_bone], [])
    return chains


def gather_vrm_payload(context, armature=None, *, spec_version=None, selection_only=False, auto_map=True,
                       export_mtoon=True, export_springs=True, include_arkit_custom=False, normalize_bones=True):
    """Gather all VRM facts + export payload from the scene without modifying Blender data."""
    scene, layer = context.scene, context.view_layer
    armature = armature or find_target_armature(context, selection_only=selection_only)
    selected_set = set(getattr(context, "selected_objects", None) or ())
    meshes = _export_meshes(scene, layer, armature, selection_only, selected_set)
    if armature is None:
        return {"armature": None, "meshes": []}, None, meshes

    cfg = getattr(armature.data, "angelo_vrm", None)
    ver = spec_version or (cfg.spec_version if cfg is not None else "1.0")
    bones = list(armature.data.bones)
    bone_names = [b.name for b in bones]
    parent_map = {b.name: (b.parent.name if b.parent else None) for b in bones}
    world_mat = armature.matrix_world
    bone_heads = {b.name: tuple(world_mat @ b.head_local) for b in bones}
    bone_tails = {b.name: tuple(world_mat @ b.tail_local) for b in bones}
    geo_roles, facing_y, height_m = _geometric_roles_and_facing(scene, armature)
    existing_hb = _read_user_humanoid(armature)
    humanoid = auto_map_humanoid_bones(bone_names, parent_map, geo_roles, existing_hb) if auto_map else existing_hb
    source_reversed = facing_y > 0.35
    yaw = math.pi if ((ver == "0.0") ^ source_reversed) else 0.0

    mesh_facts, mesh_shape_keys = [], {}
    for m in meshes:
        tris = sum(max(1, len(p.vertices) - 2) for p in m.data.polygons)
        max_inf = max((len(v.groups) for v in m.data.vertices), default=0)
        skeys = [kb.name for kb in m.data.shape_keys.key_blocks[1:]] if (m.data.shape_keys and len(m.data.shape_keys.key_blocks) > 1) else []
        mesh_shape_keys[m.name] = skeys
        mesh_facts.append({
            "name": m.name, "triangles": tris, "material_count": len(m.data.materials),
            "has_uv": bool(m.data.uv_layers), "max_influences": max_inf, "shape_keys": skeys,
            "skinned": any(md.type == "ARMATURE" and md.object == armature for md in m.modifiers),
        })

    expr_preset, expr_custom = {}, {}
    raw_expr_extras = {}
    if isinstance(armature.data.get("angelo_vrm_expr_extras"), str):
        try:
            raw_expr_extras = json.loads(armature.data["angelo_vrm_expr_extras"])
        except Exception:
            raw_expr_extras = {}
    if cfg is not None and len(cfg.expressions) > 0:
        for item in cfg.expressions:
            entry = {
                "binds": [{"mesh": b.mesh_name, "shape_key": b.shape_key, "weight": float(b.weight)} for b in item.binds],
                "is_binary": bool(item.is_binary), "override_blink": item.override_blink,
                "override_look_at": item.override_look_at, "override_mouth": item.override_mouth,
            }
            if item.name in raw_expr_extras and isinstance(raw_expr_extras[item.name], dict):
                entry.update(raw_expr_extras[item.name])
            # Classify strictly by canonical VRM 1.0 preset name so renaming to e.g. 'happy' is never dropped.
            (expr_preset if item.name in VRM1_EXPRESSION_PRESETS else expr_custom)[item.name] = entry
    elif auto_map:
        expr_preset, expr_custom = auto_map_expressions(mesh_shape_keys, include_arkit_custom=include_arkit_custom)

    springs, colliders = [], []
    if export_springs:
        hset = set(humanoid.values())
        if cfg is not None and len(cfg.colliders) > 0:
            for col in cfg.colliders:
                colliders.append({
                    "group": col.group, "bone": col.bone, "shape": col.shape,
                    "offset": list(col.offset), "tail": list(col.tail), "radius": float(col.radius),
                })
        if cfg is not None and len(cfg.springs) > 0:
            covered_roots = set()
            covered_bones = set()
            for sp in cfg.springs:
                covered_roots.add(sp.root_bone)
                joint_overrides = []
                if len(getattr(sp, "joints", ())) > 0:
                    for j in sp.joints:
                        if j.bone and j.bone in armature.data.bones:
                            joint_overrides.append({
                                "bone": j.bone,
                                "stiffness": float(j.stiffness),
                                "drag_force": float(j.drag_force),
                                "gravity_power": float(j.gravity_power),
                                "gravity_dir": list(j.gravity_dir),
                                "hit_radius": float(j.hit_radius),
                            })
                cgroups = list(vrm_coords.parse_collider_groups(sp.collider_groups))
                if joint_overrides:
                    chain_bones = [j["bone"] for j in joint_overrides]
                    covered_bones.update(chain_bones)
                    springs.append({
                        "name": sp.name, "root_bone": sp.root_bone, "bones": chain_bones,
                        "joints": joint_overrides,
                        "stiffness": float(sp.stiffness), "drag_force": float(sp.drag_force),
                        "gravity_power": float(sp.gravity_power), "gravity_dir": list(sp.gravity_dir),
                        "hit_radius": float(sp.hit_radius), "center_bone": sp.center_bone,
                        "collider_groups": cgroups,
                    })
                else:
                    branches = _walk_spring_branches(armature, sp.root_bone, hset)
                    for bi, chain_bones in enumerate(branches):
                        covered_bones.update(chain_bones)
                        springs.append({
                            "name": sp.name if bi == 0 else f"{sp.name}_Branch{bi}",
                            "root_bone": chain_bones[0], "bones": chain_bones,
                            "stiffness": float(sp.stiffness), "drag_force": float(sp.drag_force),
                            "gravity_power": float(sp.gravity_power), "gravity_dir": list(sp.gravity_dir),
                            "hit_radius": float(sp.hit_radius), "center_bone": sp.center_bone,
                            "collider_groups": cgroups,
                        })
            has_jiggle_springs = any(str(sp.name).startswith("Jiggle_") for sp in cfg.springs)
            if auto_map and has_jiggle_springs:
                auto_springs, auto_cols = auto_detect_spring_bones(
                    bone_names, parent_map, humanoid,
                    bone_heads=bone_heads, bone_tails=bone_tails, source_reversed=source_reversed,
                )
                for asp in auto_springs:
                    asp_bones = set(asp.get("bones") or ())
                    if asp["root_bone"] not in covered_roots and not (asp_bones & covered_bones):
                        springs.append(asp)
                        covered_roots.add(asp["root_bone"])
                        covered_bones.update(asp_bones)
                if not colliders and auto_cols:
                    colliders.extend(auto_cols)
        elif auto_map:
            # Starter colliders must NOT suppress automatic spring detection on newly added hair/cloth chains!
            auto_springs, auto_cols = auto_detect_spring_bones(
                bone_names, parent_map, humanoid,
                bone_heads=bone_heads, bone_tails=bone_tails, source_reversed=source_reversed,
            )
            springs.extend(auto_springs)
            if not colliders:
                colliders.extend(auto_cols)

    fp_meshes = ({i.mesh_name: i.annotation for i in cfg.first_person_meshes}
                 if (cfg is not None and len(cfg.first_person_meshes) > 0)
                 else auto_first_person_annotations([m.name for m in meshes]))
    look_at = {
        "offsetFromHeadBone": list(cfg.first_person_offset) if cfg is not None else [0.0, 0.06, 0.0],
        "type": cfg.look_at_type if cfg is not None else ("bone" if ("leftEye" in humanoid and "rightEye" in humanoid) else "expression"),
        "rangeMapHorizontalInner": {
            "inputMaxValue": float(getattr(cfg, "look_at_h_inner_in", 90.0)) if cfg else 90.0,
            "outputScale": float(cfg.look_at_h_inner) if cfg else 10.0,
        },
        "rangeMapHorizontalOuter": {
            "inputMaxValue": float(getattr(cfg, "look_at_h_outer_in", 90.0)) if cfg else 90.0,
            "outputScale": float(cfg.look_at_h_outer) if cfg else 10.0,
        },
        "rangeMapVerticalDown": {
            "inputMaxValue": float(getattr(cfg, "look_at_v_down_in", 90.0)) if cfg else 90.0,
            "outputScale": float(cfg.look_at_v_down) if cfg else 10.0,
        },
        "rangeMapVerticalUp": {
            "inputMaxValue": float(getattr(cfg, "look_at_v_up_in", 90.0)) if cfg else 90.0,
            "outputScale": float(cfg.look_at_v_up) if cfg else 10.0,
        },
    }

    extra_textures = {}
    if cfg is not None:
        parsed_authors = [a.strip() for a in cfg.authors.split(",") if a.strip()]
        # Preserve original comma-containing author entries when cfg.authors still matches the imported join.
        raw_auth_js = armature.data.get("angelo_vrm_raw_authors")
        if isinstance(raw_auth_js, str) and parsed_authors:
            try:
                orig_list = json.loads(raw_auth_js)
                if isinstance(orig_list, list) and ", ".join(orig_list) == cfg.authors.strip():
                    parsed_authors = [str(a).strip() for a in orig_list if str(a).strip()]
            except Exception:
                pass
        meta = {
            "name": cfg.model_name.strip() or armature.name, "version": cfg.version.strip() or "1.0",
            "authors": parsed_authors,  # Never fabricate 'Author' here so validation catches empty authors honestly!
            "copyrightInformation": cfg.copyright_info.strip(), "contactInformation": cfg.contact_info.strip(),
            "references": [r.strip() for r in cfg.references.split(",") if r.strip()],
            "thirdPartyLicenses": cfg.third_party_licenses.strip(),
            "licenseUrl": cfg.license_url.strip(),
            "otherLicenseUrl": cfg.other_license_url.strip(),
            "otherPermissionUrl": str(getattr(cfg, "other_permission_url", "") or "").strip(),
            "avatarPermission": cfg.avatar_permission,
            "allowExcessivelyViolentUsage": bool(cfg.allow_violent), "allowExcessivelySexualUsage": bool(cfg.allow_sexual),
            "commercialUsage": cfg.commercial_usage,
            "allowPoliticalOrReligiousUsage": bool(cfg.allow_political_religious),
            "allowAntisocialOrHateUsage": bool(cfg.allow_antisocial_hate),
            "creditNotation": cfg.credit_notation, "allowRedistribution": bool(cfg.allow_redistribution),
            "modification": cfg.modification, "vrm0LicenseName": cfg.vrm0_license_name,
        }
        blob = image_to_png_bytes(cfg.thumbnail)
        if blob is not None:
            extra_textures["__thumbnail__"] = blob
    else:
        meta = {"name": armature.name, "version": "1.0", "authors": ["Author"], "licenseUrl": VRM1_DEFAULT_LICENSE_URL}

    # Merge live Blender bone constraints with any imported VRMC_node_constraint records not overridden by Blender.
    live_constraints = _extract_node_constraints(armature, yaw_radians=yaw, normalize_bones=normalize_bones or (ver == "0.0"))
    live_constrained_nodes = {c["node"] for c in live_constraints}
    raw_imp_con = armature.data.get("angelo_vrm_imported_constraints")
    if isinstance(raw_imp_con, str):
        try:
            for item in json.loads(raw_imp_con):
                if isinstance(item, dict) and item.get("node") not in live_constrained_nodes:
                    live_constraints.append(item)
        except Exception:
            pass

    ext_colliders = []
    raw_ext_col = armature.data.get("angelo_vrm_ext_colliders")
    if isinstance(raw_ext_col, str):
        try:
            ext_colliders = json.loads(raw_ext_col)
        except Exception:
            ext_colliders = []

    mat_configs, seen_mats = {}, set()
    for m in meshes:
        for slot in m.material_slots:
            if slot.material is not None and slot.material.name not in seen_mats:
                seen_mats.add(slot.material.name)
                mat_configs[slot.material.name] = extract_material_mtoon(slot.material, extra_textures, export_mtoon=export_mtoon)

    leaf_tails = {}
    hvals = set(humanoid.values())
    for sp in springs:
        sbones = sp.get("bones") or ()
        if sbones:
            lb = sbones[-1]
            if lb in bone_tails and not any(c.name not in hvals for c in armature.data.bones[lb].children):
                bx, by, bz = bone_tails[lb]
                leaf_tails[lb] = (bx, bz, -by)

    facts = {
        "armature": armature.name, "bone_names": bone_names, "parent_map": parent_map,
        "bone_heads": bone_heads, "bone_tails": bone_tails, "humanoid": humanoid, "meta": meta,
        "meshes": mesh_facts, "expressions": {**expr_preset, **expr_custom}, "springs": springs,
        "colliders": colliders, "armature_scale": tuple(float(s) for s in armature.scale),
        "unit_scale": float(scene.unit_settings.scale_length) if scene.unit_settings.system != "NONE" else 1.0,
        "facing_y": facing_y, "height_m": height_m,
    }
    payload = {
        "spec_version": ver, "armature": armature, "meta": meta, "humanoid": humanoid,
        "expressions_preset": expr_preset, "expressions_custom": expr_custom,
        "first_person_meshes": fp_meshes, "look_at": look_at, "springs": springs, "colliders": colliders,
        "extended_colliders": ext_colliders,
        "materials": mat_configs,
        "node_constraints": live_constraints,
        "extra_textures": extra_textures, "leaf_bone_tails": leaf_tails, "facing_y": facing_y,
    }
    return facts, payload, meshes
