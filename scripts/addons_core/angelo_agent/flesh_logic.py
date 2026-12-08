# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh: the names, defaults and choices, without Blender (doc/angelo/flesh.rst).

``flesh_body`` measures a body and keeps its modifier and colliders; ``flesh`` is the one click and the operators;
``flesh_card`` draws a ``Snapshot``. The native modifier measures every distance in multiples of the body's own
thickness at a point, so no default here depends on a character's size, units or style.
"""

from dataclasses import dataclass

from .ui_text import n_

MODIFIER_NAME = "Flesh"               # The native Flesh modifier (type FLESH).
THICKNESS_ATTRIBUTE = "flesh_thickness"   # Each vertex's thickness through the body at rest; the modifier reads it.
PIECE_ATTRIBUTE = "flesh_piece"   # Each vertex's connected piece (clothes, armour): the modifier reads it.
COLLIDERS_SUFFIX = " Colliders"       # The body's collider collection: "<body> Colliders" (not linked to a scene).
OWNER_PROPERTY = "_angelo_flesh_colliders"  # Marks a collider collection Flesh made (hidden: a leading underscore).
MEASURED_PROPERTY = "_angelo_flesh_measured"  # Marks a mesh whose flesh_* attributes Flesh wrote (hidden too).
# Why Flesh refuses to write to a body (flesh_body.check_body; reported by the operators, nothing written).
NOT_EDITABLE = n_("{object} uses data from a library or an override: make it local first")
IN_EDIT_MODE = n_("Leave Edit Mode on {object} first")
IN_OTHER_MODE = n_("Return {object} to Object Mode first")   # Sculpt, Particle Edit, painting...: their own Undo.
FOREIGN_ATTRIBUTE = n_("{object} already has an attribute \"{attribute}\" that Flesh did not make: rename it first")
SURFACE_TYPES = frozenset({'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'})   # What can press into flesh.

# Thickness: measured through the body along the inward normal; a ray that never meets the far side (an open mesh,
# a thin sheet) takes the body's median. Then smoothed, and kept within these multiples of the median.
THICKNESS_MIN_RATIO, THICKNESS_MAX_RATIO = 0.05, 4.0
THICKNESS_SMOOTH_PASSES = 4

# The modifier's strain smoothing: spread over about this fraction of the median thickness, in mesh edges (n
# passes spread about sqrt(n) edges), within these passes (each pass is a whole-mesh gather).
STRAIN_SPREAD = 0.4
SMOOTH_PASSES_MIN, SMOOTH_PASSES_MAX = 1, 6


# The card's choices (value, label): a value set elsewhere (the modifier panel, a script) shows with no segment chosen.
# The step words carry their own context: they agree with their scale's own label in each language ("Strength",
# "How much contacts press in"), where the same English word in another card (Scatter's wind "Strong", Detail's
# "Deep") agrees with a different one; a bare msgid would share one translation between them (iface_(t, LEVELS)).
LEVELS = "Flesh"
STRENGTH_STEPS = ((0.0, n_("Off", "Flesh")), (0.5, n_("Subtle", "Flesh")), (1.0, n_("Natural", "Flesh")),
                  (2.0, n_("Strong", "Flesh")))
# Both scales read one way, more to the right (the 2.2.0 UI/UX audit, FL-2). "Gentle", not "Light": the lamp's word.
INFLUENCE_STEPS = ((0.0, n_("Off", "Flesh")), (0.5, n_("Gentle", "Flesh")), (1.0, n_("Natural", "Flesh")),
                   (2.0, n_("Deep", "Flesh")))


def smooth_passes(median_thickness, median_edge):
    """The modifier's strain smoothing for a body: spread over ``STRAIN_SPREAD`` of its median thickness."""
    if median_edge <= 0.0 or median_thickness <= 0.0:
        return SMOOTH_PASSES_MIN
    edges = STRAIN_SPREAD * median_thickness / median_edge
    return max(SMOOTH_PASSES_MIN, min(SMOOTH_PASSES_MAX, int(round(edges * edges))))


def clamp_thickness(values, fallback_ratio=1.0):
    """Missing (None) rays take the median of the rest; every value kept within the median's ratio bounds."""
    found = sorted(v for v in values if v is not None and v > 0.0)
    if not found:
        return [0.0 for _ in values], 0.0
    median = found[len(found) // 2]
    lo, hi = median * THICKNESS_MIN_RATIO, median * THICKNESS_MAX_RATIO
    return [min(hi, max(lo, v if (v is not None and v > 0.0) else median * fallback_ratio)) for v in values], median


def chosen_step(value, steps):
    """The step ``value`` matches (within float noise), or None (also for no value)."""
    if value is None:
        return None
    return next((step for step, _ in steps if abs(step - value) <= 1e-4 * max(1.0, step)), None)


def body_names(objects):
    """The bodies a click sets up: the active object first, then the other selected local meshes that an armature
    deforms. ``objects``: (key, type, is_local, is_active, has_armature); the key is a name or the object itself (the
    operator keeps objects: a linked and a local object can share a name)."""
    found = [(name, active) for name, kind, local, active, armature in objects if kind == 'MESH' and local and armature]
    ordered = [name for name, active in found if active] + [name for name, active in found if not active]
    return list(dict.fromkeys(ordered))


def collider_names(objects, bodies):
    """The colliders a click adds: selected objects with a surface (meshes, curves with geometry, text...) that are
    not one of the bodies (a body cannot press into itself: Blender would have a dependency cycle).
    ``objects``: (name, type) of the selected objects."""
    taken = set(bodies)
    return list(dict.fromkeys(name for name, kind in objects if kind in SURFACE_TYPES and name not in taken))


# Points Flesh runs on from which its cost is a real share of a frame (the MOD_flesh.cc panel uses the same number):
# measured on the VM at the visible defaults, 7 ms a frame at 50,002 points and 33 ms at 200,002 (14 and 55 with
# contact), against 6 ms on a 12,502-point cage with Subdivision after Flesh (doc/angelo/flesh.rst, Performance).
HEAVY_POINTS = 50_000


def points_at_flesh(vertex_count, levels_above):
    """About how many points Flesh runs on: the mesh's vertices, times four per Subdivision Surface or Multiresolution
    level enabled above it."""
    return vertex_count * 4 ** max(int(levels_above), 0)


@dataclass(frozen=True)
class Snapshot:
    """What the card shows (``flesh.Live.snapshot``)."""

    bodies: tuple = ()        # The bodies set up, in order.
    colliders: tuple = ()     # The first body's colliders, by name.
    strength: float = None    # The first body's Strength, None without a body.
    influence: float = None   # Its Collider Influence.
    shown: bool = True        # Its Flesh modifier shows in the viewport.
    selectable: tuple = ()    # Selected objects that could become colliders now.
    heavy: bool = False       # Flesh runs on HEAVY_POINTS or more points: the card points to the cage layout.
    refused: tuple = ()       # Objects the last Add Selected refused: they read the body back (a cycle).
    editing: str = ""         # An object in Edit Mode (or another mode) that stopped the last change.
    editing_mode: str = ""    # Its mode ('EDIT', 'SCULPT', 'PARTICLE_EDIT'...).
    collider_ids: tuple = ()  # The colliders' identities, in the order of ``colliders`` (a row's x carries one).

    @property
    def ready(self):
        return bool(self.bodies)
