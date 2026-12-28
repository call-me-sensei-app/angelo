# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-Shot Non-Destructive Shot Sculpt & Multi-Frame Sticky Pin Deformer Layers (Blender 5.3 Slot-safe)."""

from __future__ import annotations

import json

import bpy
import numpy as np

from ... import anim_channels, pose_space_sculpt
from .live_cage_stream import suppress_cage_stream
from .skin_deform_math import apply_procedural_brush_strokes, build_shot_envelope_keys

SHOT_SCULPT_PROP = "angelo_shot_sculpt_layers_v1"
STICKY_PIN_PROP = "angelo_sticky_pin_layers_v1"


def read_shot_sculpt_layers(mesh_obj) -> list[dict]:
    if mesh_obj is None or mesh_obj.type != "MESH":
        return []
    raw = mesh_obj.get(SHOT_SCULPT_PROP)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def write_shot_sculpt_layers(mesh_obj, layers: list[dict]) -> None:
    mesh_obj[SHOT_SCULPT_PROP] = json.dumps(layers, separators=(",", ":"))


def read_sticky_layers(mesh_obj) -> list[dict]:
    if mesh_obj is None or mesh_obj.type != "MESH":
        return []
    raw = mesh_obj.get(STICKY_PIN_PROP)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def write_sticky_layers(mesh_obj, layers: list[dict]) -> None:
    mesh_obj[STICKY_PIN_PROP] = json.dumps(layers, separators=(",", ":"))


def _escape_rna_key(name: str) -> str:
    return str(name).replace("\\", "\\\\").replace('"', '\\"')


def _normalize_tag(raw: str) -> str:
    return str(raw or "").strip().replace(" ", "_")


def _find_layer(layers: list[dict], name: str):
    raw = str(name or "").strip()
    norm = _normalize_tag(raw)
    for ly in layers:
        if ly.get("name") in (raw, norm) or ly.get("shape_key") in (raw, norm):
            return ly
    return None


def _ensure_key_action_slot(shape_keys, action_name: str):
    """Ensure ``shape_keys`` has an Action + Blender 5.3 ActionSlot and return its ChannelBag."""
    if shape_keys.animation_data is None:
        shape_keys.animation_data_create()
    ad = shape_keys.animation_data
    if ad.action is None:
        ad.action = bpy.data.actions.new(name=action_name)
    act = ad.action
    if getattr(ad, "action_slot", None) is None and hasattr(act, "slots"):
        slot = next((s for s in act.slots if getattr(s, "target_id_type", "") in ("KEY", "UNSPECIFIED", "")), None)
        if slot is None:
            slot = act.slots.new(id_type="KEY", name=shape_keys.name)
        ad.action_slot = slot
    return anim_channels.channelbag(shape_keys, ensure=True)


def _write_shape_key_envelope(shape_keys, sk_name: str, keys: list[tuple[int, float]], interpolation: str = "BEZIER") -> int:
    """Write feathered (frame, value) envelope keys onto a shape key's Blender 5.3 ChannelBag F-Curve."""
    bag = _ensure_key_action_slot(shape_keys, f"{shape_keys.name}_ShotSculpt")
    dpath = f'key_blocks["{_escape_rna_key(sk_name)}"].value'
    fcurves = bag.fcurves if bag is not None else getattr(shape_keys.animation_data.action, "fcurves", None)
    if fcurves is None:
        return 0
    fc = next((c for c in fcurves if c.data_path == dpath and c.array_index == 0), None)
    if fc is not None:
        fcurves.remove(fc)
    fc = fcurves.new(data_path=dpath, index=0)
    interp = str(interpolation or "BEZIER").upper()
    if interp not in ("BEZIER", "SINE", "LINEAR", "CONSTANT"):
        interp = "BEZIER"
    for frame, val in keys:
        kp = fc.keyframe_points.insert(float(frame), float(val), options={"FAST"})
        kp.interpolation = interp
    fc.update()
    return len(keys)


def _remove_shape_key_fcurve(shape_keys, sk_name: str) -> None:
    if shape_keys is None or shape_keys.animation_data is None or shape_keys.animation_data.action is None:
        return
    bag = anim_channels.channelbag(shape_keys, ensure=False)
    fcurves = bag.fcurves if bag is not None else getattr(shape_keys.animation_data.action, "fcurves", None)
    if fcurves is None:
        return
    dpath = f'key_blocks["{_escape_rna_key(sk_name)}"].value'
    for fc in [c for c in fcurves if c.data_path == dpath]:
        fcurves.remove(fc)


def _find_bound_armature(mesh_obj, explicit_arm=None):
    if explicit_arm is not None and explicit_arm.type == "ARMATURE":
        return explicit_arm
    for mod in mesh_obj.modifiers:
        if mod.type == "ARMATURE" and mod.object is not None and mod.object.type == "ARMATURE":
            return mod.object
    if mesh_obj.parent is not None and mesh_obj.parent.type == "ARMATURE":
        return mesh_obj.parent
    return None


def _evaluated_mesh_arrays(mesh_obj, view_layer, *, need_neighbors: bool = False):
    view_layer.update()
    deps = view_layer.depsgraph
    ev = mesh_obj.evaluated_get(deps)
    em = ev.to_mesh()
    try:
        n = len(em.vertices)
        verts = np.empty((n, 3), dtype=np.float32)
        norms = np.empty((n, 3), dtype=np.float32)
        em.vertices.foreach_get("co", verts.ravel())
        em.vertices.foreach_get("normal", norms.ravel())
        nbrs = None
        if need_neighbors:
            nbrs = [[] for _ in range(n)]
            for e in em.edges:
                a, b = e.vertices[0], e.vertices[1]
                nbrs[a].append(b)
                nbrs[b].append(a)
        return verts.astype(np.float64), norms.astype(np.float64), nbrs
    finally:
        ev.to_mesh_clear()


def _invert_posed_displacement(scene, view_layer, mesh_obj, arm, disp_local):
    """Invert mesh-local posed displacements back to rest-space shape-key deltas via crazyspace_eval."""
    has_deform_mod = any(mod.show_viewport and mod.type in {
        "ARMATURE", "CORRECTIVE_SMOOTH", "SURFACE_DEFORM", "MESH_DEFORM", "LATTICE", "CURVE",
    } for mod in mesh_obj.modifiers)
    if has_deform_mod:
        deltas = pose_space_sculpt._sculpt_deltas(mesh_obj, scene, view_layer.depsgraph, disp_local, view_layer.update)
        if np.isfinite(deltas).all():
            return deltas
    if arm is not None:
        try:
            skin_mats = pose_space_sculpt._vertex_skin_matrices(mesh_obj, arm)
            deltas = np.zeros_like(disp_local)
            for i in np.flatnonzero(np.any(np.abs(disp_local) > 1e-8, axis=1)):
                A = skin_mats[i][:3, :3]
                deltas[i] = np.linalg.solve(A, disp_local[i]) if abs(float(np.linalg.det(A))) > 1e-7 else disp_local[i]
            if np.isfinite(deltas).all():
                return deltas
        except ValueError:
            pass
    return disp_local.copy()


def _transform_normals_to_world(eval_nrm: np.ndarray, mw_inv: np.ndarray) -> np.ndarray:
    """Correct inverse-transpose normal transform for arbitrary (including non-uniform) object scale (L3 fix)."""
    nrm_w = eval_nrm @ mw_inv[:3, :3]
    lens = np.linalg.norm(nrm_w, axis=1, keepdims=True)
    return np.divide(nrm_w, np.maximum(lens, 1e-8))


def capture_shot_sculpt(scene, view_layer, mesh_obj, params: dict, *, arm_obj=None, posed_target_mesh=None) -> dict:
    """Capture a per-shot rest-space corrective sculpt layer and keyframe its feathered shot envelope."""
    frame = int(params["frame"]) if params.get("frame") is not None else int(scene.frame_current)
    orig_frame = int(scene.frame_current)
    moved_frame = frame != orig_frame
    arm = _find_bound_armature(mesh_obj, arm_obj)
    tag = _normalize_tag(params.get("sculpt_name") or f"F{frame}")
    sk_name = tag if tag.startswith("Angelo_ShotSculpt_") else f"Angelo_ShotSculpt_{tag}"

    with suppress_cage_stream():
        if moved_frame:
            scene.frame_set(frame)
        view_layer.update()
        try:
            n = len(mesh_obj.data.vertices)
            if posed_target_mesh is not None and len(posed_target_mesh.data.vertices) != n:
                raise ValueError(f"posed_target_mesh vertex count mismatch ({len(posed_target_mesh.data.vertices)} != {n})")
            strokes = params.get("brush_strokes") or ()
            if posed_target_mesh is None and not strokes:
                raise ValueError("SHOT_SCULPT_CAPTURE requires posed_target_mesh or at least one brush_strokes entry")

            if posed_target_mesh is not None:
                if mesh_obj.data.shape_keys is None:
                    mesh_obj.shape_key_add(name="Basis", from_mix=False)
                keys = mesh_obj.data.shape_keys
                rest_verts = pose_space_sculpt._coords(keys.reference_key.data)
                if arm is not None:
                    _basis, deltas = pose_space_sculpt.capture_deltas(
                        mesh_obj, arm, posed_target_mesh, sk_name, view_layer, view_layer.update,
                    )
                else:
                    eval_v, _, _ = _evaluated_mesh_arrays(mesh_obj, view_layer)
                    target_v = pose_space_sculpt._coords(posed_target_mesh.data.vertices)
                    deltas = target_v - eval_v + pose_space_sculpt._relative_mix(mesh_obj, rest_verts, only=sk_name)
            else:
                need_nbrs = any(str(st.get("brush", "GRAB")).upper() == "SMOOTH" for st in strokes)
                eval_local, eval_nrm, nbrs = _evaluated_mesh_arrays(mesh_obj, view_layer, need_neighbors=need_nbrs)
                if len(eval_local) != n:
                    raise ValueError("Disable topology-changing modifiers before capturing a Shot Sculpt layer")
                if mesh_obj.data.shape_keys is None:
                    mesh_obj.shape_key_add(name="Basis", from_mix=False)
                keys = mesh_obj.data.shape_keys
                rest_verts = pose_space_sculpt._coords(keys.reference_key.data)
                mw = np.array(mesh_obj.matrix_world, dtype=np.float64)
                mw_inv = np.linalg.inv(mw)
                eval_world = (eval_local @ mw[:3, :3].T) + mw[:3, 3]
                nrm_world = _transform_normals_to_world(eval_nrm, mw_inv)
                sculpted_world = np.asarray(
                    apply_procedural_brush_strokes(eval_world, nrm_world, strokes, neighbor_lists=nbrs),
                    dtype=np.float64,
                )
                sculpted_local = (sculpted_world @ mw_inv[:3, :3].T) + mw_inv[:3, 3]
                disp_posed = sculpted_local - eval_local
                deltas = _invert_posed_displacement(scene, view_layer, mesh_obj, arm, disp_posed)
                # Preserve previous contribution when recapturing onto the same shape key.
                deltas = deltas + pose_space_sculpt._relative_mix(mesh_obj, rest_verts, only=sk_name)

            ease_in = int(params.get("ease_in", 4))
            ease_out = int(params.get("ease_out", 4))
            strength = float(params.get("strength", 1.0))
            interp = str(params.get("interpolation", "BEZIER")).upper()

            sk = keys.key_blocks.get(sk_name) or mesh_obj.shape_key_add(name=sk_name, from_mix=False)
            sk.slider_max = max(float(sk.slider_max), strength, 2.0)
            sk.data.foreach_set("co", (rest_verts + deltas).astype(np.float32).ravel())

            env_keys = build_shot_envelope_keys(frame, ease_in=ease_in, ease_out=ease_out, strength=strength)
            key_count = _write_shape_key_envelope(keys, sk.name, env_keys, interpolation=interp)
            sk.value = strength

            layers = [ly for ly in read_shot_sculpt_layers(mesh_obj) if ly.get("shape_key") != sk.name]
            layers.append({
                "name": tag,
                "shape_key": sk.name,
                "frame": frame,
                "ease_in": ease_in,
                "ease_out": ease_out,
                "strength": strength,
                "interpolation": interp,
                "enabled": True,
            })
            write_shot_sculpt_layers(mesh_obj, layers)
            mags = np.linalg.norm(deltas, axis=1)
            moved_v = int(np.count_nonzero(mags > 1e-6))
            return {
                "mesh": mesh_obj.name,
                "sculpt_name": tag,
                "shape_key": sk.name,
                "frame": frame,
                "envelope_keys": env_keys,
                "keys_written": key_count,
                "moved_vertices": moved_v,
                "max_delta_mm": round(float(np.max(mags) * 1000.0) if len(mags) else 0.0, 3),
                "warnings": (["Brush strokes moved 0 vertices; widen radius or move center onto mesh surface"] if moved_v == 0 else []),
            }
        finally:
            if moved_frame:
                scene.frame_set(orig_frame)
            view_layer.update()


def retime_shot_sculpt(mesh_obj, params: dict) -> dict:
    """Non-destructively retime, adjust strength, or mute/unmute an existing Shot Sculpt layer (merging stated fields only)."""
    layers = read_shot_sculpt_layers(mesh_obj)
    target_name = str(params.get("sculpt_name") or "").strip()
    found = _find_layer(layers, target_name)
    if found is None:
        raise ValueError(f"Shot Sculpt layer {target_name!r} not found on {mesh_obj.name!r}")
    if "frame" in params and params["frame"] is not None:
        found["frame"] = int(params["frame"])
    if "ease_in" in params and params["ease_in"] is not None:
        found["ease_in"] = int(params["ease_in"])
    if "ease_out" in params and params["ease_out"] is not None:
        found["ease_out"] = int(params["ease_out"])
    if "strength" in params and params["strength"] is not None:
        found["strength"] = float(params["strength"])
    if "interpolation" in params and params["interpolation"] is not None:
        found["interpolation"] = str(params["interpolation"]).upper()
    if "enabled" in params and params["enabled"] is not None:
        found["enabled"] = bool(params["enabled"])

    keys = mesh_obj.data.shape_keys
    sk = keys.key_blocks.get(found["shape_key"]) if keys is not None else None
    if sk is None:
        raise ValueError(f"Underlying shape key {found['shape_key']!r} is missing")
    sk.slider_max = max(float(sk.slider_max), float(found["strength"]), 2.0)
    sk.mute = not bool(found["enabled"])
    env = build_shot_envelope_keys(found["frame"], ease_in=found["ease_in"], ease_out=found["ease_out"], strength=found["strength"])
    _write_shape_key_envelope(keys, sk.name, env, interpolation=found["interpolation"])
    write_shot_sculpt_layers(mesh_obj, layers)
    return {"mesh": mesh_obj.name, "sculpt_name": found["name"], "shape_key": sk.name, "envelope_keys": env, "enabled": found["enabled"]}


def remove_shot_sculpt(mesh_obj, sculpt_name: str) -> dict:
    layers = read_shot_sculpt_layers(mesh_obj)
    target = _find_layer(layers, sculpt_name)
    if target is None:
        raise ValueError(f"Shot Sculpt layer {sculpt_name!r} not found on {mesh_obj.name!r}")
    keys = mesh_obj.data.shape_keys
    if keys is not None:
        _remove_shape_key_fcurve(keys, target["shape_key"])
        sk = keys.key_blocks.get(target["shape_key"])
        if sk is not None:
            mesh_obj.shape_key_remove(sk)
    write_shot_sculpt_layers(mesh_obj, [ly for ly in layers if ly.get("shape_key") != target["shape_key"]])
    return {"mesh": mesh_obj.name, "removed_sculpt": target["name"], "removed_shape_key": target["shape_key"]}


def _write_sticky_envelopes(keys, sample_keys: list[tuple[int, str]], fs: int, fe: int, ease_in: int, ease_out: int, strength: float, interp: str) -> None:
    """Write crossfaded triangular per-sample envelopes across [fs, fe] so pinned patches stick cleanly on every frame."""
    m = len(sample_keys)
    for idx, (fk, sk_nm) in enumerate(sample_keys):
        env: list[tuple[int, float]] = []
        if idx == 0:
            left = fs - (ease_in if ease_in > 0 else 1)
            env.append((left, 0.0))
        else:
            env.append((sample_keys[idx - 1][0], 0.0))
        env.append((fk, strength))
        if idx == m - 1:
            right = fe + (ease_out if ease_out > 0 else 1)
            env.append((right, 0.0))
        else:
            env.append((sample_keys[idx + 1][0], 0.0))
        _write_shape_key_envelope(keys, sk_nm, env, interpolation=interp)


def _remove_sticky_entry(mesh_obj, entry: dict) -> list[str]:
    removed: list[str] = []
    keys = mesh_obj.data.shape_keys
    sk_names = list(entry.get("sample_shape_keys") or [])
    if entry.get("shape_key") and entry["shape_key"] not in sk_names:
        sk_names.append(entry["shape_key"])
    if keys is not None:
        for sk_nm in sk_names:
            _remove_shape_key_fcurve(keys, sk_nm)
            sk = keys.key_blocks.get(sk_nm)
            if sk is not None:
                mesh_obj.shape_key_remove(sk)
                removed.append(sk_nm)
    return removed


def apply_sticky_pin_layer(scene, view_layer, mesh_obj, params: dict, *, arm_obj=None, pin_target_obj=None) -> dict:
    """Apply, retime, or remove a multi-frame crossfaded Sticky Pin deformer layer anchoring a mesh patch over [fs, fe]."""
    subop = str(params.get("sticky_op", "APPLY")).upper()
    sticky_layers = read_sticky_layers(mesh_obj)

    if subop == "REMOVE":
        sname = str(params.get("sculpt_name") or "").strip()
        found = _find_layer(sticky_layers, sname)
        if found is None:
            raise ValueError(f"Sticky Pin layer {sname!r} not found on {mesh_obj.name!r}")
        removed = _remove_sticky_entry(mesh_obj, found)
        write_sticky_layers(mesh_obj, [ly for ly in sticky_layers if ly.get("name") != found["name"]])
        return {"mesh": mesh_obj.name, "removed_sticky": found["name"], "removed_shape_keys": removed}

    if subop == "RETIME":
        sname = str(params.get("sculpt_name") or "").strip()
        found = _find_layer(sticky_layers, sname)
        if found is None:
            raise ValueError(f"Sticky Pin layer {sname!r} not found on {mesh_obj.name!r}")
        old_fs = int(found["frame_start"])
        old_fe = int(found["frame_end"])
        new_fs = int(params["frame_start"]) if params.get("frame_start") is not None else old_fs
        new_fe = int(params["frame_end"]) if params.get("frame_end") is not None else old_fe
        if new_fe < new_fs:
            raise ValueError("STICKY_PIN_APPLY RETIME requires frame_end >= frame_start")
        if "strength" in params and params["strength"] is not None:
            found["strength"] = float(params["strength"])
        if "ease_in" in params and params["ease_in"] is not None:
            found["ease_in"] = int(params["ease_in"])
        if "ease_out" in params and params["ease_out"] is not None:
            found["ease_out"] = int(params["ease_out"])
        if "enabled" in params and params["enabled"] is not None:
            found["enabled"] = bool(params["enabled"])
        if "interpolation" in params and params["interpolation"] is not None:
            found["interpolation"] = str(params["interpolation"]).upper()

        old_frames = list(found.get("sample_frames") or [old_fs])
        sk_names = list(found.get("sample_shape_keys") or [found["shape_key"]])
        if new_fs != old_fs or new_fe != old_fe:
            if len(old_frames) <= 1 or new_fe == new_fs:
                remapped = [new_fs for _ in old_frames]
            elif old_fe > old_fs:
                raw_f = [new_fs + ((float(fk) - old_fs) / (old_fe - old_fs)) * (new_fe - new_fs) for fk in old_frames]
                int_f = [int(round(v)) for v in raw_f]
                # Keep integer frames when strictly increasing; fall back to rounded floats if compressed shorter than sample count.
                if all(int_f[i] < int_f[i + 1] for i in range(len(int_f) - 1)):
                    remapped = int_f
                else:
                    remapped = [round(v, 3) for v in raw_f]
            else:
                remapped = [new_fs for _ in old_frames]
            found["frame_start"] = new_fs
            found["frame_end"] = new_fe
            found["sample_frames"] = remapped

        keys = mesh_obj.data.shape_keys
        cur_frames = list(found.get("sample_frames") or [found["frame_start"]])
        sample_pairs = list(zip(cur_frames, sk_names))
        if keys is not None:
            if new_fe == new_fs and len(sample_pairs) > 1:
                # Collapsed to a single frame: keep only the first sample active and mute/clear duplicate keys.
                active_pairs = [sample_pairs[0]]
                for _, extra_nm in sample_pairs[1:]:
                    _remove_shape_key_fcurve(keys, extra_nm)
                    extra_sk = keys.key_blocks.get(extra_nm)
                    if extra_sk is not None:
                        extra_sk.value = 0.0
                        extra_sk.mute = True
            else:
                active_pairs = sample_pairs
            for _, sk_nm in active_pairs:
                sk = keys.key_blocks.get(sk_nm)
                if sk is not None:
                    sk.slider_max = max(float(sk.slider_max), float(found["strength"]), 2.0)
                    sk.mute = not bool(found["enabled"])
            _write_sticky_envelopes(
                keys, active_pairs,
                int(found["frame_start"]), int(found["frame_end"]),
                int(found.get("ease_in", 2)), int(found.get("ease_out", 2)),
                float(found["strength"]), str(found.get("interpolation", "LINEAR")),
            )
        write_sticky_layers(mesh_obj, sticky_layers)
        return {
            "mesh": mesh_obj.name,
            "sticky_name": found["name"],
            "enabled": found["enabled"],
            "strength": found["strength"],
            "frame_start": int(found["frame_start"]),
            "frame_end": int(found["frame_end"]),
            "sample_frames": list(found.get("sample_frames") or [int(found["frame_start"])]),
        }

    fs = int(params["frame_start"]) if params.get("frame_start") is not None else int(scene.frame_current)
    fe = int(params["frame_end"]) if params.get("frame_end") is not None else fs
    if fe < fs:
        raise ValueError("STICKY_PIN_APPLY requires frame_end >= frame_start")
    orig_frame = int(scene.frame_current)
    arm = _find_bound_armature(mesh_obj, arm_obj)
    n = len(mesh_obj.data.vertices)
    vg_name = params.get("vertex_group")
    if vg_name and vg_name not in mesh_obj.vertex_groups:
        raise ValueError(f"Vertex group {vg_name!r} not found on mesh {mesh_obj.name!r}")

    tag = _normalize_tag(params.get("sculpt_name") or f"Pin_{fs}_{fe}")
    base_sk = tag if tag.startswith("Angelo_Sticky_") else f"Angelo_Sticky_{tag}"
    strength = float(params.get("strength", 1.0))
    ease_in = max(0, int(params.get("ease_in", 2)))
    ease_out = max(0, int(params.get("ease_out", 2)))
    interp = str(params.get("interpolation", "LINEAR")).upper()
    prev_entry = _find_layer(sticky_layers, tag)

    with suppress_cage_stream():
        muted_prev_keys: list[tuple[object, bool]] = []
        prev_removed = False
        try:
            # Temporarily mute any existing pin with the same name BEFORE measuring eval_start so re-applying
            # measures the clean un-pinned start pose (while staying atomic if mask validation raises).
            if prev_entry is not None and mesh_obj.data.shape_keys is not None:
                prev_kblocks = mesh_obj.data.shape_keys.key_blocks
                prev_names = list(prev_entry.get("sample_shape_keys") or [])
                if prev_entry.get("shape_key") and prev_entry["shape_key"] not in prev_names:
                    prev_names.append(prev_entry["shape_key"])
                for sk_nm in prev_names:
                    sk = prev_kblocks.get(sk_nm)
                    if sk is not None:
                        muted_prev_keys.append((sk, bool(sk.mute)))
                        sk.mute = True
            if int(scene.frame_current) != fs:
                scene.frame_set(fs)
            eval_start, _, _ = _evaluated_mesh_arrays(mesh_obj, view_layer)
            if len(eval_start) != n:
                raise ValueError("Disable topology-changing modifiers before applying a Sticky Pin layer")
            mw_start = np.array(mesh_obj.matrix_world, dtype=np.float64)
            eval_world_start = (eval_start @ mw_start[:3, :3].T) + mw_start[:3, 3]

            # Build smooth [0, 1] per-vertex sticky mask from vertex_group, vertex_indices, or pin_center+pin_radius.
            mask = np.zeros(n, dtype=np.float64)
            if vg_name:
                vg_idx = mesh_obj.vertex_groups[vg_name].index
                for v in mesh_obj.data.vertices:
                    for g in v.groups:
                        if g.group == vg_idx:
                            mask[v.index] = float(g.weight)
                            break
            elif params.get("vertex_indices"):
                for vi in params["vertex_indices"]:
                    if 0 <= int(vi) < n:
                        mask[int(vi)] = 1.0
            else:
                center = np.asarray(params.get("pin_center") or np.mean(eval_world_start, axis=0), dtype=np.float64)
                rad = max(1e-4, float(params.get("pin_radius", 0.12)))
                dists = np.linalg.norm(eval_world_start - center[None, :], axis=1)
                inside = dists < rad
                u = np.clip(dists[inside] / rad, 0.0, 1.0)
                mask[inside] = (1.0 - u * u) ** 2

            active_idx = np.flatnonzero(mask > 1e-5)
            if len(active_idx) == 0:
                raise ValueError("Sticky Pin patch matched 0 vertices; widen pin_radius or supply vertex_group/vertex_indices")

            patch_centroid_start = np.mean(eval_world_start[active_idx], axis=0)
            if params.get("pin_target_world") is not None:
                anchor_delta = np.asarray(params["pin_target_world"], dtype=np.float64) - patch_centroid_start
                anchor_world = eval_world_start + anchor_delta[None, :]
            elif pin_target_obj is not None:
                t_pos = np.asarray(pin_target_obj.matrix_world.translation, dtype=np.float64)
                anchor_world = eval_world_start + (t_pos - patch_centroid_start)[None, :]
            else:
                anchor_world = eval_world_start.copy()

            # Remove stale sample keys from the previous pin now that inputs are validated.
            if prev_entry is not None:
                _remove_sticky_entry(mesh_obj, prev_entry)
                prev_removed = True
                view_layer.update()

            # Build multi-frame sample grid across [fs, fe] so moving limbs actually stay pinned on every frame (H8 fix).
            span = fe - fs
            if "step" in params and params["step"] is not None:
                step = max(1, int(params["step"]))
            else:
                step = 1 if span <= 16 else max(1, (span + 15) // 16)
            sample_frames = list(range(fs, fe + 1, step))
            if sample_frames[-1] != fe:
                sample_frames.append(fe)

            if mesh_obj.data.shape_keys is None:
                mesh_obj.shape_key_add(name="Basis", from_mix=False)
            keys = mesh_obj.data.shape_keys
            rest_verts = pose_space_sculpt._coords(keys.reference_key.data)

            sample_pairs: list[tuple[int, str]] = []
            max_corr = 0.0
            for fk in sample_frames:
                if int(scene.frame_current) != fk:
                    scene.frame_set(fk)
                eval_cur, _, _ = _evaluated_mesh_arrays(mesh_obj, view_layer)
                if len(eval_cur) != n:
                    raise ValueError(f"Topology changed at frame {fk} during Sticky Pin capture")
                mw_cur = np.array(mesh_obj.matrix_world, dtype=np.float64)
                mw_inv = np.linalg.inv(mw_cur)
                eval_world_cur = (eval_cur @ mw_cur[:3, :3].T) + mw_cur[:3, 3]
                if pin_target_obj is not None:
                    t_cur = np.asarray(pin_target_obj.matrix_world.translation, dtype=np.float64)
                    target_world = eval_world_start + (t_cur - patch_centroid_start)[None, :]
                else:
                    target_world = anchor_world
                disp_world = (target_world - eval_world_cur) * mask[:, None]
                disp_local = disp_world @ mw_inv[:3, :3].T
                deltas = _invert_posed_displacement(scene, view_layer, mesh_obj, arm, disp_local)
                sk_nm = base_sk if len(sample_frames) == 1 else f"{base_sk}_f{fk}"
                sk = keys.key_blocks.get(sk_nm) or mesh_obj.shape_key_add(name=sk_nm, from_mix=False)
                sk.slider_max = max(float(sk.slider_max), strength, 2.0)
                sk.data.foreach_set("co", (rest_verts + deltas).astype(np.float32).ravel())
                sk.value = 0.0
                sample_pairs.append((fk, sk.name))
                max_corr = max(max_corr, float(np.max(np.linalg.norm(deltas, axis=1))))

            _write_sticky_envelopes(keys, sample_pairs, fs, fe, ease_in, ease_out, strength, interp)

            kept = [ly for ly in sticky_layers if ly.get("name") != tag]
            kept.append({
                "name": tag,
                "shape_key": sample_pairs[0][1],
                "sample_frames": [fk for fk, _ in sample_pairs],
                "sample_shape_keys": [nm for _, nm in sample_pairs],
                "frame_start": fs,
                "frame_end": fe,
                "ease_in": ease_in,
                "ease_out": ease_out,
                "interpolation": interp,
                "pinned_vertices": int(len(active_idx)),
                "pin_target_object": pin_target_obj.name if pin_target_obj is not None else None,
                "strength": strength,
                "enabled": True,
            })
            write_sticky_layers(mesh_obj, kept)
            return {
                "mesh": mesh_obj.name,
                "sticky_name": tag,
                "shape_key": sample_pairs[0][1],
                "sample_count": len(sample_pairs),
                "sample_frames": [fk for fk, _ in sample_pairs],
                "frame_start": fs,
                "frame_end": fe,
                "pinned_vertices": int(len(active_idx)),
                "max_correction_mm": round(max_corr * 1000.0, 3),
            }
        finally:
            if not prev_removed and muted_prev_keys:
                for sk, was_muted in muted_prev_keys:
                    try:
                        sk.mute = was_muted
                    except ReferenceError:
                        pass
            if int(scene.frame_current) != orig_frame:
                scene.frame_set(orig_frame)
            view_layer.update()
