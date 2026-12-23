# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native action kernels ($alias chaining, fail-closed refs/editability) & live commit executor for Jewelry Studio."""

import os
from pathlib import Path

import bpy

from .action_budget import _update_stage
from .program_names import name_created
from .jewelry_build_ops import (
    build_gem_object,
    build_ring_object,
    ensure_alloy_material,
    ensure_gem_material,
    resize_ring_object,
    setup_millimeter_scene,
)
from .jewelry_preflight_ops import (
    export_casting_mesh,
    generate_spec_report,
    run_preflight_or_weight,
    thicken_thin_walls,
)
from .jewelry_setting_ops import apply_setting_operation
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path


def _is_staged(context):
    # Fail-closed: treat any context lacking explicit live-card flag as staged transactional execution.
    if getattr(context, "is_live_card", False):
        return False
    return hasattr(context, "track_id") and hasattr(context, "extras")


def _resolve_ref(context, ref, label, *, required=False):
    if not ref:
        if required:
            raise RefusalError(f"Missing required reference '{label}'", code="VALIDATION")
        return None
    if hasattr(context, "resolve"):
        try:
            obj = context.resolve(ref)
            if obj is not None:
                return obj
        except Exception:
            pass
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    key = ref.lstrip("$") if isinstance(ref, str) else ref
    obj = objs.get(ref) or aliases.get(ref) or aliases.get(key) or context.scene.objects.get(ref)
    if obj is None:
        raise RefusalError(f"{label} reference {ref!r} could not be resolved in scene", code="STALE_DEPENDENCY")
    return obj


def _require_editable(obj, label, *, allow_multi_user=False):
    if obj is None:
        return
    if getattr(obj, "library", None) is not None:
        raise RefusalError(f"{label} '{obj.name}' is linked from a read-only library", code="READ_ONLY")
    if getattr(obj, "override_library", None) is not None and not getattr(obj, "is_editable", True):
        raise RefusalError(f"{label} '{obj.name}' is a non-editable library override", code="READ_ONLY")
    data = getattr(obj, "data", None)
    if data is not None:
        if getattr(data, "library", None) is not None:
            raise RefusalError(f"{label} mesh '{data.name}' is linked from a read-only library", code="READ_ONLY")
        if not allow_multi_user and getattr(data, "users", 1) > 1:
            raise RefusalError(f"{label} mesh '{data.name}' has {data.users} users (multi-user data)", code="READ_ONLY")


def _register_staged_obj(context, obj, alias=None):
    """Register a newly built object on the private stage so Preview, $alias chaining & live_revisions all work."""
    alias_raw = alias.lstrip("$") if isinstance(alias, str) and alias.strip() else None
    if hasattr(context, "add_object"):
        context.add_object(obj, alias_raw)
    alias_str = ("$" + alias_raw) if alias_raw else None
    committed = name_created(context, obj, obj.name, alias_str, bpy.data.objects.get)
    return committed, alias_str


def _queue_live(context, item):
    context.extras.setdefault("v300_jewelry_live", []).append(item)


def apply_jewelry_ring_build(context, operation):
    p = dict(operation["parameters"])
    staged = _is_staged(context)
    op = str(p.get("operation", "BUILD")).upper()

    if op == "RESIZE":
        target = _resolve_ref(context, p.get("target_ring"), "target_ring", required=True)
        _require_editable(target, "target_ring")
        crown_refs = list(p.get("crown_objects") or ())
        crown_objs = [_resolve_ref(context, r, "crown_objects", required=True) for r in crown_refs]
        writable = (set(getattr(context, "aliases", {}).values()) | set(crown_objs)) if staged else None
        _obj, info = resize_ring_object(context.scene, target, p, writable_objs=writable)
        if staged:
            _update_stage(context)
            writes = {}
            ref = p.get("target_ring")
            if isinstance(ref, str) and not ref.startswith("$"):
                writes[ref] = ["object", "mesh", "kind:jewelry_ring_build"]
            for cref in crown_refs:
                if isinstance(cref, str) and not cref.startswith("$") and cref not in writes:
                    writes[cref] = ["object", "transforms", "kind:jewelry_ring_build"]
            return {"resized": True, **({"writes": writes} if writes else {}), **info}
        return {"resized": True, **info}

    obj, info = build_ring_object(
        context.scene, p,
        assign_material_now=(not staged),
        track_id=context.track_id if staged else None,
        link_to_scene=(not staged),
    )
    if staged:
        committed, alias_str = _register_staged_obj(context, obj, p.get("alias"))
        info["object"] = committed
        if alias_str:
            info["alias"] = alias_str
        if p.get("assign_material", True):
            _queue_live(context, {
                "kind": "assign_material", "objects": [committed],
                "alloy": str(p.get("alloy", "GOLD_18K_YELLOW")).upper(),
            })
        if p.get("setup_mm_scene", False):
            _queue_live(context, {"kind": "setup_mm_scene", "params": {}})
        _update_stage(context)
    return {"built": True, **info}


def apply_jewelry_gem_build(context, operation):
    p = dict(operation["parameters"])
    staged = _is_staged(context)
    host_ring = _resolve_ref(context, p.get("host_ring"), "host_ring", required=False)
    gem_o, cut_o, info = build_gem_object(
        context.scene, p,
        host_ring=host_ring,
        assign_material_now=(not staged),
        track_id=context.track_id if staged else None,
        link_to_scene=(not staged),
    )
    if staged:
        g_name, g_alias = _register_staged_obj(context, gem_o, p.get("alias"))
        info["object"] = g_name
        if g_alias:
            info["alias"] = g_alias
        if cut_o is not None:
            c_name, c_alias = _register_staged_obj(context, cut_o, p.get("cutter_alias"))
            info["cutter"] = c_name
            if c_alias:
                info["cutter_alias"] = c_alias
        if p.get("assign_material", True):
            _queue_live(context, {
                "kind": "assign_material", "objects": [g_name],
                "species": str(p.get("species", "DIAMOND")).upper(),
            })
        _update_stage(context)
    return {"built": True, **info}


def apply_jewelry_setting_build(context, operation):
    p = dict(operation["parameters"])
    staged = _is_staged(context)
    op = str(p.get("operation", "PRONG_HEAD")).upper()

    if op == "SETUP_MILLIMETER_SCENE":
        if staged:
            _queue_live(context, {"kind": "setup_mm_scene", "params": p})
            _update_stage(context)
            return {"queued": True, "operation": op, "unit_system": "METRIC", "length_unit": "MILLIMETERS"}
        info = setup_millimeter_scene(context.scene)
        return {"built": True, "operation": op, **info}

    gem_o = _resolve_ref(context, p.get("gem_object"), "gem_object", required=(op == "SEAT_CUT"))
    host_o = _resolve_ref(context, p.get("host_object"), "host_object", required=(op == "SEAT_CUT"))
    curve_o = _resolve_ref(context, p.get("curve_object"), "curve_object", required=False)

    writes = {}
    mutates_host = (op == "SEAT_CUT") or (op == "RING_ENGRAVE" and p.get("apply_boolean", True) and host_o is not None)
    if mutates_host and host_o is not None:
        _require_editable(host_o, "host_object", allow_multi_user=True)
        h_ref = p.get("host_object")
        if isinstance(h_ref, str) and not h_ref.startswith("$"):
            writes[h_ref] = ["object", "modifiers", "kind:jewelry_setting_build"]

    created, info = apply_setting_operation(
        context.scene, p, gem_obj=gem_o, host_obj=host_o, curve_obj=curve_o,
        assign_material_now=(not staged),
        track_id=context.track_id if staged else None,
        link_to_scene=(not staged),
        temp_coll=context.collection if staged else None,
        stage_ctx=context if staged else None,
    )
    if staged:
        committed_names = []
        metal_objs, gem_objs = [], []
        for idx, o in enumerate(created):
            al = p.get("alias") if idx == 0 else None
            cname, calias = _register_staged_obj(context, o, al)
            committed_names.append(cname)
            if idx == 0 and calias:
                info["alias"] = calias
            if o.display_type != "WIRE":
                if o.get("angelo_jewelry_gem_v1"):
                    gem_objs.append(cname)
                else:
                    metal_objs.append(cname)
        if op in ("PRONG_HEAD", "BEZEL_SETTING", "RING_ENGRAVE") and committed_names:
            info["object"] = committed_names[0]
        elif op == "PAVE_CURVE" and committed_names:
            info["created_objects"] = committed_names
            if info.get("shared_prongs"):
                info["shared_prongs"] = next((n for n in committed_names if "SharedProngs" in n), info["shared_prongs"])
            if info.get("cutters"):
                info["cutters"] = next((n for n in committed_names if "Cutters" in n), info["cutters"])
        if metal_objs:
            _queue_live(context, {
                "kind": "assign_material", "objects": metal_objs,
                "alloy": str(p.get("alloy", "GOLD_18K_YELLOW")).upper(),
            })
        if gem_objs:
            _queue_live(context, {
                "kind": "assign_material", "objects": gem_objs,
                "species": str(p.get("gem_species", "DIAMOND")).upper(),
            })
        _update_stage(context)
    return {"built": True, "operation": op, **({"writes": writes} if writes else {}), **info}


def apply_jewelry_preflight(context, operation):
    p = dict(operation["parameters"])
    staged = _is_staged(context)
    op = str(p.get("operation", "PREFLIGHT_CHECK")).upper()
    raw_refs = list(p.get("target_objects") or ())
    targets = [_resolve_ref(context, r, "target_objects", required=True) for r in raw_refs]

    if op == "THICKEN_THIN_WALLS":
        for t in targets:
            _require_editable(t, "target_objects")
        res = thicken_thin_walls(context.scene, targets, min_wall_mm=float(p.get("min_wall_mm", 0.70)))
        writes = {r: ["object", "mesh", "kind:jewelry_preflight"] for r in raw_refs if isinstance(r, str) and not r.startswith("$")}
        if staged:
            _update_stage(context)
        return {"operation": op, **({"writes": writes} if writes else {}), **res}

    if op in ("PREFLIGHT_CHECK", "METAL_WEIGHT"):
        want_hm = bool(p.get("create_heatmap", True)) and op == "PREFLIGHT_CHECK"
        if staged and want_hm and not targets:
            raise RefusalError(
                "PREFLIGHT_CHECK with create_heatmap=True requires explicit target_objects (or set create_heatmap=False)",
                code="VALIDATION",
            )
        if want_hm:
            for t in targets:
                _require_editable(t, "target_objects")
        res = run_preflight_or_weight(
            context.scene, targets or None, alloy=p.get("alloy", "GOLD_18K_YELLOW"),
            min_wall_mm=float(p.get("min_wall_mm", 0.60)),
            overhang_deg=float(p.get("overhang_deg", 45.0)),
            shrinkage_pct=float(p.get("shrinkage_pct", 2.5)),
            create_heatmap=want_hm,
        )
        writes = (
            {r: ["object", "mesh", "kind:jewelry_preflight"] for r in raw_refs if isinstance(r, str) and not r.startswith("$")}
            if want_hm else {}
        )
        if staged:
            _update_stage(context)
        return {"operation": op, **({"writes": writes} if writes else {}), **res}

    if op == "SPEC_REPORT":
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
        res = generate_spec_report(
            context.scene, targets or None, alloy=p.get("alloy", "GOLD_18K_YELLOW"),
            min_wall_mm=float(p.get("min_wall_mm", 0.60)),
            shrinkage_pct=float(p.get("shrinkage_pct", 2.5)),
            output_dir=None if staged else p.get("output_dir"),
            report_title=p.get("report_title", "Jewelry_Spec_Report"),
            report_format=p.get("report_format", "ALL"),
        )
        if staged and p.get("output_dir"):
            _queue_live(context, {
                "kind": "spec_report", "params": p,
                "target_refs": raw_refs, "target_names": [t.name for t in targets],
            })
            _update_stage(context)
        return {"operation": op, **res}

    if op == "EXPORT_CASTING":
        require_write_path(p["filepath"])
        probe = run_preflight_or_weight(context.scene, targets or None, create_heatmap=False)
        if probe["metal_objects"] <= 0:
            raise RefusalError("EXPORT_CASTING found no metal mesh targets to export", code="VALIDATION")
        if staged:
            _queue_live(context, {
                "kind": "export_casting", "params": p,
                "target_refs": raw_refs, "target_names": [t.name for t in targets],
            })
            _update_stage(context)
            return {
                "operation": op, "format": p.get("export_format", "STL"),
                "filepath": p.get("filepath"), "shrinkage_pct": float(p.get("shrinkage_pct", 2.5)),
                "metal_objects": probe["metal_objects"], "queued": True,
            }
        from . import live_windows
        win = live_windows.first(getattr(bpy.context, "window_manager", None))
        rep = export_casting_mesh(
            win, context.scene, targets or None, p["filepath"],
            fmt=p.get("export_format", "STL"), shrinkage_pct=float(p.get("shrinkage_pct", 2.5)),
            boolean_union_metals=bool(p.get("boolean_union_metals", True)),
        )
        return {"operation": op, **rep}

    raise RefusalError(f"Unsupported jewelry_preflight operation: {op!r}", code="VALIDATION")


def execute_jewelry_live_item(live_scene, item, originals, aliases, undo_journal=None):
    """Apply committed live effects (materials, mm units, disk reports/casting exports) with full rollback journaling."""
    kind = item["kind"]

    def _live_targets(refs, names):
        out = []
        for r in (refs or ()):
            key = r.lstrip("$") if isinstance(r, str) else r
            o = originals.get(r) or aliases.get(r) or aliases.get(key) or live_scene.objects.get(r)
            if o is not None and o not in out:
                out.append(o)
        if not out and names:
            for nm in names:
                o = live_scene.objects.get(nm) or bpy.data.objects.get(nm)
                if o is not None and o not in out:
                    out.append(o)
        return out or None

    def _journal_created_files(paths):
        if undo_journal is None or not paths:
            return
        created = [str(p) for p in paths if p]
        def _rb_files(flist=created):
            for fp in flist:
                try:
                    Path(fp).unlink(missing_ok=True)
                except OSError:
                    pass
        undo_journal.append(_rb_files)

    if kind == "assign_material":
        mat = ensure_gem_material(item["species"]) if "species" in item else ensure_alloy_material(item.get("alloy", "GOLD_18K_YELLOW"))
        bound = []
        for nm in item.get("objects") or ():
            o = live_scene.objects.get(nm) or bpy.data.objects.get(nm)
            if o is not None and o.type == "MESH" and o.data is not None:
                if not o.data.materials:
                    o.data.materials.append(mat)
                else:
                    o.data.materials[0] = mat
                bound.append(o.name)
        return {"kind": kind, "material": mat.name, "objects": bound}

    if kind == "setup_mm_scene":
        return {"kind": kind, **setup_millimeter_scene(live_scene, undo_journal=undo_journal)}

    if kind == "spec_report":
        p = item["params"]
        targets = _live_targets(item.get("target_refs"), item.get("target_names"))
        rep = generate_spec_report(
            live_scene, targets, alloy=p.get("alloy", "GOLD_18K_YELLOW"),
            min_wall_mm=float(p.get("min_wall_mm", 0.60)),
            shrinkage_pct=float(p.get("shrinkage_pct", 2.5)),
            output_dir=p.get("output_dir"),
            report_title=p.get("report_title", "Jewelry_Spec_Report"),
            report_format=p.get("report_format", "ALL"),
        )
        _journal_created_files(rep.get("written_files"))
        return {"kind": kind, "written_files": rep.get("written_files", []), "stone_count": rep.get("stone_count", 0)}

    if kind == "export_casting":
        p = item["params"]
        targets = _live_targets(item.get("target_refs"), item.get("target_names"))
        from . import live_windows
        win = live_windows.first(getattr(bpy.context, "window_manager", None))
        existed = Path(p["filepath"]).exists()
        rep = export_casting_mesh(
            win, live_scene, targets, p["filepath"],
            fmt=p.get("export_format", "STL"), shrinkage_pct=float(p.get("shrinkage_pct", 2.5)),
            boolean_union_metals=bool(p.get("boolean_union_metals", True)),
        )
        if not existed:
            _journal_created_files([rep.get("filepath")])
        return {"kind": kind, **rep}

    return {"kind": kind}
