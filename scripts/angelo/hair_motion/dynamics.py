# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reduced angular modes for clumps in a moving head frame. Units are metres and seconds."""

import numpy as np


def length(a):
    return np.linalg.norm(a, axis=-1, keepdims=True)


def rotate(turn, vectors):
    """Rodrigues in rotation-vector form, including its continuous limit at zero."""
    angle = length(turn)
    cross = np.cross(turn, vectors)
    return (vectors + np.sinc(angle / np.pi) * cross
            + 0.5 * np.sinc(angle / (2 * np.pi))**2 * np.cross(turn, cross))


def deform(centers, turns):
    """Integrate rotated rest tangents. Never shorten a curl to make the tip follow a target."""
    steps = rotate(turns, np.diff(centers, axis=1))
    return np.concatenate([centers[:, :1], centers[:, :1] + np.cumsum(steps, axis=1)], axis=1)


class Bundle:
    """One anchored elastic guide per clump, with variable row counts padded at the tip."""

    def __init__(self, guides, options):
        count = max(len(c) for c in guides)
        self.rest = np.array([np.pad(c, ((0, count - len(c)), (0, 0)), mode="edge") for c in guides])
        lengths = length(np.diff(self.rest, axis=1))
        arc = lengths.cumsum(axis=1)
        total = arc[:, -1:]
        if not np.isfinite(self.rest).all() or np.any(total < 1e-5):
            raise ValueError("Degenerate or nonfinite hair guide")

        def column(name):
            return np.array([p[name] for p in options], float)[:, None, None]

        # The base stays rigid. Gradual engagement prevents a hinge at the hairline.
        pin = column("pinned")
        u = np.clip(((arc - lengths * .5) / total - pin) / (1 - pin), 0, 1)
        self.free_arc = u
        self.weight = np.sin(np.minimum(1, u / .72) * np.pi / 2)**1.4
        self.weight *= lengths > 0
        self.omega = 2 * np.pi * column("frequency_hz")
        self.damping = 2 * column("damping_ratio") * self.omega
        self.drag = column("drag_per_m")
        self.limit = np.deg2rad(column("max_bend_deg"))
        # An integrated load on the free portion handles hooks whose last tangent points back up.
        base = self.rest[:, :-1]
        center = .5 * (base + self.rest[:, 1:])
        free = u > 0
        mass = lengths * free
        if np.any(mass.sum(1) < 1e-7):
            raise ValueError("A pinned guide needs at least one free segment")
        self.center = np.sum(center * mass, axis=1, keepdims=True) / mass.sum(1, keepdims=True)
        root = self.rest[np.arange(len(guides)), np.argmax(free[..., 0], axis=1)][:, None]
        arm = self.center - root
        radius_sq = np.maximum(length(arm)**2, (.26 * mass.sum(1, keepdims=True))**2)
        self.arm = arm
        self.lever = arm / radius_sq
        self.bend = np.zeros_like(arm)
        self.velocity = np.zeros_like(arm)

    def turns(self, bend, active=slice(None)):
        """Expand either the original bend or two bounded angular modes per clump."""
        if bend.shape[1] == 1:
            return self.weight[active] * bend
        blend = self.free_arc[active]**2
        return self.weight[active] * (bend[:, :1] + blend * (bend[:, 1:] - bend[:, :1]))

    def protect(self, radii, distances, margin):
        """Bound each clump by the closest rest-pose surface, including ring rotation.

        For a rotation by angle a on a vector of length r, displacement is at most
        |a|r. Sum these bounds down the chain and include the outermost vertex.
        The bound applies to vertices and rigid obstacles. It does not certify the
        interiors of faces, so mesh contact is checked separately during baking.
        """
        step = length(np.diff(self.rest, axis=1)) * self.weight
        travel = step.cumsum(1) + self.weight * radii[:, 1:, None]
        room = np.maximum(0., distances[:, 1:, None] - margin)
        bound = np.full_like(travel, np.inf)
        np.divide(room, travel, out=bound, where=travel > 1e-12)
        self.limit = np.minimum(self.limit, bound.min(axis=1, keepdims=True))

    def step(self, dt, head, previous, earlier, gravity, wind):
        """External load is gravity plus relative air drag minus head-frame acceleration."""
        rotation = head[:3, :3]

        def point(matrix):
            return self.center @ matrix[:3, :3].T + matrix[:3, 3]

        now, last = point(head), point(previous)
        inertia = ((now - last) - (last - point(earlier))) / dt**2
        flow = (wind - (now - last) / dt) @ rotation
        flow -= np.cross(self.velocity, self.arm)
        load = (gravity - inertia) @ rotation + self.drag * length(flow) * flow
        torque = np.cross(self.lever, load)
        # Implicit spring and damper per axis. The cone bound stands in for bundle stiffness at full bend.
        k = self.omega**2
        self.velocity = (self.velocity + dt * (torque - k * self.bend)) / (1 + dt * self.damping + dt * dt * k)
        trial = self.bend + dt * self.velocity
        if not np.isfinite(trial).all():
            raise ValueError("Nonfinite bend, check the source scale, action and wind")
        limited = trial * np.minimum(1., self.limit / np.maximum(length(trial), 1e-10))
        self.velocity = (limited - self.bend) / dt
        self.bend = limited
        return self.bend


def bend_sequence(bundle, heads, fps, wind_keys, gravity, steps, response=None):
    """Yield base bend and optional tip follow-through at the end of each frame."""
    dt = 1. / (fps * steps)
    previous = earlier = heads[0]
    keys = np.asarray(wind_keys, float)
    winds = np.column_stack([np.interp(1 + np.arange(len(heads)) / steps, keys[:, 0], col)
                             for col in keys.T[1:]])
    follow = response and response["tip_follow"]
    if follow:
        tip = bundle.bend.copy()
        speed = np.zeros_like(tip)
        omega = 2 * np.pi * response["tip_frequency_hz"]
        damping = 2 * omega * response["tip_damping_ratio"]
    yield np.concatenate([bundle.bend, tip], axis=1) if follow else bundle.bend
    for i, (head, wind) in enumerate(zip(heads[1:], winds[1:]), 1):
        bend = bundle.step(dt, head, previous, earlier, np.asarray(gravity, float), wind)
        if follow:
            # A second damped mode follows shaft motion. Bound both modes so
            # that every interpolated turn obeys the original surface margin.
            speed = (speed + dt * omega**2 * (bend - tip)) / (1 + dt * damping + (dt * omega)**2)
            trial = tip + speed * dt
            limited = trial * np.minimum(1., bundle.limit / np.maximum(length(trial), 1e-10))
            speed = (limited - tip) / dt
            tip = limited
        if not i % steps:
            yield np.concatenate([bend, bend + follow * (tip - bend)], axis=1) if follow else bend
        earlier, previous = previous, head


def advance(bundle, heads, fps, wind_keys, gravity, steps):
    """Expand the reduced motion into one rotation vector per segment."""
    for bend in bend_sequence(bundle, heads, fps, wind_keys, gravity, steps):
        yield bundle.weight * bend


class Section:
    """Bind vertices to ordered cross sections independently of object and vertex order."""

    def __init__(self, xyz, index):
        if (len(xyz) != len(index) or not np.isfinite(xyz).all()
                or np.asarray(index).dtype.kind not in "iu"):
            raise ValueError("Expected one integer section per finite vertex")
        rows, self.row = np.unique(index, return_inverse=True)
        if not 3 <= len(rows) <= 512 or not np.array_equal(rows, np.arange(len(rows))):
            raise ValueError("Expected 3 to 512 consecutive section numbers starting at zero")
        self.center = np.zeros((len(rows), 3), dtype=float)
        np.add.at(self.center, self.row, xyz)
        self.center /= np.bincount(self.row)[:, None]
        if np.any(length(np.diff(self.center, axis=0)) < 1e-7):
            raise ValueError("Coincident guide rows")
        self.offset = xyz - self.center[self.row]
        self.radius = np.zeros(len(rows))
        np.maximum.at(self.radius, self.row, length(self.offset)[:, 0])

    def positions(self, center, turns):
        # A ring follows the incoming segment. All rows in the frozen portion stay fixed.
        incoming = np.concatenate([np.zeros((1, 3)), turns], axis=0)
        return center[self.row] + rotate(incoming[self.row], self.offset)


def wall_rows(meta, vertex_count):
    """Recover paired surface rows from an Angelo spline wall, including a welded tip."""
    width, height = meta.get("n_u"), meta.get("n_v")
    if (type(width) is not int or width not in (3, 5) or type(height) is not int
            or not 3 <= height <= 512 or meta.get("thickened") is not True or meta.get("cyclic_u")
            or type(meta.get("tip_collapsed", False)) is not bool):
        raise ValueError("Expected a thickened open three- or five-column spline wall")
    tip = int(bool(meta.get("tip_collapsed")))
    rows = np.tile(np.repeat(np.arange(height - tip), width), 2)
    if tip:
        rows = np.append(rows, height - 1)
    if len(rows) != vertex_count:
        raise ValueError("Hair wall topology has changed. Provide explicit row indices")
    return rows
