# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Conform Blender execution engine: 3D/2D/Hybrid solve, hardened rig refit, and attachments."""

import inspect, json, os, re
from pathlib import Path

import bpy, numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import (
    action_edit_context, char_conform_aperture3d as aperture3d, char_conform_landmarks as lm_mod, char_conform_mesh3d as mesh3d,
    char_conform_overlay as overlay, char_conform_pin_modal as pin_modal, char_conform_regions as regions_mod,
    char_conform_sil2d as sil2d, char_conform_transfer as xfer, mesh_buffers, owned_paths, policy_deny_read, ref_board_overlay as ref_ov, rig_edit,
)
from .char_conform_pin_modal import ANGELO_OT_char_conform_pin_modal  # noqa: F401
from .char_conform_spec import (BACKUP_SHAPE_KEY, CONFORM_PROP, CONFORM_SHAPE_KEY, PIN_META_PROP, PROJECTION_STIFFNESS, REF_IMAGE_VIEWS, validate_landmark_pairs)
from .cloth_refit_align import infer_body_frame
from .cloth_refit_pipeline import _mesh_world_arrays, run_avatar_refit
from .cloth_refit_poses import armature_bones_world
from .cloth_refit_weights import find_body_armature
from .ui_text import rpt_, n_
from .display_text import Text

RIG_BACKUP_PROP, DEFAULT_LOCK_VG = "angelo_conform_rig_backup_v1", "angelo_conform_lock"
_STAGED_PREFIX_RE = re.compile(r"^__angelo_copy_[0-9a-fA-F]+_")
_RIGID_NAME_RE = re.compile(r"(eye|eyeball|cornea|iris|pupil|sclera|teeth|tooth|gum)", re.I)
_ATTACH_NAME_RE = re.compile(r"(eye|eyeball|lash|brow|teeth|tooth|gum|tongue|cornea|iris|pupil|scalp|hair.?cap|tear)", re.I)
_TEETH_NAME_RE = re.compile(r"(teeth|tooth|gum)", re.I)
_EYE_NAME_RE = re.compile(r"(eye|eyeball|cornea|iris|pupil|sclera)", re.I)
_ROOT_BONE_RE = re.compile(r"^(root|armature|master|global|placement|cog_root)$", re.I)


def clean_name(name): return _STAGED_PREFIX_RE.sub("", str(name or ""))

def parse_json_prop(owner, key, default):
    raw = owner.get(key) if owner is not None else None
    if isinstance(raw, type(default)): return raw
    try:
        parsed = json.loads(raw) if isinstance(raw, str) and raw.strip() else default
        return parsed if isinstance(parsed, type(default)) else default
    except (ValueError, TypeError): return default


def _filter_kwargs(fn, kwargs):
    sig = inspect.signature(fn)
    return dict(kwargs) if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()) else {k: v for k, v in kwargs.items() if k in sig.parameters}


def _world_to_local(obj, pts_world):
    if abs(float(obj.matrix_world.determinant())) < 1e-12:
        raise ValueError(Text(n_("Object '{name}' has a singular world transform"), name=obj.name))
    inv = np.array(obj.matrix_world.inverted(), dtype=np.float64)
    return np.asarray(pts_world, dtype=np.float64) @ inv[:3, :3].T + inv[:3, 3]


def _extract_mesh_uvs(obj, *, per_tri=False):
    mesh, uv_layer = obj.data, obj.data.uv_layers.active
    if uv_layer is None:
        raise ValueError(Text(n_("Match by UVs requires an active UV map on '{name}'"), name=obj.name))
    n_l = len(mesh.loops); buf = np.empty(n_l * 2, dtype=np.float32)
    uv_layer.data.foreach_get("uv", buf); uv_all = buf.reshape(n_l, 2).astype(np.float64)
    if per_tri:
        mesh.calc_loop_triangles(); lt = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", lt); return uv_all[lt.reshape(-1, 3)]
    vi = np.empty(n_l, dtype=np.int32); mesh.loops.foreach_get("vertex_index", vi)
    out = np.zeros((len(mesh.vertices), 2), dtype=np.float64); out[vi[::-1]] = uv_all[::-1]
    return out


def _build_bvh(verts, tris):
    return BVHTree.FromPolygons([Vector(tuple(map(float, p))) for p in verts], [tuple(map(int, t)) for t in tris], all_triangles=True)


def _make_bvh_nearest_query(tgt_verts, tgt_tris, *, with_tri=False):
    from .bvh_nearest import try_native_bvh_nearest
    if (native := try_native_bvh_nearest(tgt_verts, tgt_tris, with_tri=with_tri)) is not None:
        return native
    find = _build_bvh(tgt_verts, tgt_tris).find_nearest

    def _query(pts):
        arr = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
        out_p, out_n = np.empty_like(arr), np.empty_like(arr)
        out_t = np.full(len(arr), -1, dtype=np.int64) if with_tri else None
        for i, pt in enumerate(arr):
            loc, nrm, idx, _d = find(Vector((float(pt[0]), float(pt[1]), float(pt[2]))))
            if loc is None: out_p[i], out_n[i] = pt, (0.0, 0.0, 1.0)
            else:
                out_p[i], nl = (loc.x, loc.y, loc.z), nrm.length
                out_n[i] = (nrm.x / nl, nrm.y / nl, nrm.z / nl) if nl > 1e-8 else (0.0, 0.0, 1.0)
                if with_tri: out_t[i] = int(idx)
        return (out_p, out_n, out_t) if with_tri else (out_p, out_n)
    return _query
def _fit_eyeball_spheres(att_objs, mid_x):
    out = {}
    for ao in (att_objs or ()):
        if ao is None or ao.type != "MESH" or not _RIGID_NAME_RE.search(ao.name) or _TEETH_NAME_RE.search(ao.name): continue
        sp = aperture3d.fit_eyeball_sphere(_mesh_world_arrays(ao)[0])
        if sp is not None: out["L" if float(sp[0][0]) >= float(mid_x) else "R"] = (sp[0], sp[1])
    return out or None
def validate_reference_images(ref_images):
    """Validate explicit ``reference_images`` file paths against deny-read policy and ownership."""
    out = {}
    for raw_v, raw_p in dict(ref_images or {}).items():
        if raw_p is None: continue
        vid = str(raw_v).strip().lower()
        if vid not in REF_IMAGE_VIEWS:
            raise ValueError(Text(n_("Unsupported reference view '{view}'"), view=str(raw_v)))
        p = Path(os.path.abspath(os.path.expanduser(str(raw_p).strip()))); real = Path(os.path.realpath(p))
        if policy_deny_read.denies(p) or policy_deny_read.denies(real):
            raise policy_deny_read.Denied(policy_deny_read.TOOL_DENIED)
        if p.is_symlink() and not (owned_paths.document_folder(real) or owned_paths.may_write(real)):
            raise ValueError(Text(n_("Reference image symlink outside permitted folders: '{name}'"), name=p.name))
        if not p.is_file():
            raise ValueError(Text(n_("Reference image file not found: '{name}'"), name=p.name))
        out[vid] = p
    return out
def find_ref_empty(scene, vid):
    want = f"angelo_ref_{str(vid).lower()}"
    return None if scene is None else next((o for o in scene.objects if o.name.lower() == want and o.type == "EMPTY" and getattr(o, "empty_display_type", "") == "IMAGE" and getattr(o, "data", None) is not None), None)
def _extract_img_fg_cov(img, *, with_luma=False):
    fg = ref_ov._extract_image_foreground(img)
    if fg is None: return (None, None, None) if with_luma else (None, None)
    cov_fn = getattr(ref_ov, "_extract_image_coverage", None)
    cov = np.asarray(fg.astype(np.float32) if (not callable(cov_fn) or (c := cov_fn(img)) is None) else c, dtype=np.float32)
    if not with_luma: return fg, cov
    luma = None
    try:
        w, h = int(img.size[0]), int(img.size[1])
        if w > 0 and h > 0 and len(img.pixels) == w * h * 4:
            buf = np.empty(w * h * 4, dtype=np.float32); img.pixels.foreach_get(buf)
            px = buf.reshape(h, w, 4); luma = (0.299 * px[..., 0] + 0.587 * px[..., 1] + 0.114 * px[..., 2]).astype(np.float32)
    except Exception: luma = None
    return fg, cov, luma
def _collect_view_masks(src_verts, scene, reference_images, resolution=320):
    if reference_images:
        masks, covs, lumas = {}, {}, {}
        for vid, path in validate_reference_images(reference_images).items():
            before = {im.session_uid for im in bpy.data.images}
            img = bpy.data.images.load(str(path), check_existing=True)
            try:
                fg, cov, luma = _extract_img_fg_cov(img, with_luma=True)
                if fg is not None:
                    fg = sil2d.clean_mask_specks(fg)
                    if np.any(fg):
                        masks[vid], covs[vid] = fg, cov
                        if luma is not None and luma.shape == fg.shape: lumas[vid] = luma
                        if vid == "front" and (jm := sil2d.sdf_mod.extract_front_jaw_from_image(img, fg)) is not None: covs["front_jaw"] = jm
            finally:
                if img.session_uid not in before: bpy.data.images.remove(img)
        if lumas: covs["_native_luma"] = lumas
        return masks, None, covs
    if scene is None: return {}, None, {}
    specs = {}
    has_ret_cov = "return_coverage" in inspect.signature(sil2d.project_ref_empties).parameters
    for vid in REF_IMAGE_VIEWS:
        emp = find_ref_empty(scene, vid)
        fg, cov, luma = _extract_img_fg_cov(emp.data, with_luma=True) if emp is not None else (None, None, None)
        if fg is not None:
            jm = sil2d.sdf_mod.extract_front_jaw_from_image(emp.data, sil2d.clean_mask_specks(fg)) if vid == "front" else None
            base = (fg, float(getattr(emp, "empty_display_size", 1.0)), tuple(float(c) for c in getattr(emp, "empty_image_offset", (-0.5, -0.5))), np.array(emp.matrix_world, dtype=np.float64))
            specs[vid] = base + (cov, jm, luma) if has_ret_cov else base
    if not specs: return {}, None, {}
    if has_ret_cov:
        masks, covs, bounds = sil2d.project_ref_empties(src_verts, specs, resolution=resolution, return_coverage=True)
        return masks, bounds, covs
    masks, bounds = sil2d.project_ref_empties(src_verts, specs, resolution=resolution)
    return masks, bounds, (getattr(masks, "coverage_masks", None) or {})


def _is_rigid_socket(obj, world_verts):
    if _RIGID_NAME_RE.search(obj.name): return True
    if len(world_verts) < 8: return False
    r = np.linalg.norm(world_verts - world_verts.mean(axis=0)[None, :], axis=1); rm = float(np.mean(r))
    return rm > 1e-4 and (1.0 - float(np.std(r)) / rm) > 0.85


def _apply_mesh_and_shape_keys(source_obj, src_world, dst_world, edges, *,
                               transfer_shape_keys=True, write_as_shape_key=False, pre_matrix_world=None,
                               eye_spheres=None, head_frame=None):
    if eye_spheres:
        from . import char_conform_aperture3d as ap3d
        dst_world = ap3d.enforce_eyeball_clearance(dst_world, eye_spheres, head_frame)
    dst_local = _world_to_local(source_obj, dst_world)
    if not np.all(np.isfinite(dst_local)):
        raise ValueError(Text(n_("Character Conform produced non-finite coordinates")))
    mesh, n = source_obj.data, len(source_obj.data.vertices)
    sk = mesh.shape_keys
    src_buf = np.empty(n * 3, dtype=np.float32)
    (sk.key_blocks[0].data if sk is not None and len(sk.key_blocks) >= 1 else mesh.vertices).foreach_get("co", src_buf)
    if sk is None:
        source_obj.shape_key_add(name="Basis", from_mix=False); sk = mesh.shape_keys
    if write_as_shape_key:
        kb = sk.key_blocks.get(CONFORM_SHAPE_KEY) or source_obj.shape_key_add(name=CONFORM_SHAPE_KEY, from_mix=False)
        kb.data.foreach_set("co", dst_local.astype(np.float32).ravel())
        kb.slider_min, kb.slider_max, kb.value = 0.0, 1.0, 1.0
        mesh.update(); return 0
    backup = sk.key_blocks.get(BACKUP_SHAPE_KEY) or source_obj.shape_key_add(name=BACKUP_SHAPE_KEY, from_mix=False)
    backup.data.foreach_set("co", src_buf); backup.value = 0.0
    kbs = [kb for kb in sk.key_blocks[1:] if kb.name not in (BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY)] if transfer_shape_keys else []
    if kbs:
        mw_r = np.array(source_obj.matrix_world, dtype=np.float64) if pre_matrix_world is None else pre_matrix_world
        inv_w = np.array(source_obj.matrix_world.inverted(), dtype=np.float64)
        buf, stack_w = np.empty(n * 3, dtype=np.float32), np.empty((len(kbs), n, 3), dtype=np.float64)
        for i, kb in enumerate(kbs):
            kb.data.foreach_get("co", buf)
            stack_w[i] = buf.reshape(n, 3).astype(np.float64) @ mw_r[:3, :3].T + mw_r[:3, 3]
        new_w = xfer.transfer_shape_key_deltas(src_world, dst_world, edges, stack_w)
        for i, kb in enumerate(kbs):
            kb.data.foreach_set("co", (new_w[i] @ inv_w[:3, :3].T + inv_w[:3, 3]).astype(np.float32).ravel())
    flat_dst = dst_local.astype(np.float32).ravel()
    sk.key_blocks[0].data.foreach_set("co", flat_dst); mesh_buffers.write_positions(mesh, flat_dst); mesh.update()
    return len(kbs)


def _mirror_bone_name(name):
    for a, b in ((".L", ".R"), ("_L", "_R"), (".l", ".r"), ("_l", "_r")):
        if name.endswith(a): return name[:-len(a)] + b
    for a, b in (("_L_", "_R_"), (".L.", ".R."), ("_l_", "_r_"), (".l.", ".r."), ("Left", "Right"), ("left", "right")):
        if a in name: return name.replace(a, b, 1)
    return None


def _bone_jacobian_rots(field, mids, lens):
    k, eps = len(mids), np.maximum(1e-3, 0.05 * np.maximum(lens, 0.01))
    probes = np.empty((k * 4, 3), dtype=np.float64)
    z = np.zeros(k)
    probes[0::4], probes[1::4], probes[2::4], probes[3::4] = mids, mids + np.column_stack([eps, z, z]), mids + np.column_stack([z, eps, z]), mids + np.column_stack([z, z, eps])
    ev = xfer.eval_deformation_field(field, probes); f0 = ev[0::4]
    jm = np.stack([(ev[1::4] - f0) / eps[:, None], (ev[2::4] - f0) / eps[:, None], (ev[3::4] - f0) / eps[:, None]], axis=2)
    u, _s, vt = np.linalg.svd(jm)
    fix = np.ones((k, 3), dtype=np.float64); fix[np.linalg.det(u) * np.linalg.det(vt) < 0.0, 2] = -1.0
    return np.einsum("nij,nj,njk->nik", u, fix, vt)  # i18n: numpy einsum subscript


def _refit_armature(arm_obj, field, *, src_verts=None, dst_verts=None, dst_lm=None, pivot_x=0.0, stage_context=None):
    bones = list(arm_obj.data.bones)
    if not bones: return 0
    names = [b.name for b in bones]
    idx_by, sym_pairs, seen = {n: i for i, n in enumerate(names)}, [], set()
    for name in names:
        opp = _mirror_bone_name(name)
        if opp and opp != name and opp in idx_by and (name, opp) not in seen and (opp, name) not in seen:
            seen.add((name, opp)); sym_pairs.append((idx_by[name], idx_by[opp]))
    order = sorted(range(len(bones)), key=lambda i: (len(bones[i].parent_recursive), i))
    mw, inv_mw = arm_obj.matrix_world, arm_obj.matrix_world.inverted()
    inv_mw3 = np.array(inv_mw.to_3x3(), dtype=np.float64)
    oh = np.array([tuple(mw @ b.head_local) for b in bones], dtype=np.float64)
    ot = np.array([tuple(mw @ b.tail_local) for b in bones], dtype=np.float64)
    z_unit = Vector((0.0, 0.0, 1.0))
    oz_w = np.array([tuple((mw.to_3x3() @ (b.matrix_local.to_3x3() @ z_unit)).normalized()) for b in bones], dtype=np.float64)

    r_kw = _filter_kwargs(xfer.compute_refit_bone_endpoints, {"symmetry_pairs": sym_pairs, "pivot_x": pivot_x, "min_length": 1e-3, "src_verts": src_verts, "dst_verts": dst_verts})
    nh, nt = xfer.compute_refit_bone_endpoints(oh, ot, field, **r_kw)
    if dst_verts is not None and dst_lm is not None:
        from . import rig_transfer_geom as rt_geom
        nh, nt, _ = rt_geom.center_joint_pivots_cross_section(nh, nt, [idx_by.get(b.parent.name, -1) if b.parent else -1 for b in bones], dst_verts, dst_lm, symmetry_pairs=sym_pairs, pivot_x=pivot_x, bone_names=names)
    mean_s = float(field.get("mean_scale", 1.0))

    if src_verts is not None and dst_verts is not None and len(src_verts) >= 4:
        s_lo, s_hi = src_verts.min(axis=0), src_verts.max(axis=0)
        s_diag, s_h = max(float(np.linalg.norm(s_hi - s_lo)), 1e-4), max(float(s_hi[2] - s_lo[2]), 1e-4)
        s_px, d_min_z = float(np.median(src_verts[:, 0])), float(dst_verts[:, 2].min())
        step = max(1, len(src_verts) // 256)
        g_s, g_r, g_t = lm_mod.umeyama_similarity(src_verts[::step], dst_verts[::step])
        for i in order:
            b = bones[i]
            dh = float(np.linalg.norm(np.maximum(0.0, np.maximum(s_lo - oh[i], oh[i] - s_hi))))
            dt = float(np.linalg.norm(np.maximum(0.0, np.maximum(s_lo - ot[i], ot[i] - s_hi))))
            if max(dh, dt) > 0.08 * s_diag:
                p_idx = idx_by.get(b.parent.name) if b.parent is not None else None
                if p_idx is not None:
                    dp = nh[p_idx] - oh[p_idx]; nh[i], nt[i] = oh[i] + dp, ot[i] + dp
                else:
                    nh[i] = lm_mod.apply_similarity(oh[i:i + 1], g_s, g_r, g_t)[0]
                    nt[i] = lm_mod.apply_similarity(ot[i:i + 1], g_s, g_r, g_t)[0]
            if b.parent is None and _ROOT_BONE_RE.match(b.name) and abs(float(oh[i, 2]) - float(s_lo[2])) <= 0.06 * s_h:
                nh[i, 2] = d_min_z
                if abs(float(oh[i, 0]) - s_px) <= 0.03 * s_h: nh[i, 0] = float(pivot_x)
                nt[i] = nh[i] + (ot[i] - oh[i]) * mean_s

    rots = _bone_jacobian_rots(field, 0.5 * (oh + ot), np.linalg.norm(ot - oh, axis=1))
    ctx = action_edit_context._edit_override(stage_context, arm_obj) if stage_context is not None else rig_edit.edit_bones(arm_obj)
    with ctx:
        ebones = arm_obj.data.edit_bones
        backup = {eb.name: [list(eb.head), list(eb.tail), float(eb.roll)] for eb in ebones}
        arm_obj.data[RIG_BACKUP_PROP] = json.dumps(backup)
        for i in order:
            eb = ebones.get(names[i])
            if eb is None: continue
            h_l, t_l = inv_mw @ Vector(tuple(map(float, nh[i]))), inv_mw @ Vector(tuple(map(float, nt[i])))
            if eb.use_connect and eb.parent is not None:
                eb.tail = t_l
                if (eb.tail - eb.head).length < 1e-3:
                    dv = t_l - h_l
                    eb.tail = eb.head + (dv.normalized() if dv.length > 1e-6 else Vector((0.0, 0.0, 1.0))) * 1e-3
            else:
                eb.head, eb.tail = h_l, t_l
                if (eb.tail - eb.head).length < 1e-3: eb.tail = eb.head + Vector((0.0, 0.0, 1e-3))
            z_l = inv_mw3 @ (rots[i] @ oz_w[i])
            if np.all(np.isfinite(z_l)) and float(np.linalg.norm(z_l)) > 1e-6:
                eb.align_roll(Vector(tuple(map(float, z_l))))
            else:
                eb.roll = backup[eb.name][2]
    if getattr(arm_obj, "pose", None) is not None:
        for pb in arm_obj.pose.bones:
            for con in pb.constraints:
                if con.type == "STRETCH_TO": con.rest_length = 0.0
    return len(bones)


def _read_lock_vg_weights(source_obj, lock_vertex_group):
    n = len(source_obj.data.vertices)
    vg_name = (DEFAULT_LOCK_VG if DEFAULT_LOCK_VG in source_obj.vertex_groups else None) if lock_vertex_group is None else lock_vertex_group
    if not vg_name: return np.zeros(n, dtype=np.float64), None
    vg = source_obj.vertex_groups.get(vg_name)
    if vg is None: raise ValueError(Text(n_("Lock vertex group '{name}' not found on '{obj}'"), name=vg_name, obj=source_obj.name))
    w, g_idx = np.zeros(n, dtype=np.float64), vg.index
    for v in source_obj.data.vertices:
        for g in v.groups:
            if g.group == g_idx: w[v.index] = float(np.clip(g.weight, 0.0, 1.0)); break
    return w, vg_name


def _resolve_pin_vindices(sv, raw_pins, valid_pairs):
    by_name = {str(p.get("name") or ""): p for p in (raw_pins or ()) if isinstance(p, dict)}
    n, out = len(sv), []
    for pair in valid_pairs:
        raw = by_name.get(pair["name"]); idx = raw.get("source_vidx") if isinstance(raw, dict) else None
        out.append(idx if (isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < n)
                   else int(np.argmin(np.sum((sv - np.asarray(pair["source"], dtype=np.float64)[None, :]) ** 2, axis=1))))
    return out


def run_character_conform(
    source_obj, *, target_obj=None, scene=None, view_layer=None, mode="MESH_3D", region="AUTO",
    reference_images=None, custom_pairs=(), match_by_uv=False, symmetry_x=True, preserve_loops=True,
    rig_fit=True, armature_obj=None, transfer_shape_keys=True, attachments=(), auto_attachments=False,
    cascade_garments=(), stiffness=1.0, iterations=4, write_as_shape_key=False, depsgraph=None,
    identity_map=None, stage_context=None, source_name_override=None, target_name_override=None, ref_scene=None,
    projection_mode="BALANCED", detail_projection=None, lock_vertex_group=None, lock_regions=(),
    lock_behavior="PRESERVE_SHAPE", write_heatmap=True, fov_deg=0.0,
):
    """Execute Character Conform pipeline (3D Mesh / 2D Silhouette / Hybrid + rig/keys/attachments/heatmap)."""
    mode_u, proj_u = str(mode or "MESH_3D").upper(), str(projection_mode or "BALANCED").upper()
    sv, _se, st = _mesh_world_arrays(source_obj)
    if len(sv) < 4 or len(st) < 2:
        raise ValueError(Text(n_("Source mesh '{name}' must contain valid faces"), name=source_obj.name))
    edges, stored_pins = mesh3d.build_mesh_edges(st), pin_modal.load_pins(source_obj.data)
    merged_pairs = validate_landmark_pairs(stored_pins + list(custom_pairs or ()))
    pin_vindices = _resolve_pin_vindices(sv, stored_pins, merged_pairs)

    src_lm = lm_mod.extract_mesh_landmarks(sv, st, region=region)
    vg_w, used_vg = _read_lock_vg_weights(source_obj, lock_vertex_group)
    reg_w = regions_mod.compute_lock_region_mask(sv, src_lm, lock_regions) if lock_regions else np.zeros(len(sv))
    comb_lock = np.maximum(vg_w, reg_w)
    lock_weights = comb_lock if float(np.max(comb_lock)) > 1e-4 else None

    report, dst_v, out_arrays, q_fn = {}, sv.copy(), {}, None
    if mode_u in ("MESH_3D", "HYBRID"):
        if target_obj is None:
            raise ValueError(Text(n_("Select a target mesh for 3D Mesh or Hybrid conform")))
        tv, _te, tt = _mesh_world_arrays(target_obj)
        if len(tv) < 4 or len(tt) < 2:
            raise ValueError(Text(n_("Target mesh '{name}' must contain valid faces"), name=target_obj.name))
        q_fn = _make_bvh_nearest_query(tv, tt)
        solver_3d = getattr(mesh3d, "conform_mesh_3d", None) or getattr(mesh3d, "conform_to_mesh_3d")
        eff_stiff = float(stiffness)
        if "projection_mode" not in inspect.signature(solver_3d).parameters and abs(eff_stiff - 1.0) < 1e-6:
            eff_stiff = float(PROJECTION_STIFFNESS.get(proj_u, 1.0))
        kw3d = _filter_kwargs(solver_3d, {
            "region": region, "custom_pairs": merged_pairs, "match_by_uv": match_by_uv,
            "src_uvs": _extract_mesh_uvs(source_obj, per_tri=False) if match_by_uv else None,
            "tgt_uvs": _extract_mesh_uvs(target_obj, per_tri=True) if match_by_uv else None,
            "symmetry_x": symmetry_x, "preserve_loops": preserve_loops, "stiffness": eff_stiff,
            "iterations": iterations, "nearest_query": q_fn,
            "src_query_builder": (lambda v, t: _make_bvh_nearest_query(v, t, with_tri=True)),
            "src_eyeballs": _fit_eyeball_spheres(attachments, float(np.median(sv[:, 0]))),
            "projection_mode": proj_u,
            "detail_projection": detail_projection, "lock_weights": lock_weights,
            "lock_behavior": lock_behavior, "out_arrays": out_arrays,
        })
        dst_v, r3d = solver_3d(sv, st, tv, tt, **kw3d)
        report.update(r3d)

    view_masks, v_bounds, cov_masks = {}, None, {}
    if mode_u in ("SILHOUETTE_2D", "HYBRID"):
        dst_v_3d = dst_v.copy()
        view_masks, v_bounds, cov_masks = _collect_view_masks(dst_v_3d if mode_u == "HYBRID" else sv, ref_scene or scene, reference_images, resolution=320)
        if not view_masks and mode_u == "SILHOUETTE_2D":
            raise ValueError(Text(n_("No turnaround reference images or Angelo_Ref_* planes found")))
        if not view_masks and mode_u == "HYBRID":
            report["mode"] = "HYBRID"
            report["silhouette_pass_applied"] = False
            report["warnings"] = list(report.get("warnings") or ()) + [
                "HYBRID mode found no turnaround reference images or planes; applied 3D mesh pass only."  # i18n: model-facing receipt warning
            ]
        if view_masks:
            kw2d = _filter_kwargs(sil2d.conform_to_silhouettes_2d, {
                "region": report.get("region", region), "view_bounds": v_bounds, "custom_pairs": merged_pairs,
                "symmetry_x": symmetry_x, "preserve_loops": preserve_loops, "stiffness": stiffness,
                "iterations": max(1, iterations // 2) if mode_u == "HYBRID" else iterations, "resolution": 320,
                "lock_weights": lock_weights, "lock_behavior": lock_behavior,
                "refine_only": (mode_u == "HYBRID"), "anchor_weight": (0.25 if mode_u == "HYBRID" else 0.0),
                "anchor_verts": (dst_v_3d if mode_u == "HYBRID" else None),
                "pin_vindices": (pin_vindices if merged_pairs else None),
                "coverage_masks": (cov_masks or None), "fov_deg": float(fov_deg or 0.0),
            })
            dst_v, r2d = sil2d.conform_to_silhouettes_2d(dst_v_3d if mode_u == "HYBRID" else sv, st, view_masks, **kw2d)
            if mode_u == "SILHOUETTE_2D":
                report.update(r2d)
            else:
                d_fin = np.linalg.norm(dst_v - q_fn(dst_v)[0], axis=1) * 1000.0
                report.update({"silhouette_refinement": r2d, "mode": "HYBRID", "mean_surface_mm": round(float(np.mean(d_fin)), 4),
                               "p95_surface_mm": round(float(np.percentile(d_fin, 95)), 4), "max_surface_mm": round(float(np.max(d_fin)), 4),
                               "min_iou_after": r2d.get("min_iou_after", report.get("min_iou_after", 0.0)),
                               "worst_p95_mm_after": r2d.get("worst_p95_mm_after", round(float(np.percentile(d_fin, 95)), 4))})

    field = xfer.build_deformation_field(sv, dst_v, max_anchors=256)
    arm = armature_obj if armature_obj is not None else find_body_armature(source_obj)
    att_list = list(dict.fromkeys(attachments or ()))
    if not att_list and auto_attachments and scene is not None:
        att_list = [o for o in scene.objects if o not in (source_obj, target_obj) and o.type == "MESH" and o.library is None
                    and (o.parent == source_obj or (arm is not None and find_body_armature(o) == arm and _ATTACH_NAME_RE.search(o.name)))]
    att_pre = [(ao, *_mesh_world_arrays(ao), np.array(ao.matrix_world, dtype=np.float64)) for ao in att_list]
    dst_lm_ref = lm_mod.extract_mesh_landmarks(dst_v, st, region=str(report.get("region", region))) if len(dst_v) >= 32 else None
    att_dst_list, dst_eyeballs, pivot_dst = [], {}, (float(np.median(dst_v[:, 0])) if len(dst_v) else 0.0)
    for ao, av_pre, ae_pre, at_pre, mw_pre in att_pre:
        if len(av_pre) == 0: continue
        att_edges = mesh3d.build_mesh_edges(at_pre) if len(at_pre) else ae_pre
        if _is_rigid_socket(ao, av_pre):
            av_dst = av_pre.copy()
            for idx in regions_mod.group_rigid_islands(av_pre, att_edges, is_teeth=bool(_TEETH_NAME_RE.search(ao.name))):
                av_dst[idx] = xfer.compute_attachment_transform(av_pre[idx], sv, dst_v, field, rigid_socket=True)
        else:
            av_dst = xfer.compute_attachment_transform(av_pre, sv, dst_v, field, rigid_socket=False)
        att_dst_list.append((ao, av_pre, av_dst, att_edges, mw_pre))
        if _EYE_NAME_RE.search(ao.name):
            fit = aperture3d.fit_eyeball_sphere(av_dst)
            if fit is not None:
                dst_eyeballs["L" if float(fit[0][0]) >= pivot_dst else "R"] = {"center": fit[0], "radius": float(fit[1])}
    from . import char_conform_face3d as face3d
    dst_hf = face3d.build_head_frame(dst_v, dst_lm_ref) if dst_eyeballs else None
    keys_n = _apply_mesh_and_shape_keys(source_obj, sv, dst_v, edges, transfer_shape_keys=transfer_shape_keys,
                                         write_as_shape_key=write_as_shape_key, eye_spheres=dst_eyeballs, head_frame=dst_hf)
    rig_bones, att_done, garments_done = 0, [], []
    if not write_as_shape_key:
        if rig_fit and arm is not None and arm.library is None and getattr(arm, "override_library", None) is None:
            rig_bones = _refit_armature(arm, field, src_verts=sv, dst_verts=dst_v, dst_lm=dst_lm_ref, pivot_x=pivot_dst, stage_context=stage_context)
            vl_upd = view_layer or getattr(bpy.context, "view_layer", None)
            if vl_upd is not None: vl_upd.update()
        for ao, av_pre, av_dst, att_edges, mw_pre in att_dst_list:
            _apply_mesh_and_shape_keys(ao, av_pre, av_dst, att_edges, transfer_shape_keys=transfer_shape_keys, write_as_shape_key=False, pre_matrix_world=mw_pre)
            att_done.append(clean_name(ao.name))
        att_ids = {id(ao) for ao in att_list} | {id(source_obj)} | ({id(target_obj)} if target_obj is not None else set())
        pre_frame = infer_body_frame(sv, armature_bones_world(arm)) if (cascade_garments and len(sv) >= 4) else None
        for go in cascade_garments or ():
            if id(go) in att_ids: continue
            run_avatar_refit(go, source_obj, source_frame=pre_frame, armature_obj=armature_obj, depsgraph=depsgraph, identity_map=identity_map, stage_context=stage_context)
            garments_done.append(clean_name(go.name))

    if mode_u == "MESH_3D" and isinstance(out_arrays.get("per_vert_mm"), np.ndarray) and len(out_arrays["per_vert_mm"]) == len(sv):
        per_vert_mm = np.asarray(out_arrays["per_vert_mm"], dtype=np.float64)
    elif q_fn is not None: per_vert_mm = np.linalg.norm(dst_v - q_fn(dst_v)[0], axis=1) * 1000.0
    else: per_vert_mm = overlay.estimate_sil2d_vert_mm(dst_v, view_masks, v_bounds, res=160)

    resolved_reg = str(report.get("region", src_lm.get("region", region)))
    reg_diag = regions_mod.compute_region_errors(dst_v, per_vert_mm, lm_mod.extract_mesh_landmarks(dst_v, st, region=resolved_reg), region=resolved_reg)
    heatmap_written = False
    if write_heatmap and not write_as_shape_key:
        heatmap_written = overlay.write_error_heatmap_attrs(source_obj, per_vert_mm, lock_weights=lock_weights)
        if overlay.is_heatmap_visible(source_obj):
            overlay.set_conform_overlay(reg_diag["top_hotspots"], {
                "worst_region": reg_diag["worst_region"], "mean_mm": float(report.get("mean_surface_mm", float(np.mean(per_vert_mm)) if len(per_vert_mm) else 0.0)),
                "p95_mm": float(report.get("worst_p95_mm_after", report.get("p95_surface_mm", 0.0))),
            })

    meta = {
        "mode": str(report.get("mode", mode_u)), "region": resolved_reg, "min_iou": round(float(report.get("min_iou_after", report.get("min_iou", 0.0))), 4),
        "worst_p95_mm": round(float(report.get("worst_p95_mm_after", report.get("p95_surface_mm", 0.0))), 3), "mean_surface_mm": round(float(report.get("mean_surface_mm", 0.0)), 3),
        "worst_region": reg_diag["worst_region"], "top_hotspots": reg_diag["top_hotspots"], "attachments": att_done,
        "shape_keys_transferred": int(keys_n), "rig_bones_refit": int(rig_bones), "write_as_shape_key": bool(write_as_shape_key),
    }
    source_obj.data[CONFORM_PROP] = json.dumps(meta, sort_keys=True)
    if view_layer is not None: view_layer.update()
    report.update({
        "mode": meta["mode"], "source": clean_name(source_name_override or source_obj.name), "target": clean_name(target_name_override or (target_obj.name if target_obj is not None else "")),
        "min_iou": meta["min_iou"], "worst_p95_mm": meta["worst_p95_mm"], "shape_keys_transferred": int(keys_n), "rig_bones_refit": int(rig_bones),
        "attachments_updated": att_done, "garments_refit": garments_done, "write_as_shape_key": bool(write_as_shape_key), "region_errors": reg_diag["region_errors"],
        "worst_region": reg_diag["worst_region"], "top_hotspots": reg_diag["top_hotspots"], "heatmap_written": bool(heatmap_written),
        "lock_vertex_count": int(np.count_nonzero(lock_weights > 0.01)) if lock_weights is not None else 0, "lock_vertex_group_used": used_vg or "",
    })
    return report


def register(): pin_modal.register(); overlay.register()
def unregister(): overlay.unregister(); pin_modal.unregister()
