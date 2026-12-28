# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Heavy-scene lighting & EEVEE shadow-atlas / Cycles Light Tree guard (NO_NUMPY_OK)."""

from __future__ import annotations

import json
import math

LIGHT_GUARD_BACKUP_PROP = "angelo_light_guard_backup_v1"

# Hard C++ EEVEE Next constants (source/blender/draw/engines/eevee/eevee_defines.hh & eevee_light_shared.hh)
EEVEE_SHADOW_MAX_TILEMAP = 4096
EEVEE_SHADOW_VIEW_MAX = 64
EEVEE_CULLING_MAX_LIGHTS = 65536


def _tilemaps_for_light(light_data) -> int:
    """Exact EEVEE Next shadow tilemap cost per shadow-casting light (matches eevee_light_shared.hh:254-263)."""
    if light_data is None or not getattr(light_data, "use_shadow", True):
        return 0
    ltype = str(getattr(light_data, "type", "POINT") or "POINT").upper()
    if ltype == "POINT":
        return 6  # Full 6-face cubemap
    if ltype == "AREA":
        return 5  # Hemisphere 5-face cubemap in EEVEE Next
    if ltype == "SPOT":
        spot_size = float(getattr(light_data, "spot_size", math.pi * 0.25) or 0.0)
        return 5 if spot_size > (math.pi * 0.5 + 1e-4) else 1
    if ltype == "SUN":
        return 8  # Directional clipmap cascade budget
    return 1


def _count_instanced_lights(scene) -> tuple[int, int]:
    """Return ``(instanced_light_count, instanced_shadow_tilemaps)`` from Collection Instances & Geometry Nodes."""
    instanced = 0
    instanced_tilemaps = 0
    col_stats = {}
    for obj in getattr(scene, "objects", ()):
        inst_col = getattr(obj, "instance_collection", None)
        if getattr(obj, "instance_type", "NONE") == "COLLECTION" and inst_col is not None:
            cname = inst_col.name
            if cname not in col_stats:
                c_lights = [co for co in getattr(inst_col, "all_objects", ()) if co.type == "LIGHT" and co.data is not None]
                col_stats[cname] = (len(c_lights), sum(_tilemaps_for_light(co.data) for co in c_lights))
            instanced += col_stats[cname][0]
            instanced_tilemaps += col_stats[cname][1]
        for mod in getattr(obj, "modifiers", ()):
            if mod.type != "NODES" or getattr(mod, "node_group", None) is None:
                continue
            for node in getattr(mod.node_group, "nodes", ()):
                bl = getattr(node, "bl_idname", "")
                if bl == "GeometryNodeObjectInfo":
                    sock = node.inputs.get("Object")
                    ref = getattr(sock, "default_value", None) if sock is not None else None
                    if ref is not None and getattr(ref, "type", None) == "LIGHT":
                        instanced += 1
                        instanced_tilemaps += _tilemaps_for_light(getattr(ref, "data", None))
                elif bl == "GeometryNodeCollectionInfo":
                    sock = node.inputs.get("Collection")
                    ref = getattr(sock, "default_value", None) if sock is not None else None
                    if ref is not None:
                        for co in getattr(ref, "all_objects", ()):
                            if co.type == "LIGHT" and co.data is not None:
                                instanced += 1
                                instanced_tilemaps += _tilemaps_for_light(co.data)
    return instanced, instanced_tilemaps


def audit_scene_lights(scene) -> dict:
    """Audit direct + instanced lights, EEVEE shadow-atlas pressure, Cycles Light Tree & Light Group VRAM."""
    counts = {"POINT": 0, "SPOT": 0, "AREA": 0, "SUN": 0}
    shadow_counts = {"POINT": 0, "SPOT": 0, "AREA": 0, "SUN": 0}
    total_lights = 0
    shadow_lights = 0
    direct_tilemaps = 0
    no_cutoff = 0

    for obj in getattr(scene, "objects", ()):
        if obj.type != "LIGHT" or obj.data is None:
            continue
        total_lights += 1
        ltype = str(getattr(obj.data, "type", "POINT") or "POINT").upper()
        counts[ltype] = counts.get(ltype, 0) + 1
        if getattr(obj.data, "use_shadow", True):
            shadow_lights += 1
            shadow_counts[ltype] = shadow_counts.get(ltype, 0) + 1
            direct_tilemaps += _tilemaps_for_light(obj.data)
        if ltype != "SUN" and not getattr(obj.data, "use_custom_distance", False):
            no_cutoff += 1

    instanced_lights, instanced_tilemaps = _count_instanced_lights(scene)
    tilemaps = direct_tilemaps + instanced_tilemaps
    eevee = getattr(scene, "eevee", None)
    shadow_pool_str = str(getattr(eevee, "shadow_pool_size", "512") or "512")
    try:
        shadow_pool_mb = int("".join(ch for ch in shadow_pool_str if ch.isdigit()) or "512")
    except ValueError:
        shadow_pool_mb = 512

    cycles = getattr(scene, "cycles", None)
    light_tree_on = bool(getattr(cycles, "use_light_tree", True)) if cycles is not None else True

    vl = scene.view_layers[0] if getattr(scene, "view_layers", None) else None
    lg_count = len(getattr(vl, "lightgroups", ())) if vl is not None else 0
    r = getattr(scene, "render", None)
    rx = int(getattr(r, "resolution_x", 1920) or 1920)
    ry = int(getattr(r, "resolution_y", 1080) or 1080)
    pct = max(1, int(getattr(r, "resolution_percentage", 100) or 100)) / 100.0
    lg_pass_mb = round(lg_count * (rx * pct) * (ry * pct) * 16.0 / (1024.0 * 1024.0), 2)

    tilemap_pct = round(100.0 * tilemaps / float(EEVEE_SHADOW_MAX_TILEMAP), 1)
    warnings = []
    if tilemaps > EEVEE_SHADOW_MAX_TILEMAP:
        warnings.append({
            "code": "LG_SHADOW_TILEMAP_OVERFLOW",
            "severity": "error",
            "msg": f"Shadow tilemaps ({tilemaps}) exceed EEVEE hard limit ({EEVEE_SHADOW_MAX_TILEMAP}); shadows will drop.",
            "fix": {"kind": "vram_relink_ops", "operation": "STABILIZE_LIGHTS", "dry_run": True},
        })
    elif tilemaps > int(EEVEE_SHADOW_MAX_TILEMAP * 0.7):
        warnings.append({
            "code": "LG_SHADOW_TILEMAP_HIGH",
            "severity": "warn",
            "msg": f"Shadow tilemaps at {tilemap_pct}% ({tilemaps}/{EEVEE_SHADOW_MAX_TILEMAP}) of EEVEE atlas capacity.",
            "fix": {"kind": "vram_relink_ops", "operation": "STABILIZE_LIGHTS", "dry_run": True},
        })
    if total_lights >= 32 and not light_tree_on:
        warnings.append({
            "code": "LG_CYCLES_LIGHT_TREE_OFF",
            "severity": "warn",
            "msg": f"Scene has {total_lights} lights with Cycles Light Tree disabled (slow/noisy sampling).",
            "fix": {"kind": "vram_relink_ops", "operation": "STABILIZE_LIGHTS", "dry_run": False},
        })
    if lg_count > 16:
        warnings.append({
            "code": "LG_TOO_MANY_LIGHT_GROUPS",
            "severity": "warn",
            "msg": f"{lg_count} Cycles Light Groups require ~{lg_pass_mb:.0f} MB of RGBA render-pass memory.",
        })
    if total_lights + instanced_lights > EEVEE_CULLING_MAX_LIGHTS:
        warnings.append({
            "code": "LG_EEVEE_LIGHT_COUNT_OVERFLOW",
            "severity": "error",
            "msg": f"Total lights ({total_lights + instanced_lights}) exceed EEVEE limit ({EEVEE_CULLING_MAX_LIGHTS}).",
        })

    return {
        "total_lights": total_lights,
        "instanced_lights": instanced_lights,
        "shadow_casting_lights": shadow_lights,
        "by_type": counts,
        "shadow_by_type": shadow_counts,
        "eevee_shadow_tilemaps": tilemaps,
        "eevee_instanced_shadow_tilemaps": instanced_tilemaps,
        "eevee_shadow_tilemap_limit": EEVEE_SHADOW_MAX_TILEMAP,
        "eevee_shadow_tilemap_pct": tilemap_pct,
        "eevee_shadow_pool_mb": shadow_pool_mb,
        "lights_without_cutoff": no_cutoff,
        "cycles_light_tree": light_tree_on,
        "cycles_light_groups": lg_count,
        "cycles_light_groups_mb": lg_pass_mb,
        "warnings": warnings,
    }


def stabilize_scene_lights(
    scene,
    *,
    max_shadow_lights: int = 64,
    light_distance_m: float = 50.0,
    dry_run: bool = True,
) -> dict:
    """Reversible heavy-lighting stabilizer: shadow triage (safe for shared Light datablocks), distance cutoff & Light Tree."""
    try:
        import bpy

        vl = getattr(getattr(bpy, "context", None), "view_layer", None)
        if vl is not None:
            vl.update()
    except Exception:
        pass
    before = audit_scene_lights(scene)
    cam = getattr(scene, "camera", None)
    cam_loc = cam.matrix_world.translation if cam is not None else None

    scored = []
    for obj in getattr(scene, "objects", ()):
        if obj.type != "LIGHT" or obj.data is None:
            continue
        ltype = str(getattr(obj.data, "type", "POINT") or "POINT").upper()
        energy = abs(float(getattr(obj.data, "energy", 0.0) or 0.0))
        if ltype == "SUN":
            score = 1e12 + energy
            dist = 0.0
        else:
            if cam_loc is not None:
                dvec = obj.matrix_world.translation - cam_loc
                dist = math.sqrt(dvec.x * dvec.x + dvec.y * dvec.y + dvec.z * dvec.z)
            else:
                dist = 1.0
            score = energy / max(1.0, dist * dist)
        scored.append((score, dist, ltype, obj))

    scored.sort(key=lambda item: (-item[0], item[3].name))

    safe_tilemap_budget = int(EEVEE_SHADOW_MAX_TILEMAP * 0.75)
    kept_shadows = 0
    used_tilemaps = 0
    kept_shadow_datablocks = set()
    plan = []
    changed = []

    raw_bk = json.loads(scene.get(LIGHT_GUARD_BACKUP_PROP) or "{}")
    light_bk = raw_bk.setdefault("lights", {})
    detached_bk = raw_bk.setdefault("detached_objects", {})
    cycles_bk = raw_bk.setdefault("cycles", {})

    for _score, dist, ltype, obj in scored:
        ld = obj.data
        wants_shadow = bool(getattr(ld, "use_shadow", True))
        cost = _tilemaps_for_light(ld)
        disable_shadow = False
        if wants_shadow:
            if ltype != "SUN" and (kept_shadows >= max_shadow_lights or used_tilemaps + cost > safe_tilemap_budget):
                disable_shadow = True
            else:
                kept_shadows += 1
                used_tilemaps += cost
                kept_shadow_datablocks.add(ld.name)

        set_cutoff = (
            ltype != "SUN"
            and not bool(getattr(ld, "use_custom_distance", False))
            and float(light_distance_m) > 0.0
            and len(scored) > 16
        )
        if not disable_shadow and not set_cutoff:
            continue

        act = {"light": obj.name, "type": ltype, "distance_m": round(dist, 2)}
        if disable_shadow:
            act["use_shadow"] = False
        if set_cutoff:
            act["cutoff_distance"] = round(float(light_distance_m), 2)
        plan.append(act)

        if not dry_run:
            # If disabling shadow on a light whose datablock is shared with a kept hero light,
            # make this low-priority light single-user so the hero keeps its shadows!
            if disable_shadow and getattr(ld, "users", 1) > 1 and ld.name in kept_shadow_datablocks:
                orig_name = ld.name
                detached_bk.setdefault(obj.name, orig_name)
                ld = ld.copy()
                obj.data = ld
            if ld.name not in light_bk:
                light_bk[ld.name] = {
                    "use_shadow": bool(getattr(ld, "use_shadow", True)),
                    "use_custom_distance": bool(getattr(ld, "use_custom_distance", False)),
                    "cutoff_distance": float(getattr(ld, "cutoff_distance", 40.0)),
                }
            if disable_shadow and hasattr(ld, "use_shadow"):
                ld.use_shadow = False
            if set_cutoff and hasattr(ld, "use_custom_distance"):
                ld.use_custom_distance = True
                if hasattr(ld, "cutoff_distance"):
                    ld.cutoff_distance = float(light_distance_m)
            changed.append(obj.name)

    cycles = getattr(scene, "cycles", None)
    enabled_lt = False
    if cycles is not None and hasattr(cycles, "use_light_tree") and not bool(cycles.use_light_tree) and len(scored) >= 8:
        plan.append({"action": "ENABLE_CYCLES_LIGHT_TREE"})
        enabled_lt = True
        if not dry_run:
            if "use_light_tree" not in cycles_bk:
                cycles_bk["use_light_tree"] = False
            cycles.use_light_tree = True
            changed.append("scene.cycles.use_light_tree")

    if not dry_run and changed:
        scene[LIGHT_GUARD_BACKUP_PROP] = json.dumps(raw_bk, sort_keys=True)

    after = audit_scene_lights(scene) if not dry_run else before
    return {
        "dry_run": dry_run,
        "before": before,
        "after": after,
        "max_shadow_lights": max_shadow_lights,
        "shadows_disabled": sum(1 for x in plan if x.get("use_shadow") is False),
        "cutoffs_applied": sum(1 for x in plan if "cutoff_distance" in x),
        "light_tree_enabled": enabled_lt,
        "plan": plan[:32],
        "changed": changed,
    }


def restore_scene_lights(scene, *, dry_run: bool = True) -> dict:
    """Restore light shadow/cutoff, detached shared datablocks, and Cycles Light Tree recorded by ``stabilize_scene_lights``."""
    import bpy

    raw = scene.get(LIGHT_GUARD_BACKUP_PROP)
    if not isinstance(raw, str) or not raw.startswith("{"):
        return {"restored_lights": 0, "changed": []}
    bk = json.loads(raw)
    light_bk = bk.get("lights") or {}
    detached_bk = bk.get("detached_objects") or {}
    cycles_bk = bk.get("cycles") or {}
    changed = []
    if not dry_run:
        for oname, orig_lname in detached_bk.items():
            obj = bpy.data.objects.get(oname)
            orig_ld = bpy.data.lights.get(orig_lname)
            if obj is not None and orig_ld is not None:
                cur_ld = obj.data
                obj.data = orig_ld
                if cur_ld is not None and cur_ld is not orig_ld and cur_ld.users == 0:
                    try:
                        bpy.data.lights.remove(cur_ld)
                    except Exception:
                        pass
                changed.append(oname)
    for lname, rec in light_bk.items():
        ld = bpy.data.lights.get(lname)
        if ld is None:
            continue
        if not dry_run:
            if "use_shadow" in rec and hasattr(ld, "use_shadow"):
                ld.use_shadow = bool(rec["use_shadow"])
            if "use_custom_distance" in rec and hasattr(ld, "use_custom_distance"):
                ld.use_custom_distance = bool(rec["use_custom_distance"])
            if "cutoff_distance" in rec and hasattr(ld, "cutoff_distance"):
                ld.cutoff_distance = float(rec["cutoff_distance"])
        changed.append(lname)
    cycles = getattr(scene, "cycles", None)
    if cycles is not None and "use_light_tree" in cycles_bk and hasattr(cycles, "use_light_tree"):
        if not dry_run:
            cycles.use_light_tree = bool(cycles_bk["use_light_tree"])
        changed.append("scene.cycles.use_light_tree")
    if not dry_run:
        scene.pop(LIGHT_GUARD_BACKUP_PROP, None)
    return {"restored_lights": len(light_bk) + len(detached_bk), "changed": changed}
