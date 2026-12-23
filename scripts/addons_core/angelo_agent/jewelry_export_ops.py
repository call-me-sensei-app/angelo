# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic BOM/Spec reports (JSON/CSV/Markdown) and shrinkage-compensated casting STL/3MF export for Jewelry Studio."""

import csv
import io
import json
import os
import struct
import tempfile

import bmesh
import bpy
from mathutils import Vector

from .extra_exports_3mf import export_3mf
from .jewelry_math import shrinkage_linear_scale
from .jewelry_spec import ALLOY_SPECS, JEWELRY_GEM_PROP, JEWELRY_RING_PROP
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path, safe_filename


def _atomic_write_text(dest_path, text):
    """Validate final destination path against symlinks/confinement and write atomically."""
    safe_dest = require_write_path(dest_path)
    safe_dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo-tmp-", dir=str(safe_dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        from . import shared_replace
        shared_replace.replace(tmp_name, safe_dest)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(safe_dest)


def generate_spec_report(scene, target_objs=None, alloy="GOLD_18K_YELLOW", min_wall_mm=0.60, shrinkage_pct=2.5,
                         output_dir=None, report_title="Jewelry_Spec_Report", report_format="ALL"):
    """Build a complete Jewelry Spec / BOM report (JSON, CSV, Markdown) with atomic symlink-safe file output."""
    from .jewelry_preflight_ops import run_preflight_or_weight

    summary = run_preflight_or_weight(
        scene, target_objs, alloy=alloy, min_wall_mm=min_wall_mm,
        shrinkage_pct=shrinkage_pct, create_heatmap=False,
    )
    rings, stones = [], []
    for o in scene.objects:
        if o.type != "MESH" or o.hide_viewport:
            continue
        if isinstance(o.get(JEWELRY_RING_PROP), str):
            try:
                rings.append({"object": o.name, **json.loads(o[JEWELRY_RING_PROP])})
            except ValueError:
                pass
        if isinstance(o.get(JEWELRY_GEM_PROP), str):
            try:
                stones.append({"object": o.name, **json.loads(o[JEWELRY_GEM_PROP])})
            except ValueError:
                pass

    total_ct = round(sum(float(s.get("carat", 0.0)) for s in stones), 4)
    report = {
        "title": report_title, "rings": rings, "stone_count": len(stones),
        "total_carat": total_ct, "stones": stones, "metal_summary": summary,
    }

    written_files = []
    if output_dir:
        out_root = require_write_path(output_dir)
        out_root.mkdir(parents=True, exist_ok=True)
        stem = safe_filename(report_title or "Jewelry_Spec_Report")
        fmt = str(report_format or "ALL").upper()

        if fmt in ("JSON", "ALL"):
            written_files.append(_atomic_write_text(out_root / f"{stem}.json", json.dumps(report, indent=2)))
        if fmt in ("CSV", "ALL"):
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["Category", "Name", "Spec", "Dimensions_mm", "Carat_or_Vol", "Weight_g", "Status"])
            for s in stones:
                w.writerow(["Gemstone", s["object"], f"{s.get('species')} {s.get('cut')}",
                            f"{s.get('width_mm')} x {s.get('length_mm')} x {s.get('depth_mm')}",
                            f"{s.get('carat')} ct", "", "Calibrated"])
            for a in summary["audits"]:
                ak = a.get("assigned_alloy") or summary["alloy"]
                w.writerow(["Metal", a["object"], ak, f"min_wall={a['min_wall_mm']} mm",
                            f"{a['volume_mm3']} mm3", f"{a['weights_g'].get(ak, 0.0)} g",
                            "PASS" if a["castable"] else "; ".join(a["issues"])])
            written_files.append(_atomic_write_text(out_root / f"{stem}.csv", buf.getvalue()))
        if fmt in ("MARKDOWN", "ALL"):
            lines = [
                f"# {report_title}", "", "## Metal & Casting Summary",
                f"- **Total Metal Volume**: {summary['total_volume_mm3']} mm³ "
                f"(Wax/Resin w/ {summary['shrinkage_pct']}% shrinkage: {summary['wax_print_volume_mm3']} mm³)",
                f"- **Castability Preflight**: {'PASS' if summary['all_castable'] else 'REVIEW REQUIRED'}",
            ]
            if summary.get("by_assigned_alloy_g"):
                lines.append("- **By Assigned Component Alloy**: " + ", ".join(f"{k}: {v} g" for k, v in summary["by_assigned_alloy_g"].items()))
            lines.extend(["", "| Alloy | Estimated Weight (g) |", "| --- | ---: |"])
            for k in ("GOLD_18K_YELLOW", "GOLD_18K_ROSE", "GOLD_18K_WHITE", "GOLD_14K_YELLOW", "PLATINUM_950", "PLATINUM_950_RU", "SILVER_925", "CASTABLE_WAX"):
                if k in summary["weights_g"]:
                    lines.append(f"| {ALLOY_SPECS[k]['label']} | {summary['weights_g'][k]:.3f} |")
            if stones:
                lines.extend(["", f"## Stone Schedule ({len(stones)} stones, {total_ct:.3f} ct total)", "",
                              "| Object | Species | Cut | Size (mm) | Carat |", "| --- | --- | --- | --- | ---: |"])
                for s in stones:
                    lines.append(f"| {s['object']} | {s.get('species')} | {s.get('cut')} | "
                                 f"{s.get('width_mm')} x {s.get('length_mm')} x {s.get('depth_mm')} | {s.get('carat')} |")
            written_files.append(_atomic_write_text(out_root / f"{stem}.md", "\n".join(lines) + "\n"))

    report["written_files"] = written_files
    return report


def _write_binary_stl_mm(scene, objs, filepath, shrinkage_pct=0.0):
    """Write atomic verified IEEE-754 binary millimeter STL with exact ``1/(1-s)`` casting shrinkage."""
    from .jewelry_preflight_ops import _eval_world_bmesh, _scene_mm_per_bu

    out_p = require_write_path(filepath)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    mm_scale = _scene_mm_per_bu(scene) * shrinkage_linear_scale(shrinkage_pct)
    tris = []
    for o in objs:
        bm = _eval_world_bmesh(scene, o)
        try:
            for f in bm.faces:
                if len(f.verts) != 3:
                    continue
                p0, p1, p2 = (v.co * mm_scale for v in f.verts)
                n = (p1 - p0).cross(p2 - p0)
                if n.length > 1e-12:
                    n.normalize()
                else:
                    n = Vector((0.0, 0.0, 1.0))
                tris.append((n, p0, p1, p2))
        finally:
            bm.free()

    header = f"Angelo v3.0.0 mm STL shrinkage={shrinkage_pct:.2f}%".encode("ascii", errors="ignore")[:80].ljust(80, b" ")
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo-stl-", dir=str(out_p.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(header)
            fh.write(struct.pack("<I", len(tris)))
            for n, p0, p1, p2 in tris:
                fh.write(struct.pack("<12fH", n.x, n.y, n.z, p0.x, p0.y, p0.z, p1.x, p1.y, p1.z, p2.x, p2.y, p2.z, 0))
        from . import shared_replace
        shared_replace.replace(tmp_name, out_p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    sz = out_p.stat().st_size
    if sz != 84 + 50 * len(tris):
        raise RefusalError("Binary STL size verification mismatch", code="INTERNAL_ERROR")
    return {"format": "STL", "filepath": str(out_p), "triangles": len(tris), "bytes": sz, "shrinkage_pct": float(shrinkage_pct), "verified": True}


def export_casting_mesh(window, scene, target_objs, filepath, fmt="STL", shrinkage_pct=2.5, boolean_union_metals=False):
    """Export shrinkage-compensated millimeter STL or 3MF ready for wax/resin 3D printing & investment casting."""
    from .jewelry_preflight_ops import _scene_depsgraph, _select_metal_and_gem_objects

    metals, _ = _select_metal_and_gem_objects(scene, target_objs)
    if not metals:
        raise RefusalError("No metal mesh objects found for casting export.", code="VALIDATION")
    out_p = require_write_path(filepath)
    fmt_u = str(fmt or "STL").upper()

    export_objs = metals
    tmp_union = None
    tmp_mesh = None
    if boolean_union_metals and len(metals) > 1:
        try:
            dg = _scene_depsgraph(scene)
            bms = []
            for o in metals:
                ev = o.evaluated_get(dg)
                raw = ev.to_mesh()
                bm_p = bmesh.new()
                bm_p.from_mesh(raw)
                bm_p.transform(o.matrix_world)
                ev.to_mesh_clear()
                bms.append(bm_p)
            from .jewelry_setting_ops import _boolean_union_shells
            try:
                tmp_mesh = _boolean_union_shells(scene, bms, "_Angelo_CastUnion")
                tmp_union = bpy.data.objects.new("_Angelo_CastUnion", tmp_mesh)
                scene.collection.objects.link(tmp_union)
                export_objs = [tmp_union]
            finally:
                for bm_p in bms:
                    bm_p.free()
        except Exception:
            export_objs = metals

    try:
        if fmt_u in {"STEP", "IGES", "3DM"}:
            from .cad_step_iges_writer import export_object_cad
            lin_scale = shrinkage_linear_scale(shrinkage_pct) * 1000.0
            rep = export_object_cad(export_objs[0], str(out_p), fmt=fmt_u, units_scale=lin_scale, scene=scene)
            rep["filepath"] = str(out_p)
            rep["shrinkage_pct"] = float(shrinkage_pct)
            return rep
        if fmt_u == "3MF":
            lin_scale = shrinkage_linear_scale(shrinkage_pct)
            rep = export_3mf(
                window, str(out_p), unit="millimeter", selection_only=False,
                apply_modifiers=True, export_vertex_colors=False, global_scale=lin_scale,
                objects=export_objs, scene=scene,
            )
            rep["filepath"] = str(out_p)
            rep["shrinkage_pct"] = float(shrinkage_pct)
            return rep
        return _write_binary_stl_mm(scene, export_objs, str(out_p), shrinkage_pct=shrinkage_pct)
    finally:
        if tmp_union is not None:
            if tmp_union.name in scene.collection.objects:
                scene.collection.objects.unlink(tmp_union)
            from . import program_commit_scope
            if program_commit_scope.active() is None:
                bpy.data.objects.remove(tmp_union, do_unlink=True)
                if tmp_mesh is not None and tmp_mesh.users == 0:
                    bpy.data.meshes.remove(tmp_mesh)
