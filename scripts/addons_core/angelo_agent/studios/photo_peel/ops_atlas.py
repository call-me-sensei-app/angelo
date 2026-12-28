# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Photo Peel Studio PBR Atlas planning, 8/16-bit export, and tiled-UV-safe consolidated mesh baking."""

import json
import math
from pathlib import Path

import bpy
import numpy as np

from ... import image_to_pbr_blender as ibl
from ...image_to_pbr_filters import encode_png_rgba
from ...image_to_pbr_ops import _atomic_write_bytes
from ...image_to_pbr_spec import resolved_pbr_params
from ...pbr_bake_maps import ensure_uv_map
from ...refusal_codes import RefusalError
from ...v300_path_guard import require_write_path, safe_filename
from . import atlas as atlas_mod

ATLAS_UV_NAME = "PhotoPeel_Atlas"
PEEL_UV_NAME = "PhotoPeel"


def _narrow_workspace_write_path(raw_dir, workspace_root):
    """Confine an output directory to ``workspace_root`` when given, raising ``RefusalError(code='READ_ONLY')``."""
    ws = str(workspace_root or "").strip()
    if ws:
        from ...v330_domain_nodes_scene_spec import validate_workspace_path
        try:
            raw_dir = validate_workspace_path(raw_dir, ws)
        except ValueError as err:
            raise RefusalError(str(err), code="READ_ONLY") from err
    return require_write_path(raw_dir, forbid_symlinks=True)


def _select_atlas_swatches(palette, swatch_names=None):
    all_sw = palette.get("swatches") or {}
    if not all_sw:
        raise RefusalError("No swatches in Photo Peel palette to pack into an atlas", code="VALIDATION")
    names = list(swatch_names) if swatch_names else list(all_sw.keys())
    selected = []
    for nm in names:
        if nm not in all_sw:
            raise RefusalError(f"Swatch '{nm}' not found in Photo Peel palette", code="STALE_DEPENDENCY")
        selected.append(all_sw[nm])
    return selected


def read_swatch_maps(sw_entry):
    """Load packed/live Blender Image maps for one swatch into bottom-up float32 NumPy arrays."""
    maps_meta = sw_entry.get("maps") or {}
    out = {"_normal_format": str(sw_entry.get("normal_format") or "OPENGL").upper()}
    for key in ("BASE_COLOR", "NORMAL", "ROUGHNESS", "AO", "HEIGHT", "METALLIC"):
        iname = maps_meta.get(key)
        if not iname:
            continue
        img = bpy.data.images.get(iname)
        if img is None:
            continue
        rgba, _ = ibl.read_blender_image_rgba(img)
        if key == "BASE_COLOR":
            out[key] = rgba
        elif key == "NORMAL":
            out[key] = rgba[..., :3]
        else:
            out[key] = rgba[..., 0]
    return out


def op_plan_atlas(context, params, *, load_palette_fn):
    scene = getattr(context, "scene", None) or bpy.context.scene
    palette = load_palette_fn(scene)
    selected = _select_atlas_swatches(palette, params.get("swatch_names"))
    items = [{"id": sw["name"], "w": int(sw.get("width", 512)), "h": int(sw.get("height", 512))} for sw in selected]
    plan = atlas_mod.pack_maxrects_bssf(
        items,
        max_size=int(params.get("atlas_resolution", 2048)),
        power_of_two=bool(params.get("power_of_two", True)),
        padding=int(params.get("padding", 8)),
        allow_rotate=bool(params.get("allow_rotate", True)),
    )
    warnings = []
    if float(plan.get("scale", 1.0)) < 0.999:
        warnings.append(f"Swatches scaled uniformly by {plan['scale']:.2f}x to fit atlas_resolution={params.get('atlas_resolution', 2048)}")
    return {
        "ok": True,
        "operation": "PLAN_ATLAS",
        "swatch_count": len(selected),
        "plan": plan,
        "warnings": warnings,
    }


def _bake_atlas_onto_mesh(obj, plan, atlas_maps, atlas_name, normal_format, *, read_face_swatches_fn, bake_tiled_mode="KEEP_TILED"):
    """Bake a single consolidated PBR Atlas material onto ``obj`` using a dedicated non-destructive UV layer."""
    mesh = obj.data
    ensure_uv_map(obj)
    # Always read source UVs from PhotoPeel (if painted) or first original UV layer so double-bake is 100% idempotent!
    src_uv = mesh.uv_layers.get(PEEL_UV_NAME) or next((u for u in mesh.uv_layers if u.name != ATLAS_UV_NAME), mesh.uv_layers.active)
    atlas_uv = mesh.uv_layers.get(ATLAS_UV_NAME) or mesh.uv_layers.new(name=ATLAS_UV_NAME)

    # Copy source UVs into atlas_uv for every loop first so untouched faces stay intact
    n_loops = len(mesh.loops)
    buf = np.empty(n_loops * 2, dtype=np.float32)
    src_uv.data.foreach_get("uv", buf)
    atlas_uv.data.foreach_set("uv", buf)
    mesh.uv_layers.active = atlas_uv
    mesh.uv_layers.active_render = atlas_uv

    # Create or reuse consolidated PBR Atlas material (avoids leaking duplicate materials on re-bake!)
    stem = safe_filename(atlas_name or "PhotoPeelAtlas", fallback="PhotoPeelAtlas", max_len=36)
    mat_name = f"PeelAtlas_{stem}_PBR"
    existing = bpy.data.materials.get(mat_name)
    if existing is not None and existing.library is None and getattr(existing, "override_library", None) is None:
        mat = existing
        reuse = existing if (existing.users - int(existing.use_fake_user)) <= 1 else None
    else:
        mat = bpy.data.materials.new(name=mat_name)
        reuse = None
    if mat.node_tree is None:
        mat.use_nodes = True

    old_imgs, old_pom_grps = ibl.collect_owned_resources(reuse)
    ibl.detach_owned_pom_groups(reuse)

    imgs = {
        "BASE_COLOR": ibl.write_blender_image(
            f"{stem}_BaseColor", atlas_maps["BASE_COLOR"], non_color=False, float_buffer=False,
            pack=True, owned_img=ibl.find_owned_image(reuse, "BASE_COLOR"),
        ),
        "NORMAL": ibl.write_blender_image(
            f"{stem}_Normal", atlas_maps["NORMAL"], non_color=True, float_buffer=True,
            pack=True, owned_img=ibl.find_owned_image(reuse, "NORMAL"),
        ),
        "ROUGHNESS": ibl.write_blender_image(
            f"{stem}_Roughness", atlas_maps["ROUGHNESS"], non_color=True, float_buffer=False,
            pack=True, owned_img=ibl.find_owned_image(reuse, "ROUGHNESS"),
        ),
        "AO": ibl.write_blender_image(
            f"{stem}_AO", atlas_maps["AO"], non_color=True, float_buffer=False,
            pack=True, owned_img=ibl.find_owned_image(reuse, "AO"),
        ),
        "HEIGHT": ibl.write_blender_image(
            f"{stem}_Height", atlas_maps["HEIGHT"], non_color=True, float_buffer=True,
            pack=True, owned_img=ibl.find_owned_image(reuse, "HEIGHT"),
        ),
        "METALLIC": (
            ibl.write_blender_image(
                f"{stem}_Metallic", atlas_maps["METALLIC"], non_color=True, float_buffer=False,
                pack=True, owned_img=ibl.find_owned_image(reuse, "METALLIC"),
            )
            if atlas_maps.get("METALLIC") is not None else None
        ),
        "SOURCE": None,
        "_has_alpha": bool(float(np.min(atlas_maps["BASE_COLOR"][..., 3])) < 0.995),
    }
    cfg = resolved_pbr_params({
        "normal_format": normal_format,
        "displacement_mode": "BUMP_ONLY",
        "displacement_scale": 0.0,
        "uv_scale": [1.0, 1.0],
        "ao_strength": 1.0,
        "invert_height": False,
        "generate_metallic": bool(atlas_maps.get("METALLIC") is not None),
    })
    pom_grp = ibl.build_pbr_shader_tree(mat, imgs, cfg, uv_map=ATLAS_UV_NAME, stage=None)
    keep_imgs = [imgs[k] for k in ("BASE_COLOR", "NORMAL", "ROUGHNESS", "AO", "HEIGHT", "METALLIC") if imgs.get(k) is not None]
    ibl.cleanup_orphaned_resources(old_imgs, old_pom_grps, keep_imgs, keep_pom_grp=pom_grp, stage=None)

    atlas_slot = -1
    for idx, slot in enumerate(obj.material_slots):
        if slot.material == mat:
            atlas_slot = idx
            break
    if atlas_slot < 0:
        obj.data.materials.append(mat)
        atlas_slot = len(obj.data.materials) - 1

    place_by_id = {p["id"]: p for p in plan["placements"]}
    face_swatches = read_face_swatches_fn(obj)
    mode_u = str(bake_tiled_mode or "KEEP_TILED").upper()

    remapped = 0
    repeating_kept_tiled = 0
    squashed_tiled = 0
    untouched = 0
    for fi, poly in enumerate(mesh.polygons):
        sw_name = face_swatches.get(fi)
        if not sw_name:
            # Also match swatch materials assigned manually if not in attributes
            if 0 <= poly.material_index < len(obj.material_slots):
                m_cur = obj.material_slots[poly.material_index].material
                if m_cur is not None and m_cur.get("angelo_peel_swatch_name") in place_by_id:
                    sw_name = m_cur.get("angelo_peel_swatch_name")
        if not sw_name or sw_name not in place_by_id:
            untouched += 1
            continue

        pl = place_by_id[sw_name]
        u0, v0, u1, v1 = float(pl["u0"]), float(pl["v0"]), float(pl["u1"]), float(pl["v1"])
        rot = bool(pl.get("rotated", False))
        du, dv = u1 - u0, v1 - v0

        l_uvs = [src_uv.data[li].uv for li in poly.loop_indices]
        us = [float(uv[0]) for uv in l_uvs]
        vs = [float(uv[1]) for uv in l_uvs]
        u_min, u_max = min(us), max(us)
        v_min, v_max = min(vs), max(vs)
        cu = math.floor(u_min + 1e-5)
        cv = math.floor(v_min + 1e-5)
        fits_single_tile = (u_max <= cu + 1.0 + 1e-4) and (v_max <= cv + 1.0 + 1e-4)

        if not fits_single_tile and mode_u != "SQUASH_FIT":
            # Never silently squash or smear repeating/straddling faces — keep them on their tiling swatch!
            repeating_kept_tiled += 1
            continue

        u_span = max(u_max - u_min, 1e-6)
        v_span = max(v_max - v_min, 1e-6)
        if not fits_single_tile:
            squashed_tiled += 1

        for li, uv_raw in zip(poly.loop_indices, l_uvs):
            if fits_single_tile:
                lu = max(0.0, min(1.0, float(uv_raw[0]) - cu))
                lv = max(0.0, min(1.0, float(uv_raw[1]) - cv))
            else:
                lu = max(0.0, min(1.0, (float(uv_raw[0]) - u_min) / u_span))
                lv = max(0.0, min(1.0, (float(uv_raw[1]) - v_min) / v_span))
            if rot:
                lu, lv = lv, 1.0 - lu
            atlas_uv.data[li].uv = (u0 + lu * du, v0 + lv * dv)
        poly.material_index = atlas_slot
        remapped += 1

    mesh.update()
    return {
        "material": mat.name,
        "uv_layer": ATLAS_UV_NAME,
        "target_object": obj.name,
        "remapped_faces": remapped,
        "repeating_faces_kept_tiled": repeating_kept_tiled,
        "squashed_tiled_faces": squashed_tiled,
        "untouched_faces": untouched,
    }


def op_build_atlas(
    context,
    params,
    *,
    load_palette_fn,
    resolve_target_fn,
    require_editable_mesh_fn,
    read_face_swatches_fn,
):
    scene = getattr(context, "scene", None) or bpy.context.scene
    palette = load_palette_fn(scene)
    selected = _select_atlas_swatches(palette, params.get("swatch_names"))

    out_dir_raw = str(params.get("output_dir") or "").strip()
    bake_mesh = bool(params.get("bake_to_mesh", False))
    if not out_dir_raw and not bake_mesh:
        raise RefusalError(
            "BUILD_ATLAS requires output_dir (to export atlas PNGs) and/or bake_to_mesh=True",
            code="VALIDATION",
        )

    # Validate ALL targets, paths, and swatch images BEFORE writing a single byte to disk!
    bake_obj = None
    if bake_mesh:
        bake_obj = resolve_target_fn(context, params.get("target_object"), require_explicit=not getattr(context, "is_live_card", False))
        require_editable_mesh_fn(bake_obj)

    out_dir = None
    if out_dir_raw:
        out_dir = _narrow_workspace_write_path(out_dir_raw, params.get("workspace_root"))

    swatches_maps = {}
    missing_swatches = []
    formats_seen = set()
    for sw in selected:
        maps = read_swatch_maps(sw)
        if "BASE_COLOR" not in maps:
            missing_swatches.append(sw["name"])
        else:
            swatches_maps[sw["name"]] = maps
            formats_seen.add(maps["_normal_format"])
    if missing_swatches:
        raise RefusalError(
            f"Swatch(es) missing packed PBR textures (re-extract before building atlas): {', '.join(missing_swatches)}",
            code="STALE_DEPENDENCY",
        )

    req_nfmt = params.get("normal_format")
    if req_nfmt:
        normal_format = "DIRECTX" if str(req_nfmt).upper() == "DIRECTX" else "OPENGL"
    elif len(formats_seen) == 1:
        normal_format = next(iter(formats_seen))
    else:
        normal_format = "OPENGL"

    items = [{"id": sw["name"], "w": int(sw.get("width", 512)), "h": int(sw.get("height", 512))} for sw in selected]
    plan = atlas_mod.pack_maxrects_bssf(
        items,
        max_size=int(params.get("atlas_resolution", 2048)),
        power_of_two=bool(params.get("power_of_two", True)),
        padding=int(params.get("padding", 8)),
        allow_rotate=bool(params.get("allow_rotate", True)),
    )
    atlas_maps = atlas_mod.composite_pbr_atlas(plan, swatches_maps, normal_format=normal_format, bottom_up=True)
    atlas_name = safe_filename(params.get("atlas_name") or "PhotoPeelAtlas", fallback="PhotoPeelAtlas", max_len=40)

    warnings = []
    if float(plan.get("scale", 1.0)) < 0.999:
        warnings.append(f"Swatches downscaled by {plan['scale']:.2f}x to fit atlas_resolution={params.get('atlas_resolution', 2048)}")
    if len(formats_seen) > 1:
        warnings.append(f"Mixed OpenGL/DirectX swatch normal maps were automatically normalized to {normal_format}")

    written = {}
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        hi_bit = bool(params.get("high_bit_depth", True))
        overwrite = bool(params.get("overwrite", True))
        specs = [
            ("BASE_COLOR", "BaseColor", 8),
            ("NORMAL", "Normal", 16 if hi_bit else 8),
            ("ROUGHNESS", "Roughness", 8),
            ("AO", "AO", 8),
            ("HEIGHT", "Height", 16 if hi_bit else 8),
        ]
        if atlas_maps.get("METALLIC") is not None:
            specs.append(("METALLIC", "Metallic", 8))
        if bool(params.get("pack_orm", True)):
            specs.append(("ORM", "ORM", 8))

        for key, suffix, bpp in specs:
            fp = out_dir / f"{atlas_name}_{suffix}.png"
            if fp.exists() and not overwrite:
                continue
            arr = atlas_maps[key]
            raw = encode_png_rgba(arr, flip_y=True, bit_depth=bpp)
            _atomic_write_bytes(fp, raw)
            written[key] = str(fp)

        manifest_fp = out_dir / f"{atlas_name}_atlas.json"
        if not manifest_fp.exists() or overwrite:
            manifest = {
                "version": 1,
                "atlas_name": atlas_name,
                "width": plan["width"],
                "height": plan["height"],
                "origin": "bottom_left",
                "padding": plan["padding"],
                "normal_format": normal_format,
                "utilization": plan["utilization"],
                "scale": plan["scale"],
                "files": {k: Path(v).name for k, v in written.items()},
                "swatches": plan["placements"],
            }
            _atomic_write_bytes(manifest_fp, json.dumps(manifest, indent=2).encode("utf-8"))
            written["MANIFEST"] = str(manifest_fp)

    baked = None
    if bake_obj is not None:
        baked = _bake_atlas_onto_mesh(
            bake_obj, plan, atlas_maps, atlas_name, normal_format,
            read_face_swatches_fn=read_face_swatches_fn,
            bake_tiled_mode=str(params.get("bake_tiled_mode") or "KEEP_TILED"),
        )
        if baked["repeating_faces_kept_tiled"] > 0:
            warnings.append(
                f"{baked['repeating_faces_kept_tiled']} repeating/tiled face(s) stayed on their tiling swatch material "
                "to prevent UV stretching/smearing (pass bake_tiled_mode='SQUASH_FIT' to force-fit into 1 atlas tile)."
            )

    return {
        "ok": True,
        "operation": "BUILD_ATLAS",
        "atlas_name": atlas_name,
        "normal_format": normal_format,
        "plan": plan,
        "files": written,
        "baked": baked,
        "warnings": warnings,
        "external_effects": [f"write_dir:{out_dir}"] if written else [],
    }
