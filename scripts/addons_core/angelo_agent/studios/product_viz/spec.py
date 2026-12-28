# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Packaging Dieline-to-3D Folding & ProductViz Exploded Views (NO_NUMPY_OK)."""

from ...action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

PRODUCT_VIZ_OPS = (
    "LIST_TEMPLATES",
    "INSPECT",
    "CREATE_DIELINE",
    "SET_FOLD",
    "APPLY_ARTWORK",
    "EXPLODE",
    "RESET",
)

PACKAGING_TEMPLATES = (
    "FEFCO_0201_RSC",
    "FEFCO_0427_MAILER",
    "TUCK_END_CARTON",
    "STANDUP_POUCH",
    "BOTTLE_LATHE",
)

EXPLODE_MODES = ("RADIAL", "AXIS_Z", "AXIS_X", "AXIS_Y", "HIERARCHICAL")

PRODUCT_VIZ_SCHEMA = obj({
    "operation": enum(PRODUCT_VIZ_OPS, "LIST_TEMPLATES"),
    "template": enum(PACKAGING_TEMPLATES, "FEFCO_0201_RSC"),
    "name": text(64, "Angelo_Packaging"),
    "target_object": nullable(text(64)),
    "target_objects": array(text(64), 0, 64, []),
    "inner_mm": array(number(10.0, 2000.0), 3, 3, [180.0, 120.0, 100.0]),  # [L, W, D/H]
    "board_mm": number(0.2, 12.0, 1.5),
    "fold": number(0.0, 1.0, 0.0),
    "animate_fold": boolean(False),
    "frame_start": integer(-10000, 100000, 1),
    "frame_end": integer(-10000, 100000, 48),
    "artwork_path": nullable(text(512)),
    "foil_metallic": number(0.0, 1.0, 0.0),
    "spot_uv_roughness": number(0.02, 0.95, 0.12),
    "base_color": array(number(0.0, 1.0), 3, 3, [0.86, 0.78, 0.66]),
    # Exploded assembly view
    "explode": number(0.0, 5.0, 1.0),
    "explode_mode": enum(EXPLODE_MODES, "RADIAL"),
    "explode_distance_m": number(0.02, 10.0, 0.35),
    "animate_explode": boolean(True),
}, required=("operation",))

PRODUCT_VIZ_SCHEMAS = {"product_viz_ops": PRODUCT_VIZ_SCHEMA}
PRODUCT_VIZ_SCENE_KINDS = {"product_viz_ops"}
PRODUCT_VIZ_MUTATIONS = {"product_viz_ops": ("scene", "object", "mesh", "armature", "materials", "modifiers", "animation")}
PRODUCT_VIZ_READ_ONLY_OPS = frozenset({"LIST_TEMPLATES", "INSPECT"})
PRODUCT_VIZ_GEOMETRY_KEEPS = set()
PRODUCT_VIZ_NOTES = {
    "product_viz_ops": (
        "product_viz_ops: Parametric Packaging Dieline-to-3D Folding (FEFCO 0201 RSC, FEFCO 0427 Mailer, "
        "Tuck-End Carton with rigid crease-bone fold rig, staggered non-colliding flap fold order & inward Solidify "
        "paperboard thickness, Stand-Up Pouch inflate, Lathe Bottle + label UV wrap, Foil/Spot-UV finish) and "
        "1-click animated ProductViz Exploded Assembly Views via parent-space delta_location."
    ),
}
