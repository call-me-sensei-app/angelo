# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``painterly_studio_ops`` (3D Painterly Brushstroke Studio).

Implements all 11 operations (``INSPECT``, ``ESTIMATE``, ``APPLY_LOOK``, ``PAINT_PASSES``,
``SET_FLOW``, ``PAINT_WATER``, ``RELIGHT``, ``SET_PAPER``, ``REBIND``, ``BAKE_EXPORT``, ``REMOVE``)
with deterministic fingerprinting, atomic Undo safety, Cycles transparent-bounce management,
rest-position deformation binding, and clean full-lifecycle restoration.
"""

from __future__ import annotations

import hashlib
import json
import time

from .._shared.compositor_stack import find_owned_effect, is_effect_terminal
from .._shared.fingerprint import stable_input_hash, stamp_angelo_gen_tag
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .compositor import apply_paper_effect, remove_paper_effect
from .export import export_realized_cards_glb, export_uv_albedo_texture
from .geo_nodes import build_painterly_skin_node_group, build_painterly_water_prep_node_group
from .math_layout import estimate_stroke_budget
from .rig import ensure_painterly_sun, setup_relight_rig, teardown_relight_rig
from .shaders import build_painterly_brush_material, build_painterly_water_material, ensure_painterly_env_group
from .solver import extract_surface_data, solve_painterly_shell, write_shell_mesh_datablock
from .spec import (
    DEFAULT_MAX_STROKES,
    DEFAULT_PASSES,
    PAINTERLY_ATLAS_IMAGE_NAME,
    PAINTERLY_BRUSH_MAT_PREFIX,
    PAINTERLY_PAPER_EFFECT_NAME,
    PAINTERLY_SHELL_PROP,
    PAINTERLY_SKIN_MOD_NAME,
    PAINTERLY_STATE_PROP,
    PAINTERLY_STUDIO_SCHEMA,
    PAINTERLY_STUDIO_TAG,
    PAINTERLY_TOD_PROP,
    PAINTERLY_WATER_MAT_PREFIX,
    PAINTERLY_WATER_MOD_NAME,
    PAINTERLY_WATER_PROP,
    canonical_export_path,
    clean_painterly_name,
    get_style_preset,
)

_ALLOWED_KEYS = frozenset(PAINTERLY_STUDIO_SCHEMA["properties"].keys())


def _load_json_prop(owner, key: str) -> dict:
    raw = owner.get(key) if owner is not None and hasattr(owner, "get") else None
    if isinstance(raw, str) and raw.strip():
        try:
            d = json.loads(raw)
            if isinstance(d, dict):
                return d
        except ValueError:
            pass
    return {}


def _save_json_prop(owner, key: str, data: dict) -> None:
    if owner is not None:
        owner[key] = json.dumps(data, sort_keys=True, separators=(",", ":"))


def _mesh_is_deforming(obj) -> bool:
    if obj is None or obj.type != "MESH":
        return False
    if getattr(obj.data, "shape_keys", None) is not None and len(obj.data.shape_keys.key_blocks) > 1:
        return True
    for m in getattr(obj, "modifiers", ()):
        if m.type in {"ARMATURE", "SUBSURF", "DISPLACE", "SIMPLE_DEFORM", "LATTICE", "WAVE", "CLOTH", "SOFT_BODY", "MESH_DEFORM", "SURFACE_DEFORM", "NODES"}:
            return True
    return False


def _shell_name_for(target_obj, scene=None) -> str:
    """Return a collision-safe shell name for ``target_obj`` (P1-23)."""
    base = f"{clean_painterly_name(target_obj.name)}.Painterly"
    if scene is not None:
        existing = scene.objects.get(base)
        if existing is not None:
            meta = _load_json_prop(existing, PAINTERLY_SHELL_PROP)
            if existing.parent != target_obj and meta.get("target_object") != target_obj.name:
                suffix = hashlib.sha256(target_obj.name.encode("utf-8")).hexdigest()[:6]
                return f"{clean_painterly_name(target_obj.name, fallback='Painterly')[:40]}_{suffix}.Painterly"
    return base


def _find_shell_for(scene, target_obj):
    """Find the shell owned by ``target_obj`` (strict ownership check, never hijacks colliding names, P1-23)."""
    if scene is None or target_obj is None:
        return None
    for obj in scene.objects:
        if obj.type != "MESH" or PAINTERLY_SHELL_PROP not in obj:
            continue
        if obj.parent == target_obj:
            return obj
        meta = _load_json_prop(obj, PAINTERLY_SHELL_PROP)
        if meta.get("target_object") == target_obj.name:
            return obj
    cand = scene.objects.get(f"{clean_painterly_name(target_obj.name)}.Painterly")
    if cand is not None and PAINTERLY_SHELL_PROP in cand:
        meta = _load_json_prop(cand, PAINTERLY_SHELL_PROP)
        if cand.parent == target_obj or meta.get("target_object") == target_obj.name:
            return cand
    return None


def _list_scene_shells(scene) -> list:
    if scene is None:
        return []
    return [o for o in scene.objects if o.type == "MESH" and PAINTERLY_SHELL_PROP in o]


def _list_scene_waters(scene) -> list:
    if scene is None:
        return []
    return [o for o in scene.objects if o.type == "MESH" and PAINTERLY_WATER_PROP in o]


def _unwrap_shell_to_target(scene, obj):
    """If ``obj`` is a painterly shell, resolve its bound target mesh (P2-5)."""
    if obj is None:
        return None
    if PAINTERLY_SHELL_PROP not in obj:
        return obj
    if obj.parent is not None and obj.parent.type == "MESH" and PAINTERLY_SHELL_PROP not in obj.parent:
        return obj.parent
    meta = _load_json_prop(obj, PAINTERLY_SHELL_PROP)
    tname = meta.get("target_object")
    if tname:
        t = scene.objects.get(str(tname))
        if t is not None and t.type == "MESH" and PAINTERLY_SHELL_PROP not in t:
            return t
    return None


def _resolve_targets(context, scene, params: dict) -> list:
    """Resolve target meshes cleanly: explicit names never silently fall back to selection (P1-25)."""
    import bpy

    names = []
    if params.get("target_objects"):
        names.extend(str(n) for n in params["target_objects"] if n)
    if params.get("target_object"):
        nm = str(params["target_object"])
        if nm not in names:
            names.insert(0, nm)

    if names:
        objs = []
        missing = []
        for nm in names:
            o = scene.objects.get(nm) or bpy.data.objects.get(nm)
            o = _unwrap_shell_to_target(scene, o)
            if o is not None and o.type == "MESH" and PAINTERLY_SHELL_PROP not in o:
                if o not in objs:
                    objs.append(o)
            else:
                missing.append(nm)
        if missing:
            raise ValueError(f"EMPTY_TARGET: target mesh(es) not found or invalid: {missing}")
        return objs

    # Only fall back to selection / active object when NO explicit target names were supplied
    objs = []
    for o in list(getattr(context, "selected_objects", ()) or ()):
        t = _unwrap_shell_to_target(scene, o)
        if t is not None and t.type == "MESH" and PAINTERLY_SHELL_PROP not in t and t not in objs:
            objs.append(t)
    act = _unwrap_shell_to_target(scene, getattr(context, "active_object", None))
    if act is not None and act.type == "MESH" and PAINTERLY_SHELL_PROP not in act and act not in objs:
        objs.insert(0, act)
    return objs


def _set_gn_input(mod, node_group, name: str, value) -> None:
    """Set Geometry Nodes modifier input via Blender 5.3 ``mod.properties.inputs.<id>.value`` first."""
    for item in node_group.interface.items_tree:
        if getattr(item, "item_type", "SOCKET") == "SOCKET" and item.in_out == "INPUT" and item.name == name:
            holder = getattr(getattr(mod, "properties", None), "inputs", None)
            if holder is not None and hasattr(holder, item.identifier):
                setattr(getattr(holder, item.identifier), "value", value)
                return
            try:
                mod[item.identifier] = value
            except Exception:
                pass
            return


def _target_content_digest(target_obj, flow_curves, water_objs, cam, view_adapt: float, depsgraph=None) -> str:
    """Fast deterministic geometry/pigment/UV/curve/water/camera digest for idempotency (P1-7)."""
    import numpy as np

    h = hashlib.sha256()
    mesh = target_obj.data
    n_v = len(mesh.vertices)
    n_p = len(mesh.polygons)
    h.update(f"v={n_v};p={n_p};m={len(target_obj.modifiers)};".encode("utf-8"))
    for m in target_obj.modifiers:
        h.update(f"mod:{m.type}:{m.name}:{int(m.show_viewport)}:{int(m.show_render)};".encode("utf-8"))
    # Matrix world (matters for world-up masks & water proximity)
    mw = target_obj.matrix_world
    h.update(np.round(np.array(mw, dtype=np.float64), 4).tobytes())
    # Vertex coordinates & polygon vertex indices (catches sculpting / topology edits!)
    if n_v > 0:
        co = np.empty(n_v * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", co)
        h.update(np.round(co, 4).tobytes())
    if n_p > 0 and len(mesh.loops) > 0:
        lv = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", lv)
        h.update(lv.tobytes())
        uv_l = mesh.uv_layers.active
        if uv_l is not None and len(uv_l.data) == len(mesh.loops):
            uv = np.empty(len(mesh.loops) * 2, dtype=np.float32)
            uv_l.data.foreach_get("uv", uv)
            h.update(np.round(uv, 4).tobytes())
    # Material colors & linked image names/dimensions
    for slot in target_obj.material_slots:
        mat = slot.material
        if mat is None:
            h.update(b"mat:none;")
            continue
        dc = getattr(mat, "diffuse_color", (0, 0, 0, 1))
        h.update(f"mat:{mat.name}:{round(dc[0],3)}:{round(dc[1],3)}:{round(dc[2],3)};".encode("utf-8"))
        nt = getattr(mat, "node_tree", None) if getattr(mat, "use_nodes", False) else None
        if nt is not None:
            bsdf = next((n for n in nt.nodes if n.type in {"BSDF_PRINCIPLED", "BSDF_DIFFUSE", "EMISSION"}), None)
            if bsdf is not None:
                cin = bsdf.inputs.get("Base Color") or bsdf.inputs.get("Color")
                if cin is not None:
                    dv = getattr(cin, "default_value", (0, 0, 0, 1))
                    h.update(f"bc:{round(dv[0],3)}:{round(dv[1],3)}:{round(dv[2],3)};".encode("utf-8"))
                    if cin.is_linked and cin.links[0].from_node.type == "TEX_IMAGE":
                        im = cin.links[0].from_node.image
                        if im is not None:
                            h.update(f"im:{im.name}:{im.size[0]}x{im.size[1]}:{getattr(im, 'filepath', '')};".encode("utf-8"))
    # Flow curve points & transforms
    for c in (flow_curves or ()):
        if c is None or c.type != "CURVE" or c.data is None:
            continue
        h.update(c.name.encode("utf-8"))
        h.update(np.round(np.array(c.matrix_world, dtype=np.float64), 4).tobytes())
        for sp in c.data.splines:
            pts = [tuple(bp.co) for bp in sp.bezier_points] if sp.type == "BEZIER" else [tuple(pt.co[:3]) for pt in sp.points]
            if pts:
                h.update(np.round(np.asarray(pts, dtype=np.float64), 4).tobytes())
    # Water world heights
    for w in (water_objs or ()):
        if w is not None:
            h.update(f"w:{w.name}:{round(float(w.matrix_world.translation.z), 4)};".encode("utf-8"))
    # Camera transform & FOV when view_adapt > 0
    if view_adapt > 1e-4 and cam is not None and cam.type == "CAMERA":
        h.update(np.round(np.array(cam.matrix_world, dtype=np.float64), 4).tobytes())
        h.update(f"fov:{round(float(getattr(cam.data, 'angle_y', 0.69115) or 0.69115), 4)};".encode("utf-8"))
    return h.hexdigest()[:20]


def _validate_target_preflight(targets, water_objs) -> None:
    """Validate every target & water object BEFORE any scene mutation (P1-22)."""
    for obj in list(targets or ()) + list(water_objs or ()):
        if obj is None or obj.type != "MESH" or obj.data is None:
            raise ValueError(f"EMPTY_TARGET: object {getattr(obj, 'name', None)!r} is not a valid mesh")
        if obj.library is not None or getattr(obj, "override_library", None) is not None:
            raise PermissionError(f"READ_ONLY: object {obj.name!r} is linked or library-overridden")
        if getattr(obj.data, "library", None) is not None:
            raise PermissionError(f"READ_ONLY: mesh data {obj.data.name!r} is linked from a read-only library")
        if len(obj.data.vertices) == 0 or len(obj.data.polygons) == 0:
            raise ValueError(f"EMPTY_TARGET: mesh {obj.name!r} has no faces")


def _configure_skin_modifier(
    shell_obj,
    target_obj,
    sun_obj,
    solved: dict,
    *,
    preset: dict,
    passes_active,
    facet: float | None = None,
    include_underpaint: bool = True,
    live_skin: bool = True,
):
    import bpy

    mod = shell_obj.modifiers.get(PAINTERLY_SKIN_MOD_NAME)
    ng = mod.node_group if (mod is not None and mod.type == "NODES" and mod.node_group is not None) else None
    if ng is None or ng.get("_angelo_painterly_skin_ver") != 2:
        ng = build_painterly_skin_node_group(f"{PAINTERLY_SKIN_MOD_NAME}_{clean_painterly_name(target_obj.name)}")
        ng["_angelo_painterly_skin_ver"] = 2
    if mod is None:
        mod = shell_obj.modifiers.new(PAINTERLY_SKIN_MOD_NAME, "NODES")
    mod.node_group = ng

    pset = {str(p).upper() for p in (passes_active or ())}
    h_max = float(solved["lift_budget"]["h_max"])
    diag = float(solved["diag"])
    ray_bias = max(2.2 * h_max, 0.008 * diag)
    rest_err_tol = max(1e-4, 0.025 * diag)

    _set_gn_input(mod, ng, "Target", target_obj)
    _set_gn_input(mod, ng, "Sun Light", sun_obj)
    _set_gn_input(mod, ng, "Live Skin", bool(live_skin))
    _set_gn_input(mod, ng, "Bind Points", int(solved["bind_points"]))
    _set_gn_input(mod, ng, "Bind Faces", int(solved["bind_faces"]))
    _set_gn_input(mod, ng, "Facet", float(preset["facet"] if facet is None else facet))
    _set_gn_input(mod, ng, "Lift Scale", 1.0)
    _set_gn_input(mod, ng, "Bands", float(preset["bands"]))
    _set_gn_input(mod, ng, "Band Softness", float(preset["band_softness"]))
    _set_gn_input(mod, ng, "Shadow Ray Bias", float(ray_bias))
    _set_gn_input(mod, ng, "Rest Err Tol", float(rest_err_tol))
    _set_gn_input(mod, ng, "Enable Ray Shadow", True)
    _set_gn_input(mod, ng, "Show Underpaint", bool(include_underpaint))
    _set_gn_input(mod, ng, "Show Base", "BASE" in pset)
    _set_gn_input(mod, ng, "Show Fill", "FILL" in pset)
    _set_gn_input(mod, ng, "Show Lichen", "LICHEN" in pset)
    _set_gn_input(mod, ng, "Show Moss", "MOSS" in pset)
    _set_gn_input(mod, ng, "Show Dabs", "DABS" in pset)
    _set_gn_input(mod, ng, "Show Flecks", "FLECKS" in pset)
    _set_gn_input(mod, ng, "Show Foliage", "FOLIAGE" in pset)
    return mod


def _paint_single_target(
    scene,
    state: dict,
    target_obj,
    sun_obj,
    *,
    depsgraph=None,
    style: str,
    passes,
    density: float,
    brush_scale: float,
    seed: int,
    flow_mode: str,
    grain_direction,
    flow_curves,
    lighting_mode: str,
    facet: float | None,
    overhang: float | None,
    view_adapt: float,
    assign_base_colors: bool,
    base_color_override,
    include_underpaint: bool,
    max_strokes: int,
    water_objs,
    tod: float,
    force_rebuild: bool = False,
) -> dict:
    import bpy

    if target_obj.library is not None or getattr(target_obj, "override_library", None) is not None:
        raise PermissionError(f"READ_ONLY: target {target_obj.name!r} is linked or library-overridden")

    # Optional Step 1: assign a neutral warm-clay material if requested on a bare clay mesh (P2-9)
    if assign_base_colors and len(target_obj.material_slots) == 0:
        clay_mat = bpy.data.materials.get("Angelo_Painterly_ClayBase") or bpy.data.materials.new("Angelo_Painterly_ClayBase")
        clay_mat.use_nodes = True
        bsdf = next((n for n in clay_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (0.44, 0.41, 0.37, 1.0)
        target_obj.data.materials.append(clay_mat)

    preset = get_style_preset(style)
    cam = getattr(scene, "camera", None)
    # P1-7: Content digest covers coords, indices, UVs, pigments, curves, water height & view_adapt camera
    content_sig = _target_content_digest(target_obj, flow_curves, water_objs, cam, view_adapt, depsgraph=depsgraph)
    in_hash = stable_input_hash({
        "target": target_obj.name,
        "content": content_sig,
        "sun": sun_obj.name if sun_obj is not None else "",
        "style": str(style).upper(),
        "passes": sorted(str(p).upper() for p in (passes or ())),
        "density": round(float(density), 4),
        "brush_scale": round(float(brush_scale), 4),
        "seed": int(seed),
        "flow_mode": str(flow_mode).upper(),
        "grain_direction": list(grain_direction) if grain_direction else None,
        "flow_curves": [c.name for c in (flow_curves or ()) if c is not None],
        "lighting_mode": str(lighting_mode).upper(),
        "facet": None if facet is None else round(float(facet), 4),
        "overhang": None if overhang is None else round(float(overhang), 4),
        "view_adapt": round(float(view_adapt), 4),
        "base_color_override": list(base_color_override) if base_color_override else None,
        "include_underpaint": bool(include_underpaint),
        "max_strokes": int(max_strokes),
    })

    existing_shell = _find_shell_for(scene, target_obj)
    if existing_shell is not None and not force_rebuild:
        ex_meta = _load_json_prop(existing_shell, PAINTERLY_SHELL_PROP)
        if ex_meta.get("input_hash") == in_hash:
            # P1-19: Always ensure Sun Light binding stays current even on NO_OP
            mod_ex = existing_shell.modifiers.get(PAINTERLY_SKIN_MOD_NAME)
            if mod_ex is not None and getattr(mod_ex, "node_group", None) is not None:
                _set_gn_input(mod_ex, mod_ex.node_group, "Sun Light", sun_obj)
            return {
                "target": target_obj.name,
                "shell_object": existing_shell.name,
                "no_op": True,
                "total_strokes": int(ex_meta.get("total_strokes", 0)),
                "shell_verts": int(ex_meta.get("shell_verts", 0)),
                "max_layer_depth": int(ex_meta.get("max_layer_depth", 1)),
                "layout_hash": str(ex_meta.get("layout_hash", "")),
                "per_pass_counts": dict(ex_meta.get("per_pass_counts", {})),
                "warnings": [],
            }

    cam_near = float(getattr(getattr(cam, "data", None), "clip_start", 0.1) or 0.1)
    cam_far = float(getattr(getattr(cam, "data", None), "clip_end", 100.0) or 100.0)
    z_far_est = min(cam_far, 12.0)

    solved = solve_painterly_shell(
        target_obj,
        depsgraph=depsgraph,
        style=style,
        passes=passes,
        density=density,
        brush_scale=brush_scale,
        seed=seed,
        flow_mode=flow_mode,
        grain_direction=grain_direction,
        flow_curves=flow_curves,
        overhang=overhang,
        view_adapt=view_adapt,
        camera_obj=cam,
        water_objs=water_objs,
        base_color_override=base_color_override,
        include_underpaint=include_underpaint,
        max_strokes=max_strokes,
        render_camera_near=cam_near,
        render_camera_far=z_far_est,
    )

    shell_name = _shell_name_for(target_obj, scene=scene)
    mesh_name = f"PainterlyStrokes_{clean_painterly_name(target_obj.name)}"
    new_mesh = write_shell_mesh_datablock(mesh_name, solved)

    created_shell = False
    if existing_shell is not None:
        old_mesh = existing_shell.data
        existing_shell.data = new_mesh
        shell_obj = existing_shell
        if old_mesh is not None and old_mesh.users == 0:
            bpy.data.meshes.remove(old_mesh)
    else:
        shell_obj = bpy.data.objects.new(shell_name, new_mesh)
        scene.collection.objects.link(shell_obj)
        created_shell = True

    # Parent shell to target with exact identity local transform
    shell_obj.parent = target_obj
    shell_obj.matrix_parent_inverse.identity()
    shell_obj.location = (0.0, 0.0, 0.0)
    shell_obj.rotation_euler = (0.0, 0.0, 0.0)
    shell_obj.scale = (1.0, 1.0, 1.0)

    # CRITICAL Ray Visibility (Opus 5.5 + 5.6): camera-only so cards NEVER self-shadow or muddy gaps!
    shell_obj.visible_camera = True
    shell_obj.visible_shadow = False
    shell_obj.visible_diffuse = False
    shell_obj.visible_glossy = False
    shell_obj.visible_transmission = False
    shell_obj.visible_volume_scatter = False
    if hasattr(shell_obj, "shadow_terminator_shading_offset"):
        shell_obj.shadow_terminator_shading_offset = 0.2

    # Save & configure target visibility + rest_position cleanly for restore on REMOVE (P1-22)
    t_records = state.setdefault("targets", {})
    t_rec = t_records.setdefault(target_obj.name, {})
    ex_meta_old = _load_json_prop(shell_obj, PAINTERLY_SHELL_PROP)
    if "saved_visible_camera" not in t_rec:
        t_rec["saved_visible_camera"] = bool(ex_meta_old.get("saved_visible_camera", target_obj.visible_camera))
    if "saved_visible_shadow" not in t_rec:
        t_rec["saved_visible_shadow"] = bool(ex_meta_old.get("saved_visible_shadow", target_obj.visible_shadow))

    actual_underpaint = bool(solved.get("underpaint_included", include_underpaint))
    if actual_underpaint:
        # Hide T from camera while keeping shadow casting intact -> gaps show cohesive underpaint!
        target_obj.visible_camera = False
        target_obj.visible_shadow = True
    else:
        target_obj.visible_camera = bool(t_rec.get("saved_visible_camera", True))

    is_def = _mesh_is_deforming(target_obj)
    if is_def and hasattr(target_obj, "add_rest_position_attribute"):
        if "saved_add_rest_pos" not in t_rec:
            t_rec["saved_add_rest_pos"] = bool(ex_meta_old.get("saved_add_rest_pos", target_obj.add_rest_position_attribute))
        target_obj.add_rest_position_attribute = True
    t_rec["shell_object"] = shell_obj.name

    # Build & assign brush material (per-scene env group + per-seed atlas, P2-6)
    mat_name = f"{PAINTERLY_BRUSH_MAT_PREFIX}_{str(style).upper()}_{str(lighting_mode).upper()}_{int(seed)}"
    brush_mat = build_painterly_brush_material(
        mat_name,
        style=style,
        lighting_mode=lighting_mode,
        seed=seed,
        tod=tod,
        double_sided=True,
        scene_name=scene.name,
    )
    shell_obj.data.materials.clear()
    shell_obj.data.materials.append(brush_mat)

    # Wire live skinning + painted light GN modifier
    _configure_skin_modifier(
        shell_obj,
        target_obj,
        sun_obj,
        solved,
        preset=preset,
        passes_active=passes,
        facet=facet,
        include_underpaint=actual_underpaint,
        live_skin=True,
    )

    # Raise Cycles transparent_max_bounces safely to prevent black specks at maximum layer depth
    max_ld = int(solved["max_layer_depth"])
    req_bounces = max(24, max_ld + 16)
    if hasattr(scene, "cycles") and hasattr(scene.cycles, "transparent_max_bounces"):
        if "saved_transparent_max_bounces" not in state:
            state["saved_transparent_max_bounces"] = int(scene.cycles.transparent_max_bounces)
        if int(scene.cycles.transparent_max_bounces) < req_bounces:
            scene.cycles.transparent_max_bounces = req_bounces

    meta = {
        "version": 2,
        "target_object": target_obj.name,
        "saved_visible_camera": bool(t_rec["saved_visible_camera"]),
        "saved_visible_shadow": bool(t_rec["saved_visible_shadow"]),
        "saved_add_rest_pos": t_rec.get("saved_add_rest_pos"),
        "style": str(style).upper(),
        "lighting_mode": str(lighting_mode).upper(),
        "passes": [str(p).upper() for p in (passes or ())],
        "seed": int(seed),
        "density": float(density),
        "brush_scale": float(brush_scale),
        "flow_mode": str(flow_mode).upper(),
        "grain_direction": list(grain_direction) if grain_direction else None,
        "flow_curves": [c.name for c in (flow_curves or ()) if c is not None],
        "facet": None if facet is None else float(facet),
        "overhang": None if overhang is None else float(overhang),
        "view_adapt": float(view_adapt),
        "base_color_override": list(base_color_override) if base_color_override else None,
        "max_strokes": int(max_strokes),
        "include_underpaint": actual_underpaint,
        "from_evaluated": bool(solved.get("from_evaluated", False)),
        "total_strokes": int(solved["total_strokes"]),
        "shell_verts": int(solved["shell_verts"]),
        "shell_faces": int(solved["shell_faces"]),
        "max_layer_depth": max_ld,
        "bind_points": int(solved["bind_points"]),
        "bind_faces": int(solved["bind_faces"]),
        "is_deforming": bool(is_def),
        "geom_coverage": round(float(solved["geom_coverage"]), 4),
        "lift_delta_mm": round(float(solved["lift_budget"]["delta"]) * 1000.0, 4),
        "lift_h_max_mm": round(float(solved["lift_budget"]["h_max"]) * 1000.0, 4),
        "per_pass_counts": solved["per_pass_counts"],
        "rejects": solved["rejects"],
        "layout_hash": solved["layout_hash"],
        "input_hash": in_hash,
    }
    _save_json_prop(shell_obj, PAINTERLY_SHELL_PROP, meta)
    stamp_angelo_gen_tag(shell_obj, studio=PAINTERLY_STUDIO_TAG, gen_id=f"shell:{target_obj.name}", input_hash=in_hash)
    stamp_angelo_gen_tag(brush_mat, studio=PAINTERLY_STUDIO_TAG, gen_id=f"mat:{mat_name}", input_hash=in_hash)

    return {
        "target": target_obj.name,
        "shell_object": shell_obj.name,
        "created": created_shell,
        "no_op": False,
        "material": brush_mat.name,
        "total_strokes": int(solved["total_strokes"]),
        "shell_verts": int(solved["shell_verts"]),
        "max_layer_depth": max_ld,
        "geom_coverage": round(float(solved["geom_coverage"]), 4),
        "lift_h_max_mm": round(float(solved["lift_budget"]["h_max"]) * 1000.0, 4),
        "per_pass_counts": solved["per_pass_counts"],
        "rejects": solved["rejects"],
        "layout_hash": solved["layout_hash"],
        "warnings": list(solved.get("warnings") or ()),
        "elapsed_ms": round(float(solved["elapsed_ms"]), 1),
    }


def _apply_water_object(scene, state: dict, water_obj, terrain_obj, *, water_cfg: dict | None, tod: float) -> dict:
    import bpy

    if water_obj.library is not None or getattr(water_obj, "override_library", None) is not None:
        raise PermissionError(f"READ_ONLY: water object {water_obj.name!r} is linked or library-overridden")

    cfg = dict(water_cfg or {})
    w_records = state.setdefault("waters", {})
    w_rec = w_records.setdefault(water_obj.name, {})
    # P2-8: Save & bind per-object material slots so shared meshes aren't clobbered across unrelated objects
    if "saved_slots" not in w_rec:
        w_rec["saved_slots"] = [
            {"link": str(s.link), "material": s.material.name if s.material is not None else None}
            for s in water_obj.material_slots
        ]
        w_rec["had_zero_slots"] = (len(water_obj.material_slots) == 0)

    # Attach GN water depth raycast modifier (camera-independent world-meter depth!)
    mod = water_obj.modifiers.get(PAINTERLY_WATER_MOD_NAME)
    ng = mod.node_group if (mod is not None and mod.type == "NODES" and mod.node_group is not None) else None
    if ng is None or ng.get("_angelo_painterly_water_ver") != 2:
        ng = build_painterly_water_prep_node_group(f"{PAINTERLY_WATER_MOD_NAME}_{clean_painterly_name(water_obj.name)}")
        ng["_angelo_painterly_water_ver"] = 2
    if mod is None:
        mod = water_obj.modifiers.new(PAINTERLY_WATER_MOD_NAME, "NODES")
    mod.node_group = ng

    sub_lvl = 0 if len(water_obj.data.polygons) >= 1024 else (2 if len(water_obj.data.polygons) >= 64 else 4)
    _set_gn_input(mod, ng, "Terrain", terrain_obj)
    _set_gn_input(mod, ng, "Subdivide Level", int(sub_lvl))
    _set_gn_input(mod, ng, "Max Depth", float(cfg.get("max_depth", 4.0)))
    _set_gn_input(mod, ng, "Blur Iterations", 3)

    w_mat = build_painterly_water_material(
        f"{PAINTERLY_WATER_MAT_PREFIX}_{clean_painterly_name(water_obj.name)}",
        water_cfg=cfg,
        tod=tod,
        scene_name=scene.name,
    )
    if len(water_obj.material_slots) == 0:
        water_obj.data.materials.append(None)
    for slot in water_obj.material_slots:
        slot.link = "OBJECT"
        slot.material = w_mat

    _save_json_prop(water_obj, PAINTERLY_WATER_PROP, {
        "version": 2,
        "terrain_object": terrain_obj.name if terrain_obj is not None else None,
        "material": w_mat.name,
        "saved_slots": w_rec["saved_slots"],
        "had_zero_slots": w_rec["had_zero_slots"],
    })
    return {
        "water_object": water_obj.name,
        "terrain_object": terrain_obj.name if terrain_obj is not None else None,
        "modifier": mod.name,
        "material": w_mat.name,
        "subdivide_level": sub_lvl,
    }


def _remove_target_shell(scene, state: dict, target_name: str, *, shell_override=None) -> list:
    import bpy

    removed = []
    t_records = state.get("targets") or {}
    rec = t_records.pop(target_name, None)
    s_obj = shell_override
    if s_obj is None:
        t_cand = scene.objects.get(target_name) or bpy.data.objects.get(target_name)
        if t_cand is not None:
            s_obj = _find_shell_for(scene, t_cand)
        if s_obj is None and rec and rec.get("shell_object"):
            s_obj = scene.objects.get(str(rec["shell_object"])) or bpy.data.objects.get(str(rec["shell_object"]))
    s_meta = _load_json_prop(s_obj, PAINTERLY_SHELL_PROP) if s_obj is not None else {}

    # P1-22: Resolve bound target via shell.parent FIRST so renamed targets still restore visibility!
    t_obj = None
    if s_obj is not None and s_obj.parent is not None and s_obj.parent.type == "MESH":
        t_obj = s_obj.parent
    if t_obj is None:
        t_obj = scene.objects.get(target_name) or bpy.data.objects.get(target_name)
    if t_obj is not None and t_obj.name in t_records:
        rec = rec or t_records.pop(t_obj.name, None)

    restore_src = rec if rec is not None else s_meta
    if s_obj is not None:
        s_name = s_obj.name
        smesh = s_obj.data
        smats = list(smesh.materials) if smesh is not None else []
        sngs = [m.node_group for m in s_obj.modifiers if m.type == "NODES" and m.node_group is not None]
        bpy.data.objects.remove(s_obj, do_unlink=True)
        if smesh is not None and smesh.users == 0:
            bpy.data.meshes.remove(smesh)
        for ng in sngs:
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)
        for m in smats:
            if m is not None and m.users == 0 and m.name.startswith(PAINTERLY_BRUSH_MAT_PREFIX):
                bpy.data.materials.remove(m)
        removed.append(s_name)

    if t_obj is not None and restore_src:
        if "saved_visible_camera" in restore_src and restore_src["saved_visible_camera"] is not None:
            t_obj.visible_camera = bool(restore_src["saved_visible_camera"])
        if "saved_visible_shadow" in restore_src and restore_src["saved_visible_shadow"] is not None:
            t_obj.visible_shadow = bool(restore_src["saved_visible_shadow"])
        if "saved_add_rest_pos" in restore_src and restore_src["saved_add_rest_pos"] is not None and hasattr(t_obj, "add_rest_position_attribute"):
            t_obj.add_rest_position_attribute = bool(restore_src["saved_add_rest_pos"])
    return removed


def _remove_water_setup(scene, state: dict, water_name: str) -> bool:
    import bpy

    w_records = state.get("waters") or {}
    rec = w_records.pop(water_name, None)
    w_obj = scene.objects.get(water_name) or bpy.data.objects.get(water_name)
    if w_obj is None:
        return False
    w_meta = _load_json_prop(w_obj, PAINTERLY_WATER_PROP)
    restore_src = rec if rec is not None else w_meta

    mod = w_obj.modifiers.get(PAINTERLY_WATER_MOD_NAME)
    if mod is not None:
        ng = mod.node_group
        w_obj.modifiers.remove(mod)
        if ng is not None and ng.users == 0:
            bpy.data.node_groups.remove(ng)

    old_mats = [s.material for s in w_obj.material_slots if s.material is not None]
    if restore_src and "saved_slots" in restore_src:
        saved_slots = restore_src["saved_slots"]
        if restore_src.get("had_zero_slots") and len(w_obj.data.materials) == 1 and w_obj.data.materials[0] is None:
            w_obj.data.materials.clear()
        else:
            for idx, slot in enumerate(w_obj.material_slots):
                if idx < len(saved_slots):
                    slot.link = str(saved_slots[idx].get("link") or "DATA")
                    mname = saved_slots[idx].get("material")
                    if slot.link == "OBJECT":
                        slot.material = bpy.data.materials.get(mname) if mname else None
                    else:
                        slot.material = bpy.data.materials.get(mname) if mname else None
    elif restore_src and "saved_materials" in restore_src:
        w_obj.data.materials.clear()
        for mname in restore_src["saved_materials"]:
            w_obj.data.materials.append(bpy.data.materials.get(mname) if mname else None)

    for m in old_mats:
        if m is not None and m.users == 0 and m.name.startswith(PAINTERLY_WATER_MAT_PREFIX):
            bpy.data.materials.remove(m)
    if PAINTERLY_WATER_PROP in w_obj:
        del w_obj[PAINTERLY_WATER_PROP]
    return True


def apply_painterly_studio_ops(context, operation: dict) -> dict:
    """Live Blender 5.3 entry point for ``painterly_studio_ops``."""
    import bpy

    t_start = time.perf_counter()
    params = dict(operation.get("parameters") or {})
    bad = validate_allowed_keys(params, _ALLOWED_KEYS, kind="painterly_studio_ops")
    if bad is not None:
        return bad

    op = str(params.get("operation") or "INSPECT").upper()
    dry_run = bool(params.get("dry_run", False))
    scene = getattr(context, "scene", None) or bpy.context.scene
    if scene is None:
        return make_error_receipt("painterly_studio_ops", "INVALID_CONTEXT", "No active scene available")
    depsgraph = None
    if hasattr(context, "evaluated_depsgraph_get"):
        try:
            depsgraph = context.evaluated_depsgraph_get()
        except Exception:
            depsgraph = None
    if depsgraph is None:
        try:
            depsgraph = bpy.context.evaluated_depsgraph_get()
        except Exception:
            depsgraph = None

    state = _load_json_prop(scene, PAINTERLY_STATE_PROP)
    warnings = []

    try:
        # --------------------------------------------------------------
        # 1. INSPECT (read-only)
        # --------------------------------------------------------------
        if op == "INSPECT":
            shells = _list_scene_shells(scene)
            waters = _list_scene_waters(scene)
            paper_eff = find_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME)
            shell_info = []
            for s in shells:
                m = _load_json_prop(s, PAINTERLY_SHELL_PROP)
                shell_info.append({
                    "shell": s.name,
                    "target": m.get("target_object"),
                    "style": m.get("style"),
                    "lighting_mode": m.get("lighting_mode"),
                    "total_strokes": m.get("total_strokes", 0),
                    "shell_verts": m.get("shell_verts", 0),
                    "max_layer_depth": m.get("max_layer_depth", 1),
                    "layout_hash": m.get("layout_hash", ""),
                })
            return make_measured_receipt(
                "painterly_studio_ops", "INSPECT",
                measured={
                    "shells": shell_info,
                    "waters": [w.name for w in waters],
                    "style": state.get("style", "GOUACHE"),
                    "lighting_mode": state.get("lighting_mode", "PAINTED"),
                    "time_of_day": float(scene.get(PAINTERLY_TOD_PROP, 0.0)),
                    "sun_object": state.get("sun_object"),
                    "paper_enabled": paper_eff is not None,
                    "paper_terminal": is_effect_terminal(scene, paper_eff) if paper_eff is not None else True,
                    "render_engine": str(scene.render.engine),
                    "view_transform": str(scene.view_settings.view_transform),
                },
                scene_changed=False,
                undo_steps=0,
                elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
            )

        # --------------------------------------------------------------
        # 2. ESTIMATE (read-only)
        # --------------------------------------------------------------
        if op == "ESTIMATE":
            targets = _resolve_targets(context, scene, params)
            if not targets:
                return make_error_receipt("painterly_studio_ops", "EMPTY_TARGET", "Select or specify a target mesh to estimate")
            style = str(params.get("style") or state.get("style") or "GOUACHE").upper()
            passes = params.get("passes") or list(DEFAULT_PASSES)
            density = float(params.get("density", 1.0))
            bscale = float(params.get("brush_scale", 1.0))
            max_s = int(params.get("max_strokes", DEFAULT_MAX_STROKES))
            estimates = []
            include_under = bool(params.get("include_underpaint", True))
            for t in targets:
                surf = extract_surface_data(t, depsgraph=depsgraph)
                est = estimate_stroke_budget(
                    surf["total_area"], surf["diag"], style, passes, density, bscale, max_s,
                    underpaint_verts=(surf["n_verts"] if include_under else 0),
                )
                estimates.append({
                    "target": t.name,
                    "surface_area": round(surf["total_area"], 4),
                    "diag": round(surf["diag"], 4),
                    "dropped_degenerate_tris": surf["dropped_tris"],
                    "from_evaluated": bool(surf.get("from_evaluated", False)),
                    **est,
                })
            return make_measured_receipt(
                "painterly_studio_ops", "ESTIMATE",
                measured={"style": style, "targets": estimates},
                scene_changed=False,
                undo_steps=0,
                elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
            )

        # --------------------------------------------------------------
        # 3. APPLY_LOOK / PAINT_PASSES / SET_FLOW / REBIND
        # --------------------------------------------------------------
        if op in {"APPLY_LOOK", "PAINT_PASSES", "SET_FLOW", "REBIND"}:
            targets = _resolve_targets(context, scene, params)
            if not targets:
                return make_error_receipt("painterly_studio_ops", "EMPTY_TARGET", "Select or specify at least one mesh object")

            water_explicit = "water_objects" in params and params.get("water_objects") is not None
            water_names = [str(w) for w in (params.get("water_objects") or ()) if w]
            water_objs = []
            for wn in water_names:
                wo = scene.objects.get(wn)
                if wo is None or wo.type != "MESH":
                    return make_error_receipt("painterly_studio_ops", "EMPTY_TARGET", f"Water mesh {wn!r} not found")
                water_objs.append(wo)
            water_objs_for_moss = water_objs if water_explicit else _list_scene_waters(scene)

            # P1-22: Validate ALL targets & waters BEFORE mutating anything!
            _validate_target_preflight(targets, water_objs)

            # P1-27: dry_run returns a non-mutating preflight plan receipt
            if dry_run:
                return make_measured_receipt(
                    "painterly_studio_ops", op,
                    measured={
                        "status": "DRY_RUN",
                        "dry_run": True,
                        "targets": [t.name for t in targets],
                        "waters": [w.name for w in water_objs],
                        "style": str(params.get("style") or state.get("style") or "GOUACHE").upper(),
                    },
                    scene_changed=False,
                    undo_steps=0,
                    elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
                )

            style = str(params.get("style") or state.get("style") or "GOUACHE").upper()
            lighting_mode = str(params.get("lighting_mode") or state.get("lighting_mode") or "PAINTED").upper()
            tod = float(scene.get(PAINTERLY_TOD_PROP, 0.0) if params.get("time_of_day") is None else params["time_of_day"])
            if params.get("world_mode") is not None:
                world_mode = str(params["world_mode"]).upper()
            elif op == "APPLY_LOOK":
                world_mode = "PAINTERLY" if lighting_mode == "SCENE_LIT" else "KEEP"
            else:
                world_mode = str(state.get("world_mode") or ("PAINTERLY" if lighting_mode == "SCENE_LIT" else "KEEP")).upper()

            flow_curves_explicit = "flow_curves" in params and params.get("flow_curves") is not None
            flow_curves_global = [scene.objects.get(str(c)) for c in (params.get("flow_curves") or ()) if scene.objects.get(str(c)) is not None]

            sun_obj = ensure_painterly_sun(scene, state, sun_object_name=params.get("sun_object"))

            shell_results = []
            changed = []
            all_noop = True
            inherit_shell_meta = op in {"SET_FLOW", "REBIND"}
            for t_obj in targets:
                # P1-26: For SET_FLOW & REBIND, inherit omitted paint parameters from existing shell metadata!
                ex_s = _find_shell_for(scene, t_obj)
                ex_m = _load_json_prop(ex_s, PAINTERLY_SHELL_PROP) if (inherit_shell_meta and ex_s is not None) else {}

                t_style = str(params["style"]).upper() if params.get("style") is not None else str(ex_m.get("style") or style).upper()
                t_lmode = str(params["lighting_mode"]).upper() if params.get("lighting_mode") is not None else str(ex_m.get("lighting_mode") or lighting_mode).upper()
                t_passes = list(params["passes"]) if params.get("passes") is not None else list(ex_m.get("passes") or DEFAULT_PASSES)
                t_density = float(params["density"]) if params.get("density") is not None else float(ex_m.get("density", 1.0))
                t_bscale = float(params["brush_scale"]) if params.get("brush_scale") is not None else float(ex_m.get("brush_scale", 1.0))
                t_seed = int(params["seed"]) if params.get("seed") is not None else int(ex_m.get("seed", 42))
                t_fmode = str(params["flow_mode"]).upper() if params.get("flow_mode") is not None else str(ex_m.get("flow_mode") or "AUTO").upper()
                t_gdir = params["grain_direction"] if params.get("grain_direction") is not None else ex_m.get("grain_direction")
                t_facet = params["facet"] if params.get("facet") is not None else ex_m.get("facet")
                t_over = params["overhang"] if params.get("overhang") is not None else ex_m.get("overhang")
                t_vadapt = float(params["view_adapt"]) if params.get("view_adapt") is not None else float(ex_m.get("view_adapt", 0.0))
                t_bov = params["base_color_override"] if params.get("base_color_override") is not None else ex_m.get("base_color_override")
                t_under = bool(params["include_underpaint"]) if params.get("include_underpaint") is not None else bool(ex_m.get("include_underpaint", True))
                t_maxs = int(params["max_strokes"]) if params.get("max_strokes") is not None else int(ex_m.get("max_strokes", DEFAULT_MAX_STROKES))
                if flow_curves_explicit:
                    t_fcurves = flow_curves_global
                elif ex_m.get("flow_curves"):
                    t_fcurves = [scene.objects.get(str(c)) for c in ex_m["flow_curves"] if scene.objects.get(str(c)) is not None]
                else:
                    t_fcurves = flow_curves_global

                res = _paint_single_target(
                    scene, state, t_obj, sun_obj,
                    depsgraph=depsgraph,
                    style=t_style,
                    passes=t_passes,
                    density=t_density,
                    brush_scale=t_bscale,
                    seed=t_seed,
                    flow_mode=t_fmode,
                    grain_direction=t_gdir,
                    flow_curves=t_fcurves,
                    lighting_mode=t_lmode,
                    facet=t_facet,
                    overhang=t_over,
                    view_adapt=t_vadapt,
                    assign_base_colors=bool(params.get("assign_base_colors", False)),
                    base_color_override=t_bov,
                    include_underpaint=t_under,
                    max_strokes=t_maxs,
                    water_objs=water_objs_for_moss,
                    tod=tod,
                    force_rebuild=(op in {"SET_FLOW", "REBIND"}),
                )
                shell_results.append(res)
                warnings.extend(res.get("warnings") or ())
                if not res.get("no_op"):
                    all_noop = False
                    changed.append(res["shell_object"])

            # Optional companion water objects inside APPLY_LOOK
            water_results = []
            if op == "APPLY_LOOK" and water_objs:
                terrain_obj = scene.objects.get(str(params["terrain_object"])) if params.get("terrain_object") else targets[0]
                for wo in water_objs:
                    wr = _apply_water_object(scene, state, wo, terrain_obj, water_cfg=params.get("water"), tod=tod)
                    water_results.append(wr)
                    changed.append(wo.name)
                    all_noop = False

            # Paper compositor & Time-of-Day relight rig on APPLY_LOOK
            paper_res = None
            rig_res = None
            if op == "APPLY_LOOK":
                paper_cfg = params.get("paper")
                if paper_cfg is None or paper_cfg.get("enabled", True):
                    paper_res = apply_paper_effect(scene, state, style=style, paper_cfg=paper_cfg, tod=tod)
                    warnings.extend(paper_res.get("warnings") or ())
                    all_noop = False
                elif paper_cfg.get("enabled") is False:
                    remove_paper_effect(scene, state)
                    paper_res = {"enabled": False}
                rig_res = setup_relight_rig(
                    scene, state,
                    tod=tod,
                    sun_object_name=params.get("sun_object"),
                    world_mode=world_mode,
                    animate=params.get("animate"),
                )
                warnings.extend(rig_res.get("warnings") or ())
                state["world_mode"] = world_mode

            # EEVEE raytracing mixed-scene advisory
            if str(scene.render.engine) == "BLENDER_EEVEE" and getattr(getattr(scene, "eevee", None), "use_raytracing", False):
                non_p = [o for o in scene.objects if o.type == "MESH" and PAINTERLY_SHELL_PROP not in o and o not in targets and o not in water_objs]
                if non_p:
                    warnings.append("PS_EEVEE_RAYTRACE_MIXED: EEVEE raytracing is active alongside non-painterly meshes")

            state["style"] = style
            state["lighting_mode"] = lighting_mode
            _save_json_prop(scene, PAINTERLY_STATE_PROP, state)

            # Bind optional alias to first created/updated shell
            if params.get("alias") and shell_results and hasattr(context, "aliases") and isinstance(context.aliases, dict):
                context.aliases[str(params["alias"])] = shell_results[0]["shell_object"]

            return make_measured_receipt(
                "painterly_studio_ops", op,
                measured={
                    "status": "NO_OP" if all_noop else "APPLIED",
                    "style": style,
                    "lighting_mode": lighting_mode,
                    "shells": shell_results,
                    "waters": water_results,
                    "paper": paper_res,
                    "relight": rig_res,
                    "total_strokes": sum(int(r.get("total_strokes", 0)) for r in shell_results),
                    "total_shell_verts": sum(int(r.get("shell_verts", 0)) for r in shell_results),
                },
                changed=changed,
                warnings=warnings,
                scene_changed=not all_noop,
                undo_steps=0 if all_noop else 1,
                elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
            )

        # --------------------------------------------------------------
        # 4. PAINT_WATER
        # --------------------------------------------------------------
        if op == "PAINT_WATER":
            w_names = [str(w) for w in (params.get("water_objects") or ()) if w]
            if not w_names and params.get("target_object"):
                w_names = [str(params["target_object"])]
            if not w_names:
                return make_error_receipt("painterly_studio_ops", "EMPTY_TARGET", "Specify water_objects or target_object for PAINT_WATER")
            w_objs = []
            for wn in w_names:
                o = scene.objects.get(wn)
                if o is None or o.type != "MESH":
                    return make_error_receipt("painterly_studio_ops", "EMPTY_TARGET", f"Water mesh {wn!r} not found")
                w_objs.append(o)
            _validate_target_preflight((), w_objs)
            if dry_run:
                return make_measured_receipt(
                    "painterly_studio_ops", "PAINT_WATER",
                    measured={"status": "DRY_RUN", "dry_run": True, "waters": [w.name for w in w_objs]},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
                )
            terrain_obj = scene.objects.get(str(params["terrain_object"])) if params.get("terrain_object") else None
            if terrain_obj is None:
                terrain_obj = next((o for o in scene.objects if o.type == "MESH" and o not in w_objs and PAINTERLY_SHELL_PROP not in o), None)
            tod = float(scene.get(PAINTERLY_TOD_PROP, 0.0) if params.get("time_of_day") is None else params["time_of_day"])
            ensure_painterly_env_group(tod=tod, scene_name=scene.name)
            w_res = [_apply_water_object(scene, state, wo, terrain_obj, water_cfg=params.get("water"), tod=tod) for wo in w_objs]
            _save_json_prop(scene, PAINTERLY_STATE_PROP, state)
            return make_measured_receipt(
                "painterly_studio_ops", "PAINT_WATER",
                measured={"waters": w_res},
                changed=[r["water_object"] for r in w_res],
                elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
            )

        # --------------------------------------------------------------
        # 5. RELIGHT
        # --------------------------------------------------------------
        if op == "RELIGHT":
            tod = float(scene.get(PAINTERLY_TOD_PROP, 0.0) if params.get("time_of_day") is None else params["time_of_day"])
            # P1-21: Default world_mode from persisted scene state instead of forcing KEEP
            wmode = str(params["world_mode"]).upper() if params.get("world_mode") is not None else str(state.get("world_mode") or "KEEP").upper()
            if dry_run:
                return make_measured_receipt(
                    "painterly_studio_ops", "RELIGHT",
                    measured={"status": "DRY_RUN", "dry_run": True, "time_of_day": tod, "world_mode": wmode},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
                )
            res = setup_relight_rig(
                scene, state,
                tod=tod,
                sun_object_name=params.get("sun_object"),
                world_mode=wmode,
                animate=params.get("animate"),
            )
            state["world_mode"] = wmode
            _save_json_prop(scene, PAINTERLY_STATE_PROP, state)
            return make_measured_receipt(
                "painterly_studio_ops", "RELIGHT",
                measured=res,
                changed=[res["sun_object"], scene.name],
                warnings=res.get("warnings") or (),
                elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
            )

        # --------------------------------------------------------------
        # 6. SET_PAPER
        # --------------------------------------------------------------
        if op == "SET_PAPER":
            style = str(params.get("style") or state.get("style") or "GOUACHE").upper()
            tod = float(scene.get(PAINTERLY_TOD_PROP, 0.0) if params.get("time_of_day") is None else params["time_of_day"])
            if dry_run:
                return make_measured_receipt(
                    "painterly_studio_ops", "SET_PAPER",
                    measured={"status": "DRY_RUN", "dry_run": True, "style": style, "time_of_day": tod},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
                )
            p_res = apply_paper_effect(scene, state, style=style, paper_cfg=params.get("paper"), tod=tod)
            if p_res.get("enabled") and PAINTERLY_TOD_PROP in scene:
                # P1-17/P1-21: Do NOT pass sun_object_name (keeps sun_owned intact!) and preserve world_mode!
                wmode = str(state.get("world_mode") or "KEEP").upper()
                setup_relight_rig(scene, state, tod=tod, sun_object_name=None, world_mode=wmode)
            _save_json_prop(scene, PAINTERLY_STATE_PROP, state)
            return make_measured_receipt(
                "painterly_studio_ops", "SET_PAPER",
                measured=p_res,
                changed=[scene.name],
                warnings=p_res.get("warnings") or (),
                elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
            )

        # --------------------------------------------------------------
        # 7. BAKE_EXPORT
        # --------------------------------------------------------------
        if op == "BAKE_EXPORT":
            exp = params.get("export")
            if not isinstance(exp, dict) or not exp.get("path"):
                return make_error_receipt("painterly_studio_ops", "VALIDATION", "BAKE_EXPORT requires export={mode, path}")
            emode = str(exp.get("mode") or "REALIZED_CARDS").upper()
            norm_path = canonical_export_path(str(exp["path"]), emode)

            has_explicit_target = bool(params.get("target_object") or params.get("target_objects"))
            targets = _resolve_targets(context, scene, params)
            shell_obj = None
            target_obj = None
            if targets:
                target_obj = targets[0]
                shell_obj = _find_shell_for(scene, target_obj)
            # P1-25: Never silently export an unrelated shell when an explicit target was named!
            if shell_obj is None and not has_explicit_target:
                shells = _list_scene_shells(scene)
                if shells:
                    shell_obj = shells[0]
                    meta = _load_json_prop(shell_obj, PAINTERLY_SHELL_PROP)
                    target_obj = shell_obj.parent if (shell_obj.parent and shell_obj.parent.type == "MESH") else scene.objects.get(str(meta.get("target_object") or ""))
            if shell_obj is None:
                return make_error_receipt("painterly_studio_ops", "EMPTY_TARGET", "No painterly shell found for the requested target")

            if dry_run:
                return make_measured_receipt(
                    "painterly_studio_ops", "BAKE_EXPORT",
                    measured={"status": "DRY_RUN", "dry_run": True, "mode": emode, "path": norm_path, "shell": shell_obj.name},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
                )

            overwrite = bool(exp.get("overwrite", False))
            if emode == "UV_TEXTURE":
                if target_obj is None:
                    return make_error_receipt("painterly_studio_ops", "EMPTY_TARGET", "UV_TEXTURE export requires the bound target mesh")
                ex_res = export_uv_albedo_texture(
                    context, target_obj, shell_obj, norm_path,
                    texture_size=int(exp.get("texture_size", 1024)),
                    overwrite=overwrite,
                )
            else:
                meta = _load_json_prop(shell_obj, PAINTERLY_SHELL_PROP)
                ex_res = export_realized_cards_glb(
                    context, shell_obj, norm_path,
                    seed=int(meta.get("seed", 42)),
                    overwrite=overwrite,
                )
            return make_measured_receipt(
                "painterly_studio_ops", "BAKE_EXPORT",
                measured=ex_res,
                artifacts=[ex_res["path"]],
                scene_changed=False,
                undo_steps=0,
                elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
            )

        # --------------------------------------------------------------
        # 8. REMOVE (P1-24 scoped target_object/target_objects/water_objects + P2-2 full cleanup)
        # --------------------------------------------------------------
        if op == "REMOVE":
            scoped_targets = []
            if params.get("target_object"):
                scoped_targets.append(str(params["target_object"]))
            for tn in (params.get("target_objects") or ()):
                if tn and str(tn) not in scoped_targets:
                    scoped_targets.append(str(tn))
            scoped_waters = [str(wn) for wn in (params.get("water_objects") or ()) if wn]
            is_scoped = bool(scoped_targets or scoped_waters)

            if dry_run:
                return make_measured_receipt(
                    "painterly_studio_ops", "REMOVE",
                    measured={
                        "status": "DRY_RUN",
                        "dry_run": True,
                        "scoped": is_scoped,
                        "targets": scoped_targets,
                        "waters": scoped_waters,
                    },
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
                )

            removed = []
            if is_scoped:
                for tn in scoped_targets:
                    removed.extend(_remove_target_shell(scene, state, tn))
                for wn in scoped_waters:
                    if _remove_water_setup(scene, state, wn):
                        removed.append(wn)
                _save_json_prop(scene, PAINTERLY_STATE_PROP, state)
                return make_measured_receipt(
                    "painterly_studio_ops", "REMOVE",
                    measured={"removed": removed, "scene_restored": False},
                    changed=removed,
                    elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
                )

            # Full scene cleanup & restoration
            for s in list(_list_scene_shells(scene)):
                meta = _load_json_prop(s, PAINTERLY_SHELL_PROP)
                tname = s.parent.name if (s.parent is not None and s.parent.type == "MESH") else str(meta.get("target_object") or s.name)
                removed.extend(_remove_target_shell(scene, state, tname, shell_override=s))
            for tname in list((state.get("targets") or {}).keys()):
                removed.extend(_remove_target_shell(scene, state, tname))
            for w in list(_list_scene_waters(scene)):
                if _remove_water_setup(scene, state, w.name):
                    removed.append(w.name)
            for wname in list((state.get("waters") or {}).keys()):
                if _remove_water_setup(scene, state, wname):
                    removed.append(wname)
            if remove_paper_effect(scene, state):
                removed.append(PAINTERLY_PAPER_EFFECT_NAME)
            teardown_relight_rig(scene, state)
            if "saved_transparent_max_bounces" in state and hasattr(scene, "cycles"):
                scene.cycles.transparent_max_bounces = int(state.pop("saved_transparent_max_bounces"))
            # P2-2: Remove orphaned packed brush atlas images when unused
            for img in list(bpy.data.images):
                if img.name.startswith(PAINTERLY_ATLAS_IMAGE_NAME) and img.users == 0:
                    try:
                        bpy.data.images.remove(img)
                    except Exception:
                        pass
            if PAINTERLY_TOD_PROP in scene:
                del scene[PAINTERLY_TOD_PROP]
            if PAINTERLY_STATE_PROP in scene:
                del scene[PAINTERLY_STATE_PROP]
            return make_measured_receipt(
                "painterly_studio_ops", "REMOVE",
                measured={"removed": removed, "scene_restored": True},
                changed=removed,
                elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
            )

        return make_error_receipt("painterly_studio_ops", "VALIDATION", f"Unknown operation {op!r}")
    except PermissionError as exc:
        return make_error_receipt("painterly_studio_ops", "READ_ONLY", str(exc))
    except FileExistsError as exc:
        return make_error_receipt("painterly_studio_ops", "VALIDATION", str(exc))
    except ValueError as exc:
        code = "EMPTY_TARGET" if "EMPTY_TARGET" in str(exc) else "VALIDATION"
        return make_error_receipt("painterly_studio_ops", code, str(exc))
    except Exception as exc:
        return make_error_receipt("painterly_studio_ops", "INTERNAL_ERROR", f"painterly_studio_ops {op} failed: {exc}")
