# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime kernels & Undoable operators for Angelo v4.1.0 Stylized Hair Artist Ergonomics.

Provides live cross-platform (macOS, Windows, Linux) workflows hosted inside Stylized Hair:
* Soft-falloff Drawing Panel lattice shaping (green control points + yellow reach ring).
* Multi-island Panel Marker strand painting (root-to-tip strokes, closed outline + interior
  right-click fill, split-on-gap Ctrl-eraser, live island-aware X-symmetry, rainbow per-lock
  ID colors, Trunk/Branch/Twig tree hierarchy).
* Compiling painted panel strands across all shaped panels into clean thickened hair locks
  with Strip UVs, LOCK_ID display colors, and canonical ``angelo_hair_spec_json`` writeback.
* Owner-scoped 3D Hair Reference Sketching (thin white non-renderable planning lines).
* Preflighted, bounded Hair/Tail Sub-Assembly Migration (5 procedural starter cards or
  ``.blend`` file import with tracked datablocks and truthful ``hair_refit_avatar`` reporting).
* Optional centered Head Proxy alignment sphere with true shaped-surface patch overlap metric.
"""

import hashlib
import json
import re

import bpy
from mathutils import Vector

from . import (
    hair_panel_workflow_math as pmath,
    hair_sculpt_core as core,
    hair_sculpt_extrude as extrude,
    hair_sculpt_ops as hops,
)
from .hair_sculpt_spec import (
    LAYER_TAG,
    PANEL_META_PROP,
    PANEL_TAG,
    SCALP_REF_PROP,
    WALL_TAG,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, plural_, rpt_
from .v300_path_guard import require_read_path

_LAST_RECEIPT = {}
_ALLOWED_PANEL_COMMIT_PROPS = frozenset({PANEL_META_PROP, pmath.PANEL_STRANDS_PROP})
_HAIR_DONOR_NAME_RE = re.compile(
    r"(?:^|[_.\-\s])(hair|tail|tails|bangs|braid|braids|ahoge|ponytail|twintail|twintails|lock|locks|fringe|bun|updo)(?:$|[_.\-\s0-9])",
    re.IGNORECASE,
)
_MAX_MIGRATE_OBJECTS = 32
_MAX_MIGRATE_VERTS = 250000

_PROXY_VERDICT_LABELS = {
    "MATCHED": n_("Matched"),
    "CLOSE": n_("Close fit"),
    "CENTER_X": n_("Center head on X=0"),
    "SCALE_UP": n_("Scale proxy up"),
    "SCALE_DOWN": n_("Scale proxy down"),
    "SHIFT_UP": n_("Shift proxy up"),
    "SHIFT_DOWN": n_("Shift proxy down"),
    "NO_VERTICES": n_("No head vertices"),
}


def last_receipt():
    return dict(_LAST_RECEIPT)


def _set_receipt(payload):
    _LAST_RECEIPT.clear()
    _LAST_RECEIPT.update(payload)


def _require_editable_panel(panel_obj, op_label="PANEL_EDIT"):
    if panel_obj is None or panel_obj.type != "MESH" or panel_obj.data is None or not panel_obj.get(PANEL_TAG):
        raise RefusalError(f"{op_label} requires a Hair Drawing Panel mesh", code="VALIDATION")
    if (
        panel_obj.library is not None
        or getattr(panel_obj, "override_library", None) is not None
        or panel_obj.data.library is not None
        or getattr(panel_obj.data, "override_library", None) is not None
    ):
        raise RefusalError(
            f"{op_label}: cannot edit linked or library-overridden panel '{panel_obj.name}'",
            code="UNSUPPORTED",
        )
    if getattr(panel_obj, "mode", "OBJECT") == "EDIT" or getattr(panel_obj.data, "is_editmode", False):
        raise RefusalError(
            f"{op_label}: exit Edit Mode on '{panel_obj.name}' before applying panel edits",
            code="UNSUPPORTED",
        )


def commit_v410_hair_panel_effects(
    stage, live_scene, resolve_live, resolve_staged, field_journal, undo_journal, keep_roots,
):
    """Authorized, pre-journaled commit hook for staged hair-panel property edits & scoped sketch clears.

    Mesh coordinate swaps for ``SHAPE_POINTS`` run through Angelo's native copy-on-write
    ``DATA_SWAP_RESOURCES`` transfer in ``program_commit.py`` (via ``writes={panel: ['mesh']}``),
    guaranteeing full shared-mesh isolation and commit-fidelity verification.
    """
    admitted_writes = set((getattr(stage, "binding", None) or {}).get("writes") or ())
    commits = (getattr(stage, "extras", None) or {}).get("v330_hair_panel_commits") or ()
    mutated = False

    # Phase 1: Validate every entry BEFORE touching any live object
    validated = []
    for ent in commits:
        handle = ent.get("target")
        if isinstance(handle, str) and handle.startswith("$"):
            # Newly created $alias object already carries its final staged mesh & custom properties.
            continue
        if handle not in admitted_writes:
            raise RefusalError(
                f"stylized_hair_panel commit refused: '{handle}' is not admitted in write_set",
                code="VALIDATION",
            )
        live_obj = resolve_live(stage, live_scene, handle)
        staged_obj = resolve_staged(stage, handle)
        if live_obj is None:
            raise RefusalError(f"stylized_hair_panel commit target '{handle}' no longer exists", code="STALE_DEPENDENCY")
        if live_obj is staged_obj:
            continue
        if live_obj.library is not None or getattr(live_obj, "override_library", None) is not None:
            raise RefusalError(f"Cannot commit properties onto linked/overridden '{live_obj.name}'", code="UNSUPPORTED")
        props = {
            k: v for k, v in (ent.get("props") or {}).items()
            if k in _ALLOWED_PANEL_COMMIT_PROPS
        }
        validated.append((live_obj, props))

    # Phase 2: Pre-journal ALL before-images before writing a single live property
    for live_obj, props in validated:
        for key in props:
            had = key in live_obj
            prev = live_obj.get(key)

            def _rb_prop(o=live_obj, k=key, h=had, p=prev):
                if h:
                    o[k] = p
                elif k in o:
                    del o[k]

            undo_journal.append(_rb_prop)

    # Phase 3: Apply validated allowlisted properties
    for live_obj, props in validated:
        for key, val in props.items():
            live_obj[key] = val
            mutated = True
        live_obj.update_tag()

    # Phase 4: Scoped staged sketch clears (unlink from live collections with exact rollback)
    deletes = (getattr(stage, "extras", None) or {}).get("v330_hair_panel_deletes") or ()
    for item in deletes:
        uid = item.get("session_uid")
        obj = next(
            (o for o in (live_scene.objects if live_scene is not None else ()) if int(o.session_uid) == int(uid)),
            None,
        ) if uid is not None else None
        if obj is None or not obj.get(pmath.SKETCH_TAG):
            continue
        if obj.library is not None or getattr(obj, "override_library", None) is not None:
            continue
        cols = list(getattr(obj, "users_collection", ()))
        if not cols:
            continue

        def _rb_relink(o=obj, orig_cols=cols):
            for c in orig_cols:
                if o.name not in c.objects:
                    c.objects.link(o)

        undo_journal.append(_rb_relink)
        for c in cols:
            if o_in := (obj.name in c.objects):
                c.objects.unlink(obj)
                mutated = True
    return mutated


def _read_panel_meta(panel_obj):
    raw = panel_obj.get(PANEL_META_PROP)
    if isinstance(raw, str) and raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except (ValueError, TypeError):
            pass
    return {}


def _write_panel_meta(panel_obj, meta):
    panel_obj[PANEL_META_PROP] = json.dumps(meta, sort_keys=True)


def infer_panel_grid_dims(panel_obj):
    """Infer ``(su, sv)`` grid dimensions for a Drawing Panel mesh."""
    meta = _read_panel_meta(panel_obj)
    if "segments_u" in meta and "segments_v" in meta:
        return int(meta["segments_u"]), int(meta["segments_v"])
    n_v = len(panel_obj.data.vertices)
    if n_v in (99, 198):  # Default 8x10 panel (1 or 2 islands)
        return 8, 10
    best = (max(1, n_v - 1), 1)
    for nu in range(3, int(n_v ** 0.5) + 2):
        if n_v % nu == 0:
            nv = n_v // nu
            if nv >= 3:
                best = (nu - 1, nv - 1)
    return best


def read_panel_islands(panel_obj):
    """Read all structured world-space grid islands on a Drawing Panel (supports 2-island ``SIDE_LOCKS``)."""
    meta = _read_panel_meta(panel_obj)
    su, sv = infer_panel_grid_dims(panel_obj)
    mw = panel_obj.matrix_world
    world_verts = [tuple(mw @ v.co) for v in panel_obj.data.vertices]
    islands = pmath.reshape_panel_islands(world_verts, su, sv, islands_meta=meta.get("islands"))
    return islands, su, sv


def read_panel_world_grid(panel_obj, island=0):
    """Read a Drawing Panel's structured world-space grid ``(grid, su, sv)`` for ``island``."""
    islands, su, sv = read_panel_islands(panel_obj)
    idx = max(0, min(len(islands) - 1, int(island)))
    return islands[idx]["grid"], su, sv


def read_panel_strands_checked(panel_obj):
    """Return ``(canvas, valid, error_msg)`` without silently swallowing corrupted strand JSON."""
    raw = panel_obj.get(pmath.PANEL_STRANDS_PROP)
    if raw is None or raw == "":
        return pmath.empty_strand_canvas(), True, ""
    if not isinstance(raw, str):
        return pmath.empty_strand_canvas(), False, iface_("Expected JSON string in {prop}", prop=pmath.PANEL_STRANDS_PROP)
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError) as err:
        return pmath.empty_strand_canvas(), False, iface_("Malformed strand canvas JSON: {err}", err=err)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("strands"), list):
        return pmath.empty_strand_canvas(), False, iface_("Strand canvas JSON must be an object with a 'strands' list")
    return parsed, True, ""


def read_panel_strands(panel_obj):
    canvas, _valid, _err = read_panel_strands_checked(panel_obj)
    return canvas


def write_panel_strands(panel_obj, canvas):
    panel_obj[pmath.PANEL_STRANDS_PROP] = json.dumps(canvas, sort_keys=True)


def resolve_panel_owner_head(context, panel_obj):
    """Resolve a Drawing Panel's canonical owner head object (parent → SCALP_REF_PROP → meta['head'])."""
    if panel_obj is None:
        return None
    if panel_obj.parent is not None and panel_obj.parent.type == "MESH":
        return panel_obj.parent
    head_name = str(panel_obj.get(SCALP_REF_PROP) or _read_panel_meta(panel_obj).get("head") or "").strip()
    if head_name:
        scn = getattr(context, "scene", None)
        found = scn.objects.get(head_name) if (scn is not None and hasattr(scn, "objects")) else None
        if found is None:
            found = bpy.data.objects.get(head_name)
        if found is not None and found.type == "MESH":
            return found
    return None


def create_panel_for_head(
    context, head_obj, *, preset="FRONT_BANGS", side="BOTH", clearance_mm=6.0,
    width=0.22, length=0.26, arch=0.22, segments_u=8, segments_v=10,
    name="", collection=None, track_id=None,
):
    """Create a Drawing Panel mesh with persisted island metadata & empty strand canvas."""
    col = collection or hops._home_collection(context, head_obj)
    depsgraph = context.evaluated_depsgraph_get() if (head_obj is not None and not bpy.app.background) else None
    panel_name = name or hops._unique_name(bpy.data.objects, f"HairPanel_{preset.title().replace('_', '')}")
    panel_obj = core.build_panel_object(
        panel_name, preset, head_obj=head_obj, side=side, clearance_mm=clearance_mm,
        width=width, length=length, arch=arch, segments_u=segments_u, segments_v=segments_v,
        track_id=track_id, depsgraph=depsgraph,
    )
    write_panel_strands(panel_obj, pmath.empty_strand_canvas())
    if col is not None and panel_obj.name not in col.objects:
        col.objects.link(panel_obj)
    return panel_obj


def shape_panel_soft(
    panel_obj, head_obj=None, *, vertex_index=None, anchor_xyz=None,
    delta_xyz=(0.0, -0.01, 0.0), soft_radius_m=0.055, mirror_x=True,
    clearance_mm=3.5, depsgraph=None, bvh=None, ref_center=None,
):
    """Pull Drawing Panel control points with smooth soft falloff, head-local X-symmetry, and brush-local BVH clearance."""
    _require_editable_panel(panel_obj, "shape_panel_soft")
    mw = panel_obj.matrix_world
    mw_inv = mw.inverted()
    world_verts = [tuple(mw @ v.co) for v in panel_obj.data.vertices]
    if not world_verts:
        raise RefusalError("Drawing Panel mesh has no vertices", code="VALIDATION")

    if anchor_xyz is not None:
        anchor = tuple(float(c) for c in anchor_xyz)
    elif vertex_index is not None:
        idx = int(vertex_index)
        if idx < 0 or idx >= len(world_verts):
            raise RefusalError(
                f"vertex_index {idx} is out of range for '{panel_obj.name}' (0..{len(world_verts) - 1})",
                code="VALIDATION",
            )
        anchor = world_verts[idx]
    else:
        anchor = world_verts[len(world_verts) // 2]

    ref_c = ref_center
    if ref_c is None and head_obj is not None:
        ref_c = core.head_world_center(head_obj, depsgraph=depsgraph)
    sym_origin = ref_c if ref_c is not None else tuple(mw.translation)
    sym_axis = (1.0, 0.0, 0.0)
    if head_obj is not None:
        hx = head_obj.matrix_world.to_3x3().col[0]
        if hx.length > 1e-6:
            sym_axis = tuple(hx.normalized())
    new_world, _raw_moved, affected = pmath.soft_falloff_displace(
        world_verts, anchor, delta_xyz, soft_radius_m=soft_radius_m,
        mirror_x=mirror_x, mirror_origin=sym_origin, mirror_axis=sym_axis,
    )

    # Apply scalp clearance strictly to vertices displaced by this brush (never disturb untouched vertices!)
    if affected and float(clearance_mm) > 0.0:
        use_bvh = bvh
        if use_bvh is None and head_obj is not None:
            use_bvh = core.build_world_bvh(head_obj, depsgraph=depsgraph)
        if use_bvh is not None:
            moved_pts = [new_world[i] for i in affected]
            cleared = core.project_points_to_bvh(
                moved_pts, use_bvh, clearance_m=float(clearance_mm) * 0.001, ref_center=ref_c,
            )
            for i, cp in zip(affected, cleared):
                new_world[i] = cp

    actual_moved = 0
    for idx in affected:
        old_p, new_p = world_verts[idx], new_world[idx]
        if ((new_p[0] - old_p[0]) ** 2 + (new_p[1] - old_p[1]) ** 2 + (new_p[2] - old_p[2]) ** 2) > 1e-14:
            panel_obj.data.vertices[idx].co = mw_inv @ Vector(new_p)
            actual_moved += 1
    if actual_moved > 0:
        panel_obj.data.update()

    meta = _read_panel_meta(panel_obj)
    meta["soft_radius_m"] = round(float(soft_radius_m), 4)
    meta["shaped_edits"] = int(meta.get("shaped_edits", 0)) + 1
    _write_panel_meta(panel_obj, meta)
    receipt = {
        "action": "shape_panel",
        "panel": panel_obj.name,
        "moved_vertices": actual_moved,
        "soft_radius_m": round(float(soft_radius_m), 4),
        "mirror_x": bool(mirror_x),
        "affected_count": len(affected),
    }
    _set_receipt(receipt)
    return receipt


def paint_strand_on_panel(
    panel_obj, stroke_uv, *, width_u=0.11, tier="TRUNK", parent_id="", mirror_x=False,
    outline_fill=False, fill_seed_uv=None, island=0,
):
    """Paint a strand stroke (or outline+right-click flood-fill) directly onto a Drawing Panel island."""
    _require_editable_panel(panel_obj, "paint_strand_on_panel")
    canvas, valid, err_msg = read_panel_strands_checked(panel_obj)
    if not valid:
        raise RefusalError(f"Cannot paint onto '{panel_obj.name}': {err_msg}", code="VALIDATION")
    islands, _su, _sv = read_panel_islands(panel_obj)
    isl_idx = max(0, min(len(islands) - 1, int(island)))
    isl_info = islands[isl_idx]
    try:
        if outline_fill:
            added = pmath.add_outline_fill_strand(
                canvas, stroke_uv, fill_seed_uv=fill_seed_uv, tier=tier, parent_id=parent_id,
                mirror_x=mirror_x, island=isl_idx,
                mirror_island=isl_info["mirror_island"], mirror_flip_u=isl_info["mirror_flip_u"],
            )
        else:
            added = pmath.add_stroke_strand(
                canvas, stroke_uv, width_u=width_u, tier=tier, parent_id=parent_id,
                mirror_x=mirror_x, island=isl_idx,
                mirror_island=isl_info["mirror_island"], mirror_flip_u=isl_info["mirror_flip_u"],
            )
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from None
    write_panel_strands(panel_obj, canvas)
    receipt = {
        "action": "paint_strand",
        "panel": panel_obj.name,
        "island": isl_idx,
        "added_ids": [s["id"] for s in added],
        "added_count": len(added),
        "total_strands": len(canvas["strands"]),
    }
    _set_receipt(receipt)
    return receipt


def erase_strands_on_panel(panel_obj, erase_uv_pts, *, radius_u=0.06, mirror_x=False, strand_id="", island=None):
    """Erase or split painted strands on a Drawing Panel via ``Ctrl``+drag or explicit ``strand_id``."""
    _require_editable_panel(panel_obj, "erase_strands_on_panel")
    canvas, valid, err_msg = read_panel_strands_checked(panel_obj)
    if not valid:
        raise RefusalError(f"Cannot erase on '{panel_obj.name}': {err_msg}", code="VALIDATION")
    islands, _su, _sv = read_panel_islands(panel_obj)
    m_isl = None
    m_flip = True
    if island is not None and 0 <= int(island) < len(islands):
        m_isl = islands[int(island)]["mirror_island"]
        m_flip = islands[int(island)]["mirror_flip_u"]
    res = pmath.erase_strands_at(
        canvas, erase_uv_pts, radius_u=radius_u, mirror_x=mirror_x, strand_id=strand_id,
        island=island, mirror_island=m_isl, mirror_flip_u=m_flip,
    )
    write_panel_strands(panel_obj, canvas)
    receipt = {
        "action": "erase_strand",
        "panel": panel_obj.name,
        "removed_ids": res["removed"],
        "trimmed_ids": res["trimmed"],
        "split_created_ids": res.get("split_created", []),
        "remaining_strands": len(canvas["strands"]),
    }
    _set_receipt(receipt)
    return receipt


def _exact_mesh_tri_count(mesh):
    return sum(max(1, len(p.vertices) - 2) for p in mesh.polygons) if mesh is not None else 0


def compile_panel_strands(
    context, panel_objs, *, head_obj=None, profile="DIAMOND", thickness=0.014,
    clearance_mm=2.5, root_name="StylizedHairPanelLocks", collection=None,
    link_objects=True, track_id=None, depsgraph=None, panel_names=None, head_name=None,
):
    """Compile all painted marker strands across 1+ Drawing Panels (all islands) into thickened hair locks.

    Builds the complete assembly privately before linking, emits exact triangulated counts,
    guards against parenting cycles, and writes canonical ``angelo_hair_spec_json`` compatible
    with ``hair_strand_gizmo`` & ``hair_lock_patch`` across all Trunk/Branch/Twig tiers.
    """
    panels = [p for p in (panel_objs or ()) if p is not None and p.type == "MESH" and p.get(PANEL_TAG)]
    if not panels:
        raise RefusalError("No Drawing Panels found to compile strands from", code="VALIDATION")
    track = (lambda blk: track_id(blk)) if callable(track_id) else (lambda blk: blk)
    col = None if not link_objects else (collection if collection is not None else hops._home_collection(context, head_obj or panels[0]))
    bvh = core.build_world_bvh(head_obj, depsgraph=depsgraph) if head_obj is not None else None
    ref_c = core.head_world_center(head_obj, depsgraph=depsgraph) if head_obj is not None else None

    root_obj = track(bpy.data.objects.new(hops._unique_name(bpy.data.objects, root_name), None))
    root_obj.empty_display_type = "PLAIN_AXES"
    root_obj.empty_display_size = 0.025

    built_objs = []
    by_strand_id = {}
    spec_locks = []
    total_tris = 0
    total_quads = 0
    head_label = str(head_name) if head_name else (head_obj.name if head_obj is not None else "")

    try:
        for panel in panels:
            canvas, valid, err_msg = read_panel_strands_checked(panel)
            if not valid:
                raise RefusalError(f"Panel '{panel.name}' has corrupted strand canvas: {err_msg}", code="VALIDATION")
            strands = canvas.get("strands") or ()
            if not strands:
                continue
            p_label = (panel_names or {}).get(panel, panel.name)
            islands, _su, _sv = read_panel_islands(panel)
            for st in strands:
                isl_idx = max(0, min(len(islands) - 1, int(st.get("island", 0))))
                isl = islands[isl_idx]
                rails = pmath.strand_to_3d_rails(isl["grid"], st, outward_sign=isl["outward_sign"])
                lock_id = f"{p_label}_{rails['id']}"
                lock_name = hops._unique_name(bpy.data.objects, f"HairLock_{rails['id']}")
                t_thick = max(0.003, float(thickness) * rails["thickness_scale"])
                wall_obj, _info = core.build_wall_object(
                    lock_name,
                    [rails["left_3d"], rails["center_3d"], rails["right_3d"]],
                    samples_v=max(8, len(rails["center_3d"])),
                    auto_order=False,
                    weld_radius=0.0,
                    scalp_bvh=bvh,
                    clearance_m=float(clearance_mm) * 0.001,
                    extrude_thickness=t_thick,
                    profile=profile,
                    tip_collapse=True,
                    ref_center=ref_c,
                    layer_name=rails["tier"],
                    track_id=track_id,
                )
                wall_obj[WALL_TAG] = True
                wall_obj[LAYER_TAG] = rails["tier"]
                wall_obj["angelo_hair_lock_id"] = lock_id
                wall_obj["angelo_hair_tier"] = rails["tier"]
                wall_obj["angelo_hair_source_panel"] = p_label
                wall_obj["angelo_hair_source_island"] = isl_idx
                if rails["parent_id"]:
                    wall_obj["angelo_hair_parent_strand"] = f"{p_label}_{rails['parent_id']}"
                if head_label:
                    wall_obj[SCALP_REF_PROP] = head_label
                wall_obj.color = rails["color_rgba"]
                wall_obj.parent = root_obj
                built_objs.append(wall_obj)
                by_strand_id[lock_id] = wall_obj
                total_tris += _exact_mesh_tri_count(wall_obj.data)
                total_quads += sum(1 for p in wall_obj.data.polygons if len(p.vertices) == 4)
                spec_locks.append({
                    "id": lock_id,
                    "mode": "spline_3d",
                    "tier": rails["tier"],
                    "parent_id": f"{p_label}_{rails['parent_id']}" if rails["parent_id"] else "",
                    "points_xyz": [[round(c, 5) for c in pt] for pt in rails["center_3d"]],
                    "widths_mm": rails["widths_mm"],
                    "thickness_mm": round(t_thick * 1000.0, 2),
                    "profile": profile,
                    "source_panel": p_label,
                    "source_island": isl_idx,
                })

        if not built_objs:
            raise RefusalError("Paint at least one strand on a Drawing Panel before compiling", code="VALIDATION")
    except Exception:
        # Clean up every private unlinked object on error so zero partial residue leaks
        for o in built_objs:
            d = o.data
            if o.name in bpy.data.objects:
                bpy.data.objects.remove(o, do_unlink=True)
            if d is not None and d.users == 0 and d.name in bpy.data.meshes:
                bpy.data.meshes.remove(d)
        if root_obj.name in bpy.data.objects:
            bpy.data.objects.remove(root_obj, do_unlink=True)
        raise

    # Apply cycle-guarded Trunk -> Branch -> Twig object parenting
    def _would_cycle(child, candidate_parent):
        cur = candidate_parent
        seen = {id(child)}
        while cur is not None:
            if id(cur) in seen:
                return True
            seen.add(id(cur))
            cur = cur.parent
        return False

    for obj in built_objs:
        pid = obj.get("angelo_hair_parent_strand", "")
        parent_lock = by_strand_id.get(pid)
        if parent_lock is not None and parent_lock != obj and not _would_cycle(obj, parent_lock):
            obj.parent = parent_lock

    # Link the completed assembly atomically only after everything succeeded
    if col is not None:
        if root_obj.name not in col.objects:
            col.objects.link(root_obj)
        for obj in built_objs:
            if obj.name not in col.objects:
                col.objects.link(obj)

    cam_name = getattr(getattr(context.scene, "camera", None), "name", "") or "Camera"
    spec_doc = {
        "version": 1,
        "source": "panel_marker_compile",
        "head_object": head_label or "Head",
        "cameras": {"000": cam_name},
        "layers": [{"name": "PanelStrands", "locks": spec_locks}],
    }
    spec_json = json.dumps(spec_doc, indent=2)
    root_obj["angelo_hair_spec_json"] = spec_json
    root_obj["angelo_hair_spec_sha256"] = hashlib.sha256(spec_json.encode("utf-8")).hexdigest()

    receipt = {
        "action": "compile_panel_strands",
        "root": root_obj.name,
        "locks": [o.name for o in built_objs],
        "lock_count": len(built_objs),
        "panel_count": len(panels),
        "total_tris": total_tris,
        "total_quads": total_quads,
    }
    _set_receipt(receipt)
    return root_obj, built_objs, receipt


def run_sketch_plan(
    context, head_obj=None, *, strokes_world=None, preset="ANIME_BOB",
    clear=False, name="Angelo_HairSketch", collection=None, link_objects=True,
    track_id=None, head_name=None,
):
    """Create, append to, or clear owner-scoped non-renderable 3D white planning sketch strokes."""
    scene = context.scene
    head_label = str(head_name) if head_name else (head_obj.name if head_obj is not None else "")
    if clear:
        removed = 0
        for obj in list(scene.objects):
            if not obj.get(pmath.SKETCH_TAG):
                continue
            owner = str(obj.get(SCALP_REF_PROP) or "")
            if head_label and owner and owner != head_label:
                continue
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if data is not None and data.users == 0 and data.name in bpy.data.curves:
                bpy.data.curves.remove(data)
            removed += 1
        receipt = {"action": "sketch_plan_clear", "removed": removed, "head_object": head_label or None}
        _set_receipt(receipt)
        return None, receipt

    wf = core.head_world_frame(head_obj) if head_obj is not None else {"center": (0.0, 0.0, 1.54), "radii": (0.098, 0.109, 0.120)}
    strokes = list(strokes_world) if strokes_world else pmath.build_sketch_preset_strokes(wf["center"], wf["radii"], preset=preset)
    if not strokes:
        raise RefusalError("Sketch plan requires at least one 3D stroke", code="VALIDATION")

    track = (lambda blk: track_id(blk)) if callable(track_id) else (lambda blk: blk)
    col = None if not link_objects else (collection if collection is not None else hops._home_collection(context, head_obj))
    existing = None
    if track_id is None:
        for o in scene.objects:
            if o.type == "CURVE" and o.get(pmath.SKETCH_TAG):
                owner = str(o.get(SCALP_REF_PROP) or "")
                if (head_label and owner == head_label) or (not head_label and not owner):
                    existing = o
                    break
    if existing is not None:
        curve_obj = existing
        curve_data = existing.data
    else:
        cname = hops._unique_name(bpy.data.objects, name)
        curve_data = track(bpy.data.curves.new(cname, "CURVE"))
        curve_data.dimensions = "3D"
        curve_data.bevel_depth = 0.0012
        curve_data.bevel_resolution = 1
        curve_obj = track(bpy.data.objects.new(cname, curve_data))
        curve_obj[pmath.SKETCH_TAG] = True
        curve_obj.hide_render = True
        curve_obj.color = (0.96, 0.98, 1.0, 0.92)
        if head_label:
            curve_obj[SCALP_REF_PROP] = head_label
        if col is not None and curve_obj.name not in col.objects:
            col.objects.link(curve_obj)

    mw_inv = curve_obj.matrix_world.inverted()
    for pts in strokes:
        if len(pts) < 2:
            continue
        sp = curve_data.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for pt, sp_pt in zip(pts, sp.points):
            lp = mw_inv @ Vector((float(pt[0]), float(pt[1]), float(pt[2])))
            sp_pt.co = (lp.x, lp.y, lp.z, 1.0)

    receipt = {
        "action": "sketch_plan",
        "object": curve_obj.name,
        "head_object": head_label or None,
        "preset": str(preset).upper() if not strokes_world else "CUSTOM",
        "added_strokes": len(strokes),
        "total_strokes": len(curve_data.splines),
    }
    _set_receipt(receipt)
    return curve_obj, receipt


def _is_hair_donor_object(obj):
    if obj is None or obj.type not in {"MESH", "CURVE", "EMPTY"}:
        return False
    if (
        obj.get(WALL_TAG)
        or obj.get(pmath.SUBASSEMBLY_TAG)
        or obj.get(PANEL_TAG)
        or obj.get("angelo_hair_spec_json")
        or obj.get("angelo_hair_lock_id")
    ):
        return True
    return bool(_HAIR_DONOR_NAME_RE.search(obj.name))


def _snapshot_data_uids():
    cols = ("meshes", "curves", "materials", "images", "node_groups", "armatures", "actions")
    return {c: {int(b.session_uid) for b in getattr(bpy.data, c)} for c in cols}


def _track_and_prune_donor_datablocks(before_uids, kept_objs, track_fn):
    """Track all newly loaded IDs referenced by kept objects and purge unreferenced donor leftovers."""
    kept_blocks = set()
    for obj in kept_objs:
        kept_blocks.add(obj)
        d = getattr(obj, "data", None)
        if d is not None:
            kept_blocks.add(d)
            for mat in getattr(d, "materials", ()) or ():
                if mat is not None:
                    kept_blocks.add(mat)
                    nt = getattr(mat, "node_tree", None)
                    if nt is not None:
                        for node in nt.nodes:
                            img = getattr(node, "image", None)
                            if img is not None:
                                kept_blocks.add(img)
                            ng = getattr(node, "node_tree", None)
                            if ng is not None:
                                kept_blocks.add(ng)
        for mod in getattr(obj, "modifiers", ()) or ():
            if getattr(mod, "object", None) is not None and mod.type == "ARMATURE":
                kept_blocks.add(mod.object)
                if mod.object.data is not None:
                    kept_blocks.add(mod.object.data)
            if getattr(mod, "node_group", None) is not None:
                kept_blocks.add(mod.node_group)

    cols = ("meshes", "curves", "materials", "images", "node_groups", "armatures", "actions")
    for cname in cols:
        coll = getattr(bpy.data, cname)
        prev = before_uids.get(cname, set())
        for blk in list(coll):
            if int(blk.session_uid) in prev:
                continue
            if blk in kept_blocks:
                track_fn(blk)
            elif getattr(blk, "users", 0) == 0:
                try:
                    coll.remove(blk)
                except Exception:  # noqa: BLE001
                    pass


def migrate_subassembly(
    context, *, head_obj=None, preset="FLUFFY_TAIL", source_blend="",
    auto_refit=True, name="", collection=None, link_objects=True, track_id=None,
    depsgraph=None, head_name=None,
):
    """Migrate a reusable hair/tail sub-assembly card (or preflighted ``.blend`` hair project) onto ``head_obj``."""
    track = (lambda blk: track_id(blk)) if callable(track_id) else (lambda blk: blk)
    col = None if not link_objects else (collection if collection is not None else hops._home_collection(context, head_obj))
    head_label = str(head_name) if head_name else (head_obj.name if head_obj is not None else "")
    is_staged = callable(track_id)

    if source_blend and str(source_blend).strip():
        safe_path = require_read_path(str(source_blend).strip())
        if not safe_path.is_file() or safe_path.suffix.lower() != ".blend":
            raise RefusalError(f"source_blend must be an existing .blend file: {safe_path.name}", code="VALIDATION")
        before_uids = _snapshot_data_uids()
        with bpy.data.libraries.load(str(safe_path), link=False) as (data_from, data_to):
            all_names = list(data_from.objects)
            if len(all_names) > 256:
                # Preflight large scenes by name pattern before importing everything
                cand_names = [nm for nm in all_names if _HAIR_DONOR_NAME_RE.search(nm)][:_MAX_MIGRATE_OBJECTS]
                data_to.objects = cand_names
            else:
                data_to.objects = all_names

        imported_objs = []
        rejected_objs = []
        total_verts = 0
        for obj in data_to.objects:
            if obj is None:
                continue
            if not _is_hair_donor_object(obj):
                rejected_objs.append(obj)
                continue
            if len(imported_objs) >= _MAX_MIGRATE_OBJECTS:
                rejected_objs.append(obj)
                continue
            v_cnt = len(obj.data.vertices) if (obj.type == "MESH" and obj.data is not None) else 0
            if total_verts + v_cnt > _MAX_MIGRATE_VERTS:
                rejected_objs.append(obj)
                continue
            total_verts += v_cnt
            imported_objs.append(obj)

        for rej in rejected_objs:
            if rej.name in bpy.data.objects:
                bpy.data.objects.remove(rej, do_unlink=True)

        if not imported_objs:
            _track_and_prune_donor_datablocks(before_uids, (), track)
            raise RefusalError(f"No hair or tail objects found in {safe_path.name}", code="VALIDATION")

        for obj in imported_objs:
            track(obj)
            obj[pmath.SUBASSEMBLY_TAG] = safe_path.stem
            if head_label:
                obj[SCALP_REF_PROP] = head_label
        _track_and_prune_donor_datablocks(before_uids, imported_objs, track)

        if name:
            imported_objs[0].name = hops._unique_name(bpy.data.objects, name)

        refitted = 0
        refit_results = []
        refit_warnings = []
        if auto_refit and head_obj is not None:
            from . import hair_refit_ops as refit_ops
            for obj in imported_objs:
                if obj.type != "MESH" or obj.data is None:
                    continue
                try:
                    rf_mode = "SHAPE_KEY" if (obj.data.shape_keys and len(obj.data.shape_keys.key_blocks) > 1) else "APPLY"
                    rf = refit_ops.run_hair_refit_avatar(
                        context, obj, head_obj, mode=rf_mode,
                        refit_armature=(not is_staged), target_head_name=(head_label or None),
                    )
                    refitted += 1
                    refit_results.append({"object": obj.name, "ok": True, "mode": rf_mode, "receipt": rf})
                except Exception as err:  # noqa: BLE001
                    msg = f"{obj.name}: {err}"
                    refit_warnings.append(msg)
                    refit_results.append({"object": obj.name, "ok": False, "error": str(err)})

        if col is not None:
            for obj in imported_objs:
                if obj.name not in col.objects:
                    col.objects.link(obj)

        receipt = {
            "action": "migrate_subassembly",
            "source": str(safe_path.name),
            "objects": [o.name for o in imported_objs],
            "object_count": len(imported_objs),
            "imported_count": len(imported_objs),
            "refitted_count": refitted,
            "refit_results": refit_results,
            "refit_warnings": refit_warnings,
            "head_object": head_label or None,
        }
        _set_receipt(receipt)
        return imported_objs[0], imported_objs, receipt

    wf = core.head_world_frame(head_obj, depsgraph=depsgraph) if head_obj is not None else {
        "center": (0.0, 0.0, 1.54), "radii": (0.098, 0.109, 0.120),
    }
    bvh = core.build_world_bvh(head_obj, depsgraph=depsgraph) if head_obj is not None else None
    try:
        card_data = pmath.build_subassembly_curves(preset, wf["center"], wf["radii"])
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from None

    root_label = name or f"HairSubAssembly_{card_data['preset'].title().replace('_', '')}"
    root_obj = track(bpy.data.objects.new(hops._unique_name(bpy.data.objects, root_label), None))
    root_obj.empty_display_type = "PLAIN_AXES"
    root_obj.empty_display_size = 0.03
    root_obj[pmath.SUBASSEMBLY_TAG] = card_data["preset"]

    created = []
    for lock in card_data["locks"]:
        lname = hops._unique_name(bpy.data.objects, f"HairPart_{lock['id']}")
        if lock.get("braid"):
            obj, _info = core.build_braid_object(
                lname, lock["center_3d"], link_count=12, strands=3,
                width=lock["width_m"], thickness=lock["thickness_m"],
                scalp_bvh=bvh, clearance_m=0.0025, ref_center=wf["center"], track_id=track_id,
            )
        else:
            obj, _info = core.build_wall_object(
                lname, [lock["center_3d"]], samples_v=max(8, len(lock["center_3d"])),
                single_spine_width=lock["width_m"], extrude_thickness=lock["thickness_m"],
                profile="DIAMOND", tip_collapse=True, scalp_bvh=bvh, clearance_m=0.0025,
                ref_center=wf["center"], layer_name=lock["tier"], track_id=track_id,
            )
        obj[WALL_TAG] = True
        obj[pmath.SUBASSEMBLY_TAG] = card_data["preset"]
        obj["angelo_hair_tier"] = lock["tier"]
        obj.color = lock["color_rgba"]
        obj.parent = root_obj
        if head_label:
            obj[SCALP_REF_PROP] = head_label
        created.append(obj)

    if col is not None:
        if root_obj.name not in col.objects:
            col.objects.link(root_obj)
        for obj in created:
            if obj.name not in col.objects:
                col.objects.link(obj)

    receipt = {
        "action": "migrate_subassembly",
        "preset": card_data["preset"],
        "root": root_obj.name,
        "objects": [o.name for o in created],
        "object_count": len(created),
        "imported_count": len(created),
        "refitted_count": len(created) if head_obj is not None else 0,
        "refit_warnings": [],
        "head_object": head_label or None,
    }
    _set_receipt(receipt)
    return root_obj, created, receipt


def spawn_or_measure_head_proxy(
    context, head_obj=None, *, shape="ANIME_HEAD", scale_factor=1.0,
    z_offset_m=0.0, name="Angelo_HeadProxy", collection=None, link_objects=True,
    track_id=None, depsgraph=None,
):
    """Spawn an optional centered (X=0) Anime/Realistic/Chibi head proxy and compute shaped patch-overlap match."""
    wf = core.head_world_frame(head_obj, depsgraph=depsgraph) if head_obj is not None else {
        "center": (0.0, 0.0, 1.54), "radii": (0.098, 0.109, 0.120),
    }
    sf = max(0.4, min(2.5, float(scale_factor)))
    cx = 0.0 if abs(wf["center"][0]) < 0.015 else wf["center"][0]
    center = (cx, wf["center"][1], wf["center"][2] + float(z_offset_m))
    shape_key = str(shape or "ANIME_HEAD").upper()
    sx, sy, sz = pmath.HEAD_PROXY_PROPORTIONS.get(shape_key, pmath.HEAD_PROXY_PROPORTIONS["ANIME_HEAD"])["scale"]
    hrx, hry, hrz = wf["radii"]
    r_iso = ((hrx / max(sx, 1e-4)) + (hry / max(sy, 1e-4)) + (hrz / max(sz, 1e-4))) / 3.0
    radii = (r_iso * sf, r_iso * sf, r_iso * sf)
    verts, faces = pmath.build_head_proxy_mesh_data(center, radii, shape=shape_key)

    track = (lambda blk: track_id(blk)) if callable(track_id) else (lambda blk: blk)
    col = None if not link_objects else (collection if collection is not None else hops._home_collection(context, head_obj))
    obj_name = hops._unique_name(bpy.data.objects, name)
    mesh = track(bpy.data.meshes.new(obj_name))
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    proxy_obj = track(bpy.data.objects.new(obj_name, mesh))
    proxy_obj[pmath.HEAD_PROXY_TAG] = str(shape).upper()
    proxy_obj.display_type = "WIRE"
    proxy_obj.show_wire = True
    proxy_obj.hide_render = True
    proxy_obj.color = (0.32, 0.72, 0.98, 0.45)
    if col is not None and proxy_obj.name not in col.objects:
        col.objects.link(proxy_obj)

    head_verts = []
    if head_obj is not None and head_obj.type == "MESH" and head_obj.data is not None:
        eval_obj = head_obj.evaluated_get(depsgraph) if depsgraph is not None else head_obj
        eval_mesh = None
        try:
            eval_mesh = eval_obj.to_mesh() if depsgraph is not None else eval_obj.data
            mw = eval_obj.matrix_world
            n_v = len(eval_mesh.vertices)
            step = max(1, n_v // 500)
            head_verts = [tuple(mw @ eval_mesh.vertices[i].co) for i in range(0, n_v, step)]
        finally:
            if depsgraph is not None and eval_mesh is not None:
                eval_obj.to_mesh_clear()
    match = pmath.compute_proxy_patch_match(head_verts, center, radii, shape=shape)
    receipt = {
        "action": "head_proxy",
        "object": proxy_obj.name,
        "shape": str(shape).upper(),
        "center": [round(c, 4) for c in center],
        "radii": [round(r, 4) for r in radii],
        **match,
    }
    _set_receipt(receipt)
    return proxy_obj, receipt


def verdict_label(verdict_code):
    """Localized human-readable label for a head-proxy alignment verdict."""
    return iface_(_PROXY_VERDICT_LABELS.get(str(verdict_code or ""), _PROXY_VERDICT_LABELS["CLOSE"]))


# ---------------------------------------------------------------------------
# Undoable Blender Operators
# ---------------------------------------------------------------------------

def _find_active_panel(context):
    obj = getattr(context, "active_object", None)
    if obj is not None and obj.type == "MESH" and obj.get(PANEL_TAG):
        return obj
    for o in context.selected_objects:
        if o.type == "MESH" and o.get(PANEL_TAG):
            return o
    panels = [o for o in context.scene.objects if o.type == "MESH" and o.get(PANEL_TAG)]
    return panels[-1] if panels else None


class ANGELO_OT_hair_panel_shape(bpy.types.Operator):
    bl_idname = "angelo.hair_panel_shape"
    bl_label = "Shape Hair Drawing Panel"
    bl_description = "Pull control points on a Drawing Panel with smooth soft falloff and optional X-symmetry"
    bl_options = {"REGISTER", "UNDO"}

    vertex_index: bpy.props.IntProperty(name="Control Vertex", default=-1, min=-1, max=4096)
    delta: bpy.props.FloatVectorProperty(name="Delta", default=(0.0, -0.012, -0.005), size=3, subtype="TRANSLATION")
    soft_radius_m: bpy.props.FloatProperty(name="Soft Radius", default=0.055, min=0.005, max=0.5, unit="LENGTH")
    mirror_x: bpy.props.BoolProperty(name="Symmetry X", default=True)
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=3.5, min=0.0, max=40.0)

    def execute(self, context):
        panel = _find_active_panel(context)
        if panel is None:
            self.report({"ERROR"}, rpt_("Add or select a Hair Drawing Panel first"))
            return {"CANCELLED"}
        head = resolve_panel_owner_head(context, panel) or extrude.find_scalp_mesh(context, exclude=[panel])
        try:
            r = shape_panel_soft(
                panel, head, vertex_index=(None if self.vertex_index < 0 else self.vertex_index),
                delta_xyz=tuple(self.delta), soft_radius_m=self.soft_radius_m,
                mirror_x=self.mirror_x, clearance_mm=self.clearance_mm,
            )
        except RefusalError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Shaped {panel} ({count} vertices moved)", panel=panel.name, count=r["moved_vertices"]))
        return {"FINISHED"}


class ANGELO_OT_hair_panel_paint(bpy.types.Operator):
    bl_idname = "angelo.hair_panel_paint"
    bl_label = "Paint Strand on Hair Panel"
    bl_description = "Paint, outline-fill, or erase stylized hair strands directly in Drawing Panel UV space"
    bl_options = {"REGISTER", "UNDO"}

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=(("STROKE", "Stroke", ""), ("OUTLINE_FILL", "Outline Fill", ""), ("ERASE", "Erase", "")),
        default="STROKE",
    )
    island: bpy.props.IntProperty(name="Panel Island", default=0, min=0, max=1)
    points_uv_json: bpy.props.StringProperty(name="Points UV JSON", default="[[0.5, 0.08], [0.5, 0.52], [0.5, 0.94]]")
    fill_seed_uv_json: bpy.props.StringProperty(name="Fill Seed UV JSON", default="")
    width_u: bpy.props.FloatProperty(name="Width U", default=0.11, min=0.01, max=0.45)
    radius_u: bpy.props.FloatProperty(name="Erase Radius U", default=0.06, min=0.005, max=0.45)
    tier: bpy.props.EnumProperty(
        name="Tier",
        items=(("TRUNK", "Trunk", ""), ("BRANCH", "Branch", ""), ("TWIG", "Twig", "")),
        default="TRUNK",
    )
    parent_id: bpy.props.StringProperty(name="Parent Strand ID", default="")
    mirror_x: bpy.props.BoolProperty(name="Symmetry X", default=True)

    def execute(self, context):
        panel = _find_active_panel(context)
        if panel is None:
            self.report({"ERROR"}, rpt_("Add or select a Hair Drawing Panel first"))
            return {"CANCELLED"}
        try:
            pts = json.loads(self.points_uv_json)
            seed = json.loads(self.fill_seed_uv_json) if self.fill_seed_uv_json.strip() else None
        except (ValueError, TypeError) as err:
            self.report({"ERROR"}, rpt_("Invalid UV JSON: {err}", err=err))
            return {"CANCELLED"}
        try:
            if self.mode == "ERASE":
                r = erase_strands_on_panel(panel, pts, radius_u=self.radius_u, mirror_x=self.mirror_x, island=self.island)
                self.report({"INFO"}, rpt_("Updated {panel} ({left} strands left)", panel=panel.name, left=r["remaining_strands"]))
            else:
                r = paint_strand_on_panel(
                    panel, pts, width_u=self.width_u, tier=self.tier, parent_id=self.parent_id,
                    mirror_x=self.mirror_x, outline_fill=(self.mode == "OUTLINE_FILL"),
                    fill_seed_uv=seed, island=self.island,
                )
                self.report({"INFO"}, plural_(int(r["added_count"]), "Painted {count} strand on {panel}", "Painted {count} strands on {panel}", count=r["added_count"], panel=panel.name))
        except RefusalError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_hair_panel_compile(bpy.types.Operator):
    bl_idname = "angelo.hair_panel_compile"
    bl_label = "Compile Panel Strands"
    bl_description = "Compile painted Drawing Panel strands into clean thickened hair locks with Strip UVs"
    bl_options = {"REGISTER", "UNDO"}

    profile: bpy.props.EnumProperty(name="Profile", items=hops.PROFILE_ITEMS, default="DIAMOND")
    thickness: bpy.props.FloatProperty(name="Thickness", default=0.014, min=0.002, max=0.25, unit="LENGTH")
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=2.5, min=0.0, max=25.0)

    def execute(self, context):
        sel_panels = [o for o in context.selected_objects if o.type == "MESH" and o.get(PANEL_TAG)]
        panels = sel_panels or [o for o in context.scene.objects if o.type == "MESH" and o.get(PANEL_TAG)]
        head = (resolve_panel_owner_head(context, panels[0]) if panels else None) or extrude.find_scalp_mesh(context, exclude=panels)
        try:
            _root, _locks, r = compile_panel_strands(
                context, panels, head_obj=head, profile=self.profile,
                thickness=self.thickness, clearance_mm=self.clearance_mm,
            )
        except RefusalError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, plural_(int(r["panel_count"]), "Compiled {count} hair locks from {panels} panel", "Compiled {count} hair locks from {panels} panels", count=r["lock_count"], panels=r["panel_count"]))
        return {"FINISHED"}


class ANGELO_OT_hair_sketch_plan(bpy.types.Operator):
    bl_idname = "angelo.hair_sketch_plan"
    bl_label = "3D Hair Sketch Plan"
    bl_description = "Create or clear non-renderable 3D white hairstyle planning guide strokes around the head"
    bl_options = {"REGISTER", "UNDO"}

    preset: bpy.props.EnumProperty(
        name="Sketch Preset",
        items=(
            ("ANIME_BOB", "Anime Bob", ""),
            ("LONG_STRAIGHT", "Long Straight", ""),
            ("TWIN_TAILS", "Twin Tails", ""),
            ("SHORT_LAYERED", "Short Layered", ""),
        ),
        default="ANIME_BOB",
    )
    clear: bpy.props.BoolProperty(name="Clear Sketch", default=False)

    def execute(self, context):
        head = extrude.find_scalp_mesh(context)
        try:
            _obj, r = run_sketch_plan(context, head, preset=self.preset, clear=self.clear)
        except RefusalError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        msg = rpt_("Cleared 3D hair sketch plan") if self.clear else rpt_("Added 3D hair sketch plan ({name})", name=r["object"])
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class ANGELO_OT_hair_migrate_subassembly(bpy.types.Operator):
    bl_idname = "angelo.hair_migrate_subassembly"
    bl_label = "Migrate Hair / Tail Sub-Assembly"
    bl_description = "Import and auto-fit a reusable hair or tail sub-assembly card (or .blend file) onto the active character"
    bl_options = {"REGISTER", "UNDO"}

    preset: bpy.props.EnumProperty(
        name="Sub-Assembly Card",
        items=(
            ("FLUFFY_TAIL", "Fluffy Tail", ""),
            ("TWIN_TAILS", "Twin Tails", ""),
            ("ANIME_BANGS", "Anime Bangs", ""),
            ("SIDE_BRAID_ACCENT", "Side Braid Accent", ""),
            ("AHOGE_CREST", "Ahoge Crest", ""),
        ),
        default="FLUFFY_TAIL",
    )
    source_blend: bpy.props.StringProperty(name="Source .blend", default="", subtype="FILE_PATH")
    filepath: bpy.props.StringProperty(name="Donor .blend File", default="", subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.blend", options={"HIDDEN"})
    browse_blend: bpy.props.BoolProperty(name="Choose .blend File", default=False, options={"SKIP_SAVE"})
    auto_refit: bpy.props.BoolProperty(name="Auto-Refit to Head", default=True)

    def invoke(self, context, _event):
        if self.browse_blend and not self.filepath and not self.source_blend:
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        head = extrude.find_scalp_mesh(context)
        blend_path = self.source_blend.strip() or self.filepath.strip()
        try:
            _root, _objs, r = migrate_subassembly(
                context, head_obj=head, preset=self.preset,
                source_blend=blend_path, auto_refit=self.auto_refit,
            )
        except RefusalError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        warns = r.get("refit_warnings") or ()
        if warns:
            self.report(
                {"WARNING"},
                iface_(
                    "{parts}; {warnings}",
                    parts=plural_(int(r["object_count"]), "Migrated {count} part", "Migrated {count} parts", count=r["object_count"]),
                    warnings=plural_(len(warns), "{warn} refit warning", "{warn} refit warnings", warn=len(warns)),
                ),
            )
        else:
            self.report({"INFO"}, plural_(int(r["object_count"]), "Migrated hair sub-assembly ({count} part)", "Migrated hair sub-assembly ({count} parts)", count=r["object_count"]))
        return {"FINISHED"}


class ANGELO_OT_hair_head_proxy(bpy.types.Operator):
    bl_idname = "angelo.hair_head_proxy"
    bl_label = "Align Head Proxy Sphere"
    bl_description = "Add an optional centered Anime/Realistic/Chibi head proxy and check surface patch alignment"
    bl_options = {"REGISTER", "UNDO"}

    shape: bpy.props.EnumProperty(
        name="Proxy Shape",
        items=(("ANIME_HEAD", "Anime Head", ""), ("REALISTIC_HEAD", "Realistic Head", ""), ("CHIBI_HEAD", "Chibi Head", "")),
        default="ANIME_HEAD",
    )
    scale_factor: bpy.props.FloatProperty(name="Scale", default=1.0, min=0.4, max=2.5)
    z_offset_m: bpy.props.FloatProperty(name="Height Offset", default=0.0, min=-0.3, max=0.3, unit="LENGTH")

    def execute(self, context):
        head = extrude.find_scalp_mesh(context)
        try:
            depsgraph = context.evaluated_depsgraph_get() if not bpy.app.background else None
            _obj, r = spawn_or_measure_head_proxy(
                context, head, shape=self.shape, scale_factor=self.scale_factor,
                z_offset_m=self.z_offset_m, depsgraph=depsgraph,
            )
        except RefusalError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_(
                "Head proxy {name}: {verdict} ({pct}% patch match)",
                name=r["object"],
                verdict=verdict_label(r["verdict"]),
                pct=int(round(r["patch_match_ratio"] * 100)),
            ),
        )
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_hair_panel_shape,
    ANGELO_OT_hair_panel_paint,
    ANGELO_OT_hair_panel_compile,
    ANGELO_OT_hair_sketch_plan,
    ANGELO_OT_hair_migrate_subassembly,
    ANGELO_OT_hair_head_proxy,
)
