# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sample a directed guide, carry a stable cross-section, and close the free tip."""

import numpy as np


def unit(a):
    return a / np.maximum(1e-12, np.linalg.norm(a, axis=-1, keepdims=True))


def sample(points, side_count, spacing):
    # Monotone slopes keep width and depth between adjacent artist values.
    p = np.asarray(points, dtype=float)
    chord = np.linalg.norm(np.diff(p[:, :3], axis=0), axis=-1)
    if np.any(chord < 1.e-4):
        raise ValueError("Consecutive guide points must be distinct")
    knots = np.r_[0., chord.cumsum()]
    slopes = np.diff(p, axis=0) / chord[:, None]
    tangent = np.vstack([slopes[0], .5 * (slopes[1:] + slopes[:-1]), slopes[-1]])
    # Natural cubic interpolation for position keeps curvature continuous
    # where adjacent chords have different lengths.
    mat = np.diag(np.r_[2 / chord[0], 2 / chord[1:] + 2 / chord[:-1], 2 / chord[-1]])
    mat += np.diag(1 / chord, 1) + np.diag(1 / chord, -1)
    rhs = slopes[:, :3] * (3 / chord[:, None])
    tangent[:, :3] = np.linalg.solve(mat, np.vstack([rhs[0], rhs[1:] + rhs[:-1], rhs[-1]]))
    left, right = slopes[:-1, 3:], slopes[1:, 3:]
    same = left * right > 0
    tangent[1:-1, 3:] = np.divide(2 * left * right, left + right, where=same, out=np.zeros_like(left))
    count = int(np.clip(np.ceil(knots[-1] / spacing) + 1, max(12, len(points) * 2), 128))
    sides = int(np.clip(np.ceil(np.max(p[:, 3:]) / (spacing * 1.25)) * 2, 6, side_count))

    def evaluate(s):
        i = np.clip(np.searchsorted(knots, s) - 1, 0, len(knots) - 2)
        h = chord[i, None]
        u = (s[:, None] - knots[i, None]) / h
        return ((1-u)**2 * ((1+2*u)*p[i] + u*h*tangent[i])
                + u**2 * ((3-2*u)*p[i+1] - (1-u)*h*tangent[i+1]))

    # Redistribute the resolution towards bends while retaining both endpoints.
    dense = np.unique(np.r_[np.linspace(0., knots[-1], 8 * count), knots])
    curve = evaluate(dense)
    dirs = unit(np.gradient(curve[:, :3], dense, axis=0))
    turns = np.linalg.norm(np.diff(dirs, axis=0), axis=1)
    cost = np.r_[0., np.cumsum(np.diff(dense) + spacing * 2.2 * turns)]
    samples = np.interp(np.linspace(0, cost[-1], count), cost, dense)
    return evaluate(samples), sides


def _frame(c, axis, roll):
    tangent = unit(np.gradient(c, axis=0))
    normals = []
    for i, t in enumerate(tangent):
        target = axis[i] - t * (axis[i] @ t)
        if not normals:
            if np.linalg.norm(target) < 1.e-7:
                seed = np.eye(3)[np.argmin(abs(t))]
                target = seed - t * (seed @ t)
            n = unit(target)
        else:
            a = tangent[i - 1]
            cross = np.cross(a, t)
            last = normals[-1]
            # Shortest rotation from the previous tangent. Antiparallel tangents
            # have no unique rolling frame and usually indicate a cusp.
            if 1 + a @ t < 1.e-5:
                raise ValueError("Guide reverses direction at a cusp")
            prev = last + np.cross(cross, last) + np.cross(cross, np.cross(cross, last)) / (1 + a @ t)
            if target @ prev < 0:
                target *= -1
            n = unit(prev + .25 * target)
        normals.append(n)
    n = np.array(normals)
    width = np.cross(n, tangent)
    r = np.radians(np.interp(np.linspace(0., 1., len(c)), np.linspace(0., 1., len(roll)), roll))[:, None]
    return width * np.cos(r) + n * np.sin(r), n * np.cos(r) - width * np.sin(r)


def sweep(guide, settings):
    samples, sides = sample(guide["knots_mm"], settings["max_sides"], settings["spacing_mm"])
    centers = samples[:, :3]
    if "comb" in guide:
        # A smooth transition protects the roots and the shape of the distal curl.
        # Transport frames on the edited curve so cross-sections follow its new tangent.
        comb = guide["comb"]
        dist = np.r_[0., np.linalg.norm(np.diff(centers, axis=0), axis=1).cumsum()]
        interval = comb["to_arc"] - comb["from_arc"]
        u = np.clip((dist / dist[-1] - comb["from_arc"]) / interval, 0., 1.)
        centers = centers + (u**2 * (3. - 2. * u))[:, None] * np.asarray(comb["offset_mm"])
        if np.any(np.linalg.norm(np.diff(centers, axis=0), axis=1) < 1.e-6):
            raise ValueError("Comb offset collapsed consecutive rows")
    a = np.deg2rad(guide["azimuth_deg"])
    axis = np.tile([np.sin(a), -np.cos(a), 0.], (len(centers), 1))
    axis[:, 2] = np.clip((centers[:, 2] - settings["equator_mm"]) / settings["crown_rise_mm"], 0., 2.)
    wide, normal = _frame(centers, axis, guide.get("roll_deg", [0.]))
    # Bend inside a finite cross-section. Limit width locally when its inner
    # rail would otherwise fold over itself.
    arc = np.r_[0., np.linalg.norm(np.diff(centers, axis=0), axis=1).cumsum()]
    if np.any(np.diff(arc) < 1.e-6):
        raise ValueError("Coincident guide samples")
    direction = unit(np.gradient(centers, arc, axis=0))
    curvature = np.gradient(direction, arc, axis=0)
    width = samples[:, 3] * .5
    depth = samples[:, 4] * .5
    inner = np.hypot(width * np.sum(wide * curvature, axis=1), depth * np.sum(normal * curvature, axis=1))
    scale = .84 / np.maximum(inner, .84)
    if guide.get("root_taper_mm"):
        # Keep a narrow, nonzero ring so the root cap stays manifold.
        blend = np.minimum(arc / guide["root_taper_mm"], 1.)
        scale *= .05 + .95 * blend**2 * (3 - 2 * blend)
    # Place the seam on the concealed side of the sweep.
    angle = np.arange(sides) / sides * (2*np.pi) - np.pi/2
    u, v = np.cos(angle), np.sin(angle)
    relief = v * (1. + guide.get("relief", .035) * np.cos(u * 7. + guide.get("phase", 0.)))
    delta = (wide[:, None] * (width[:, None] * u)[:, :, None]
             + normal[:, None] * (depth[:, None] * relief)[:, :, None])
    delta -= delta.mean(1, keepdims=True)
    # On a tight bend even nonuniform sampling can make the inside rails
    # exchange order. Keep each ring in its own half of the adjacent chords.
    steps = np.diff(centers, axis=0)
    direction = unit(steps)[:, None]
    room = .47 * np.diff(arc)
    for rings, limits, sign in ((delta[:-1], scale[:-1], 1.), (delta[1:], scale[1:], -1.)):
        reach = np.max(sign * np.sum(rings * direction, axis=2), axis=1)
        np.minimum(limits, room / np.maximum(1.e-12, reach), out=limits)
    for _ in range(3):
        neighbors = np.minimum(np.r_[scale[0], scale[:-1]], np.r_[scale[1:], scale[-1]])
        scale = np.minimum(scale, neighbors + .16)
    return centers[:, None, :] + delta * scale[:, None, None]


def surface(rings):
    """Return points, faces, vertex row numbers and face-corner UVs with a single tip."""
    count, sides, _ = rings.shape
    points = np.vstack([rings[:-1].reshape(-1, 3), rings[-1].mean(0)])
    rows = np.r_[np.repeat(np.arange(count-1), sides), count-1].astype(np.int32)
    centers = rings.mean(axis=1)
    length = np.r_[0., np.linalg.norm(np.diff(centers, axis=0), axis=1).cumsum()]
    v = length / length[-1]
    faces, uv = [], []
    for i in range(count - 1):
        for j in range(sides):
            a, b = i*sides + j, i*sides + (j+1) % sides
            low, high = j / sides, (j+1) / sides
            uv.extend([(low, v[i]), (high, v[i])])
            if i == count-2:
                faces.append((a, b, len(points)-1))
                uv.append(((low+high)*.5, 1.))
            else:
                faces.append((a, b, b+sides, a+sides))
                uv.extend([(high, v[i+1]), (low, v[i+1])])
    faces.append(tuple(reversed(range(sides))))
    uv.extend([(.5 + .08*np.cos(i*2*np.pi/sides), .015 + .012*np.sin(i*2*np.pi/sides))
               for i in reversed(range(sides))])
    return points, faces, rows, np.asarray(uv)
