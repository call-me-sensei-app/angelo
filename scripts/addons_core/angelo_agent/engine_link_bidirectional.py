# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live-Link Bidirectional Engine Sync (Unreal / Unity / Godot) over authenticated ``angelo-link`` (v3.2.0).

Handles both directions without creating an extra network port (multiplexed onto the HMAC-SHA256
loopback ``LinkServer``):
- **Engine -> Angelo (inbound):** applies finite, scoped local transform, camera, MaterialX/OpenPBR
  parameter, and type-checked Geometry Nodes parameter deltas onto the linked session's scene with
  loop-suppression tokens and a single Undo step per batch.
- **Angelo -> Engine (outbound):** computes compact incremental JSON delta patches (local transforms,
  MaterialX/OpenPBR params, lights, depsgraph-dirty mesh/cloth vertex deltas, rig pose bones) chunked
  safely below the 64 KiB header frame limit.
"""

import hashlib
import math
import time

import numpy as np

from .engine_link_coords import (  # noqa: F401
    MAX_DELTA_HEADER_BYTES, blender_pos_to_engine, blender_quat_to_engine, blender_scale_to_engine,
    chunk_delta_frames, engine_pos_to_blender, engine_quat_to_blender, engine_scale_to_blender,
    finite_floats as _finite_floats, finite_scalar as _finite_scalar,
)
INBOUND_TYPES = frozenset({"sync_delta", "transform_sync", "camera_sync", "material_sync", "param_update"})
LOOP_SUPPRESS_SECONDS = 0.35
_SUPPRESSED_OBJECTS, _LAST_OUTBOUND_STATE, _DIRTY_MESHES, _DEPSGRAPH_WATCHED = {}, {}, set(), False


# ---------------------------------------------------------------------------
# Loop suppression & depsgraph dirty tracking
# ---------------------------------------------------------------------------

def mark_inbound_applied(obj_name, *, duration=LOOP_SUPPRESS_SECONDS):
    if obj_name:
        _SUPPRESSED_OBJECTS[str(obj_name)] = time.monotonic() + float(duration)


def is_outbound_suppressed(obj_name):
    exp = _SUPPRESSED_OBJECTS.get(str(obj_name))
    if exp is None:
        return False
    if time.monotonic() > exp:
        _SUPPRESSED_OBJECTS.pop(str(obj_name), None)
        return False
    return True


def note_depsgraph(depsgraph):
    """Record mesh object names whose geometry updated so idle frames do 0 B/s vertex hashing."""
    global _DEPSGRAPH_WATCHED
    _DEPSGRAPH_WATCHED = True
    if depsgraph is None:
        return
    for update in getattr(depsgraph, "updates", ()):
        if not getattr(update, "is_updated_geometry", False):
            continue
        ident = getattr(update, "id", None)
        orig = getattr(ident, "original", ident)
        name = getattr(orig, "name", "")
        if name:
            _DIRTY_MESHES.add(name)


def clear_sync_state(client_id=None):
    global _DEPSGRAPH_WATCHED
    if client_id is None:
        _SUPPRESSED_OBJECTS.clear()
        _LAST_OUTBOUND_STATE.clear()
        _DIRTY_MESHES.clear()
        _DEPSGRAPH_WATCHED = False
    else:
        _LAST_OUTBOUND_STATE.pop(client_id, None)


# ---------------------------------------------------------------------------
# Inbound Engine -> Angelo Live Delta Application
# ---------------------------------------------------------------------------

_BSDF_PARAM_MAP = {
    "base_color": "Base Color", "roughness": "Roughness", "metallic": "Metallic", "ior": "IOR",
    "coat_weight": "Coat Weight", "coat_roughness": "Coat Roughness", "emission_color": "Emission Color",
    "emission_strength": "Emission Strength", "alpha": "Alpha", "specular_ior_level": "Specular IOR Level",
}


def _apply_transform_entry(scene, engine, item):
    name = str(item.get("name") or item.get("object") or "").strip()
    if not name or scene is None:
        return False
    obj = scene.objects.get(name)
    if obj is None:
        return False
    changed = False
    loc = _finite_floats(item.get("location"), 3)
    if loc is not None:
        obj.location = engine_pos_to_blender(loc, engine)
        changed = True
    quat = _finite_floats(item.get("rotation_quat"), 4)
    if quat is not None:
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = engine_quat_to_blender(quat, engine)
        changed = True
    else:
        euler = _finite_floats(item.get("rotation_euler"), 3)
        if euler is not None:
            obj.rotation_euler = euler
            changed = True
    scl = _finite_floats(item.get("scale"), 3)
    if scl is not None:
        obj.scale = engine_scale_to_blender(scl, engine)
        changed = True
    if "visible" in item and isinstance(item["visible"], bool):
        obj.hide_viewport = not item["visible"]
        changed = True
    if changed:
        mark_inbound_applied(name)
    return changed


def _scene_material_names(scene):
    if scene is None:
        return None
    names = set()
    for obj in getattr(scene, "objects", ()):
        for slot in getattr(obj, "material_slots", ()) or ():
            mat = getattr(slot, "material", None)
            if mat is not None:
                names.add(mat.name)
    return names


def _apply_material_entry(bpy_mod, item, allowed_mats=None):
    mat_name = str(item.get("material") or item.get("name") or "").strip()
    params = item.get("parameters") or item.get("params") or {}
    if not mat_name or not isinstance(params, dict):
        return False
    if allowed_mats is not None and mat_name not in allowed_mats:
        return False
    mat = bpy_mod.data.materials.get(mat_name)
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return False
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return False
    changed = False
    for key, val in params.items():
        sock_name = _BSDF_PARAM_MAP.get(str(key).lower())
        if not sock_name or sock_name not in bsdf.inputs:
            continue
        sock = bsdf.inputs[sock_name]
        if isinstance(val, (list, tuple)) and len(val) in (3, 4):
            vec = _finite_floats(val, len(val))
            if vec is None:
                continue
            rgba = [vec[0], vec[1], vec[2], vec[3] if len(vec) == 4 else 1.0]
            sock.default_value = rgba[:len(sock.default_value)]
            changed = True
        else:
            sc = _finite_scalar(val)
            if sc is not None and not hasattr(sock.default_value, "__len__"):
                sock.default_value = sc
                changed = True
    if changed:
        mark_inbound_applied(f"mat:{mat_name}")
    return changed


def _validate_socket_value(socket, raw):
    """Allow only safe primitive values (bool, finite int/float, short str, <=4D finite vectors)."""
    stype = str(getattr(socket, "socket_type", "") or "").upper()
    if isinstance(raw, bool):
        return raw if ("BOOL" in stype or not stype) else None
    if isinstance(raw, int):
        if "INT" in stype or not stype:
            return int(raw)
        if "FLOAT" in stype or "VALUE" in stype:
            return float(raw)
        return None
    if isinstance(raw, float):
        if not math.isfinite(raw):
            return None
        if "INT" in stype:
            return int(round(raw))
        return float(raw)
    if isinstance(raw, str):
        return raw[:256] if ("STRING" in stype or not stype) else None
    if isinstance(raw, (list, tuple)) and 2 <= len(raw) <= 4:
        vec = _finite_floats(raw, len(raw))
        if vec is not None and (not stype or any(k in stype for k in ("VECTOR", "RGBA", "COLOR", "ROTATION"))):
            return list(vec)
    return None


def _apply_geonodes_param(scene, item):
    obj_name = str(item.get("object") or item.get("name") or "").strip()
    mod_name = str(item.get("modifier") or "").strip()
    params = item.get("parameters") or item.get("params") or {}
    if not obj_name or not isinstance(params, dict) or scene is None:
        return False
    obj = scene.objects.get(obj_name)
    if obj is None:
        return False
    mod = (obj.modifiers.get(mod_name) if mod_name else
           next((m for m in obj.modifiers if m.type == "NODES"), None))
    if mod is None or getattr(mod, "node_group", None) is None:
        return False
    changed = False
    for socket in getattr(mod.node_group.interface, "items_tree", ()):
        if getattr(socket, "in_out", "") != "INPUT" or socket.name not in params:
            continue
        val = _validate_socket_value(socket, params[socket.name])
        if val is None:
            continue
        try:
            mod[socket.identifier] = val
            changed = True
        except Exception:
            pass
    if changed:
        obj.update_tag()
        mark_inbound_applied(obj_name)
    return changed


def apply_inbound_message(bpy_mod, engine, header, *, scene=None):
    """Apply an authenticated inbound engine Live-Link message onto the linked Blender scene."""
    target_scene = scene if scene is not None else getattr(getattr(bpy_mod, "context", None), "scene", None)
    kind = str(header.get("type") or "")
    applied = {"transforms": 0, "materials": 0, "params": 0, "camera": False}
    if target_scene is None:
        return applied
    allowed_mats = _scene_material_names(target_scene)

    if kind == "transform_sync":
        items = header.get("objects") or ([header] if header.get("name") or header.get("object") else [])
        for it in items:
            if isinstance(it, dict) and _apply_transform_entry(target_scene, engine, it):
                applied["transforms"] += 1
    elif kind == "material_sync":
        items = header.get("materials") or ([header] if header.get("material") or header.get("name") else [])
        for it in items:
            if isinstance(it, dict) and _apply_material_entry(bpy_mod, it, allowed_mats=allowed_mats):
                applied["materials"] += 1
    elif kind == "param_update":
        if _apply_geonodes_param(target_scene, header):
            applied["params"] += 1
    elif kind == "camera_sync" and target_scene.camera is not None:
        cam_entry = dict(header, name=target_scene.camera.name)
        applied["camera"] = _apply_transform_entry(target_scene, engine, cam_entry)
        fov = _finite_scalar(header.get("fov_deg"))
        if fov is not None and getattr(target_scene.camera, "data", None) is not None:
            target_scene.camera.data.angle = math.radians(max(5.0, min(160.0, fov)))
            applied["camera"] = True
    elif kind == "sync_delta":
        for it in header.get("transforms") or ():
            if isinstance(it, dict) and _apply_transform_entry(target_scene, engine, it):
                applied["transforms"] += 1
        for it in header.get("materials") or ():
            if isinstance(it, dict) and _apply_material_entry(bpy_mod, it, allowed_mats=allowed_mats):
                applied["materials"] += 1
        for it in header.get("params") or ():
            if isinstance(it, dict) and _apply_geonodes_param(target_scene, it):
                applied["params"] += 1
        if isinstance(header.get("camera"), dict) and target_scene.camera is not None:
            cam_entry = dict(header["camera"], name=target_scene.camera.name)
            applied["camera"] = _apply_transform_entry(target_scene, engine, cam_entry)

    if any(applied.values()) and not getattr(getattr(bpy_mod, "app", None), "background", False):
        try:
            bpy_mod.ops.ed.undo_push(message=f"Angelo Live-Link ({engine})")
        except Exception:
            pass
    return applied


# ---------------------------------------------------------------------------
# Outbound Angelo -> Engine Incremental Delta Builder (sub-frame live sync!)
# ---------------------------------------------------------------------------

def _local_quaternion_wxyz(obj):
    if hasattr(obj, "matrix_local"):
        try:
            q = obj.matrix_local.to_quaternion()
            return tuple(round(float(x), 5) for x in q)
        except Exception:
            pass
    if getattr(obj, "rotation_mode", "") == "QUATERNION" and hasattr(obj, "rotation_quaternion"):
        return tuple(round(float(x), 5) for x in obj.rotation_quaternion)
    if hasattr(obj, "rotation_euler") and hasattr(obj.rotation_euler, "to_quaternion"):
        return tuple(round(float(x), 5) for x in obj.rotation_euler.to_quaternion())
    if hasattr(obj, "matrix_world"):
        return tuple(round(float(x), 5) for x in obj.matrix_world.to_quaternion())
    return (1.0, 0.0, 0.0, 0.0)


def _material_digest_and_params(mat):
    if mat is None or not getattr(mat, "use_nodes", False) or getattr(mat, "node_tree", None) is None:
        return None
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return None
    out = {}
    for key, sock_name in _BSDF_PARAM_MAP.items():
        if sock_name in bsdf.inputs:
            dv = bsdf.inputs[sock_name].default_value
            if hasattr(dv, "__len__"):
                out[key] = [round(float(x), 4) for x in dv]
            else:
                out[key] = round(float(dv), 4)
    return out


def _mesh_vertex_signature(obj, max_verts=65536, *, depsgraph=None):
    """Compute a fast zero-copy blake2b signature & float32 coords (evaluated when deformed)."""
    mesh = getattr(obj, "data", None)
    if obj.type != "MESH" or mesh is None or not hasattr(mesh, "vertices"):
        return None, None
    use_eval = (depsgraph is not None and hasattr(obj, "evaluated_get")
                and (bool(getattr(obj, "modifiers", ())) or getattr(mesh, "shape_keys", None) is not None))
    eval_obj = None
    src_mesh = mesh
    try:
        if use_eval:
            eval_obj = obj.evaluated_get(depsgraph)
            src_mesh = eval_obj.to_mesh()
        nv = len(src_mesh.vertices) if src_mesh is not None else 0
        if nv == 0 or nv > max_verts:
            return None, None
        co = np.empty(nv * 3, dtype=np.float32)
        src_mesh.vertices.foreach_get("co", co)
        digest = hashlib.blake2b(memoryview(co), digest_size=12).hexdigest()
        return (nv, digest), co.reshape(nv, 3)
    finally:
        if eval_obj is not None:
            try:
                eval_obj.to_mesh_clear()
            except Exception:
                pass


def _verts_to_engine_bytes(co_nx3, engine="godot"):
    eng = str(engine or "godot").lower()
    if eng == "godot":
        out = np.column_stack([co_nx3[:, 0], co_nx3[:, 2], -co_nx3[:, 1]])
    elif eng == "unity":
        out = np.column_stack([co_nx3[:, 0], co_nx3[:, 2], co_nx3[:, 1]])
    elif eng == "unreal":
        out = np.column_stack([co_nx3[:, 1] * 100.0, co_nx3[:, 0] * 100.0, co_nx3[:, 2] * 100.0])
    else:
        out = co_nx3
    return np.ascontiguousarray(out, dtype="<f4").tobytes()


def build_outbound_delta_frame(scene, client_id, engine="godot", *, include_mesh_deltas=True,
                               _mesh_cache=None, _depsgraph=None):
    """Return ``(header_dict, binary_payload)`` with local transforms, materials, rigs, lights & mesh deltas."""
    prev = _LAST_OUTBOUND_STATE.setdefault(client_id, {})
    cur = {}
    transforms_out, materials_out, rigs_out, lights_out, mesh_deltas = [], [], [], [], []
    payload_chunks = []
    payload_offset = 0
    seen_mats = set()
    mesh_cache = _mesh_cache if _mesh_cache is not None else {}

    for obj in getattr(scene, "objects", ()):
        name = obj.name
        if is_outbound_suppressed(name):
            # Keep suppressed entries in cur so they are NEVER falsely emitted in removed[].
            for k in (name, f"mesh:{name}", f"rig:{name}", f"light:{name}"):
                if k in prev:
                    cur[k] = prev[k]
            continue
        loc = tuple(round(float(x), 5) for x in obj.location)
        quat = _local_quaternion_wxyz(obj)
        scl = tuple(round(float(x), 5) for x in obj.scale)
        parent_name = obj.parent.name if getattr(obj, "parent", None) is not None else ""
        sig = (loc, quat, scl, bool(getattr(obj, "hide_viewport", False)), parent_name)
        cur[name] = sig
        if prev.get(name) != sig:
            transforms_out.append({
                "name": name, "type": obj.type, "parent": parent_name,
                "location": list(blender_pos_to_engine(loc, engine)),
                "rotation_quat": list(blender_quat_to_engine(quat, engine)),
                "scale": list(blender_scale_to_engine(scl, engine)),
                "visible": not bool(getattr(obj, "hide_viewport", False)),
            })

        if include_mesh_deltas and obj.type == "MESH":
            mkey = f"mesh:{name}"
            if _DEPSGRAPH_WATCHED and mkey in prev and name not in _DIRTY_MESHES:
                cur[mkey] = prev[mkey]
            else:
                if name not in mesh_cache:
                    mesh_cache[name] = _mesh_vertex_signature(obj, depsgraph=_depsgraph)
                msig, co_arr = mesh_cache[name]
                if msig is not None:
                    cur[mkey] = msig
                    if mkey in prev and prev[mkey] != msig and co_arr is not None:
                        vbytes = _verts_to_engine_bytes(co_arr, engine)
                        mesh_deltas.append({
                            "name": name, "vertex_count": msig[0],
                            "byte_offset": payload_offset, "byte_length": len(vbytes),
                        })
                        payload_chunks.append(vbytes)
                        payload_offset += len(vbytes)

        if obj.type == "ARMATURE" and getattr(obj, "pose", None) is not None:
            bones = {}
            for pb in obj.pose.bones[:128]:
                bq = tuple(round(float(x), 4) for x in pb.matrix_basis.to_quaternion())
                bones[pb.name] = list(blender_quat_to_engine(bq, engine))
            rkey = f"rig:{name}"
            cur[rkey] = bones
            if prev.get(rkey) != bones:
                rigs_out.append({"armature": name, "bones": bones})

        if obj.type == "LIGHT" and getattr(obj, "data", None) is not None:
            ld = obj.data
            l_sig = (ld.type, round(float(ld.energy), 3), tuple(round(float(c), 4) for c in ld.color))
            lkey = f"light:{name}"
            cur[lkey] = l_sig
            if prev.get(lkey) != l_sig:
                lights_out.append({"name": name, "light_type": ld.type, "energy": l_sig[1], "color": list(l_sig[2])})

        for slot in getattr(obj, "material_slots", ()) or ():
            mat = getattr(slot, "material", None)
            if mat is None or mat.name in seen_mats:
                continue
            seen_mats.add(mat.name)
            mkey = f"mat:{mat.name}"
            if is_outbound_suppressed(mkey):
                if mkey in prev:
                    cur[mkey] = prev[mkey]
                continue
            mp = _material_digest_and_params(mat)
            if mp is not None:
                cur[mkey] = mp
                if prev.get(mkey) != mp:
                    materials_out.append({"material": mat.name, "parameters": mp})

    removed = [k for k in prev if not k.startswith(("rig:", "light:", "mat:", "mesh:")) and k not in cur]
    _LAST_OUTBOUND_STATE[client_id] = cur
    if not (transforms_out or materials_out or rigs_out or lights_out or mesh_deltas or removed):
        return None, b""
    header = {
        "type": "scene_delta", "engine": str(engine or "godot"),
        "transforms": transforms_out, "materials": materials_out,
        "rigs": rigs_out, "lights": lights_out, "mesh_deltas": mesh_deltas, "removed": removed,
    }
    return header, b"".join(payload_chunks)


def build_outbound_delta(scene, client_id, engine="godot"):
    """Compute a compact incremental JSON delta patch for ``client_id`` (transforms, materials, rigs, lights)."""
    header, _payload = build_outbound_delta_frame(scene, client_id, engine=engine, include_mesh_deltas=False)
    return header


def push_bidirectional_deltas(server, scene, *, only=None):
    """Stream incremental live deltas to authenticated ``bidirectional`` clients serving this session."""
    if server is None or scene is None:
        return 0
    targets = [
        (cid, info) for cid, info in server.clients().items()
        if "bidirectional" in (info.get("capabilities") or ()) and (only is None or only(info))
    ]
    if not targets:
        return 0
    depsgraph = None
    try:
        import bpy
        depsgraph = bpy.context.evaluated_depsgraph_get()
    except Exception:
        depsgraph = None
    mesh_cache = {}
    sent = 0
    for cid, info in targets:
        header, payload = build_outbound_delta_frame(
            scene, cid, engine=info.get("engine", "godot"),
            _mesh_cache=mesh_cache, _depsgraph=depsgraph,
        )
        if header is None:
            continue
        frame_sent = False
        for f_hdr, f_pay in chunk_delta_frames(header, payload):
            if server.send(cid, f_hdr, f_pay):
                frame_sent = True
        if frame_sent:
            sent += 1
    _DIRTY_MESHES.clear()
    return sent
