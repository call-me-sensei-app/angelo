# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRChat / Social-Avatar Hair Companion Manifest, Idempotent Unity C# Script & Verified FBX Bundle.

Manifest builders and C# source generator are pure Python (stdlib-only, NO_NUMPY_OK).
Decouples Angelo completely from proprietary Unity packages: the generated C# Editor script
compiles cleanly whether or not VRChat SDK3, lilToon, MToon, or Modular Avatar are installed,
supports dry-run validation and Undo, and never duplicates components on repeated application.
"""

import hashlib
import json
from pathlib import Path

from . import engine_vrchat_rules as vrules
from .vrchat_companion_unity import generate_unity_companion_cs

MANIFEST_SCHEMA_VERSION = "1.0"
GENERATOR_VERSION = "3.3.0"

# Exact Blender -> Unity/VRChat FBX export options (matches Ameli3's verified FBX settings + Angelo rules).
VRCHAT_FBX_OPTIONS = {
    "use_selection": True,
    "object_types": {"EMPTY", "ARMATURE", "MESH", "OTHER"},
    "global_scale": 1.0,
    "apply_unit_scale": True,
    "apply_scale_options": "FBX_SCALE_ALL",
    "use_space_transform": True,
    "bake_space_transform": False,
    "axis_forward": "-Z",
    "axis_up": "Y",
    "primary_bone_axis": "Y",
    "secondary_bone_axis": "X",
    "armature_nodetype": "NULL",
    "use_armature_deform_only": False,
    "add_leaf_bones": False,
    "path_mode": "STRIP",
    "bake_anim_use_all_actions": True,
    "bake_anim_use_action_slots": True,
    "bake_anim_use_nla_strips": False,
}


def blender_to_unity_vec3(v, unit_scale=1.0):
    """Convert right-handed Z-up Blender coords ``(x, y, z)`` -> left-handed Y-up Unity meters ``(-x, z, -y)``."""
    s = float(unit_scale)
    return [round(-float(v[0]) * s, 6), round(float(v[2]) * s, 6), round(-float(v[1]) * s, 6)]


def build_vrchat_jiggle_manifest(
    *,
    asset_name,
    fbx_filename,
    bone_entries,
    chains,
    root_path="Armature",
    unit_scale=1.0,
    export_mode="RUNTIME",
):
    """Build portable VRChat PhysBone v1.1 manifest for Body Jiggle leaf bones (explicit chest/hips parent)."""
    digest_src = f"{asset_name}|{fbx_filename}|jiggle|{len(bone_entries)}|{len(chains)}"
    asset_id = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()[:16]
    u_scale = max(1e-6, float(unit_scale))
    bone_path_map = {b["name"]: b["path"] for b in bone_entries if b.get("name") and b.get("path")}

    def _resolve_bone_path(bname, parent_hint=None):
        if bname in bone_path_map:
            return bone_path_map[bname]
        if parent_hint and parent_hint in bone_path_map:
            return f"{bone_path_map[parent_hint]}/{bname}"
        return f"{root_path}/{bname}"

    out_chains = []
    for ch in chains:
        bname = ch["bone_name"]
        parent_b = ch.get("parent_bone") or ""
        vrc = ch.get("vrchat") or {}
        bpath = _resolve_bone_path(bname, parent_b)
        b_entry = {
            "name": bname,
            "path": bpath,
            "parent": parent_b,
            "head_unity": blender_to_unity_vec3(ch["head"], u_scale),
            "tail_unity": blender_to_unity_vec3(ch["tail"], u_scale),
            "outward_axis_unity": blender_to_unity_vec3(ch.get("outward_z", (0.0, 0.0, 1.0)), 1.0),
            "length": round(float(ch.get("length", 0.06)) * u_scale, 6),
        }
        out_chains.append({
            "name": ch["name"],
            "region": ch.get("region", "BREAST_L"),
            "root_bone": bname,
            "root_path": bpath,
            "parent_bone": parent_b,
            "bone_paths": [bpath],
            "bones": [b_entry],
            "limits": {
                "limit_type": "Angle",
                "max_angle": float(vrc.get("max_angle", 24.0)),
                "pitch": 0.0, "yaw": 0.0, "roll": 0.0,
            },
            "physbone_v1_1": {
                "version": "Version_1_1",
                "integration_type": str(vrc.get("integration_type", "Advanced")),
                "pull": float(vrc.get("pull", 0.45)),
                "momentum": float(vrc.get("momentum", 0.50)),
                "spring": float(vrc.get("spring", 0.50)),
                "stiffness": float(vrc.get("stiffness", 0.35)),
                "gravity": float(vrc.get("gravity", 0.0)),
                "gravity_falloff": float(vrc.get("gravity_falloff", 1.0)),
                "immobile_type": str(vrc.get("immobile_type", "AllMotion")),
                "immobile": float(vrc.get("immobile", 0.22)),
                "radius": round(float(vrc.get("radius", 0.035)) * u_scale, 6),
                "max_stretch": float(vrc.get("max_stretch", 0.12)),
                "max_squish": float(vrc.get("max_squish", 0.08)),
                "allow_collision": False,
                "allow_grabbing": False,
                "allow_posing": False,
                "single_bone_endpoint": True,
            },
        })

    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "companion_kind": "body_jiggle",
        "generator_version": "4.0.0",
        "asset_id": asset_id,
        "asset_name": str(asset_name),
        "fbx_file": str(fbx_filename),
        "export_mode": str(export_mode).upper(),
        "root_path": str(root_path),
        "chains": out_chains,
        "collider_bindings": [],
        "materials": [],
        "vrchat_budget": {
            "physbone_chains": len(out_chains),
            "physbone_transforms": len(out_chains),
            "pc_good_components": vrules.VRCHAT_BUDGETS["pc"]["physbone_components_good"],
            "quest_medium_components": vrules.VRCHAT_BUDGETS["quest"]["physbone_components_medium"],
        },
    }


def build_vrchat_hair_manifest(
    *,
    asset_name,
    fbx_filename,
    mesh_entries,
    bone_entries,
    chains,
    colliders,
    materials,
    colorways=(),
    blendshapes=(),
    total_tris=0,
    root_path="Armature",
    unit_scale=1.0,
):
    """Build versioned, portable ``angelo_hair_manifest.json`` dict (pure Python, NO_NUMPY_OK)."""
    digest_src = f"{asset_name}|{fbx_filename}|{len(mesh_entries)}|{len(bone_entries)}|{total_tris}"
    asset_id = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()[:16]
    u_scale = max(1e-6, float(unit_scale))

    # Build authoritative hierarchy-relative path map from exported bone_entries
    bone_path_map = {b["name"]: b["path"] for b in bone_entries if b.get("name") and b.get("path")}

    def _resolve_bone_path(bname, parent_hint=None):
        if bname in bone_path_map:
            return bone_path_map[bname]
        if parent_hint and parent_hint in bone_path_map:
            return f"{bone_path_map[parent_hint]}/{bname}"
        return f"{root_path}/{bname}"

    # Convert chain rest positions & outward limit axes explicitly into Unity meters
    out_chains = []
    for ch in chains:
        phys = ch.get("physics") or {}
        bones_out = []
        for b in ch.get("bones", ()):
            b_path = _resolve_bone_path(b["name"], b.get("parent"))
            bones_out.append({
                "name": b["name"],
                "path": b_path,
                "parent": b.get("parent", "Head"),
                "head_unity": blender_to_unity_vec3(b["head"], u_scale),
                "tail_unity": blender_to_unity_vec3(b["tail"], u_scale),
                "outward_axis_unity": blender_to_unity_vec3(b["outward_z"], 1.0),
                "length": round(float(b.get("length", 0.05)) * u_scale, 6),
            })
        root_b = ch["root_bone"]
        out_chains.append({
            "name": ch["name"],
            "region": ch.get("region", "unknown"),
            "root_bone": root_b,
            "root_path": _resolve_bone_path(root_b, ch.get("parent_bone")),
            "bone_paths": [b["path"] for b in bones_out],
            "bones": bones_out,
            "limit_axes": {"primary_outward": "+Z", "roll_aligned": True},
            "limits": {
                "limit_type": "Angle",
                "max_angle": float(phys.get("max_angle", 45.0)),
                "pitch": 0.0, "yaw": 0.0, "roll": 0.0,
            },
            "physbone_v1_1": {
                "integration_type": "Advanced",
                "pull": float(phys.get("pull", 0.16)),
                "momentum": float(phys.get("momentum", 0.25)),
                "stiffness": float(phys.get("stiffness", 0.18)),
                "gravity": float(phys.get("gravity", 0.85)),
                "gravity_falloff": float(phys.get("gravity_falloff", 0.92)),
                "immobile_type": "AllMotion",
                "immobile": float(phys.get("immobile", 0.32)),
                "radius": round(float(phys.get("radius", 0.015)) * u_scale, 6),
                "allow_collision": True,
            },
        })

    out_colliders = []
    for c in colliders:
        cbone = c.get("bone", "Chest")
        out_colliders.append({
            "name": c["name"],
            "group": c.get("group", "torso"),
            "bone": cbone,
            "bone_path": _resolve_bone_path(cbone),
            "shape": c.get("shape", "capsule"),
            "head_unity": blender_to_unity_vec3(c["head"], u_scale),
            "tail_unity": blender_to_unity_vec3(c["tail"], u_scale),
            "radius": round(float(c.get("radius", 0.05)) * u_scale, 6),
        })

    total_pb_bones = sum(len(ch["bones"]) for ch in out_chains)
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "generator_version": GENERATOR_VERSION,
        "asset_id": asset_id,
        "asset_name": str(asset_name),
        "fbx_file": str(fbx_filename),
        "coordinate_system": {
            "source": "BLENDER_RH_ZUP_METERS",
            "target": "UNITY_LH_YUP_METERS",
            "fbx_forward": "-Z",
            "fbx_up": "Y",
            "primary_bone_axis": "Y",
            "secondary_bone_axis": "X",
        },
        "unit_scale": round(u_scale, 6),
        "root_path": str(root_path),
        "mesh_paths": [m["path"] for m in mesh_entries],
        "meshes": list(mesh_entries),
        "bone_paths": [b["path"] for b in bone_entries],
        "rest_transforms": list(bone_entries),
        "chains": out_chains,
        "collider_bindings": out_colliders,
        "materials": list(materials),
        "texture_paths": sorted({
            tp for m in materials for tp in (m.get("textures") or {}).values() if tp
        }),
        "colorways": list(colorways),
        "blendshapes": list(blendshapes),
        "modular_avatar": {
            "anchor_override": f"{root_path}/Hips/Spine/Chest",
            "bounds_bone": f"{root_path}/Hips",
        },
        "platform_profile": {
            "scope": "HAIR_ONLY_ESTIMATE",
            "rules_version": vrules.VRCHAT_RULES_VERSION,
            "triangles": int(total_tris),
            "physbone_chains": len(out_chains),
            "physbone_transforms": total_pb_bones,
            "pc_advisory_pass": (
                total_tris <= vrules.VRCHAT_BUDGETS["pc"]["hair_tris_advisory"]
                and total_pb_bones <= vrules.VRCHAT_BUDGETS["pc"]["physbone_transforms_good"]
            ),
            "quest_advisory_pass": (
                total_tris <= vrules.VRCHAT_BUDGETS["quest"]["hair_tris_advisory"]
                and total_pb_bones <= vrules.VRCHAT_BUDGETS["quest"]["physbone_transforms_medium"]
            ),
        },
    }


def export_vrchat_hair_bundle(
    context,
    hair_obj,
    export_dir,
    *,
    armature_obj=None,
    export_colorways=True,
    write_unity_script=True,
):
    """Export verified VRChat FBX + portable manifest JSON + opt-in Unity C# companion script."""
    import bpy
    from . import hair_hm_ops as hmops, hair_hm_spec as hspec, hair_rig_math as rmath, hair_texture_v2_math as tmath, hair_texture_v2_ops as t2ops

    if hair_obj is None or hair_obj.type != "MESH":
        raise ValueError("export_vrchat_hair_bundle: select a hair mesh object")

    out_root = Path(export_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in hair_obj.name) or "AngeloHair"
    fbx_name = f"{safe_name}.fbx"
    fbx_path = out_root / fbx_name

    if armature_obj is None:
        armature_obj = next((m.object for m in hair_obj.modifiers if m.type == "ARMATURE" and m.object), None)

    export_objs = [hair_obj]
    if armature_obj is not None and armature_obj not in export_objs:
        export_objs.append(armature_obj)

    # Export FBX on exact selection with Ameli3/VRChat verified settings (non-destructive)
    prev_active = context.view_layer.objects.active
    prev_sel = [o for o in context.view_layer.objects if o.select_get()]
    try:
        for o in prev_sel:
            o.select_set(False)
        for o in export_objs:
            o.select_set(True)
        context.view_layer.objects.active = hair_obj
        opts = dict(VRCHAT_FBX_OPTIONS)
        opts["filepath"] = str(fbx_path)
        # Filter kwargs strictly against active operator RNA (version-safe across Blender 5.x)
        try:
            rna_keys = set(bpy.ops.export_scene.fbx.get_rna_type().properties.keys())
            opts = {k: v for k, v in opts.items() if k in rna_keys}
        except Exception:  # noqa: BLE001
            pass
        res = bpy.ops.export_scene.fbx(**opts)
        if "FINISHED" not in res:
            raise RuntimeError(f"VRChat FBX export did not finish cleanly: {res}")
    finally:
        for o in context.view_layer.objects:
            o.select_set(o in prev_sel)
        if prev_active is not None:
            context.view_layer.objects.active = prev_active

    # Gather rig chains, colliders, materials, colorways, blendshapes
    unit_scale = float(getattr(getattr(context.scene, "unit_settings", None), "scale_length", 1.0) or 1.0)
    asset_id = hair_obj.get("angelo_hair_asset_id") or ""
    chains, colliders, bone_entries = [], [], []
    root_path = armature_obj.name if armature_obj is not None else "Armature"
    if armature_obj is not None:
        raw_rig = armature_obj.get(rmath.HAIR_RIG_META_PROP)
        if isinstance(raw_rig, str):
            try:
                rp = json.loads(raw_rig)
                if isinstance(rp.get("assets"), dict) and asset_id in rp["assets"]:
                    chains = rp["assets"][asset_id].get("chains") or []
                    colliders = rp["assets"][asset_id].get("colliders") or rp.get("colliders") or []
                else:
                    chains = rp.get("chains") or []
                    colliders = rp.get("colliders") or []
            except (ValueError, TypeError):
                pass
        mw = armature_obj.matrix_world
        for b in armature_obj.data.bones:
            # Build full hierarchy path from root
            parts = [b.name]
            p = b.parent
            while p is not None:
                parts.append(p.name)
                p = p.parent
            parts.reverse()
            bone_entries.append({
                "name": b.name,
                "path": f"{root_path}/" + "/".join(parts),
                "head_unity": blender_to_unity_vec3(mw @ b.head_local, unit_scale),
                "tail_unity": blender_to_unity_vec3(mw @ b.tail_local, unit_scale),
            })

    materials = []
    colorways = []
    for idx, mat in enumerate(hair_obj.data.materials):
        if mat is None:
            continue
        m_entry = {"slot": idx, "name": mat.name, "textures": {}}
        if isinstance(mat.get(tmath.TEXTURE_V2_PROP), str):
            try:
                rec = json.loads(mat[tmath.TEXTURE_V2_PROP])
                m_entry["colorway"] = rec.get("colorway")
                m_entry["shadow_rgb"] = rec.get("shadow_rgb")
                m_entry["rim_rgb"] = rec.get("rim_rgb")
                if export_colorways:
                    cw_dir = out_root / "textures"
                    cw_rec = t2ops.run_hair_colorway_batch_export(hair_obj, str(cw_dir), slot_index=idx)
                    m_entry["textures"] = {k: f"textures/{v}" for k, v in (cw_rec.get("shared_maps") or {}).items()}
                    cw_manifest = json.loads(Path(cw_rec["manifest"]).read_text(encoding="utf-8"))
                    colorways = cw_manifest.get("colorways") or []
            except (ValueError, TypeError, OSError):
                pass
        if isinstance(mat.get(hspec.HM_PROP), str):
            try:
                hm_dir = out_root / "textures"
                hm_rec = hmops.run_hair_hm_export_maps(hair_obj, str(hm_dir), slot_index=idx)
                hm_files = hm_rec.get("files") or {}
                for k, v in hm_files.items():
                    m_entry["textures"][k] = f"textures/{v}"
                hm_manifest = json.loads(Path(hm_rec["manifest"]).read_text(encoding="utf-8"))
                m_entry["hm_maps"] = {k: f"textures/{v}" for k, v in hm_files.items()}
                m_entry["liltoon_hints"] = hm_manifest.get("liltoon_hints") or {}
            except (ValueError, TypeError, OSError):
                pass
        materials.append(m_entry)

    blendshapes = []
    sk = hair_obj.data.shape_keys
    if sk is not None:
        blendshapes = [kb.name for kb in sk.key_blocks[1:]]

    total_tris = sum(max(0, len(p.vertices) - 2) for p in hair_obj.data.polygons)
    mesh_entries = [{
        "name": hair_obj.name,
        "path": hair_obj.name,
        "triangles": total_tris,
        "uv_maps": [uv.name for uv in hair_obj.data.uv_layers],
        "blendshape_count": len(blendshapes),
    }]

    manifest = build_vrchat_hair_manifest(
        asset_name=hair_obj.name,
        fbx_filename=fbx_name,
        mesh_entries=mesh_entries,
        bone_entries=bone_entries,
        chains=chains,
        colliders=colliders,
        materials=materials,
        colorways=colorways,
        blendshapes=blendshapes,
        total_tris=total_tris,
        root_path=root_path,
        unit_scale=unit_scale,
    )
    manifest_path = out_root / f"{safe_name}_angelo_hair_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    cs_path = None
    if write_unity_script:
        cs_path = out_root / "AngeloHairVRChatSetup.cs"
        cs_path.write_text(generate_unity_companion_cs(), encoding="utf-8")

    return {
        "action": "hair_vrchat_export",
        "fbx_path": str(fbx_path),
        "fbx_bytes": fbx_path.stat().st_size if fbx_path.exists() else 0,
        "manifest_path": str(manifest_path),
        "unity_script_path": str(cs_path) if cs_path else None,
        "chain_count": len(chains),
        "collider_count": len(colliders),
        "blendshape_count": len(blendshapes),
        "colorway_count": len(colorways),
        "platform_profile": manifest["platform_profile"],
    }
