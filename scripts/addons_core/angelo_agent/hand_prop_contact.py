# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Skinned hand-to-prop signed-distance measurement for native finger collision.

Delegates per-component exact pseudo-normal SDF geometry to ``hand_prop_sdf`` and
provides per-digit / per-phalanx queries with self-body rest-clearance filtering
scoped strictly to self-body components (never hiding external props).
"""

import math

import numpy as np

from . import hand_contact as C
from .hand_prop_sdf import (  # noqa: F401
    BOUNDARY_DOT_RATIO, DEFAULT_OPEN_SHELL_RADII, DENSE_VERTEX_THRESHOLD, FEATURE_TOL,
    OPEN_SHELL_BACK_DEPTH, REACH_MULTIPLIER, _PropComponent, _split_components,
)


class PropSurface:
    """One or more prop meshes in armature space evaluated independently and combined by union SDF.

    ``meshes`` is an iterable of ``(positions, triangles)`` or ``(positions, triangles, is_self_body)``.
    ``shell_thickness`` (metres, optional): when positive, treats genuinely open non-self-body shells
    as symmetric thin sheets of that thickness so fingers approach cleanly from both sides.
    """

    def __init__(self, meshes, shell_thickness=None, *, strict=False):
        self.shell_thickness = None if shell_thickness is None else max(0.0, float(shell_thickness))
        self.components = []
        for item in meshes:
            if len(item) == 3:
                positions, triangles, is_self_body = item
            else:
                positions, triangles = item
                is_self_body = False
            pos = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
            tri = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
            if len(pos) and not np.isfinite(pos).all():
                raise ValueError("Prop mesh contains non-finite (NaN/Inf) vertex coordinates")
            if not len(pos) or not len(tri):
                if strict:
                    raise ValueError("Prop mesh contains no usable surface triangles")
                continue
            added_for_prop = 0
            for comp_tri_idx in _split_components(pos, tri):
                comp = _PropComponent(
                    pos, tri[comp_tri_idx],
                    is_self_body=is_self_body,
                    shell_thickness=self.shell_thickness,
                )
                if not comp.empty:
                    self.components.append(comp)
                    added_for_prop += 1
            if strict and added_for_prop == 0:
                raise ValueError("Prop mesh contains only degenerate zero-area triangles")
        if self.components:
            self.bbox_min = np.min([c.bbox_min for c in self.components], axis=0)
            self.bbox_max = np.max([c.bbox_max for c in self.components], axis=0)
            all_pos = np.concatenate([c.positions for c in self.components], axis=0)
            self.centroid = all_pos.mean(axis=0)
        else:
            self.bbox_min = np.full(3, np.inf)
            self.bbox_max = np.full(3, -np.inf)
            self.centroid = np.zeros(3)

    @property
    def empty(self):
        return len(self.components) == 0

    @property
    def is_open(self):
        return any(c.is_open for c in self.components)

    @property
    def has_open_external(self):
        return any(c.is_open and not c.is_self_body for c in self.components)

    @property
    def has_self_body(self):
        return any(c.is_self_body for c in self.components)

    @property
    def boundary_edge_count(self):
        return sum(c.boundary_edge_count for c in self.components)

    @property
    def min_extent(self):
        if not self.components:
            return np.inf
        return float(min(float(np.min(c.bbox_max - c.bbox_min)) for c in self.components))

    def aabb_distance(self, points):
        """Minimum Euclidean distance from points' bounding box to this prop's AABB (0 when overlapping)."""
        if self.empty or not len(points):
            return np.inf
        pmin = points.min(axis=0)
        pmax = points.max(axis=0)
        delta = np.maximum(0.0, np.maximum(pmin - self.bbox_max, self.bbox_min - pmax))
        return float(np.linalg.norm(delta))

    def signed_distance(self, points, reach=np.inf, max_back_depth=None, *,
                        only_self_body=False, exclude_self_body=False, open_shell_thickness=None):
        """Union ``(signed_distances, hits, pseudonormals)`` for ``points`` (n, 3) in armature space."""
        points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        n = len(points)
        sd = np.full(n, np.inf, dtype=np.float64)
        hits = np.full((n, 3), np.nan, dtype=np.float64)
        pnorms = np.zeros((n, 3), dtype=np.float64)
        if self.empty or not n:
            return sd, hits, pnorms
        if not only_self_body and not exclude_self_body and math.isfinite(reach) and self.aabb_distance(points) > reach:
            return sd, hits, pnorms
        for comp in self.components:
            if only_self_body and not comp.is_self_body:
                continue
            if exclude_self_body and comp.is_self_body:
                continue
            c_sd, c_hits, c_pn = comp.signed_distance(
                points, reach=reach, max_back_depth=max_back_depth,
                open_shell_thickness=open_shell_thickness,
            )
            better = c_sd < sd
            if better.any():
                sd = np.where(better, c_sd, sd)
                hits = np.where(better[:, None], c_hits, hits)
                pnorms = np.where(better[:, None], c_pn, pnorms)
        return sd, hits, pnorms


def _robust_contact_sd(sd_r):
    """Monotone contact signed distance (finger radii): exact on low-poly, single-spike-safe on dense meshes."""
    finite = sd_r[np.isfinite(sd_r)]
    if not len(finite):
        return np.inf, 0.0
    exact_min = float(np.min(finite))
    if len(finite) < DENSE_VERTEX_THRESHOLD:
        return exact_min, max(0.0, -exact_min)
    k = min(1, len(finite) - 1)
    second = float(np.partition(finite, k)[k])
    return second, max(0.0, -exact_min)


class PropContact:
    """Per-digit and per-phalanx signed-distance queries of deformed hand skin against a ``PropSurface``."""

    PHALANX_NAMES = ("proximal", "middle", "distal")

    def __init__(self, hand_skin, prop_surface, exclude_rest_inside=False, reach_radii=REACH_MULTIPLIER,
                 rest_positions=None, open_shell_thickness=None):
        self.hs = hand_skin
        self.hand = hand_skin.hand
        self.skin = hand_skin.skin
        self.prop = prop_surface
        self.r = hand_skin.finger_radius
        self.reach_m = float(reach_radii) * self.r
        self.max_back_m = OPEN_SHELL_BACK_DEPTH * self.r
        # Default symmetric thickness for genuinely open external thin sheets (0.35 r) unless caller overrides.
        if open_shell_thickness is None:
            self.open_shell_m = DEFAULT_OPEN_SHELL_RADII * self.r
        else:
            self.open_shell_m = max(0.0, float(open_shell_thickness)) * self.r
        owner = hand_skin.owner
        rest_pos = self.skin.rest if rest_positions is None else np.asarray(rest_positions, dtype=np.float64)
        self.digit_vertices = {}
        self.digit_self_body_mask = {}
        self.phalanx_vertices = {}
        self.phalanx_self_body_mask = {}
        self.from_joint_vertices = {}
        has_tagged_self = bool(prop_surface is not None and not prop_surface.empty and prop_surface.has_self_body)
        # Precompute per-digit and per-phalanx vertex ownership.
        for k, digit in enumerate(self.hand.digits):
            all_v = np.where(owner == k)[0]
            sb_mask = np.ones(len(all_v), dtype=bool)
            if exclude_rest_inside and prop_surface is not None and not prop_surface.empty and len(all_v):
                if has_tagged_self:
                    # Scope rest-inside exemption STRICTLY to self-body components using arm-posed rest hand!
                    rest_sd, _, _ = prop_surface.signed_distance(
                        rest_pos[all_v], reach=self.reach_m, max_back_depth=self.max_back_m,
                        only_self_body=True,
                    )
                    sb_mask = rest_sd >= -C.REST_CLEARANCE * self.r
                else:
                    rest_sd, _, _ = prop_surface.signed_distance(
                        rest_pos[all_v], reach=self.reach_m, max_back_depth=self.max_back_m,
                        open_shell_thickness=self.open_shell_m,
                    )
                    keep = rest_sd >= -C.REST_CLEARANCE * self.r
                    all_v = all_v[keep]
                    sb_mask = np.ones(len(all_v), dtype=bool)
            self.digit_vertices[k] = all_v
            self.digit_self_body_mask[k] = sb_mask
            n_joints = len(digit.joints)
            if len(all_v) and n_joints:
                w_mat = np.stack([self.skin.weights_of([j])[all_v] for j in digit.joints], axis=0)
                best_j = np.argmax(w_mat, axis=0)
                phalanx = {}
                phalanx_sb = {}
                for i in range(n_joints):
                    label = self.PHALANX_NAMES[i] if i < len(self.PHALANX_NAMES) else "phalanx_%d" % i
                    sel = best_j == i
                    phalanx[label] = all_v[sel]
                    phalanx_sb[label] = sb_mask[sel]
                phalanx["all"] = all_v
                phalanx_sb["all"] = sb_mask
                self.phalanx_vertices[k] = phalanx
                self.phalanx_self_body_mask[k] = phalanx_sb
                from_j = []
                for i in range(n_joints):
                    moving_w = w_mat[i:].sum(axis=0)
                    local_mask = moving_w > 0.35
                    if not local_mask.any():
                        local_mask = np.ones(len(all_v), dtype=bool)
                    from_j.append(np.where(local_mask)[0])
                self.from_joint_vertices[k] = from_j
            else:
                self.phalanx_vertices[k] = {"all": all_v}
                self.phalanx_self_body_mask[k] = {"all": sb_mask}
                self.from_joint_vertices[k] = [np.arange(len(all_v), dtype=np.int64) for _ in digit.joints]

    def measure_points(self, points, self_body_mask=None):
        """Measure signed distances of ``points`` (m, 3) against the prop.

        When ``self_body_mask`` is supplied and the surface mixes external props with a self-body
        component, external props test EVERY point while self-body components test only masked points.
        """
        if self.prop is None or self.prop.empty or not len(points):
            return {"contact_sd_radii": np.inf, "gap_radii": np.inf, "depth_radii": 0.0,
                    "max_vertex_depth_radii": 0.0, "gap_meters": np.inf, "depth_meters": 0.0,
                    "signed_radii": np.full(len(points), np.inf)}
        if self_body_mask is not None and self.prop.has_self_body and not bool(np.all(self_body_mask)):
            sd_m, _, _ = self.prop.signed_distance(
                points, reach=self.reach_m, max_back_depth=self.max_back_m,
                exclude_self_body=True, open_shell_thickness=self.open_shell_m,
            )
            if bool(np.any(self_body_mask)):
                sb_sd, _, _ = self.prop.signed_distance(
                    points[self_body_mask], reach=self.reach_m, max_back_depth=self.max_back_m,
                    only_self_body=True,
                )
                sd_m[self_body_mask] = np.minimum(sd_m[self_body_mask], sb_sd)
        else:
            sd_m, _, _ = self.prop.signed_distance(
                points, reach=self.reach_m, max_back_depth=self.max_back_m,
                open_shell_thickness=self.open_shell_m,
            )
        sd_r = sd_m / self.r
        contact_sd, exact_depth = _robust_contact_sd(sd_r)
        gap_r = max(0.0, contact_sd) if math.isfinite(contact_sd) else np.inf
        depth_r = max(0.0, -contact_sd) if math.isfinite(contact_sd) else 0.0
        return {
            "contact_sd_radii": contact_sd,
            "gap_radii": gap_r,
            "depth_radii": depth_r,
            "max_vertex_depth_radii": exact_depth,
            "gap_meters": gap_r * self.r if math.isfinite(gap_r) else np.inf,
            "depth_meters": exact_depth * self.r,
            "signed_radii": sd_r,
        }

    def measure_digit(self, positions, digit_index, phalanx="all"):
        """Measure one digit (or phalanx ``proximal`` / ``middle`` / ``distal`` / ``all``) at ``positions``."""
        verts = self.phalanx_vertices[digit_index].get(phalanx, self.digit_vertices[digit_index])
        sb_mask = self.phalanx_self_body_mask[digit_index].get(phalanx, self.digit_self_body_mask[digit_index])
        if not len(verts):
            return self.measure_points(np.zeros((0, 3)))
        return self.measure_points(positions[verts], self_body_mask=sb_mask)

    def measure_hand(self, positions):
        """Full per-digit and per-phalanx report at ``positions`` (compact hand-skin coordinates)."""
        out = {}
        for k, digit in enumerate(self.hand.digits):
            all_m = self.measure_digit(positions, k, "all")
            phalanges = {}
            for name in self.PHALANX_NAMES[:len(digit.joints)]:
                pm = self.measure_digit(positions, k, name)
                phalanges[name] = {
                    "gap_finger_radii": None if not math.isfinite(pm["gap_radii"]) else round(pm["gap_radii"], 4),
                    "depth_finger_radii": round(pm["max_vertex_depth_radii"], 4),
                }
            out[k] = {
                "role": digit.role,
                "contact_sd_radii": all_m["contact_sd_radii"],
                "gap_finger_radii": all_m["gap_radii"],
                "depth_finger_radii": all_m["depth_radii"],
                "max_vertex_depth_finger_radii": all_m["max_vertex_depth_radii"],
                "gap_meters": all_m["gap_meters"],
                "depth_meters": all_m["depth_meters"],
                "phalanges": phalanges,
            }
        return out
