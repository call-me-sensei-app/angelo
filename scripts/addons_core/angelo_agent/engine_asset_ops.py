# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Procedural Engine Assets: expose Geometry Nodes parameters to Unity, Unreal Engine & Godot 4 via Angelo Link (v3.0.0)."""

import json

try:
    import bpy
    from .action_budget import _update_stage
except ImportError:  # Host unit tests outside Blender.
    bpy = None

    def _update_stage(_context):
        return None

from .engine_asset_scripts import (  # noqa: F401  Re-exported for callers and tests.
    DEFAULT_ENGINE_RECOOK_URL,
    _RESERVED_IDS,
    _collect_sync_pairs,
    _default_endpoint_url,
    _finite_float,
    _generate_godot_gd,
    _generate_unity_cs,
    _generate_unreal_py,
    _safe_id,
    _unique_field_names,
)
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path, safe_filename


def _find_gn_modifier(obj, mod_name=None):
    if mod_name:
        m = obj.modifiers.get(mod_name)
        if m is not None and m.type == "NODES" and m.node_group is not None:
            return m
    return next((m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None), None)


def get_gn_input(mod, ident, default=None):
    """Read a Geometry Nodes modifier input across Blender 5.3 (mod.properties.inputs) and legacy builds."""
    props = getattr(mod, "properties", None)
    inputs = getattr(props, "inputs", None) if props is not None else None
    if inputs is not None:
        if ident in inputs:
            grp = inputs[ident]
            if hasattr(grp, "get"):
                return grp.get("value", default)
            if hasattr(grp, "value"):
                return grp.value
        holder = getattr(inputs, ident, None)
        if holder is not None:
            if hasattr(holder, "value"):
                return holder.value
            if hasattr(holder, "get"):
                return holder.get("value", default)
    try:
        return mod[ident]
    except Exception:
        return default


def set_gn_input(mod, ident, val):
    """Write a Geometry Nodes modifier input across Blender 5.3 and legacy builds."""
    props = getattr(mod, "properties", None)
    inputs = getattr(props, "inputs", None) if props is not None else None
    if inputs is not None:
        if ident in inputs:
            grp = inputs[ident]
            if hasattr(grp, "value"):
                grp.value = val
                return
            grp["value"] = val
            return
        holder = getattr(inputs, ident, None)
        if holder is not None:
            if hasattr(holder, "value"):
                holder.value = val
                return
            holder["value"] = val
            return
    mod[ident] = val


def introspect_geonodes_params(mod):
    """Extract exposed Geometry Nodes modifier parameters cleanly for cross-engine serialization."""
    params = []
    ng = mod.node_group
    for item in ng.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or getattr(item, "in_out", "") != "INPUT":
            continue
        stype = str(item.socket_type)
        if stype == "NodeSocketGeometry":
            continue
        ident = item.identifier
        cur = get_gn_input(mod, ident, getattr(item, "default_value", None))
        if hasattr(cur, "__len__") and not isinstance(cur, str):
            cur = [float(v) for v in cur]
        elif isinstance(cur, (int, float, bool, str)):
            cur = cur
        else:
            cur = str(cur)
        params.append({
            "name": item.name,
            "identifier": ident,
            "socket_type": stype,
            "value": cur,
            "min": getattr(item, "min_value", None),
            "max": getattr(item, "max_value", None),
        })
    return params


def planned_engine_bridge_files(obj_name, out_dir, target_engine, stream_glb=True):
    """Return the exact list of output Paths that ``write_engine_bridge_files`` will write."""
    out = require_write_path(out_dir)
    stem = safe_filename(obj_name, fallback="asset")
    cls = _safe_id(obj_name)
    planned = [require_write_path(out / f"{stem}_asset.json")]
    if target_engine in {"UNITY", "ALL"}:
        planned.append(require_write_path(out / f"AngeloAsset_{cls}.cs"))
    if target_engine in {"GODOT", "ALL"}:
        planned.append(require_write_path(out / f"angelo_asset_{cls.lower()}.gd"))
    if target_engine in {"UNREAL", "ALL"}:
        planned.append(require_write_path(out / f"AngeloAsset_{cls}.ue.json"))
        planned.append(require_write_path(out / f"angelo_live_param_sync_{cls.lower()}.py"))
    if stream_glb:
        planned.append(require_write_path(out / f"{stem}_live.glb"))
    return planned


def write_engine_bridge_files(obj, mod, out_dir, target_engine, stream_glb=True, scene=None, *, endpoint_url=None):
    """Write live procedural asset schema + Unity C# / Godot 4 GDScript / Unreal DataAsset + Python controller + optional GLB."""
    out = require_write_path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = safe_filename(obj.name, fallback="asset")
    cls = _safe_id(obj.name)
    url = _default_endpoint_url(endpoint_url)
    params = introspect_geonodes_params(mod)
    manifest = {
        "schema": "angelo_live_procedural_asset_v1",
        "object": obj.name,
        "modifier": mod.name,
        "node_group": mod.node_group.name,
        "endpoint_url": url,
        "params": params,
    }
    files = {}
    m_path = require_write_path(out / f"{stem}_asset.json")
    m_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    files["manifest"] = str(m_path)

    if target_engine in {"UNITY", "ALL"}:
        cs_p = require_write_path(out / f"AngeloAsset_{cls}.cs")
        cs_p.write_text(_generate_unity_cs(obj.name, params, modifier_name=mod.name, endpoint_url=url), encoding="utf-8")
        files["unity_cs"] = str(cs_p)
    if target_engine in {"GODOT", "ALL"}:
        gd_p = require_write_path(out / f"angelo_asset_{cls.lower()}.gd")
        gd_p.write_text(_generate_godot_gd(obj.name, params, modifier_name=mod.name, endpoint_url=url), encoding="utf-8")
        files["godot_gd"] = str(gd_p)
    if target_engine in {"UNREAL", "ALL"}:
        ue_py_p = require_write_path(out / f"angelo_live_param_sync_{cls.lower()}.py")
        ue_py_p.write_text(_generate_unreal_py(obj.name, params, modifier_name=mod.name, endpoint_url=url), encoding="utf-8")
        ue_p = require_write_path(out / f"AngeloAsset_{cls}.ue.json")
        ue_doc = {
            "DataAssetClass": "UAngeloProceduralAsset",
            "live_sync_script": ue_py_p.name,
            "destination_path": "/Game/AngeloLive",
            "asset_name": stem,
            **manifest,
        }
        ue_p.write_text(json.dumps(ue_doc, indent=2), encoding="utf-8")
        files["unreal_json"] = str(ue_p)
        files["unreal_py"] = str(ue_py_p)
    if stream_glb:
        glb_p = require_write_path(out / f"{stem}_live.glb")
        sc = scene or bpy.context.scene
        vl = sc.view_layers[0]
        with bpy.context.temp_override(scene=sc, view_layer=vl):
            prev_sel = [o for o in vl.objects if o.select_get(view_layer=vl)]
            prev_act = vl.objects.active
            try:
                for o in prev_sel:
                    o.select_set(False, view_layer=vl)
                if obj.name in vl.objects:
                    obj.select_set(True, view_layer=vl)
                    vl.objects.active = obj
                    bpy.ops.export_scene.gltf(filepath=str(glb_p), export_format="GLB", use_selection=True)
                else:
                    bpy.ops.export_scene.gltf(filepath=str(glb_p), export_format="GLB", use_active_scene=True)
            finally:
                if obj.name in vl.objects:
                    obj.select_set(False, view_layer=vl)
                for o in prev_sel:
                    if o.name in vl.objects:
                        o.select_set(True, view_layer=vl)
                if prev_act is not None and prev_act.name in vl.objects:
                    vl.objects.active = prev_act
        files["glb"] = str(glb_p)
    return {
        "param_count": len(params),
        "endpoint_url": url,
        "files": files,
        "written_files": list(files.values()),
        "params": params,
    }


def apply_engine_asset_link(context, operation):
    """Inspect, live-update, or export cross-engine procedural Geometry Nodes bridges for target_object."""
    p = operation["parameters"]
    ref = p["target_object"]
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    obj = objs.get(ref) or aliases.get(ref) or context.scene.objects.get(ref) or bpy.data.objects.get(ref)
    if obj is None:
        raise RefusalError(f"engine_asset_link: target_object {ref!r} not found", code="VALIDATION")
    op = p["operation"]
    mod = _find_gn_modifier(obj, p.get("modifier_name"))
    if mod is None:
        raise RefusalError("engine_asset_link: no Geometry Nodes modifier found on object", code="VALIDATION")

    params = introspect_geonodes_params(mod)
    if op == "INSPECT_PARAMS":
        _update_stage(context)
        return {"object": obj.name, "modifier": mod.name, "params": params}

    if op == "UPDATE_PARAM":
        hit = next((pr for pr in params if pr["name"] == p["param_name"] or pr["identifier"] == p["param_name"]), None)
        if hit is None:
            raise RefusalError(f"engine_asset_link: parameter {p['param_name']!r} not found", code="VALIDATION")
        st = hit["socket_type"]
        val = p["int_val"] if (st == "NodeSocketInt" and p.get("int_val") is not None) else (
            p["bool_val"] if (st == "NodeSocketBool" and p.get("bool_val") is not None) else p.get("float_val")
        )
        if val is None:
            raise RefusalError("engine_asset_link UPDATE_PARAM missing matching typed value", code="VALIDATION")
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v300_engine_param_updates", []).append((ref, mod.name, hit["identifier"], val))
        else:
            set_gn_input(mod, hit["identifier"], val)
            obj.update_tag()
        _update_stage(context)
        return {"object": obj.name, "updated_param": hit["name"], "value": val}

    # EXPORT_ASSET_BRIDGE
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_engine_bridges", []).append({
            "target": ref, "modifier_name": mod.name,
            "output_dir": p["output_dir"], "target_engine": p["target_engine"],
            "stream_glb": bool(p.get("stream_glb", True)),
        })
        _update_stage(context)
        return {"object": obj.name, "planned": True, "param_count": len(params), "output_dir": p["output_dir"]}
    res = write_engine_bridge_files(obj, mod, p["output_dir"], p["target_engine"], bool(p.get("stream_glb", True)))
    _update_stage(context)
    return {"object": obj.name, **res}
