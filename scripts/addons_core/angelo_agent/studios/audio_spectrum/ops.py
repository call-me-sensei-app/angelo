# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``audio_spectrum_ops`` (Audio FFT Spectrum Engine -> MoGraph Fields & ChannelBag F-Curves)."""

from __future__ import annotations

import json
import math
import time

import numpy as np

from ...v300_path_guard import require_read_path
from .._shared.fcurve_io import find_fcurve, has_drivers_on_path, iter_fcurves, remove_fcurve, write_fcurve_samples
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .decode import decode_audio_mono
from .spec import AUDIO_SPECTRUM_SCHEMA
from .stft import analyze_audio_spectrum, band_index_for_frequency

AUDIO_SPECTRUM_PROP = "angelo_audio_spectrum_v1"
_AUDIO_HANDLER_REGISTERED = False


def _on_audio_frame_change(scene, _depsgraph=None):
    """Update MoGraph ``angelo_field_weight`` attributes dynamically from baked audio F-Curves on frame change."""
    if scene is None:
        return
    frame = float(getattr(scene, "frame_current", 1))
    for obj in getattr(scene, "objects", ()):
        if getattr(obj, "type", None) != "MESH":
            continue
        raw = obj.get(AUDIO_SPECTRUM_PROP)
        if not isinstance(raw, str) or '"property"' not in raw:
            continue
        try:
            meta = json.loads(raw)
        except Exception:
            continue
        pname = meta.get("property")
        if not pname:
            continue
        fc = find_fcurve(obj, f'["{pname}"]', 0)
        val = float(fc.evaluate(frame)) if fc is not None else float(obj.get(pname, 0.0))
        val = max(0.0, min(1.0, val))
        attr = obj.data.attributes.get("angelo_field_weight")
        if attr is not None and len(attr.data):
            attr.data.foreach_set("value", np.full(len(attr.data), val, dtype=np.float32))


def _ensure_audio_frame_handler():
    global _AUDIO_HANDLER_REGISTERED
    if _AUDIO_HANDLER_REGISTERED:
        return
    try:
        import bpy
        handlers = bpy.app.handlers.frame_change_post
        if _on_audio_frame_change not in handlers:
            handlers.append(_on_audio_frame_change)
        _AUDIO_HANDLER_REGISTERED = True
    except Exception:
        pass


def unregister_audio_handlers():
    global _AUDIO_HANDLER_REGISTERED
    try:
        import bpy
        handlers = bpy.app.handlers.frame_change_post
        while _on_audio_frame_change in handlers:
            handlers.remove(_on_audio_frame_change)
    except Exception:
        pass
    _AUDIO_HANDLER_REGISTERED = False


def _public_analysis_receipt(res, audio_path, backend):
    """Strip large NumPy arrays from receipt dict while preserving compact metrics & waveform."""
    out = {k: v for k, v in res.items() if k not in ("bands_matrix", "onset_envelope")}
    out["audio_path"] = str(audio_path)
    out["decoder_backend"] = backend
    return out


def _run_analysis(scene, p):
    raw_path = p.get("audio_path")
    if not raw_path:
        raise ValueError("audio_path is required")
    resolved = require_read_path(raw_path, forbid_symlinks=True)
    sr, mono, backend = decode_audio_mono(resolved)
    fps = float(getattr(scene.render, "fps", 24.0))
    fps_base = float(getattr(scene.render, "fps_base", 1.0))
    res = analyze_audio_spectrum(
        mono,
        sr,
        fps=fps,
        fps_base=fps_base,
        frame_start=int(p.get("frame_start", scene.frame_start)),
        frame_end=p.get("frame_end"),
        bands=int(p.get("bands", 8)),
        f_min=float(p.get("freq_min_hz", 20.0)),
        f_max=float(p.get("freq_max_hz", 16000.0)),
        attack_ms=float(p.get("attack_ms", 15.0)),
        release_ms=float(p.get("release_ms", 120.0)),
        onset_sensitivity=float(p.get("onset_sensitivity", 1.4)),
        min_onset_gap_ms=float(p.get("min_onset_gap_ms", 120.0)),
    )
    return res, resolved, backend


def apply_audio_spectrum_ops(context, operation):
    """Execute ``audio_spectrum_ops`` live."""
    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    bad = validate_allowed_keys(p, AUDIO_SPECTRUM_SCHEMA["properties"].keys(), "audio_spectrum_ops")
    if bad is not None:
        return bad
    op = str(p.get("operation") or "INSPECT").upper()
    scene = context.scene

    if op == "INSPECT":
        raw = scene.get(AUDIO_SPECTRUM_PROP)
        stored = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else None
        return make_measured_receipt(
            "audio_spectrum_ops", op,
            measured={"configured": stored is not None, "profile": stored},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "UNBIND":
        from ...mograph_fields_ops import FIELDS_PROP
        tname = p.get("target_object")
        if tname:
            if tname not in scene.objects:
                return make_error_receipt("audio_spectrum_ops", "NOT_FOUND", f"Target object {tname!r} not found", field="target_object")
            targets = [scene.objects[tname]]
        else:
            targets = list(scene.objects)
        removed_from = []
        removed_curves = 0
        for obj in targets:
            touched = False
            meta = {}
            if AUDIO_SPECTRUM_PROP in obj:
                try:
                    meta = json.loads(obj[AUDIO_SPECTRUM_PROP]) if isinstance(obj[AUDIO_SPECTRUM_PROP], str) else {}
                except Exception:
                    meta = {}
                del obj[AUDIO_SPECTRUM_PROP]
                touched = True
            # Remove every recorded baked F-Curve (location/scale/light.energy/material/custom prop)
            for rec_c in meta.get("baked_curves") or ():
                owner_kind, dp, idx = rec_c[0], rec_c[1], rec_c[2]
                if owner_kind == "OBJECT":
                    removed_curves += remove_fcurve(obj, dp, idx)
                elif owner_kind == "DATA" and getattr(obj, "data", None) is not None:
                    removed_curves += remove_fcurve(obj.data, dp, idx)
                elif owner_kind == "MATERIAL" and getattr(obj.data, "materials", None):
                    mat = obj.data.materials[0]
                    if mat and getattr(mat, "node_tree", None):
                        removed_curves += remove_fcurve(mat.node_tree, dp, idx)
            for fc in list(iter_fcurves(obj)):
                if "angelo_audio_" in fc.data_path:
                    removed_curves += remove_fcurve(obj, fc.data_path, fc.array_index)
                    touched = True
            # Remove AUDIO field entries from FIELDS_PROP
            for holder in (obj, getattr(obj, "data", None)):
                if holder is None or FIELDS_PROP not in holder:
                    continue
                try:
                    flist = json.loads(holder[FIELDS_PROP]) if isinstance(holder[FIELDS_PROP], str) else []
                    kept = [f for f in flist if str(f.get("field_type", "")).upper() != "AUDIO"]
                    if len(kept) != len(flist):
                        holder[FIELDS_PROP] = json.dumps(kept)
                        touched = True
                except Exception:
                    pass
            if touched:
                removed_from.append(obj.name)
        if not tname and AUDIO_SPECTRUM_PROP in scene:
            del scene[AUDIO_SPECTRUM_PROP]
        changed_any = bool(removed_from or removed_curves)
        return make_measured_receipt(
            "audio_spectrum_ops", op,
            measured={"unbound_objects": removed_from, "removed_curves": removed_curves},
            changed=[{"name": n, "type": "OBJECT"} for n in removed_from],
            scene_changed=changed_any, undo_steps=1 if changed_any else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # Validate target requirements BEFORE analyzing or mutating scene!
    if op == "BIND_FIELD":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        if obj is None or obj.type != "MESH":
            return make_error_receipt("audio_spectrum_ops", "MISSING_MESH", "BIND_FIELD requires a target MESH object", field="target_object")
    elif op == "BAKE_FCURVES":
        targets_in = list(p.get("targets") or [])
        if not targets_in:
            tname = p.get("target_object")
            act = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
            if act is None:
                return make_error_receipt("audio_spectrum_ops", "NOT_FOUND", "BAKE_FCURVES requires targets[] or an active target_object", field="targets")
            targets_in = [{"object_name": act.name, "mode": "SCALE_Z", "band_index": int(p.get("band_index", 0)), "base_value": 1.0, "gain": 2.0}]
        for spec in targets_in:
            oname = spec["object_name"]
            obj = scene.objects.get(oname)
            if obj is None:
                return make_error_receipt("audio_spectrum_ops", "NOT_FOUND", f"Target object '{oname}' not found", field="targets")
            mode = str(spec.get("mode") or "SCALE_Z").upper()
            if mode == "LIGHT_ENERGY" and obj.type != "LIGHT":
                return make_error_receipt("audio_spectrum_ops", "VALIDATION", f"LIGHT_ENERGY requires a LIGHT object, got '{oname}' ({obj.type})", field="targets")
            if mode == "EMISSION_STRENGTH":
                mat = obj.data.materials[0] if (obj.data and getattr(obj.data, "materials", None) and len(obj.data.materials)) else None
                bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if (mat and getattr(mat, "node_tree", None)) else None
                if bsdf is None or "Emission Strength" not in bsdf.inputs:
                    return make_error_receipt("audio_spectrum_ops", "VALIDATION", f"EMISSION_STRENGTH requires a Principled BSDF material on '{oname}'", field="targets")
            if mode in {"SCALE_Z", "LOCATION_Z", "CAMERA_SHAKE"}:
                dp_chk = "scale" if mode == "SCALE_Z" else "location"
                if has_drivers_on_path(obj, dp_chk):
                    return make_error_receipt("audio_spectrum_ops", "VALIDATION", f"Target '{oname}.{dp_chk}' is driven by a driver; cannot overwrite", field="targets")

    try:
        res, resolved, backend = _run_analysis(scene, p)
    except Exception as err:
        return make_error_receipt("audio_spectrum_ops", "VALIDATION", str(err), field="audio_path")

    pub = _public_analysis_receipt(res, resolved, backend)
    if op == "ANALYZE":
        return make_measured_receipt(
            "audio_spectrum_ops", op,
            measured=pub,
            next_ops=[{"kind": "audio_spectrum_ops", "operation": "BAKE_FCURVES"}],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    f0 = int(res["frame_start"])
    n_frames = int(res["frame_count"])
    frames = [f0 + i for i in range(n_frames)]
    bands_mat = res["bands_matrix"]
    onset_env = res["onset_envelope"]
    scene[AUDIO_SPECTRUM_PROP] = json.dumps(pub)

    if op == "BIND_FIELD":
        tname = p.get("target_object")
        obj = scene.objects.get(tname) if tname else getattr(context, "active_object", None)
        b_idx = max(0, min(res["band_count"] - 1, int(p.get("band_index", 0))))
        edges = res["band_edges_hz"]
        f_lo, f_hi = edges[b_idx], edges[b_idx + 1]
        field_entry = {
            "name": str(p.get("field_name") or "AudioSpectrum"),
            "field_type": "AUDIO",
            "mix_mode": "ADD",
            "strength": 1.0,
            "audio_path": str(resolved),
            "audio_band_index": b_idx,
            "audio_freq_min_hz": float(f_lo),
            "audio_freq_max_hz": float(f_hi),
            "audio_freq_hz": round(0.5 * (f_lo + f_hi), 2),
            "audio_amp": 1.0,
        }
        from ...mograph_fields_ops import FIELDS_PROP, evaluate_field_stack
        raw_f = obj.data.get(FIELDS_PROP) or obj.get(FIELDS_PROP)
        existing_fields = json.loads(raw_f) if isinstance(raw_f, str) and raw_f.startswith("[") else []
        existing_fields = [f for f in existing_fields if f.get("name") != field_entry["name"]]
        existing_fields.append(field_entry)
        ser_fields = json.dumps(existing_fields)
        obj[FIELDS_PROP] = ser_fields
        obj.data[FIELDS_PROP] = ser_fields
        n_v = len(obj.data.vertices)
        if n_v:
            co = np.empty(n_v * 3, dtype=np.float32)
            obj.data.vertices.foreach_get("co", co)
            mw = np.array(obj.matrix_world, dtype=np.float32)
            wco = co.reshape((n_v, 3)) @ mw[:3, :3].T + mw[:3, 3]
            weights = evaluate_field_stack(wco, existing_fields, frame=f0, context=context, scene=scene, target_name=obj.name)
            attr = obj.data.attributes.get("angelo_field_weight") or obj.data.attributes.new(name="angelo_field_weight", type="FLOAT", domain="POINT")
            attr.data.foreach_set("value", weights)
            vg = obj.vertex_groups.get("AngeloFieldMask") or obj.vertex_groups.new(name="AngeloFieldMask")
            for vid in range(n_v):
                vg.add([vid], float(weights[vid]), "REPLACE")
        prop_name = f"angelo_audio_band_{b_idx:02d}"
        obj[prop_name] = float(bands_mat[0, b_idx])
        dp = f'["{prop_name}"]'
        write_fcurve_samples(
            obj, dp, 0,
            [(fr, float(bands_mat[i, b_idx])) for i, fr in enumerate(frames)],
            interpolation="LINEAR", preserve_outside_range=True, action_name=f"{obj.name}_AudioFFT",
        )
        obj[AUDIO_SPECTRUM_PROP] = json.dumps({
            "band_index": b_idx, "freq_range_hz": [f_lo, f_hi], "property": prop_name,
            "audio_path": str(resolved), "baked_curves": [["OBJECT", dp, 0]],
        })
        _ensure_audio_frame_handler()
        return make_measured_receipt(
            "audio_spectrum_ops", op,
            measured={**pub, "target_object": obj.name, "band_index": b_idx, "freq_range_hz": [f_lo, f_hi], "controller_property": prop_name},
            changed=[{"name": obj.name, "type": "MESH"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BAKE_FCURVES":
        baked = []
        changed = []
        rng = np.random.default_rng(int(p.get("seed", 42)))
        for spec in targets_in:
            oname = spec["object_name"]
            obj = scene.objects[oname]
            mode = str(spec.get("mode") or "SCALE_Z").upper()
            bi = max(0, min(res["band_count"] - 1, int(spec.get("band_index", 0))))
            sig = onset_env if bool(spec.get("use_onset_gate", False)) else bands_mat[:, bi]
            base_v = float(spec.get("base_value", 1.0))
            gain = float(spec.get("gain", 2.0))
            vals = [base_v + gain * float(sig[i]) for i in range(n_frames)]
            baked_curves = []

            if mode == "SCALE_Z":
                write_fcurve_samples(obj, "scale", 2, list(zip(frames, vals)), preserve_outside_range=True, action_name=f"{obj.name}_AudioFFT")
                baked_curves.append(["OBJECT", "scale", 2])
            elif mode == "LOCATION_Z":
                write_fcurve_samples(obj, "location", 2, list(zip(frames, vals)), preserve_outside_range=True, action_name=f"{obj.name}_AudioFFT")
                baked_curves.append(["OBJECT", "location", 2])
            elif mode == "LIGHT_ENERGY":
                write_fcurve_samples(obj.data, "energy", 0, list(zip(frames, [max(0.0, v) for v in vals])), preserve_outside_range=True, action_name=f"{obj.name}_LightAudioFFT")
                baked_curves.append(["DATA", "energy", 0])
            elif mode == "CAMERA_SHAKE":
                # Additive over delta_location so existing hand-made camera location animation is NEVER wiped!
                base_dloc = tuple(obj.delta_location)
                for ax in range(3):
                    jitter = rng.uniform(-1.0, 1.0, size=n_frames) * sig * gain * 0.05
                    write_fcurve_samples(
                        obj, "delta_location", ax,
                        [(fr, base_dloc[ax] + float(jitter[i])) for i, fr in enumerate(frames)],
                        preserve_outside_range=True, action_name=f"{obj.name}_CamAudioShake",
                    )
                    baked_curves.append(["OBJECT", "delta_location", ax])
            elif mode == "EMISSION_STRENGTH":
                mat = obj.data.materials[0]
                bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
                dp = f'nodes["{bsdf.name}"].inputs["Emission Strength"].default_value'
                write_fcurve_samples(mat.node_tree, dp, 0, list(zip(frames, [max(0.0, v) for v in vals])), preserve_outside_range=True, action_name=f"{mat.name}_AudioFFT")
                baked_curves.append(["MATERIAL", dp, 0])
            else:
                pname = str(spec.get("property_name") or f"angelo_audio_band_{bi:02d}")
                obj[pname] = float(vals[0])
                dp = f'["{pname}"]'
                write_fcurve_samples(obj, dp, 0, list(zip(frames, vals)), preserve_outside_range=True, action_name=f"{obj.name}_AudioFFT")
                baked_curves.append(["OBJECT", dp, 0])

            prev_curves = []
            if AUDIO_SPECTRUM_PROP in obj:
                try:
                    prev_curves = json.loads(obj[AUDIO_SPECTRUM_PROP]).get("baked_curves") or []
                except Exception:
                    prev_curves = []
            obj[AUDIO_SPECTRUM_PROP] = json.dumps({
                "mode": mode, "band_index": bi, "frames": [f0, res["frame_end"]],
                "baked_curves": prev_curves + baked_curves,
            })
            baked.append({"object": obj.name, "mode": mode, "band_index": bi, "keys_written": n_frames, "baked_curves": baked_curves})
            changed.append({"name": obj.name, "type": obj.type})

        return make_measured_receipt(
            "audio_spectrum_ops", op,
            measured={**pub, "baked_targets": baked},
            changed=changed,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("audio_spectrum_ops", "UNSUPPORTED_OP", f"Unknown audio_spectrum_ops op: {op}", field="operation")
