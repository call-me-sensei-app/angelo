# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3-Way BIM/CAD Architect Revision Sync Engine: Raw-Baseline Ledger, Multi-Tier Element Matching,
Viewport Diff Overlay & Override-Preserving Reconciliation."""

from __future__ import annotations

import hashlib
import json
import math
import re

import bpy
from mathutils import Matrix, Vector
import numpy as np

from .remodel import (
    canonical_shape_frame,
    is_internal_sync_object,
    mesh_local_hash,
    mesh_world_volume,
    world_vertices_np,
)
from .sync_io import cleanup_temp_collection as _cleanup_temp_collection
from .sync_io import load_incoming_revision_objects as _load_incoming_revision_objects

SYNC_LEDGER_PROP = "angelo_bim_sync_v1"
SYNC_SUMMARY_PROP = "angelo_bim_sync_summary_v1"
DIFF_OVERLAY_BACKUP_PROP = "angelo_bim_diff_overlay_v1"
_REVIT_ID_RE = re.compile(r"\[(\d+)\]")
_BLENDER_SUFFIX_RE = re.compile(r"\.\d{3}$")
_REV_NUM_RE = re.compile(r"^(.*?)(\d+)$")

_DIFF_COLORS = {
    "UNCHANGED": (0.25, 0.55, 0.95, 1.0),
    "MOVED_ONLY": (0.98, 0.72, 0.15, 1.0),
    "GEOMETRY_CHANGED": (0.95, 0.22, 0.22, 1.0),
    "ADDED": (0.20, 0.88, 0.42, 1.0),
    "DELETED": (0.45, 0.45, 0.48, 0.7),
}

_CLONABLE_MOD_ATTRS = {
    "BEVEL": ("affect", "offset_type", "width", "width_pct", "segments", "profile", "limit_method", "angle_limit", "use_clamp_overlap", "harden_normals", "miter_outer", "miter_inner", "edge_weight"),
    "WEIGHTED_NORMAL": ("mode", "weight", "keep_sharp", "use_face_influence"),
    "SUBSURF": ("subdivision_type", "levels", "render_levels", "uv_smooth", "boundary_smooth", "use_creases", "show_only_control_edges"),
}


def _strip_blender_suffix(name: str) -> str:
    return _BLENDER_SUFFIX_RE.sub("", name or "")


def _next_revision_id(prev_rev: str) -> str:
    m = _REV_NUM_RE.match(prev_rev or "")
    if m:
        return f"{m.group(1)}{int(m.group(2)) + 1}"
    return "rev_2"


def _extract_revit_id(obj) -> str:
    rid = str(obj.get("angelo_revit_element_id") or "").strip()
    if rid:
        return rid
    m = _REVIT_ID_RE.search(obj.name)
    return m.group(1) if m else ""


def _sample_canonical_points(pts_w: np.ndarray, c: np.ndarray, R: np.ndarray, max_pts: int = 128) -> list[list[float]]:
    """Deterministically sample up to ``max_pts`` canonical local points for exact geometry verification."""
    if len(pts_w) == 0:
        return []
    loc = (pts_w - c) @ R
    q = np.round(loc * 1000.0).astype(np.int64)
    idx = np.lexsort((q[:, 2], q[:, 1], q[:, 0]))
    ordered = loc[idx]
    if len(ordered) > max_pts:
        pick = np.linspace(0, len(ordered) - 1, max_pts, dtype=np.int64)
        ordered = ordered[pick]
    return [[round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5)] for p in ordered]


_BUILTIN_MESH_ATTRS = frozenset({
    "position", ".edge_verts", ".corner_vert", ".corner_edge",
    "material_index", ".select_vert", ".select_edge", ".select_poly",
    ".hide_vert", ".hide_edge", ".hide_poly",
})


def _surface_work_hash(obj) -> str:
    """Hash ALL artist surface/mesh work (materials, UVs, color attrs, vgroups, shape keys, seams, sharp, creases/bevels, custom attrs, props, modifiers)."""
    me = getattr(obj, "data", None)
    if me is None:
        return "empty"
    h = hashlib.sha256()
    # 1. Material slots + per-face material indices
    mats = [getattr(m, "name", "") if m is not None else "" for m in getattr(me, "materials", ())]
    h.update(("M:" + "|".join(mats) + ";").encode("utf-8"))
    np_poly = len(getattr(me, "polygons", ()))
    if np_poly > 0:
        midx = np.empty(np_poly, dtype=np.int32)
        me.polygons.foreach_get("material_index", midx)
        h.update(midx.tobytes())
    # 2. UV layers
    uvs = list(getattr(me, "uv_layers", ()) or ())
    h.update(f"UV:{len(uvs)};".encode("utf-8"))
    for uv in uvs:
        h.update((uv.name + ":").encode("utf-8"))
        n_loops = len(uv.data)
        if n_loops > 0:
            buf = np.empty(n_loops * 2, dtype=np.float32)
            uv.data.foreach_get("uv", buf)
            h.update(np.round(buf * 1000.0).astype(np.int32).tobytes())
    # 3. Color attributes / vertex paint
    cattrs = list(getattr(me, "color_attributes", ()) or ())
    h.update(f"CA:{len(cattrs)};".encode("utf-8"))
    for ca in cattrs:
        h.update((ca.name + ":" + str(getattr(ca, "domain", "")) + ":").encode("utf-8"))
        n_ca = len(ca.data)
        if n_ca > 0:
            buf = np.empty(n_ca * 4, dtype=np.float32)
            try:
                ca.data.foreach_get("color", buf)
                h.update(np.round(buf * 255.0).astype(np.int16).tobytes())
            except Exception:
                h.update(str(n_ca).encode("utf-8"))
    # 4. Vertex groups + weights
    vgs = list(getattr(obj, "vertex_groups", ()) or ())
    h.update(("VG:" + "|".join(g.name for g in vgs) + ";").encode("utf-8"))
    if vgs:
        vg_rec = []
        for v in getattr(me, "vertices", ()):
            if v.groups:
                vg_rec.append((v.index, tuple((g.group, round(float(g.weight), 3)) for g in v.groups)))
        h.update(str(vg_rec).encode("utf-8"))
    # 5. Shape keys
    sk = getattr(me, "shape_keys", None)
    kbs = list(getattr(sk, "key_blocks", ()) or ()) if sk is not None else []
    h.update(f"SK:{len(kbs)};".encode("utf-8"))
    for kb in kbs:
        h.update((kb.name + ":").encode("utf-8"))
        n_kv = len(kb.data)
        if n_kv > 0:
            buf = np.empty(n_kv * 3, dtype=np.float32)
            kb.data.foreach_get("co", buf)
            h.update(np.round(buf * 1000.0).astype(np.int32).tobytes())
    # 6. Seams, sharp edges, creases, bevel weights & ALL custom attributes
    n_edges = len(getattr(me, "edges", ()))
    if n_edges > 0:
        for prop_n in ("use_seam", "use_sharp"):
            try:
                ebuf = np.empty(n_edges, dtype=bool)
                me.edges.foreach_get(prop_n, ebuf)
                h.update(prop_n.encode("utf-8") + ebuf.tobytes())
            except Exception:
                pass
    attrs = getattr(me, "attributes", None)
    if attrs is not None:
        uv_names = {u.name for u in uvs}
        ca_names = {c.name for c in cattrs}
        for ad in sorted(attrs, key=lambda a: a.name):
            aname = ad.name
            if aname in _BUILTIN_MESH_ATTRS or aname in uv_names or aname in ca_names or aname.startswith(".uv_"):
                continue
            h.update((f"AT:{aname}:{ad.domain}:{ad.data_type}:").encode("utf-8"))
            n_ad = len(ad.data)
            if n_ad <= 0:
                continue
            try:
                if ad.data_type == "FLOAT":
                    buf = np.empty(n_ad, dtype=np.float32)
                    ad.data.foreach_get("value", buf)
                    h.update(np.round(buf * 1000.0).astype(np.int32).tobytes())
                elif ad.data_type == "BOOLEAN":
                    buf = np.empty(n_ad, dtype=bool)
                    ad.data.foreach_get("value", buf)
                    h.update(buf.tobytes())
                elif ad.data_type in {"INT", "INT8"}:
                    buf = np.empty(n_ad, dtype=np.int32)
                    ad.data.foreach_get("value", buf)
                    h.update(buf.tobytes())
                elif ad.data_type == "FLOAT_VECTOR":
                    buf = np.empty(n_ad * 3, dtype=np.float32)
                    ad.data.foreach_get("vector", buf)
                    h.update(np.round(buf * 1000.0).astype(np.int32).tobytes())
                elif ad.data_type == "FLOAT2":
                    buf = np.empty(n_ad * 2, dtype=np.float32)
                    ad.data.foreach_get("vector", buf)
                    h.update(np.round(buf * 1000.0).astype(np.int32).tobytes())
                else:
                    h.update(str(n_ad).encode("utf-8"))
            except Exception:
                h.update(str(n_ad).encode("utf-8"))
    # 7. Artist custom properties (excluding angelo_* / rna internal keys)
    for host_tag, host_id in (("OP:", obj), ("MP:", me)):
        cprops = sorted(
            (str(k), repr(host_id[k]))
            for k in host_id.keys()
            if not str(k).startswith(("angelo_", "_"))
        )
        if cprops:
            h.update((host_tag + str(cprops)).encode("utf-8"))
    # 8. Modifiers
    mods = [(m.type, m.name) for m in getattr(obj, "modifiers", ())]
    h.update(("MOD:" + str(mods)).encode("utf-8"))
    return h.hexdigest()[:20]


def _has_any_surface_work(obj, inc_obj=None) -> bool:
    """Detect ANY artist-authored work (even if added BEFORE baseline registration) so sync NEVER wipes it silently."""
    me = getattr(obj, "data", None)
    if me is None:
        return False
    inc_me = getattr(inc_obj, "data", None) if inc_obj is not None else None
    if len(getattr(me, "uv_layers", ())) > 0:
        return True
    if len(getattr(me, "color_attributes", ())) > 0:
        return True
    if len(getattr(obj, "vertex_groups", ())) > 0:
        return True
    sk = getattr(me, "shape_keys", None)
    if sk is not None and len(getattr(sk, "key_blocks", ())) > 0:
        return True
    if len(getattr(me, "materials", ())) > max(1, len(getattr(inc_me, "materials", ()) if inc_me is not None else ())):
        return True
    if len(getattr(obj, "modifiers", ())) > 0:
        return True
    n_edges = len(getattr(me, "edges", ()))
    if n_edges > 0:
        for prop_n in ("use_seam", "use_sharp"):
            try:
                ebuf = np.empty(n_edges, dtype=bool)
                me.edges.foreach_get(prop_n, ebuf)
                if bool(np.any(ebuf)):
                    return True
            except Exception:
                pass
    attrs = getattr(me, "attributes", None)
    if attrs is not None:
        uv_names = {u.name for u in getattr(me, "uv_layers", ())}
        ca_names = {c.name for c in getattr(me, "color_attributes", ())}
        inc_attr_names = {a.name for a in getattr(inc_me, "attributes", ())} if inc_me is not None else set()
        for ad in attrs:
            an = ad.name
            if an in _BUILTIN_MESH_ATTRS or an in uv_names or an in ca_names or an.startswith(".uv_"):
                continue
            if an in ("crease_edge", "bevel_weight_edge"):
                try:
                    buf = np.empty(len(ad.data), dtype=np.float32)
                    ad.data.foreach_get("value", buf)
                    if bool(np.any(np.abs(buf) > 1e-6)):
                        return True
                except Exception:
                    return True
            elif an not in inc_attr_names:
                return True
    for host_id in (obj, me):
        if any(not str(k).startswith(("angelo_", "_")) for k in host_id.keys()):
            return True
    return False


def _is_cad_bim_tagged(obj) -> bool:
    """Return True if ``obj`` carries CAD/BIM/Revit import provenance tags."""
    for key in (
        "angelo_cad_imported", "angelo_ifc_guid", "angelo_revit_element_id",
        "angelo_bim_family_type", "angelo_dxf_handle", "angelo_cad_dimensions_v1",
    ):
        if obj.get(key):
            return True
    return False


def _element_signature(obj) -> dict:
    """Capture raw geometric & identity signature for 3-way architect revision matching."""
    pts_w = world_vertices_np(obj)
    c, R, ext, sh = canonical_shape_frame(pts_w, tol_m=0.002)
    mw = [[round(float(v), 6) for v in row] for row in obj.matrix_world]
    geom_mat = [
        [round(float(R[0, 0]), 6), round(float(R[0, 1]), 6), round(float(R[0, 2]), 6), round(float(c[0]), 6)],
        [round(float(R[1, 0]), 6), round(float(R[1, 1]), 6), round(float(R[1, 2]), 6), round(float(c[1]), 6)],
        [round(float(R[2, 0]), 6), round(float(R[2, 1]), 6), round(float(R[2, 2]), 6), round(float(c[2]), 6)],
        [0.0, 0.0, 0.0, 1.0],
    ]
    obb_vol = float(ext[0] * ext[1] * ext[2])
    mesh_vol = mesh_world_volume(obj)
    if len(pts_w) > 0:
        w_aabb = [[round(float(x), 5) for x in pts_w.min(axis=0)], [round(float(x), 5) for x in pts_w.max(axis=0)]]
    else:
        w_aabb = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    return {
        "object_name": obj.name,
        "ifc_guid": str(obj.get("angelo_ifc_guid") or ""),
        "revit_element_id": _extract_revit_id(obj),
        "dxf_handle": str(obj.get("angelo_dxf_handle") or ""),
        "dxf_anonymous_seq": bool(obj.get("angelo_dxf_anonymous_seq", False)),
        "ifc_class": str(obj.get("angelo_ifc_class") or ""),
        "family_type": str(obj.get("angelo_bim_family_type") or ""),
        "storey": str(obj.get("angelo_bim_storey") or ""),
        "raw_shape_hash": sh,
        "raw_local_hash": mesh_local_hash(obj, tol_m=0.002),
        "raw_surface_hash": _surface_work_hash(obj),
        "raw_world_matrix": mw,
        "raw_geom_matrix": geom_mat,
        "world_aabb": w_aabb,
        "canonical_sample": _sample_canonical_points(pts_w, c, R, max_pts=128),
        "centroid": [round(float(c[0]), 5), round(float(c[1]), 5), round(float(c[2]), 5)],
        "extents": [round(float(ext[0]), 4), round(float(ext[1]), 4), round(float(ext[2]), 4)],
        "volume_m3": round(obb_vol, 5),
        "mesh_volume_m3": round(mesh_vol, 6),
        "vert_count": len(obj.data.vertices),
        "poly_count": len(obj.data.polygons),
    }


def _stable_uid(sig: dict, idx: int) -> str:
    if sig["ifc_guid"]:
        return f"ifc:{sig['ifc_guid']}"
    if sig["revit_element_id"]:
        return f"rvt:{sig['revit_element_id']}"
    if sig.get("dxf_handle"):
        return f"dxf:{sig['dxf_handle']}"
    raw = f"{sig['storey']}|{sig['ifc_class']}|{sig['family_type']}|{_strip_blender_suffix(sig['object_name'])}|{idx}"
    return "cad:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def load_sync_ledger(scene) -> dict:
    raw = scene.get(SYNC_LEDGER_PROP)
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and "elements" in data:
                return data
        except ValueError:
            pass
    return {"version": 1, "source_path": "", "revision_id": "", "elements": {}}


def _flush_view_layer():
    try:
        vl = getattr(getattr(bpy, "context", None), "view_layer", None)
        if vl is not None:
            vl.update()
    except Exception:
        pass


def save_sync_ledger(scene, ledger: dict):
    scene[SYNC_LEDGER_PROP] = json.dumps(ledger, sort_keys=True)
    scene[SYNC_SUMMARY_PROP] = json.dumps({
        "revision_id": str(ledger.get("revision_id") or ""),
        "tracked": len(ledger.get("elements") or {}),
    })


def register_baseline(scene, targets, *, source_path="", revision_id="rev_1", replace_baseline=False, explicit_scope=False, dry_run=False) -> dict:
    """Record raw architect baseline signatures BEFORE remodeling so Rev 2 diffs against raw baseline."""
    _flush_view_layer()
    # When called without explicit target_objects/collection, prefer CAD/BIM-tagged imported elements
    # so unrelated artist meshes or the default Cube are never swept into the baseline or quarantined!
    if not explicit_scope:
        cad_tagged = [o for o in targets if _is_cad_bim_tagged(o)]
        if cad_tagged:
            targets = cad_tagged
    ledger = load_sync_ledger(scene)
    existing = ledger.get("elements") or {}
    if existing and not replace_baseline and not dry_run:
        raise ValueError(
            f"A BIM/CAD sync baseline is already registered (revision '{ledger.get('revision_id') or 'rev_1'}', "
            f"{len(existing)} element(s)). Pass replace_baseline=True to overwrite it."
        )
    if replace_baseline and not dry_run:
        ledger = {"version": 1, "source_path": "", "revision_id": "", "elements": {}}

    ledger["source_path"] = str(source_path or ledger.get("source_path") or "")
    ledger["revision_id"] = str(revision_id or "rev_1")
    # Record per-source-file AND per-format import scale & auto_units metadata so:
    # 1. Mixed CAD files (e.g. metre DXF + forced-inch DXF or STEP chair) NEVER cross-contaminate scales;
    # 2. Auto-detected DXF revisions changing units (mm <-> m) auto-detect Rev 2's units cleanly!
    from pathlib import Path as _Path
    src_scales: dict[str, dict] = {}
    fmt_entries: dict[str, list[tuple[float, bool]]] = {}
    for o in targets:
        sc_val = o.get("angelo_cad_unit_scale_m")
        if sc_val is None or float(sc_val) <= 0.0:
            continue
        sc_f = float(sc_val)
        auto_u = bool(o.get("angelo_cad_auto_units", False))
        fmt_k = str(o.get("angelo_cad_format") or "").upper()
        if not fmt_k:
            try:
                dm = json.loads(str(o.get("angelo_cad_dimensions_v1") or "{}"))
                fmt_k = str(dm.get("format") or "").upper()
            except Exception:
                fmt_k = ""
        fmt_k = fmt_k or "CAD"
        fmt_entries.setdefault(fmt_k, []).append((sc_f, auto_u))
        sp = str(o.get("angelo_import_source_path") or "").strip()
        if sp:
            rec_s = {"scale_m": sc_f, "auto_units": auto_u}
            try:
                norm_sp = str(_Path(sp).resolve())
            except Exception:
                norm_sp = sp
            src_scales[norm_sp] = rec_s
            bn = _Path(sp).name
            if bn and bn not in src_scales:
                src_scales[bn] = rec_s
    fmt_scales: dict[str, dict] = {}
    for fmt_k, pairs in fmt_entries.items():
        # Only enforce a format-wide forced scale when EVERY tracked object of that format agrees on it!
        all_forced = all(not au for _sc, au in pairs)
        uniq_scales = {round(sc, 8) for sc, _au in pairs}
        if all_forced and len(uniq_scales) == 1:
            fmt_scales[fmt_k] = {"scale_m": pairs[0][0], "auto_units": False}
        else:
            fmt_scales[fmt_k] = {"scale_m": pairs[0][0], "auto_units": True}
    if src_scales:
        ledger["cad_source_scales"] = src_scales
    if fmt_scales:
        ledger["cad_format_scales"] = fmt_scales
    elems = ledger.setdefault("elements", {})
    registered = []
    for idx, obj in enumerate(targets):
        sig = _element_signature(obj)
        uid = str(obj.get("angelo_sync_uid") or "") or _stable_uid(sig, idx)
        rec = {
            **sig,
            "sync_uid": uid,
            "remodel_state": str(obj.get("angelo_remodel_state") or "RAW"),
        }
        registered.append(uid)
        if not dry_run:
            elems[uid] = rec
            obj["angelo_sync_uid"] = uid
            obj["angelo_raw_mesh_hash"] = sig["raw_shape_hash"]
            obj["angelo_raw_surface_hash"] = sig["raw_surface_hash"]
            if "angelo_remodel_state" not in obj:
                obj["angelo_remodel_state"] = "RAW"
    if not dry_run:
        save_sync_ledger(scene, ledger)
    return {
        "dry_run": dry_run, "revision_id": ledger["revision_id"], "source_path": ledger["source_path"],
        "registered_count": len(registered), "total_tracked": len(elems) if not dry_run else len(registered),
        "already_has_baseline": bool(existing),
    }


def _build_scene_lookup(scene):
    """Build O(1) lookup tables over live scene objects (excluding internal sync backup/quarantine collections)."""
    by_uid = {}
    by_guid = {}
    by_name = {}
    for o in scene.objects:
        if is_internal_sync_object(o):
            continue
        uid = o.get("angelo_sync_uid")
        if uid:
            by_uid[str(uid)] = o
        guid = o.get("angelo_ifc_guid")
        if guid:
            by_guid[str(guid)] = o
        by_name[o.name] = o
    return by_uid, by_guid, by_name


def _lookup_live_obj(lookup, uid: str, base_rec: dict):
    by_uid, by_guid, by_name = lookup
    o = by_uid.get(uid)
    if o is not None:
        return o
    guid = base_rec.get("ifc_guid")
    if guid and guid in by_guid:
        return by_guid[guid]
    return by_name.get(base_rec.get("object_name", ""))


def _match_incoming_to_baseline(ledger_elems: dict, inc_sigs: list[tuple]):
    """4-tier deterministic matcher: IFC GlobalId -> Revit ID -> DXF Handle -> Name+Class -> Global-best Spatial/OBB."""
    by_guid = {r["ifc_guid"]: uid for uid, r in ledger_elems.items() if r.get("ifc_guid")}
    by_rvt = {r["revit_element_id"]: uid for uid, r in ledger_elems.items() if r.get("revit_element_id")}
    by_dxf = {r["dxf_handle"]: uid for uid, r in ledger_elems.items() if r.get("dxf_handle")}
    by_name_cls = {}
    by_stem_cls = {}
    by_name = {}
    by_stem = {}
    for uid, r in ledger_elems.items():
        if r.get("dxf_anonymous_seq"):
            # Running-sequence DXF insert names (BLOCK_000, BLOCK_001...) shift when one block is deleted;
            # match them via global nearest-neighbor spatial+family matching instead of running index!
            continue
        nm = r.get("object_name", "")
        stem = _strip_blender_suffix(nm)
        cls_k = (r.get("ifc_class", ""), r.get("family_type", ""))
        by_name_cls[(nm, *cls_k)] = uid
        by_stem_cls.setdefault((stem, *cls_k), uid)
        by_name[nm] = uid
        by_stem.setdefault(stem, uid)

    matched_uids = set()
    matches = []
    added = []
    unmatched = []

    for inc_obj, isig in inc_sigs:
        uid = None
        tier = ""
        nm = isig["object_name"]
        stem = _strip_blender_suffix(nm)
        cls_k = (isig["ifc_class"], isig["family_type"])
        if isig["ifc_guid"] and isig["ifc_guid"] in by_guid:
            uid, tier = by_guid[isig["ifc_guid"]], "IFC_GUID"
        elif isig["revit_element_id"] and isig["revit_element_id"] in by_rvt:
            uid, tier = by_rvt[isig["revit_element_id"]], "REVIT_ID"
        elif isig.get("dxf_handle") and isig["dxf_handle"] in by_dxf:
            uid, tier = by_dxf[isig["dxf_handle"]], "DXF_HANDLE"
        elif not isig.get("dxf_anonymous_seq"):
            if (nm, *cls_k) in by_name_cls:
                uid, tier = by_name_cls[(nm, *cls_k)], "NAME_CLASS"
            elif (stem, *cls_k) in by_stem_cls and by_stem_cls[(stem, *cls_k)] not in matched_uids:
                uid, tier = by_stem_cls[(stem, *cls_k)], "NAME_CLASS"
            elif nm in by_name:
                uid, tier = by_name[nm], "NAME"
            elif stem in by_stem and by_stem[stem] not in matched_uids:
                uid, tier = by_stem[stem], "NAME"

        if uid is not None and uid not in matched_uids:
            matched_uids.add(uid)
            matches.append((uid, inc_obj, isig, tier))
        else:
            unmatched.append((inc_obj, isig))

    # Global ascending-score matching for remaining elements so stationary/identical parts at distance 0
    # ALWAYS lock onto themselves before moved/deleted instances can hijack them!
    remaining_base = [uid for uid in ledger_elems if uid not in matched_uids]
    cand_pairs = []
    for inc_idx, (inc_obj, isig) in enumerate(unmatched):
        ic = Vector(isig["centroid"])
        ie = Vector(isig["extents"])
        ifam = isig.get("family_type") or ""
        for uid in remaining_base:
            brec = ledger_elems[uid]
            if isig["ifc_class"] and brec.get("ifc_class") and isig["ifc_class"] != brec["ifc_class"]:
                continue
            bfam = brec.get("family_type") or ""
            if ifam and bfam and ifam != bfam:
                continue
            bc = Vector(brec["centroid"])
            be = Vector(brec["extents"])
            ext_diff = (ie - be).length
            cent_diff = (ic - bc).length
            if isig["raw_shape_hash"] == brec.get("raw_shape_hash") and cent_diff < 5.0:
                score = cent_diff * 0.1
            elif ext_diff < 0.05 and cent_diff < 1.5:
                score = ext_diff * 10.0 + cent_diff
            else:
                continue
            cand_pairs.append((score, inc_idx, uid))
    cand_pairs.sort(key=lambda item: item[0])
    matched_inc = set()
    for _score, inc_idx, uid in cand_pairs:
        if inc_idx in matched_inc or uid in matched_uids:
            continue
        matched_inc.add(inc_idx)
        matched_uids.add(uid)
        inc_obj, isig = unmatched[inc_idx]
        matches.append((uid, inc_obj, isig, "GEOM_OBB"))
    for inc_idx, pair in enumerate(unmatched):
        if inc_idx not in matched_inc:
            added.append(pair)

    deleted_uids = [uid for uid in ledger_elems if uid not in matched_uids]
    return matches, added, deleted_uids


def _symmetry_matrices_3x3(extents) -> list[np.ndarray]:
    """Generate right-handed local symmetry rotations (sign flips + 90 deg swaps for equal-extent axes)."""
    e = [float(x) for x in extents]
    tol = max(0.004, 0.005 * max(e + [1.0]))
    perms = [(0, 1, 2)]
    if abs(e[0] - e[1]) <= tol:
        perms.append((1, 0, 2))
    if abs(e[1] - e[2]) <= tol:
        perms.append((0, 2, 1))
    if abs(e[0] - e[2]) <= tol:
        perms.extend(((2, 0, 1), (1, 2, 0), (2, 1, 0)))

    eye = np.eye(3, dtype=np.float64)
    mats = []
    for p in dict.fromkeys(perms):
        Rp = eye[:, list(p)].copy()
        if np.linalg.det(Rp) < 0.0:
            Rp[:, 2] = -Rp[:, 2]
        for s0 in (1.0, -1.0):
            for s1 in (1.0, -1.0):
                s2 = s0 * s1
                mats.append(Rp * np.array([s0, s1, s2], dtype=np.float64))
    return mats


def _two_sided_hausdorff(pts_a: np.ndarray, pts_b: np.ndarray) -> float:
    if len(pts_a) == 0 or len(pts_b) == 0:
        return 0.0 if (len(pts_a) == 0 and len(pts_b) == 0) else 1e6
    diff = pts_a[:, None, :] - pts_b[None, :, :]
    d2 = np.sum(diff * diff, axis=2)
    ab = float(np.sqrt(np.max(np.min(d2, axis=1))))
    ba = float(np.sqrt(np.max(np.min(d2, axis=0))))
    return max(ab, ba)


def _best_symmetry_delta(base_rec: dict, inc_sig: dict, tol_m: float):
    """Find the rigid delta matching base->inc with minimum rotation angle; returns ``(same_geom, delta)``."""
    be, ie = Vector(base_rec["extents"]), Vector(inc_sig["extents"])
    ext_diff = (be - ie).length

    # Exact local mesh match => verify object scale & handedness are strictly unchanged (no resize/mirror!)
    # and build the exact pure-rigid world delta (T_i R_i)(T_b R_b)^-1 so rotated square columns and
    # rotated non-uniformly-scaled walls always preserve their remodel without degenerate PCA wobble!
    if base_rec.get("raw_local_hash") and base_rec["raw_local_hash"] == inc_sig.get("raw_local_hash"):
        mb = Matrix(base_rec["raw_world_matrix"])
        mi = Matrix(inc_sig["raw_world_matrix"])
        tb, rb, sb = mb.decompose()
        ti, ri, si = mi.decompose()
        det_b = mb.to_3x3().determinant()
        det_i = mi.to_3x3().determinant()
        same_hand = (det_b * det_i) > 0.0 or (abs(det_b) < 1e-12 and abs(det_i) < 1e-12)
        s_ref = max(abs(sb.x), abs(sb.y), abs(sb.z), 1.0)
        scale_tol = max(1e-4, 0.005 * s_ref)
        scale_ok = same_hand and max(abs(si.x - sb.x), abs(si.y - sb.y), abs(si.z - sb.z)) <= scale_tol
        mb_rigid = Matrix.Translation(tb) @ rb.to_matrix().to_4x4()
        mi_rigid = Matrix.Translation(ti) @ ri.to_matrix().to_4x4()
        delta_rigid = mi_rigid @ mb_rigid.inverted_safe()
        if scale_ok:
            return True, delta_rigid
        return False, delta_rigid

    m_base = Matrix(base_rec.get("raw_geom_matrix") or base_rec["raw_world_matrix"])
    m_inc = Matrix(inc_sig.get("raw_geom_matrix") or inc_sig["raw_world_matrix"])
    m_base_inv = m_base.inverted_safe()

    if ext_diff > max(tol_m * 2.0, 0.005):
        return False, m_inc @ m_base_inv

    b_vol = base_rec.get("mesh_volume_m3")
    i_vol = inc_sig.get("mesh_volume_m3")
    if b_vol is not None and i_vol is not None:
        if abs(float(b_vol) - float(i_vol)) > max(1e-4, 0.01 * max(abs(float(b_vol)), abs(float(i_vol)))):
            return False, m_inc @ m_base_inv

    b_pts = np.array(base_rec.get("canonical_sample") or (), dtype=np.float64)
    i_pts = np.array(inc_sig.get("canonical_sample") or (), dtype=np.float64)
    same_hash = (inc_sig["raw_shape_hash"] == base_rec.get("raw_shape_hash"))

    # Detect stationary-element local geometry edit (object world matrix unchanged AND either centroid or
    # outer world AABB stayed put while local mesh changed): reject bogus 90/180-deg flip symmetries that
    # would misclassify a mirrored door/window opening as flipping an entire wall inside-out!
    stationary_in_place = False
    if base_rec.get("raw_world_matrix") and inc_sig.get("raw_world_matrix"):
        mb_w = Matrix(base_rec["raw_world_matrix"])
        mi_w = Matrix(inc_sig["raw_world_matrix"])
        dw = mi_w @ mb_w.inverted_safe()
        cent_shift = (Vector(base_rec["centroid"]) - Vector(inc_sig["centroid"])).length
        aabb_stationary = False
        b_ab = base_rec.get("world_aabb")
        i_ab = inc_sig.get("world_aabb")
        has_aabb = bool(b_ab and i_ab and len(b_ab) == 2 and len(i_ab) == 2)
        if has_aabb:
            aabb_tol = max(tol_m * 4.0, 0.01)
            aabb_diff = max(
                max(abs(float(b_ab[0][k]) - float(i_ab[0][k])) for k in range(3)),
                max(abs(float(b_ab[1][k]) - float(i_ab[1][k])) for k in range(3)),
            )
            aabb_stationary = aabb_diff <= aabb_tol
        # Use outer AABB stationarity when available (a mirrored opening keeps the wall's AABB stationary,
        # whereas rotating a baked-origin square column by 45 deg expands its AABB even though centroid stays fixed!)
        if dw.to_translation().length <= tol_m and dw.to_quaternion().angle <= math.radians(0.25) and (aabb_stationary if has_aabb else cent_shift <= tol_m):
            stationary_in_place = True

    # If canonical point samples are available, verify exact 3D vertex alignment across symmetry candidates
    # and pick the geometrically valid alignment with the MINIMUM rotation angle!
    if len(b_pts) > 0 and len(i_pts) > 0:
        max_allow = max(tol_m * 1.5, 0.003)
        best_delta = None
        best_key = None
        for S in _symmetry_matrices_3x3(base_rec["extents"]):
            # Test mapping base canonical points -> inc canonical frame via S
            rot_b = b_pts @ S.T
            haus = _two_sided_hausdorff(rot_b, i_pts)
            if haus <= max_allow:
                S4 = Matrix((
                    (S[0, 0], S[0, 1], S[0, 2], 0.0),
                    (S[1, 0], S[1, 1], S[1, 2], 0.0),
                    (S[2, 0], S[2, 1], S[2, 2], 0.0),
                    (0.0, 0.0, 0.0, 1.0),
                ))
                cand_delta = m_inc @ S4 @ m_base_inv
                # Reject bogus upside-down Z-inversion flips for baked-origin architectural geometry
                if (cand_delta.to_3x3() @ Vector((0.0, 0.0, 1.0))).z < 0.0:
                    continue
                ang = cand_delta.to_quaternion().angle
                if stationary_in_place and ang > math.radians(1.0):
                    continue
                t_len = cand_delta.to_translation().length
                key = (round(ang, 5), round(haus, 5), round(t_len, 5))
                if best_key is None or key < best_key:
                    best_key = key
                    best_delta = cand_delta
        if best_delta is not None:
            return True, best_delta
        return False, m_inc @ m_base_inv

    # Legacy baseline records without canonical_sample: rely strictly on exact raw_shape_hash
    return same_hash, m_inc @ m_base_inv


def _classify_pair(base_rec: dict, inc_sig: dict, move_tol_m: float):
    """Compare incoming raw element against stored RAW baseline (never against artist's remodeled mesh!)."""
    same_shape, delta = _best_symmetry_delta(base_rec, inc_sig, move_tol_m)
    t_delta = delta.to_translation().length
    rot_angle = delta.to_quaternion().angle
    if not same_shape:
        return "GEOMETRY_CHANGED", delta, t_delta, rot_angle
    if t_delta <= move_tol_m and rot_angle <= math.radians(0.25):
        return "UNCHANGED", delta, t_delta, rot_angle
    return "MOVED_ONLY", delta, t_delta, rot_angle


def _apply_diff_overlay(scene, status_by_obj: dict[str, str]):
    bk = json.loads(scene.get(DIFF_OVERLAY_BACKUP_PROP) or "{}")
    if "objects" not in bk:
        bk = {"objects": bk, "shading": []}
    obj_bk = bk["objects"]
    for oname, bucket in status_by_obj.items():
        o = scene.objects.get(oname)
        if o is None:
            continue
        if oname not in obj_bk:
            obj_bk[oname] = [float(c) for c in o.color]
        o.color = _DIFF_COLORS.get(bucket, (1.0, 1.0, 1.0, 1.0))

    # Switch open 3D solid viewports to OBJECT color so the diff overlay is immediately visible!
    wm = getattr(bpy.context, "window_manager", None)
    if wm is not None and not bk.get("shading"):
        saved_sh = []
        for win in getattr(wm, "windows", ()):
            scr = getattr(win, "screen", None)
            if scr is None:
                continue
            for area in getattr(scr, "areas", ()):
                if area.type == "VIEW_3D":
                    for sp in area.spaces:
                        if sp.type == "VIEW_3D":
                            saved_sh.append(str(sp.shading.color_type))
                            sp.shading.color_type = "OBJECT"
        bk["shading"] = saved_sh
    scene[DIFF_OVERLAY_BACKUP_PROP] = json.dumps(bk)


def clear_diff_overlay(scene) -> dict:
    raw = scene.get(DIFF_OVERLAY_BACKUP_PROP)
    restored = 0
    if isinstance(raw, str) and raw.startswith("{"):
        bk = json.loads(raw)
        obj_bk = bk.get("objects") if isinstance(bk.get("objects"), dict) else bk
        for oname, col in obj_bk.items():
            o = scene.objects.get(oname)
            if o is not None and isinstance(col, list) and len(col) == 4:
                o.color = tuple(col)
                restored += 1
        saved_sh = bk.get("shading") if isinstance(bk, dict) else None
        if isinstance(saved_sh, list) and saved_sh:
            wm = getattr(bpy.context, "window_manager", None)
            idx = 0
            if wm is not None:
                for win in getattr(wm, "windows", ()):
                    scr = getattr(win, "screen", None)
                    if scr is None:
                        continue
                    for area in getattr(scr, "areas", ()):
                        if area.type == "VIEW_3D":
                            for sp in area.spaces:
                                if sp.type == "VIEW_3D" and idx < len(saved_sh):
                                    sp.shading.color_type = saved_sh[idx]
                                    idx += 1
        scene.pop(DIFF_OVERLAY_BACKUP_PROP, None)
    return {"restored_colors": restored}


def _clone_nondestructive_modifiers(src_obj, dst_obj):
    for mod in src_obj.modifiers:
        attrs = _CLONABLE_MOD_ATTRS.get(mod.type)
        if not attrs:
            continue
        if any(m.name == mod.name and m.type == mod.type for m in dst_obj.modifiers):
            continue
        nm = dst_obj.modifiers.new(mod.name, mod.type)
        for attr in attrs:
            if hasattr(mod, attr) and hasattr(nm, attr):
                try:
                    setattr(nm, attr, getattr(mod, attr))
                except Exception:
                    pass


def _ancestor_depth(obj) -> int:
    d, cur = 0, getattr(obj, "parent", None)
    while cur is not None and d < 64:
        d += 1
        cur = getattr(cur, "parent", None)
    return d


def inspect_revision_diff(scene, *, source_path=None, staging_collection=None, move_tol_m=0.002, show_overlay=False) -> dict:
    """Read-only 3-way structural diff comparing Rev 2 against stored raw architect baseline."""
    _flush_view_layer()
    ledger = load_sync_ledger(scene)
    elems = ledger.get("elements") or {}
    if not elems:
        raise ValueError("No BIM/CAD sync baseline registered on scene; run REGISTER_BASELINE first.")

    inc_objs, cleanup_state = _load_incoming_revision_objects(
        scene, source_path=source_path, staging_collection=staging_collection,
        cad_source_scales=ledger.get("cad_source_scales"),
        cad_format_scales=ledger.get("cad_format_scales"),
        cad_unit_scale_m=ledger.get("cad_unit_scale_m"),
    )
    try:
        lookup = _build_scene_lookup(scene)
        inc_sigs = [(o, _element_signature(o)) for o in inc_objs]
        matches, added, deleted_uids = _match_incoming_to_baseline(elems, inc_sigs)
        buckets = {"UNCHANGED": [], "MOVED_ONLY": [], "GEOMETRY_CHANGED": [], "ADDED": [], "DELETED": []}
        overlay = {}

        for uid, _inc_obj, isig, tier in matches:
            brec = elems[uid]
            status, _delta, t_d, r_a = _classify_pair(brec, isig, move_tol_m)
            live_o = _lookup_live_obj(lookup, uid, brec)
            rec_out = {
                "sync_uid": uid, "object": live_o.name if live_o else brec.get("object_name"),
                "match_tier": tier, "remodel_state": str(live_o.get("angelo_remodel_state") or "RAW") if live_o else "MISSING",
                "translation_m": round(t_d, 4), "rotation_deg": round(math.degrees(r_a), 2),
            }
            buckets[status].append(rec_out)
            if live_o is not None:
                overlay[live_o.name] = status

        for _inc_obj, isig in added:
            buckets["ADDED"].append({"name": isig["object_name"], "ifc_class": isig["ifc_class"], "family_type": isig["family_type"]})

        for uid in deleted_uids:
            brec = elems[uid]
            live_o = _lookup_live_obj(lookup, uid, brec)
            buckets["DELETED"].append({"sync_uid": uid, "object": live_o.name if live_o else brec.get("object_name")})
            if live_o is not None:
                overlay[live_o.name] = "DELETED"

        if show_overlay and overlay:
            _apply_diff_overlay(scene, overlay)

        return {
            "baseline_revision": ledger.get("revision_id"),
            "counts": {k: len(v) for k, v in buckets.items()},
            "preserved_remodeled_count": sum(
                1 for k in ("UNCHANGED", "MOVED_ONLY") for item in buckets[k] if item.get("remodel_state") in {"CLEANED", "REMODELED", "LOCKED"}
            ),
            "buckets": {k: v[:24] for k, v in buckets.items()},
            "overlay_applied": bool(show_overlay and overlay),
        }
    finally:
        _cleanup_temp_collection(cleanup_state)


def apply_revision_sync(
    scene, *, source_path=None, staging_collection=None, revision_id=None,
    move_tol_m=0.002, quarantine_deleted=True, auto_instance_added=True,
    preserve_remodeled_backup=True, allow_mass_delete=False, show_overlay=False, dry_run=True,
) -> dict:
    """3-way override-preserving revision sync: protects unchanged & moved remodeled work, updates only diffs."""
    if dry_run:
        # Strict dry-run: never mutate scene object colors even if show_overlay was requested.
        diff = inspect_revision_diff(
            scene, source_path=source_path, staging_collection=staging_collection,
            move_tol_m=move_tol_m, show_overlay=False,
        )
        return {"dry_run": True, **diff}

    ledger = load_sync_ledger(scene)
    elems = ledger.get("elements") or {}
    if not elems:
        raise ValueError("No BIM/CAD sync baseline registered on scene; run REGISTER_BASELINE first.")

    inc_objs, cleanup_state = _load_incoming_revision_objects(
        scene, source_path=source_path, staging_collection=staging_collection,
        cad_source_scales=ledger.get("cad_source_scales"),
        cad_format_scales=ledger.get("cad_format_scales"),
        cad_unit_scale_m=ledger.get("cad_unit_scale_m"),
    )
    changed = []
    counts = {"UNCHANGED": 0, "MOVED_ONLY": 0, "GEOMETRY_CHANGED": 0, "ADDED": 0, "DELETED": 0}
    preserved_remodeled = 0
    needs_remodel = []
    locked_skipped = []
    overlay = {}

    try:
        lookup = _build_scene_lookup(scene)
        _flush_view_layer()
        inc_sigs = [(o, _element_signature(o)) for o in inc_objs]
        matches, added, deleted_uids = _match_incoming_to_baseline(elems, inc_sigs)

        # Pre-flight mass-deletion safety guard BEFORE any scene mutations
        if len(elems) >= 4 and len(deleted_uids) > len(elems) * 0.5 and not allow_mass_delete:
            raise ValueError(
                f"Refusing sync: {len(deleted_uids)}/{len(elems)} tracked elements would be deleted (>50%). "
                "Verify the incoming revision file or pass allow_mass_delete=True."
            )

        # Pre-classify all matches and snapshot pre-sync state for exact hierarchy updates & atomic rollback on error!
        classified = []
        moved_live_objs = set()
        deleted_set = set(deleted_uids)
        for uid, inc_obj, isig, _tier in matches:
            brec = elems[uid]
            status, delta, _td, _ra = _classify_pair(brec, isig, move_tol_m)
            live_o = _lookup_live_obj(lookup, uid, brec)
            classified.append((uid, inc_obj, isig, brec, status, delta, live_o))
            if status in {"MOVED_ONLY", "GEOMETRY_CHANGED"} and live_o is not None:
                moved_live_objs.add(live_o)

        orig_ledger_raw = scene.get(SYNC_LEDGER_PROP)
        orig_summary_raw = scene.get(SYNC_SUMMARY_PROP)
        pre_world = {}
        rollback_snap = []
        for o in scene.objects:
            if is_internal_sync_object(o):
                continue
            pre_world[o] = o.matrix_world.copy()
            rollback_snap.append((
                o, o.matrix_world.copy(), o.data,
                o.get("angelo_remodel_state"), o.get("angelo_raw_mesh_hash"),
                list(o.users_collection), bool(o.hide_viewport), bool(o.hide_render),
            ))
        created_during_sync = []
        created_meshes_during_sync = []
        deferred_old_meshes = []
        deferred_delete_objs = []

        try:
            # Group classified objects top-down by ancestor depth and flush view_layer between depths so
            # parented children keep exact world deltas (independent child moves & UNCHANGED children stay pinned!).
            by_depth: dict[int, list] = {}
            for item in classified:
                d = _ancestor_depth(item[6]) if item[6] is not None else 0
                by_depth.setdefault(d, []).append(item)

            for depth_lvl in sorted(by_depth):
                if depth_lvl > 0:
                    _flush_view_layer()
                for uid, inc_obj, isig, brec, status, delta, live_o in by_depth[depth_lvl]:
                    counts[status] += 1
                    if live_o is None:
                        continue
                    rstate = str(live_o.get("angelo_remodel_state") or "RAW")
                    overlay[live_o.name] = status

                    if status == "UNCHANGED":
                        # If an ancestor moved, keep this UNCHANGED child pinned at its original world pose!
                        anc = getattr(live_o, "parent", None)
                        anc_moved = False
                        while anc is not None:
                            if anc in moved_live_objs:
                                anc_moved = True
                                break
                            anc = getattr(anc, "parent", None)
                        if anc_moved and live_o in pre_world:
                            live_o.matrix_world = pre_world[live_o]
                        if rstate in {"CLEANED", "REMODELED", "LOCKED"}:
                            preserved_remodeled += 1
                        continue

                    if status == "MOVED_ONLY":
                        base_mw = pre_world.get(live_o, live_o.matrix_world)
                        live_o.matrix_world = delta @ base_mw
                        elems[uid].update({
                            "raw_world_matrix": isig["raw_world_matrix"],
                            "raw_geom_matrix": isig["raw_geom_matrix"],
                            "world_aabb": isig["world_aabb"],
                            "centroid": isig["centroid"],
                        })
                        if rstate in {"CLEANED", "REMODELED", "LOCKED"}:
                            preserved_remodeled += 1
                        changed.append(live_o.name)
                        continue

                    # GEOMETRY_CHANGED: honor LOCKED protection!
                    if rstate == "LOCKED":
                        preserved_remodeled += 1
                        locked_skipped.append(live_o.name)
                        continue

                    # Always archive a hidden backup into _BIM_Sync_Previous whenever GEOMETRY_CHANGED replaces
                    # live_o.data (when preserve_remodeled_backup=True), so pre-baseline Edit Mode modeling,
                    # surface work, shape keys, or post-baseline remodels are NEVER silently deleted!
                    if preserve_remodeled_backup:
                        prev_col = bpy.data.collections.get("_BIM_Sync_Previous") or bpy.data.collections.new("_BIM_Sync_Previous")
                        if prev_col.name not in scene.collection.children:
                            scene.collection.children.link(prev_col)
                        bk_obj = live_o.copy()
                        bk_obj.name = f"{live_o.name}_PrevRemodel"
                        bk_obj.data = live_o.data.copy()
                        # Strip sync identifiers so backup can NEVER hijack future sync lookups
                        for prop_k in ("angelo_sync_uid", "angelo_ifc_guid", "angelo_revit_element_id", "angelo_dxf_handle"):
                            if prop_k in bk_obj:
                                del bk_obj[prop_k]
                        bk_obj["angelo_remodel_state"] = "BACKUP"
                        bk_obj.hide_viewport = True
                        bk_obj.hide_render = True
                        prev_col.objects.link(bk_obj)
                        created_during_sync.append(bk_obj)

                    saved_mats = list(live_o.data.materials)
                    new_me = inc_obj.data.copy()
                    new_me.materials.clear()
                    for mt in saved_mats:
                        new_me.materials.append(mt)
                    old_me = live_o.data
                    live_o.data = new_me
                    live_o.matrix_world = inc_obj.matrix_world.copy()
                    created_meshes_during_sync.append(new_me)
                    deferred_old_meshes.append(old_me)
                    live_o["angelo_remodel_state"] = "NEEDS_REMODEL"
                    live_o["angelo_raw_mesh_hash"] = isig["raw_shape_hash"]
                    live_o["angelo_raw_surface_hash"] = _surface_work_hash(live_o)
                    elems[uid].update({**isig, "sync_uid": uid, "remodel_state": "NEEDS_REMODEL", "raw_surface_hash": live_o["angelo_raw_surface_hash"]})
                    needs_remodel.append(live_o.name)
                    changed.append(live_o.name)

            # Flush view layer so moved masters have final world transforms before building family_masters!
            _flush_view_layer()

            # Build family+shape master lookup AFTER geometry updates (excluding GEOMETRY_CHANGED/NEEDS_REMODEL/DELETED)
            family_masters = {}  # (fam, raw_shape_hash) -> (live_master_obj, updated_brec)
            if auto_instance_added:
                for uid, brec in elems.items():
                    if uid in deleted_set:
                        continue
                    fam = str(brec.get("family_type") or "")
                    rsh = str(brec.get("raw_shape_hash") or "")
                    if not fam or not rsh:
                        continue
                    live_m = _lookup_live_obj(lookup, uid, brec)
                    if live_m is not None and live_m.type == "MESH" and live_m.get("angelo_remodel_state") in {"CLEANED", "REMODELED", "LOCKED"}:
                        family_masters.setdefault((fam, rsh), (live_m, brec))

            # ADDED: link new architect elements into scene (detach temp parent to preserve exact world pose!)
            for idx, (inc_obj, isig) in enumerate(added):
                counts["ADDED"] += 1
                new_uid = _stable_uid(isig, len(elems) + idx)
                inc_mw = inc_obj.matrix_world.copy()
                new_obj = inc_obj.copy()
                new_obj.parent = None
                fam = isig.get("family_type") or ""
                rsh = isig.get("raw_shape_hash") or ""
                master_entry = family_masters.get((fam, rsh)) if (auto_instance_added and fam and rsh) else None
                instanced_ok = False
                if master_entry is not None:
                    master_obj, master_brec = master_entry
                    same_master, delta_from_master = _best_symmetry_delta(master_brec, isig, move_tol_m)
                    if same_master:
                        new_obj.data = master_obj.data
                        new_obj.matrix_world = delta_from_master @ master_obj.matrix_world
                        _clone_nondestructive_modifiers(master_obj, new_obj)
                        new_obj["angelo_remodel_state"] = "REMODELED"
                        instanced_ok = True
                if not instanced_ok:
                    new_obj.data = inc_obj.data.copy()
                    new_obj.matrix_world = inc_mw
                    new_obj["angelo_remodel_state"] = "RAW"
                    needs_remodel.append(new_obj.name)
                new_obj["angelo_sync_uid"] = new_uid
                new_obj["angelo_raw_mesh_hash"] = isig["raw_shape_hash"]
                new_obj["angelo_raw_surface_hash"] = _surface_work_hash(new_obj)
                new_obj["angelo_cad_imported"] = True
                scene.collection.objects.link(new_obj)
                created_during_sync.append(new_obj)
                elems[new_uid] = {**isig, "object_name": new_obj.name, "sync_uid": new_uid, "remodel_state": str(new_obj["angelo_remodel_state"])}
                overlay[new_obj.name] = "ADDED"
                changed.append(new_obj.name)

            # DELETED: honor LOCKED protection; otherwise quarantine safely instead of silent data loss
            for uid in deleted_uids:
                brec = elems.get(uid)
                if not brec:
                    continue
                live_o = _lookup_live_obj(lookup, uid, brec)
                if live_o is not None and str(live_o.get("angelo_remodel_state") or "RAW") == "LOCKED":
                    preserved_remodeled += 1
                    locked_skipped.append(live_o.name)
                    continue
                counts["DELETED"] += 1
                elems.pop(uid, None)
                if live_o is None:
                    continue
                if quarantine_deleted:
                    qcol = bpy.data.collections.get("_BIM_Sync_Quarantine") or bpy.data.collections.new("_BIM_Sync_Quarantine")
                    if qcol.name not in scene.collection.children:
                        scene.collection.children.link(qcol)
                    for c in list(live_o.users_collection):
                        c.objects.unlink(live_o)
                    qcol.objects.link(live_o)
                    live_o.hide_viewport = True
                    live_o.hide_render = True
                    live_o["angelo_remodel_state"] = "QUARANTINED"
                    overlay[live_o.name] = "DELETED"
                else:
                    deferred_delete_objs.append(live_o)
                changed.append(brec.get("object_name", uid))

            eff_rev = str(revision_id).strip() if revision_id else _next_revision_id(str(ledger.get("revision_id") or "rev_1"))
            ledger["revision_id"] = eff_rev
            if source_path:
                ledger["source_path"] = str(source_path)
            save_sync_ledger(scene, ledger)
            if show_overlay and overlay:
                _apply_diff_overlay(scene, overlay)
            for del_o in deferred_delete_objs:
                try:
                    bpy.data.objects.remove(del_o, do_unlink=True)
                except Exception:
                    pass
            for old_me in deferred_old_meshes:
                try:
                    if old_me.users == 0:
                        bpy.data.meshes.remove(old_me)
                except Exception:
                    pass
        except Exception:
            # Atomic rollback so a failed sync never leaves half-moved objects that double-move on retry!
            for c_obj in created_during_sync:
                try:
                    c_data = getattr(c_obj, "data", None)
                    bpy.data.objects.remove(c_obj, do_unlink=True)
                    if c_data is not None and getattr(c_data, "users", 1) == 0:
                        bpy.data.meshes.remove(c_data)
                except Exception:
                    pass
            rb_by_depth: dict[int, list] = {}
            for item in rollback_snap:
                rb_by_depth.setdefault(_ancestor_depth(item[0]), []).append(item)
            for d_rb in sorted(rb_by_depth):
                if d_rb > 0:
                    _flush_view_layer()
                for o, mw, data_b, st_b, mh_b, cols_b, hv_b, hr_b in rb_by_depth[d_rb]:
                    try:
                        if o.name not in bpy.data.objects:
                            continue
                        o.data = data_b
                        o.matrix_world = mw
                        o.hide_viewport = hv_b
                        o.hide_render = hr_b
                        if st_b is None:
                            o.pop("angelo_remodel_state", None)
                        else:
                            o["angelo_remodel_state"] = st_b
                        if mh_b is None:
                            o.pop("angelo_raw_mesh_hash", None)
                        else:
                            o["angelo_raw_mesh_hash"] = mh_b
                        for c in list(o.users_collection):
                            if c not in cols_b:
                                c.objects.unlink(o)
                        for c in cols_b:
                            if o.name not in c.objects:
                                c.objects.link(o)
                    except Exception:
                        pass
            for c_me in created_meshes_during_sync:
                try:
                    if getattr(c_me, "users", 1) == 0:
                        bpy.data.meshes.remove(c_me)
                except Exception:
                    pass
            if orig_ledger_raw is None:
                scene.pop(SYNC_LEDGER_PROP, None)
            else:
                scene[SYNC_LEDGER_PROP] = orig_ledger_raw
            if orig_summary_raw is None:
                scene.pop(SYNC_SUMMARY_PROP, None)
            else:
                scene[SYNC_SUMMARY_PROP] = orig_summary_raw
            _flush_view_layer()
            raise

        return {
            "dry_run": False, "revision_id": ledger["revision_id"], "counts": counts,
            "preserved_remodeled_count": preserved_remodeled,
            "locked_skipped": locked_skipped[:24],
            "needs_remodel": needs_remodel[:32], "changed": changed,
        }
    finally:
        _cleanup_temp_collection(cleanup_state)
