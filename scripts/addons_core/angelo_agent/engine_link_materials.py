# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Link v2 material state, shader compilation, content-addressed blob cache, and glTF/MTLX sidecars.

Works across Godot 4.4-4.7, Unity 6.5 (Built-in/URP/HDRP), Unreal 5.8/5.9, and Web (Three.js).
Keeps large shader / MaterialX XML payloads out of the 64 KiB JSON header via content-addressed
blob framing (``blob_have`` / ``blob_need`` / ``blob_put``) and stamps ``extras.angelo_material``
into glTF exports so live previews and durable re-imports share exact material identity.
"""

import hashlib
import json
import os
from pathlib import Path

from .engine_link_coords import finite_floats as _finite_floats, finite_scalar as _finite_scalar
from .engine_link_material_ir import (
    BSDF_SOCKETS,
    extract_material_ir,
    find_active_bsdf,
    linear_to_srgb,
    needs_custom_shader,
    srgb_to_linear_channel,
)

_BSDF_PARAM_MAP = {k: v[0] for k, v in BSDF_SOCKETS.items()}
_COLOR_KEYS = frozenset({"base_color", "specular_tint", "coat_tint", "sheen_tint", "emission_color"})


def apply_material_entry(bpy_mod, item, *, allowed_mats=None, mark_fn=None):
    """Apply inbound material parameter edits onto the active Material Output BSDF (respects linked sockets)."""
    mat_name = str(item.get("material") or item.get("name") or "").strip()
    params = item.get("parameters") or item.get("params") or {}
    if not mat_name or not isinstance(params, dict):
        return False
    if allowed_mats is not None and mat_name not in allowed_mats:
        return False
    mat = bpy_mod.data.materials.get(mat_name)
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return False
    bsdf = find_active_bsdf(mat.node_tree)
    if bsdf is None:
        return False
    is_srgb = str(item.get("color_space") or "linear").lower() == "srgb"
    force = bool(item.get("force", False))
    changed = False
    for key, val in params.items():
        klow = str(key).lower()
        sock_name = _BSDF_PARAM_MAP.get(klow)
        if not sock_name or sock_name not in bsdf.inputs:
            continue
        sock = bsdf.inputs[sock_name]
        if not force and getattr(sock, "is_linked", False):
            continue
        if isinstance(val, bool) and klow == "geometry_thin_walled":
            sock.default_value = bool(val)
            changed = True
        elif isinstance(val, (list, tuple)) and len(val) in (3, 4):
            vec = _finite_floats(val, len(val))
            if vec is None:
                continue
            rgb = [srgb_to_linear_channel(c) for c in vec[:3]] if (is_srgb and klow in _COLOR_KEYS) else list(vec[:3])
            rgba = [rgb[0], rgb[1], rgb[2], vec[3] if len(vec) == 4 else 1.0]
            sock.default_value = rgba[:len(sock.default_value)]
            changed = True
        else:
            sc = _finite_scalar(val)
            if sc is not None and not hasattr(sock.default_value, "__len__"):
                sock.default_value = sc
                changed = True
    if changed and mark_fn is not None:
        mark_fn(f"mat:{mat_name}")
    return changed
from .materialx_io import openpbr_to_mtlx_xml, read_openpbr_from_material, validate_mtlx_with_sdk
from .shader_emit_godot import emit_godot_spatial_shader
from .shader_emit_hlsl import emit_threejs_material_spec, emit_unity_hlsl

_BLOB_STORE = {}       # sha256_hex -> bytes
_CLIENT_BLOBS = {}     # client_id -> set(sha256_hex)
_CLIENT_TOPOS = {}     # client_id -> {material_uid: topology_hash}
_MAT_REVISIONS = {}    # material_uid -> int
_CLIENT_STATUS = {}    # client_id -> list[dict]


def clear_material_state(client_id=None):
    if client_id is None:
        _BLOB_STORE.clear()
        _CLIENT_BLOBS.clear()
        _CLIENT_TOPOS.clear()
        _MAT_REVISIONS.clear()
        _CLIENT_STATUS.clear()
    else:
        _CLIENT_BLOBS.pop(client_id, None)
        _CLIENT_TOPOS.pop(client_id, None)
        _CLIENT_STATUS.pop(client_id, None)


def put_blob(data):
    """Store bytes in the content-addressed blob cache and return ``(sha256_hex, size)``."""
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    digest = hashlib.sha256(raw).hexdigest()
    _BLOB_STORE[digest] = raw
    return digest, len(raw)


def get_blob(digest):
    return _BLOB_STORE.get(str(digest or ""))


def note_client_blobs(client_id, digests):
    known = _CLIENT_BLOBS.setdefault(client_id, set())
    for d in digests or ():
        if isinstance(d, str) and len(d) == 64:
            known.add(d)


def handle_blob_need(server, client_id, header):
    """Reply to ``blob_need`` with ``blob_put`` binary frames for requested content hashes."""
    if server is None:
        return 0
    sent = 0
    for digest in header.get("hashes") or ():
        blob = get_blob(digest)
        if blob is None:
            continue
        if server.send(client_id, {"type": "blob_put", "hash": digest, "bytes": len(blob)}, blob):
            _CLIENT_BLOBS.setdefault(client_id, set()).add(digest)
            sent += 1
    return sent


def record_material_status(client_id, header):
    """Record client compile/fallback/fidelity reports received via ``material_status``."""
    items = _CLIENT_STATUS.setdefault(client_id, [])
    items.append({
        "uid": str(header.get("uid") or ""),
        "material": str(header.get("material") or ""),
        "topology_hash": str(header.get("topology_hash") or ""),
        "status": str(header.get("status") or ""),
        "message": str(header.get("message") or "")[:300],
    })
    del items[:-40]


def client_statuses(client_id=None):
    if client_id is not None:
        return list(_CLIENT_STATUS.get(client_id, ()))
    out = []
    for entries in _CLIENT_STATUS.values():
        out.extend(entries)
    return out


def compile_material_for_engine(mat, ir, engine):
    """Compile optional engine-native shader / MaterialX payload for ``ir``."""
    eng = str(engine or "godot").lower()
    if eng == "godot":
        return emit_godot_spatial_shader(ir)
    if eng == "unity":
        return emit_unity_hlsl(ir)
    if eng == "unreal":
        if not ir.get("compile_channels") and not ir.get("advanced_lobes"):
            return None
        diags = []
        xml_text = openpbr_to_mtlx_xml(
            ir["name"], read_openpbr_from_material(mat), node_tree=getattr(mat, "node_tree", None),
            diagnostics=diags,
        )
        sdk = validate_mtlx_with_sdk(xml_text)
        return {
            "language": "mtlx",
            "material_uid": ir["uid"],
            "material_name": ir["name"],
            "topology_hash": ir["topology_hash"],
            "code": xml_text,
            "sdk_validation": sdk,
            "diagnostics": diags,
        }
    if eng == "web":
        return emit_threejs_material_spec(ir)
    return None


def _params_with_srgb(params):
    """Return ``(linear_params, srgb_colors)`` so engines never confuse colour spaces."""
    srgb = {}
    for k in ("base_color", "specular_tint", "coat_tint", "sheen_tint", "emission_color"):
        if k in params:
            srgb[k] = linear_to_srgb(params[k])
    return params, srgb


def build_material_frames(scene, client_id, engine="godot", capabilities=()):
    """Build ``material_state`` (on topology change) and ``material_params`` frames for ``client_id``.

    Returns list of ``(header_dict, binary_payload)``. On the first pass for ``client_id``,
    establishes topology state cleanly and emits ``material_state`` only for custom-shader materials.
    """
    caps = set(capabilities or ())
    if not ({"shaders", "material_v2", "materialx"} & caps):
        return []
    prev_topos = _CLIENT_TOPOS.setdefault(client_id, {})
    known_blobs = _CLIENT_BLOBS.setdefault(client_id, set())
    frames = []
    seen = set()

    for obj in getattr(scene, "objects", ()):
        for slot in getattr(obj, "material_slots", ()) or ():
            mat = getattr(slot, "material", None)
            if mat is None or mat.name in seen:
                continue
            seen.add(mat.name)
            ir = extract_material_ir(mat)
            if not ir["has_bsdf"]:
                continue
            uid = ir["uid"]
            topo = ir["topology_hash"]
            if prev_topos.get(uid) == topo:
                continue
            prev_topos[uid] = topo
            rev = _MAT_REVISIONS[uid] = _MAT_REVISIONS.get(uid, 0) + 1
            compiled = compile_material_for_engine(mat, ir, engine)
            shader_hash = ""
            shader_lang = ""
            payload = b""
            if compiled and isinstance(compiled.get("code"), str):
                shader_lang = compiled["language"]
                shader_hash, _sz = put_blob(compiled["code"])
                if shader_hash not in known_blobs:
                    payload = compiled["code"].encode("utf-8")
                    known_blobs.add(shader_hash)
            lin_params, srgb_colors = _params_with_srgb(ir["parameters"])
            hdr = {
                "type": "material_state",
                "uid": uid,
                "material": ir["name"],
                "revision": rev,
                "topology_hash": topo,
                "engine": str(engine or "godot"),
                "color_space": "linear",
                "parameters": lin_params,
                "parameters_srgb": srgb_colors,
                "linked_sockets": ir["linked_sockets"],
                "fidelity": ir["fidelity"],
                "socket_fidelity": ir["socket_fidelity"],
                "advanced_lobes": ir["advanced_lobes"],
                "pom": ir["pom"],
                "diagnostics": ir["diagnostics"][:12],
                "shader_language": shader_lang,
                "shader_hash": shader_hash,
                "uniforms": compiled.get("uniforms", {}) if isinstance(compiled, dict) else {},
            }
            frames.append((hdr, payload))
    return frames


def gltf_material_extras(blender_material, *, engine="godot"):
    """Build compact ``extras.angelo_material`` dictionary stamped into glTF exports."""
    if blender_material is None:
        return None
    ir = extract_material_ir(blender_material)
    if not ir["has_bsdf"]:
        return None
    meta = {
        "uid": ir["uid"],
        "name": ir["name"],
        "topology_hash": ir["topology_hash"],
        "color_space": "linear",
        "fidelity": ir["fidelity"],
        "socket_fidelity": ir["socket_fidelity"],
        "advanced_lobes": ir["advanced_lobes"],
        "linked_sockets": ir["linked_sockets"],
        "bake_channels": ir["bake_channels"],
    }
    if ir["pom"]:
        meta["pom"] = ir["pom"]
    for key in ("subsurface_weight", "subsurface_radius", "thin_film_thickness", "thin_film_ior",
                "sheen_weight", "sheen_roughness", "coat_weight", "coat_roughness", "specular_anisotropy"):
        if key in ir["parameters"]:
            meta[key] = ir["parameters"][key]
    if needs_custom_shader(ir, "godot"):
        gd = emit_godot_spatial_shader(ir)
        if gd is not None:
            meta["gdshader"] = gd["code"]
            meta["gdshader_uniforms"] = gd["uniforms"]
    return {"angelo_material": meta}


def write_unreal_mtlx_sidecars(scene, asset_path):
    """Write validated MaterialX v1.39 ``.mtlx`` sidecars + manifest beside an Unreal ``.glb`` save.

    Manifest records SHA-256 hashes of every generated file so user-edited `.mtlx` assets are
    never silently overwritten on subsequent saves.
    """
    if scene is None or not asset_path:
        return []
    asset_p = Path(asset_path)
    out_dir = asset_p.parent / (asset_p.stem + "_mtlx")
    manifest_p = out_dir / "angelo_mtlx_manifest.json"
    from . import shared_replace
    prev_manifest = {}
    if manifest_p.is_file():
        try:
            prev_manifest = json.loads(shared_replace.read_text(manifest_p, encoding="utf-8"))
        except Exception:
            prev_manifest = {}

    written = []
    new_manifest = {"version": 1, "asset": asset_p.name, "materials": {}}
    seen = set()
    for obj in getattr(scene, "objects", ()):
        for slot in getattr(obj, "material_slots", ()) or ():
            mat = getattr(slot, "material", None)
            if mat is None or mat.name in seen:
                continue
            seen.add(mat.name)
            ir = extract_material_ir(mat)
            if not ir["has_bsdf"]:
                continue
            diags = []
            xml_text = openpbr_to_mtlx_xml(
                mat.name, read_openpbr_from_material(mat), node_tree=getattr(mat, "node_tree", None),
                diagnostics=diags,
            )
            sdk = validate_mtlx_with_sdk(xml_text)
            safe = "".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in mat.name) or "Material"
            fname = f"{safe}.mtlx"
            out_dir.mkdir(parents=True, exist_ok=True)
            target = out_dir / fname
            xml_bytes = xml_text.encode("utf-8")
            new_sha = hashlib.sha256(xml_bytes).hexdigest()

            # Ownership guard: never overwrite a .mtlx file edited by the artist outside Angelo.
            prev_entry = (prev_manifest.get("materials") or {}).get(ir["uid"])
            if target.is_file() and prev_entry and prev_entry.get("sha256"):
                disk_sha = hashlib.sha256(shared_replace.read_bytes(target)).hexdigest()
                if disk_sha != prev_entry["sha256"]:
                    new_manifest["materials"][ir["uid"]] = dict(prev_entry, skipped_user_edited=True)
                    continue
            tmp = target.with_suffix(".mtlx.tmp")
            tmp.write_bytes(xml_bytes)
            shared_replace.replace(tmp, target)
            entry = {
                "uid": ir["uid"], "name": mat.name, "file": fname, "sha256": new_sha,
                "topology_hash": ir["topology_hash"], "fidelity": ir["fidelity"],
                "sdk_valid": sdk.get("valid", True), "diagnostics": diags,
            }
            new_manifest["materials"][ir["uid"]] = entry
            written.append(str(target))

    if new_manifest["materials"]:
        tmp_m = manifest_p.with_suffix(".json.tmp")
        tmp_m.write_text(json.dumps(new_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        shared_replace.replace(tmp_m, manifest_p)
    return written
