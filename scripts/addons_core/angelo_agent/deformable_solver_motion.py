# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mass and moving contact constraints for DAT cloth."""

import heapq
from time import perf_counter

import numpy as np

from .cloth_body_eval import garment_solidify_inward_m
from .deformable_bvh_bridge import NativeBvh, bvh_native_available
from .deformable_solver_hem import build_hem
from .deformable_solver_tension import relax_contact, spread_tension, tension_spans


def cloth_vertex_masses(verts, tris, gsm, density):
    """Lump one third of each triangle's area onto its corners, in kilograms."""
    a, b, c = tris.T
    areas = np.linalg.norm(np.cross(verts[b] - verts[a], verts[c] - verts[a]), axis=1) * 0.5
    area = np.bincount(tris.ravel(), weights=np.repeat(areas / 3.0, 3), minlength=len(verts)).astype(float, copy=False)
    # Wire-only meshes have no measurable area. Keep the previous nominal patch for loose points.
    area[area == 0] = 0.002
    return np.maximum(1e-9, area * (gsm * 0.001) * np.clip(density, 0.2, 5.0))


def _length(v):
    return np.sqrt(np.einsum("ij,ij->i", v, v))


def limit_learned_step(dx, gradient, diagonal):
    """Use the same local descent region as the C++ and Metal cloth kernels."""
    step = -.65 * gradient / np.maximum(diagonal[:, None], 1e-4)
    step *= np.minimum(1., .04 / np.maximum(_length(step), 1e-12))[:, None]
    error = dx - step
    return step + error * np.minimum(1., .5 * _length(step) / np.maximum(_length(error), 1e-12))[:, None]


def _pin_distances(sim):
    """Shortest rest paths to hard attachments. Disconnected panels stay unconstrained."""
    adj = [[] for _ in sim.pos]
    for (i, j), length in zip(sim.edges, sim.rest_lens):
        adj[i].append((j, length))
        adj[j].append((i, length))
    anchors = np.arange(len(adj))
    limits = np.full(len(adj), np.inf)
    limits[sim.pin_mask] = 0
    queue = [(0., i) for i in np.flatnonzero(sim.pin_mask)]
    while queue:
        length, i = heapq.heappop(queue)
        if length > limits[i]:
            continue
        for j, edge_length in adj[i]:
            candidate = length + edge_length
            if candidate < limits[j]:
                limits[j] = candidate
                anchors[j] = anchors[i]
                heapq.heappush(queue, (candidate, j))
    return anchors, limits


def _boundary_stencils(triangles):
    """Four consecutive controls on each regular open Catmull-Clark edge."""
    edges = np.concatenate((triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]))
    edges, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
    a, b = edges[counts == 1].T
    degree = np.bincount(np.concatenate((a, b)))
    sums = np.zeros_like(degree)
    np.add.at(sums, a, b)
    np.add.at(sums, b, a)
    valid = (degree[a] == 2) & (degree[b] == 2)
    a, b = a[valid], b[valid]
    return np.column_stack((sums[a] - b, a, b, sums[b] - a))


_u = np.linspace(0., 1., 5)[:, None]
_CUBIC = np.hstack(((1 - _u)**3, 3*_u**3 - 6*_u**2 + 4, -3*_u**3 + 3*_u**2 + 3*_u + 1, _u**3)) / 6


def _project_boundary(pos, controls, free, surface, gap, radius):
    """A smoothed hem can cross the shin between two clear vertices."""
    if not len(controls):
        return
    probes = (_CUBIC @ pos[controls]).reshape(-1, 3)
    _, normals, dist = surface.query(probes, max_radius=radius)
    dist = np.where(np.abs(dist) < radius, dist, radius)
    worst = dist.reshape(len(controls), -1).argmin(axis=1) + len(_CUBIC) * np.arange(len(controls))
    active = dist[worst] < .5 * gap
    if not np.any(active):
        return
    ids = controls[active, 1:3].ravel()
    samples = np.repeat(worst[active], 2)
    depth = np.zeros(len(pos))
    np.maximum.at(depth, ids, gap - dist[samples])
    selected = free[ids] & (depth[ids] == gap - dist[samples])
    vi = ids[selected]
    pos[vi] += normals[samples[selected]] * np.minimum(depth[vi], 2.5 * gap)[:, None]


def _surface_clearance(pos, triangles, free, surface, gap, radius, smoothing, side=1.):
    """Support the panel between vertices, including the inward drift of subdivided folds."""
    _, normal, sd = surface.query(pos, max_radius=radius)
    near = np.abs(sd) < radius
    mobile = near & free
    cap = 2.5 * gap
    hit = mobile & (side * sd < gap)
    pos[hit] += normal[hit] * (side * np.minimum(cap, gap - side * sd[hit]))[:, None]
    if not len(triangles) or not np.any(mobile):
        return
    # A face spanning a convex knee can intersect skin with all corners clear.
    # Test both the original and smoothed faces. At an open hem the actual
    # subdivision boundary can stay much closer to the original edge.
    faces = triangles[np.any(mobile[triangles], axis=1)]
    if not len(faces):
        return
    corners = pos[faces]
    if np.any(smoothing):
        corners = np.concatenate((corners, corners + smoothing[faces]))
    # Batch centroids and all three edge midpoints into a single query.
    a, b, c = corners.transpose(1, 0, 2)
    probes = np.vstack(((a + b + c) / 3, (a + b) / 2, (b + c) / 2, (c + a) / 2))
    _, normals, dist = surface.query(probes, max_radius=radius)
    gap_error = np.where(np.abs(dist) < radius, gap - side * dist, 0.)
    # Use the worst sample on a face, then the worst face touching each corner.
    worst = gap_error.reshape(-1, len(faces)).argmax(axis=0)
    which = np.arange(len(faces)) + len(faces) * worst
    active = gap_error[which] > 0
    if not np.any(active):
        return
    ids = faces[active].ravel()
    samples = np.repeat(which[active], 3)
    depth = np.zeros(len(pos))
    np.maximum.at(depth, ids, gap_error[samples])
    selected = free[ids] & (depth[ids] == gap_error[samples])
    vi = ids[selected]
    pos[vi] += normals[samples[selected]] * (side * np.minimum(depth[vi], cap))[:, None]


def _contact_steps(previous, current, faces, pos, gap, requested):
    """Limit surface travel near the sheet without subdividing for distant motion."""
    stride = min(.01, max(.002, 2. * gap))
    travel = _length(current - previous)
    fast = travel > requested * stride
    if not np.any(fast):
        return requested
    # Swept triangle bounds include large props whose corners all miss the cloth.
    candidates = faces[fast[faces].any(axis=1)]
    pad = max(.02, 4 * gap)
    low, high = pos.min(axis=0) - pad, pos.max(axis=0) + pad
    for axis in range(3):
        a, b = previous[:, axis][candidates], current[:, axis][candidates]
        candidates = candidates[(np.minimum(a, b).min(axis=1) <= high[axis]) &
                                (np.maximum(a, b).max(axis=1) >= low[axis])]
        if not len(candidates):
            return requested
    # A teleport should never turn a single frame into an unbounded bake.
    return max(requested, min(32, int(np.ceil(travel[candidates].max() / stride))))


def _fold_limits(rest, edges):
    """Bound local compression across two connected edges, including both quad diagonals."""
    # Structural springs alone allow a quad to shear flat or fold back on
    # itself. Use rest chords so a sewn crease can keep its original angle.
    # Ignore high-valence poles to bound setup cost on triangle fans.
    if not len(edges):
        return np.empty((0, 2), dtype=np.int32), np.empty(0)
    center, other = np.vstack((edges, edges[:, ::-1])).T
    degree = np.bincount(center, minlength=len(rest))
    offsets = np.cumsum(degree) - degree
    vertices = np.flatnonzero((degree >= 2) & (degree <= 8))
    order = other[center.argsort(kind="stable")]
    a, b = np.triu_indices(8, 1)
    row, col = np.nonzero(degree[vertices, None] > b)
    mid = vertices[row]
    u = order[offsets[mid] + a[col]]
    v = order[offsets[mid] + b[col]]
    # Exclude acute rest folds. An equal-edge right angle can close
    # to about 67 degrees before the compression limit engages.
    path = _length(rest[u] - rest[mid]) + _length(rest[v] - rest[mid])
    chord = _length(rest[u] - rest[v])
    keep = (chord > .5 * path) & (path > 1.e-8)
    pairs = np.sort(np.column_stack((u[keep], v[keep])), axis=1)
    pairs, idx = np.unique(pairs, axis=0, return_index=True)
    return pairs, .78 * chord[keep][idx]


class MovingCloth:
    """Advance native DAT with moving body geometry and long-range attachment constraints."""

    def __init__(self, sim, slices, preset=None, bend_map=None):
        self.sim = sim
        self.layers = [(slice(i, j), sim.tris[t:u] - i) for _, i, j, t, u in slices]
        self.previous = self.current = self.faces = None
        self.output = None
        self.anchors, limits = _pin_distances(sim)
        # Preserve the dynamic solution next to a hard attachment. Taper
        # output-only adjustments over the next contact radius, measured
        # along sewn edges so a nearby free fold is unaffected.
        radius = max(.02, 4 * sim.body_thickness)
        self.support = np.flatnonzero(limits < 2 * radius)
        self.support_weight = np.clip(2. - limits[self.support] / radius, 0., 1.)[:, None]
        # Bound residual strain after the finite iteration budget, with extra give
        # in softer and painted patches. Long-range limits act in tension only.
        tolerance = np.clip(1.0 / np.maximum(sim.cloth_k * sim.stiff_scale, 1.0), .005, .15)
        self.limit = limits * (1.0 + tolerance)
        a, b = sim.edges.T
        self.tolerance = .5 * (tolerance[a] + tolerance[b])
        self.tolerance[sim.pin_mask[a] & sim.pin_mask[b]] = np.inf
        inv = (~sim.pin_mask) / sim.mass
        self.share = inv[a] / np.maximum(inv[a] + inv[b], 1e-10)
        self.spans = tension_spans(sim.rest_pos, sim.edges, sim.rest_lens, self.tolerance, inv)
        self.local = a, b, sim.rest_lens * (1. + self.tolerance), self.share
        self.chords, self.minimum = _fold_limits(sim.rest_pos, sim.edges)
        i, j = self.chords.T
        self.chord_share = inv[i] / np.maximum(inv[i] + inv[j], 1.e-10)
        self.minimum[sim.pin_mask[i] & sim.pin_mask[j]] = 0.
        self.sides = {}
        self.clearance = {}
        self.smoothing = np.zeros(len(sim.pos))
        self.boundary = {}
        self.hems = []
        for obj, i, j, t, u in slices:
            self.clearance[i] = garment_solidify_inward_m(obj)
            if obj is not None and sim.preserve_rest_shape and sim.pin_mask[i:j].any():
                from .cloth_fabric_settings import motion_hem
                length, support = motion_hem(obj, preset)
                panel = slice(i, j)
                edges = sim.edges[(a >= i) & (a < j) & (b >= i) & (b < j)] - i
                hem = build_hem(obj, sim.rest_pos[panel], sim.tris[t:u] - i, edges, sim.pin_mask[panel],
                                limits[panel], sim.mass[panel], length, support,
                                bend_map[panel] if bend_map is not None else None)
                if hem is not None:
                    self.hems.append((panel, hem))
            if any(m.type == "SUBSURF" and m.show_viewport and m.levels > 0
                   and m.subdivision_type == "CATMULL_CLARK" for m in getattr(obj, "modifiers", ())):
                self.smoothing[i:j] = 2. / 3.
                self.boundary[i] = _boundary_stencils(sim.tris[t:u] - i)
        self.smoothing /= np.maximum(1, np.bincount(sim.edges.ravel(), minlength=len(sim.pos)))

    def set_collider_mesh(self, verts, tris):
        compatible = self.current is not None and self.current.shape == verts.shape and np.array_equal(self.faces, tris)
        self.previous = self.current if compatible else None
        self.current, self.faces = verts, tris
        if self.previous is None and len(self.layers) > 1 and self.sim.self_collision:
            # Bake targets may arrive in any order. Determine nesting at rest only.
            with NativeBvh(verts, tris) as body:
                self.layers.sort(key=lambda item: np.median(body.query(self.sim.pos[item[0]])[2]))
            self.sides.clear()

    def _limit_strain(self, pos, iterations):
        a, b = self.sim.edges.T
        spread_tension(pos, self.spans)
        u, v = self.chords.T
        for _ in range(iterations):
            d = pos - pos[self.anchors]
            dist = _length(d)
            taut = dist > self.limit
            pos[taut] -= d[taut] * (1. - self.limit[taut] / dist[taut])[:, None]
            d = np.take(pos, b, axis=0) - np.take(pos, a, axis=0)
            dist = _length(d)
            error = (dist - self.sim.rest_lens) / np.maximum(dist, 1e-9)
            active = np.abs(error) > self.tolerance
            spans = np.take(pos, v, axis=0) - np.take(pos, u, axis=0)
            length = _length(spans)
            folded = length < self.minimum
            if not np.any(active) and not np.any(folded):
                break
            i, j = a[active], b[active]
            correction = d[active] * error[active, None]
            share = self.share[active]
            if np.any(folded):
                i, j = np.r_[i, u[folded]], np.r_[j, v[folded]]
                delta = 1. - self.minimum[folded] / np.maximum(length[folded], 1.e-9)
                correction = np.vstack((correction, spans[folded] * delta[:, None]))
                share = np.r_[share, self.chord_share[folded]]
            degree = np.bincount(i, minlength=len(pos)) + np.bincount(j, minlength=len(pos))
            # Over-relaxed Jacobi iteration. Divide by active degree to avoid impulse spikes.
            scale = 1.3 / np.maximum(1, degree)
            for axis in range(3):
                delta = correction[:, axis]
                pos[:, axis] += scale * (
                    np.bincount(i, weights=delta * share, minlength=len(pos))
                    - np.bincount(j, weights=delta * (1 - share), minlength=len(pos))
                )

    def _contact(self, pos, body, iterations, *, record_side=True):
        gap = self.sim.body_thickness
        radius = max(.02, 4 * gap)
        free = ~self.sim.pin_mask
        for panel, hem in self.hems:
            hem.resolve_contact(pos[panel], body, gap + self.clearance[panel.start], radius)
        relax_contact(pos, self.local, free, body, gap, radius, min(12, 2 * iterations))
        # On a regular quad grid the Catmull-Clark limit moves a curved patch
        # about two thirds of the way towards its one-ring mean.
        smoothing = np.zeros_like(pos)
        if np.any(self.smoothing):
            i, j = self.sim.edges.T
            for axis in range(3):
                d = pos[j, axis] - pos[i, axis]
                smoothing[:, axis] = self.smoothing * (
                    np.bincount(i, weights=d, minlength=len(pos)) - np.bincount(j, weights=d, minlength=len(pos))
                )
        for panel, triangles in self.layers:
            spacing = gap + self.clearance[panel.start]
            _surface_clearance(pos[panel], triangles, free[panel], body, spacing, radius, smoothing[panel])
            if panel.start in self.boundary:
                _project_boundary(pos[panel], self.boundary[panel.start], free[panel], body, spacing, radius)
        if not self.sim.self_collision:
            return
        # Native self-contact is unsigned. Preserve the side at first contact when
        # a fast collider pushes an inner sheet through the predicted outer sheet.
        for idx, (inner, tris) in enumerate(self.layers[:-1]):
            if not len(tris):
                continue
            with NativeBvh(pos[inner], tris) as sheet:
                for outer, outer_tris in self.layers[idx + 1:]:
                    key = inner.start, outer.start
                    if record_side and key not in self.sides:
                        _, _, sd = sheet.query(pos[outer], max_radius=radius)
                        near = np.abs(sd) < radius
                        if np.any(near):
                            self.sides[key] = np.sign(np.median(sd[near]))
                    side = self.sides.get(key, 0.)
                    if side:
                        spacing = gap * 1.35 + self.clearance[outer.start]
                        _surface_clearance(pos[outer], outer_tris, free[outer], sheet, spacing, radius,
                                           smoothing[outer], side)

    def _finish_surface(self, pos, body, iterations):
        """Resolve residual strain for output without feeding corrections back as impulses."""
        a, b = self.sim.edges.T
        u, v = self.chords.T
        # The additional solve is reserved for strain well above the
        # material allowance or a fold that collapsed past its lower bound.
        limit = self.sim.rest_lens * (1. + np.maximum(.05, 4. * self.tolerance))
        block = min(12, 2 * iterations)
        previous_excess = None
        for step in range(3 * block):
            spans = np.take(pos, v, axis=0) - np.take(pos, u, axis=0)
            collapsed = _length(spans) < .9 * self.minimum
            edges = np.take(pos, b, axis=0) - np.take(pos, a, axis=0)
            lengths = _length(edges)
            if not np.any(collapsed) and not np.any(lengths > limit):
                break
            if step % block == 0:
                # Slow propagation around a curved contact can leave just a
                # few highly loaded edges. Allow up to two extra blocks only
                # while the peak excess drops by at least 5% per block.
                excess = (lengths / np.maximum(limit, 1e-9)).max(initial=1.) - 1.
                if previous_excess is not None and (excess <= 0. or excess >= .95 * previous_excess):
                    break
                previous_excess = excess
            if np.any(collapsed):
                # An inverted corner can satisfy all four side lengths. Move
                # just its free ends towards their one-ring centroid, then
                # restore length, hem support and surface clearance together.
                vertices = np.unique(np.r_[u[collapsed], v[collapsed]])
                free = vertices[~self.sim.pin_mask[vertices]]
                degree = np.bincount(self.sim.edges.ravel())
                for axis, d in enumerate(edges.T):
                    delta = np.bincount(a, weights=d, minlength=len(pos)) - np.bincount(b, weights=d, minlength=len(pos))
                    pos[free, axis] += .5 * delta[free] / degree[free]
            self._limit_strain(pos, iterations)
            self._contact(pos, body, iterations, record_side=False)
        if len(self.support):
            ids = self.support
            pos[ids] += self.support_weight * (self.sim.pos[ids] - pos[ids])
        return pos

    def current_surface_positions(self):
        return self.output if self.output is not None else self.sim.current_surface_positions()

    def step_frame(self, *, dt, substeps, iterations, **kwargs):
        sim = self.sim
        moving = self.previous is not None and not np.array_equal(self.previous, self.current)
        if self.current is None:
            stats = sim.step_frame(dt=dt, substeps=substeps, iterations=iterations, **kwargs)
            self.output = sim.current_surface_positions()
            return stats
        count = max(1, int(substeps))
        if moving:
            count = _contact_steps(self.previous, self.current, self.faces, sim.pos, sim.body_thickness, count)
        else:
            # Clear the native previous-to-current velocity on the first held frame.
            sim.set_collider_mesh(self.current, self.faces)
        total, started = 0, perf_counter()
        for step in range(1, count + 1):
            collider = self.current
            if moving:
                if step < count:
                    collider = self.previous + (self.current - self.previous) * (step / count)
                sim.set_collider_mesh(collider, self.faces)
            old = sim.pos.copy()
            stats = sim.step_frame(dt=dt / count, substeps=1, iterations=iterations, **kwargs)
            for panel, hem in self.hems:
                hem.project(sim.pos[panel], dt / count)
            self._limit_strain(sim.pos, max(1, int(iterations)))
            with NativeBvh(collider, self.faces) as body:
                self._contact(sim.pos, body, iterations)
                if step == count:
                    self.output = self._finish_surface(sim.current_surface_positions(), body, iterations)
            sim.vel[:] = (sim.pos - old) * (count / dt)
            total += stats["dat_truncations"]
        a, b = sim.edges.T
        stretch = _length(self.output[b] - self.output[a]) / np.maximum(1e-6, sim.rest_lens)
        p95 = float(np.percentile(stretch, 95)) if len(stretch) else 1.0
        crossings = int(stats.get("crossing_edges", -1))
        if sim.native is not None and sim.report_crossings:
            sim.native.set_positions(self.output, sim.vel)
            crossings = sim.native.count_crossings()
            sim.native.set_positions(sim.pos, sim.vel)
        stats.update(dat_truncations=total, contact_steps=count, step_ms=round(1000 * (perf_counter() - started), 3),
                     max_stretch_ratio=round(float(stretch.max(initial=1)), 4),
                     p95_stretch_ratio=round(p95, 4), crossing_edges=crossings)
        return stats


def moving_cloth_solver(sim, slices, colliders, frames, custom_weights, preset=None, bend_map=None):
    """Keep solver choices for soft attachments, tearing, plasticity, Chebyshev/strain GPU modes."""
    if (sim.native is None or sim.role != "CLOTH" or not sim.enable_dat or not sim.joint_body_dat
            or not colliders or frames < 2 or not len(sim.edges) or sim.soft_attach
            or sim.chebyshev_rho > 0.0 or sim.strain_limit > 1.0 or sim.enable_crossing_repair
            or sim.enable_tearing or sim.enable_plasticity or len(sim.stitches) > 0
            or getattr(sim, "_sew_ramp_active", False) or not bvh_native_available()):
        return sim
    # With a fixed support the learned optimizer can stretch the moving
    # sheet at contact, even when the cloth has just one layer.
    # Honor explicit optimizer choices and all user-supplied weights.
    if sim.pin_mask.any() and sim.optimizer_mode == "AUTO" and not custom_weights:
        sim.optimizer_mode = "ANALYTICAL"
    return MovingCloth(sim, slices, preset, bend_map)
