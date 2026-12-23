# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread Blender scene extraction, `.glb` export, and image decode for Unreal 5.9 rendering.

All ``bpy`` and ``imbuf`` calls run strictly on Blender's main thread. Plain JSON-serializable dicts and
file paths are handed off to ``unreal_render_session`` so worker threads never touch Blender data.
Contract: doc/angelo/unreal_render.rst.
"""

import hashlib
import json
from pathlib import Path

from . import unreal_render_math as umath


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
        geo_items.append([obj.name, obj.type, verts, polys, mats])
    geo_items.sort(key=lambda item: item[0])
    frame_key = round(float(getattr(scene, "frame_current_final", getattr(scene, "frame_current", 1))), 4)
    geo_blob = json.dumps({"frame": frame_key, "geo": geo_items}, separators=(",", ":"), sort_keys=True)
    geo_hash = hashlib.sha256(geo_blob.encode("utf-8")).hexdigest()[:24]
    state = {"transforms": transforms, "lights": lights, "world": world}
    delta_blob = json.dumps(state, separators=(",", ":"), sort_keys=True)
    delta_hash = hashlib.sha256(delta_blob.encode("utf-8")).hexdigest()[:24]
    return state, geo_hash, delta_hash


def export_scene_glb(filepath):
    """Export render-visible scene geometry and PBR materials to a binary ``.glb`` on Blender's main thread."""
    import bpy
    target = Path(filepath)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp.glb")
    kwargs = {
        "filepath": str(tmp),
        "export_format": "GLB",
        "export_yup": True,
        "export_apply": True,
        "export_materials": "EXPORT",
        "export_lights": False,
        "export_cameras": False,
        "export_animations": False,
        "use_visible": True,
    }
    try:
        bpy.ops.export_scene.gltf(**kwargs)
    except TypeError:
        # Trim optional flags if a stripped glTF exporter build omits one.
        minimal = {"filepath": str(tmp), "export_format": "GLB", "export_yup": True, "use_visible": True}
        bpy.ops.export_scene.gltf(**minimal)
    if tmp.is_file():
        from . import shared_replace
        shared_replace.replace(tmp, target)
    return str(target)


def load_image_linear_rgba(image_path, target_width, target_height):
    """Decode ``image_path`` via native ``imbuf`` into linear float32 RGBA sized ``(target_width, target_height)``.

    Returns ``(width, height, flat_float_sequence)`` with zero ``bpy.data.images`` allocations.
    """
    import imbuf
    ibuf = imbuf.load(str(image_path))
    if ibuf is None:
        raise RuntimeError(f"Could not decode Unreal 5.9 output image: {image_path}")
    try:
        w, h = int(target_width), int(target_height)
        if tuple(ibuf.size) != (w, h):
            ibuf.resize((w, h), method="FAST")
        if getattr(ibuf, "buffer_type", "BYTE") != "FLOAT":
            ibuf.convert_buffer_type("FLOAT")
        with ibuf.with_buffer() as buf:
            try:
                import numpy as np
                arr = np.array(buf, dtype=np.float32, copy=True)
                if arr.ndim == 3 and arr.shape[2] == 3:
                    alpha = np.ones((h, w, 1), dtype=np.float32)
                    arr = np.concatenate((arr, alpha), axis=2)
                return w, h, arr.reshape(-1)
            except ImportError:
                raw = buf.tobytes()
                import array
                floats = array.array("f")
                floats.frombytes(raw)
                return w, h, floats
    finally:
        ibuf.free()
