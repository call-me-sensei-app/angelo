# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room pure-NumPy composable hairdressing compiler (Entry #5).

Architecture (Astra 6.3 XHigh reviewed):
- One canonical Guide IR (`SalonGuide`) with deterministic IDs `(parent_id, step_id, role, lane)`
  and parallel-transport Bishop frames + head-surface clearance.
- Two emitters:
  1. `emit_stylized_hair_spec()` -> standard `StylizedHairSpec` (`spline_3d` locks, strip UVs,
     bone chain descriptors) compatible with Entry #6's in-place lock patching & Click-Strand Spline Gizmo.
  2. `emit_hair_card_recipe()` -> Hair Card Studio layer/guide payload preserving glTF 2.0 `PORTABLE` export.
- Track 2: Semantic Zone Dye (`WHOLE`, `INNER`, `TIPS`, `STREAKS`, `RESET`) + physical bleach-stage lift (`0..3`).
- Track 3: Directional Blow-Dry airflow shaping baking rest-shape flow while preserving arc length & head clearance.
"""

from dataclasses import dataclass, field
import math

import numpy as np

from .spec import validate_salon_recipe


@dataclass
class HeadFrame:
    """Cranial Head-Unit (HU) coordinate frame (Blender Z-up, -Y forward, +X right or local basis)."""

    center: np.ndarray        # [3] upper cranial dome center (world m)
    radii: np.ndarray         # [3] ellipsoid half-axes (rx, ry, rz) in m
    hu: float                 # 1.0 HU = chin-to-crown head height (typically ~0.23 m)
    right: np.ndarray = field(default_factory=lambda: np.array([1.0, 0.0, 0.0], dtype=np.float64))
    forward: np.ndarray = field(default_factory=lambda: np.array([0.0, -1.0, 0.0], dtype=np.float64))
    up: np.ndarray = field(default_factory=lambda: np.array([0.0, 0.0, 1.0], dtype=np.float64))

    def surface_point(self, az_deg, el_deg, offset_hu=0.0):
        az = math.radians(float(az_deg))
        el = math.radians(float(el_deg))
        dir_loc = np.array([
            math.cos(el) * math.sin(az),
            math.cos(el) * math.cos(az),
            math.sin(el),
        ], dtype=np.float64)
        # Map local (right, forward, up) to world
        local_pt = dir_loc * self.radii
        nrm_loc = dir_loc / np.maximum(self.radii, 1e-6)
        nrm_loc /= max(float(np.linalg.norm(nrm_loc)), 1e-8)
        pt_w = self.center + local_pt[0] * self.right + local_pt[1] * self.forward + local_pt[2] * self.up
        nrm_w = nrm_loc[0] * self.right + nrm_loc[1] * self.forward + nrm_loc[2] * self.up
        nrm_w /= max(float(np.linalg.norm(nrm_w)), 1e-8)
        return pt_w + nrm_w * (float(offset_hu) * self.hu), nrm_w

    def push_outside(self, points, clearance_hu=0.015):
        """Project any strand points smoothly outside the cranial/neck ellipsoid + clearance margin."""
        pts = np.asarray(points, dtype=np.float64).copy()
        rel = pts - self.center[None, :]
        loc = np.column_stack([rel @ self.right, rel @ self.forward, rel @ self.up])
        margin = float(clearance_hu) * self.hu
        rad_m = self.radii + margin
        scaled = loc / np.maximum(rad_m[None, :], 1e-6)
        d2 = np.sum(scaled * scaled, axis=1)
        inside = (d2 < 1.0) & (d2 > 1e-10)
        if np.any(inside):
            loc[inside] *= (1.0 / np.sqrt(d2[inside]))[:, None]
            pts[inside] = (
                self.center[None, :]
                + loc[inside, 0:1] * self.right[None, :]
                + loc[inside, 1:2] * self.forward[None, :]
                + loc[inside, 2:3] * self.up[None, :]
            )
        return pts


def default_head_frame(center=(0.0, 0.0, 1.58), hu=0.23):
    hu = float(hu)
    return HeadFrame(
        center=np.asarray(center, dtype=np.float64),
        radii=np.array([0.36 * hu, 0.42 * hu, 0.46 * hu], dtype=np.float64),
        hu=hu,
    )


@dataclass
class SalonGuide:
    """Canonical guide IR strand shared by Stylized Hair and Hair Card Studio emitters."""

    lock_id: str
    parent_id: str
    step_id: str
    role: str                 # base, gather, braid_strand, braid_feeder, bun_coil, extension, topsy_bank, tail
    lane: int
    zone: str
    group: str
    points: np.ndarray        # [N, 3] world xyz
    widths_m: np.ndarray      # [N] meters
    thickness_m: float
    twist_rad: np.ndarray     # [N]
    az_deg: float
    el_deg: float
    is_inner: bool = False
    profile: str = "CRESCENT"
    bone_chain: bool = False
    cage_group: str = ""
    visible: bool = True


@dataclass
class SalonOrnament:
    step_id: str
    anchor: str
    ornament_kind: str        # HAIR_TIE, RIBBON_TIE, HAIRPIN, KANZASHI
    position: np.ndarray
    normal: np.ndarray
    right: np.ndarray
    up: np.ndarray
    radius_m: float
    color_rgb: tuple


def _unit(v):
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-10 else np.array([0.0, 0.0, 1.0], dtype=np.float64)


def parallel_transport_frames(points, initial_normal=None):
    """Compute twist-free Bishop frames (T, N, B) along a 3D polyline ``[N, 3]``."""
    pts = np.asarray(points, dtype=np.float64)
    n = len(pts)
    T = np.zeros((n, 3), dtype=np.float64)
    N = np.zeros((n, 3), dtype=np.float64)
    B = np.zeros((n, 3), dtype=np.float64)
    for i in range(n):
        if i == 0:
            d = pts[1] - pts[0]
        elif i == n - 1:
            d = pts[-1] - pts[-2]
        else:
            d = pts[i + 1] - pts[i - 1]
        T[i] = _unit(d)
    ref = _unit(np.asarray(initial_normal, dtype=np.float64)) if initial_normal is not None else np.array([0.0, 0.0, 1.0])
    n0 = ref - np.dot(ref, T[0]) * T[0]
    if np.linalg.norm(n0) < 1e-6:
        alt = np.array([1.0, 0.0, 0.0]) if abs(T[0, 0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        n0 = alt - np.dot(alt, T[0]) * T[0]
    N[0] = _unit(n0)
    B[0] = _unit(np.cross(T[0], N[0]))
    for i in range(1, n):
        v = np.cross(T[i - 1], T[i])
        s = float(np.linalg.norm(v))
        c = float(np.clip(np.dot(T[i - 1], T[i]), -1.0, 1.0))
        if s < 1e-8:
            N[i] = N[i - 1]
        else:
            ax = v / s
            ang = math.atan2(s, c)
            ca, sa = math.cos(ang), math.sin(ang)
            ni = N[i - 1] * ca + np.cross(ax, N[i - 1]) * sa + ax * float(np.dot(ax, N[i - 1])) * (1.0 - ca)
            N[i] = _unit(ni - np.dot(ni, T[i]) * T[i])
        B[i] = _unit(np.cross(T[i], N[i]))
    return T, N, B


def _resample_polyline(pts, n_out):
    pts = np.asarray(pts, dtype=np.float64)
    if len(pts) == n_out:
        return pts.copy()
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    if total < 1e-9:
        return np.repeat(pts[:1], n_out, axis=0)
    u = np.linspace(0.0, total, int(n_out))
    return np.column_stack([np.interp(u, cum, pts[:, c]) for c in range(3)])


def _classify_zone(az_deg, el_deg):
    az = float(az_deg) % 360.0
    el = float(el_deg)
    if el >= 50.0:
        return "crown"
    if az < 42.0 or az > 318.0:
        return "bangs"
    if 42.0 <= az < 120.0:
        return "side_R"
    if 240.0 < az <= 318.0:
        return "side_L"
    return "back"


def _matches_zone(guide, zone_spec):
    if not zone_spec or zone_spec == "all":
        return True
    if zone_spec.startswith("group:"):
        return guide.group == zone_spec
    z = guide.zone
    if zone_spec == z:
        return True
    if zone_spec == "forehead":
        return z == "bangs"
    if zone_spec == "crown":
        return z == "crown" or (z != "bangs" and guide.el_deg >= 46.0)
    if zone_spec == "top":
        return z != "bangs" and (z in ("crown", "top") or guide.el_deg >= 34.0)
    if zone_spec == "left":
        return guide.az_deg >= 180.0 and z != "bangs"
    if zone_spec == "right":
        return guide.az_deg < 180.0 and z != "bangs"
    if zone_spec == "nape":
        return z == "back" and guide.el_deg <= 26.0
    if zone_spec == "inner":
        return guide.is_inner
    return False


def _resolve_anchor(head, anchors, name):
    cfg = dict((anchors or {}).get(str(name or "high_pony")) or {"az": 180.0, "el": 42.0, "offset_hu": 0.06, "radius_hu": 0.065})
    pos, nrm = head.surface_point(cfg["az"], cfg["el"], cfg["offset_hu"])
    right = np.cross(head.up, nrm)
    if np.linalg.norm(right) < 1e-5:
        right = head.right
    right = _unit(right)
    up = _unit(np.cross(nrm, right))
    return {
        "name": str(name),
        "az": float(cfg["az"]),
        "el": float(cfg["el"]),
        "pos": pos,
        "normal": nrm,
        "right": right,
        "up": up,
        "radius_m": float(cfg["radius_hu"]) * head.hu,
    }


def _generate_base_guides(head, base_cfg):
    density = int(base_cfg["density"])
    n_pts = int(base_cfg["samples_v"])
    length_m = float(base_cfg["length_hu"]) * head.hu
    width_m = float(base_cfg["strand_width_mm"]) * 0.001
    thick_m = float(base_cfg["thickness_mm"]) * 0.001
    profile = str(base_cfg.get("profile") or "CRESCENT")
    rng = np.random.default_rng(int(base_cfg.get("seed", 7)))

    guides = []
    # 2 concentric cranial rings (outer canopy + inner layer for authentic undercolor/layering)
    rings = [
        ("outer", False, max(6, int(round(density * 0.68))), 46.0, 0.020),
        ("inner", True, max(4, density - int(round(density * 0.68))), 18.0, 0.010),
    ]
    for ring_name, is_inner, count, el_base, off_hu in rings:
        for i in range(count):
            az = (360.0 * (i + 0.5) / count + float(base_cfg["part_az_deg"])) % 360.0
            el = el_base + float(rng.uniform(-6.0, 6.0))
            root, nrm = head.surface_point(az, el, off_hu)
            zone = _classify_zone(az, el)
            # Natural gravity drape sliding smoothly over cranial dome
            u = np.linspace(0.0, 1.0, n_pts)
            pts = np.zeros((n_pts, 3), dtype=np.float64)
            radial_out = _unit(np.array([nrm[0], nrm[1], 0.0]))
            for k, uk in enumerate(u):
                arc = uk * length_m
                # Wrap smoothly over dome then fall downward with slight outward sweep
                out_push = math.sin(min(math.pi * 0.5, uk * 2.2)) * (0.09 * head.hu)
                drop = arc * (0.25 + 0.75 * uk)
                pts[k] = root + nrm * (0.018 * head.hu * math.sin(math.pi * uk)) + radial_out * out_push - head.up * drop
            pts = head.push_outside(pts, clearance_hu=0.014 if not is_inner else 0.009)
            w_prof = width_m * (0.72 + 0.38 * np.sin(np.pi * np.clip(u, 0.0, 1.0)) * (1.0 - 0.65 * (u ** 1.7)))
            w_prof[-1] = max(0.0012, width_m * 0.14)
            lid = f"base_{ring_name}_{i:02d}"
            guides.append(SalonGuide(
                lock_id=lid,
                parent_id="root",
                step_id="base",
                role="base",
                lane=i,
                zone=zone,
                group=f"zone:{zone}",
                points=pts,
                widths_m=w_prof,
                thickness_m=thick_m,
                twist_rad=np.zeros(n_pts, dtype=np.float64),
                az_deg=az,
                el_deg=el,
                is_inner=is_inner,
                profile=profile,
            ))
    return guides


def _cubic_bezier(p0, p1, p2, p3, n):
    u = np.linspace(0.0, 1.0, int(n))[:, None]
    omt = 1.0 - u
    return (omt ** 3) * p0 + 3.0 * (omt ** 2) * u * p1 + 3.0 * omt * (u ** 2) * p2 + (u ** 3) * p3


def _build_hanging_braid_strands(head, anchor, step, base_width, thick_m, n_pts):
    """Build 3-strand hanging braid + tassel with exact sinusoidal helix around parallel-transport frame."""
    sid = step["step_id"]
    weave_sign = 1.0 if str(step.get("weave", "OVERHAND")).upper() != "UNDERHAND" else -1.0
    looseness = float(np.clip(step.get("looseness", 0.32), 0.0, 1.0))
    fineness = float(np.clip(step.get("fineness", 0.55), 0.1, 1.0))
    braid_frac = float(np.clip(step.get("braid_length", 0.82), 0.2, 1.0))
    total_len = float(step.get("length_hu", 1.25)) * head.hu

    # Centerline drooping naturally from tie anchor
    u = np.linspace(0.0, 1.0, max(n_pts, 28))
    p0 = anchor["pos"]
    p1 = p0 + anchor["normal"] * (0.20 * total_len) - head.up * (0.12 * total_len)
    p2 = p0 + anchor["normal"] * (0.24 * total_len) - head.up * (0.62 * total_len)
    p3 = p0 + anchor["normal"] * (0.14 * total_len) - head.up * total_len
    center = head.push_outside(_cubic_bezier(p0, p1, p2, p3, len(u)), clearance_hu=0.018)
    T_f, N_f, B_f = parallel_transport_frames(center, initial_normal=anchor["normal"])

    pitch = max(0.025 * head.hu, (0.28 - 0.17 * fineness) * head.hu)
    seg_s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(center, axis=0), axis=1))])
    amp_b = (0.042 + 0.036 * looseness) * head.hu
    amp_n = (0.020 + 0.016 * looseness) * head.hu
    braid_env = np.where(u <= braid_frac, 1.0, np.clip(1.0 - (u - braid_frac) / max(1.0 - braid_frac, 1e-4), 0.0, 1.0))
    braid_env *= np.clip(u / 0.08, 0.0, 1.0)
    taper = 1.0 - 0.52 * (u ** 1.3)

    out = []
    for lane in range(3):
        phi = 2.0 * math.pi * seg_s / pitch + 2.0 * math.pi * lane / 3.0
        pts = (
            center
            + (amp_b * braid_env * taper * np.cos(phi))[:, None] * B_f
            + (weave_sign * amp_n * braid_env * taper * np.sin(2.0 * phi))[:, None] * N_f
        )
        pts = head.push_outside(pts, clearance_hu=0.014)
        w = base_width * (0.85 + 0.45 * looseness) * (1.0 - 0.55 * (u ** 1.5))
        w[-1] = max(0.0015, base_width * 0.16)
        out.append(SalonGuide(
            lock_id=f"{sid}_plait_{lane}",
            parent_id=anchor["name"],
            step_id=sid,
            role="braid_strand",
            lane=lane,
            zone=str(step.get("zone") or "back"),
            group=str(step.get("group") or f"step:{sid}"),
            points=pts,
            widths_m=w,
            thickness_m=thick_m * (0.9 + 0.35 * looseness),
            twist_rad=0.35 * np.sin(phi),
            az_deg=anchor["az"],
            el_deg=anchor["el"],
            bone_chain=True,
        ))
    return out


def _build_scalp_braid_strands(head, anchor, step, base_width, thick_m, n_pts):
    """Build scalp-hugging French (sigma=+1) / Dutch (sigma=-1) geodesic 3-strand braid + feeder locks."""
    sid = step["step_id"]
    style = str(step.get("style", "FRENCH")).upper()
    sigma = -1.0 if style == "DUTCH" else 1.0
    looseness = float(np.clip(step.get("looseness", 0.30), 0.0, 1.0))
    fineness = float(np.clip(step.get("fineness", 0.60), 0.1, 1.0))

    waypoints = step.get("path_az_el") or [[180.0, 62.0], [180.0, 34.0], [180.0, 6.0], [180.0, -16.0]]
    raw_pts = []
    raw_nrms = []
    for az, el in waypoints:
        p, n = head.surface_point(az, el, offset_hu=0.022 + 0.012 * (1.0 if sigma < 0 else 0.0))
        raw_pts.append(p)
        raw_nrms.append(n)
    n_samples = max(n_pts, 32)
    center = _resample_polyline(np.asarray(raw_pts, dtype=np.float64), n_samples)
    # Re-project geodesic onto scalp clearance shell
    center = head.push_outside(center, clearance_hu=0.022)
    # Outward scalp normals along geodesic
    rel = center - head.center[None, :]
    N_f = rel / np.maximum(np.linalg.norm(rel, axis=1, keepdims=True), 1e-8)
    T_f, _, _ = parallel_transport_frames(center, initial_normal=N_f[0])
    B_f = np.cross(N_f, T_f)
    B_f /= np.maximum(np.linalg.norm(B_f, axis=1, keepdims=True), 1e-8)

    seg_s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(center, axis=0), axis=1))])
    pitch = max(0.028 * head.hu, (0.24 - 0.14 * fineness) * head.hu)
    amp_b = (0.036 + 0.028 * looseness) * head.hu
    amp_n = (0.015 + 0.014 * looseness) * head.hu
    lift_h = (0.016 if sigma > 0 else 0.028) * head.hu
    # Progressive cross-sectional growth as scalp feeders merge in
    growth = 0.65 + 0.55 * np.linspace(0.0, 1.0, n_samples)

    out = []
    for lane in range(3):
        phi = 2.0 * math.pi * seg_s / pitch + 2.0 * math.pi * lane / 3.0
        pts = (
            center
            + (amp_b * np.cos(phi))[:, None] * B_f
            + (lift_h + sigma * amp_n * np.sin(2.0 * phi))[:, None] * N_f
        )
        pts = head.push_outside(pts, clearance_hu=0.015)
        out.append(SalonGuide(
            lock_id=f"{sid}_{style.lower()}_{lane}",
            parent_id=anchor["name"],
            step_id=sid,
            role="braid_strand",
            lane=lane,
            zone=str(step.get("zone") or "crown"),
            group=str(step.get("group") or f"step:{sid}"),
            points=pts,
            widths_m=base_width * growth * (0.78 + 0.35 * looseness),
            thickness_m=thick_m * (0.95 + 0.3 * looseness),
            twist_rad=0.25 * np.sin(phi),
            az_deg=anchor["az"],
            el_deg=anchor["el"],
            bone_chain=False,
        ))

    # Progressive scalp feeder locks tangentially merging into alternating outer lobes
    n_feeders = max(4, min(12, int(round(seg_s[-1] / max(pitch * 0.65, 1e-4)))))
    for fi in range(n_feeders):
        side = -1.0 if (fi % 2 == 0) else 1.0
        idx = int(round((fi + 0.8) / (n_feeders + 1.0) * (n_samples - 1)))
        idx = max(1, min(n_samples - 2, idx))
        target = center[idx] + side * amp_b * 0.7 * B_f[idx] + lift_h * 0.6 * N_f[idx]
        origin_raw = center[idx] + side * (0.28 * head.hu) * B_f[idx] - (0.08 * head.hu) * T_f[idx]
        origin = head.push_outside(origin_raw[None, :], clearance_hu=0.014)[0]
        c1 = head.push_outside((origin + 0.45 * (target - origin) + 0.025 * head.hu * N_f[idx])[None, :], clearance_hu=0.015)[0]
        c2 = head.push_outside((target - 0.25 * (0.08 * head.hu) * T_f[idx] + 0.015 * head.hu * N_f[idx])[None, :], clearance_hu=0.015)[0]
        f_pts = head.push_outside(_cubic_bezier(origin, c1, c2, target, 10), clearance_hu=0.013)
        out.append(SalonGuide(
            lock_id=f"{sid}_feeder_{fi:02d}",
            parent_id=anchor["name"],
            step_id=sid,
            role="braid_feeder",
            lane=fi,
            zone=str(step.get("zone") or "crown"),
            group=str(step.get("group") or f"step:{sid}"),
            points=f_pts,
            widths_m=np.linspace(base_width * 0.72, base_width * 0.48, len(f_pts)),
            thickness_m=thick_m * 0.75,
            twist_rad=np.zeros(len(f_pts), dtype=np.float64),
            az_deg=anchor["az"],
            el_deg=anchor["el"],
        ))
    return out


def _build_bun_coil_strands(head, anchor, step, base_width, thick_m, n_pts):
    """Pin-local elliptical Archimedean spiral bun/chignon + optional anchor-level volume extensions."""
    sid = step["step_id"]
    turns = float(np.clip(step.get("turns", 2.5), 1.0, 5.0))
    max_r = float(np.clip(step.get("radius_hu", 0.14), 0.05, 0.35)) * head.hu
    ellip = float(np.clip(step.get("ellipticity", 0.88), 0.5, 1.3))
    ext_count = max(0, min(16, int(step.get("extensions", 4))))
    total_strands = 3 + ext_count
    O = anchor["pos"]
    U, V, N = anchor["right"], anchor["up"], anchor["normal"]
    n_samples = max(n_pts, 28)

    out = []
    theta_max = turns * 2.0 * math.pi
    r0 = 0.24 * max_r
    k_rad = (max_r - r0) / max(theta_max, 1e-6)
    p_lift = (0.38 * max_r) / max(theta_max, 1e-6)

    for lane in range(total_strands):
        phase = 2.0 * math.pi * lane / total_strands
        is_ext = lane >= 3
        rad_scale = 1.0 + (0.14 * ((lane % 3) - 1) if is_ext else 0.0)
        th = np.linspace(0.0, theta_max, n_samples)
        r = (r0 + k_rad * th) * rad_scale
        # Dome profile: rises outward along N then tucks back neatly near scalp at outer rim
        dome = p_lift * th * np.sin(np.linspace(0.25, 0.92 * math.pi, n_samples))
        pts = (
            O[None, :]
            + (r * np.cos(th + phase))[:, None] * U[None, :]
            + (r * ellip * np.sin(th + phase))[:, None] * V[None, :]
            + dome[:, None] * N[None, :]
        )
        pts = head.push_outside(pts, clearance_hu=0.015)
        u_t = np.linspace(0.0, 1.0, n_samples)
        w = base_width * (1.05 if not is_ext else 0.88) * (0.75 + 0.35 * np.sin(math.pi * u_t))
        out.append(SalonGuide(
            lock_id=f"{sid}_{'ext' if is_ext else 'coil'}_{lane:02d}",
            parent_id=anchor["name"],
            step_id=sid,
            role="extension" if is_ext else "bun_coil",
            lane=lane,
            zone=str(step.get("zone") or "back"),
            group=str(step.get("group") or f"step:{sid}"),
            points=pts,
            widths_m=w,
            thickness_m=thick_m * 1.1,
            twist_rad=0.45 * th,
            az_deg=anchor["az"],
            el_deg=anchor["el"],
            bone_chain=(lane == 0),
        ))
    return out


def _build_topsy_tail_strands(head, anchor, step, base_width, thick_m, n_pts):
    """Split gathered strands above tie aperture into counter-twisted banks + routed tail through aperture."""
    sid = step["step_id"]
    twist_rad_max = math.radians(float(np.clip(step.get("twist_deg", 175.0), 45.0, 360.0)))
    ap_m = float(np.clip(step.get("aperture_hu", 0.085), 0.03, 0.22)) * head.hu
    tail_len = float(step.get("tail_length_hu", 1.05)) * head.hu
    O = anchor["pos"]
    U, V, N = anchor["right"], anchor["up"], anchor["normal"]
    out = []

    # Left & right counter-twisted banks framing the aperture above the tie
    for bank_i, side in enumerate((-1.0, 1.0)):
        p0 = O + side * (1.25 * ap_m) * U + (1.45 * ap_m) * V
        p1 = O + side * (0.95 * ap_m) * U + (0.80 * ap_m) * V + (0.45 * ap_m) * N
        p2 = O + side * (0.42 * ap_m) * U + (0.15 * ap_m) * V + (0.35 * ap_m) * N
        p3 = O + side * (0.18 * ap_m) * U - (0.25 * ap_m) * V
        pts = head.push_outside(_cubic_bezier(p0, p1, p2, p3, max(12, n_pts // 2)), clearance_hu=0.015)
        u = np.linspace(0.0, 1.0, len(pts))
        out.append(SalonGuide(
            lock_id=f"{sid}_bank_{'L' if side < 0 else 'R'}",
            parent_id=anchor["name"],
            step_id=sid,
            role="topsy_bank",
            lane=bank_i,
            zone=str(step.get("zone") or "top"),
            group=str(step.get("group") or f"step:{sid}"),
            points=pts,
            widths_m=base_width * (0.95 + 0.20 * np.sin(math.pi * u)),
            thickness_m=thick_m * 1.15,
            twist_rad=side * twist_rad_max * u,
            az_deg=anchor["az"],
            el_deg=anchor["el"],
        ))

    # Tail strands routed up, through the aperture, and cascading down
    for lane in range(4):
        ang = (lane - 1.5) * 0.42
        lat = math.sin(ang) * anchor["radius_m"] * 0.85
        p0 = O + (0.75 * ap_m) * V + lat * U + (0.25 * ap_m) * N
        p1 = O + (0.25 * ap_m) * V + (0.6 * lat) * U + (0.55 * ap_m) * N
        p2 = O - (0.35 * tail_len) * head.up + (1.3 * lat) * U + (0.22 * tail_len) * N
        p3 = O - tail_len * head.up + (1.6 * lat) * U + (0.12 * tail_len) * N
        pts = head.push_outside(_cubic_bezier(p0, p1, p2, p3, n_pts), clearance_hu=0.015)
        u = np.linspace(0.0, 1.0, len(pts))
        out.append(SalonGuide(
            lock_id=f"{sid}_tail_{lane:02d}",
            parent_id=anchor["name"],
            step_id=sid,
            role="tail",
            lane=lane,
            zone=str(step.get("zone") or "top"),
            group=str(step.get("group") or f"step:{sid}"),
            points=pts,
            widths_m=base_width * (1.0 - 0.6 * (u ** 1.5)),
            thickness_m=thick_m,
            twist_rad=np.zeros(len(pts), dtype=np.float64),
            az_deg=anchor["az"],
            el_deg=anchor["el"],
            bone_chain=(lane in (1, 2)),
        ))
    return out


def compile_salon_recipe(recipe, *, head=None, precompiled_guides=None):
    """Compile a declarative salon recipe into canonical Guide IR + Ornaments (pure NumPy)."""
    rec = validate_salon_recipe(recipe)
    hf = head if head is not None else default_head_frame()
    base_cfg = rec["base_hair"]
    anchors = rec["anchors"]
    n_pts = int(base_cfg["samples_v"])
    base_width = float(base_cfg["strand_width_mm"]) * 0.001
    thick_m = float(base_cfg["thickness_mm"]) * 0.001

    guide_cage_telemetry = None
    if precompiled_guides is not None:
        guides = list(precompiled_guides)
    elif rec.get("guide_cage") or str(base_cfg.get("mode") or "").upper() == "GUIDE_CAGE":
        from . import guide_cage_math as gcm
        compiled_cage = gcm.compile_guide_cage(rec.get("guide_cage"), head=hf)
        guides = gcm.guide_cage_to_salon_guides(compiled_cage)
        guide_cage_telemetry = compiled_cage["telemetry"]
    else:
        guides = _generate_base_guides(hf, base_cfg)
    ornaments = []
    step_receipts = []

    for step in rec["steps"]:
        sid = step["step_id"]
        kind = step["kind"]
        if not step.get("enabled", True):
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": False, "affected": 0})
            continue
        zone = step.get("zone", "all")
        affected = [g for g in guides if _matches_zone(g, zone)]

        if kind == "partition":
            grp_name = str(step.get("group") or f"group:{sid}")
            for g in affected:
                g.group = grp_name
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": True, "affected": len(affected), "group": grp_name})

        elif kind == "cut":
            target_len = float(step.get("length_hu", 0.55)) * hf.hu
            taper = float(np.clip(step.get("taper", 0.8), 0.1, 1.0))
            for g in affected:
                seg = np.linalg.norm(np.diff(g.points, axis=0), axis=1)
                cum = np.concatenate([[0.0], np.cumsum(seg)])
                if cum[-1] > target_len and cum[-1] > 1e-6:
                    u_new = np.linspace(0.0, target_len, len(g.points))
                    g.points = np.column_stack([np.interp(u_new, cum, g.points[:, c]) for c in range(3)])
                    u_norm = np.linspace(0.0, 1.0, len(g.points))
                    g.widths_m = g.widths_m * (1.0 - (1.0 - taper) * (u_norm ** 2))
                    g.widths_m[-1] = max(0.001, g.widths_m[-1] * 0.35)
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": True, "affected": len(affected)})

        elif kind == "tie":
            anc = _resolve_anchor(hf, anchors, step.get("anchor", "high_pony"))
            out_group = str(step.get("group") or (zone if str(zone).startswith("group:") else f"group:{sid}"))
            for idx_a, g in enumerate(affected):
                root = g.points[0]
                root_n = _unit(root - hf.center)
                ring_ang = 2.0 * math.pi * idx_a / max(len(affected), 1)
                ring_pt = anc["pos"] + anc["radius_m"] * 0.45 * (math.cos(ring_ang) * anc["right"] + math.sin(ring_ang) * anc["up"])
                # Smooth gather curve hugging scalp into tie ring
                c1 = hf.push_outside((root + 0.35 * (ring_pt - root) + 0.04 * hf.hu * root_n)[None, :], clearance_hu=0.016)[0]
                c2 = hf.push_outside((ring_pt - 0.25 * (ring_pt - root) + 0.03 * hf.hu * anc["normal"])[None, :], clearance_hu=0.016)[0]
                g.points = hf.push_outside(_cubic_bezier(root, c1, c2, ring_pt, len(g.points)), clearance_hu=0.014)
                g.role = "gather"
                g.step_id = sid
                g.group = out_group
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": True, "affected": len(affected), "anchor": anc["name"]})

        elif kind == "braid":
            anc = _resolve_anchor(hf, anchors, step.get("anchor", "high_pony"))
            style = str(step.get("style", "HANGING")).upper()
            if style in ("FRENCH", "DUTCH"):
                new_strands = _build_scalp_braid_strands(hf, anc, step, base_width, thick_m, n_pts)
            else:
                new_strands = _build_hanging_braid_strands(hf, anc, step, base_width, thick_m, n_pts)
            guides.extend(new_strands)
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": True, "added": len(new_strands), "style": style})

        elif kind in ("bun", "coil"):
            anc = _resolve_anchor(hf, anchors, step.get("anchor", "half_up"))
            new_strands = _build_bun_coil_strands(hf, anc, step, base_width, thick_m, n_pts)
            guides.extend(new_strands)
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": True, "added": len(new_strands)})

        elif kind == "topsy_tail":
            anc = _resolve_anchor(hf, anchors, step.get("anchor", "half_up"))
            new_strands = _build_topsy_tail_strands(hf, anc, step, base_width, thick_m, n_pts)
            guides.extend(new_strands)
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": True, "added": len(new_strands)})

        elif kind == "loosen":
            amt = float(np.clip(step.get("amount", 0.25), 0.0, 1.0)) * 0.055 * hf.hu
            for g in affected:
                u = np.linspace(0.0, 1.0, len(g.points))
                env = np.sin(math.pi * u) ** 1.5
                out_dir = g.points - hf.center[None, :]
                out_dir /= np.maximum(np.linalg.norm(out_dir, axis=1, keepdims=True), 1e-8)
                g.points = hf.push_outside(g.points + (amt * env)[:, None] * out_dir, clearance_hu=0.014)
                g.widths_m = g.widths_m * (1.0 + 0.18 * float(step.get("amount", 0.25)) * env)
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": True, "affected": len(affected)})

        elif kind == "ornament":
            anc = _resolve_anchor(hf, anchors, step.get("anchor", "high_pony"))
            rgb = tuple(float(c) for c in (step.get("color_rgb") or (0.75, 0.18, 0.24))[:3])
            ornaments.append(SalonOrnament(
                step_id=sid,
                anchor=anc["name"],
                ornament_kind=str(step.get("ornament_kind") or "HAIR_TIE").upper(),
                position=anc["pos"],
                normal=anc["normal"],
                right=anc["right"],
                up=anc["up"],
                radius_m=anc["radius_m"],
                color_rgb=rgb,
            ))
            step_receipts.append({"step_id": sid, "kind": kind, "enabled": True, "ornament": ornaments[-1].ornament_kind})

    out = {
        "recipe": rec,
        "head_frame": hf,
        "guides": guides,
        "ornaments": ornaments,
        "step_receipts": step_receipts,
    }
    if guide_cage_telemetry is not None:
        out["guide_cage_telemetry"] = guide_cage_telemetry
    return out


# ---------------------------------------------------------------------------
# Emitters: (1) StylizedHairSpec (Entry #6 compatible), (2) Hair Card Studio
# ---------------------------------------------------------------------------

def emit_stylized_hair_spec(compiled, *, head_object="Head", construction_method="LAYERED_CLUMPS"):
    """Emit a canonical ``StylizedHairSpec`` dict (``spline_3d`` locks) + bone-chain descriptors."""
    guides = [g for g in compiled["guides"] if getattr(g, "visible", True)]
    ornaments = compiled["ornaments"]
    layers_by_name = {}
    bone_chains = []

    for g in guides:
        layer_name = {
            "base": "L2_Primary",
            "gather": "L2_Gather",
            "braid_strand": "L3_Braid",
            "braid_feeder": "L3_Braid",
            "bun_coil": "L3_Updo",
            "extension": "L3_Updo",
            "topsy_bank": "L3_Updo",
            "tail": "L3_Tail",
        }.get(g.role, "L2_Primary")
        if g.is_inner:
            layer_name = "L1_Inner"
        layers_by_name.setdefault(layer_name, []).append({
            "id": g.lock_id,
            "mode": "spline_3d",
            "points_xyz": np.round(g.points, 5).tolist(),
            "widths_mm": np.round(g.widths_m * 1000.0, 3).tolist(),
            "thickness_mm": round(g.thickness_m * 1000.0, 3),
            "samples_v": int(len(g.points)),
            "profile": g.profile,
            "salon_meta": {
                "parent_id": g.parent_id,
                "step_id": g.step_id,
                "role": g.role,
                "lane": g.lane,
                "zone": g.zone,
                "is_inner": g.is_inner,
            },
        })
        if g.bone_chain:
            # 5-bone arc-spaced kinematic chain for Hair Physics Rig / XPBD Hair Dynamics
            chain_pts = _resample_polyline(g.points, 6)
            bone_chains.append({
                "chain_id": f"HairBone_{g.lock_id}",
                "lock_id": g.lock_id,
                "role": g.role,
                "joints_xyz": np.round(chain_pts, 5).tolist(),
            })

    layers = [
        {"name": lname, "profile": "CRESCENT", "locks": locks}
        for lname, locks in sorted(layers_by_name.items())
    ]
    accessories = [
        {
            "id": o.step_id,
            "kind": o.ornament_kind,
            "anchor": o.anchor,
            "position": np.round(o.position, 5).tolist(),
            "normal": np.round(o.normal, 5).tolist(),
            "radius_m": round(o.radius_m, 5),
            "color_rgb": list(o.color_rgb),
        }
        for o in ornaments
    ]
    return {
        "head_object": str(head_object),
        "construction_method": str(construction_method),
        "cameras": {
            "front": {"view": "FRONT", "ortho": True},
            "side": {"view": "RIGHT", "ortho": True},
            "back": {"view": "BACK", "ortho": True},
        },
        "layers": layers,
        "accessories": accessories,
        "bone_chains": bone_chains,
        "salon_provenance": compiled["recipe"],
    }


def emit_hair_card_studio_recipe(compiled):
    """Emit a ``hair_card_studio_spec.validate_recipe``-compatible Hair Card Studio v1 recipe."""
    guides = [g for g in compiled["guides"] if getattr(g, "visible", True)]
    by_grp = {}
    for g in guides:
        key = g.cage_group or f"{g.role}_{g.zone}"
        by_grp.setdefault(key, []).append(g)
    zone_map = {
        "BANGS": ["forehead"], "SIDEBURNS": ["sideburn_L", "sideburn_R"],
        "SIDE_L1": ["left", "right"], "SIDE_L2": ["left", "right"],
        "BACK_L1": ["back", "nape"], "BACK_L2": ["back", "crown"],
    }
    layers = []
    for idx, (key, glist) in enumerate(sorted(by_grp.items())):
        avg_len_hu = float(np.mean([
            float(np.sum(np.linalg.norm(np.diff(g.points, axis=0), axis=1))) / max(float(compiled["head_frame"].hu), 0.1)
            for g in glist
        ]))
        avg_w_hu = float(np.mean([float(np.max(g.widths_m)) / max(float(compiled["head_frame"].hu), 0.1) for g in glist]))
        lid = f"cage_{idx:02d}_{key.lower()}"
        layers.append({
            "id": lid,
            "name": key.replace("_", " ").title(),
            "tier": "structural",
            "shell": min(12, idx + 1),
            "visible": True,
            "locked": False,
            "region": {"zones": zone_map.get(key, ["back"])},
            "flow": {"type": "guides"},
            "shape": {"length_hu": round(max(0.2, min(2.8, avg_len_hu)), 3)},
            "cards": {
                "slot": "DENSE_A" if idx < 4 else "MID_A",
                "profile": "ARCH" if glist[0].profile != "FLAT_RIBBON" else "FLAT",
                "width_hu": round(max(0.03, min(0.35, avg_w_hu)), 3),
                "count": max(2, min(120, len(glist) * 2)),
                "segments": max(4, min(24, len(glist[0].points) - 1)),
            },
        })
    return {
        "version": 1,
        "preset": "LAYERED_BOB",
        "seed": 7,
        "tri_budget": 15000,
        "atlas_resolution": 1024,
        "shader_profile": "PORTABLE",
        "layers": layers,
    }


def emit_hair_card_recipe(compiled):
    """Emit a Hair Card Studio layer/guide payload preserving glTF 2.0 PORTABLE export contract."""
    guides = [g for g in compiled["guides"] if getattr(g, "visible", True)]
    groups = {}
    for g in guides:
        key = f"{g.role}_{g.zone}"
        groups.setdefault(key, []).append(g)

    layers = []
    for idx, (key, glist) in enumerate(sorted(groups.items())):
        role = glist[0].role
        flow_type = {
            "gather": "gather",
            "tail": "tail",
            "braid_strand": "braid",
            "braid_feeder": "braid_feeder",
            "bun_coil": "bun",
            "extension": "bun",
            "topsy_bank": "topsy_tail",
        }.get(role, "fall")
        layers.append({
            "id": f"salon_{idx:02d}_{key}",
            "flow": flow_type,
            "zone": glist[0].zone,
            "card_profile": "ARCH" if role in ("braid_strand", "bun_coil", "extension") else "FLAT",
            "atlas_slot": "DENSE_A" if role in ("base", "gather", "bun_coil") else "MID_A",
            "portable_gltf": True,
            "guide_count": len(glist),
            "guides_xyz": [np.round(g.points, 5).tolist() for g in glist],
            "widths_m": [np.round(g.widths_m, 5).tolist() for g in glist],
        })
    return {
        "schema": "angelo-hair-card-salon/1",
        "portable_gltf": True,
        "anchors": compiled["recipe"]["anchors"],
        "layers": layers,
        "accessories": [
            {"id": o.step_id, "kind": o.ornament_kind, "position": np.round(o.position, 5).tolist(),
             "radius_m": round(o.radius_m, 5), "color_rgb": list(o.color_rgb)}
            for o in compiled["ornaments"]
        ],
    }


# ---------------------------------------------------------------------------
# Track 2: Semantic Zone Dye (WHOLE / INNER / TIPS / STREAKS / RESET) & Bleach Lift (0..3)
# ---------------------------------------------------------------------------

def bleach_lift_linear_rgb(base_rgb, bleach_stage=0):
    """Physically calibrated hair bleach lift stages (0=none, 1=chestnut/brass, 2=golden, 3=pale platinum)."""
    rgb = np.clip(np.asarray(base_rgb, dtype=np.float32), 0.005, 1.0)
    stage = int(np.clip(bleach_stage, 0, 3))
    if stage == 0:
        return rgb.copy()
    # Target undertone linear RGBs for 1x, 2x, 3x peroxide lift
    targets = {
        1: np.array([0.34, 0.16, 0.06], dtype=np.float32),  # warm auburn/brass lift
        2: np.array([0.66, 0.48, 0.18], dtype=np.float32),  # golden yellow lift
        3: np.array([0.86, 0.82, 0.68], dtype=np.float32),  # pale platinum base
    }
    alpha = {1: 0.48, 2: 0.74, 3: 0.90}[stage]
    lifted = np.maximum(rgb, rgb * (1.0 - alpha) + targets[stage] * alpha)
    return np.clip(lifted, 0.005, 0.98)


def apply_zone_dye_and_bleach(
    base_rgb_img,
    *,
    dye_zone="WHOLE",
    dye_rgb=(0.92, 0.32, 0.56),
    bleach_stage=0,
    strength=0.85,
    tip_fraction=0.32,
    streak_count=6,
    is_inner_mask=None,
    v_coord_map=None,
    u_coord_map=None,
):
    """Apply semantic salon zone dye & bleach lift to a linear RGB texture ``[H, W, 3]`` or per-vertex array ``[N, 3]``."""
    img = np.asarray(base_rgb_img, dtype=np.float32).copy()
    zone = str(dye_zone or "WHOLE").upper()
    if zone == "RESET":
        return img, np.zeros(img.shape[:-1], dtype=np.float32)

    is_2d = img.ndim == 3
    if is_2d:
        h, w, _ = img.shape
        v_map = v_coord_map if v_coord_map is not None else np.broadcast_to(np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None], (h, w))
        u_map = u_coord_map if u_coord_map is not None else np.broadcast_to(np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :], (h, w))
    else:
        n = img.shape[0]
        v_map = v_coord_map if v_coord_map is not None else np.linspace(0.0, 1.0, n, dtype=np.float32)
        u_map = u_coord_map if u_coord_map is not None else np.linspace(0.0, 1.0, n, dtype=np.float32)

    if zone == "WHOLE":
        mask = np.ones_like(v_map, dtype=np.float32)
    elif zone == "INNER":
        if is_inner_mask is not None:
            mask = np.clip(np.asarray(is_inner_mask, dtype=np.float32), 0.0, 1.0)
        else:
            # Default inner-undercolor region: lower half of UV atlas or inner strand band
            mask = np.clip((v_map - 0.35) / 0.25, 0.0, 1.0).astype(np.float32)
    elif zone == "TIPS":
        tf = float(np.clip(tip_fraction, 0.05, 0.85))
        t0 = max(0.0, 1.0 - tf - 0.10)
        t1 = max(t0 + 1e-4, 1.0 - tf * 0.35)
        x = np.clip((v_map - t0) / (t1 - t0), 0.0, 1.0)
        mask = (x * x * (3.0 - 2.0 * x)).astype(np.float32)
    elif zone == "STREAKS":
        sc = max(1, int(streak_count))
        phase = np.sin(u_map * (math.pi * sc))
        mask = np.clip((np.abs(phase) - 0.72) / 0.16, 0.0, 1.0).astype(np.float32)
    else:
        raise ValueError(f"Unsupported dye_zone {zone!r}")

    lifted = bleach_lift_linear_rgb(img, bleach_stage=bleach_stage)
    dye = np.clip(np.asarray(dye_rgb[:3], dtype=np.float32), 0.0, 1.0)
    # Deposit dye over the bleached luminance so bright pastel/vivid colors pop cleanly after bleach lift
    lum = np.clip(0.2126 * lifted[..., 0] + 0.7152 * lifted[..., 1] + 0.0722 * lifted[..., 2], 0.08, 1.0)
    dyed = np.clip(dye * (0.45 + 0.85 * lum[..., None]), 0.0, 1.0)
    eff = mask * float(np.clip(strength, 0.0, 1.0))
    # Even at strength=0, bleach lift alone still applies within the zone mask
    base_after_bleach = img * (1.0 - mask[..., None]) + lifted * mask[..., None]
    out = base_after_bleach * (1.0 - eff[..., None]) + dyed * eff[..., None]
    return np.clip(out, 0.0, 1.0).astype(np.float32), mask


# ---------------------------------------------------------------------------
# Track 3: Interactive Blow-Dry Airflow Shaping (bakes rest-shape flow)
# ---------------------------------------------------------------------------

def apply_blow_dry_airflow(guides, head, *, origin, direction, radius_m=0.35, strength=0.6):
    """Sweep hair guide polylines along a directional airflow cone while preserving roots, arc lengths & clearance."""
    orig = np.asarray(origin, dtype=np.float64)
    w_dir = _unit(np.asarray(direction, dtype=np.float64))
    rad = max(0.02, float(radius_m))
    stren = float(np.clip(strength, 0.0, 2.0))
    affected = 0

    for g in guides:
        pts = g.points.copy()
        n = len(pts)
        if n < 2:
            continue
        rest_lens = np.linalg.norm(np.diff(pts, axis=0), axis=1)
        dists = np.linalg.norm(pts - orig[None, :], axis=1)
        falloff = np.clip(1.0 - dists / rad, 0.0, 1.0)
        falloff = falloff * falloff * (3.0 - 2.0 * falloff)
        if float(falloff.max()) < 1e-4:
            continue
        affected += 1
        u = np.linspace(0.0, 1.0, n)
        # Root stays pinned (u=0 -> 0), tips catch full airflow sweep
        disp = (stren * 0.09 * head.hu) * (falloff * (u ** 1.35))[:, None] * w_dir[None, :]
        pts[1:] += disp[1:]
        pts[1:] = head.push_outside(pts[1:], clearance_hu=0.014)
        # Restore exact segment lengths from root outward so strands never stretch
        for k in range(1, n):
            dv = pts[k] - pts[k - 1]
            dl = float(np.linalg.norm(dv))
            if dl > 1e-9:
                pts[k] = pts[k - 1] + dv * (rest_lens[k - 1] / dl)
        pts[1:] = head.push_outside(pts[1:], clearance_hu=0.013)
        g.points = pts
    return affected
