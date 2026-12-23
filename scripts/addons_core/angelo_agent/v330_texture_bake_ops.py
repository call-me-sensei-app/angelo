# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Managed Cycles ``texture_bake`` staged kernel with early journaling, hydration survival, and commit publication."""

import contextlib

try:
    import bpy
    import numpy as np
    from .action_context import _readback
except ImportError:  # Host unit tests outside Blender.
    bpy = np = _readback = None

from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path
from .v330_asset_io_commit import ensure_parent_dirs
from .v330_texture_bake_spec import BAKE_FILE_FORMATS, BAKE_TYPES, DATA_BAKE_TYPES, check_bake_budget

_SOURCE_TYPES = frozenset({"MESH", "CURVE", "SURFACE", "FONT", "META"})
_TEMP_NODE_NAME, _TEMP_MAT_NAME = "__angelo_v330_bake_target__", "__angelo_v330_bake_mat__"
_BAKE_ATTRS = (
    "margin", "margin_type", "use_selected_to_active", "max_ray_distance", "cage_extrusion",
    "use_cage", "cage_object", "use_clear", "target", "use_pass_direct", "use_pass_indirect",
    "use_pass_color", "use_pass_diffuse", "use_pass_glossy", "use_pass_transmission", "use_pass_emit", "normal_space",
)


@contextlib.contextmanager
def _scene_override(scene, view_layer, **extra):
    with bpy.context.temp_override(scene=scene, view_layer=view_layer, **extra):
        yield


def _resolve_uv_map(obj, requested_uv):
    uv_layers = getattr(obj.data, "uv_layers", None)
    if not uv_layers:
        raise RefusalError(f"Object '{obj.name}' has no UV map; unwrap before texture_bake", code="VALIDATION")
    if requested_uv:
        layer = uv_layers.get(requested_uv)
        if layer is None:
            raise RefusalError(f"UV map '{requested_uv}' not found on object '{obj.name}'", code="VALIDATION")
        return layer
    return next((u for u in uv_layers if u.active_render), None) or uv_layers.active or uv_layers[0]


def _resolve_source_object(context, obj, source_ref):
    if not source_ref:
        return None
    src = context.resolve(source_ref) if hasattr(context, "resolve") else (context.scene.objects.get(source_ref) or bpy.data.objects.get(source_ref))
    if src is None:
        raise RefusalError(f"Bake source_object '{source_ref}' not found", code="VALIDATION")
    if src == obj:
        raise RefusalError("Bake source_object must be different from target object", code="VALIDATION")
    if src.type not in _SOURCE_TYPES:
        raise RefusalError(f"Bake source_object '{src.name}' has unsupported type '{src.type}'", code="VALIDATION")
    return src


def _require_bake_visible(target_obj, view_layer, label):
    if bool(getattr(target_obj, "hide_viewport", False)) or bool(getattr(target_obj, "hide_select", False)):
        raise RefusalError(f"Bake {label} '{target_obj.name}' is hidden or unselectable in viewport", code="VALIDATION")
    if hasattr(target_obj, "hide_get") and bool(target_obj.hide_get(view_layer=view_layer)):
        raise RefusalError(f"Bake {label} '{target_obj.name}' is hidden in the active view layer", code="VALIDATION")


def _snapshot_scene_state(scene, view_layer, obj):
    bake, cycles, uv_layers = scene.render.bake, getattr(scene, "cycles", None), getattr(obj.data, "uv_layers", None)
    return {
        "engine": scene.render.engine,
        "cycles": {a: getattr(cycles, a) for a in ("samples", "device", "use_adaptive_sampling", "use_denoising") if cycles is not None and hasattr(cycles, a)},
        "bake": {a: getattr(bake, a) for a in _BAKE_ATTRS if hasattr(bake, a)},
        "active": view_layer.objects.active,
        "selected": [(o, bool(o.select_get(view_layer=view_layer))) for o in scene.objects],
        "uv": (uv_layers.active.name if (uv_layers and uv_layers.active) else None, [(u.name, bool(u.active_render)) for u in (uv_layers or ())]),
    }


def _restore_scene_state(scene, view_layer, obj, snap):
    with contextlib.suppress(RuntimeError, AttributeError):
        scene.render.engine = snap["engine"]
    if (cycles := getattr(scene, "cycles", None)) is not None:
        for attr, val in snap["cycles"].items():
            with contextlib.suppress(RuntimeError, AttributeError, TypeError):
                setattr(cycles, attr, val)
    for attr, val in snap["bake"].items():
        with contextlib.suppress(RuntimeError, AttributeError, TypeError):
            setattr(scene.render.bake, attr, val)
    for o, was_sel in snap["selected"]:
        with contextlib.suppress(ReferenceError, RuntimeError):
            o.select_set(was_sel, view_layer=view_layer)
    with contextlib.suppress(ReferenceError, RuntimeError):
        view_layer.objects.active = snap["active"]
    if (uv_layers := getattr(obj.data, "uv_layers", None)) is not None:
        prev_active_uv, prev_render_flags = snap["uv"]
        for uname, was_ren in prev_render_flags:
            if (layer := uv_layers.get(uname)) is not None:
                with contextlib.suppress(RuntimeError, AttributeError):
                    layer.active_render = was_ren
        if prev_active_uv and uv_layers.get(prev_active_uv) is not None:
            with contextlib.suppress(RuntimeError, AttributeError):
                uv_layers.active = uv_layers[prev_active_uv]


def _new_material_journal(obj):
    return {
        "had_materials": [slot.material for slot in obj.material_slots],
        "appended_slot": False, "replaced_none_slots": [],
        "temp_mat": None, "use_nodes_restores": [], "node_records": [],
    }


def _prepare_target_materials(obj, bake_img, mat_state, context=None):
    """Attach temporary active ShaderNodeTexImage nodes, journaling EVERY restore entry BEFORE mutation."""
    slots = list(obj.material_slots)
    if len(slots) == 0 or any(slot.material is None for slot in slots):
        temp_mat = bpy.data.materials.new(name=_TEMP_MAT_NAME)
        mat_state["temp_mat"] = temp_mat
        if context is not None and hasattr(context, "track_reference_id"):
            context.track_reference_id(temp_mat)
            mat_state["stage_owned_temp_mat"] = True
        elif context is not None and hasattr(context, "track_id"):
            context.track_id(temp_mat)
            mat_state["stage_owned_temp_mat"] = True
        if temp_mat.node_tree is None:
            temp_mat.use_nodes = True
        if len(slots) == 0:
            mat_state["appended_slot"] = True
            obj.data.materials.append(temp_mat)
        else:
            for idx, slot in enumerate(obj.material_slots):
                if slot.material is None:
                    mat_state["replaced_none_slots"].append(idx)
                    slot.material = temp_mat
    seen_mats = set()
    for slot in obj.material_slots:
        mat = slot.material
        if mat is None:
            continue
        ptr = mat.as_pointer() if hasattr(mat, "as_pointer") else id(mat)
        if ptr in seen_mats:
            continue
        seen_mats.add(ptr)
        if mat.node_tree is None:
            mat_state["use_nodes_restores"].append((mat, bool(getattr(mat, "use_nodes", False))))
            mat.use_nodes = True
        nt = mat.node_tree
        prev_active, prev_sel = nt.nodes.active, [(n, bool(n.select)) for n in nt.nodes]
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        mat_state["node_records"].append((nt, tex_node, prev_active, prev_sel))
        for n in nt.nodes:
            n.select = (n == tex_node)
        tex_node.name, tex_node.image = _TEMP_NODE_NAME, bake_img
        nt.nodes.active = tex_node
    return mat_state


def _restore_target_materials(obj, mat_state):
    for nt, tex_node, prev_active, prev_sel in reversed(mat_state["node_records"]):
        with contextlib.suppress(ReferenceError, RuntimeError):
            nt.nodes.remove(tex_node)
        for node, was_sel in prev_sel:
            with contextlib.suppress(ReferenceError, RuntimeError):
                node.select = was_sel
        with contextlib.suppress(ReferenceError, RuntimeError):
            nt.nodes.active = prev_active
    for mat, prev_use_nodes in reversed(mat_state["use_nodes_restores"]):
        with contextlib.suppress(ReferenceError, RuntimeError, AttributeError):
            mat.use_nodes = prev_use_nodes
    if mat_state["appended_slot"]:
        with contextlib.suppress(ReferenceError, RuntimeError):
            obj.data.materials.clear()
            for m in mat_state["had_materials"]:
                obj.data.materials.append(m)
    elif mat_state["replaced_none_slots"]:
        for idx in reversed(mat_state["replaced_none_slots"]):
            with contextlib.suppress(ReferenceError, RuntimeError, IndexError):
                obj.material_slots[idx].material = None
    if mat_state["temp_mat"] is not None and not mat_state.get("stage_owned_temp_mat"):
        with contextlib.suppress(ReferenceError, RuntimeError):
            bpy.data.materials.remove(mat_state["temp_mat"])


def _count_non_zero_pixels(img):
    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0:
        return 0
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    return int(np.count_nonzero(np.any(np.abs(buf.reshape(w * h, 4)[:, :3]) > 1e-6, axis=1)))


def _configure_bake_settings(scene, bake_type, samples, margin, source_obj, ray_distance, cage_extrusion):
    scene.render.engine = "CYCLES"
    if hasattr(scene, "cycles"):
        scene.cycles.samples = samples
        for attr, val in (("device", "CPU"), ("use_adaptive_sampling", False), ("use_denoising", False)):
            if hasattr(scene.cycles, attr):
                setattr(scene.cycles, attr, val)
    bake = scene.render.bake
    bake.margin, bake.target, bake.use_clear = margin, "IMAGE_TEXTURES", True
    bake.use_selected_to_active = source_obj is not None
    bake.max_ray_distance, bake.cage_extrusion, bake.use_cage = float(ray_distance), float(cage_extrusion), False
    if bake_type == "DIFFUSE":
        bake.use_pass_direct, bake.use_pass_indirect, bake.use_pass_color = False, False, True
        return {"COLOR"}
    if bake_type == "COMBINED":
        bake.use_pass_direct = bake.use_pass_indirect = True
        bake.use_pass_diffuse = bake.use_pass_glossy = bake.use_pass_transmission = bake.use_pass_emit = True
        return {"DIRECT", "INDIRECT", "DIFFUSE", "GLOSSY", "TRANSMISSION", "EMIT"}
    return None


def apply_texture_bake(context, obj, operation):
    """Execute a managed Cycles texture bake with early journaling, hydration packing, and deferred publication."""
    p = operation["parameters"]
    bake_type, file_format = str(p.get("bake_type", "DIFFUSE")).upper(), str(p.get("file_format", "PNG")).upper()
    if bake_type not in BAKE_TYPES:
        raise RefusalError(f"Unsupported bake_type {bake_type!r}", code="VALIDATION")
    if file_format not in BAKE_FILE_FORMATS:
        raise RefusalError(f"Unsupported file_format {file_format!r}", code="VALIDATION")
    width, height, samples, margin = int(p.get("width", 1024)), int(p.get("height", 1024)), int(p.get("samples", 16)), int(p.get("margin", 16))
    ray_distance, cage_extrusion = float(p.get("ray_distance", 0.1)), float(p.get("cage_extrusion", 0.05))
    pack_image, overwrite, image_name = bool(p.get("pack_image", True)), bool(p.get("overwrite", True)), str(p.get("image_name") or "Angelo_Bake")
    check_bake_budget(width, height, samples)

    if not pack_image and not p.get("save_path"):
        raise RefusalError("texture_bake requires pack_image=True or a save_path", code="VALIDATION")
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError("texture_bake requires a MESH target object", code="VALIDATION")
    if len(obj.data.polygons) == 0:
        raise RefusalError(f"Object '{obj.name}' has no faces to bake", code="VALIDATION")
    uv_layer = _resolve_uv_map(obj, p.get("uv_map"))
    source_obj = _resolve_source_object(context, obj, p.get("source_object"))
    safe_save_path = require_write_path(p["save_path"], forbid_symlinks=True) if p.get("save_path") else None
    if safe_save_path is not None and safe_save_path.exists() and not overwrite:
        raise RefusalError(f"Refusing to overwrite existing file '{safe_save_path}' with overwrite=False", code="VALIDATION")

    scene, vl = context.scene, context.view_layer
    _require_bake_visible(obj, vl, "target")
    if source_obj is not None:
        _require_bake_visible(source_obj, vl, "source_object")

    bake_img = bpy.data.images.new(name=image_name, width=width, height=height, alpha=True,
                                   float_buffer=(file_format == "OPEN_EXR"), is_data=(bake_type in DATA_BAKE_TYPES))
    if hasattr(context, "track_id"):
        context.track_id(bake_img)
    bake_img.file_format = file_format

    scene_snap, mat_state, bake_ok = _snapshot_scene_state(scene, vl, obj), _new_material_journal(obj), False
    try:
        obj.data.uv_layers.active = uv_layer
        uv_layer.active_render = True
        _prepare_target_materials(obj, bake_img, mat_state, context=context)
        pass_filter = _configure_bake_settings(scene, bake_type, samples, margin, source_obj, ray_distance, cage_extrusion)
        selected = [source_obj, obj] if source_obj is not None else [obj]
        sel_set = set(selected)
        for o in scene.objects:
            o.select_set(o in sel_set, view_layer=vl)
        vl.objects.active = obj
        op_kwargs = {"type": bake_type, "margin": margin, "use_selected_to_active": source_obj is not None,
                     "max_ray_distance": ray_distance, "cage_extrusion": cage_extrusion, "uv_layer": uv_layer.name, "use_clear": True}
        if pass_filter is not None:
            op_kwargs["pass_filter"] = pass_filter
        with _scene_override(scene, vl, active_object=obj, object=obj, selected_objects=selected, selected_editable_objects=selected):
            res = bpy.ops.object.bake("EXEC_DEFAULT", **op_kwargs)
        if "FINISHED" not in (res or set()):
            raise RefusalError(f"Cycles texture bake did not finish cleanly (result={res})", code="INTERNAL_ERROR")
        bake_ok = True
    finally:
        _restore_target_materials(obj, mat_state)
        _restore_scene_state(scene, vl, obj, scene_snap)
        if not bake_ok:
            if hasattr(context, "untrack_id"):
                context.untrack_id(bake_img)
            with contextlib.suppress(ReferenceError, RuntimeError):
                bpy.data.images.remove(bake_img)

    non_zero = _count_non_zero_pixels(bake_img)
    bake_img.pack()  # Always pack during staging so pixel data survives file-backed bundle hydration.
    if bake_img.packed_file is None:
        if hasattr(context, "untrack_id"):
            context.untrack_id(bake_img)
        with contextlib.suppress(ReferenceError, RuntimeError):
            bpy.data.images.remove(bake_img)
        raise RefusalError("Failed to pack baked image for stage hydration", code="INTERNAL_ERROR")
    anchor_key = f"_angelo_v330_bake_img_{len(context.extras.get('v330_keep_images') or ())}"
    scene[anchor_key] = bake_img
    context.extras.setdefault("v330_keep_images", []).append(anchor_key)
    if safe_save_path is not None:
        context.extras.setdefault("v330_pending_image_saves", []).append({
            "image_name": bake_img.name, "scene_anchor_key": anchor_key,
            "save_path": str(safe_save_path), "file_format": file_format,
            "requested_pack": bool(pack_image), "overwrite": bool(overwrite),
        })
    return _readback(
        obj, operation, image_name=bake_img.name, bake_type=bake_type, width=width, height=height,
        samples=samples, uv_map=uv_layer.name, packed=bool(pack_image), non_zero_pixels=non_zero,
        save_path=str(safe_save_path) if safe_save_path is not None else None, target_read_only=True,
    )


def save_baked_image_now(img, save_path, file_format="PNG"):
    """Save a baked ``bpy.types.Image`` to a confined workspace path without leaking temporary settings."""
    fp = require_write_path(save_path, forbid_symlinks=True)
    fp.parent.mkdir(parents=True, exist_ok=True)
    prev_raw, prev_fmt = img.filepath_raw, img.file_format
    try:
        img.filepath_raw, img.file_format = str(fp), str(file_format or "PNG").upper()
        img.save()
    finally:
        with contextlib.suppress(ReferenceError, RuntimeError):
            img.filepath_raw, img.file_format = prev_raw, prev_fmt
    if not fp.is_file():
        raise RefusalError(f"Failed to save baked image to '{fp}'", code="EXPORT_FAILED")
    return {"path": str(fp), "file_bytes": int(fp.stat().st_size), "image_name": img.name}


def publish_texture_bake_saves(stage, live_scene, disk_journal, field_journal=None, keep_roots=None):
    """Write deferred ``v330_pending_image_saves`` post-verify_live via stage anchor with pre-write rollback."""
    _ = live_scene
    ex, saved, stage_scene = getattr(stage, "extras", None) or {}, [], getattr(stage, "scene", None)
    for item in ex.get("v330_pending_image_saves") or ():
        akey = item.get("scene_anchor_key")
        img = stage_scene[akey] if (stage_scene is not None and isinstance(akey, str) and akey in stage_scene) else None
        if img is None or (bpy is not None and not isinstance(img, bpy.types.Image)):
            raise RefusalError(f"Baked image anchor {akey!r} for '{item.get('image_name')}' missing at commit", code="STALE_DEPENDENCY")
        size, pixels = getattr(img, "size", (0, 0)), getattr(img, "pixels", ())
        if int(size[0]) <= 0 or int(size[1]) <= 0 or len(pixels) == 0:
            raise RefusalError(f"Baked image '{img.name}' has empty pixel buffer after hydration", code="STALE_DEPENDENCY")
        if keep_roots is not None and img not in keep_roots:
            keep_roots.append(img)
        if field_journal is not None:
            field_journal.append((img, "use_fake_user", bool(getattr(img, "use_fake_user", False))))
        img.use_fake_user = True
        if item.get("save_path"):
            fp, overwrite = require_write_path(item["save_path"], forbid_symlinks=True), bool(item.get("overwrite", True))
            if fp.exists() and not overwrite:
                raise RefusalError(f"Refusing to overwrite existing baked image '{fp}' with overwrite=False", code="VALIDATION")
            ensure_parent_dirs(fp.parent, disk_journal)
            existed, prev_bytes = fp.is_file(), fp.read_bytes() if fp.is_file() else None
            if disk_journal is not None:
                def _rb_save(path=fp, had=existed, old=prev_bytes):
                    if had:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(old)
                    elif path.exists() or path.is_symlink():
                        path.unlink()
                disk_journal.append(_rb_save)
            res = save_baked_image_now(img, fp, item.get("file_format", "PNG"))
            if not bool(item.get("requested_pack", True)):
                if field_journal is not None:
                    field_journal.append((img, "filepath", getattr(img, "filepath", "")))
                    field_journal.append((img, "filepath_raw", getattr(img, "filepath_raw", "")))
                    field_journal.append((img, "source", getattr(img, "source", "FILE")))
                img.filepath = img.filepath_raw = str(fp)
                with contextlib.suppress(AttributeError, TypeError):
                    img.source = "FILE"
                if getattr(img, "packed_file", None) is not None:
                    img.unpack(method="REMOVE")
            saved.append(res)
            ex.setdefault("v330_saved_bake_images", []).append(res)
    return saved
