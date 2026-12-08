# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's foliage paint brush (doc/angelo/scatter.rst, "Paint"): instances placed, erased and thinned by hand on a
scatter system, beside its procedural layers.

A system's painted instances are its own mesh's points (``scatter_nodes.PAINTED_INPUT``, ``PAINT_ATTRIBUTES``), in
the system's own space, so they are saved, undone and rebuilt with it; the group instances them with the procedural
layers, which keep clear of them. A ``Stroke`` is one press of the brush: it reads the system's layers and radii once,
and each dab hands the stroke core (``_bpy._angelo_scatter_paint``, C++: a spacing grid of the points, so a sample's
spacing test reads at most 27 cells while a dab that adds or removes points still resizes the mesh's point attributes
once) the surface samples under the brush:

* **Paint** casts rays through the brush (from the view, or along a direction for a program), keeps the hits on any
  visible geometry in the scene but scatter systems' and winds' instances, within the brush's slope and height
  limits, and places those the layer's spacing allows, with ``strength`` times the falloff as each one's chance. A
  stroke offers as many samples as the layer's density puts on the area it covers (the first dab—and a fresh landing
  after leaving the view—its whole disc, each continuing one the strip it adds: twice the radius by the dab spacing),
  so strength 1 paints about the layer's own density.
* **Erase** removes the points within the brush (the layer's, or every layer's), each with ``strength`` times the
  falloff as its chance.
* **Smooth** thins clumps: of the points closer than ``relax`` times their layer's spacing, it removes one of each
  pair, with the same chance.

The hand tool (``scatter_paint_ui``) and programs (``stroke``, reached by scripts and the agent's reviewed script
route; ``scatter_ops.PAINT_PARAMETERS`` declares the typed ``scatter_paint`` kind, not yet in ``AGENT_KINDS``) share
it.
"""

import math

import numpy as np

import bpy

from . import scatter_nodes, scatter_spec, scatter_system
from .ui_text import n_

MODES = ("PAINT", "ERASE", "SMOOTH")
MAX_SAMPLES = 4000          # Per dab: a large brush on a dense layer is capped (each sample is one ray).
DAB_SPACING = 0.3           # Dabs along a stroke, in brush radii.
SEED_STEP = 1000003

NOT_PAINTABLE = n_("{system} was made by an earlier Angelo: Rebuild Scatter first, then paint it")
UNKNOWN = n_("{system}'s node group was not built by this Angelo's Scatter; scatter again to paint it")
EDITABLE = n_("{system}'s instances were made editable: Bring Back Scatter first, then paint it")
EDIT_MODE = n_("{system}'s mesh is in Edit Mode: go back to Object Mode to paint it")
NOT_POINTS = n_("{system}'s own mesh has edges or faces, so it no longer holds only painted instances: delete them "
                "in Edit Mode to paint it")
LINKED = n_("{system} is linked from another file: paint it in that file")
NO_LAYER = n_("{system} has no layer named {layer}")
ATTRIBUTE = n_("{system}'s mesh has an attribute named {name} of another kind than painting writes: rename or "
               "remove it to paint")
SHARED = n_("{system}'s mesh is shared with {count} other objects: make it single-user to paint it")
BAD_PATH = n_("A stroke's path is a list of [x, y, z] points in the scene")
BAD_DIRECTION = n_("A stroke's direction is a vector [x, y, z] that is not zero")


def _core():
    import _bpy
    return _bpy._angelo_scatter_paint


def check(system):
    """Refuses, saying the fix, a system the brush cannot paint now."""
    if system.library is not None or system.data.library is not None or system.override_library is not None:
        raise scatter_spec.refusal(LINKED, code="UNSUPPORTED", system=system.name)
    from . import scatter_realize
    if scatter_realize.record(system) is not None:
        raise scatter_spec.refusal(EDITABLE, code="UNSUPPORTED", system=system.name)
    if scatter_system.outdated(system):
        raise scatter_spec.refusal(NOT_PAINTABLE, code="UNSUPPORTED", system=system.name)
    mod = scatter_system.modifier(system)
    group = mod.node_group if mod is not None else None
    items = [item for item in group.interface.items_tree if item.item_type == "SOCKET" and item.in_out == "INPUT"] \
        if group is not None else []
    if not scatter_system.current(system) or scatter_nodes.RADII_PROPERTY not in group or not items or \
            (items[0].name, items[0].socket_type) != (scatter_nodes.PAINTED_INPUT, "NodeSocketGeometry"):
        raise scatter_spec.refusal(UNKNOWN, code="UNSUPPORTED", system=system.name)
    mesh = system.data
    if system.mode == "EDIT" or mesh.is_editmode:
        raise scatter_spec.refusal(EDIT_MODE, code="STALE_CONTEXT", system=system.name)
    if len(mesh.edges) or len(mesh.polygons):
        raise scatter_spec.refusal(NOT_POINTS, code="UNSUPPORTED", system=system.name)
    if mesh.users > 1:
        raise scatter_spec.refusal(SHARED, code="UNSUPPORTED", system=system.name, count=mesh.users - 1)
    # Review r2 SHOULD 5 & r3 SHOULD 7: every attribute a stroke writes, where it exists, of the kind it writes,
    # before any change, including vertex groups (the native accessor exposes them as point floats, colliding with
    # int/quaternion attributes like ``id`` and clamping ``angelo_scale``; the native writer refuses too).
    groups = getattr(system, "vertex_groups", None)
    for name, kind in scatter_nodes.PAINT_ATTRIBUTES + (("id", "INT"),):
        attribute = mesh.attributes.get(name)
        if (groups is not None and groups.get(name) is not None) or (
                attribute is not None and (attribute.domain != "POINT" or attribute.data_type != kind)):
            raise scatter_spec.refusal(ATTRIBUTE, code="UNSUPPORTED", system=system.name, name=name)


def layer_index(system, name):
    """The index of ``system``'s layer ``name`` (the first layer when empty)."""
    layers = scatter_system._layers(system)
    if not name and layers:
        return 0
    for index, layer in enumerate(layers):
        if layer["name"] == name:
            return index
    raise scatter_spec.refusal(NO_LAYER, system=system.name, layer=name)


def falloff(distance, hardness):
    """The brush's falloff at ``distance`` (in radii), as the stroke core's ``falloff``: 1 inside the hard core,
    easing smoothly to 0 at the rim."""
    distance = np.asarray(distance, dtype=np.float64)
    hard = min(max(float(hardness), 0.0), 1.0)
    if hard >= 1.0:
        return (distance < 1.0).astype(np.float64)
    t = np.clip(1.0 - (distance - hard) / (1.0 - hard), 0.0, 1.0)
    return np.where(distance >= 1.0, 0.0, np.where(distance <= hard, 1.0, t * t * (3.0 - 2.0 * t)))


def disc(count, rng):
    """``count`` points spread evenly over the unit disc, with their distance from its centre."""
    radius = np.sqrt(rng.random(count))
    angle = rng.random(count) * 2.0 * math.pi
    return np.stack([radius * np.cos(angle), radius * np.sin(angle)], axis=1), radius


def sample_count(density, area, strength_draw):
    """Samples a dab offers: the layer's density over the brush's area, rounded at random so small brushes still
    paint, at most ``MAX_SAMPLES``."""
    expected = max(float(density), 0.0) * max(float(area), 0.0)
    count = int(expected) + (1 if strength_draw < expected - int(expected) else 0)
    return min(count, MAX_SAMPLES)


class Brush:
    """What a dab does: its mode, falloff ``hardness`` (0 to 1), ``strength`` (0 to 1), Smooth's ``relax`` (in the
    layer's spacing), whether Erase and Smooth reach ``every_layer``, and Paint's limits: the surface's slope in
    degrees from horizontal (``slope``: min, max) and its height in the system's space (``height``: min, max, or
    None)."""

    def __init__(self, mode="PAINT", strength=0.5, hardness=0.5, relax=1.5, every_layer=False, slope=(0.0, 180.0),
                 height=None):
        if mode not in MODES:
            raise scatter_spec.refusal(n_("A brush's mode is one of {modes}"), modes=", ".join(MODES))
        self.mode, self.strength, self.hardness = mode, float(strength), float(hardness)
        self.relax, self.every_layer = float(relax), bool(every_layer)
        self.slope = (float(slope[0]), float(slope[1]))
        self.height = None if height is None else (float(height[0]), float(height[1]))


def normalized_weights(assets):
    """Asset weights scaled to sum to 1 in float64 before narrowing to float32, matching ``scatter_nodes._pick``
    so extreme equal scales like ``1e-50`` or ``1e300`` never underflow or overflow (review r3 SHOULD 8)."""
    raw = [max(float(asset.get("weight", 1.0)), 0.0) for asset in assets]
    peak = max(raw, default=0.0)
    if peak <= 0.0 or not math.isfinite(peak):
        return [1.0] * len(raw)
    scaled = [value / peak for value in raw]
    total = math.fsum(scaled)
    return [value / total for value in scaled]


class Stroke:
    """One press of the brush on ``system``'s layer ``layer`` (an index), its spacing grid held by the stroke core
    until ``end`` (always called: ``with Stroke(...) as stroke``)."""

    def __init__(self, system, layer, seed=0):
        check(system)
        group = scatter_system.modifier(system).node_group
        self.system, self.mesh = system, system.data
        self.radii = [float(radius) for radius in group[scatter_nodes.RADII_PROPERTY]]
        self.layers = scatter_system._layers(system)
        self.layer = layer
        spec = self.layers[layer]
        transform = dict(scatter_spec.DEFAULT_TRANSFORM, **spec.get("transform", {}))
        self.density = float(spec["density"])
        self.weights = normalized_weights(spec["assets"])
        self.settings = {"scale_min": float(transform["scale"][0]), "scale_max": float(transform["scale"][1]),
                         "align": float(transform["align"]), "yaw": 2.0 * math.pi if transform["yaw"] else 0.0,
                         "tilt": math.radians(float(transform["tilt"]))}
        self.world = np.array(system.matrix_world, dtype=np.float64)
        self.to_local = np.linalg.inv(self.world) if abs(np.linalg.det(self.world[:3, :3])) > 1e-30 else np.eye(4)
        self.normal_to_local = self.world[:3, :3].T   # A point goes by the inverse; a normal by the transpose.
        self.unit = abs(np.linalg.det(self.world[:3, :3])) ** (1.0 / 3.0) or 1.0   # Scene units per system unit.
        self.excluded = None   # The scatter systems and winds rays pass over, read at the first cast.
        self.view = None   # A hand stroke's 3D View (``cast``); None: the whole scene.
        self.seed, self.dabs, self.placed, self.removed, self.offered = int(seed), 0, 0, 0, 0
        _core().begin(self.mesh, self.radii)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.end()
        return False

    def end(self):
        if self.mesh is not None:
            _core().end(self.mesh)
            self.mesh = None

    def _dab_seed(self):
        self.dabs += 1
        return (self.seed * SEED_STEP + self.dabs) & 0xFFFFFFFF

    def local_radius(self, radius):
        return float(radius) / self.unit

    def local_point(self, point):
        return tuple(float(v) for v in (self.to_local @ np.append(np.asarray(point, dtype=np.float64), 1.0))[:3])

    def cast(self, scene, depsgraph, origins, directions, depths=None):
        """The first surface each ray meets, as world ``(positions, normals, found)``; normals face the ray. Every
        scatter system and wind in the view layer is passed over with its instances (they are what is painted, not
        where; testing them would cost each ray their count), natively in one batch (``_angelo_scatter_paint.cast``).
        A hand stroke sets ``view`` (its 3D View: only what it shows is hit, Local View included) and passes each ray's
        length to the far clip plane as ``depths``; a program stroke reaches the whole scene."""
        if self.excluded is None:
            from . import scatter_wind
            self.excluded = [obj for obj in depsgraph.view_layer.objects
                             if scatter_system.modifier(obj) is not None or scatter_wind.modifier(obj) is not None]
        origins = np.asarray(origins, dtype=np.float64)
        directions = np.asarray(directions, dtype=np.float64)
        positions, normals, found = _core().cast(
            depsgraph, origins.ravel().tolist(), directions.ravel().tolist(), self.excluded, self.view,
            None if depths is None else np.asarray(depths, dtype=np.float64).ravel().tolist())
        positions = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
        normals = np.asarray(normals, dtype=np.float64).reshape(-1, 3)
        facing = np.einsum("ij,ij->i", normals, directions) > 0.0
        normals[facing] *= -1.0
        return positions, normals, np.asarray(found, dtype=bool)

    def paint(self, scene, depsgraph, origins, directions, weights, brush, depths=None):
        """One Paint dab from rays through the brush (world space) with their falloff ``weights``; returns how many
        points it placed."""
        positions, normals, found = self.cast(scene, depsgraph, np.asarray(origins, dtype=np.float64),
                                              np.asarray(directions, dtype=np.float64), depths)
        if not found.any():
            return 0
        local = (np.c_[positions[found], np.ones(found.sum())] @ self.to_local.T)[:, :3]
        turned = normals[found] @ self.normal_to_local.T
        turned /= np.maximum(np.linalg.norm(turned, axis=1), 1e-12)[:, None]
        keep = self.limits(local, turned, brush)
        samples = np.c_[local, turned, np.asarray(weights, dtype=np.float64)[found]][keep]
        if not len(samples):
            return 0
        placed = _core().paint(self.mesh, samples.astype(np.float32).ravel().tolist(), self.layer, brush.strength,
                               self.weights, seed=self._dab_seed(), **self.settings)
        self.placed += placed
        return placed

    @staticmethod
    def limits(local, normals, brush):
        """Which samples the brush's slope and height limits keep (slope from the system's up axis, as the slope
        rule reads it)."""
        slope = np.degrees(np.arccos(np.clip(normals[:, 2], -1.0, 1.0)))
        keep = (slope >= brush.slope[0]) & (slope <= brush.slope[1])
        if brush.height is not None:
            keep &= (local[:, 2] >= brush.height[0]) & (local[:, 2] <= brush.height[1])
        return keep

    def remove(self, center, radius, brush, clip_planes=None, screen_circle=None):
        """One Erase or Smooth dab about ``center`` (world) of ``radius`` (scene units); optional world-space
        ``clip_planes`` (N x 4) and ``screen_circle`` ``(pmat, w, h, cx, cy, r_px)`` filter hand-brush candidates
        before selection (transformed into the system's space). Returns how many went."""
        layer = -1 if brush.every_layer else self.layer
        args = (self.mesh, self.local_point(center), self.local_radius(radius), brush.hardness, brush.strength)
        kw = {}
        if clip_planes is not None:
            kw["clip_planes"] = (np.asarray(clip_planes, dtype=np.float64) @ self.world).ravel().tolist()
        if screen_circle is not None:
            pmat, w, h, cx, cy, r_px = screen_circle
            q = np.asarray(pmat, dtype=np.float64) @ self.world
            kw["screen_circle"] = q.ravel().tolist() + [float(w), float(h), float(cx), float(cy), float(r_px)]
        if brush.mode == "ERASE":
            removed = _core().erase(*args, layer, self._dab_seed(), **kw)
        else:
            removed = _core().smooth(*args, brush.relax, layer, self._dab_seed(), **kw)
        self.removed += removed
        return removed

    def samples(self, radius, rng, fresh=False):
        """How many samples the next Paint dab of ``radius`` (scene units) offers (``sample_count``): the layer's
        density over its whole disc for a stroke's first dab or a fresh landing after leaving the view, over the strip
        it adds for every continuing one."""
        local = self.local_radius(radius)
        area = math.pi * local * local if (fresh or not self.offered) else 2.0 * DAB_SPACING * local * local
        self.offered += 1
        return sample_count(self.density, area, rng.random())


def _frame(direction):
    """Two unit axes square to ``direction`` and to each other."""
    direction = direction / np.linalg.norm(direction)
    helper = np.array((1.0, 0.0, 0.0)) if abs(direction[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
    u = np.cross(direction, helper)
    u /= np.linalg.norm(u)
    return u, np.cross(direction, u)


def _path(points):
    try:
        path = np.asarray(points, dtype=np.float64)
    except (TypeError, ValueError):
        raise scatter_spec.refusal(BAD_PATH) from None
    if path.ndim != 2 or path.shape[1] != 3 or not len(path) or not np.isfinite(path).all():
        raise scatter_spec.refusal(BAD_PATH)
    return path


def dab_centres(path, radius):
    """Dab centres along a polyline, ``DAB_SPACING`` radii apart, its first and last points included, yielded one
    at a time (review r1 SHOULD 12: a long path at a small radius is millions of dabs, never held at once)."""
    yield path[0]
    last = path[0]
    step = max(float(radius) * DAB_SPACING, 1e-9)
    carried = 0.0
    for a, b in zip(path[:-1], path[1:]):
        length = float(np.linalg.norm(b - a))
        at = step - carried
        while at <= length:
            last = a + (b - a) * (at / length)
            yield last
            at += step
        carried = (carried + length) % step
    if len(path) > 1 and np.linalg.norm(last - path[-1]) > 1e-9:
        yield path[-1]


def stroke(context, system, layer, path, radius, brush, direction=(0.0, 0.0, -1.0), seed=0):
    """A program's stroke on ``system`` (scripts and the agent's reviewed script route): dabs of ``radius`` (scene
    units) along ``path`` (world points), rays cast along ``direction`` from two radii behind each point (so a dab
    on a point of the surface finds it): Paint's through the brush, Erase's and Smooth's at its centre, whose hit is
    the brush's centre on the surface. In ``context``'s scene. Returns its receipt."""
    path = _path(path)
    direction = np.asarray(direction, dtype=np.float64)
    if direction.shape != (3,) or not np.isfinite(direction).all() or np.linalg.norm(direction) < 1e-12:
        raise scatter_spec.refusal(BAD_DIRECTION)
    direction = direction / np.linalg.norm(direction)
    radius = float(radius)
    u, v = _frame(direction)
    rng = np.random.default_rng(seed)
    depsgraph = context.evaluated_depsgraph_get()
    with Stroke(system, layer, seed) as active:
        for centre in dab_centres(path, radius):
            if brush.mode != "PAINT":   # About the surface under the dab, found as Paint finds it.
                hit, _normal, found = active.cast(context.scene, depsgraph, [centre - direction * radius * 2.0],
                                                  [direction])
                if found[0]:
                    active.remove(hit[0], radius, brush)
                continue
            count = active.samples(radius, rng)
            if not count:
                continue
            offsets, distance = disc(count, rng)
            origins = centre + (offsets[:, :1] * u + offsets[:, 1:] * v) * radius - direction * radius * 2.0
            active.paint(context.scene, depsgraph, origins, np.tile(direction, (count, 1)),
                         falloff(distance, brush.hardness), brush)
        receipt = {"system": system.name, "layer": active.layers[layer]["name"], "mode": brush.mode,
                   "dabs": active.dabs, "placed": active.placed, "removed": active.removed}
    system.update_tag()
    receipt["painted"] = painted_counts(system)
    return receipt


def painted_counts(system):
    """How many painted points each layer holds now, by layer name."""
    layers = scatter_system._layers(system)
    mesh = system.data
    count = len(mesh.vertices)
    values = np.zeros(count, dtype=np.int32)
    attribute = mesh.attributes.get(scatter_nodes.LAYER_ATTRIBUTE)
    if count and attribute is not None and attribute.domain == "POINT" and attribute.data_type == "INT":
        attribute.data.foreach_get("value", values)
    return {layer["name"]: int((values == index).sum()) for index, layer in enumerate(layers)}
