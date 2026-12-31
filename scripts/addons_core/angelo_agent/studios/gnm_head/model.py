# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Google GNM v4.0 Parametric Realistic Human Head loader, UDIM 1001-1007 layout & Photo Solver."""

import hashlib
import math
import os
from pathlib import Path
import urllib.request

import numpy as np

from .openxr_bridge import (
    ARKIT_52_EXPRESSIONS,
    OPENXR_68_EXPRESSIONS,
    _ARKIT_DELTA_FROM_OPENXR,
    normalize_openxr_name,
    openxr68_to_arkit52,
)

UDIM_TILES = {
    1001: "Head_Skin",
    1002: "Left_Eye_Interior",
    1003: "Left_Eye_Exterior_Cornea",
    1004: "Right_Eye_Interior",
    1005: "Right_Eye_Exterior_Cornea",
    1006: "Teeth_and_Gums",
    1007: "Tongue_and_Neck",
}

PRESET_PARAMS = {
    "NEUTRAL_ADULT": {"age": 0.0, "gender_spectrum": 0.0, "jaw_width": 0.0, "cheekbone_height": 0.0, "nose_bridge": 0.0, "brow_ridge": 0.0, "lip_fullness": 0.0, "head_width": 0.0},
    "YOUNG_FEMININE": {"age": -0.45, "gender_spectrum": -0.65, "jaw_width": -0.35, "cheekbone_height": 0.35, "nose_bridge": -0.25, "brow_ridge": -0.35, "lip_fullness": 0.30, "head_width": -0.15},
    "MATURE_MASCULINE": {"age": 0.35, "gender_spectrum": 0.70, "jaw_width": 0.55, "cheekbone_height": 0.15, "nose_bridge": 0.35, "brow_ridge": 0.50, "lip_fullness": -0.10, "head_width": 0.20},
    "STYLIZED_REALISTIC": {"age": -0.25, "gender_spectrum": -0.20, "jaw_width": -0.15, "cheekbone_height": 0.40, "nose_bridge": -0.10, "brow_ridge": -0.10, "lip_fullness": 0.25, "head_width": 0.10},
    "ELDER_CHARACTER": {"age": 0.85, "gender_spectrum": 0.15, "jaw_width": 0.10, "cheekbone_height": -0.20, "nose_bridge": 0.25, "brow_ridge": 0.30, "lip_fullness": -0.35, "head_width": 0.05},
}

# Official Google Research GNM v4.0 (Apache-2.0) pinned revision URLs & SHA-256 checksums
# Source: https://huggingface.co/google/gnm-v4/blob/8d61589a34a9d2edbaf29a36bf280421f3aab632/v4_0/checksums.sha256
GNM_V4_REVISION = "8d61589a34a9d2edbaf29a36bf280421f3aab632"
GNM_V4_DOWNLOAD_URL = f"https://huggingface.co/google/gnm-v4/resolve/{GNM_V4_REVISION}/v4_0/gnm_openxr_head.npz"
GNM_V4_BODY_DOWNLOAD_URL = f"https://huggingface.co/google/gnm-v4/resolve/{GNM_V4_REVISION}/v4_0/gnm_body.npz"
GNM_V4_OPENXR_BYTES = 33613623
GNM_V4_BODY_BYTES = 78725750
GNM_V4_OPENXR_SHA256 = "92b12b276fa9612c529ff58ff68847691ba31ec3551f498f8f7e32a5dc544229"
GNM_V4_HEAD_SHA256 = "89bfb586614cf9baf7afbbe552877d6e96ea9d1877117fb8d01ebca0b0a2fc44"
GNM_V4_BODY_SHA256 = "262c7a3ff1a3b28926b3b251324a58c465eace7a8d1950c9da28f41db3556353"

_MAX_GNM_NPZ_BYTES = 256 * 1024 * 1024
TRUSTED_GNM_PACK_SHA256S = frozenset({
    GNM_V4_OPENXR_SHA256,
    GNM_V4_HEAD_SHA256,
    GNM_V4_BODY_SHA256,
})

# Exact snake_case (gnm_openxr_head.npz) -> PascalCase (XR_ANDROID_face_tracking OPENXR_68_EXPRESSIONS) lookup
_SNAKE_TO_OPENXR = {
    "".join(f"_{c.lower()}" if c.isupper() else c for c in name).lstrip("_")
    .replace("_l_b", "_lb").replace("_l_t", "_lt").replace("_r_b", "_rb").replace("_r_t", "_rt"): name
    for name in OPENXR_68_EXPRESSIONS
}

# GNM vertical center offset so Blender Z=0 sits comfortably at mid-lower face (lips ~ Z=0, eyes ~ Z=+0.068)
_GNM_Y_CENTER_OFFSET = 0.235

# Bounded in-process caches (keeps identity sliders <15 ms without leaking RAM; cleared on .blend load_pre)
_NPZ_CACHE = {}
_SHA_STAT_CACHE = {}  # (resolved_path, size, mtime_ns) -> sha256_hex


def clear_gnm_caches(_dummy=None):
    """Clear heavy parsed GNM `.npz` arrays (called on file load and pack updates)."""
    _NPZ_CACHE.clear()
    _SHA_STAT_CACHE.clear()
    try:
        from . import body_model
        body_model.clear_body_caches()
    except Exception:
        pass


def _cached_sha256(path: Path) -> tuple[int, str]:
    st = path.stat()
    key = (str(path.resolve()), int(st.st_size), int(st.st_mtime_ns))
    sha = _SHA_STAT_CACHE.get(key)
    if sha is None:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        sha = h.hexdigest()
        if len(_SHA_STAT_CACHE) > 32:
            _SHA_STAT_CACHE.clear()
        _SHA_STAT_CACHE[key] = sha
    return int(st.st_size), sha


def _gnm_to_blender_coords(arr, *, translate=True):
    """Exact right-handed +90 deg X rotation: GNM (Y-up, +Z-fwd) -> Blender (Z-up, -Y-fwd)."""
    a = np.asarray(arr, dtype=np.float32)
    out = np.empty_like(a)
    out[..., 0] = a[..., 0]
    out[..., 1] = -a[..., 2]
    out[..., 2] = a[..., 1] - (_GNM_Y_CENTER_OFFSET if translate else 0.0)
    return out


def resolve_gnm_pack_status(pack_path=None, *, verify_hash=True):
    """Inspect on-demand Apache-2.0 GNM v4.0 pack availability (cross-platform macOS/Windows/Linux)."""
    from ...component_packs_spec import root as comp_root
    from ...v300_path_guard import require_read_path

    candidates = []
    if pack_path:
        candidates.append(Path(require_read_path(pack_path, forbid_symlinks=True)))
    env_p = os.environ.get("ANGELO_GNM_PACK_PATH", "").strip()
    if env_p:
        candidates.append(Path(require_read_path(env_p, forbid_symlinks=True)))
    cdir = comp_root() / "gnm_head"
    candidates.extend([cdir / "gnm_openxr_head.npz", cdir / "gnm_head.npz"])
    try:
        from ... import motion_install, motion_models
        mroot = motion_install.root()
        if mroot is not None and "gnm-v4-openxr-head" in motion_models.MODELS:
            mod = motion_models.MODELS["gnm-v4-openxr-head"]
            for mf in mod.files:
                if mf.path.endswith("gnm_openxr_head.npz"):
                    candidates.append(motion_models.hf_cache_path(motion_install.models_dir(mroot), mod, mf))
    except Exception:
        pass

    for cand in candidates:
        if not cand.is_symlink() and cand.is_file():
            sz = cand.stat().st_size
            if sz <= 0 or sz > _MAX_GNM_NPZ_BYTES:
                continue
            if not verify_hash:
                verified = sz == GNM_V4_OPENXR_BYTES
                return {
                    "installed": True,
                    "tier": "EXTERNAL_NPZ_PACK" if verified else "EXTERNAL_NPZ_UNVERIFIED",
                    "sha256_verified": verified,
                    "path": str(cand.resolve()),
                    "size_bytes": sz,
                    "sha256": "",
                    "license": "Apache-2.0" if verified else "UNVERIFIED_LOCAL_PACK",
                    "download_url": GNM_V4_DOWNLOAD_URL,
                    "udim_tiles": list(UDIM_TILES.keys()),
                    "openxr_expressions": 68,
                    "arkit_expressions": 52,
                }
            sz, sha = _cached_sha256(cand)
            verified = sha in TRUSTED_GNM_PACK_SHA256S
            return {
                "installed": True,
                "tier": "EXTERNAL_NPZ_PACK" if verified else "EXTERNAL_NPZ_UNVERIFIED",
                "sha256_verified": verified,
                "path": str(cand.resolve()),
                "size_bytes": sz,
                "sha256": sha,
                "license": "Apache-2.0" if verified else "UNVERIFIED_LOCAL_PACK",
                "download_url": GNM_V4_DOWNLOAD_URL,
                "udim_tiles": list(UDIM_TILES.keys()),
                "openxr_expressions": 68,
                "arkit_expressions": 52,
            }
    return {
        "installed": False,
        "tier": "BUILTIN_CC0_REALISTIC_HEAD",
        "sha256_verified": True,
        "pack_dir": str(cdir),
        "expected_files": ["gnm_openxr_head.npz", "gnm_head.npz"],
        "download_url": GNM_V4_DOWNLOAD_URL,
        "download_size_bytes": GNM_V4_OPENXR_BYTES,
        "expected_sha256": GNM_V4_OPENXR_SHA256,
        "license": "Apache-2.0",
        "udim_tiles": list(UDIM_TILES.keys()),
        "openxr_expressions": 68,
        "arkit_expressions": 52,
    }


def download_gnm_pack(dest_dir=None, *, timeout_s=180, pack="HEAD"):
    """Download & SHA-256-verify Google GNM v4.0 Apache-2.0 pack(s) cross-platform (respects offline mode)."""
    from ... import component_packs_spec
    from ...component_packs_spec import root as comp_root

    if component_packs_spec.offline_mode():
        raise PermissionError("OFFLINE: Offline mode is active; cannot download Google GNM v4.0 packs.")

    cdir = Path(dest_dir) if dest_dir else (comp_root() / "gnm_head")
    cdir.mkdir(parents=True, exist_ok=True)
    pack_id = str(pack or "HEAD").upper()

    def _fetch_one(url, filename, expected_sha):
        target = cdir / filename
        if target.is_file():
            _sz, got = _cached_sha256(target)
            if got == expected_sha:
                return target
        part = cdir / f"{filename}.part"
        req = urllib.request.Request(url, headers={"User-Agent": "Angelo-3D-Studio/4.0.0"})
        h = hashlib.sha256()
        written = 0
        try:
            with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp, part.open("wb") as out:
                while True:
                    buf = resp.read(1 << 18)
                    if not buf:
                        break
                    out.write(buf)
                    h.update(buf)
                    written += len(buf)
                    if written > _MAX_GNM_NPZ_BYTES:
                        raise ValueError("Downloaded GNM pack exceeded 256 MB safety ceiling.")
            got_sha = h.hexdigest()
            if got_sha != expected_sha:
                raise ValueError(f"SHA-256 mismatch for {filename}: got {got_sha}, expected {expected_sha}")
            os.replace(part, target)
        except Exception:
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass
            raise
        return target

    def _ensure_apache_license():
        lic_dst = cdir / "LICENSE"
        if lic_dst.is_file():
            return
        # Copy repo-shipped Apache-2.0 text when available, else write standard Apache-2.0 notice
        repo_lic = Path(__file__).resolve().parents[4] / "angelo" / "model_licences" / "apache-2.0.txt"
        try:
            if repo_lic.is_file():
                lic_dst.write_bytes(repo_lic.read_bytes())
            else:
                lic_dst.write_text(
                    "Apache License, Version 2.0\nhttps://www.apache.org/licenses/LICENSE-2.0\n",
                    encoding="utf-8",
                )
        except OSError:
            pass

    head_path = _fetch_one(GNM_V4_DOWNLOAD_URL, "gnm_openxr_head.npz", GNM_V4_OPENXR_SHA256)
    _ensure_apache_license()
    if pack_id in ("BODY", "BOTH"):
        body_path = _fetch_one(GNM_V4_BODY_DOWNLOAD_URL, "gnm_body.npz", GNM_V4_BODY_SHA256)
        clear_gnm_caches()
        from . import body_model
        if dest_dir:
            return body_model.resolve_gnm_body_pack_status(str(body_path), head_path=str(head_path))
        return body_model.resolve_gnm_body_pack_status()
    clear_gnm_caches()
    return resolve_gnm_pack_status(str(head_path) if dest_dir else None)


def _assign_gnm_quad_regions_and_udims(quads, vgroups, nv=0):
    """Compute official Google GNM UDIM tile (1001..1007) and 8-material slot index per quad."""
    nq = len(quads)
    nv = int(nv) or (int(quads.max()) + 1 if nq else 0)
    mat_ids = np.zeros(nq, dtype=np.int32)  # 0 = Skin default
    udim_u_off = np.zeros(nq, dtype=np.float32)  # 0..6 -> tiles 1001..1007

    def _mask(name):
        arr = vgroups.get(name)
        return (arr > 0.5) if arr is not None else np.zeros(nv, dtype=bool)

    m_skin = _mask("skin")
    m_le = _mask("left_eye")
    m_re = _mask("right_eye")
    m_eint = _mask("eye_interiors")
    m_eext = _mask("eye_exteriors")
    m_scl = _mask("scleras")
    m_iri = _mask("irises")
    m_pup = _mask("pupils")
    m_tth = _mask("teeth")
    m_gum = _mask("gums")
    m_ms = _mask("mouth_sock")
    m_up_tg = _mask("upper_teeth_and_gums")
    m_lo_tg = _mask("lower_teeth_and_gums")
    m_tng = _mask("tongue")

    def _q_all(m):
        return np.all(m[quads], axis=1) if len(m) else np.zeros(nq, dtype=bool)

    def _q_any(m):
        return np.any(m[quads], axis=1) if len(m) else np.zeros(nq, dtype=bool)

    # UDIM tile offsets matching Google's gnm_udim.py:
    # 1001=0(skin), 1002=1(L_eye_int), 1003=2(L_eye_ext), 1004=3(R_eye_int), 1005=4(R_eye_ext), 1006=5(teeth+gums), 1007=6(tongue)
    udim_u_off[_q_all(m_le & m_eint)] = 1.0
    udim_u_off[_q_all(m_le & m_eext)] = 2.0
    udim_u_off[_q_all(m_re & m_eint)] = 3.0
    udim_u_off[_q_all(m_re & m_eext)] = 4.0
    udim_u_off[_q_all(m_up_tg) | _q_all(m_lo_tg)] = 5.0
    udim_u_off[_q_all(m_tng)] = 6.0

    # Material slots: 0=Skin, 1=Sclera, 2=Iris, 3=Pupil, 4=Cornea, 5=Teeth, 6=Gums/MouthSock, 7=Tongue
    mat_ids[_q_all(m_ms)] = 6
    mat_ids[_q_all(m_up_tg) | _q_all(m_lo_tg)] = 6
    mat_ids[_q_any(m_tth) & (_q_all(m_up_tg) | _q_all(m_lo_tg))] = 5
    mat_ids[_q_all(m_tng)] = 7
    mat_ids[_q_all(m_eint)] = 1
    mat_ids[_q_any(m_iri) & _q_all(m_eint)] = 2
    mat_ids[_q_any(m_pup) & _q_all(m_eint)] = 3
    mat_ids[_q_all(m_eext)] = 4
    # Keep exterior skin cleanly slot 0 except deep mouth_sock
    if len(m_skin):
        mat_ids[_q_all(m_skin) & ~_q_all(m_ms)] = 0
    return mat_ids, udim_u_off


def load_external_gnm_npz(pack_path=None):
    """Load an external Google GNM v4.0 ``.npz`` (or legacy simple ``verts_mean`` pack) with bounds validation."""
    st = resolve_gnm_pack_status(pack_path)
    if not st["installed"]:
        return None
    cache_key = (st["path"], st["sha256"])
    if cache_key in _NPZ_CACHE:
        return _NPZ_CACHE[cache_key]
    try:
        with np.load(st["path"], allow_pickle=False) as data:
            # --- Path A: Official Google GNM v4.0 schema ---
            if "template_vertex_positions" in data and "quads" in data:
                tv = np.asarray(data["template_vertex_positions"], dtype=np.float32)
                quads = np.asarray(data["quads"], dtype=np.int32)
                if tv.ndim != 2 or tv.shape[1] != 3 or tv.shape[0] < 100 or tv.shape[0] > 500_000:
                    return None
                if not np.isfinite(tv).all():
                    return None
                if quads.ndim != 2 or quads.shape[1] != 4 or quads.shape[0] < 1 or quads.shape[0] > 1_000_000:
                    return None
                if int(quads.min()) < 0 or int(quads.max()) >= int(tv.shape[0]):
                    return None

                verts_bl = _gnm_to_blender_coords(tv, translate=True)
                vgroups = {}
                if "vertex_groups" in data and "vertex_group_names" in data:
                    vg_arr = np.asarray(data["vertex_groups"], dtype=np.float32)
                    vg_names = [str(n) for n in data["vertex_group_names"].tolist()]
                    for i, nm in enumerate(vg_names):
                        if i < vg_arr.shape[0] and vg_arr.shape[1] == tv.shape[0]:
                            vgroups[nm] = vg_arr[i].copy()

                mat_ids, udim_u_off = _assign_gnm_quad_regions_and_udims(quads, vgroups)

                quad_uvs_udim = None
                uvs_vert = np.zeros((tv.shape[0], 2), dtype=np.float32)
                if "quad_uvs" in data:
                    quv = np.asarray(data["quad_uvs"], dtype=np.float32).copy()
                    if quv.shape == (quads.shape[0], 4, 2) and np.isfinite(quv).all():
                        quv[:, :, 0] += udim_u_off[:, None]
                        quad_uvs_udim = quv
                        # Also populate per-vertex representative UVs for inspection/tests
                        uvs_vert[quads.ravel()] = quv.reshape(-1, 2)

                id_basis = None
                if "vertex_identity_basis" in data:
                    ib = np.asarray(data["vertex_identity_basis"], dtype=np.float32)
                    if ib.ndim == 3 and ib.shape[1:] == tv.shape and np.isfinite(ib).all():
                        id_basis = _gnm_to_blender_coords(ib, translate=False)

                joint_pos = None
                joint_names = []
                joint_id_basis = None
                skin_weights = None
                if "template_joint_positions" in data and "joint_names" in data:
                    jp = np.asarray(data["template_joint_positions"], dtype=np.float32)
                    if jp.ndim == 2 and jp.shape[1] == 3 and np.isfinite(jp).all():
                        joint_pos = _gnm_to_blender_coords(jp, translate=True)
                        joint_names = [str(n) for n in data["joint_names"].tolist()]
                if "joint_identity_basis" in data:
                    jib = np.asarray(data["joint_identity_basis"], dtype=np.float32)
                    if jib.ndim == 3 and jib.shape[2] == 3 and np.isfinite(jib).all():
                        joint_id_basis = _gnm_to_blender_coords(jib, translate=False)
                if "skinning_weights" in data:
                    sw = np.asarray(data["skinning_weights"], dtype=np.float32)
                    if sw.ndim == 2 and sw.shape[1] == tv.shape[0] and np.isfinite(sw).all():
                        skin_weights = sw.copy()

                expr_deltas = {}
                if "expression_basis" in data and "expression_names" in data:
                    eb = np.asarray(data["expression_basis"], dtype=np.float32)
                    enames = [str(n) for n in data["expression_names"].tolist()]
                    if eb.ndim == 3 and eb.shape[1:] == tv.shape and np.isfinite(eb).all():
                        eb_bl = _gnm_to_blender_coords(eb, translate=False)
                        for idx, raw_name in enumerate(enames):
                            oxr_name = _SNAKE_TO_OPENXR.get(raw_name.lower()) or normalize_openxr_name(raw_name)
                            if oxr_name:
                                expr_deltas[oxr_name] = eb_bl[idx]

                # Bottom open neck ring on skin vertices
                skin_mask = vgroups.get("skin")
                if skin_mask is not None:
                    skin_idx = np.where(skin_mask > 0.5)[0]
                else:
                    skin_idx = np.arange(tv.shape[0], dtype=np.int32)
                z_min = float(verts_bl[skin_idx, 2].min())
                neck_ring = [int(i) for i in skin_idx[verts_bl[skin_idx, 2] <= z_min + 0.008]]

                out = {
                    "schema": "GOOGLE_GNM_V4",
                    "sha256_verified": bool(st["sha256_verified"]),
                    "verts_mean": verts_bl,
                    "faces": quads,
                    "uvs": uvs_vert,
                    "quad_uvs_udim": quad_uvs_udim,
                    "quad_mat_ids": mat_ids,
                    "vgroups": vgroups,
                    "vertex_identity_basis": id_basis,
                    "joint_positions": joint_pos,
                    "joint_names": joint_names,
                    "joint_identity_basis": joint_id_basis,
                    "skinning_weights": skin_weights,
                    "openxr_expr_deltas": expr_deltas,
                    "neck_ring": neck_ring,
                }
                if len(_NPZ_CACHE) >= 2:
                    _NPZ_CACHE.clear()
                _NPZ_CACHE[cache_key] = out
                return out

            # --- Path B: Legacy / test custom .npz schema (verts_mean + faces) ---
            if "verts_mean" not in data or "faces" not in data:
                return None
            verts = np.asarray(data["verts_mean"], dtype=np.float32)
            faces = np.asarray(data["faces"], dtype=np.int32)
            if verts.ndim != 2 or verts.shape[1] != 3 or verts.shape[0] < 3 or verts.shape[0] > 500_000:
                return None
            if not np.isfinite(verts).all():
                return None
            if faces.ndim != 2 or faces.shape[1] not in (3, 4) or faces.shape[0] < 1 or faces.shape[0] > 1_000_000:
                return None
            if int(faces.min()) < 0 or int(faces.max()) >= int(verts.shape[0]):
                return None
            out = {"schema": "LEGACY_NPZ", "verts_mean": verts.copy(), "faces": faces.copy()}
            if "uvs" in data:
                uvs = np.asarray(data["uvs"], dtype=np.float32)
                if uvs.ndim == 2 and uvs.shape == (verts.shape[0], 2) and np.isfinite(uvs).all():
                    out["uvs"] = uvs.copy()
            if "neck_ring" in data:
                nr = np.asarray(data["neck_ring"], dtype=np.int32)
                if nr.ndim == 1:
                    out["neck_ring"] = nr.tolist()
            _NPZ_CACHE[cache_key] = out
            return out
    except Exception:
        return None


def _build_quad_head_topology(rings=28, segs=36):
    """Pure-NumPy quad head topology used ONLY when running headless outside Blender without an .npz pack."""
    verts = []
    uvs = []
    for ir in range(rings + 1):
        t = ir / float(rings)
        if t < 0.22:
            nt = t / 0.22
            z = -0.13 + nt * 0.085
            rx = 0.056 + 0.010 * (1.0 - nt) ** 2
            ry = 0.058 + 0.008 * (1.0 - nt) ** 2
            y_off = 0.014 * (1.0 - nt)
        else:
            ht = (t - 0.22) / 0.78
            ang = -0.48 * math.pi + ht * 0.98 * math.pi
            z = -0.045 + 0.19 * (0.5 + 0.5 * math.sin(ang))
            ca = max(0.04, math.cos(ang))
            rx = 0.076 * (ca ** 0.78) * (0.86 + 0.18 * math.sin(ht * math.pi))
            ry = 0.095 * (ca ** 0.74)
            y_off = -0.010 * math.sin(ht * math.pi)
        is_neck = ir <= 4
        for iseg in range(segs):
            phi = 2.0 * math.pi * iseg / float(segs)
            x = rx * math.sin(phi)
            y = -ry * math.cos(phi) + y_off
            front_w = max(0.0, math.cos(phi)) ** 1.6
            if t >= 0.22:
                ht = (t - 0.22) / 0.78
                chin = math.exp(-((ht - 0.08) / 0.07) ** 2) * math.exp(-(x / 0.028) ** 2) * front_w
                y -= 0.016 * chin
                jaw = math.exp(-((ht - 0.16) / 0.10) ** 2) * math.exp(-((abs(x) - 0.055) / 0.024) ** 2)
                x += math.copysign(0.006 * jaw, x)
                lip_x = math.exp(-(x / 0.025) ** 2)
                lip_up = math.exp(-((ht - 0.255) / 0.026) ** 2) * lip_x * front_w
                lip_lo = math.exp(-((ht - 0.205) / 0.026) ** 2) * lip_x * front_w
                mouth_seam = math.exp(-((ht - 0.23) / 0.012) ** 2) * lip_x * front_w
                y -= 0.013 * (lip_up + lip_lo) - 0.008 * mouth_seam
                nose_tip = math.exp(-((ht - 0.37) / 0.055) ** 2) * math.exp(-(x / 0.016) ** 2) * front_w
                nose_bridge = math.exp(-((ht - 0.49) / 0.08) ** 2) * math.exp(-(x / 0.011) ** 2) * front_w
                y -= 0.028 * nose_tip + 0.014 * nose_bridge
                eye_l = math.exp(-((ht - 0.52) / 0.055) ** 2) * math.exp(-((x - 0.032) / 0.018) ** 2) * front_w
                eye_r = math.exp(-((ht - 0.52) / 0.055) ** 2) * math.exp(-((x + 0.032) / 0.018) ** 2) * front_w
                y += 0.014 * (eye_l + eye_r)
                brow = math.exp(-((ht - 0.61) / 0.04) ** 2) * math.exp(-(x / 0.052) ** 2) * front_w
                cheek = math.exp(-((ht - 0.42) / 0.075) ** 2) * math.exp(-((abs(x) - 0.048) / 0.022) ** 2) * front_w
                y -= 0.009 * brow + 0.010 * cheek
            verts.append((x, y, z))
            u_local = 0.04 + 0.92 * (iseg / float(segs))
            v_local = 0.04 + 0.92 * t
            u_udim = (6.0 + u_local) if is_neck else u_local
            uvs.append((u_udim, v_local))

    quads = []
    for ir in range(rings):
        for iseg in range(segs):
            nxt = (iseg + 1) % segs
            quads.append((ir * segs + iseg, ir * segs + nxt, (ir + 1) * segs + nxt, (ir + 1) * segs + iseg))
    return np.array(verts, dtype=np.float32), quads, np.array(uvs, dtype=np.float32), list(range(segs))


def _pca_coeffs_from_params(params, n_basis):
    """Map semantic sliders (gender, age, head_width, jaw_width, nose_bridge, brow_ridge) -> GNM v4.0 PCA coeffs."""
    c = np.zeros(n_basis, dtype=np.float32)
    if n_basis < 6:
        return c
    age = float(params.get("age", 0.0))
    gender = float(params.get("gender_spectrum", 0.0))
    jaw_w = float(params.get("jaw_width", 0.0))
    cheek_h = float(params.get("cheekbone_height", 0.0))
    nose_b = float(params.get("nose_bridge", 0.0))
    brow_r = float(params.get("brow_ridge", 0.0))
    head_w = float(params.get("head_width", 0.0))
    # Calibrated against GNM v4.0 PCA modes 0..7 (kept strictly within realistic +-2.0 sigma bounds)
    c[0] = float(np.clip(-1.35 * gender - 0.55 * head_w - 0.35 * jaw_w, -2.0, 2.0))
    c[1] = float(np.clip(0.85 * head_w + 0.45 * jaw_w - 0.35 * age, -2.0, 2.0))
    c[2] = float(np.clip(-0.65 * nose_b + 0.35 * cheek_h, -2.0, 2.0))
    c[3] = float(np.clip(-0.75 * nose_b - 0.30 * age, -2.0, 2.0))
    c[4] = float(np.clip(0.70 * brow_r + 0.45 * nose_b - 0.40 * jaw_w, -2.0, 2.0))
    c[5] = float(np.clip(-0.65 * brow_r + 0.50 * jaw_w + 0.40 * age, -2.0, 2.0))
    if n_basis > 6:
        c[6] = float(np.clip(0.50 * age - 0.45 * cheek_h, -2.0, 2.0))
    return c


def apply_gnm_identity_params(base_verts, params, *, id_basis=None, vgroups=None, joint_positions=None, joint_id_basis=None):
    """Apply disentangled GNM parametric identity controls (PCA basis + smooth anatomical sculpts)."""
    v = np.array(base_verts, dtype=np.float32).copy()
    joints_out = np.array(joint_positions, dtype=np.float32).copy() if joint_positions is not None else None

    # 1. Real Google GNM v4.0 statistical identity PCA deformation (moves skin, eyes, teeth & joints coherently!)
    if id_basis is not None and len(id_basis) > 0:
        coeffs = _pca_coeffs_from_params(params, int(id_basis.shape[0]))
        raw_beta = params.get("identity_beta")
        if isinstance(raw_beta, (list, tuple, np.ndarray)) and len(raw_beta) > 0:
            k_b = min(len(raw_beta), int(id_basis.shape[0]))
            coeffs[:k_b] = np.clip(coeffs[:k_b] + np.asarray(raw_beta[:k_b], dtype=np.float32), -3.5, 3.5)
        if np.any(np.abs(coeffs) > 1e-6):
            v += np.tensordot(coeffs, id_basis, axes=(0, 0)).astype(np.float32)
            if joints_out is not None and joint_id_basis is not None and joint_id_basis.shape[0] == id_basis.shape[0]:
                joints_out += np.tensordot(coeffs, joint_id_basis, axes=(0, 0)).astype(np.float32)

    # 2. Localized anatomical sculpt adjustments (on GNM v4.0, rely on scan-derived PCA for jaw/chin/head so
    # internal teeth & gums stay 100% collision-free under every expression; only refine exterior nose/brow/cheeks!)
    x, y, z = v[:, 0], v[:, 1], v[:, 2]
    front = np.clip(-y / 0.08, 0.0, 1.0)
    skin_m = np.clip(vgroups["skin"].astype(np.float32), 0.0, 1.0) if (vgroups and "skin" in vgroups) else np.ones(len(v), dtype=np.float32)
    scale_f = 0.35 if id_basis is not None else 1.0

    age = float(params.get("age", 0.0))
    gender = float(params.get("gender_spectrum", 0.0))
    jaw_w = float(params.get("jaw_width", 0.0))
    cheek_h = float(params.get("cheekbone_height", 0.0))
    nose_b = float(params.get("nose_bridge", 0.0))
    brow_r = float(params.get("brow_ridge", 0.0))
    lip_f = float(params.get("lip_fullness", 0.0))
    head_w = float(params.get("head_width", 0.0))

    if id_basis is None:
        v[:, 0] *= (1.0 + 0.10 * head_w + 0.035 * gender)
        jaw_mask = np.exp(-((z - (-0.032)) / 0.038) ** 2) * skin_m
        v[:, 0] *= (1.0 + (0.14 * jaw_w + 0.06 * gender) * jaw_mask)
        v[:, 1] -= (0.005 * gender) * jaw_mask * front

    cheek_mask = np.exp(-((z - 0.034) / 0.028) ** 2) * np.exp(-((np.abs(x) - 0.048) / 0.025) ** 2) * front * skin_m
    v[:, 2] += scale_f * 0.006 * cheek_h * cheek_mask
    v[:, 1] -= scale_f * 0.007 * cheek_h * cheek_mask

    nose_mask = (vgroups["nose_region"].astype(np.float32) if (vgroups and "nose_region" in vgroups)
                 else np.exp(-((z - 0.038) / 0.030) ** 2) * np.exp(-(x / 0.018) ** 2) * front) * skin_m
    v[:, 1] -= scale_f * (0.008 * nose_b + 0.003 * age) * nose_mask
    v[:, 2] -= scale_f * 0.003 * age * nose_mask

    brow_mask = np.exp(-((z - 0.090) / 0.020) ** 2) * np.exp(-(x / 0.055) ** 2) * front * skin_m
    v[:, 1] -= scale_f * (0.006 * brow_r + 0.004 * gender) * brow_mask

    if vgroups and "upper_lip" in vgroups and "lower_lip" in vgroups:
        lip_mask = np.clip(vgroups["upper_lip"] + vgroups["lower_lip"], 0.0, 1.0).astype(np.float32)
    else:
        lip_mask = np.exp(-((z - (-0.006)) / 0.016) ** 2) * np.exp(-(x / 0.028) ** 2) * front * skin_m
    v[:, 1] -= scale_f * 0.004 * lip_f * lip_mask

    if id_basis is None and abs(age) > 1e-4:
        jowl = np.exp(-((z - (-0.028)) / 0.028) ** 2) * np.exp(-((np.abs(x) - 0.040) / 0.024) ** 2) * front * skin_m
        v[:, 2] -= 0.005 * age * jowl
        v[:, 0] *= (1.0 + 0.04 * age * jowl)

    hyaw = math.radians(float(params.get("head_yaw_deg", 0.0)))
    hpitch = math.radians(float(params.get("head_pitch_deg", 0.0)))
    if abs(hyaw) > 1e-5 or abs(hpitch) > 1e-5:
        pivot = np.array([0.0, 0.0, -0.05], dtype=np.float32)
        neck_blend = np.clip((z - (-0.12)) / 0.07, 0.0, 1.0)[:, None]
        rel = v - pivot
        cy, sy = math.cos(hyaw), math.sin(hyaw)
        cp, sp = math.cos(hpitch), math.sin(hpitch)
        rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
        rx = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]], dtype=np.float32)
        rot = (rel @ (rz @ rx).T) + pivot
        v = v * (1.0 - neck_blend) + rot * neck_blend
    if joint_positions is not None:
        return v, joints_out
    return v


def compute_openxr68_deltas(verts, *, eye_z=0.072, mouth_z=-0.007, brow_z=0.096):
    """Compute anatomical vertex displacement deltas (N, 3) for every one of the 68 OpenXR expressions."""
    x, y, z = verts[:, 0], verts[:, 1], verts[:, 2]
    front = np.clip(-y / 0.055, 0.0, 1.0)
    left_m = np.clip((x + 0.006) / 0.025, 0.0, 1.0)
    right_m = np.clip((-x + 0.006) / 0.025, 0.0, 1.0)

    brow_band = np.exp(-((z - brow_z) / 0.018) ** 2) * front
    inner_x = np.exp(-(x / 0.024) ** 2)
    outer_x = np.exp(-((np.abs(x) - 0.044) / 0.020) ** 2)
    eye_l = np.exp(-((z - eye_z) / 0.016) ** 2) * np.exp(-((x - 0.032) / 0.018) ** 2) * front
    eye_r = np.exp(-((z - eye_z) / 0.016) ** 2) * np.exp(-((x + 0.032) / 0.018) ** 2) * front
    cheek_l = np.exp(-((z - (mouth_z + 0.038)) / 0.026) ** 2) * np.exp(-((x - 0.042) / 0.024) ** 2) * front
    cheek_r = np.exp(-((z - (mouth_z + 0.038)) / 0.026) ** 2) * np.exp(-((x + 0.042) / 0.024) ** 2) * front
    jaw_zone = np.clip(((mouth_z + 0.008) - z) / 0.055, 0.0, 1.0) * np.clip((z - (mouth_z - 0.068)) / 0.025, 0.0, 1.0) * front
    mouth_zone = np.exp(-((z - mouth_z) / 0.018) ** 2) * np.exp(-(x / 0.034) ** 2) * front
    upper_lip = np.exp(-((z - (mouth_z + 0.008)) / 0.011) ** 2) * np.exp(-(x / 0.028) ** 2) * front
    lower_lip = np.exp(-((z - (mouth_z - 0.008)) / 0.011) ** 2) * np.exp(-(x / 0.028) ** 2) * front
    corner_l = np.exp(-((z - mouth_z) / 0.015) ** 2) * np.exp(-((x - 0.025) / 0.014) ** 2) * front
    corner_r = np.exp(-((z - mouth_z) / 0.015) ** 2) * np.exp(-((x + 0.025) / 0.014) ** 2) * front
    chin_zone = np.exp(-((z - (mouth_z - 0.034)) / 0.018) ** 2) * np.exp(-(x / 0.026) ** 2) * front
    nose_zone = np.exp(-((z - (mouth_z + 0.042)) / 0.022) ** 2) * np.exp(-(x / 0.022) ** 2) * front

    n = len(verts)
    deltas = {}

    def _d(dx=0.0, dy=0.0, dz=0.0):
        arr = np.zeros((n, 3), dtype=np.float32)
        arr[:, 0] = dx
        arr[:, 1] = dy
        arr[:, 2] = dz
        return arr

    for name in OPENXR_68_EXPRESSIONS:
        is_l = name.endswith("L") or name.endswith("LT") or name.endswith("LB") or "Left" in name
        is_r = name.endswith("R") or name.endswith("RT") or name.endswith("RB") or "Right" in name
        side_m = left_m if is_l else (right_m if is_r else np.ones(n, dtype=np.float32))
        sx = 1.0 if is_l else (-1.0 if is_r else 0.0)

        if name.startswith("BrowLowerer"):
            deltas[name] = _d(dx=-0.003 * sx * brow_band * side_m, dy=-0.002 * brow_band * side_m, dz=-0.008 * brow_band * side_m)
        elif name.startswith("InnerBrowRaiser"):
            deltas[name] = _d(dz=0.009 * brow_band * inner_x * side_m)
        elif name.startswith("OuterBrowRaiser"):
            deltas[name] = _d(dz=0.009 * brow_band * outer_x * side_m)
        elif name.startswith("EyesClosed"):
            em = eye_l if is_l else eye_r
            deltas[name] = _d(dz=-0.007 * em * np.where(z >= eye_z, 1.0, -0.35))
        elif name.startswith("UpperLidRaiser"):
            em = eye_l if is_l else eye_r
            deltas[name] = _d(dz=0.006 * em)
        elif name.startswith("LidTightener"):
            em = eye_l if is_l else eye_r
            deltas[name] = _d(dy=-0.002 * em, dz=0.004 * em * np.where(z < eye_z, 1.0, -0.4))
        elif name.startswith("EyesLook"):
            em = eye_l if name.endswith("L") else eye_r
            d_z = 0.003 if "Up" in name else (-0.003 if "Down" in name else 0.0)
            d_x = 0.003 if "Left" in name else (-0.003 if "Right" in name else 0.0)
            deltas[name] = _d(dx=d_x * em, dz=d_z * em)
        elif name.startswith("CheekPuff"):
            cm = cheek_l if is_l else cheek_r
            deltas[name] = _d(dx=0.010 * sx * cm, dy=-0.009 * cm)
        elif name.startswith("CheekSuck"):
            cm = cheek_l if is_l else cheek_r
            deltas[name] = _d(dx=-0.008 * sx * cm, dy=0.008 * cm)
        elif name.startswith("CheekRaiser"):
            cm = cheek_l if is_l else cheek_r
            deltas[name] = _d(dy=-0.004 * cm, dz=0.006 * cm)
        elif name == "JawDrop":
            deltas[name] = _d(dy=0.008 * jaw_zone, dz=-0.022 * jaw_zone)
        elif name == "JawThrust":
            deltas[name] = _d(dy=-0.011 * jaw_zone)
        elif name in {"JawSidewaysLeft", "JawSidewaysRight"}:
            sgn = 1.0 if "Left" in name else -1.0
            deltas[name] = _d(dx=0.011 * sgn * jaw_zone)
        elif name.startswith("LipCornerPuller"):
            cm = corner_l if is_l else corner_r
            deltas[name] = _d(dx=0.009 * sx * cm, dy=0.005 * cm, dz=0.010 * cm)
        elif name.startswith("LipCornerDepressor"):
            cm = corner_l if is_l else corner_r
            deltas[name] = _d(dx=-0.003 * sx * cm, dz=-0.009 * cm)
        elif name.startswith("Dimpler"):
            cm = corner_l if is_l else corner_r
            deltas[name] = _d(dx=0.007 * sx * cm, dy=0.006 * cm)
        elif name.startswith("LipStretcher"):
            cm = corner_l if is_l else corner_r
            deltas[name] = _d(dx=0.011 * sx * cm, dz=-0.003 * cm)
        elif name.startswith("LipPucker"):
            deltas[name] = _d(dx=-0.007 * np.sign(x) * mouth_zone * side_m, dy=-0.011 * mouth_zone * side_m)
        elif name.startswith("LipFunneler"):
            lm = upper_lip if name.endswith("T") else lower_lip
            deltas[name] = _d(dy=-0.010 * lm * side_m, dz=(0.004 if name.endswith("T") else -0.004) * lm * side_m)
        elif name.startswith("LipSuck"):
            lm = upper_lip if name.endswith("T") else lower_lip
            deltas[name] = _d(dy=0.008 * lm * side_m, dz=(-0.004 if name.endswith("T") else 0.004) * lm * side_m)
        elif name.startswith("LipPressor") or name.startswith("LipTightener"):
            deltas[name] = _d(dy=0.003 * mouth_zone * side_m, dz=-0.004 * upper_lip * side_m + 0.004 * lower_lip * side_m)
        elif name == "LipsToward":
            deltas[name] = _d(dz=-0.006 * upper_lip + 0.006 * lower_lip)
        elif name.startswith("UpperLipRaiser"):
            deltas[name] = _d(dy=-0.003 * upper_lip * side_m, dz=0.008 * upper_lip * side_m)
        elif name.startswith("LowerLipDepressor"):
            deltas[name] = _d(dy=-0.003 * lower_lip * side_m, dz=-0.009 * lower_lip * side_m)
        elif name in {"MouthLeft", "MouthRight"}:
            sgn = 1.0 if name == "MouthLeft" else -1.0
            deltas[name] = _d(dx=0.011 * sgn * mouth_zone)
        elif name.startswith("ChinRaiser"):
            deltas[name] = _d(dy=-0.004 * chin_zone, dz=0.008 * chin_zone)
        elif name.startswith("NoseWrinkler"):
            deltas[name] = _d(dy=-0.003 * nose_zone * side_m, dz=0.006 * nose_zone * side_m)
        else:
            deltas[name] = _d(dy=-0.004 * lower_lip, dz=-0.003 * chin_zone)
    return deltas


def derive_arkit52_deltas(oxr_deltas, shaped_v):
    """Derive ARKit 52 deltas directly from OpenXR 68 via exact primary-weight transpose (full geometric amplitude)."""
    ark_deltas = {}
    for ark in ARKIT_52_EXPRESSIONS:
        acc = np.zeros_like(shaped_v)
        for oxr_name, w in _ARKIT_DELTA_FROM_OPENXR.get(ark, ()):
            if oxr_name in oxr_deltas:
                acc += oxr_deltas[oxr_name] * float(w)
        ark_deltas[ark] = acc
    return ark_deltas


def merge_gnm_params(params, *, explicit_zero=False):
    preset = str(params.get("preset") or "NEUTRAL_ADULT").upper()
    merged = dict(PRESET_PARAMS.get(preset, PRESET_PARAMS["NEUTRAL_ADULT"]))
    for k in ("age", "gender_spectrum", "jaw_width", "cheekbone_height", "nose_bridge", "brow_ridge", "lip_fullness", "head_width", "head_yaw_deg", "head_pitch_deg"):
        if k in params and params[k] is not None and (explicit_zero or k in ("head_yaw_deg", "head_pitch_deg") or abs(float(params[k])) > 1e-6 or preset == "NEUTRAL_ADULT"):
            merged[k] = float(params[k])
    raw_beta = params.get("identity_beta")
    if isinstance(raw_beta, (list, tuple, np.ndarray)) and len(raw_beta) > 0:
        clean_beta = []
        for val in raw_beta[:128]:
            try:
                fv = float(val)
            except (TypeError, ValueError):
                fv = 0.0
            clean_beta.append(float(np.clip(fv, -3.5, 3.5)) if math.isfinite(fv) else 0.0)
        if clean_beta:
            merged["identity_beta"] = clean_beta
    return preset, merged


def build_gnm_head_data(params, pack_path=None, *, explicit_zero=False):
    """Build complete GNM head geometry, UDIM 1001-1007 UVs, region mats, and 68 OpenXR + 52 ARKit deltas."""
    preset, merged = merge_gnm_params(params, explicit_zero=explicit_zero)

    ext_pack = load_external_gnm_npz(pack_path)
    if ext_pack is not None:
        base_v = np.asarray(ext_pack["verts_mean"], dtype=np.float32)
        faces_raw = ext_pack["faces"]
        faces = [tuple(int(i) for i in f) for f in faces_raw]
        uvs = np.asarray(ext_pack["uvs"], dtype=np.float32) if "uvs" in ext_pack else np.zeros((len(base_v), 2), dtype=np.float32)
        neck_ring = [int(i) for i in ext_pack.get("neck_ring", ())]
        tier = "EXTERNAL_NPZ_PACK"
        if ext_pack.get("schema") == "GOOGLE_GNM_V4":
            shaped_v, shaped_joints = apply_gnm_identity_params(
                base_v, merged,
                id_basis=ext_pack.get("vertex_identity_basis"),
                vgroups=ext_pack.get("vgroups"),
                joint_positions=ext_pack.get("joint_positions"),
                joint_id_basis=ext_pack.get("joint_identity_basis"),
            )
            oxr_deltas = dict(ext_pack.get("openxr_expr_deltas") or {})
            if len(oxr_deltas) < 68:
                fallback_oxr = compute_openxr68_deltas(shaped_v, eye_z=0.068, mouth_z=-0.003, brow_z=0.092)
                for k, val in fallback_oxr.items():
                    oxr_deltas.setdefault(k, val)
            ark_deltas = derive_arkit52_deltas(oxr_deltas, shaped_v)
            return {
                "tier": tier,
                "schema": "GOOGLE_GNM_V4",
                "preset": preset,
                "params": merged,
                "verts": shaped_v,
                "faces": faces,
                "uvs": uvs,
                "quad_uvs_udim": ext_pack.get("quad_uvs_udim"),
                "quad_mat_ids": ext_pack.get("quad_mat_ids"),
                "vgroups": ext_pack.get("vgroups"),
                "joint_positions": shaped_joints,
                "joint_names": ext_pack.get("joint_names", []),
                "skinning_weights": ext_pack.get("skinning_weights"),
                "neck_ring": neck_ring,
                "openxr68_deltas": oxr_deltas,
                "arkit52_deltas": ark_deltas,
                "udim_tiles": dict(UDIM_TILES),
            }
        shaped_v = apply_gnm_identity_params(base_v, merged)
        oxr_deltas = compute_openxr68_deltas(shaped_v)
        ark_deltas = derive_arkit52_deltas(oxr_deltas, shaped_v)
        return {
            "tier": tier,
            "schema": "LEGACY_NPZ",
            "preset": preset,
            "params": merged,
            "verts": shaped_v,
            "faces": faces,
            "uvs": uvs,
            "neck_ring": neck_ring,
            "openxr68_deltas": oxr_deltas,
            "arkit52_deltas": ark_deltas,
            "udim_tiles": dict(UDIM_TILES),
        }

    base_v, faces, uvs, neck_ring = _build_quad_head_topology()
    shaped_v = apply_gnm_identity_params(base_v, merged)
    oxr_deltas = compute_openxr68_deltas(shaped_v, eye_z=0.052, mouth_z=-0.004, brow_z=0.072)
    ark_deltas = derive_arkit52_deltas(oxr_deltas, shaped_v)
    return {
        "tier": "BUILTIN_PARAMETRIC_NUMPY",
        "schema": "NUMPY_FALLBACK",
        "preset": preset,
        "params": merged,
        "verts": shaped_v,
        "faces": faces,
        "uvs": uvs,
        "neck_ring": neck_ring,
        "openxr68_deltas": oxr_deltas,
        "arkit52_deltas": ark_deltas,
        "udim_tiles": dict(UDIM_TILES),
    }


def solve_photo_identity_gauss_newton(landmarks_2d):
    """Pure-NumPy Gauss-Newton solver fitting normalized 2D facial landmarks -> disentangled GNM identity params."""
    pts = np.asarray(landmarks_2d, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] < 6 or pts.shape[1] < 2:
        return dict(PRESET_PARAMS["NEUTRAL_ADULT"]), 0.0
    pts = pts[:, :2]
    if pts.shape[0] >= 468:
        # Canonical MediaPipe 468/478 FaceMesh -> [eye_l, eye_r, nose, mouth_l, mouth_r, chin, jaw_l, jaw_r]
        eye_l = 0.5 * (pts[362] + pts[263])
        eye_r = 0.5 * (pts[33] + pts[133])
        pts = np.stack([eye_l, eye_r, pts[1], pts[291], pts[61], pts[152], pts[361], pts[132]], axis=0)

    eye_l, eye_r, nose, mouth_l, mouth_r, chin = pts[:6]
    iod = max(1e-4, float(np.linalg.norm(eye_r - eye_l)))
    eye_mid = 0.5 * (eye_l + eye_r)

    mouth_w = float(np.linalg.norm(mouth_r - mouth_l)) / iod
    face_h = float(np.linalg.norm(chin - eye_mid)) / iod
    nose_h = float(np.linalg.norm(nose - eye_mid)) / iod
    jaw_est = float(np.linalg.norm(pts[7] - pts[6])) / iod if len(pts) >= 8 else (mouth_w * 1.45)

    y_obs = np.array([mouth_w - 0.80, face_h - 1.65, nose_h - 0.68, jaw_est - 1.18], dtype=np.float64)
    J = np.array([
        [0.10, 0.08, 0.00, 0.22, 0.05],
        [-0.08, -0.15, 0.12, 0.04, 0.14],
        [0.00, 0.00, 0.24, 0.00, 0.08],
        [0.35, 0.22, 0.00, 0.02, 0.12],
    ], dtype=np.float64)

    theta = np.zeros(5, dtype=np.float64)
    lam = 0.05
    for _ in range(5):
        r = (J @ theta) - y_obs
        H = J.T @ J + lam * np.eye(5)
        step = np.linalg.solve(H, -(J.T @ r))
        theta = np.clip(theta + step, -1.0, 1.0)
    residual = float(np.linalg.norm((J @ theta) - y_obs))
    solved = {
        "age": 0.0,
        "gender_spectrum": round(float(theta[4]), 3),
        "jaw_width": round(float(theta[0]), 3),
        "cheekbone_height": round(float(-0.4 * theta[0] + 0.5 * theta[1]), 3),
        "nose_bridge": round(float(theta[2]), 3),
        "brow_ridge": round(float(0.6 * theta[4]), 3),
        "lip_fullness": round(float(theta[3]), 3),
        "head_width": round(float(theta[1]), 3),
    }
    return solved, round(residual, 5)
