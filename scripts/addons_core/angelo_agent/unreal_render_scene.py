# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread Blender scene extraction, `.glb` export, and image decode for Unreal 5.9 rendering.

All ``bpy`` and ``imbuf`` calls run strictly on Blender's main thread. Plain JSON-serializable dicts and
file paths are handed off to ``unreal_render_session`` so worker threads never touch Blender data.
Contract: doc/angelo/unreal_render.rst.
"""

import array
import hashlib
import json
import struct
import zlib
from pathlib import Path

from . import unreal_render_io as uio, unreal_render_math as umath

_MAX_FULL_HASH_VERTS = 250000
MAX_MATERIAL_OVERRIDE_MAP_BYTES = 256 * 1024
_INVERSE_TONEMAP_K = {
    "AgX": 0.88,
    "Filmic": 0.86,
    "Filmic Log": 0.86,
    "Khronos PBR Neutral": 0.72,
}


def resolve_material_override_map(raw):
    """Main-thread resolver for ``material_override_map`` (dict, inline JSON, or guarded JSON file <= 256 KiB)."""
    from . import shared_replace, untrusted_paths, v300_path_guard
    from .refusal_codes import RefusalError
    if not raw: return {}
    if isinstance(raw, dict): data = raw
    else:
        text = str(raw).strip()
        if not text: return {}
        if text.startswith("{"):
            if len(text.encode("utf-8")) > MAX_MATERIAL_OVERRIDE_MAP_BYTES: raise RefusalError("Material override map exceeds 256 KiB limit", code="LIMIT_EXCEEDED")
            data = json.loads(text)
        else:
            if text.startswith("//"):
                if text.startswith("///") or not untrusted_paths.local_form(text[2:]): raise RefusalError("Material override map path must be a local file path", code="READ_ONLY")
                try:
                    import bpy
                    if not getattr(getattr(bpy, "data", None), "is_saved", False): raise RefusalError("Save the .blend file before using a relative // material map path", code="VALIDATION")
                    expanded = str(bpy.path.abspath(text) or "")
                except RefusalError: raise
                except Exception as exc: raise RefusalError("Could not expand relative material map path", code="READ_ONLY") from exc
            else:
                if not untrusted_paths.local_form(text): raise RefusalError("Material override map path must be a local file path", code="READ_ONLY")
                expanded = text
                try:
                    import bpy
                    if hasattr(getattr(bpy, "path", None), "abspath"): expanded = str(bpy.path.abspath(text) or text)
                except Exception: pass
            if not expanded or not untrusted_paths.local_form(expanded): raise RefusalError("Material override map path must be a local file path", code="READ_ONLY")
            resolved = v300_path_guard.require_read_path(expanded, forbid_symlinks=True)
            if not resolved.is_file(): raise FileNotFoundError(f"Material override map file not found: {resolved.name}")
            if resolved.stat().st_size > MAX_MATERIAL_OVERRIDE_MAP_BYTES: raise RefusalError("Material override map exceeds 256 KiB limit", code="LIMIT_EXCEEDED")
            with shared_replace.open_file(resolved, nofollow=True) as handle: raw_bytes = handle.read(MAX_MATERIAL_OVERRIDE_MAP_BYTES + 1)
            if len(raw_bytes) > MAX_MATERIAL_OVERRIDE_MAP_BYTES: raise RefusalError("Material override map exceeds 256 KiB limit", code="LIMIT_EXCEEDED")
            data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict): raise ValueError("Material override map JSON must be an object")
    return {str(k).strip(): str(v).strip() for k, v in data.items() if str(k).strip() and str(v).strip()}


def _matrix_rows(matrix):
    return [[float(matrix[r][c]) for c in range(4)] for r in range(4)]


def extract_final_camera(depsgraph, width, height):
    """Extract Unreal camera pose + horizontal FOV from the evaluated scene's active camera."""
    scene = depsgraph.scene_eval if hasattr(depsgraph, "scene_eval") else depsgraph.scene
    cam_obj = getattr(scene, "camera", None)
    if cam_obj is None:
        return {"location": [-500.0, 0.0, 250.0], "rotation": [-18.0, 0.0, 0.0], "fov": 50.0}
    eval_cam = cam_obj.evaluated_get(depsgraph) if hasattr(cam_obj, "evaluated_get") else cam_obj
    pose = umath.blender_matrix_to_aim_pose(_matrix_rows(eval_cam.matrix_world))
    fov = 50.0
    if hasattr(eval_cam, "calc_matrix_camera"):
        try:
            proj = eval_cam.calc_matrix_camera(depsgraph, x=max(1, int(width)), y=max(1, int(height)))
            fov = umath.projection_fov_x_degrees(_matrix_rows(proj), default_fov=fov)
        except Exception:
            fov = 50.0
    cam_data = getattr(eval_cam, "data", None)
    if cam_data is not None and fov == 50.0:
        fov = umath.camera_fov_x_degrees(
            getattr(cam_data, "angle_x", 0.0),
            getattr(cam_data, "angle_y", 0.0),
            getattr(cam_data, "sensor_fit", "AUTO"),
            width,
            height,
            default_fov=50.0,
        )
    return {"location": pose["location"], "rotation": pose["rotation"], "fov": fov}


def extract_viewport_camera(region_data, width, height):
    """Extract Unreal camera pose + horizontal FOV from a 3D Viewport ``RegionView3D``."""
    cam_world = region_data.view_matrix.inverted()
    pose = umath.blender_matrix_to_aim_pose(_matrix_rows(cam_world))
    fov = umath.projection_fov_x_degrees(_matrix_rows(region_data.window_matrix), default_fov=50.0)
    return {"location": pose["location"], "rotation": pose["rotation"], "fov": fov}


def _iter_visible_objects(depsgraph):
    scene = depsgraph.scene_eval if hasattr(depsgraph, "scene_eval") else depsgraph.scene
    for obj in getattr(scene, "objects", ()):
        if getattr(obj, "hide_render", False):
            continue
        yield obj.evaluated_get(depsgraph) if hasattr(obj, "evaluated_get") else obj


def extract_lights(depsgraph):
    """Extract all render-visible lights into Unreal 5.9 descriptors."""
    lights = []
    for obj in _iter_visible_objects(depsgraph):
        if getattr(obj, "type", "") != "LIGHT" or getattr(obj, "data", None) is None:
            continue
        data = obj.data
        size_x = float(getattr(data, "size", 1.0))
        shape = getattr(data, "shape", "SQUARE")
        size_y = float(getattr(data, "size_y", size_x)) if shape in {"RECTANGLE", "ELLIPSE"} else size_x
        lights.append(
            umath.blender_light_to_ue(
                obj.name,
                getattr(data, "type", "POINT"),
                _matrix_rows(obj.matrix_world),
                getattr(data, "energy", 10.0),
                tuple(getattr(data, "color", (1.0, 1.0, 1.0))),
                radius=getattr(data, "shadow_soft_size", 0.1),
                angle_rad=getattr(data, "angle", 0.00918),
                spot_size_rad=getattr(data, "spot_size", 0.785398),
                spot_blend=getattr(data, "spot_blend", 0.15),
                size_x=size_x,
                size_y=size_y,
                use_shadow=getattr(data, "use_shadow", True),
            )
        )
    lights.sort(key=lambda item: item["name"])
    return lights


def extract_world(depsgraph):
    """Extract World background colour and strength for UE SkyLight synchronization."""
    scene = depsgraph.scene_eval if hasattr(depsgraph, "scene_eval") else depsgraph.scene
    world = getattr(scene, "world", None)
    color = [0.05, 0.05, 0.05]
    strength = 1.0
    if world is None:
        return {"color": color, "strength": strength}
    if getattr(world, "use_nodes", False) and getattr(world, "node_tree", None) is not None:
        for node in world.node_tree.nodes:
            if getattr(node, "type", "") == "BACKGROUND":
                inputs = getattr(node, "inputs", ())
                if len(inputs) > 0 and hasattr(inputs[0], "default_value"):
                    val = inputs[0].default_value
                    color = [float(val[0]), float(val[1]), float(val[2])]
                if len(inputs) > 1 and hasattr(inputs[1], "default_value"):
                    strength = float(inputs[1].default_value)
                break
    elif hasattr(world, "color"):
        c = world.color
        color = [float(c[0]), float(c[1]), float(c[2])]
    return {"color": color, "strength": max(0.0, strength)}


def extract_mesh_transforms(depsgraph):
    """Extract world transforms for render-visible mesh objects."""
    transforms = {}
    for obj in _iter_visible_objects(depsgraph):
        if getattr(obj, "type", "") == "MESH":
            transforms[obj.name] = umath.blender_matrix_to_actor_transform(_matrix_rows(obj.matrix_world))
    return transforms


def _material_fingerprint(mat):
    if mat is None:
        return None
    parts = [mat.name, bool(getattr(mat, "use_nodes", False))]
    if hasattr(mat, "diffuse_color"):
        parts.append([round(float(v), 4) for v in mat.diffuse_color[:4]])
    tree = getattr(mat, "node_tree", None)
    if tree is not None:
        nodes = getattr(tree, "nodes", ())
        parts.append(len(nodes))
        for node in nodes:
            if getattr(node, "type", "") == "TEX_IMAGE":
                img = getattr(node, "image", None)
                parts.append(getattr(img, "filepath", "") if img is not None else "")
            elif getattr(node, "type", "") in {"BSDF_PRINCIPLED", "BSDF_OPENPBR"}:
                for idx in (0, 1, 2):
                    if idx < len(node.inputs) and hasattr(node.inputs[idx], "default_value"):
                        val = node.inputs[idx].default_value
                        if hasattr(val, "__len__"):
                            parts.append([round(float(x), 4) for x in val[:3]])
                        else:
                            parts.append(round(float(val), 4))
    return parts


def _armature_pose_fingerprints(depsgraph):
    """Quantized (1e-4) pose-bone matrix digest for every armature in the scene."""
    scene = depsgraph.scene_eval if hasattr(depsgraph, "scene_eval") else depsgraph.scene
    arms = []
    for raw_obj in getattr(scene, "objects", ()):
        if getattr(raw_obj, "type", "") != "ARMATURE":
            continue
        obj = raw_obj.evaluated_get(depsgraph) if hasattr(raw_obj, "evaluated_get") else raw_obj
        pose = getattr(obj, "pose", None)
        bones = list(getattr(pose, "bones", ()) or ()) if pose is not None else []
        bone_rows = []
        for pb in sorted(bones, key=lambda b: str(getattr(b, "name", ""))):
            mat = getattr(pb, "matrix", None)
            if mat is None:
                mat = getattr(pb, "matrix_basis", None)
            if mat is None:
                continue
            try:
                vals = [round(float(mat[r][c]), 4) for r in range(3) for c in range(4)]
            except Exception:
                continue
            bone_rows.append([str(getattr(pb, "name", "")), vals])
        if bone_rows:
            blob = json.dumps(bone_rows, separators=(",", ":")).encode("utf-8")
            arms.append([str(getattr(obj, "name", "")), hashlib.sha256(blob).hexdigest()[:16]])
    arms.sort(key=lambda item: item[0])
    return arms


def _shape_key_fingerprint(obj):
    """Quantized (1e-4) shape-key values & mute flags from original or evaluated mesh data."""
    candidates = (getattr(obj, "data", None), getattr(getattr(obj, "original", None), "data", None))
    for data in candidates:
        sk = getattr(data, "shape_keys", None) if data is not None else None
        blocks = getattr(sk, "key_blocks", None) if sk is not None else None
        if blocks:
            return [
                [str(getattr(kb, "name", "")), round(float(getattr(kb, "value", 0.0)), 4), bool(getattr(kb, "mute", False))]
                for kb in blocks
            ]
    return []


def _evaluated_mesh_checksum(obj):
    """Fast float32 vertex-coordinate checksum on an evaluated mesh (quantized to 1e-4)."""
    if getattr(obj, "type", "") != "MESH":
        return ""
    temp_mesh = False
    mesh = None
    try:
        if hasattr(obj, "to_mesh"):
            try:
                mesh = obj.to_mesh()
                temp_mesh = mesh is not None
            except Exception:
                mesh = None
        if mesh is None:
            mesh = getattr(obj, "data", None)
        if mesh is None:
            return ""
        verts = getattr(mesh, "vertices", None)
        n_verts = len(verts) if verts is not None else 0
        if n_verts == 0:
            return ""
        if hasattr(verts, "foreach_get"):
            try:
                import numpy as np
                coords = np.empty(n_verts * 3, dtype=np.float32)
                verts.foreach_get("co", coords)
                pts = coords.reshape(n_verts, 3)
                if n_verts > _MAX_FULL_HASH_VERTS:
                    step = max(1, n_verts // _MAX_FULL_HASH_VERTS)
                    pts = pts[::step]
                safe = np.clip(np.nan_to_num(pts, nan=0.0, posinf=0.0, neginf=0.0), -1e5, 1e5)
                quant = np.rint(safe * 10000.0).astype(np.int32)
                return hashlib.sha256(quant.tobytes()).hexdigest()[:16]
            except Exception:
                pass
        step = max(1, n_verts // _MAX_FULL_HASH_VERTS) if n_verts > _MAX_FULL_HASH_VERTS else 1
        buf = array.array("i")
        for idx in range(0, n_verts, step):
            v = verts[idx]
            co = getattr(v, "co", v)
            for c in range(3):
                val = max(-1e5, min(1e5, float(co[c])))
                buf.append(int(round(val * 10000.0)))
        return hashlib.sha256(buf.tobytes()).hexdigest()[:16]
    finally:
        if temp_mesh and hasattr(obj, "to_mesh_clear"):
            try:
                obj.to_mesh_clear()
            except Exception:
                pass


def snapshot_scene(depsgraph):
    """Capture scene state dict and ``(geo_hash, delta_hash)`` on Blender's main thread."""
    scene = depsgraph.scene_eval if hasattr(depsgraph, "scene_eval") else depsgraph.scene
    lights = extract_lights(depsgraph)
    world = extract_world(depsgraph)
    transforms = extract_mesh_transforms(depsgraph)
    geo_items = []
    for obj in _iter_visible_objects(depsgraph):
        if getattr(obj, "type", "") not in {"MESH", "CURVE", "SURFACE", "FONT", "META"}:
            continue
        data = getattr(obj, "data", None)
        verts = len(getattr(data, "vertices", ())) if data is not None else 0
        polys = len(getattr(data, "polygons", ())) if data is not None else 0
        mats = [_material_fingerprint(slot.material) for slot in getattr(obj, "material_slots", ())]
        skeys = _shape_key_fingerprint(obj)
        vhash = _evaluated_mesh_checksum(obj)
        geo_items.append([obj.name, obj.type, verts, polys, mats, skeys, vhash])
    geo_items.sort(key=lambda item: item[0])
    arm_poses = _armature_pose_fingerprints(depsgraph)
    frame_key = round(float(getattr(scene, "frame_current_final", getattr(scene, "frame_current", 1))), 4)
    geo_blob = json.dumps({"frame": frame_key, "geo": geo_items, "poses": arm_poses}, separators=(",", ":"), sort_keys=True)
    geo_hash = hashlib.sha256(geo_blob.encode("utf-8")).hexdigest()[:24]
    state = {"transforms": transforms, "lights": lights, "world": world}
    delta_blob = json.dumps(state, separators=(",", ":"), sort_keys=True)
    delta_hash = hashlib.sha256(delta_blob.encode("utf-8")).hexdigest()[:24]
    return state, geo_hash, delta_hash


def _build_gltf_export_kwargs(filepath, supported_props=None):
    kwargs = {
        "filepath": str(filepath),
        "export_format": "GLB",
        "export_yup": True,
        "export_apply": True,
        "export_materials": "EXPORT",
        "export_lights": False,
        "export_cameras": False,
        "export_animations": False,
        "export_rest_position_armature": False,
        "export_def_bones": True,
        "export_morph": True,
        "export_skins": True,
        "use_visible": True,
    }
    if supported_props is not None:
        return {k: v for k, v in kwargs.items() if k in supported_props}
    return kwargs


def export_scene_glb(filepath):
    """Export render-visible posed & expression-deformed scene geometry to a binary ``.glb`` on the main thread."""
    import bpy
    target = Path(filepath)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp.glb")
    kwargs = _build_gltf_export_kwargs(tmp)
    from .engine_export_state import suppress_camera_flatten
    with suppress_camera_flatten():
        try:
            bpy.ops.export_scene.gltf(**kwargs)
        except TypeError:
            try:
                rna = bpy.ops.export_scene.gltf.get_rna_type()
                supported = set(rna.properties.keys()) if hasattr(rna, "properties") else None
            except Exception:
                supported = None
            if supported:
                bpy.ops.export_scene.gltf(**_build_gltf_export_kwargs(tmp, supported_props=supported))
            else:
                minimal = {"filepath": str(tmp), "export_format": "GLB", "export_yup": True, "use_visible": True}
                bpy.ops.export_scene.gltf(**minimal)
    if tmp.is_file():
        from . import shared_replace
        shared_replace.replace(tmp, target)
    return str(target)


def decode_png_srgb_rgba(png_path):
    """Worker-safe 8-bit PNG decoder returning bottom-up display-referred sRGB float32 RGBA in ``[0, 1]``."""
    from . import shared_replace
    data = shared_replace.read_bytes(png_path)
    if len(data) < 33 or data[:8] != uio._PNG_SIG:
        raise ValueError(f"Not a valid PNG file: {png_path}")
    pos, width, height, bit_depth, color_type, interlace = 8, 0, 0, 0, 0, 0
    idat = bytearray()
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        pos += 8
        chunk = data[pos:pos + length]
        pos += length + 4
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _c, _f, interlace = struct.unpack(">IIBBBBB", chunk[:13])
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
    if bit_depth != 8 or interlace != 0 or color_type not in (2, 6) or width <= 0 or height <= 0:
        raise ValueError(f"Unsupported PNG format (w={width}, h={height}, depth={bit_depth}, color={color_type})")
    bpp = 4 if color_type == 6 else 3
    rows = uio._unfilter_scanlines(zlib.decompress(bytes(idat)), width, height, bpp)
    rows.reverse()
    inv = 1.0 / 255.0
    try:
        import numpy as np
        joined = np.frombuffer(b"".join(rows), dtype=np.uint8).reshape((height, width, bpp))
        out = np.empty((height, width, 4), dtype=np.float32)
        out[:, :, :3] = joined[:, :, :3].astype(np.float32) * inv
        out[:, :, 3] = joined[:, :, 3].astype(np.float32) * inv if bpp == 4 else 1.0
        return width, height, out.reshape(-1)
    except ImportError:
        floats = array.array("f")
        for row in rows:
            if bpp == 4:
                for i in range(0, len(row), 4):
                    floats.extend((row[i] * inv, row[i + 1] * inv, row[i + 2] * inv, row[i + 3] * inv))
            else:
                for i in range(0, len(row), 3):
                    floats.extend((row[i] * inv, row[i + 1] * inv, row[i + 2] * inv, 1.0))
        return width, height, floats


def compensate_for_view_transform(linear_rgba, view_transform):
    """Apply smooth monotonic highlight inverse-tonemap compensation to avoid double AgX/Filmic crushing."""
    k = _INVERSE_TONEMAP_K.get(str(view_transform or ""))
    if not k:
        return linear_rgba
    try:
        import numpy as np
        arr = np.asarray(linear_rgba, dtype=np.float32).copy()
        pix = arr.reshape(-1, 4)
        rgb = np.maximum(pix[:, :3], 0.0)
        denom = np.maximum(1.0 - k * np.minimum(rgb, 0.995), 0.05)
        pix[:, :3] = rgb / denom
        return arr.reshape(-1)
    except ImportError:
        out = array.array("f", linear_rgba)
        for i in range(0, len(out), 4):
            for c in range(3):
                v = max(0.0, float(out[i + c]))
                out[i + c] = v / max(1.0 - k * min(v, 0.995), 0.05)
        return out


def _load_imbuf_rgba(image_path, target_width, target_height, buf_type):
    import imbuf
    ibuf = imbuf.load(str(image_path))
    if ibuf is None:
        raise RuntimeError(f"Could not decode Unreal 5.9 output image: {image_path}")
    try:
        w, h = int(target_width), int(target_height)
        if tuple(ibuf.size) != (w, h):
            ibuf.resize((w, h), method="FAST")
        if getattr(ibuf, "buffer_type", "BYTE") != buf_type:
            ibuf.convert_buffer_type(buf_type)
        with ibuf.with_buffer() as buf:
            try:
                import numpy as np
                arr = np.array(buf, dtype=np.uint8 if buf_type == "BYTE" else np.float32, copy=True)
                if buf_type == "BYTE":
                    arr = arr.astype(np.float32) * (1.0 / 255.0)
                if arr.ndim == 3 and arr.shape[2] == 3:
                    arr = np.concatenate((arr, np.ones((h, w, 1), dtype=np.float32)), axis=2)
                return w, h, arr.reshape(-1)
            except ImportError:
                raw = buf.tobytes()
                if buf_type == "BYTE":
                    return w, h, array.array("f", (b * (1.0 / 255.0) for b in raw))
                floats = array.array("f")
                floats.frombytes(raw)
                return w, h, floats
    finally:
        ibuf.free()


def load_image_srgb_rgba(image_path, target_width, target_height):
    """Decode ``image_path`` via ``imbuf`` as direct display-referred sRGB float32 RGBA in ``[0, 1]``."""
    return _load_imbuf_rgba(image_path, target_width, target_height, "BYTE")


def load_render_pass_rgba(image_path, target_width, target_height, *,
                          color_management_mode="UNREAL_DIRECT", view_transform="Standard", file_format="PNG"):
    """Load Unreal output PNG into Blender F12 RenderPass floats without double tone-mapping."""
    mode = str(color_management_mode or "UNREAL_DIRECT").upper()
    fmt = str(file_format or "PNG").upper()
    vt = str(view_transform or "Standard")
    if mode == "SCENE_DISPLAY" or fmt in {"OPEN_EXR", "OPEN_EXR_MULTILAYER"}:
        return load_image_linear_rgba(image_path, target_width, target_height)
    if vt == "Raw":
        return load_image_srgb_rgba(image_path, target_width, target_height)
    w, h, pixels = load_image_linear_rgba(image_path, target_width, target_height)
    if vt != "Standard":
        pixels = compensate_for_view_transform(pixels, vt)
    return w, h, pixels


def load_image_linear_rgba(image_path, target_width, target_height):
    """Decode ``image_path`` via native ``imbuf`` into linear float32 RGBA sized ``(target_width, target_height)``."""
    return _load_imbuf_rgba(image_path, target_width, target_height, "FLOAT")
