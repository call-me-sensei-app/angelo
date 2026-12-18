# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenPBR Surface compiler, MaterialX .mtlx I/O, ray-marched POM node group & preview swatches."""

from pathlib import Path

import bmesh
import bpy
from mathutils import Euler
import numpy as np

from . import color_spaces
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path
from .materialx_io import openpbr_to_mtlx_xml, parse_mtlx_xml, read_mtlx_file, read_openpbr_from_material, sync_openpbr_to_principled
from .openpbr_pom import (  # noqa: F401
    _build_pom_node_group,
    _ensure_pom_height_image,
    _mnode,
    _vnode,
    record_pom_vector_link,
    remove_pom_nodes,
)
from .openpbr_spec import OPENPBR_PRESETS, OPENPBR_PROP, POM_GROUP_PREFIX


def _track(context, block):
    if context is not None and hasattr(context, "track_id") and block is not None:
        context.track_id(block)
        if getattr(block, "node_tree", None) is not None:
            context.owned_ids.add(block.node_tree)
    return block


def _resolve_material(obj, material_name=None, create_name="Angelo_OpenPBR", context=None):
    owned = getattr(context, "owned_ids", ()) if context is not None else ()
    is_staged = context is not None and hasattr(context, "track_id")
    mat = bpy.data.materials.get(material_name) if material_name else None
    if mat is None and material_name is None and obj is not None and obj.type == "MESH":
        mat = obj.active_material
    if is_staged:
        if mat is not None and mat not in owned:
            mat = _track(context, mat.copy())
        elif mat is None:
            mat = _track(context, bpy.data.materials.new(material_name or create_name))
        if mat.node_tree is None:
            mat.use_nodes = True
        context.owned_ids.add(mat.node_tree)
        return mat
    if mat is None:
        mat = bpy.data.materials.new(material_name or create_name)
    return mat


def _assign_material(obj, mat):
    if obj is None or obj.type != "MESH" or mat is None:
        return
    if not obj.data.materials:
        obj.data.materials.append(mat)
    else:
        obj.data.materials[0] = mat


def render_material_swatch(mat, out_path, size=128):
    """Render an isolated studio material preview swatch PNG using an ephemeral temp scene."""
    out_file = require_write_path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_scene = tmp_mesh = tmp_cam_data = tmp_light_data = world = None
    sphere_obj = cam_obj = light_obj = None
    try:
        tmp_scene = bpy.data.scenes.new("__Angelo_Swatch_Scene")
        tmp_mesh = bpy.data.meshes.new("__Angelo_Swatch_Sphere")
        tmp_cam_data = bpy.data.cameras.new("__Angelo_Swatch_Cam")
        tmp_light_data = bpy.data.lights.new("__Angelo_Swatch_Light", type="AREA")
        bm = bmesh.new()
        try:
            bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=0.85)
            for f in bm.faces:
                f.smooth = True
            bm.to_mesh(tmp_mesh)
        finally:
            bm.free()
        tmp_mesh.materials.append(mat)

        sphere_obj = bpy.data.objects.new("__Angelo_Swatch_Obj", tmp_mesh)
        cam_obj = bpy.data.objects.new("__Angelo_Swatch_CamObj", tmp_cam_data)
        light_obj = bpy.data.objects.new("__Angelo_Swatch_LightObj", tmp_light_data)
        for o in (sphere_obj, cam_obj, light_obj):
            tmp_scene.collection.objects.link(o)
        cam_obj.location, cam_obj.rotation_euler = (0.0, -2.55, 0.35), Euler((1.43, 0.0, 0.0), "XYZ")
        light_obj.location, light_obj.rotation_euler = (1.9, -2.1, 2.3), Euler((0.8, 0.3, 0.7), "XYZ")
        tmp_light_data.energy, tmp_light_data.size = 260.0, 1.6
        world = bpy.data.worlds.new("__Angelo_Swatch_World")
        world.use_nodes = True
        bg = world.node_tree.nodes.get("Background")
        if bg is not None:
            bg.inputs["Color"].default_value, bg.inputs["Strength"].default_value = (0.14, 0.15, 0.17, 1.0), 0.8
        tmp_scene.world, tmp_scene.camera = world, cam_obj
        tmp_scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in [
            e.identifier for e in tmp_scene.render.bl_rna.properties["engine"].enum_items
        ] else "BLENDER_EEVEE"
        tmp_scene.render.resolution_x = tmp_scene.render.resolution_y = int(size)
        tmp_scene.render.resolution_percentage = 100
        tmp_scene.render.filepath, tmp_scene.render.image_settings.file_format = str(out_file), "PNG"
        try:
            bpy.ops.render.render(write_still=True, scene=tmp_scene.name)
        except RuntimeError:
            # Headless servers without a GPU/OpenGL context cannot run EEVEE; fall back cleanly to Cycles CPU.
            if hasattr(tmp_scene, "cycles"):
                tmp_scene.render.engine = "CYCLES"
                tmp_scene.cycles.device = "CPU"
                tmp_scene.cycles.samples = 4
                if hasattr(tmp_scene.cycles, "use_denoising"):
                    tmp_scene.cycles.use_denoising = False
                bpy.ops.render.render(write_still=True, scene=tmp_scene.name)
            else:
                raise
    finally:
        for o in (sphere_obj, cam_obj, light_obj):
            if o is not None and o.name in bpy.data.objects:
                bpy.data.objects.remove(o, do_unlink=True)
        for blk, col in ((tmp_mesh, bpy.data.meshes), (tmp_cam_data, bpy.data.cameras),
                         (tmp_light_data, bpy.data.lights), (world, bpy.data.worlds),
                         (tmp_scene, bpy.data.scenes)):
            if blk is not None and blk.name in col:
                col.remove(blk)
    return str(out_file)


def apply_openpbr_material(context, obj, operation):
    """Create, update, inspect, or schedule swatch render for OpenPBR Surface materials."""
    _mesh(context, obj)
    params = operation["parameters"]
    op = params["operation"]
    if op == "TOGGLE_NODE_PREVIEWS":
        enable = bool(params.get("enable_node_previews", True))
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v260_openpbr_node_previews", []).append(enable)
            return _readback(obj, operation, openpbr={"node_previews": {"planned": True, "enabled": enable}})
        from .shader_node_previews import set_shader_node_previews
        return _readback(obj, operation, openpbr={"node_previews": set_shader_node_previews(enable)})
    if op == "INSPECT":
        mat_name = params.get("material_name")
        mat = bpy.data.materials.get(mat_name) if mat_name else (obj.active_material if obj.type == "MESH" else None)
        if mat is None:
            from .openpbr_spec import OPENPBR_DEFAULTS
            current = {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in OPENPBR_DEFAULTS.items()}
            return _readback(obj, operation, openpbr={"material": None, "params": current})
        return _readback(obj, operation, openpbr={"material": mat.name, "params": read_openpbr_from_material(mat)})

    mat = _resolve_material(obj, params.get("material_name"), create_name=f"{obj.name[:24]}_OpenPBR", context=context)
    current = read_openpbr_from_material(mat)
    preset = OPENPBR_PRESETS.get(params.get("preset") or "CUSTOM", {})

    merged = dict(current)
    merged.update({k: v for k, v in preset.items()})
    for k in current:
        if params.get(k) is not None:
            merged[k] = params[k]

    applied = sync_openpbr_to_principled(mat, merged)
    if params.get("assign_to_target", True):
        _assign_material(obj, mat)

    swatch_out = None
    if (op == "GENERATE_SWATCH" or params.get("render_swatch")) and params.get("swatch_path"):
        if hasattr(context, "extras"):
            context.extras.setdefault("v260_openpbr_swatches", []).append((mat.name, params["swatch_path"], int(params.get("swatch_size", 128))))
            swatch_out = params["swatch_path"]
        else:
            swatch_out = render_material_swatch(mat, params["swatch_path"], int(params.get("swatch_size", 128)))

    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v260_openpbr_materials", []).append((operation["target"], mat.name, mat.get(OPENPBR_PROP, "")))
    _update_stage(context)
    return _readback(obj, operation, openpbr={"material": mat.name, "params": applied, "swatch": swatch_out})


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def apply_materialx_io(context, operation):
    """Export, import, or validate MaterialX v1.39 OpenPBR .mtlx files/XML."""
    params = operation["parameters"]
    op = params["operation"]
    scene = context.scene

    if op == "VALIDATE_MTLX":
        xml_text = params["mtlx_xml"] if params.get("mtlx_xml") else read_mtlx_file(require_read_path(params["filepath"]))
        parsed = parse_mtlx_xml(xml_text)
        return {"valid": True, "version": parsed["version"], "material_name": parsed["material_name"],
                "param_count": len(parsed["params"])}

    if op == "EXPORT_MTLX":
        mat_name = params.get("material_name")
        mat = bpy.data.materials.get(mat_name) if mat_name else None
        if mat is None and params.get("target_object"):
            tgt = _resolve_obj(context, scene, params["target_object"])
            if tgt and tgt.type == "MESH":
                mat = tgt.active_material
        if mat is None:
            raise RefusalError("materialx_io EXPORT_MTLX: target material not found", code="VALIDATION")
        xml_text = openpbr_to_mtlx_xml(mat.name, read_openpbr_from_material(mat), node_tree=mat.node_tree)
        fp = params.get("filepath")
        if fp:
            out_p = require_write_path(fp)
            if hasattr(context, "extras"):
                context.extras.setdefault("v260_materialx_writes", []).append((str(out_p), xml_text))
            else:
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(xml_text, encoding="utf-8")
            fp = str(out_p)
        _update_stage(context)
        return {"exported": True, "material": mat.name, "filepath": fp, "xml": xml_text}

    # IMPORT_MTLX
    xml_text = params.get("mtlx_xml") or (read_mtlx_file(require_read_path(params["filepath"])) if params.get("filepath") else "")
    parsed = parse_mtlx_xml(xml_text)
    mname = params.get("material_name") or parsed["material_name"]
    mat = _track(context, bpy.data.materials.get(mname).copy()) if (
        hasattr(context, "track_id") and bpy.data.materials.get(mname) is not None
        and bpy.data.materials.get(mname) not in getattr(context, "owned_ids", ())
    ) else _track(context, bpy.data.materials.get(mname) or bpy.data.materials.new(mname))
    applied = sync_openpbr_to_principled(mat, parsed["params"], nodegraph=parsed.get("nodegraph"))
    if params.get("assign_to_target", True) and params.get("target_object"):
        tgt = _resolve_obj(context, scene, params["target_object"])
        if tgt is not None:
            _assign_material(tgt, mat)
            if hasattr(context, "extras"):
                context.extras.setdefault("v260_openpbr_materials", []).append((params["target_object"], mat.name, mat.get(OPENPBR_PROP, "")))
    _update_stage(context)
    return {"imported": True, "material": mat.name, "version": parsed["version"],
            "graph_nodes": len((parsed.get("nodegraph") or {}).get("nodes", {})), "params": applied}


def apply_parallax_occlusion_map(context, obj, operation):
    """Install, configure, or remove tangent-space ray-marched POM ShaderNodeGroup on material."""
    _mesh(context, obj)
    params = operation["parameters"]
    op = params["operation"]
    mat = _resolve_material(obj, params.get("material_name"), create_name=f"{obj.name[:24]}_POM", context=context)
    _assign_material(obj, mat)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None) or nt.nodes.new("ShaderNodeBsdfPrincipled")

    if op == "REMOVE_POM":
        reconnected_bc, reconnected_nrm = remove_pom_nodes(nt, bsdf)
        _update_stage(context)
        return _readback(obj, operation, pom={
            "removed": True,
            "material": mat.name,
            "reconnected_base_color": reconnected_bc,
            "reconnected_normal": reconnected_nrm,
        })

    h_img = bpy.data.images.get(params["height_image"]) if params.get("height_image") else None
    if h_img is None:
        h_img = next((n.image for n in nt.nodes if n.type == "TEX_IMAGE" and n.image is not None
                      and any(k in n.image.name.lower() for k in ("height", "disp", "bump"))), None)
    if h_img is None:
        h_img = _ensure_pom_height_image(context=context)
    grp = _build_pom_node_group(
        f"{POM_GROUP_PREFIX}_{mat.name[:16]}", h_img,
        steps=int(params.get("steps", 12)),
        self_shadow=bool(params.get("self_shadow", True)),
        uv_map=params.get("uv_map") or "",
        context=context,
    )

    pom_node = nt.nodes.get("Angelo_POM") or nt.nodes.new("ShaderNodeGroup")
    pom_node.name = "Angelo_POM"
    pom_node.label = "Angelo POM"
    pom_node.node_tree = grp
    pom_node.inputs["Depth Scale"].default_value = float(params.get("depth_scale", 0.04))
    pom_node.inputs["Shadow Softness"].default_value = float(params.get("shadow_softness", 0.35))

    uv_node = nt.nodes.get("Angelo_POM_UV") or nt.nodes.new("ShaderNodeUVMap")
    uv_node.name = "Angelo_POM_UV"
    if params.get("uv_map"):
        uv_node.uv_map = params["uv_map"]
    nt.links.new(uv_node.outputs["UV"], pom_node.inputs["UV"])

    bump = nt.nodes.get("Angelo_POM_Bump") or nt.nodes.new("ShaderNodeBump")
    bump.name = "Angelo_POM_Bump"
    bump.inputs["Distance"].default_value = float(params.get("depth_scale", 0.04))
    bump.inputs["Strength"].default_value = 0.65
    if bsdf.inputs["Normal"].is_linked:
        prev_n = bsdf.inputs["Normal"].links[0].from_socket
        if prev_n.node != bump:
            nt.links.new(prev_n, bump.inputs["Normal"])
    nt.links.new(pom_node.outputs["Height"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # Wire Displaced UV into all image texture nodes (preserving original Mapping/UV links for REMOVE_POM!)
    for n in nt.nodes:
        if n.type == "TEX_IMAGE" and "Vector" in n.inputs:
            record_pom_vector_link(nt, pom_node, n)
            for lk in list(n.inputs["Vector"].links):
                nt.links.remove(lk)
            nt.links.new(pom_node.outputs["Displaced UV"], n.inputs["Vector"])
    if params.get("self_shadow", True) and bsdf.inputs["Base Color"].is_linked:
        prev_bc = bsdf.inputs["Base Color"].links[0].from_socket
        if prev_bc.node.name != "Angelo_POM_ShadowMix":
            smx = nt.nodes.get("Angelo_POM_ShadowMix") or nt.nodes.new("ShaderNodeMix")
            smx.name, smx.data_type, smx.blend_type = "Angelo_POM_ShadowMix", "RGBA", "MULTIPLY"
            smx.inputs[0].default_value = 0.65
            nt.links.new(prev_bc, smx.inputs[6])
            nt.links.new(pom_node.outputs["Self Shadow"], smx.inputs[7])
            nt.links.new(smx.outputs[2], bsdf.inputs["Base Color"])

    _update_stage(context)
    return _readback(obj, operation, pom={
        "material": mat.name, "group": grp.name, "steps": int(params.get("steps", 12)),
        "depth_scale": float(params.get("depth_scale", 0.04)), "self_shadow": bool(params.get("self_shadow", True)),
        "height_image": h_img.name,
    })


def commit_v260_openpbr_effects(stage, undo_journal=None):
    """Apply live post-commit MaterialX file writes, swatch renders, preview toggles & prop syncs."""
    originals, aliases = getattr(stage, "originals", {}), getattr(stage.context, "aliases", {})
    for handle, mname, raw_prop in stage.extras.get("v260_openpbr_materials") or ():
        live = originals.get(handle) or aliases.get(handle)
        mat = bpy.data.materials.get(mname)
        if live is not None and live.type == "MESH" and mat is not None:
            prev_m = [m.name if m else None for m in live.data.materials]
            had_p, prev_p = OPENPBR_PROP in mat, mat.get(OPENPBR_PROP)
            _assign_material(live, mat)
            if raw_prop:
                mat[OPENPBR_PROP] = raw_prop
            if undo_journal is not None:
                def _rb_m(onm=live.name, mn=mat.name, pm=prev_m, hp=had_p, pp=prev_p):
                    o, mt = bpy.data.objects.get(onm), bpy.data.materials.get(mn)
                    if o and o.data:
                        o.data.materials.clear()
                        for mi in pm:
                            o.data.materials.append(bpy.data.materials.get(mi) if mi else None)
                    if mt:
                        if hp:
                            mt[OPENPBR_PROP] = pp
                        else:
                            mt.pop(OPENPBR_PROP, None)
                undo_journal.append(_rb_m)
    for enable in stage.extras.get("v260_openpbr_node_previews") or ():
        from . import shader_node_previews as snp
        prev_en = bool(getattr(snp, "_NODE_PREVIEW_ENABLED", False))
        snp.set_shader_node_previews(enable)
        if undo_journal is not None:
            undo_journal.append(lambda pe=prev_en, mod=snp: mod.set_shader_node_previews(pe))
    for fp, xml_text in stage.extras.get("v260_materialx_writes") or ():
        p = require_write_path(fp)
        ex, old = p.is_file(), p.read_text(encoding="utf-8") if p.is_file() else ""
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(xml_text, encoding="utf-8")
        if undo_journal is not None:
            undo_journal.append(lambda path=p, h=ex, o=old: path.write_text(o, encoding="utf-8") if h else (path.unlink() if path.is_file() else None))
    for mname, spath, ssize in stage.extras.get("v260_openpbr_swatches") or ():
        mat = bpy.data.materials.get(mname)
        if mat is not None:
            sp = require_write_path(spath)
            ex, ob = sp.is_file(), sp.read_bytes() if sp.is_file() else b""
            render_material_swatch(mat, str(sp), size=ssize)
            if undo_journal is not None:
                undo_journal.append(lambda p=sp, h=ex, b=ob: p.write_bytes(b) if h else (p.unlink() if p.is_file() else None))
