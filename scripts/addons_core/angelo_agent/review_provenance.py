# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Review capture provenance pinning (source/inferred views, bind, mesh, UV, atlas, shader, light, lens, outfit).

Detects stale atlases with unchanged geometry, stale geometry with unchanged filenames, and camera/light drift
across contact sheets, thumbnails, renders, and review videos. Pure Python for verification; lazy bpy for reading.
"""

import datetime
import hashlib
import json
import os
from pathlib import Path

from . import view_png

PROVENANCE_FORMAT = "angelo.review_provenance@1"
PROVENANCE_PNG_KEY = "angelo.provenance.v1"


def canonical_digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


_FILE_SHA_CACHE = {}


def sha256_file(path):
    """Streaming SHA-256 of a file with stat-keyed cache and stat-change race detection."""
    p = Path(path)
    stamp = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)  # noqa: E731
    st0 = p.stat()
    key = (str(p), stamp(st0))
    cached = _FILE_SHA_CACHE.get(key)
    if cached is not None:
        return cached
    h = hashlib.sha256()
    with p.open("rb") as fp:
        before = os.fstat(fp.fileno())
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(block)
        after = p.stat()
    if stamp(before) != stamp(after):
        raise ValueError(f"Artifact changed during read: {p.name}")
    digest = h.hexdigest()
    if len(_FILE_SHA_CACHE) >= 256:
        _FILE_SHA_CACHE.clear()
    _FILE_SHA_CACHE[(str(p), stamp(after))] = digest
    return digest


def build_provenance_record(*, source_files=None, inferred_views=None, bind=None, meshes=None, uvs=None,
                            atlases=None, shaders=None, lighting=None, camera=None, outfit=None,
                            performer=None, frame=None, captured_at=None, extra=None):
    """Build a canonical, content-hashed provenance manifest pinning a review capture to its exact inputs."""
    ts = captured_at or datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
    inputs = {
        "source_files": dict(sorted((str(k), str(v)) for k, v in (source_files or {}).items())),
        "inferred_views": sorted(str(v) for v in (inferred_views or ())),
        "bind": dict(sorted((str(k), v) for k, v in (bind or {}).items())),
        "meshes": dict(sorted((str(k), str(v)) for k, v in (meshes or {}).items())),
        "uvs": dict(sorted((str(k), str(v)) for k, v in (uvs or {}).items())),
        "atlases": dict(sorted((str(k), str(v)) for k, v in (atlases or {}).items())),
        "shaders": dict(sorted((str(k), str(v)) for k, v in (shaders or {}).items())),
        "lighting": lighting if lighting is not None else {},
        "camera": camera if camera is not None else {},
        "outfit": outfit,
        "performer": performer,
        "frame": None if frame is None else float(frame),
    }
    record = {
        "format": PROVENANCE_FORMAT,
        "captured_at": ts,
        "inputs": inputs,
        "input_digest": canonical_digest(inputs),
    }
    if extra:
        record["extra"] = dict(extra)
    return record


def verify_provenance(expected, actual, *, ignore_fields=()):
    """Compare two review provenance records and pinpoint every stale or mismatched input category."""
    if not isinstance(expected, dict) or expected.get("format") != PROVENANCE_FORMAT:
        raise ValueError("Invalid expected provenance record")
    if not isinstance(actual, dict) or actual.get("format") != PROVENANCE_FORMAT:
        raise ValueError("Invalid actual provenance record")
    ignore = set(ignore_fields or ())
    exp_in = expected.get("inputs") or {}
    act_in = actual.get("inputs") or {}
    mismatches = []
    stale_fields = []
    for field in sorted((set(exp_in) | set(act_in)) - ignore):
        ev, av = exp_in.get(field), act_in.get(field)
        if ev == av:
            continue
        stale_fields.append(field)
        if isinstance(ev, dict) and isinstance(av, dict):
            for key in sorted(set(ev) | set(av)):
                if ev.get(key) != av.get(key):
                    mismatches.append({
                        "field": field,
                        "key": key,
                        "expected": ev.get(key),
                        "actual": av.get(key),
                    })
        else:
            mismatches.append({"field": field, "key": None, "expected": ev, "actual": av})
    return {
        "ok": len(mismatches) == 0,
        "stale_fields": stale_fields,
        "mismatches": mismatches,
        "expected_digest": expected.get("input_digest"),
        "actual_digest": actual.get("input_digest"),
    }


def embed_png_provenance(png_bytes, record):
    """Inject ``record`` as a UTF-8 PNG ``iTXt`` chunk (``angelo.provenance.v1``)."""
    payload = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return view_png.inject_png_text_chunk(png_bytes, PROVENANCE_PNG_KEY, payload)


def extract_png_provenance(png_bytes):
    """Extract and parse ``angelo.provenance.v1`` from PNG bytes, returning ``None`` if absent."""
    chunks = view_png.read_png_text_chunks(png_bytes)
    raw = chunks.get(PROVENANCE_PNG_KEY)
    if not raw:
        return None
    return json.loads(raw)


def sidecar_path_for(artifact_path):
    p = Path(artifact_path)
    return p.with_name(p.name + ".provenance.json")


def write_provenance_sidecar(artifact_path, record):
    """Write ``<artifact>.provenance.json`` beside an image, contact sheet, or video."""
    sp = sidecar_path_for(artifact_path)
    sp.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    return sp


def read_provenance_sidecar(artifact_path):
    sp = sidecar_path_for(artifact_path)
    if not sp.is_file():
        return None
    return json.loads(sp.read_text(encoding="utf-8"))


# -- Blender scene readers (lazy bpy / numpy) ---------------------------------------------------------------------

def _hash_image_pixels_zerocopy(image, meta_prefix):
    w, h = int(image.size[0]), int(image.size[1])
    if w <= 0 or h <= 0 or len(image.pixels) != w * h * 4:
        return None
    import numpy as np
    buf = np.empty(w * h * 4, dtype=np.float32)
    image.pixels.foreach_get(buf)
    dig = hashlib.sha256()
    dig.update(f"{meta_prefix}:{w}x{h}:".encode("utf-8"))
    dig.update(memoryview(buf).cast("B"))
    return dig.hexdigest()


def image_content_digest(image, *, cache=None):
    """Return a deterministic SHA-256 content digest for a Blender ``Image`` (dirty pixels, packed, disk/UDIM)."""
    import bpy
    if image is None:
        return None
    ckey = getattr(image, "session_uid", None) or id(image)
    if cache is not None and ckey in cache:
        return cache[ckey]
    cs = getattr(getattr(image, "colorspace_settings", None), "name", "")
    amode = getattr(image, "alpha_mode", "")
    src = getattr(image, "source", "")
    meta_prefix = f"cs={cs}|alpha={amode}|src={src}"
    result = None
    # 1. Unsaved/painted in-memory edits MUST win over stale packed or disk bytes!
    if bool(getattr(image, "is_dirty", False)):
        try:
            result = _hash_image_pixels_zerocopy(image, meta_prefix + "|dirty")
        except Exception:  # noqa: BLE001
            result = None
    # 2. Packed file bytes (with colorspace/alpha metadata mixed in).
    if result is None:
        packed = getattr(image, "packed_file", None)
        if packed is not None and getattr(packed, "data", None):
            dig = hashlib.sha256(meta_prefix.encode("utf-8") + b"|packed|")
            dig.update(memoryview(packed.data))
            result = dig.hexdigest()
    # 3. On-disk file or UDIM tile set (respecting linked library base path).
    raw_path = getattr(image, "filepath_raw", "") or getattr(image, "filepath", "")
    if result is None and raw_path:
        lib = getattr(image, "library", None)
        if src == "TILED" and "<UDIM>" in raw_path and getattr(image, "tiles", None):
            tile_hashes = []
            for tile in sorted(image.tiles, key=lambda t: int(t.number)):
                tp = Path(bpy.path.abspath(raw_path.replace("<UDIM>", str(tile.number)), library=lib))
                if tp.is_file():
                    tile_hashes.append((int(tile.number), sha256_file(tp)))
            if tile_hashes:
                result = canonical_digest({"meta": meta_prefix, "udim": tile_hashes})
        else:
            try:
                abs_p = Path(bpy.path.abspath(raw_path, library=lib))
                if abs_p.is_file():
                    result = hashlib.sha256(f"{meta_prefix}|file|{sha256_file(abs_p)}".encode("utf-8")).hexdigest()
            except OSError:
                pass
    # 4. Generated / in-memory image buffer fallback (zero-copy view).
    if result is None:
        try:
            result = _hash_image_pixels_zerocopy(image, meta_prefix + "|mem")
        except Exception:  # noqa: BLE001
            result = None
    if result is None:
        result = canonical_digest({"meta": meta_prefix, "name": image.name, "size": list(getattr(image, "size", (0, 0))), "path": raw_path})
    if cache is not None:
        cache[ckey] = result
    return result


def _node_tree_digest(nt, *, image_cache=None, atlases_out=None, seen_trees=None):
    if nt is None:
        return None
    seen = set() if seen_trees is None else seen_trees
    tid = getattr(nt, "session_uid", None) or id(nt)
    if tid in seen:
        return {"cycle": nt.name}
    seen.add(tid)
    nodes = []
    for n in sorted(nt.nodes, key=lambda x: x.name):
        img = getattr(n, "image", None)
        img_dig = image_content_digest(img, cache=image_cache) if img is not None else None
        if img is not None and atlases_out is not None and img.name not in atlases_out:
            atlases_out[img.name] = img_dig
        in_vals = []
        for s in n.inputs:
            dv = getattr(s, "default_value", None)
            if dv is not None:
                try:
                    in_vals.append([s.name, [round(float(v), 5) for v in dv]])
                except TypeError:
                    if isinstance(dv, (int, float, bool, str)):
                        in_vals.append([s.name, dv])
        sub_tree = getattr(n, "node_tree", None)
        nodes.append({
            "name": n.name, "type": n.bl_idname, "mute": bool(n.mute),
            "image_digest": img_dig,
            "group": _node_tree_digest(sub_tree, image_cache=image_cache, atlases_out=atlases_out, seen_trees=seen) if sub_tree is not None else None,
            "inputs": in_vals,
        })
    links = sorted(
        (l.from_node.name, l.from_socket.name, l.to_node.name, l.to_socket.name, bool(l.is_muted))
        for l in nt.links
    )
    return {"nodes": nodes, "links": links}


def _shader_digest(material, *, image_cache=None, atlases_out=None):
    if material is None:
        return None
    info = {
        "name": material.name,
        "use_nodes": bool(material.use_nodes),
        "diffuse_color": [round(float(c), 6) for c in getattr(material, "diffuse_color", (0, 0, 0, 1))],
        "metallic": round(float(getattr(material, "metallic", 0.0)), 6),
        "roughness": round(float(getattr(material, "roughness", 0.5)), 6),
    }
    nt = getattr(material, "node_tree", None)
    if material.use_nodes and nt is not None:
        info["tree"] = _node_tree_digest(nt, image_cache=image_cache, atlases_out=atlases_out)
    return canonical_digest(info)


def _lighting_digest(scene, *, image_cache=None):
    lights = []
    for o in sorted(scene.objects, key=lambda x: x.name):
        if o.type != "LIGHT" or o.hide_render:
            continue
        ld = o.data
        lights.append({
            "name": o.name, "type": ld.type,
            "energy": round(float(ld.energy), 5),
            "color": [round(float(c), 5) for c in ld.color],
            "matrix": [[round(float(v), 5) for v in row] for row in o.matrix_world],
        })
    world = getattr(scene, "world", None)
    cm = getattr(scene, "view_settings", None)
    w_tree = _node_tree_digest(getattr(world, "node_tree", None), image_cache=image_cache) if (world and world.use_nodes) else None
    payload = {
        "lights": lights,
        "world": {
            "name": world.name if world else None,
            "color": [round(float(c), 5) for c in world.color] if world else None,
            "use_nodes": bool(world.use_nodes) if world else False,
            "node_tree": w_tree,
        },
        "color_management": {
            "view_transform": getattr(cm, "view_transform", None),
            "look": getattr(cm, "look", None),
            "exposure": round(float(getattr(cm, "exposure", 0.0)), 5),
            "gamma": round(float(getattr(cm, "gamma", 1.0)), 5),
        } if cm else {},
    }
    return {"digest": canonical_digest(payload), "light_count": len(lights), "view_transform": payload["color_management"].get("view_transform")}


def _camera_summary(cam_obj):
    if cam_obj is None or getattr(cam_obj, "type", None) != "CAMERA":
        return {}
    cd = cam_obj.data
    info = {
        "name": cam_obj.name,
        "type": cd.type,
        "lens_mm": round(float(getattr(cd, "lens", 50.0)), 4),
        "ortho_scale": round(float(getattr(cd, "ortho_scale", 6.0)), 4),
        "sensor_width": round(float(getattr(cd, "sensor_width", 36.0)), 4),
        "clip_start": round(float(getattr(cd, "clip_start", 0.1)), 5),
        "clip_end": round(float(getattr(cd, "clip_end", 1000.0)), 4),
        "matrix_world": [[round(float(v), 5) for v in row] for row in cam_obj.matrix_world],
    }
    info["digest"] = canonical_digest(info)
    return info


def capture_scene_provenance(scene, objects=None, *, camera=None, source_files=None, inferred_views=None,
                             outfit=None, performer=None, extra=None):
    """Capture a complete content-hashed provenance record for the live Blender scene."""
    import bpy
    from . import rig_bind_audit

    src_hashes = {}
    blend_fp = getattr(bpy.data, "filepath", "")
    if blend_fp and Path(blend_fp).is_file():
        src_hashes[Path(blend_fp).name] = sha256_file(blend_fp)
    for label, fp in (source_files or {}).items():
        if Path(fp).is_file():
            src_hashes[str(label)] = sha256_file(fp)

    targets = list(objects) if objects is not None else [o for o in scene.objects if not o.hide_render]
    binds, meshes, uvs, atlases, shaders = {}, {}, {}, {}, {}
    image_cache, mesh_cache, seen_arm, skipped = {}, {}, set(), []
    for obj in sorted(targets, key=lambda x: x.name):
        if obj.type == "ARMATURE" and obj.name not in seen_arm:
            seen_arm.add(obj.name)
            try:
                b = rig_bind_audit.read_armature_bind(obj, scene=scene)
                binds[obj.name] = {"structure": b["structure"], "bind": b["bind"], "bones": b["bones"]}
            except ValueError as exc:
                skipped.append({"object": obj.name, "reason": str(exc)})
        elif obj.type == "MESH":
            try:
                inv = rig_bind_audit.read_mesh_geom_uv_digests(obj, scene=scene, mesh_cache=mesh_cache)
                meshes[obj.name] = inv["mesh_digest"]
                uvs[obj.name] = inv["uv_digest"]
            except ValueError as exc:
                skipped.append({"object": obj.name, "reason": str(exc)})
            arm = obj.find_armature()
            if arm is not None and arm.name not in seen_arm:
                seen_arm.add(arm.name)
                try:
                    b = rig_bind_audit.read_armature_bind(arm, scene=scene)
                    binds[arm.name] = {"structure": b["structure"], "bind": b["bind"], "bones": b["bones"]}
                except ValueError as exc:
                    skipped.append({"object": arm.name, "reason": str(exc)})
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None:
                    continue
                if mat.name not in shaders:
                    shaders[mat.name] = _shader_digest(mat, image_cache=image_cache, atlases_out=atlases)

    cam_obj = camera if camera is not None else getattr(scene, "camera", None)
    extra_d = dict(extra) if extra else {}
    if skipped:
        extra_d["skipped_objects"] = skipped
    return build_provenance_record(
        source_files=src_hashes,
        inferred_views=inferred_views,
        bind=binds,
        meshes=meshes,
        uvs=uvs,
        atlases=atlases,
        shaders=shaders,
        lighting=_lighting_digest(scene, image_cache=image_cache),
        camera=_camera_summary(cam_obj),
        outfit=outfit,
        performer=performer,
        frame=getattr(scene, "frame_current_final", getattr(scene, "frame_current", 0)),
        extra=extra_d or None,
    )
