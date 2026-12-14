# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Yaw-invariant canonical avatar orientation frame for profile-free clothing refit.

Infers a right-handed orthonormal basis ``(left_axis=+X, back_axis=+Y, up_axis=+Z)`` in world Z-up
space from bilateral bone symmetry or geometric torso/foot cues so avatars rotated in yaw or facing
``+Y`` (VRM/MMD/game imports) map cleanly into canonical ``-Y``-forward Blender convention.
Lazy-imports ``numpy``; imports NO ``bpy``.
"""

from dataclasses import dataclass
import math
import re


_SIDE_SUFFIX_L = (".l", "_l", "-l", " left", "_left", ".left")
_SIDE_SUFFIX_R = (".r", "_r", "-r", " right", "_right", ".right")
_SIDE_PREFIX_L = ("l_", "left_", "left.")
_SIDE_PREFIX_R = ("r_", "right_", "right.")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class AvatarOrient:
    """Right-handed horizontal yaw frame mapping between world space and canonical (-Y fwd, +X left)."""

    origin_xy: tuple        # (ox, oy)
    cos_yaw: float          # canonical_x =  cos * dx + sin * dy; canonical_y = -sin * dx + cos * dy
    sin_yaw: float
    yaw_deg: float
    is_canonical: bool

    def to_canonical(self, pts):
        import numpy as np

        arr = np.asarray(pts, dtype=np.float64)
        if self.is_canonical or len(arr) == 0:
            return arr.copy()
        out = arr.copy()
        ox, oy = self.origin_xy
        dx = arr[:, 0] - ox
        dy = arr[:, 1] - oy
        c, s = self.cos_yaw, self.sin_yaw
        out[:, 0] = ox + c * dx + s * dy
        out[:, 1] = oy - s * dx + c * dy
        return out

    def from_canonical(self, pts):
        import numpy as np

        arr = np.asarray(pts, dtype=np.float64)
        if self.is_canonical or len(arr) == 0:
            return arr.copy()
        out = arr.copy()
        ox, oy = self.origin_xy
        dx = arr[:, 0] - ox
        dy = arr[:, 1] - oy
        c, s = self.cos_yaw, self.sin_yaw
        out[:, 0] = ox + c * dx - s * dy
        out[:, 1] = oy + s * dx + c * dy
        return out

    def vec_to_canonical(self, vecs):
        import numpy as np

        arr = np.asarray(vecs, dtype=np.float64)
        if self.is_canonical or len(arr) == 0:
            return arr.copy()
        out = arr.copy()
        c, s = self.cos_yaw, self.sin_yaw
        vx, vy = arr[..., 0], arr[..., 1]
        out[..., 0] = c * vx + s * vy
        out[..., 1] = -s * vx + c * vy
        return out

    def vec_from_canonical(self, vecs):
        import numpy as np

        arr = np.asarray(vecs, dtype=np.float64)
        if self.is_canonical or len(arr) == 0:
            return arr.copy()
        out = arr.copy()
        c, s = self.cos_yaw, self.sin_yaw
        vx, vy = arr[..., 0], arr[..., 1]
        out[..., 0] = c * vx - s * vy
        out[..., 1] = s * vx + c * vy
        return out

    to_canonical_vecs = vec_to_canonical
    from_canonical_vecs = vec_from_canonical

    def world_vec_from_canonical_tuple(self, vx, vy, vz):
        if self.is_canonical:
            return (float(vx), float(vy), float(vz))
        c, s = self.cos_yaw, self.sin_yaw
        return (c * float(vx) - s * float(vy), s * float(vx) + c * float(vy), float(vz))

    def bones_to_canonical(self, bones):
        if self.is_canonical or not bones:
            return list(bones or ())
        ox, oy = self.origin_xy
        c, s = self.cos_yaw, self.sin_yaw

        def _xform(pt):
            dx, dy = float(pt[0]) - ox, float(pt[1]) - oy
            return (ox + c * dx + s * dy, oy - s * dx + c * dy, float(pt[2]))

        return [
            {**b, "head": _xform(b["head"]), "tail": _xform(b["tail"])}
            for b in bones
        ]


def identity_orient(origin_xy=(0.0, 0.0)):
    return AvatarOrient(origin_xy=(float(origin_xy[0]), float(origin_xy[1])), cos_yaw=1.0, sin_yaw=0.0, yaw_deg=0.0, is_canonical=True)


def _split_side_base(name):
    low = name.lower().strip()
    for suf in _SIDE_SUFFIX_L:
        if low.endswith(suf):
            return "L", _NON_ALNUM_RE.sub("", low[:-len(suf)])
    for suf in _SIDE_SUFFIX_R:
        if low.endswith(suf):
            return "R", _NON_ALNUM_RE.sub("", low[:-len(suf)])
    for pre in _SIDE_PREFIX_L:
        if low.startswith(pre):
            return "L", _NON_ALNUM_RE.sub("", low[len(pre):])
    for pre in _SIDE_PREFIX_R:
        if low.startswith(pre):
            return "R", _NON_ALNUM_RE.sub("", low[len(pre):])
    return "", ""


def _lateral_from_bones(bones, height):
    """Estimate avatar left (+X in canonical) horizontal vector from bilateral L/R bone pairs."""
    if not bones:
        return None
    left_map, right_map = {}, {}
    for b in bones:
        if not b.get("deform", True):
            continue
        side, base = _split_side_base(b["name"])
        if not side or not base:
            continue
        if side == "L":
            left_map.setdefault(base, b)
        else:
            right_map.setdefault(base, b)

    sx = sy = wsum = 0.0
    for base, bl in left_map.items():
        br = right_map.get(base)
        if br is None:
            continue
        lh, rh = bl["head"], br["head"]
        dx = float(lh[0]) - float(rh[0])
        dy = float(lh[1]) - float(rh[1])
        dist = math.hypot(dx, dy)
        if dist < 0.04 * height:
            continue
        # Prioritize major shoulder/arm/thigh pairs
        w = 3.0 if any(tok in base for tok in ("arm", "shoulder", "clav", "thigh", "leg", "hip")) else 1.0
        sx += (dx / dist) * w
        sy += (dy / dist) * w
        wsum += w
    if wsum > 0.0:
        nrm = math.hypot(sx, sy)
        if nrm > 1e-4:
            return (sx / nrm, sy / nrm)
    return None


def _forward_from_feet(verts, z_min, height):
    """Infer avatar forward XY unit vector from foot/toe protrusion relative to ankles."""
    import numpy as np

    z = verts[:, 2]
    t = (z - z_min) / height
    foot_m = t <= 0.055
    ankle_m = (t >= 0.075) & (t <= 0.14)
    if np.count_nonzero(foot_m) < 6 or np.count_nonzero(ankle_m) < 6:
        return None
    f_pts = verts[foot_m, :2]
    a_xy = np.median(verts[ankle_m, :2], axis=0)
    # Use extreme bounding midpoint (p98 + p02)/2 so dense ankle cylinders cannot dilute sparse toe tips.
    f_mid = 0.5 * (np.percentile(f_pts, 98, axis=0) + np.percentile(f_pts, 2, axis=0))
    d = f_mid - a_xy
    dl = float(math.hypot(float(d[0]), float(d[1])))
    if dl < 0.012 * height:
        d = np.mean(f_pts, axis=0) - a_xy
        dl = float(math.hypot(float(d[0]), float(d[1])))
    if dl < 0.012 * height:
        return None
    return (float(d[0]) / dl, float(d[1]) / dl)


def infer_avatar_orientation(body_verts, bones=None):
    """Infer horizontal yaw orientation so world avatar maps cleanly to canonical (+X left, -Y forward)."""
    import numpy as np

    verts = np.asarray(body_verts, dtype=np.float64)
    if verts.ndim != 2 or len(verts) < 4:
        return identity_orient()
    z = verts[:, 2]
    z_min, z_max = float(np.min(z)), float(np.max(z))
    height = max(z_max - z_min, 1e-4)
    t = (z - z_min) / height
    mid = verts[(t >= 0.45) & (t <= 0.68)]
    if len(mid) < 4:
        mid = verts
    ox, oy = float(np.median(mid[:, 0])), float(np.median(mid[:, 1]))

    lat = _lateral_from_bones(bones, height)
    if lat is None:
        # Geometric PCA on shoulder/torso band (0.52..0.85 H) where body is wider laterally than deep.
        band = verts[(t >= 0.52) & (t <= 0.85)]
        if len(band) >= 12:
            xy = band[:, :2] - np.median(band[:, :2], axis=0)
            cov = (xy.T @ xy) / max(len(xy), 1)
            eigvals, eigvecs = np.linalg.eigh(cov)
            if float(eigvals[1]) > float(eigvals[0]) * 1.35:
                vx, vy = float(eigvecs[0, 1]), float(eigvecs[1, 1])
                fwd = _forward_from_feet(verts, z_min, height)
                if fwd is not None:
                    # In Blender (-Y forward, +X left): forward x up = (fy, -fx) = right, so left = (-fy, fx)
                    # Wait: (-Y) x (+Z) = (-1, 0, 0) = RIGHT; (+Z) x (-Y) = (+1, 0, 0) = LEFT.
                    # For general horizontal fwd=(fx, fy): (+Z) x fwd = (-fy, fx) points LEFT!
                    cand_left_x, cand_left_y = -fwd[1], fwd[0]
                    if vx * cand_left_x + vy * cand_left_y < 0.0:
                        vx, vy = -vx, -vy
                elif vx < 0.0:
                    vx, vy = -vx, -vy
                lat = (vx, vy)
        if lat is None:
            fwd = _forward_from_feet(verts, z_min, height)
            if fwd is not None:
                lat = (-fwd[1], fwd[0])

    if lat is None:
        return identity_orient((ox, oy))

    lx, ly = lat
    ln = math.hypot(lx, ly)
    if ln < 1e-6:
        return identity_orient((ox, oy))
    lx, ly = lx / ln, ly / ln
    yaw_rad = math.atan2(ly, lx)
    yaw_deg = math.degrees(yaw_rad)
    if abs(yaw_deg) < 6.0:
        return identity_orient((ox, oy))
    return AvatarOrient(
        origin_xy=(ox, oy),
        cos_yaw=lx,
        sin_yaw=ly,
        yaw_deg=round(yaw_deg, 2),
        is_canonical=False,
    )
