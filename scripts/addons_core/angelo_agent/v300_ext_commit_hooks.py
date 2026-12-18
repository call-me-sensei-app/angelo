# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-commit live hooks for Angelo v3.0.0 Wave 3A (Architect/OpenBIM) & Wave 3B (Pro DCC White-Space)."""

from pathlib import Path

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from .refusal_codes import RefusalError


def _safe_receipt(val):
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, Path):
        return str(val)
    if isinstance(val, dict):
        return {str(k): _safe_receipt(v) for k, v in val.items()}
    if isinstance(val, (list, tuple, set)):
        return [_safe_receipt(v) for v in val]
    name = getattr(val, "name", None)
    if isinstance(name, str):
        return name
    return str(val)


def _record_receipt(receipts, hook_key, payload):
    receipts.setdefault(hook_key, []).append(_safe_receipt(payload))


def _live(originals, aliases, live_scene, ref):
    if not ref:
        return None
    scene_objs = getattr(live_scene, "objects", None)
    data_objs = getattr(getattr(bpy, "data", None), "objects", None)
    return (
        originals.get(ref)
        or aliases.get(ref)
        or (scene_objs.get(ref) if scene_objs is not None else None)
        or (data_objs.get(ref) if data_objs is not None else None)
    )


def _live_in_scene(originals, aliases, live_scene, ref):
    if not ref:
        return None
    scene_objs = getattr(live_scene, "objects", None)
    if scene_objs is None:
        return None
    found = scene_objs.get(ref)
    if found is not None:
        return found
    cand = originals.get(ref) or aliases.get(ref)
    if cand is not None:
        cname = getattr(cand, "name", None)
        if cname:
            return scene_objs.get(cname)
    return None


def apply_ext(stage, live_scene, record_remove_objects, undo_journal=None, commit_receipts=None):
    """Apply queued live post-commit effects for Wave 3A & 3B with full Undo rollback and live receipts."""
    ex = stage.extras
    originals = getattr(stage, "originals", {})
    aliases = getattr(stage.context, "aliases", {})
    receipts = commit_receipts if isinstance(commit_receipts, dict) else {}

    # 3A-1. Parametric BIM builds (Walls, Openings w/ auto-boolean, Slabs, Roofs, Curtain Walls, Stairs)
    if ex.get("v300_arch_builds"):
        from .arch_parametric_ops import materialize_arch_bim_build
        for item in ex["v300_arch_builds"]:
            host = _live(originals, aliases, live_scene, item.get("host_ref"))
            before_m = {m.name for m in host.modifiers} if host is not None else set()
            objs, meta = materialize_arch_bim_build(live_scene, item["params"], host_wall=host)
            record_remove_objects(undo_journal, objs)
            _record_receipt(receipts, "v300_arch_builds", {
                "objects": [o.name for o in (objs or ()) if o is not None],
                "meta": meta,
            })
            if host is not None and undo_journal is not None:
                added_m = [(host.name, m.name) for m in host.modifiers if m.name not in before_m]
                if added_m:
                    def _rb_am(pairs=added_m):
                        for onm, mnm in pairs:
                            o = bpy.data.objects.get(onm)
                            if o is not None and mnm in o.modifiers:
                                o.modifiers.remove(o.modifiers[mnm])
                    undo_journal.append(_rb_am)

    # 3A-2. OpenBIM IFC 4.3 imports
    if ex.get("v300_ifc_imports"):
        from .arch_ifc_ops import materialize_ifc_import
        for parsed in ex["v300_ifc_imports"]:
            created_ifc = materialize_ifc_import(live_scene, parsed)
            record_remove_objects(undo_journal, created_ifc)
            _record_receipt(receipts, "v300_ifc_imports", {
                "objects": [o.name for o in (created_ifc or ()) if o is not None],
            })

    # 3A-3. NOAA Solar Heliodon & Raytraced Daylight/Lux Heatmap (uses own full undo rollback)
    if ex.get("v300_arch_sun"):
        from .arch_sun_ops import execute_arch_sun_study
        for item in ex["v300_arch_sun"]:
            probe = _live(originals, aliases, live_scene, item.get("probe_ref"))
            sun_res = execute_arch_sun_study(live_scene, item["params"], probe_obj=probe, undo_journal=undo_journal)
            _record_receipt(receipts, "v300_arch_sun", sun_res)

    # 3A-4. Live 3D Section Cut + Pochè
    if ex.get("v300_arch_sections"):
        from .arch_drawing_site_ops import materialize_section_cut_poche
        for item in ex["v300_arch_sections"]:
            before_objs = set(live_scene.objects.values() if isinstance(live_scene.objects, dict) else live_scene.objects)
            before_mats = set(bpy.data.materials) if bpy is not None else set()
            raw_targets = item.get("targets")
            scope = str(item.get("scope") or (item.get("params") or {}).get("scope") or "").upper()
            if raw_targets and scope != "ALL":
                tgts = [
                    o for nm in raw_targets
                    if (o := _live_in_scene(originals, aliases, live_scene, nm)) is not None
                ]
                if not tgts:
                    raise RefusalError(
                        f"arch_section_cut: specified target objects not found in live scene: {list(raw_targets)!r}",
                        code="STALE_DEPENDENCY",
                    )
            else:
                scene_iter = live_scene.objects.values() if isinstance(live_scene.objects, dict) else live_scene.objects
                tgts = [o for o in scene_iter if o.type == "MESH"]
            before_m = {o.name: {m.name for m in o.modifiers} for o in tgts}
            sec_res = materialize_section_cut_poche(live_scene, tgts, float(item["params"]["cut_height_m"]))
            added_mods = [(o.name, m.name) for o in tgts for m in o.modifiers if m.name not in before_m[o.name]]
            after_objs = live_scene.objects.values() if isinstance(live_scene.objects, dict) else live_scene.objects
            extra_mats = [m for m in bpy.data.materials if m not in before_mats] if bpy is not None else []
            record_remove_objects(
                undo_journal,
                [o for o in after_objs if o not in before_objs],
                extra_materials=extra_mats,
            )
            _record_receipt(receipts, "v300_arch_sections", sec_res if sec_res is not None else {
                "cut_height_m": float(item["params"]["cut_height_m"]),
                "targets": [o.name for o in tgts],
            })
            if undo_journal is not None and added_mods:
                def _rb_sec(pairs=added_mods):
                    for onm, mnm in pairs:
                        o = bpy.data.objects.get(onm)
                        if o is not None and mnm in o.modifiers:
                            o.modifiers.remove(o.modifiers[mnm])
                undo_journal.append(_rb_sec)

    # 3A-5. GIS Site Context & Calibrated Photometric Luminaires
    if ex.get("v300_arch_site"):
        from .arch_drawing_site_ops import materialize_arch_site_context
        ctrl = getattr(stage.context, "controller", None)
        for p in ex["v300_arch_site"]:
            objs, meta = materialize_arch_site_context(live_scene, p, controller=ctrl)
            record_remove_objects(undo_journal, objs)
            _record_receipt(receipts, "v300_arch_site", {
                "objects": [o.name for o in (objs or ()) if o is not None],
                "meta": meta,
            })

    # 3B-1. MLS-MPM Continuum Sim live mesh materialization
    if ex.get("v300_mpm_builds"):
        from .pro_dcc_ops import materialize_mpm_mesh
        for item in ex["v300_mpm_builds"]:
            mpm_obj = materialize_mpm_mesh(live_scene, item["name"], item["pos"], item["pstrain"], item["material"])
            record_remove_objects(undo_journal, [mpm_obj])
            _record_receipt(receipts, "v300_mpm_builds", {
                "object": mpm_obj.name if mpm_obj is not None else item["name"],
                "material": item.get("material"),
            })

    # 3B-2. Modular Rail Sweep & Frustum Scatter & Digital Asset instantiate
    if ex.get("v300_pro_dcc_live"):
        from .pro_dcc_live import execute_pro_dcc_live_item
        for item in ex["v300_pro_dcc_live"]:
            before_objs = set(live_scene.objects)
            before_ngs = set(bpy.data.node_groups)
            before_mats = set(bpy.data.materials)
            dcc_res = execute_pro_dcc_live_item(live_scene, item, originals, aliases)
            added_objs = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added_objs,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats],
                                  extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            _record_receipt(receipts, "v300_pro_dcc_live", dcc_res if dcc_res is not None else {
                "added": [o.name for o in added_objs],
            })

    # 3B-3. Pro Animation Polish live ops (each op registers its own full rollback in undo_journal)
    if ex.get("v300_anim_polish"):
        from .pro_dcc_anim_ops import execute_anim_polish_live
        for item in ex["v300_anim_polish"]:
            tgt = _live(originals, aliases, live_scene, item.get("target_ref"))
            ap_res = execute_anim_polish_live(live_scene, tgt, item["params"], undo_journal=undo_journal)
            _record_receipt(receipts, "v300_anim_polish", ap_res)

    # 3C. Foliage Studio & Photo-to-Foliage live ops
    if ex.get("v300_foliage_live"):
        from .foliage_program import execute_foliage_live_item
        for item in ex["v300_foliage_live"]:
            before_objs = set(live_scene.objects)
            before_ngs = set(bpy.data.node_groups)
            before_mats = set(bpy.data.materials)
            fol_res = execute_foliage_live_item(live_scene, item, originals, aliases)
            added_objs = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added_objs,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats],
                                  extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            _record_receipt(receipts, "v300_foliage_live", fol_res if fol_res is not None else {
                "added": [o.name for o in added_objs],
            })

    # 3D. Jewelry Studio live ops (OpenPBR materials, mm workspace units, atomic BOM reports & casting STL/3MF exports)
    if ex.get("v300_jewelry_live"):
        from .jewelry_program import execute_jewelry_live_item
        for item in ex["v300_jewelry_live"]:
            before_objs = set(live_scene.objects)
            before_mats = set(bpy.data.materials)
            j_res = None
            try:
                j_res = execute_jewelry_live_item(live_scene, item, originals, aliases, undo_journal=undo_journal)
            finally:
                added_objs = [o for o in live_scene.objects if o not in before_objs]
                record_remove_objects(undo_journal, added_objs,
                                      extra_materials=[m for m in bpy.data.materials if m not in before_mats])
            _record_receipt(receipts, "v300_jewelry_live", j_res if j_res is not None else {
                "added": [o.name for o in added_objs],
            })

    if receipts:
        ex["v300_live_receipts"] = receipts
    return receipts
