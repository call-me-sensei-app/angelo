# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Confined, sandboxed temporary revision loader & leak-free cleanup for ``cad_bim_remodel_ops`` 3-way BIM/CAD sync."""

from __future__ import annotations

import contextlib

import bpy

from ...v300_path_guard import require_read_path
from ...v330_asset_io_ops import (
    _guard_images_post_import,
    _invoke_importer,
    _new_datablocks,
    _remove_datablocks,
    _snapshot_live_images,
    _snapshot_uids,
    _strip_unsafe_drivers,
)
from ...v330_asset_io_spec import infer_asset_format, scan_referenced_uris

_REV_SYNC_MAX_VERTICES = 20_000_000


def load_incoming_revision_objects(scene, *, source_path=None, staging_collection=None, cad_source_scales=None, cad_format_scales=None, cad_unit_scale_m=None):
    """Load Rev 2 elements from an existing staging collection or temporarily ingest an IFC/CAD/FBX/OBJ/GLB file."""
    if staging_collection:
        col = bpy.data.collections.get(staging_collection)
        if col is None:
            raise ValueError(f"Staging collection not found: {staging_collection}")
        objs = [o for o in col.all_objects if o.type == "MESH" and o.data is not None]
        if not objs:
            raise ValueError(f"Staging collection '{staging_collection}' contained 0 mesh elements; refusing sync.")
        return objs, None

    if not source_path:
        raise ValueError("Revision diff/sync requires source_path or staging_collection")

    fp = require_read_path(source_path, forbid_symlinks=True)
    if not fp.is_file():
        raise ValueError(f"Revision file not found: {fp}")
    ext = fp.suffix.lower()

    before_uids = _snapshot_uids()
    existing_imgs = _snapshot_live_images()
    tmp_col = bpy.data.collections.new("__Angelo_RevSync_Tmp")
    scene.collection.children.link(tmp_col)
    cleanup_state = {"tmp_col": tmp_col, "created_map": None}

    try:
        if ext == ".ifc":
            from ...arch_ifc_materialize import materialize_ifc_elements
            from ...arch_ifc_ops import parse_ifc_step
            parsed = parse_ifc_step(fp.read_text(encoding="utf-8", errors="replace"))
            created = materialize_ifc_elements(scene, parsed, cut_openings=True, organize_collections=False, instance_types=True)
            new_map = _new_datablocks(before_uids)
            cleanup_state["created_map"] = new_map
            for o in created:
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                tmp_col.objects.link(o)
            if not created:
                raise ValueError(f"Incoming IFC revision '{fp.name}' contained 0 mesh elements; refusing sync.")
            return created, cleanup_state

        if ext in {".fbx", ".obj", ".glb", ".gltf", ".stl"}:
            # Enforce the full managed asset I/O security sandbox (URI confinement, image guards, driver stripping).
            fmt = infer_asset_format(fp)
            scan_referenced_uris(fp, fmt, max_vertices=_REV_SYNC_MAX_VERTICES)
            _invoke_importer(fmt, fp)
            new_map = _new_datablocks(before_uids)
            all_new = [b for lst in new_map.values() for b in lst]
            _guard_images_post_import(existing_imgs, new_map.get("images", ()), fp.parent, all_new)
            _strip_unsafe_drivers(all_new)
            cleanup_state["created_map"] = new_map
            new_meshes = [o for o in new_map.get("objects", ()) if o.type == "MESH" and o.data is not None]
            # Quarantine ALL imported objects (including empties/lights/cameras) into tmp_col so live scene stays clean
            for o in new_map.get("objects", ()):
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                tmp_col.objects.link(o)
            if not new_meshes:
                raise ValueError(f"Incoming revision '{fp.name}' contained 0 mesh elements; refusing sync.")
            try:
                vl = getattr(getattr(bpy, "context", None), "view_layer", None)
                if vl is not None:
                    vl.update()
            except Exception:
                pass
            return new_meshes, cleanup_state

        if ext in {".dxf", ".step", ".stp", ".iges", ".igs", ".3dm"}:
            from ...cad_assembly_parse import materialize_cad_assembly, try_parse_cad_assembly
            from ...cad_import_ops import _detect_and_parse_cad, materialize_cad_object
            ext_fmt = {".dxf": "DXF", ".step": "STEP", ".stp": "STEP", ".iges": "IGES", ".igs": "IGES", ".3dm": "3DM"}.get(ext, "CAD")
            eff_sync_scale = None
            src_rec = None
            if isinstance(cad_source_scales, dict):
                try:
                    norm_fp = str(fp.resolve())
                except Exception:
                    norm_fp = str(fp)
                src_rec = cad_source_scales.get(norm_fp) or cad_source_scales.get(fp.name)
            if isinstance(src_rec, dict):
                if not src_rec.get("auto_units", False) and src_rec.get("scale_m") is not None and float(src_rec["scale_m"]) > 0.0:
                    eff_sync_scale = float(src_rec["scale_m"])
            elif isinstance(cad_format_scales, dict) and ext_fmt in cad_format_scales:
                f_rec = cad_format_scales[ext_fmt] or {}
                if not f_rec.get("auto_units", False) and f_rec.get("scale_m") is not None and float(f_rec["scale_m"]) > 0.0:
                    eff_sync_scale = float(f_rec["scale_m"])
            elif cad_unit_scale_m is not None and float(cad_unit_scale_m) > 0.0 and not isinstance(cad_format_scales, dict) and not isinstance(cad_source_scales, dict):
                eff_sync_scale = float(cad_unit_scale_m)
            created = []
            if ext in {".dxf", ".3dm"}:
                asm = try_parse_cad_assembly({"filepath": str(fp), "format": "AUTO"}, eff_sync_scale, 24)
                if asm is not None:
                    _fmt, asm_parts, dims_meta, _nv, _nf, _ne = asm
                    created = materialize_cad_assembly(scene, "__Angelo_RevSync_Asm", asm_parts, dims_meta, create_dims=False)
            if not created:
                fmt, verts, faces, edges = _detect_and_parse_cad(str(fp), None, "AUTO", eff_sync_scale)
                if verts:
                    dims_meta = {"format": fmt, "min_m": [0, 0, 0], "max_m": [0, 0, 0], "size_m": [0, 0, 0], "size_mm": [0, 0, 0]}
                    ob, _dim = materialize_cad_object(scene, fp.stem, verts, faces, edges, dims_meta, create_dims=False)
                    created = [ob]
            new_map = _new_datablocks(before_uids)
            cleanup_state["created_map"] = new_map
            for o in new_map.get("objects", ()):
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                tmp_col.objects.link(o)
            mesh_objs = [o for o in created if o.type == "MESH" and o.data is not None]
            if not mesh_objs:
                raise ValueError(f"Incoming CAD revision '{fp.name}' contained 0 mesh elements; refusing sync.")
            try:
                vl = getattr(getattr(bpy, "context", None), "view_layer", None)
                if vl is not None:
                    vl.update()
            except Exception:
                pass
            return mesh_objs, cleanup_state

        raise ValueError(f"Unsupported revision format: {ext}")
    except Exception:
        if cleanup_state["created_map"] is None:
            cleanup_state["created_map"] = _new_datablocks(before_uids)
        cleanup_temp_collection(cleanup_state)
        raise


def cleanup_temp_collection(cleanup_state):
    """Remove all temporary revision objects & unreferenced imported datablocks with zero live-scene leaks."""
    if cleanup_state is None:
        return
    # Accept either dict cleanup_state or legacy direct Collection reference
    if isinstance(cleanup_state, dict):
        tmp_col = cleanup_state.get("tmp_col")
        created_map = cleanup_state.get("created_map") or {}
    else:
        tmp_col = cleanup_state
        created_map = {}

    # 1. Remove every temporary imported object (meshes, empties, cameras, lights, armatures, etc.)
    temp_objs = []
    if tmp_col is not None:
        with contextlib.suppress(ReferenceError):
            temp_objs.extend(list(tmp_col.objects))
    for o in created_map.get("objects", ()):
        with contextlib.suppress(ReferenceError):
            if o not in temp_objs:
                temp_objs.append(o)
    if temp_objs:
        _remove_datablocks(temp_objs)

    # 2. Remove temporary collections created during import (including tmp_col)
    temp_cols = []
    if tmp_col is not None:
        temp_cols.append(tmp_col)
    for c in created_map.get("collections", ()):
        if c not in temp_cols:
            temp_cols.append(c)
    if temp_cols:
        _remove_datablocks(temp_cols)

    # 3. Remove unreferenced datablocks created by the import (2 passes so freed materials release images/textures)
    for _pass in range(2):
        orphan_blocks = []
        for attr, blocks in created_map.items():
            if attr in {"objects", "collections"}:
                continue
            for b in blocks:
                with contextlib.suppress(ReferenceError):
                    if getattr(b, "users", 1) == 0:
                        orphan_blocks.append(b)
        if not orphan_blocks:
            break
        _remove_datablocks(orphan_blocks)
