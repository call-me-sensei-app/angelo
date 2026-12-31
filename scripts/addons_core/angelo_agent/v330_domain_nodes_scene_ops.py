# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Nodes, Shading, Images, Attributes, Physics, GP & Scene Hygiene staged kernels."""

import contextlib
import math
from pathlib import Path
import bpy

from . import node_generic, node_graph_auto_layout as _al, node_graph_layout, rna_rules
from .action_context import _check_counts, _mesh, _readback
from .action_selectors_v2 import select_elements_v2
from .refusal_codes import RefusalError
from .safe_math_ast import compile_expr
from .v300_path_guard import require_read_path, require_write_path, safe_filename
from .v330_domain_nodes_scene_helpers import (
    check_patch_socket, domain_vids, gn_entry, gn_set, gn_socket_id,
    load_or_find_image, resolve_existing_pbr_material, resolve_patch_tree, shape_points, write_attr,
)
from .v330_domain_nodes_scene_spec import is_denied_node_type
from .v330_live_gn_registry import coerce_socket_value, stamp_verified_tree

_ZONE_BL = {"REPEAT": ("GeometryNodeRepeatInput", "GeometryNodeRepeatOutput"),
            "SIMULATION": ("GeometryNodeSimulationInput", "GeometryNodeSimulationOutput"),
            "FOREACH": ("GeometryNodeForeachGeometryElementInput", "GeometryNodeForeachGeometryElementOutput")}
_IFACE_SOCK = {"FLOAT": "NodeSocketFloat", "INT": "NodeSocketInt", "BOOLEAN": "NodeSocketBool", "VECTOR": "NodeSocketVector",
               "RGBA": "NodeSocketColor", "COLOR": "NodeSocketColor", "GEOMETRY": "NodeSocketGeometry",
               "OBJECT": "NodeSocketObject", "MATERIAL": "NodeSocketMaterial", "STRING": "NodeSocketString"}


@contextlib.contextmanager
def _scene_override(scene, view_layer, obj=None):
    kw = {"scene": scene, "view_layer": view_layer}
    if obj is not None: kw.update(object=obj, active_object=obj, selected_objects=[obj])
    with bpy.context.temp_override(window=None, area=None, region=None), bpy.context.temp_override(**kw):
        yield


def _check_mod_budget(context, obj):
    if hasattr(context, "owned_ids") and not getattr(context, "is_live_card", False):
        from .action_budget import assert_evaluation_budget
        assert_evaluation_budget(context, obj)


def apply_modifier_input_set(context, obj, operation):
    p, op = operation["parameters"], operation["parameters"]["operation"]
    if op == "ATTACH_GROUP":
        ng = bpy.data.node_groups.get(p.get("node_group") or "")
        if ng is None: raise RefusalError(f"Geometry node group '{p.get('node_group')}' not found", code="VALIDATION")
        if getattr(ng, "bl_idname", None) != "GeometryNodeTree": raise RefusalError(f"Node group '{ng.name}' is not a GeometryNodeTree", code="VALIDATION")
        if getattr(ng, "library", None) is not None or str(ng.name).startswith("__angelo_"):
            raise RefusalError(f"Geometry node group '{ng.name}' cannot be linked or private", code="UNSUPPORTED")
        mod = obj.modifiers.new(name=p.get("modifier") or ng.name, type="NODES"); mod.node_group = ng
        try: _check_mod_budget(context, obj)
        except Exception: obj.modifiers.remove(mod); raise
        return _readback(obj, operation, modifier=mod.name, node_group=ng.name)
    if op == "APPLY_STACK":
        from .action_modifiers import UNREMOVABLE
        sk = getattr(getattr(obj, "data", None), "shape_keys", None)
        if sk is not None and len(getattr(sk, "key_blocks", ())):
            raise RefusalError("Cannot apply modifier stack on an object with shape keys", code="UNSUPPORTED")
        which, mods = p.get("which") or "ALL", list(obj.modifiers)
        targets = mods if which == "ALL" else ([obj.modifiers[n] for n in (which if isinstance(which, list) else [which]) if n in obj.modifiers] if not (isinstance(which, str) and which.startswith("UP_TO:")) else [])
        if isinstance(which, str) and which.startswith("UP_TO:"):
            stop = which.split(":", 1)[1]
            for m in mods:
                targets.append(m)
                if m.name == stop: break
        for m in targets:
            if m.type in UNREMOVABLE: raise RefusalError(f"Applying {m.type} modifier '{m.name}' is unsupported", code="UNSUPPORTED")
        _check_mod_budget(context, obj)
        applied = []
        with _scene_override(context.scene, context.view_layer, obj):
            for m in targets:
                mname = m.name; (bpy.ops.object.modifier_apply_as_shapekey if p.get("as_shapekey") else bpy.ops.object.modifier_apply)(modifier=mname); applied.append(mname)
        if obj.type == "MESH" and obj.data is not None:
            _check_counts(len(obj.data.vertices), len(obj.data.edges), len(obj.data.polygons))
        if applied and hasattr(context, "topology_versions"):
            context.topology_versions[obj] = context.topology_versions.get(obj, 0) + 1
        return _readback(obj, operation, applied_modifiers=applied, as_shapekey=bool(p.get("as_shapekey")))
    mod = obj.modifiers.get(p["modifier"]) if p.get("modifier") else next((m for m in obj.modifiers if m.type == "NODES"), None)
    if mod is None or mod.type != "NODES": raise RefusalError("modifier_input_set requires a NODES modifier", code="VALIDATION")
    if op == "INSPECT":
        return _readback(obj, operation, modifier=mod.name, target_read_only=True, inputs=[{"name": it.name, "identifier": it.identifier, "socket_type": getattr(it, "socket_type", "")}
                         for it in (mod.node_group.interface.items_tree if mod.node_group else ()) if getattr(it, "in_out", None) == "INPUT"])
    written, toggled = [], {}
    for key, val in (p.get("inputs") or {}).items():
        sid = gn_socket_id(mod, key)
        if isinstance(val, dict):
            if "object" in val: resolved = context.resolve(val["object"])
            else:
                db, dname = ((bpy.data.collections, val["collection"]) if "collection" in val else
                             (bpy.data.materials, val["material"]) if "material" in val else (bpy.data.images, val.get("image", "")))
                resolved = db.get(dname)
                if resolved is None: raise RefusalError(f"Datablock '{dname}' not found", code="VALIDATION")
                if getattr(resolved, "library", None) is not None or str(getattr(resolved, "name", "")).startswith("__angelo_"):
                    raise RefusalError(f"Datablock '{dname}' is linked or private and cannot be assigned", code="UNSUPPORTED")
        else: resolved = val
        stype = next((getattr(it, "socket_type", "") for it in (mod.node_group.interface.items_tree if mod.node_group else ()) if getattr(it, "identifier", None) == sid), "")
        resolved = coerce_socket_value(stype, resolved)
        if (ent := gn_entry(mod, sid)) is not None: gn_set(ent, "value", resolved)
        else: gn_set(mod, sid, resolved)
        written.append(sid)
    for key, attr_val in (p.get("attribute_toggles") or {}).items():
        sid = gn_socket_id(mod, key)
        if (ent := gn_entry(mod, sid)) is not None:
            try: gn_set(ent, "type", 2 if attr_val else 1)
            except TypeError: gn_set(ent, "type", "ATTRIBUTE" if attr_val else "VALUE")
            if isinstance(attr_val, str) and attr_val: gn_set(ent, "attribute_name", attr_val)
        else:
            gn_set(mod, sid + "_use_attribute", bool(attr_val))
            if isinstance(attr_val, str) and attr_val: gn_set(mod, sid + "_attribute_name", attr_val)
        toggled[sid] = attr_val
    rec = context.extras.setdefault("v330_gn_inputs", {}).setdefault(operation["target"], {}).setdefault(mod.name, {"sids": [], "toggles": {}})
    for sid in written:
        if sid not in rec["sids"]: rec["sids"].append(sid)
    rec["toggles"].update(toggled); obj.update_tag(); _check_mod_budget(context, obj)
    return _readback(obj, operation, modifier=mod.name, written_inputs=written)


def apply_node_graph_patch(context, obj, operation):
    p = operation["parameters"]; layout_only = bool(p["steps"]) and all(s["op"] == "layout" for s in p["steps"])
    tree, edited_in_place = resolve_patch_tree(context, obj, p, layout_only=layout_only); scale = node_graph_layout.current_ui_scale()
    before_snap, explicit_locs, created_groups, explicit_rep, edits_since_layout = _al.snapshot_tree(tree, ui_scale=scale), set(), [], None, 0
    if not layout_only and p["domain"] == "GEOMETRY" and hasattr(tree, "interface") and not list(tree.interface.items_tree):
        tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"); tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    for step in p["steps"]:
        op = step["op"]
        if op == "add":
            if is_denied_node_type(step["type"]): raise RefusalError(f"node_graph_patch denies node type '{step['type']}'", code="UNSUPPORTED")
            node = tree.nodes.new(step["type"]); edits_since_layout += 1
            if (nid := step.get("id") or step.get("node")): node.name = nid
            if step.get("location"): node.location = step["location"]; explicit_locs.add(node.name)
        elif op == "remove":
            if (node := tree.nodes.get(step.get("node") or step.get("id") or "")) is not None: tree.nodes.remove(node); edits_since_layout += 1
        elif op == "link":
            src, dst = tree.nodes.get(step["from_node"]), tree.nodes.get(step["to_node"])
            if src is None or dst is None: raise RefusalError(f"link missing node: {step['from_node']} -> {step['to_node']}", code="VALIDATION")
            so, si = node_generic.find_socket(src.outputs, step["from_socket"]), node_generic.find_socket(dst.inputs, step["to_socket"])
            if so is None or si is None: raise RefusalError(f"link missing socket: {step['from_socket']} -> {step['to_socket']}", code="VALIDATION")
            tree.links.new(so, si); edits_since_layout += 1
        elif op == "unlink":
            for lk in list(tree.links):
                if (lk.from_node.name == step["from_node"] and lk.to_node.name == step["to_node"]
                        and step["from_socket"] in (lk.from_socket.name, lk.from_socket.identifier)
                        and step["to_socket"] in (lk.to_socket.name, lk.to_socket.identifier)):
                    tree.links.remove(lk); edits_since_layout += 1
        elif op == "set":
            node = tree.nodes.get(step.get("node") or step.get("id") or "")
            if node is None: raise RefusalError(f"set missing node: {step.get('node')}", code="VALIDATION")
            if step.get("socket"):
                sock = node_generic.find_socket(node.inputs, step["socket"])
                if sock is None: raise RefusalError(f"Socket '{step['socket']}' not found on {node.name}", code="VALIDATION")
                check_patch_socket(sock); sock.default_value = coerce_socket_value(getattr(sock, "type", ""), step["value"])
            elif step.get("property"):
                rna_rules.screen_path(step["property"], struct="NODE"); setattr(node, step["property"], step["value"])
        elif op == "zone_add":
            in_t, out_t = _ZONE_BL[step["zone_type"]]; ni, no = tree.nodes.new(in_t), tree.nodes.new(out_t); edits_since_layout += 1
            bid = step.get("id") or step.get("node") or step["zone_type"].title(); ni.name, no.name = f"{bid}_In", f"{bid}_Out"; ni.pair_with_output(no)
            if step.get("location"): ni.location = step["location"]; explicit_locs.add(ni.name)
        elif op == "group_create":
            sub = context.track_id(bpy.data.node_groups.new(name=step.get("group_name") or "AngeloGroup", type=tree.bl_idname))
            gn = tree.nodes.new({"GeometryNodeTree": "GeometryNodeGroup", "ShaderNodeTree": "ShaderNodeGroup"}.get(tree.bl_idname, "CompositorNodeGroup"))
            gn.node_tree = sub; created_groups.append(sub); edits_since_layout += 1
            if (nid := step.get("id") or step.get("node")): gn.name = nid
            if step.get("location"): gn.location = step["location"]; explicit_locs.add(gn.name)
        elif op == "layout": explicit_rep, edits_since_layout = _al.apply_patch_layout_step(tree, step, ui_scale=scale), 0
        elif op in ("socket_item_add", "socket_item_remove"):
            node = tree.nodes.get(step.get("node") or step.get("id") or "")
            if p["domain"] == "GEOMETRY" and (step.get("item_collection") == "interface" or (node is not None and node.bl_idname in ("NodeGroupInput", "NodeGroupOutput"))):
                if op == "socket_item_add":
                    sr = str(step.get("socket_type") or "FLOAT"); st = sr if sr.startswith("NodeSocket") else _IFACE_SOCK.get(sr.upper(), "NodeSocketFloat")
                    it = tree.interface.new_socket(name=step.get("item_name") or "Input", in_out="OUTPUT" if (node and node.bl_idname == "NodeGroupOutput") else "INPUT", socket_type=st)
                    if step.get("value") is not None and hasattr(it, "default_value"): it.default_value = coerce_socket_value(st, step["value"])
                else:
                    items = [i for i in tree.interface.items_tree if getattr(i, "item_type", "") == "SOCKET"]; idx = int(step.get("item_index") or 0)
                    if 0 <= idx < len(items): tree.interface.remove(items[idx])
            else:
                coll = getattr(node, step.get("item_collection") or "repeat_items", None) if node else None
                if coll is None: raise RefusalError("Dynamic socket item collection not found on node", code="VALIDATION")
                if op == "socket_item_add": coll.new(step.get("socket_type") or "FLOAT", step.get("item_name") or "Item")
                elif 0 <= int(step.get("item_index") or 0) < len(coll): coll.remove(coll[int(step.get("item_index") or 0)])
    lrep = _al.finish_patch_layout(tree, before_snap, p, explicit_locs, created_groups, explicit_rep, edits_since_layout=edits_since_layout, ui_scale=scale)
    if not layout_only and p["domain"] == "GEOMETRY":
        stamp_verified_tree(tree, source_kind="node_graph_patch")
        if obj is not None and hasattr(context, "owned_ids") and not getattr(context, "is_live_card", False):
            from .action_budget import assert_evaluation_budget; assert_evaluation_budget(context, obj)
    meta = {"domain": p["domain"], "tree": tree.name, "steps_applied": len(p["steps"]), "node_count": len(tree.nodes), "auto_laid_out": lrep["laid_out"], "layout": lrep}
    if p["domain"] == "COMPOSITOR": meta["target_read_only"] = True
    if edited_in_place: meta["edited_in_place"] = True
    return _readback(obj, operation, **meta) if obj is not None else {"kind": operation["kind"], **meta}


def apply_material_pbr_setup(context, obj, operation):
    p = operation["parameters"]
    if (reused := resolve_existing_pbr_material(bpy, obj, p, context=context, target=operation.get("target"))) is not None:
        return _readback(obj, operation, material=reused.name, reused_existing=True, nodes=sorted(n.name for n in reused.node_tree.nodes) if getattr(reused, "node_tree", None) else [])
    mat = context.track_id(bpy.data.materials.new(name=p["material_name"])); mat.use_nodes = True
    nt = mat.node_tree; nt.nodes.clear()
    out, bsdf, tc, mp = (nt.nodes.new(t) for t in ("ShaderNodeOutputMaterial", "ShaderNodeBsdfPrincipled", "ShaderNodeTexCoord", "ShaderNodeMapping"))
    out.name, bsdf.name, tc.name, mp.name = "PBR_Output", "PBR_BSDF", "PBR_TexCoord", "PBR_Mapping"
    out.location, bsdf.location, mp.location, tc.location = (400, 0), (100, 0), (-500, 0), (-700, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"]); nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
    for k, s in (("location", "Location"), ("rotation", "Rotation"), ("scale", "Scale")) if p.get("mapping") else (): mp.inputs[s].default_value = p["mapping"][k]
    bsdf.inputs["IOR"].default_value = float(p["ior"])
    if "Coat Weight" in bsdf.inputs: bsdf.inputs["Coat Weight"].default_value = float(p["coat_weight"])
    for key, sock, nname, cs in (("base_color", "Base Color", "PBR_BaseColor_Tex", "sRGB"), ("metallic", "Metallic", "PBR_Metallic_Tex", "Non-Color"),
                                 ("roughness", "Roughness", "PBR_Roughness_Tex", "Non-Color"), ("alpha", "Alpha", "PBR_Alpha_Tex", "Non-Color"),
                                 ("emission", "Emission Color", "PBR_Emission_Tex", "sRGB")):
        if (val := p.get(key)) is None or sock not in bsdf.inputs: continue
        if isinstance(val, str):
            tex = nt.nodes.new("ShaderNodeTexImage"); tex.name, tex.image = nname, load_or_find_image(context, val, cs)
            nt.links.new(mp.outputs["Vector"], tex.inputs["Vector"]); nt.links.new(tex.outputs["Color"], bsdf.inputs[sock])
        else: bsdf.inputs[sock].default_value = (list(val) + [1.0])[:4] if isinstance(val, list) else float(val)
    if "Emission Strength" in bsdf.inputs: bsdf.inputs["Emission Strength"].default_value = float(p["emission_strength"])
    if p.get("normal"):
        tex, nm = nt.nodes.new("ShaderNodeTexImage"), nt.nodes.new("ShaderNodeNormalMap")
        tex.name, nm.name, tex.image = "PBR_Normal_Tex", "PBR_NormalMap", load_or_find_image(context, p["normal"], "Non-Color")
        nm.inputs["Strength"].default_value = float(p["normal_strength"])
        for a, b in ((mp.outputs["Vector"], tex.inputs["Vector"]), (tex.outputs["Color"], nm.inputs["Color"]), (nm.outputs["Normal"], bsdf.inputs["Normal"])): nt.links.new(a, b)
    if p.get("displacement"):
        tex, dp = nt.nodes.new("ShaderNodeTexImage"), nt.nodes.new("ShaderNodeDisplacement")
        tex.name, dp.name, tex.image = "PBR_Disp_Tex", "PBR_Displacement", load_or_find_image(context, p["displacement"], "Non-Color")
        dp.inputs["Scale"].default_value = float(p["displacement_scale"])
        for a, b in ((mp.outputs["Vector"], tex.inputs["Vector"]), (tex.outputs["Color"], dp.inputs["Height"]), (dp.outputs["Displacement"], out.inputs["Displacement"])): nt.links.new(a, b)
    lrep = _al.finalize_generated_tree(nt)
    if hasattr(obj.data, "materials"):
        idx = p.get("slot_index")
        if idx is not None and 0 <= idx < len(obj.data.materials): obj.data.materials[idx] = mat
        else: obj.data.materials.append(mat)
    return _readback(obj, operation, material=mat.name, nodes=sorted(n.name for n in nt.nodes), auto_laid_out=lrep["laid_out"], layout=lrep)


def apply_image_manage(context, operation):
    p, op = operation["parameters"], operation["parameters"]["operation"]
    if op == "NEW":
        img = context.track_id(bpy.data.images.new(name=p.get("name") or "AngeloImage", width=p["width"], height=p["height"], alpha=p["alpha"], float_buffer=p["float_buffer"]))
        img.pixels.foreach_set([float(c) for c in p["color"]] * (p["width"] * p["height"])); img.update()
        context.extras.setdefault("v330_keep_images", []).append(int(img.session_uid))
        return {"kind": operation["kind"], "operation": op, "image": img.name, "size": list(img.size)}
    if op == "LOAD":
        safe = require_read_path(p["filepath"], forbid_symlinks=True)
        if not safe.is_file(): raise RefusalError(f"Image file not found: {safe}", code="VALIDATION")
        pre_uids = {int(i.session_uid) for i in bpy.data.images}; img = bpy.data.images.load(str(safe), check_existing=True)
        if int(img.session_uid) not in pre_uids: context.track_id(img); context.extras.setdefault("v330_keep_images", []).append(int(img.session_uid))
        return {"kind": operation["kind"], "operation": op, "image": img.name, "size": list(img.size)}
    img_key = p.get("image_name") or p.get("name") or ""
    if (img := bpy.data.images.get(img_key)) is None: raise RefusalError(f"Image '{img_key}' not found", code="VALIDATION")
    writes = context.extras.setdefault("v330_image_writes", [])
    if op == "SAVE_AS":
        safe = require_write_path(p["filepath"], forbid_symlinks=True)
        if safe.exists() and not p.get("overwrite", False): raise RefusalError(f"Refusing to overwrite '{safe}' without overwrite=true", code="VALIDATION")
        writes.append({"op": op, "image_name": img.name, "filepath": str(safe), "file_format": p["file_format"], "overwrite": bool(p.get("overwrite", False))})
    elif op == "UNPACK":
        raw_dest = bpy.path.abspath(img.filepath) if img.filepath else (str(Path(bpy.data.filepath).parent / "textures" / safe_filename(img.name)) if bpy.data.filepath else "")
        require_write_path(raw_dest, forbid_symlinks=True); writes.append({"op": op, "image_name": img.name})
    elif op == "PACK": writes.append({"op": op, "image_name": img.name})
    else:
        writes.append({"op": op, "image_name": img.name, "width": int(p["width"]), "height": int(p["height"]),
                       "flip_x": bool(p["flip_x"]), "flip_y": bool(p["flip_y"]), "invert_channels": list(p["invert_channels"]),
                       "degrees": int(p["degrees"]), "tile_op": p["tile_op"], "tile_number": int(p["tile_number"])})
    return {"kind": operation["kind"], "operation": op, "image": img.name, "size": list(img.size), "deferred_to_commit": True}


def apply_attribute_fill(context, obj, operation):
    p, mesh, op = operation["parameters"], _mesh(context, obj), operation["parameters"]["operation"]
    if op == "REMOVE":
        if (a := mesh.attributes.get(p["name"])) is not None: mesh.attributes.remove(a)
        return _readback(obj, operation, removed=p["name"])
    if op == "CONVERT":
        attr = mesh.attributes.get(p["name"])
        if attr is None: raise RefusalError(f"Attribute '{p['name']}' not found", code="VALIDATION")
        with _scene_override(context.scene, context.view_layer, obj):
            mesh.attributes.active = attr; bpy.ops.geometry.attribute_convert(domain=p.get("target_domain") or attr.domain, data_type=p.get("target_type") or attr.data_type)
        return _readback(obj, operation, converted=p["name"])
    attr = mesh.attributes.get(p["name"]) or mesh.attributes.new(name=p["name"], type=p["data_type"], domain=p["domain"])
    if op == "CREATE": return _readback(obj, operation, attribute=attr.name, domain=attr.domain, data_type=attr.data_type)
    n, dom, mode, dtype, ca, cb = len(attr.data), attr.domain, p["fill_mode"], attr.data_type, p["color_a"], p["color_b"]
    if mode == "UNIFORM":
        val = ca if p.get("value") is None and dtype in ("FLOAT_COLOR", "BYTE_COLOR") else (0.0 if p.get("value") is None else p["value"])
        for item in attr.data: write_attr(item, dtype, val, ca, cb)
    elif mode in ("GRADIENT", "EXPR"):
        ai, uv_layer = {"X": 0, "Y": 1, "Z": 2}[p["axis"]], (mesh.uv_layers.active.data if (mesh.uv_layers and mesh.uv_layers.active) else None)
        pts, nrms, uvs = [], [], []
        if dom == "POINT":
            v_uv = {}
            if uv_layer is not None:
                for li, lp in enumerate(mesh.loops): v_uv.setdefault(lp.vertex_index, tuple(uv_layer[li].uv))
            for i, v in enumerate(mesh.vertices): pts.append(tuple(v.co)); nrms.append(tuple(v.normal)); uvs.append(v_uv.get(i, (float(i) / max(1, n - 1), 0.0)))
        elif dom == "FACE":
            for i, f in enumerate(mesh.polygons):
                pts.append(tuple(f.center)); nrms.append(tuple(f.normal))
                if uv_layer is not None and f.loop_total > 0:
                    ls = range(f.loop_start, f.loop_start + f.loop_total)
                    uvs.append((sum(uv_layer[li].uv[0] for li in ls) / f.loop_total, sum(uv_layer[li].uv[1] for li in ls) / f.loop_total))
                else: uvs.append((float(i) / max(1, n - 1), 0.0))
        elif dom == "CORNER":
            for i, lp in enumerate(mesh.loops):
                v = mesh.vertices[lp.vertex_index]; pts.append(tuple(v.co)); nrms.append(tuple(v.normal))
                uvs.append(tuple(uv_layer[i].uv) if uv_layer is not None and i < len(uv_layer) else (float(i) / max(1, n - 1), 0.0))
        else:
            for i, e in enumerate(mesh.edges):
                v0, v1 = mesh.vertices[e.vertices[0]], mesh.vertices[e.vertices[1]]; pts.append(tuple(0.5 * (v0.co + v1.co)))
                nn = v0.normal + v1.normal; nl = nn.length; nrms.append(tuple(nn / nl) if nl > 1e-9 else (0.0, 0.0, 1.0)); uvs.append((float(i) / max(1, n - 1), 0.0))
        va = [pt[ai] for pt in pts] or [0.0]; lo, span = min(va), max(1e-9, max(va) - min(va))
        compiled = compile_expr(p["expr"], allowed_vars=("x", "y", "z", "nx", "ny", "nz", "i", "n", "u", "v"), require_prefix=True) if mode == "EXPR" else None
        for i, item in enumerate(attr.data):
            pt, nm, uv = (pts[i], nrms[i], uvs[i]) if i < len(pts) else ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0))
            t = (pt[ai] - lo) / span if mode == "GRADIENT" else compiled.eval({"x": pt[0], "y": pt[1], "z": pt[2], "nx": nm[0], "ny": nm[1], "nz": nm[2], "i": float(i), "n": float(max(1, n)), "u": uv[0], "v": uv[1]})
            write_attr(item, dtype, t, ca, cb)
    elif mode == "SELECTOR_MAP":
        sel_dom = {"POINT": "VERT", "CORNER": "VERT", "EDGE": "EDGE", "FACE": "FACE"}.get(dom, "VERT")
        hit = {e.index for e in select_elements_v2(mesh, sel_dom, p["selector"], world_matrix=obj.matrix_world, obj=obj)}
        for i, item in enumerate(attr.data): write_attr(item, dtype, 1.0 if (mesh.loops[i].vertex_index if (dom == "CORNER" and i < len(mesh.loops)) else i) in hit else 0.0, ca, cb)
    elif mode == "VERTEX_GROUP":
        if (vg := obj.vertex_groups.get(p["vertex_group"])) is None: raise RefusalError(f"Vertex group '{p['vertex_group']}' not found", code="VALIDATION")
        for i, item in enumerate(attr.data):
            ws = [next((g.weight for g in mesh.vertices[vi].groups if g.group == vg.index), 0.0) for vi in domain_vids(mesh, dom, i)]
            write_attr(item, dtype, sum(ws) / len(ws) if ws else 0.0, ca, cb)
    elif mode == "CAVITY":
        adj = {v.index: [] for v in mesh.vertices}
        for e in mesh.edges: adj[e.vertices[0]].append(e.vertices[1]); adj[e.vertices[1]].append(e.vertices[0])
        vcav = [0.5 if not adj[v.index] else max(0.0, min(1.0, 0.5 + 0.5 * sum(sum((mesh.vertices[nb].co[k] - v.co[k]) * v.normal[k] for k in range(3)) for nb in adj[v.index]) / len(adj[v.index]))) for v in mesh.vertices]
        for i, item in enumerate(attr.data):
            vids = domain_vids(mesh, dom, i); write_attr(item, dtype, sum(vcav[vi] for vi in vids) / len(vids) if vids else 0.5, ca, cb)
    return _readback(obj, operation, attribute=attr.name, domain=dom, count=n, fill_mode=mode)


def apply_rigidbody_setup(context, obj, operation):
    p, op = operation["parameters"], operation["parameters"]["operation"]
    rb_ex = context.extras.setdefault("v330_rigidbody", {})
    if op == "CONSTRAINT_ADD":
        if p.get("object1"): context.resolve(p["object1"])
        if p.get("object2"): context.resolve(p["object2"])
    staged = hasattr(context, "owned_ids") and not getattr(context, "is_live_card", False)
    if op == "WORLD_SETUP":
        rb_ex["world"] = {"substeps_per_frame": int(p["substeps_per_frame"]), "solver_iterations": int(p["solver_iterations"]), "time_scale": float(p["time_scale"])}
        if not staged:
            with _scene_override(context.scene, context.view_layer):
                if context.scene.rigidbody_world is None: bpy.ops.rigidbody.world_add()
                rbw = context.scene.rigidbody_world
                rbw.substeps_per_frame, rbw.solver_iterations, rbw.time_scale = int(p["substeps_per_frame"]), int(p["solver_iterations"]), float(p["time_scale"])
        return {"kind": operation["kind"], "operation": op, "substeps_per_frame": int(p["substeps_per_frame"])}
    if obj is None: raise RefusalError(f"rigidbody_setup {op} requires a target object", code="VALIDATION")
    if not staged:
        with _scene_override(context.scene, context.view_layer, obj):
            if op == "OBJECT_ADD":
                bpy.ops.rigidbody.object_add(type=p["body_type"]); rb = obj.rigid_body
                rb.collision_shape, rb.mass, rb.friction, rb.restitution, rb.collision_margin, rb.kinematic = (
                    p["shape"], float(p["mass"]), float(p["friction"]), float(p["bounciness"]), float(p["collision_margin"]), bool(p["kinematic"]))
            elif op == "OBJECT_REMOVE" and obj.rigid_body is not None: bpy.ops.rigidbody.object_remove()
            elif op == "CONSTRAINT_ADD":
                bpy.ops.rigidbody.constraint_add(type=p["constraint_type"]); rbc = obj.rigid_body_constraint
                rbc.disable_collisions, rbc.use_breaking, rbc.breaking_threshold = bool(p["disable_collisions"]), bool(p["use_breaking"]), float(p["breaking_threshold"])
                if p.get("object1"): rbc.object1 = context.resolve(p["object1"])
                if p.get("object2"): rbc.object2 = context.resolve(p["object2"])
            elif op == "CONSTRAINT_REMOVE" and obj.rigid_body_constraint is not None: bpy.ops.rigidbody.constraint_remove()
    rb_ex.setdefault("ops", []).append({"target": operation["target"], "op": op, **{k: p.get(k) for k in ("body_type", "shape", "mass", "friction", "bounciness", "collision_margin", "kinematic", "constraint_type", "disable_collisions", "use_breaking", "breaking_threshold", "object1", "object2")}})
    return _readback(obj, operation, rigidbody_operation=op)


def apply_gp_draw(context, obj, operation):
    p = operation["parameters"]
    if obj.type != "GREASEPENCIL": raise RefusalError(f"gp_draw requires GREASEPENCIL, got {obj.type}", code="VALIDATION")
    gp = context.require_private(obj.data)
    layer = gp.layers.get(p["layer"]) or gp.layers.new(p["layer"], set_active=True)
    frame = next((f for f in layer.frames if f.frame_number == int(p["frame"])), None) or layer.frames.new(int(p["frame"]))
    drawing = frame.drawing
    strokes = p["strokes"] if p["operation"] == "STROKES_ADD" else [{"points": shape_points(p), "radius": p["stroke_radius"], "opacity": p["opacity"], "cyclic": p["cyclic"] or p["shape"] in ("BOX", "CIRCLE")}]
    sizes, start_pt, start_st = [len(s["points"]) for s in strokes], (len(drawing.attributes["position"].data) if "position" in drawing.attributes else 0), len(drawing.strokes)
    drawing.add_strokes(sizes)
    pos = drawing.attributes["position"].data
    rad = drawing.attributes.get("radius") or drawing.attributes.new("radius", "FLOAT", "POINT")
    op_attr = drawing.attributes.get("opacity") or drawing.attributes.new("opacity", "FLOAT", "POINT")
    cursor = start_pt
    for idx, s in enumerate(strokes):
        for pt in s["points"]:
            pos[cursor].vector = pt; rad.data[cursor].value = float(s.get("radius", p["stroke_radius"]))
            op_attr.data[cursor].value = float(s.get("opacity", p["opacity"])); cursor += 1
        drawing.strokes[start_st + idx].cyclic, drawing.strokes[start_st + idx].material_index = bool(s.get("cyclic", False)), int(p["material_index"])
    return _readback(obj, operation, layer=layer.name, frame=frame.frame_number, strokes_added=len(strokes), points_added=sum(sizes))


def apply_scene_hygiene_ops(context, operation):
    p, op = operation["parameters"], operation["parameters"]["operation"]
    queue = context.extras.setdefault("v330_scene_ops", [])
    if op == "ORPHANS_PURGE":
        colls = p.get("datablock_types") or ["meshes", "materials", "node_groups", "images", "actions", "armatures", "curves"]
        owned_uids = {int(b.session_uid) for b in getattr(context, "owned_ids", ()) if b is not None}
        orphans = [(c, b.name) for c in colls for b in list(getattr(bpy.data, c, ())) if b.users == 0 and not getattr(b, "use_fake_user", False) and int(b.session_uid) not in owned_uids]
        if not p.get("dry_run", True): queue.append({"op": op, "params": dict(p)})
        return {"kind": operation["kind"], "operation": op, "dry_run": bool(p.get("dry_run", True)), "orphan_count": len(orphans), "orphans": [f"{c}:{n}" for c, n in orphans[:32]], "target_read_only": True}
    if op == "DATA_TRANSFER":
        src, dst, tt = context.resolve(p["source_object"]), context.resolve(p["target_object"]), p["transfer_type"]
        mod = dst.modifiers.new(name="AngeloDataTransfer", type="DATA_TRANSFER"); mod.object = src
        if tt in ("NORMALS", "UV", "VCOL"): mod.use_loop_data, mod.data_types_loops = True, {"NORMALS": {"CUSTOM_NORMAL"}, "UV": {"UV"}, "VCOL": {"COLOR_CORNER"}}[tt]
        else: mod.use_vert_data, mod.data_types_verts = True, {"VGROUP_WEIGHTS"}
        return {"kind": operation["kind"], "operation": op, "source": src.name, "target": dst.name, "transfer_type": tt, "target_read_only": True, "writes": {p["target_object"]: ["object", "modifiers"]}}
    if op == "BULK_SET":
        rna_rules.screen_path(p["property_path"])
        if p.get("expr"): compile_expr(p["expr"], allowed_vars=("i", "n", "x", "y", "z"), require_prefix=True)
        queue.append({"op": op, "params": dict(p)})
        return {"kind": operation["kind"], "operation": op, "deferred_to_commit": True, "target_read_only": True, "property_path": p["property_path"]}
    if op in ("OBJECTS_RENAME", "VIEW_LAYER_PASSES"):
        queue.append({"op": op, "params": dict(p)})
        return {"kind": operation["kind"], "operation": op, "deferred_to_commit": True, "target_read_only": True}
    if op == "COLLECTION_MANAGE":
        cop, cname = p["collection_op"], p.get("collection") or "AngeloCollection"
        if cop in ("LINK", "UNLINK", "MOVE") and bpy.data.collections.get(cname) is None: raise RefusalError(f"Collection '{cname}' not found", code="VALIDATION")
        queue.append({"op": op, "params": dict(p)})
        return {"kind": operation["kind"], "operation": op, "collection_op": cop, "collection": cname, "deferred_to_commit": True, "target_read_only": True}
    if op == "WORLD_SETUP":
        w = context.scene.world
        if w is None: w = context.track_id(bpy.data.worlds.new("AngeloWorld"))
        elif w not in context.owned_ids: w = context.track_id(w.copy())
        context.scene.world, w.use_nodes = w, True
        if w.node_tree is not None: context.owned_ids.add(w.node_tree)
        nt = w.node_tree; nt.nodes.clear()
        out, bg = nt.nodes.new("ShaderNodeOutputWorld"), nt.nodes.new("ShaderNodeBackground")
        bg.inputs["Strength"].default_value = float(p["world_strength"]); nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
        if p["world_mode"] == "COLOR": bg.inputs["Color"].default_value = p["world_color"]; context.extras["world_image"] = None
        elif p["world_mode"] == "SKY":
            sky = nt.nodes.new("ShaderNodeTexSky"); sky.sun_elevation, sky.sun_rotation = math.radians(p["sun_elevation_deg"]), math.radians(p["sun_rotation_deg"]); nt.links.new(sky.outputs["Color"], bg.inputs["Color"]); context.extras["world_image"] = None
        else:
            img = load_or_find_image(context, p["hdri_path"], "Linear Rec.709")
            env = nt.nodes.new("ShaderNodeTexEnvironment"); env.image = None; nt.links.new(env.outputs["Color"], bg.inputs["Color"]); context.extras["world_image"] = int(img.session_uid)
        lrep = _al.finalize_generated_tree(nt); return {"kind": operation["kind"], "operation": op, "world": w.name, "mode": p["world_mode"], "auto_laid_out": lrep["laid_out"], "layout": lrep}
    safe = require_read_path(p["filepath"], forbid_symlinks=True)
    if not safe.is_file(): raise RefusalError(f"Blend file not found: {safe}", code="VALIDATION")
    db_attr = str(p["datablock_type"]).lower()
    with bpy.data.libraries.load(str(safe), link=bool(p.get("link", False))) as (data_from, _data_to): avail = list(getattr(data_from, db_attr, ()))
    wanted = [n for n in (p.get("names") or avail) if n in avail]
    queue.append({"op": op, "params": {**p, "filepath": str(safe), "names": wanted}})
    return {"kind": operation["kind"], "operation": op, "datablock_type": db_attr, "loaded": wanted, "deferred_to_commit": True, "target_read_only": True}


def apply_v330_nodes_scene_scene_op(context, operation):
    kind = operation["kind"]
    if kind == "image_manage": return apply_image_manage(context, operation)
    if kind == "scene_hygiene_ops": return apply_scene_hygiene_ops(context, operation)
    if kind == "node_graph_patch" and operation["parameters"]["domain"] in ("WORLD", "COMPOSITOR"): return apply_node_graph_patch(context, None, operation)
    if kind == "rigidbody_setup" and operation["parameters"]["operation"] == "WORLD_SETUP": return apply_rigidbody_setup(context, None, operation)
    return None


def apply_v330_nodes_scene_object_op(context, obj, operation):
    fn = {"modifier_input_set": apply_modifier_input_set, "node_graph_patch": apply_node_graph_patch, "material_pbr_setup": apply_material_pbr_setup,
          "attribute_fill": apply_attribute_fill, "rigidbody_setup": apply_rigidbody_setup, "gp_draw": apply_gp_draw}.get(operation["kind"])
    return fn(context, obj, operation) if fn is not None else None
