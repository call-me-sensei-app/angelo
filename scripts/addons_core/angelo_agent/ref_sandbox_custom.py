# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Custom 3D garment upload (.glb/.obj/.fbx/.stl/.ply), 2D pattern import (.svg/.dxf),
and scene-mesh binding for Reference Studio across macOS, Windows, and Linux.
"""

import json
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from . import cloth_refit_pipeline as refit
from . import garment_pattern_io as pat_io
from . import garment_studio_pipeline as gpipe
from . import gltf_morph
from . import policy_deny_read
from . import ref_sandbox_build as build
from .cloth_refit_weights import find_body_armature
from .ref_sandbox_spec import REF_ROLE_PROP, REF_SANDBOX_PROP

SUPPORTED_3D_EXTS = (".glb", ".gltf", ".obj", ".fbx", ".stl", ".ply")
SUPPORTED_2D_EXTS = (".svg", ".dxf")
UPLOAD_FILTER_GLOB = "*.glb;*.gltf;*.obj;*.fbx;*.stl;*.ply;*.svg;*.dxf"


def _resolve_read_path(filepath):
    raw = str(filepath or "").strip()
    if not raw:
        raise ValueError("Choose a garment file (.glb, .obj, .fbx, .stl, .svg, or .dxf)")
    if raw.startswith("//"):
        raw = bpy.path.abspath(raw)
    p = Path(raw).expanduser().resolve()
    if policy_deny_read.denies(p):
        raise policy_deny_read.Denied(policy_deny_read.TOOL_DENIED)
    if not p.is_file():
        raise ValueError(f"Garment file not found: {p}")
    return p


def _ensure_mannequin_for_custom(scene, body_obj, arm_obj, *, cut="MENS", view_layer=None):
    """Ensure a clean standing full-body rigged mannequin exists for custom garment fitting."""
    is_custom_user_body = (
        body_obj is not None and body_obj.type == "MESH" and REF_SANDBOX_PROP not in body_obj
        and arm_obj is not None and arm_obj.type == "ARMATURE"
    )
    if is_custom_user_body:
        return arm_obj, body_obj, None
    # Replace any partial/posed studio mannequin with a clean standing FULL mannequin so any garment fits cleanly.
    for o in list(scene.objects):
        if REF_SANDBOX_PROP in o and o.get(REF_ROLE_PROP) in ("MANNEQUIN_BODY", "MANNEQUIN_ARMATURE", "FLOOR_DISC", "HAND_MESH", "HAND_ARMATURE"):
            bpy.data.objects.remove(o, do_unlink=True)
    arm, body, floor_obj = build.spawn_studio_mannequin(scene, cut=cut, mode="FULL")
    arm.hide_viewport = True
    if view_layer is not None:
        view_layer.update()
    return arm, body, floor_obj


def _merge_mesh_objects(scene, meshes, name="Angelo_Ref_CustomGarment"):
    """Bake world transforms of one or more imported meshes into one clean single cloth mesh."""
    if not meshes:
        raise ValueError("Imported file contained no mesh geometry")
    bm = bmesh.new()
    mats = []
    mat_index_map = {}
    for obj in meshes:
        mesh_data = obj.data
        if mesh_data is None or not mesh_data.vertices:
            continue
        slot_remap = []
        for m in mesh_data.materials:
            if m is None:
                slot_remap.append(0)
                continue
            if m.name not in mat_index_map:
                mat_index_map[m.name] = len(mats)
                mats.append(m)
            slot_remap.append(mat_index_map[m.name])
        sub = bmesh.new()
        sub.from_mesh(mesh_data)
        mw = obj.matrix_world.copy()
        for v in sub.verts:
            v.co = mw @ v.co
        if slot_remap:
            for f in sub.faces:
                f.material_index = slot_remap[min(f.material_index, len(slot_remap) - 1)]
        sub.verts.ensure_lookup_table()
        v_map = [bm.verts.new(v.co) for v in sub.verts]
        for f in sub.faces:
            try:
                nf = bm.faces.new(tuple(v_map[v.index] for v in f.verts))
                nf.smooth = f.smooth
                nf.material_index = f.material_index
            except ValueError:
                pass
        sub.free()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    out_mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(out_mesh)
    bm.free()
    for m in mats:
        out_mesh.materials.append(m)
    out_mesh.update()
    out_obj = bpy.data.objects.new(name, out_mesh)
    scene.collection.objects.link(out_obj)
    return out_obj


def _auto_anchor_custom_pins(garment_obj):
    """Anchor the top collar/shoulder/waistband rim so arbitrary custom garments never fall off."""
    mesh = garment_obj.data
    nv = len(mesh.vertices)
    if nv < 8:
        return
    pin_vg = garment_obj.vertex_groups.get("angelo_pin") or garment_obj.vertex_groups.new(name="angelo_pin")
    mw = np.asarray(garment_obj.matrix_world, dtype=np.float64)
    raw = np.empty(nv * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", raw)
    world = raw.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
    z = world[:, 2]
    z_lo, z_hi = float(z.min()), float(z.max())
    z_span = max(z_hi - z_lo, 0.08)
    # Pin top ~4.5% band (collar/shoulder crest or skirt/trouser waistband) cleanly.
    top_ids = np.flatnonzero(z >= z_hi - max(0.022, 0.045 * z_span))
    if len(top_ids):
        pin_vg.add([int(i) for i in top_ids.tolist()], 1.0, "REPLACE")


def _ensure_studio_material(garment_obj):
    if not garment_obj.data.materials:
        mat = build._make_principled_mat(f"{garment_obj.name}_Fabric", (0.90, 0.89, 0.86, 1.0), roughness=0.76, sheen=0.22)
        garment_obj.data.materials.append(mat)


def prepare_custom_garment_for_sandbox(
    scene, garment_obj, body_obj, arm_obj, *, duplicate=False, cut="MENS", reuse_mannequin=False, view_layer=None,
):
    """Auto-refit, weight-paint, pin, and register ANY 3D mesh as a live Reference Studio garment."""
    vl = view_layer or bpy.context.view_layer
    if garment_obj is None or garment_obj.type != "MESH" or not garment_obj.data.vertices:
        raise ValueError("Select a valid 3D garment mesh first")
    floor_obj = None
    if not (reuse_mannequin and body_obj is not None and arm_obj is not None):
        arm_obj, body_obj, floor_obj = _ensure_mannequin_for_custom(scene, body_obj, arm_obj, cut=cut, view_layer=vl)

    if duplicate:
        g_obj = _merge_mesh_objects(scene, [garment_obj], name=f"Angelo_Ref_{garment_obj.name[:24]}")
    else:
        g_obj = garment_obj

    _ensure_studio_material(g_obj)
    if vl is not None:
        vl.update()

    # Profile-free auto-alignment + XPBD collision refit + geodesic skin weight transfer onto the mannequin!
    refit_rec = refit.run_avatar_refit(
        g_obj,
        body_obj,
        armature_obj=arm_obj,
        align_mode="AUTO",
        match_rest_pose=True,
        clearance_mm=4.5,
        ease_mm=4.0,
        sim_steps=18,
        weight_smooth_iters=4,
    )
    _auto_anchor_custom_pins(g_obj)

    for mod in g_obj.modifiers:
        if mod.type == "ARMATURE":
            mod.show_viewport = False
            mod.show_render = False
    if hasattr(g_obj, "shadow_terminator_geometry_offset"):
        g_obj.shadow_terminator_geometry_offset = 0.14

    g_obj[REF_SANDBOX_PROP] = json.dumps({
        "subject": "CUSTOM", "garment": g_obj.name, "body": body_obj.name,
        "armature": arm_obj.name if arm_obj else "", "custom": True,
    })
    g_obj[REF_ROLE_PROP] = "SANDBOX_GARMENT"
    if vl is not None:
        vl.update()
    return g_obj, body_obj, arm_obj, floor_obj, refit_rec


def _import_3d_file(scene, path):
    ext = path.suffix.lower()
    before = set(scene.objects)
    with bpy.context.temp_override(scene=scene):
        if ext in (".glb", ".gltf"):
            bpy.ops.import_scene.gltf(filepath=str(path), **gltf_morph.import_options(path))
        elif ext == ".obj":
            bpy.ops.wm.obj_import(filepath=str(path))
        elif ext == ".fbx":
            if hasattr(bpy.ops.wm, "fbx_import"):
                bpy.ops.wm.fbx_import(filepath=str(path))
            else:
                bpy.ops.import_scene.fbx(filepath=str(path))
        elif ext == ".stl":
            bpy.ops.wm.stl_import(filepath=str(path))
        elif ext == ".ply":
            bpy.ops.wm.ply_import(filepath=str(path))
        else:
            raise ValueError(f"Unsupported 3D garment format: {ext}")
    added = [o for o in scene.objects if o not in before]
    meshes = [o for o in added if o.type == "MESH" and o.data is not None and len(o.data.vertices) >= 3]
    merged = _merge_mesh_objects(scene, meshes, name=f"Angelo_Ref_{path.stem[:24]}")
    for o in added:
        if o != merged:
            bpy.data.objects.remove(o, do_unlink=True)
    return merged


def _import_2d_pattern_as_garment(scene, path, body_obj, arm_obj, *, view_layer=None):
    res = pat_io.import_pattern_file(str(path), scene)
    objs = res.get("objects") or []
    if not objs:
        raise ValueError(f"No valid 2D pattern panels found in {path.name}")
    merged = _merge_mesh_objects(scene, objs, name=f"Angelo_Ref_{path.stem[:24]}")
    for o in objs:
        if o != merged:
            bpy.data.objects.remove(o, do_unlink=True)
    # Position imported 2D panels directly in front of the torso before refit/drape.
    b_cos = np.array([body_obj.matrix_world @ Vector(c) for c in body_obj.bound_box], dtype=np.float64)
    center = b_cos.mean(axis=0)
    g_cos = np.array([merged.matrix_world @ Vector(c) for c in merged.bound_box], dtype=np.float64)
    g_center = g_cos.mean(axis=0)
    merged.location = Vector((center[0] - g_center[0], float(b_cos[:, 1].min()) - 0.08 - g_center[1], center[2] - g_center[2]))
    if view_layer is not None:
        view_layer.update()
    return merged


def import_custom_garment_file(scene, filepath, *, body_obj=None, arm_obj=None, cut="MENS", view_layer=None):
    """Import ANY 3D garment (.glb/.obj/.fbx/.stl/.ply) or 2D pattern (.svg/.dxf) and fit it live."""
    path = _resolve_read_path(filepath)
    ext = path.suffix.lower()
    if ext not in SUPPORTED_3D_EXTS and ext not in SUPPORTED_2D_EXTS:
        raise ValueError(f"Unsupported garment format {ext!r} (supported: {UPLOAD_FILTER_GLOB})")
    vl = view_layer or bpy.context.view_layer
    arm_obj, body_obj, floor_obj = _ensure_mannequin_for_custom(scene, body_obj, arm_obj, cut=cut, view_layer=vl)

    # Remove any prior sandbox garment cleanly before fitting the uploaded garment.
    for o in list(scene.objects):
        if o.get(REF_ROLE_PROP) == "SANDBOX_GARMENT":
            bpy.data.objects.remove(o, do_unlink=True)

    if ext in SUPPORTED_3D_EXTS:
        raw_obj = _import_3d_file(scene, path)
    else:
        raw_obj = _import_2d_pattern_as_garment(scene, path, body_obj, arm_obj, view_layer=vl)

    g_obj, body_obj, arm_obj, _fl, refit_rec = prepare_custom_garment_for_sandbox(
        scene, raw_obj, body_obj, arm_obj, duplicate=False, cut=cut, reuse_mannequin=True, view_layer=vl,
    )
    return g_obj, body_obj, arm_obj, floor_obj, {"source_file": path.name, "refit": refit_rec}


def find_custom_scene_garment(scene, selected, body_obj):
    """Find a user-selected non-sandbox 3D garment mesh in the scene for 1-click Reference Studio testing."""
    for o in (selected or ()):
        if (
            o is not None and o.type == "MESH" and o != body_obj
            and REF_SANDBOX_PROP not in o and o.data is not None and len(o.data.vertices) >= 12
        ):
            if o.name == "Cube" and len(o.data.vertices) == 8:
                continue
            return o
    return None
