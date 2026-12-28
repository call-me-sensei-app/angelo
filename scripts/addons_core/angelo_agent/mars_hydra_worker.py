# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In-worker Persistent-Cycles RAM-COW HYDRA-TREE & Live GPU DIFF-LOOKDEV (NO_NUMPY_OK).

Eliminates disk ``open_mainfile`` reloads and cold Cycles BVH rebuilds across HYDRA lookdev
tournaments and live DIFF-LOOKDEV mood sweeps by snapshotting/restoring World, Lights,
Cameras, View/Exposure, Object transforms, and Principled BSDF inputs in RAM (< 0.5 ms)
while keeping Cycles persistent GPU caches armed across macOS, Windows, and Linux.
Zero top-level ``bpy`` import; ``bpy`` is imported lazily inside worker functions only.
"""

import base64, contextlib, json, math, os, re, struct, tempfile, time, uuid  # noqa: E401
from pathlib import Path

from . import action_camera_light_spec as _acl_spec, mars_aether_preview, mars_hydra_tree, perf_flags

HYDRA_BATCH_PREFIX, DIFF_LOOKDEV_PREFIX = "__hydra_batch__", "__diff_lookdev_gpu__"
_MAX_AGAINST_CHARS, _TOKEN_RE = 128, re.compile(r"^[0-9a-f]{16,32}$")
_RAM_COW_OP_KINDS = frozenset("world_configure world_sky world_set light_create light_configure camera_create camera_configure transform material_principled material_configure render_settings color_management visibility_set".split())
_RAM_COW_PROP_PREFIXES = tuple("view_settings. world. cycles. render. camera location rotation_euler scale hide_render hide_viewport data.energy data.color data.lens data.size data.size_y data.angle data.shadow_soft_size data.spot_size data.spot_blend data.ortho_scale data.clip_start data.clip_end data.dof.".split())
_PREVIEW_SKIP_PROPS = frozenset("cycles.samples cycles.max_bounces cycles.diffuse_bounces cycles.glossy_bounces cycles.use_denoising cycles.denoiser cycles.use_adaptive_sampling render.resolution_x render.resolution_y render.resolution_percentage".split())
_SKY_ATTRS = tuple("sky_type sun_disc sun_size sun_intensity sun_elevation sun_rotation altitude air_density dust_density aerosol_density ozone_density".split())
_LIGHT_ATTRS = tuple("energy color use_shadow shadow_soft_size angle shape size size_y spot_size spot_blend".split())
_CAMERA_ATTRS = tuple("lens ortho_scale sensor_fit sensor_width sensor_height clip_start clip_end shift_x shift_y".split())
_VIEW_ATTRS = ("exposure", "gamma", "view_transform", "look")
_BSDF_SOCKETS = ("Base Color", "Roughness", "Metallic", "IOR", "Specular IOR Level", "Emission Color", "Emission Strength", "Coat Weight", "Coat Roughness", "Subsurface Weight", "Subsurface Scale", "Transmission Weight", "Alpha", "Sheen Weight", "Anisotropic")
_BSDF_ALIASES = {"color": "Base Color", "base_color": "Base Color", "rough": "Roughness", "roughness": "Roughness", "metal": "Metallic", "metallic": "Metallic", "ior": "IOR", "emission_strength": "Emission Strength", "emission": "Emission Color", "emission_color": "Emission Color", "coat": "Coat Weight", "coat_weight": "Coat Weight", "sss": "Subsurface Weight", "subsurface": "Subsurface Weight", "subsurface_weight": "Subsurface Weight", "transmission": "Transmission Weight", "alpha": "Alpha"}

def write_ipc_spec(prefix, spec):
    """Encode a worker spec into a <=128-char ``SCENE_DIFF.against`` token (inline or 0o600 temp JSON)."""
    raw = json.dumps(spec, ensure_ascii=True, separators=(",", ":"))
    inline = f"{prefix}:{raw}"
    if len(inline) <= _MAX_AGAINST_CHARS and all(32 <= ord(c) < 127 for c in inline): return inline, None
    tok = uuid.uuid4().hex[:16]
    path = Path(tempfile.gettempdir()) / f"ang_hw_{tok}.json"
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try: os.write(fd, raw.encode("utf-8"))
    finally: os.close(fd)
    return f"{prefix}:@{tok}", str(path)

def load_ipc_spec(against, item=None):
    """Decode a worker spec from ``item['spec']``, inline JSON, or a hex-validated temp file token."""
    if isinstance(item, dict) and isinstance(item.get("spec"), dict): return dict(item["spec"])
    text = str(against or "")
    payload = text.split(":", 1)[1] if ":" in text else ""
    if not payload: return {}
    if payload.startswith("@"):
        tok = payload[1:]
        if not _TOKEN_RE.fullmatch(tok): raise ValueError("Invalid worker spec token")
        path = Path(tempfile.gettempdir()) / f"ang_hw_{tok}.json"
        if path.is_symlink() or not path.is_file(): raise ValueError("Worker spec token file not found")
        data = json.loads(path.read_text(encoding="utf-8"))
    else: data = json.loads(payload)
    if not isinstance(data, dict): raise ValueError("Worker spec payload must be a JSON object")
    return data

def cleanup_ipc_spec(spill_path):
    if spill_path:
        try: os.unlink(spill_path)
        except OSError: pass

def variants_are_ram_cow_safe(variants):
    """Return True iff every variant consists solely of in-RAM lookdev/lighting/material/camera/transform ops."""
    if not isinstance(variants, (list, tuple)) or not (mars_hydra_tree.MIN_VARIANTS <= len(variants) <= mars_hydra_tree.MAX_VARIANTS): return False
    for var in variants:
        ops = var.get("operations") if isinstance(var, dict) else None
        if not isinstance(ops, list) or not ops: return False
        for op in ops:
            if not isinstance(op, dict): return False
            kind, params = str(op.get("kind") or ""), op.get("parameters")
            if kind in _RAM_COW_OP_KINDS:
                if kind == "visibility_set" and isinstance(params, dict) and params.get("collection") is not None: return False
                continue
            vals = params.get("values") if (kind == "property_set" and isinstance(params, dict)) else None
            if not (isinstance(vals, dict) and vals and all(isinstance(k, str) and any(k == p or k.startswith(p) for p in _RAM_COW_PROP_PREFIXES) for k in vals)):
                return False
    return True

def _plain(v):
    return v if (isinstance(v, (bool, int, float, str)) or v is None) else (tuple(float(x) for x in v) if hasattr(v, "__len__") else v)

def _read_attrs(obj, names): return {a: _plain(getattr(obj, a)) for a in names if hasattr(obj, a)}

def _set_if_diff(owner, attr, value):
    try:
        cur = getattr(owner, attr)
        if (tuple(float(x) for x in cur) == value) if isinstance(value, tuple) else (cur == value): return
        setattr(owner, attr, value)
    except Exception: pass  # noqa: BLE001

def capture_ram_snapshot(scene):
    """Capture World, Lights, Cameras, Exposure, Object transforms & BSDF inputs in RAM (< 0.5 ms)."""
    snap = {"world": None, "view_settings": {}, "camera": None, "objects": {}, "lights": {}, "cameras": {}, "materials": {}, "base_objects": set(), "base_materials": set()}
    if (w := getattr(scene, "world", None)) is not None:
        ws = {"name": w.name, "color": _plain(getattr(w, "color", None)), "nodes": set(), "bg": {}, "sky": {}, "mapping": {}}
        if (nt := getattr(w, "node_tree", None)) is not None:
            for n in nt.nodes:
                ws["nodes"].add(n.name)
                if n.type == "BACKGROUND":
                    cs, ss = n.inputs.get("Color"), n.inputs.get("Strength")
                    ws["bg"][n.name] = (_plain(cs.default_value) if cs else None, float(ss.default_value) if ss else None, [(l.from_node.name, l.from_socket.name) for l in cs.links] if (cs and cs.is_linked) else [])
                elif n.type == "TEX_SKY": ws["sky"][n.name] = _read_attrs(n, _SKY_ATTRS)
                elif n.type == "MAPPING": ws["mapping"][n.name] = {k: _plain(n.inputs[k].default_value) for k in ("Location", "Rotation", "Scale") if k in n.inputs}
        snap["world"] = ws
    if (vs := getattr(scene, "view_settings", None)) is not None: snap["view_settings"] = _read_attrs(vs, _VIEW_ATTRS)
    snap["camera"] = scene.camera.name if getattr(scene, "camera", None) is not None else None
    for obj in getattr(scene, "objects", ()):
        snap["base_objects"].add(obj.name)
        snap["objects"][obj.name] = {"location": _plain(obj.location), "rotation_mode": getattr(obj, "rotation_mode", "XYZ"), "rotation_euler": _plain(obj.rotation_euler),
            "rotation_quaternion": _plain(getattr(obj, "rotation_quaternion", (1.0, 0.0, 0.0, 0.0))), "scale": _plain(obj.scale),
            "hide_render": bool(getattr(obj, "hide_render", False)), "hide_viewport": bool(getattr(obj, "hide_viewport", False)),
            "materials": [s.material.name if getattr(s, "material", None) else None for s in getattr(obj, "material_slots", ())]}
        if obj.type == "LIGHT" and getattr(obj, "data", None) is not None: snap["lights"][obj.name] = {"type": obj.data.type, "vals": _read_attrs(obj.data, _LIGHT_ATTRS)}
        elif obj.type == "CAMERA" and getattr(obj, "data", None) is not None:
            d, dof = obj.data, getattr(obj.data, "dof", None)
            snap["cameras"][obj.name] = {"type": d.type, "vals": _read_attrs(d, _CAMERA_ATTRS), "dof": (
                {"use_dof": bool(dof.use_dof), "focus_distance": float(dof.focus_distance), "aperture_fstop": float(dof.aperture_fstop), "focus_object": dof.focus_object.name if getattr(dof, "focus_object", None) else None} if dof else None)}
    try: import bpy; mats = bpy.data.materials  # noqa: E702
    except Exception: mats = ()  # noqa: BLE001
    for mat in mats:
        snap["base_materials"].add(mat.name)
        bsdf = {n.name: {k: _plain(n.inputs[k].default_value) for k in _BSDF_SOCKETS if k in n.inputs and not n.inputs[k].is_linked}
                for n in getattr(getattr(mat, "node_tree", None), "nodes", ()) if n.type == "BSDF_PRINCIPLED"}
        snap["materials"][mat.name] = {"diffuse_color": _plain(getattr(mat, "diffuse_color", None)), "bsdf": bsdf}
    return snap

def _restore_world(bpy, scene, ws):
    if ws is None:
        if (old := scene.world) is not None:
            scene.world = None
            if old.users == 0: bpy.data.worlds.remove(old)
        return
    if (w := bpy.data.worlds.get(ws["name"])) is not None and scene.world != w: scene.world = w
    if (w := scene.world) is None: return
    if ws["color"] is not None: _set_if_diff(w, "color", ws["color"])
    if (nt := getattr(w, "node_tree", None)) is None: return
    for n in list(nt.nodes):
        if n.name not in ws["nodes"]: nt.nodes.remove(n)
    for sname, svals in ws["sky"].items():
        if (sn := nt.nodes.get(sname)) is None: sn = nt.nodes.new("ShaderNodeTexSky"); sn.name = sname
        for a, val in svals.items(): _set_if_diff(sn, a, val)
    for bname, (col, strength, links) in ws["bg"].items():
        if (bg := nt.nodes.get(bname)) is None: continue
        cs, ss = bg.inputs.get("Color"), bg.inputs.get("Strength")
        if cs is not None:
            if [(l.from_node.name, l.from_socket.name) for l in cs.links] != links:
                for l in list(cs.links): nt.links.remove(l)
                for fn, fs in links:
                    if (sn := nt.nodes.get(fn)) is not None and fs in sn.outputs: nt.links.new(sn.outputs[fs], cs)
            if col is not None: _set_if_diff(cs, "default_value", col)
        if ss is not None and strength is not None: _set_if_diff(ss, "default_value", strength)
    for mname, mvals in ws["mapping"].items():
        if (mn := nt.nodes.get(mname)) is not None:
            for k, val in mvals.items():
                if k in mn.inputs: _set_if_diff(mn.inputs[k], "default_value", val)

def restore_ram_snapshot(scene, snap):
    """Restore RAM snapshot in < 0.5 ms without touching unchanged objects or rebuilding Cycles BVH."""
    import bpy
    for obj in list(getattr(scene, "objects", ())):
        if obj.name not in snap["base_objects"] and obj.type in ("LIGHT", "CAMERA"):
            data = obj.data; bpy.data.objects.remove(obj, do_unlink=True)
            if data is not None and data.users == 0:
                coll = bpy.data.lights if isinstance(data, bpy.types.Light) else (bpy.data.cameras if isinstance(data, bpy.types.Camera) else None)
                if coll is not None: coll.remove(data)
    _restore_world(bpy, scene, snap.get("world"))
    if (vs := getattr(scene, "view_settings", None)) is not None:
        for a, val in snap["view_settings"].items(): _set_if_diff(vs, a, val)
    tcam = scene.objects.get(snap["camera"]) if snap.get("camera") else None
    if scene.camera != tcam: scene.camera = tcam
    for oname, osnap in snap["objects"].items():
        if (obj := scene.objects.get(oname)) is None: continue
        is_q = osnap["rotation_mode"] == "QUATERNION"
        for a in ("rotation_mode", "location", "scale", "hide_render", "hide_viewport"): _set_if_diff(obj, a, osnap[a])
        _set_if_diff(obj, "rotation_quaternion" if is_q else "rotation_euler", osnap["rotation_quaternion" if is_q else "rotation_euler"])
        for slot, mname in zip(getattr(obj, "material_slots", ()), osnap["materials"]):
            mobj = bpy.data.materials.get(mname) if mname else None
            if slot.material != mobj: slot.material = mobj
    for key in ("lights", "cameras"):
        for name, dsnap in snap[key].items():
            if (obj := scene.objects.get(name)) is None or obj.data is None: continue
            if obj.data.type != dsnap["type"]: obj.data.type = dsnap["type"]
            for a, val in dsnap["vals"].items(): _set_if_diff(obj.data, a, val)
            if (ds := dsnap.get("dof")) and (dof := getattr(obj.data, "dof", None)) is not None:
                for k in ("use_dof", "focus_distance", "aperture_fstop"): _set_if_diff(dof, k, ds[k])
                fobj = scene.objects.get(ds["focus_object"]) if ds["focus_object"] else None
                if dof.focus_object != fobj: dof.focus_object = fobj
    for mname, msnap in snap["materials"].items():
        if (mat := bpy.data.materials.get(mname)) is None: continue
        if msnap["diffuse_color"] is not None: _set_if_diff(mat, "diffuse_color", msnap["diffuse_color"])
        if (nt := getattr(mat, "node_tree", None)) is not None:
            for bname, inputs in msnap["bsdf"].items():
                if (node := nt.nodes.get(bname)) is not None:
                    for k, val in inputs.items():
                        if k in node.inputs and not node.inputs[k].is_linked: _set_if_diff(node.inputs[k], "default_value", val)
    for mat in list(bpy.data.materials):
        if mat.name not in snap["base_materials"] and mat.users == 0: bpy.data.materials.remove(mat)

def _ensure_world_nodes(scene, *, need_sky=False):
    import bpy
    if scene.world is None: scene.world = bpy.data.worlds.new("Angelo World")
    w = scene.world; w.use_nodes = True; nt = w.node_tree
    out = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None) or nt.nodes.new("ShaderNodeOutputWorld")
    bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None) or nt.nodes.new("ShaderNodeBackground")
    if not out.inputs["Surface"].is_linked: nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    sky = next((n for n in nt.nodes if n.type == "TEX_SKY"), None)
    if need_sky:
        if sky is None: sky = nt.nodes.new("ShaderNodeTexSky"); sky.name = "Angelo Sky"; nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
        elif not bg.inputs["Color"].is_linked: nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
    return w, nt, bg, sky

def _resolve_target(window, ref, alias_map):
    if not ref: return None
    if isinstance(ref, str) and ref in alias_map: return alias_map[ref]
    if isinstance(ref, str) and ref.startswith("scn:"):
        from . import scene_queries
        return scene_queries.resolve_object(window, ref)
    return window.scene.objects.get(str(ref))

def _apply_world_op(scene, params):
    w, nt, bg, _ = _ensure_world_nodes(scene)
    if "strength" in params: bg.inputs["Strength"].default_value = float(params["strength"])
    if "color" in params:
        col = [float(c) for c in params["color"][:3]]; bg.inputs["Color"].default_value = (*col, 1.0)
        if hasattr(w, "color"): w.color = col
    sky_p = params.get("sky")
    if sky_p is None and any(k in params for k in ("sun_elevation", "sun_elevation_deg", "elevation_deg", "sun_rotation", "sun_rotation_deg", "rotation_deg", "sky_type", "type")):
        sky_p = params
    if sky_p == "NONE":
        for n in [x for x in nt.nodes if x.type == "TEX_SKY"]: nt.nodes.remove(n)
    elif isinstance(sky_p, dict):
        _, _, _, sky = _ensure_world_nodes(scene, need_sky=True)
        if (st := sky_p.get("type") or sky_p.get("sky_type")) and hasattr(sky, "sky_type"):
            try: sky.sky_type = str(st).upper()
            except TypeError: pass
        if "sun_elevation_deg" in sky_p or "elevation_deg" in sky_p: sky.sun_elevation = math.radians(float(sky_p.get("sun_elevation_deg", sky_p.get("elevation_deg"))))
        if "sun_rotation_deg" in sky_p or "rotation_deg" in sky_p: sky.sun_rotation = math.radians(float(sky_p.get("sun_rotation_deg", sky_p.get("rotation_deg"))))
        for a in _SKY_ATTRS:
            if a in sky_p and a != "sky_type" and hasattr(sky, a): setattr(sky, a, bool(sky_p[a]) if a == "sun_disc" else float(sky_p[a]))
        if "dust_density" in sky_p and not hasattr(sky, "dust_density") and hasattr(sky, "aerosol_density"): sky.aerosol_density = float(sky_p["dust_density"])
    if "rotation" in params and (mp := next((n for n in nt.nodes if n.type == "MAPPING"), None)) and "Rotation" in mp.inputs:
        rot = list(mp.inputs["Rotation"].default_value); rot[2] = float(params["rotation"]); mp.inputs["Rotation"].default_value = rot

def _apply_cam_or_light(window, kind, target, params, alias_map):
    import bpy
    scene, is_light, st = window.scene, kind.startswith("light_"), dict(params.get("settings") or {})
    otype = "LIGHT" if is_light else "CAMERA"
    if kind.endswith("_create"):
        name = str(params.get("name") or ("Angelo Light" if is_light else "Angelo Camera"))
        obj = scene.objects.get(name)
        if obj is None or obj.type != otype:
            data = bpy.data.lights.new(name, str(st.get("light_type", "AREA")).upper()) if is_light else bpy.data.cameras.new(name)
            obj = bpy.data.objects.new(name, data); scene.collection.objects.link(obj)
        if params.get("alias"): alias_map["$" + str(params["alias"]).lstrip("$")] = obj
        if not is_light: scene.camera = obj
    else: obj = _resolve_target(window, target, alias_map) or (None if is_light else scene.camera)
    if obj is None or obj.type != otype: return
    if "location" in params: obj.location = [float(v) for v in params["location"]]
    if "rotation" in params: obj.rotation_mode = "XYZ"; obj.rotation_euler = [float(v) for v in params["rotation"]]
    if params.get("look_at") is not None: obj.rotation_mode = "XYZ"; obj.rotation_euler = _acl_spec.look_at_euler(list(obj.location), params["look_at"])
    tkey, rmap = ("light_type", _acl_spec.LIGHT_RNA) if is_light else ("projection", _acl_spec.CAMERA_RNA)
    if tkey in st and obj.data.type != str(st[tkey]).upper(): obj.data.type = str(st[tkey]).upper()
    for k, v in st.items():
        if k == tkey: continue
        if not is_light and k in ("use_dof", "aperture_fstop", "focus_distance") and getattr(obj.data, "dof", None): setattr(obj.data.dof, k, v)
        elif hasattr(obj.data, (rna := rmap.get(k, k))): setattr(obj.data, rna, [float(c) for c in v[:3]] if rna == "color" else v)

def apply_ram_cow_operations(window, operations, *, preview_pass=True):
    """Apply lookdev/lighting/camera/material/transform ops directly in RAM on ``window.scene``."""
    import bpy
    scene, alias_map = window.scene, {}
    for op in operations:
        kind, target, params = str(op.get("kind") or ""), op.get("target"), dict(op.get("parameters") or {})
        if kind in ("world_configure", "world_sky", "world_set"): _apply_world_op(scene, params)
        elif kind in ("light_create", "light_configure", "camera_create", "camera_configure"): _apply_cam_or_light(window, kind, target, params, alias_map)
        elif kind == "transform" and (obj := _resolve_target(window, target, alias_map)) is not None:
            delta = str(params.get("mode") or "SET").upper() in ("DELTA", "OFFSET")
            if params.get("location") is not None:
                loc = [float(v) for v in params["location"]]; obj.location = [obj.location[i] + loc[i] for i in range(3)] if delta else loc
            rot = params.get("rotation") or ([math.radians(float(a)) for a in params["rotation_deg"]] if params.get("rotation_deg") is not None else None)
            if rot is not None:
                obj.rotation_mode = "XYZ"; obj.rotation_euler = [obj.rotation_euler[i] + float(rot[i]) for i in range(3)] if delta else [float(v) for v in rot]
            if params.get("scale") is not None:
                sc = [float(v) for v in params["scale"]]; obj.scale = [obj.scale[i] * sc[i] for i in range(3)] if delta else sc
        elif kind in ("material_principled", "material_configure"):
            obj = _resolve_target(window, target, alias_map)
            mname = params.get("name") or (obj.active_material.name if (obj and getattr(obj, "active_material", None)) else None)
            mat = bpy.data.materials.get(mname) if mname else None
            if mat is None and mname: mat = bpy.data.materials.new(str(mname)); mat.use_nodes = True
            if mat is not None:
                bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if mat.node_tree else None
                for k, v in (params.get("inputs") if isinstance(params.get("inputs"), dict) else params).items():
                    if bsdf is None: break
                    sn = k if k in bsdf.inputs else _BSDF_ALIASES.get(str(k).lower())
                    if sn and sn in bsdf.inputs and not bsdf.inputs[sn].is_linked:
                        if hasattr(bsdf.inputs[sn].default_value, "__len__") and isinstance(v, (list, tuple)):
                            vals = [float(x) for x in v]
                            bsdf.inputs[sn].default_value = vals + [1.0] if len(vals) == 3 and len(bsdf.inputs[sn].default_value) == 4 else vals
                        else: bsdf.inputs[sn].default_value = float(v)
                for tref in ([target] + list(params.get("also") or ())) if target else ():
                    if (tobj := _resolve_target(window, tref, alias_map)) is not None and hasattr(getattr(tobj, "data", None), "materials"):
                        if not len(tobj.data.materials): tobj.data.materials.append(mat)
                        else: tobj.data.materials[0] = mat
        elif kind == "color_management":
            for a in _VIEW_ATTRS:
                if a in params and hasattr(scene.view_settings, a): setattr(scene.view_settings, a, params[a])
        elif kind in ("render_settings", "property_set"):
            vals = params.get("values") if kind == "property_set" else params
            owner = scene if (target is None or (isinstance(target, str) and target.startswith("scn:"))) else (_resolve_target(window, target, alias_map) or scene)
            for path, val in (vals or {}).items():
                if preview_pass and path in _PREVIEW_SKIP_PROPS: continue
                parts, cur = str(path).split("."), owner
                for p in parts[:-1]: cur = getattr(cur, p, None)
                if cur is not None and hasattr(cur, parts[-1]):
                    if parts[-1] == "camera" and isinstance(val, str):
                        if (cobj := _resolve_target(window, val, alias_map)) is not None: cur.camera = cobj
                    else: setattr(cur, parts[-1], val)
        elif kind == "visibility_set" and (obj := _resolve_target(window, target, alias_map)) is not None:
            if params.get("hidden") is not None: obj.hide_viewport = obj.hide_render = bool(params["hidden"])
            if params.get("hide_render") is not None: obj.hide_render = bool(params["hide_render"])

@contextlib.contextmanager
def _persistent_preview_session(window, *, quality, resolution, purpose, tmp_dir, environ):
    """Arm persistent Cycles GPU + AETHER preview + safe render settings; restore 100% on exit."""
    import bpy
    from . import cycles_batch_render, owned_paths, view_render_runner as _vrr
    from .job_settings import DisplayNone
    from .view_render_restore import ResultSlot
    scene, render = window.scene, window.scene.render
    if render.engine == "CYCLES": cycles_batch_render.prewarm_cycles_gpu(bpy, environ=environ)
    saved_r = ([(render, a, getattr(render, a)) for a in ("filepath", "use_file_extension", "resolution_x", "resolution_y", "resolution_percentage", "use_persistent_data") if hasattr(render, a)]
               + [(render.image_settings, a, getattr(render.image_settings, a)) for a in ("use_preview", "color_depth", "color_mode", "file_format") if hasattr(render.image_settings, a)])
    slot, h_armed, p_armed, ok = ResultSlot(), False, False, False
    with contextlib.ExitStack() as stack:
        try:
            slot.enter(); h_armed, p_armed = _vrr.arm_cycles_fast_session(scene)
            cfg = stack.enter_context(mars_aether_preview.aether_preview_context(scene, quality=quality, resolution=resolution, purpose=purpose, file_format="PNG", environ=environ))
            render.resolution_x, render.resolution_y, render.resolution_percentage, render.use_file_extension = int(resolution[0]), int(resolution[1]), 100, False
            render.image_settings.file_format, render.image_settings.color_mode = "PNG", "RGB"
            if hasattr(render.image_settings, "color_depth"): render.image_settings.color_depth = "8"
            if hasattr(render.image_settings, "use_preview"): render.image_settings.use_preview = False
            if hasattr(render, "use_persistent_data"): render.use_persistent_data = True
            for cm in (DisplayNone(), owned_paths.angelo_writes(str(tmp_dir)), bpy.context.temp_override(window=window)): stack.enter_context(cm)
            yield cfg; ok = True
        finally:
            for tgt, attr, orig in reversed(saved_r):
                try: setattr(tgt, attr, orig)
                except Exception: pass  # noqa: BLE001
            try: slot.leave()
            except Exception: pass  # noqa: BLE001
            _vrr.disarm_cycles_fast_session(scene, h_armed, p_armed, succeeded=ok)

def _render_still_png(scene, png_path, err_msg):
    import bpy
    scene.render.filepath = str(png_path); t0 = time.perf_counter()
    res = bpy.ops.render.render("EXEC_DEFAULT", write_still=True, use_viewport=False)
    if "FINISHED" not in set(res) or not png_path.is_file(): raise RuntimeError(err_msg)
    return (time.perf_counter() - t0) * 1000.0

def _flush_view_layer(window):
    if getattr(window, "view_layer", None) is not None: window.view_layer.update()

def run_worker_hydra_batch(window, spec, *, environ=None):
    """Execute a 2-8 variant HYDRA tournament inside the worker with RAM COW & persistent Cycles GPU."""
    if not perf_flags.mars_hydra(environ): raise mars_hydra_tree.HydraDisabledError("MARS-03 HYDRA-TREE is disabled via ANGELO_MARS_HYDRA=0")
    t0, scene, variants = time.perf_counter(), window.scene, list(spec.get("variants") or ())
    if not variants_are_ram_cow_safe(variants): return {"ok": False, "fallback": True, "reason": "non_cow_variants"}
    if scene.camera is None and not any(op.get("kind") == "camera_create" for v in variants for op in v.get("operations", ())):
        return {"ok": False, "fallback": True, "reason": "no_active_camera"}
    metric, raw_pick = str(spec.get("metric") or "BALANCED").strip().upper(), spec.get("pick", "BEST")
    if metric not in mars_hydra_tree._METRICS:
        raise mars_hydra_tree.HydraError(f"metric must be one of {sorted(mars_hydra_tree._METRICS)}, got {metric!r}")
    pick_idx = raw_pick if type(raw_pick) is int else (int(raw_pick) if isinstance(raw_pick, str) and raw_pick.strip().isdigit() else None)
    pick_mode = "INDEX" if pick_idx is not None else str(raw_pick or "BEST").strip().upper()
    if pick_mode not in ("BEST", "SHEET", "INDEX") or (pick_idx is not None and not (0 <= pick_idx < len(variants))):
        raise mars_hydra_tree.HydraError(f"Invalid pick mode: {raw_pick!r}")
    ts = spec.get("tile_size") or (256, 256); tw, th = int(ts[0]), int(ts[1])
    if not (32 <= tw <= 1024 and 32 <= th <= 1024): raise mars_hydra_tree.HydraError(f"tile_size {tw}x{th} out of range (32..1024)")
    quality, out_sheet, base_ckpt = str(spec.get("aether_quality") or "ULTRA_FAST").strip().upper(), spec.get("output_sheet_path"), str(spec.get("base_checkpoint") or "hydra_ram_cow")
    base_snap, entries, restore_ms, render_ms = capture_ram_snapshot(scene), [], [], []
    with tempfile.TemporaryDirectory(prefix="ang_hydra_") as td:
        td_path = Path(td)
        try:
            with _persistent_preview_session(window, quality=quality, resolution=(tw, th), purpose="HYDRA_CONTACT_SHEET", tmp_dir=td_path, environ=environ):
                for idx, var in enumerate(variants):
                    if idx > 0: tr0 = time.perf_counter(); restore_ram_snapshot(scene, base_snap); restore_ms.append((time.perf_counter() - tr0) * 1000.0)
                    b0, lbl = time.perf_counter(), str(var.get("label") or var.get("name") or var.get("id") or f"V{idx + 1}")
                    apply_ram_cow_operations(window, var["operations"], preview_pass=True); _flush_view_layer(window)
                    png_path = td_path / f"v{idx}.png"
                    rm = _render_still_png(scene, png_path, f"HYDRA variant {idx} render failed"); render_ms.append(rm)
                    fw, fh, rgb = mars_hydra_tree._normalize_frame(png_path.read_bytes())
                    score, fmetrics = mars_hydra_tree.score_frame(rgb, fw, fh, metric=metric, variant=var)
                    entries.append({"index": idx, "label": lbl, "score": score, "metrics": fmetrics, "variant": var, "frame": (fw, fh, rgb),
                                    "render_ms": round(rm, 3), "branch_ms": round((time.perf_counter() - b0) * 1000.0, 3)})
        finally: restore_ram_snapshot(scene, base_snap); _flush_view_layer(window)
    ranked = sorted(entries, key=lambda e: (-e["score"], e["index"]))
    for rank_i, item in enumerate(ranked, start=1): item["rank"] = rank_i
    png_bytes = mars_hydra_tree.compose_contact_sheet([it["frame"] for it in ranked], [f"#{it['rank']} {it['label'][:14]} {it['score']:.2f}" for it in ranked], tile_size=(tw, th), winner_index=0)
    sw, sh = struct.unpack(">II", png_bytes[16:24]); saved_path = None
    if out_sheet: mars_hydra_tree._write_bytes_atomic(out_sheet, png_bytes); saved_path = str(out_sheet)
    committed, committed_index = False, None
    if pick_mode in ("BEST", "INDEX"):
        win_var, win_idx = (ranked[0]["variant"], ranked[0]["index"]) if pick_mode == "BEST" else (variants[pick_idx], pick_idx)
        apply_ram_cow_operations(window, win_var["operations"], preview_pass=False); _flush_view_layer(window); committed, committed_index = True, win_idx
    public_rankings, dt_ms = [{k: v for k, v in it.items() if k != "frame"} for it in ranked], round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("mars_hydra_worker", dt_ms, tool="hydra_batch", extra={"variants": len(variants), "metric": metric, "committed": committed}, environ=environ)
    return {
        "ok": True, "fast_path": "IN_WORKER_RAM_COW_PERSISTENT_CYCLES", "metric": metric, "base_checkpoint": base_ckpt,
        "pick": str(raw_pick).upper() if pick_idx is None else pick_idx, "winner": public_rankings[0], "rankings": public_rankings,
        "committed": committed, "committed_index": committed_index, "contact_sheet_size": [int(sw), int(sh)], "contact_sheet_path": saved_path,
        **({} if saved_path else {"contact_sheet_b64": base64.b64encode(png_bytes).decode("ascii")}),
        "restore_ms_avg": round(sum(restore_ms) / len(restore_ms), 3) if restore_ms else 0.0,
        "render_ms_avg": round(sum(render_ms) / len(render_ms), 3) if render_ms else 0.0, "elapsed_ms": dt_ms,
    }

def run_worker_diff_lookdev_gpu(window, spec, *, environ=None):
    """Live Cycles GPU closed-loop lighting mood optimizer (6-10 persistent 128x128 2-spp evals)."""
    from . import mars_diff_lookdev
    if not perf_flags.mars_diff_lookdev(environ): return {"ok": True, "disabled": True, "committed": False, "evals": 0}
    t0, scene = time.perf_counter(), window.scene
    if scene.camera is None: return {"ok": False, "error": "Scene has no active camera for live DIFF-LOOKDEV", "committed": False}
    mood, budget = str(spec.get("mood") or "GOLDEN_HOUR").strip().upper(), max(2, min(16, int(spec.get("evals") or spec.get("budget_evals") or 8)))
    res, commit, base_snap = tuple(spec.get("resolution") or (128, 128)), bool(spec.get("commit", True)), capture_ram_snapshot(scene)
    rim_light = next((o for o in scene.objects if o.type == "LIGHT" and any(k in o.name.lower() for k in ("rim", "fill"))), None)
    rim_base_e = float(rim_light.data.energy) if (rim_light and getattr(rim_light, "data", None)) else 100.0
    init_p = {"sun_elevation_deg": 35.0, "sun_rotation_deg": 30.0, "exposure": float(getattr(scene.view_settings, "exposure", 0.0)), "rim_energy": 1.0}
    if isinstance(spec.get("initial_params"), dict): init_p.update({k: float(spec["initial_params"][k]) for k in init_p if k in spec["initial_params"]})
    def _apply_params(p):
        _, _, bg, sky = _ensure_world_nodes(scene, need_sky=True)
        sky.sun_elevation, sky.sun_rotation = math.radians(float(p["sun_elevation_deg"])), math.radians(float(p["sun_rotation_deg"]))
        bg.inputs["Strength"].default_value = float(p["sky_strength"]) if "sky_strength" in p else max(0.15, min(4.0, 0.45 + 0.35 * float(p["rim_energy"])))
        scene.view_settings.exposure = float(p["exposure"])
        if rim_light is not None and getattr(rim_light, "data", None) is not None: rim_light.data.energy = max(0.0, rim_base_e * float(p["rim_energy"]))
        _flush_view_layer(window)
    render_ms, eval_idx = [], [0]
    with tempfile.TemporaryDirectory(prefix="ang_lookdev_") as td:
        td_path = Path(td)
        try:
            with _persistent_preview_session(window, quality="ULTRA_FAST", resolution=res, purpose="DIFF_LOOKDEV", tmp_dir=td_path, environ=environ):
                def _eval(params):
                    _apply_params(params); png = td_path / f"e{eval_idx[0]}.png"; eval_idx[0] += 1
                    render_ms.append(_render_still_png(scene, png, "DIFF-LOOKDEV GPU preview render failed"))
                    return mars_aether_preview.analyze_frame_telemetry(png, environ=environ)
                opt = mars_diff_lookdev.optimize_lighting_mood(_eval, mood=mood, initial_params=init_p, budget_evals=budget, environ=environ)
        finally: restore_ram_snapshot(scene, base_snap); _flush_view_layer(window)
    best_p = dict(opt["best_params"], sky_strength=round(max(0.15, min(4.0, 0.45 + 0.35 * float(opt["best_params"]["rim_energy"]))), 4))
    if commit: _apply_params(best_p)
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("mars_diff_lookdev_gpu", dt_ms, extra={"mood": opt["mood"], "evals": opt["evals"], "improved_pct": opt["improved_pct"]}, environ=environ)
    return {
        "ok": True, "fast_path": "IN_WORKER_DIFF_LOOKDEV_PERSISTENT_CYCLES", "mood": opt["mood"], "best_params": best_p,
        "initial_loss": opt["initial_loss"], "best_loss": opt["best_loss"], "improved_pct": opt["improved_pct"],
        "evals": opt["evals"], "committed": commit, "telemetry": opt["telemetry"],
        "render_ms_avg": round(sum(render_ms) / len(render_ms), 3) if render_ms else 0.0, "elapsed_ms": dt_ms,
    }

def _call_worker_scene_diff(client, prefix, spec):
    against, spill = write_ipc_spec(prefix, spec)
    try: code, msg, res = client.call("angelo_query", {"queries": [{"kind": "SCENE_DIFF", "against": against}], "precision": "FULL"})
    finally: cleanup_ipc_spec(spill)
    items = res.get("results") if isinstance(res, dict) else None
    item0 = items[0] if (isinstance(items, list) and items and isinstance(items[0], dict)) else None
    data = item0.get("data") if (item0 and item0.get("ok")) else None
    if isinstance(data, dict) and data.get("committed") and (tbl := getattr(client, "table", None)) is not None and hasattr(tbl, "scene_handle"):
        tbl.scene_handle = None
    return code, msg, data

def call_worker_hydra_batch(client, spec):
    """Host helper: invoke ``__hydra_batch__`` in worker via ``SCENE_DIFF``; returns result dict or None."""
    code, _msg, data = _call_worker_scene_diff(client, HYDRA_BATCH_PREFIX, spec)
    return data if (code == "ok" and isinstance(data, dict) and data.get("ok") is True and isinstance(data.get("rankings"), list) and isinstance(data.get("winner"), dict)) else None

def call_worker_diff_lookdev_gpu(client, spec):
    """Host helper: invoke ``__diff_lookdev_gpu__`` in worker via ``SCENE_DIFF``."""
    code, msg, data = _call_worker_scene_diff(client, DIFF_LOOKDEV_PREFIX, spec)
    return code, msg, (data if isinstance(data, dict) else {"ok": False, "error": msg})
