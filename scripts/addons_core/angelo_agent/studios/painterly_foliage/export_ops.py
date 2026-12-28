# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic GLB / FBX export & glTF manifest verification for baked Painterly Foliage assets (bpy)."""

import json
import os
from pathlib import Path
import struct
import uuid

import bpy

from . import build_ops, shader_builder


def inspect_glb_manifest(glb_path):
    """Parse written .glb JSON chunk to verify alphaMode==MASK, NORMAL, COLOR_0 & custom attributes."""
    raw = Path(glb_path).read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        return {"valid": False, "error": "Not a binary glTF container"}
    jlen = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20:20 + jlen].decode("utf-8"))
    mats = doc.get("materials") or []
    alpha_modes = [m.get("alphaMode", "OPAQUE") for m in mats]
    attrs = [sorted((prim.get("attributes") or {}).keys()) for m in (doc.get("meshes") or []) for prim in (m.get("primitives") or [])]
    return {
        "valid": True,
        "bytes": len(raw),
        "materials": len(mats),
        "nodes": len(doc.get("nodes") or []),
        "alpha_modes": alpha_modes,
        "has_mask_material": "MASK" in alpha_modes,
        "primitive_attributes": attrs,
    }


def export_baked_assets(context, lod_objs, trunk_obj, ramp, base_name, fmt, out_dir, out_file, preexisted):
    """Atomically export ALL baked LODs (+ Principled-bark trunk copy if present) via temp sibling + os.replace."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = ".glb" if fmt == "GLB" else ".fbx"
    tmp_file = out_dir / f".{out_file.stem}.{uuid.uuid4().hex[:8]}.tmp{ext}"

    vl = getattr(context, "view_layer", None)
    vl_objs = list(vl.objects) if vl is not None else list(context.scene.objects)
    prev_sel = [o for o in vl_objs if o.select_get()]
    prev_act = vl.objects.active if vl is not None else None

    tmp_trunk = tmp_trunk_mesh = None
    export_targets = list(lod_objs)
    if trunk_obj is not None and trunk_obj.name in bpy.data.objects and trunk_obj.data is not None:
        tmp_trunk_mesh = trunk_obj.data.copy()
        tmp_trunk_mesh.name = f"__pf_exp_trunk_{uuid.uuid4().hex[:6]}"
        tmp_trunk_mesh.materials.clear()
        tmp_trunk_mesh.materials.append(shader_builder.build_game_ready_bark_material(f"{base_name}_GameBarkMat", ramp))
        tmp_trunk = bpy.data.objects.new(f"{base_name}_Trunk", tmp_trunk_mesh)
        tmp_trunk.matrix_world = trunk_obj.matrix_world.copy()
        build_ops.editable_collection_for(context, lod_objs[0]).objects.link(tmp_trunk)
        export_targets.append(tmp_trunk)

    prev_hidden = {o.name: bool(o.hide_viewport) for o in lod_objs}
    try:
        for o in vl_objs:
            o.select_set(False)
        for o in export_targets:
            o.hide_viewport = False
            o.select_set(True)
        if vl is not None:
            vl.objects.active = lod_objs[0]

        if fmt == "GLB":
            bpy.ops.export_scene.gltf(
                filepath=str(tmp_file),
                use_selection=True,
                export_format="GLB",
                export_normals=True,
                export_materials="EXPORT",
                export_vertex_color="ACTIVE",
                export_all_vertex_colors=True,
                export_attributes=True,
                export_draco_mesh_compression_enable=False,
            )
            glb_info = inspect_glb_manifest(tmp_file)
            if not glb_info.get("valid") or not glb_info.get("has_mask_material"):
                raise RuntimeError(f"glTF export did not emit valid alphaMode=MASK: {glb_info}")
            os.replace(tmp_file, out_file)
            export_report = {"format": "GLB", "path": str(out_file), **glb_info}
        else:
            bpy.ops.export_scene.fbx(
                filepath=str(tmp_file),
                use_selection=True,
                mesh_smooth_type="FACE",
                path_mode="COPY",
                embed_textures=True,
                use_custom_props=False,
            )
            os.replace(tmp_file, out_file)
            export_report = {"format": "FBX", "path": str(out_file), "bytes": out_file.stat().st_size}

        if not preexisted and isinstance(getattr(context, "disk_journal", None), list):
            context.disk_journal.append(str(out_file))
        return export_report
    finally:
        if tmp_file.exists() and not tmp_file.is_symlink():
            try:
                tmp_file.unlink()
            except OSError:
                pass
        if tmp_trunk is not None and tmp_trunk.name in bpy.data.objects:
            bpy.data.objects.remove(tmp_trunk, do_unlink=True)
        if tmp_trunk_mesh is not None and tmp_trunk_mesh.name in bpy.data.meshes and tmp_trunk_mesh.users == 0:
            bpy.data.meshes.remove(tmp_trunk_mesh)
        for oname, was_hidden in prev_hidden.items():
            o = bpy.data.objects.get(oname)
            if o is not None:
                o.hide_viewport = was_hidden
        for o in vl_objs:
            if o.name in bpy.data.objects:
                o.select_set(o in prev_sel)
        if vl is not None and (prev_act is None or prev_act.name in bpy.data.objects):
            vl.objects.active = prev_act
