# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""On-demand structured diagnostic audits for 1-call ``scene_verify_snapshot`` (Matsuri v3.0.0)."""

import json
from pathlib import Path

VERIFY_AUDIT_KINDS = (
    "PROVENANCE",
    "RIG_BIND",
    "SHAPE_KEYS",
    "FACE_SWEEP",
    "CLOTH_AUDIT",
    "RUNTIME_EVIDENCE",
)


def _audit_provenance(scene, expected_ref=None):
    from . import review_provenance

    prov = review_provenance.capture_scene_provenance(scene)
    out = {
        "ok": True,
        "input_digest": prov["input_digest"],
        "meshes": len(prov["inputs"].get("meshes") or ()),
        "atlases": len(prov["inputs"].get("atlases") or ()),
        "binds": len(prov["inputs"].get("bind") or ()),
        "frame": prov["inputs"].get("frame"),
    }
    if expected_ref:
        ref = str(expected_ref).strip()
        exp_rec = None
        if ref.endswith(".json") and Path(ref).is_file():
            exp_rec = json.loads(Path(ref).read_text(encoding="utf-8"))
        elif ref.endswith(".png") and Path(ref).is_file():
            exp_rec = review_provenance.extract_png_provenance(Path(ref).read_bytes())
        if isinstance(exp_rec, dict) and exp_rec.get("format") == review_provenance.PROVENANCE_FORMAT:
            cmp = review_provenance.verify_provenance(exp_rec, prov)
            out.update(ok=cmp["ok"], stale_fields=cmp["stale_fields"], mismatch_count=len(cmp["mismatches"]))
        else:
            matches = (prov["input_digest"] == ref) or prov["input_digest"].startswith(ref)
            out.update(ok=matches, expected_digest=ref)
    return out


def _audit_rig_bind(scene):
    from . import rig_bind_audit

    arms = [o for o in scene.objects if o.type == "ARMATURE"]
    rows = []
    for arm in arms[:8]:
        try:
            b = rig_bind_audit.read_armature_bind(arm, scene=scene)
            rows.append({
                "armature": arm.name, "bones": b["bones"],
                "structure": b["structure"][:16], "bind": b["bind"][:16],
            })
        except Exception as exc:  # noqa: BLE001
            rows.append({"armature": arm.name, "error": str(exc)})
    return {"ok": all("error" not in r for r in rows), "armature_count": len(arms), "armatures": rows}


def _audit_shape_keys(scene):
    from . import morph_channel_units as mcu
    import numpy as np

    issues = []
    checked = 0
    for obj in scene.objects:
        if obj.type != "MESH" or obj.data is None or not getattr(obj.data, "shape_keys", None):
            continue
        kbs = list(obj.data.shape_keys.key_blocks)
        if len(kbs) < 2:
            continue
        checked += 1
        curves = {kb.name: [float(kb.value)] for kb in kbs[1:] if float(kb.value) != 0.0}
        n_v = len(kbs[0].data)
        deltas = {}
        if n_v:
            base = np.empty(n_v * 3, dtype=np.float32)
            kbs[0].data.foreach_get("co", base)
            b3 = base.reshape(n_v, 3)
            buf = np.empty(n_v * 3, dtype=np.float32)
            for kb in kbs[1:]:
                if len(kb.data) == n_v:
                    kb.data.foreach_get("co", buf)
                    deltas[kb.name] = buf.reshape(n_v, 3) - b3
        res = mcu.audit_morph_channel_ranges(curves, morph_deltas=deltas or None)
        for iss in res["issues"]:
            issues.append(dict(iss, object=obj.name))
    return {"ok": len(issues) == 0, "meshes_checked": checked, "issue_count": len(issues), "issues": issues[:16]}


def _audit_face_sweep(scene):
    import numpy as np
    from . import face_rig_facts

    heads = [
        o for o in scene.objects
        if o.type == "MESH" and o.data is not None and getattr(o.data, "shape_keys", None)
        and len(o.data.shape_keys.key_blocks) > 1
    ]
    reports = []
    for head in heads[:4]:
        try:
            me = head.data
            me.calc_loop_triangles()
            nv, nt = len(me.vertices), len(me.loop_triangles)
            kbs = list(me.shape_keys.key_blocks)
            base = np.empty(nv * 3, dtype=np.float32)
            kbs[0].data.foreach_get("co", base)
            b3 = base.reshape(nv, 3).astype(np.float64)
            t_buf = np.empty(nt * 3, dtype=np.int32)
            me.loop_triangles.foreach_get("vertices", t_buf)
            tris = t_buf.reshape(nt, 3)
            shapes = {}
            buf = np.empty(nv * 3, dtype=np.float32)
            for kb in kbs[1:]:
                if len(kb.data) == nv:
                    kb.data.foreach_get("co", buf)
                    shapes[kb.name] = buf.reshape(nv, 3).astype(np.float64) - b3
            rep = face_rig_facts.sweep_motion(b3, tris, shapes, landmarks=None)
            reports.append({
                "object": head.name, "ok": rep.get("ok", True),
                "poses_tested": rep.get("poses_tested", 0),
                "issue_count": len(rep.get("issues") or ()),
                "issues": (rep.get("issues") or ())[:6],
            })
        except Exception as exc:  # noqa: BLE001
            reports.append({"object": head.name, "ok": False, "error": str(exc)})
    return {"ok": all(r.get("ok", True) for r in reports), "heads": reports}


def _audit_cloth(scene):
    from .garment_pattern_editor_audit import extra_cloth_diagnosis
    from .garment_pattern_templates import validate_pattern_graph_structure

    garments = [
        o for o in scene.objects
        if o.type == "MESH" and o.data is not None and (
            "angelo_pattern_graph" in o.data or "Paper_mm" in o.data.uv_layers
        )
    ]
    rows = []
    for g in garments[:6]:
        entry = {"object": g.name, "ok": True}
        if "angelo_pattern_graph" in g.data:
            try:
                pg = json.loads(str(g.data["angelo_pattern_graph"]))
                val = validate_pattern_graph_structure(pg)
                entry["pattern_valid"] = val["valid"]
                entry["pattern_warnings"] = len(val["warnings"])
                if not val["valid"]:
                    entry["ok"] = False
            except Exception as exc:  # noqa: BLE001
                entry["pattern_error"] = str(exc)
        extra = extra_cloth_diagnosis(g)
        dc = extra.get("display_crossings")
        if dc is not None:
            entry["display_crossings"] = int(dc.get("crossing_count", 0))
            if entry["display_crossings"] > 0:
                entry["ok"] = False
        kc = extra.get("kes_check")
        if kc is not None:
            entry["kes_ok"] = bool(kc.get("ok", True))
            if not entry["kes_ok"]:
                entry["ok"] = False
        rows.append(entry)
    return {"ok": all(r["ok"] for r in rows), "garments": rows}


def _audit_runtime_evidence(scene, expected_ref=None):
    from . import engine_runtime_evidence as ere

    raw = scene.get("angelo_runtime_evidence") if hasattr(scene, "get") else None
    if not raw and expected_ref and Path(str(expected_ref)).is_file():
        raw = Path(str(expected_ref)).read_text(encoding="utf-8")
    if not raw:
        return {"ok": True, "present": False, "issues": []}
    rec = json.loads(str(raw)) if isinstance(raw, str) else raw
    ver = ere.verify_runtime_evidence(rec, require_device_measurement=False)
    return {"ok": ver["ok"], "present": True, "issues": ver["issues"]}


def run_requested_audits(scene, params):
    """Run any Matsuri diagnostic audits requested in ``params['audits']``."""
    req = [str(a).upper() for a in (params.get("audits") or ())]
    if not req:
        return None
    exp_prov = params.get("expected_provenance")
    out = {}
    for kind in req:
        if kind == "PROVENANCE":
            out["provenance"] = _audit_provenance(scene, expected_ref=exp_prov)
        elif kind == "RIG_BIND":
            out["rig_bind"] = _audit_rig_bind(scene)
        elif kind == "SHAPE_KEYS":
            out["shape_keys"] = _audit_shape_keys(scene)
        elif kind == "FACE_SWEEP":
            out["face_sweep"] = _audit_face_sweep(scene)
        elif kind == "CLOTH_AUDIT":
            out["cloth_audit"] = _audit_cloth(scene)
        elif kind == "RUNTIME_EVIDENCE":
            out["runtime_evidence"] = _audit_runtime_evidence(scene, expected_ref=exp_prov)
    return out
