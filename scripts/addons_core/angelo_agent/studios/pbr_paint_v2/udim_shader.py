# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UDIM 1002+ shader wiring and typed brush-library operations for pbr_paint_ops."""

from ...action_context import _readback
from ...refusal_codes import RefusalError
from ... import v300_path_guard
from . import abr_parser, brush_library
from .brush_spec import resolve_brush_config


def wire_extra_udim_channel(nt, base_sock, extra_imgs, base_y):
    """Chain UV-tile-selected extra UDIM images (1002+) onto ``base_sock`` so Cycles/EEVEE render them."""
    if not extra_imgs:
        return base_sock
    uv_node = nt.nodes.new("ShaderNodeTexCoord")
    uv_node.location = (-1040, base_y)
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-860, base_y)
    nt.links.new(uv_node.outputs["UV"], sep.inputs["Vector"])
    cur_sock = base_sock
    for idx, (t_str, img) in enumerate(sorted(extra_imgs.items())):
        tid = int(t_str)
        iu, iv = (tid - 1001) % 10, (tid - 1001) // 10
        y_off = base_y - (idx + 1) * 140
        mapping = nt.nodes.new("ShaderNodeMapping")
        mapping.location = (-700, y_off)
        mapping.inputs["Location"].default_value = (-float(iu), -float(iv), 0.0)
        nt.links.new(uv_node.outputs["UV"], mapping.inputs["Vector"])
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        tex.extension = "CLIP"
        tex.label = f"UDIM {t_str}"
        tex.location = (-480, y_off)
        nt.links.new(mapping.outputs["Vector"], tex.inputs["Vector"])
        fl_u, cmp_u = nt.nodes.new("ShaderNodeMath"), nt.nodes.new("ShaderNodeMath")
        fl_u.operation, cmp_u.operation = "FLOOR", "COMPARE"
        cmp_u.inputs[1].default_value, cmp_u.inputs[2].default_value = float(iu), 0.01
        nt.links.new(sep.outputs["X"], fl_u.inputs[0])
        nt.links.new(fl_u.outputs["Value"], cmp_u.inputs[0])
        fl_v, cmp_v = nt.nodes.new("ShaderNodeMath"), nt.nodes.new("ShaderNodeMath")
        fl_v.operation, cmp_v.operation = "FLOOR", "COMPARE"
        cmp_v.inputs[1].default_value, cmp_v.inputs[2].default_value = float(iv), 0.01
        nt.links.new(sep.outputs["Y"], fl_v.inputs[0])
        nt.links.new(fl_v.outputs["Value"], cmp_v.inputs[0])
        in_tile = nt.nodes.new("ShaderNodeMath")
        in_tile.operation = "MULTIPLY"
        nt.links.new(cmp_u.outputs["Value"], in_tile.inputs[0])
        nt.links.new(cmp_v.outputs["Value"], in_tile.inputs[1])
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.location = (-280 + idx * 40, y_off)
        nt.links.new(in_tile.outputs["Value"], mix.inputs["Factor"])
        nt.links.new(cur_sock, mix.inputs["A"])
        nt.links.new(tex.outputs["Color"], mix.inputs["B"])
        cur_sock = mix.outputs["Result"]
    return cur_sock


def apply_brush_library_op(context, obj, operation, params, scene_obj, is_staged):
    """Execute LIST_BRUSHES, IMPORT_BRUSHES, SAVE_BRUSH_PRESET, or DELETE_BRUSH_PRESET (stage-safe)."""
    op = params["operation"]
    if op == "LIST_BRUSHES":
        lib = brush_library.list_brush_library(
            scene_obj, offset=int(params.get("page_offset", 0)), limit=int(params.get("page_limit", 50)),
        )
        return _readback(obj, operation, pbr_stack={"operation": op, "brush_library": lib})
    if op == "IMPORT_BRUSHES":
        resolved = v300_path_guard.require_read_path(params["filepath"], forbid_symlinks=True)
        sync_bl = bool(params.get("sync_blender_brushes", False))
        try:
            rep = brush_library.import_brushes_from_path(
                resolved, scene_obj, sync_blender_brushes=sync_bl, dry_run=is_staged,
            )
        except abr_parser.BrushImportError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        if is_staged and hasattr(context, "extras"):
            context.extras.setdefault("v400_pbr_brush_lib_ops", []).append({
                "op": "IMPORT_BRUSHES", "filepath": str(resolved), "sync_blender_brushes": sync_bl,
            })
        lib = brush_library.list_brush_library(scene_obj, offset=0, limit=50)
        return _readback(obj, operation, pbr_stack={
            "operation": op, "staged_commit": is_staged, "import_report": rep, "brush_library": lib,
        })
    if op == "SAVE_BRUSH_PRESET":
        pname = str(params["preset_name"]).strip()
        flat = {"stencil": params.get("stencil")}
        for k in ("brush_hardness", "brush_flow", "opacity"):
            if params.get(k) is not None:
                flat[k] = params[k]
        scene_lib = brush_library.load_scene_brush_library(scene_obj)
        try:
            cfg, hrd, flw, opc = resolve_brush_config(
                params.get("brush_preset"), params.get("brush"), flat, scene_presets=scene_lib["presets"], strict=True,
            )
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        if is_staged:
            pid = f"USR_{pname.upper()[:18]}_STAGED"
            if hasattr(context, "extras"):
                context.extras.setdefault("v400_pbr_brush_lib_ops", []).append({
                    "op": "SAVE_BRUSH_PRESET", "name": pname, "cfg": cfg,
                    "hardness": hrd, "flow": flw, "opacity": opc,
                })
        else:
            pid = brush_library.save_user_preset(scene_obj, pname, cfg, hardness=hrd, flow=flw, opacity=opc)
        return _readback(obj, operation, pbr_stack={
            "operation": op, "preset_id": pid, "staged_commit": is_staged,
            "brush_library": brush_library.list_brush_library(scene_obj, offset=0, limit=50),
        })
    pname = str(params["preset_name"]).strip()
    if is_staged:
        lib = brush_library.load_scene_brush_library(scene_obj)
        if pname in brush_library.BUILTIN_PRESETS:
            raise RefusalError(f"Cannot delete built-in brush preset {pname!r}", code="VALIDATION")
        if pname not in lib["presets"]:
            raise RefusalError(f"Brush preset {pname!r} not found in scene library", code="VALIDATION")
        if hasattr(context, "extras"):
            context.extras.setdefault("v400_pbr_brush_lib_ops", []).append({
                "op": "DELETE_BRUSH_PRESET", "name": pname,
            })
    else:
        try:
            brush_library.delete_user_preset(scene_obj, pname)
        except (ValueError, KeyError) as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
    return _readback(obj, operation, pbr_stack={
        "operation": op, "deleted_preset": pname, "staged_commit": is_staged,
        "brush_library": brush_library.list_brush_library(scene_obj, offset=0, limit=50),
    })


def commit_brush_library_ops(stage, live_scene, undo_journal=None):
    """Apply queued staged brush-library operations onto ``live_scene`` with undo rollback."""
    ops = stage.extras.get("v400_pbr_brush_lib_ops") or ()
    if not ops or live_scene is None:
        return
    prop = brush_library.SCENE_BRUSH_LIB_PROP
    had, prev = prop in live_scene, live_scene.get(prop)
    if undo_journal is not None:
        def _rb(sc=live_scene, h=had, p=prev):
            if h:
                sc[prop] = p
            else:
                sc.pop(prop, None)
        undo_journal.append(_rb)
    for item in ops:
        kind = item.get("op")
        if kind == "IMPORT_BRUSHES":
            brush_library.import_brushes_from_path(
                item["filepath"], live_scene, sync_blender_brushes=bool(item.get("sync_blender_brushes", False)),
            )
        elif kind == "SAVE_BRUSH_PRESET":
            brush_library.save_user_preset(
                live_scene, item["name"], item["cfg"],
                hardness=item["hardness"], flow=item["flow"], opacity=item["opacity"],
            )
        elif kind == "DELETE_BRUSH_PRESET":
            brush_library.delete_user_preset(live_scene, item["name"])
