# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed schema and calibrated physics constants for v4.0.0 Strand Hair Dynamics (NO_NUMPY_OK)."""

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
from ..airflow.spec import AIRFLOW_HAIR_SOLVER_SCHEMA, collect_airflow_references

HAIR_DYNAMICS_PROP = "angelo_hair_dynamics_v1"
HAIR_DYNAMICS_NG_TAG = "angelo_hair_dynamics_v1"
HAIR_DYNAMICS_MOD_NAME = "Angelo_HairDynamics"
HAIR_COLLIDER_MOD_NAME = "Angelo_HairCollider"
HAIR_WIND_MOD_NAME = "Angelo_HairWind"
HAIR_CHILD_PUSHOUT_MOD_NAME = "Angelo_HairChildPushout"
HAIR_ATTACH_UV_NAME = "Angelo_HairAttachUV"
HAIR_CAPTURE_REST_MOD_NAME = "Capture Rest Geometry"
HAIR_EFF_COLLECTION_PREFIX = "Angelo_HairColliders_"

HAIR_DYNAMICS_OPERATIONS = (
    "SETUP",
    "CONFIGURE",
    "ADD_COLLIDER",
    "REMOVE_COLLIDER",
    "INSPECT",
    "REMOVE",
    "BAKE_COSSERAT",
)

HAIR_COSSERAT_FIBRES = (
    "HUMAN_HAIR", "FINE_HAIR", "COARSE_HAIR", "FUR",
    "UNDERFUR", "GUARD_HAIR", "MANE_TAIL", "BRISTLE",
)

HAIR_FEEL_PRESETS = ("SILK", "NATURAL", "COARSE", "STYLED")
HAIR_QUALITY_PRESETS = ("DRAFT", "GOOD", "FINAL")
COLLIDER_ROLES = ("HEAD", "BODY", "HAND", "PROP")
PROXY_MODES = ("AUTO", "PROXY", "DIRECT")

# Empirically calibrated on Blender 5.3.1 XPBD Cosserat-rod Hair Dynamics (18 cm side strands @ 24 fps):
#   SILK:    ~125 mm droop, ~31 frame settle (fluid, airy sway)
#   NATURAL: ~89 mm droop,  ~24 frame settle (everyday wavy/layered hair)
#   COARSE:  ~72 mm droop,  ~18 frame settle (thick locks, higher friction)
#   STYLED:  ~52 mm droop,  ~11 frame settle (hairspray / sculpted hold)
FEEL_PRESET_PARAMS = {
    "SILK": {
        "bendiness": 0.72,
        "root_bendiness": 0.45,
        "stretchiness": 0.0,
        "linear_damping": 2.5,
        "angular_damping": 2.0,
        "mass": 0.006,
        "friction": 0.12,
        "surface_friction": 0.15,
        "target_droop_mm": 125.0,
        "target_settle_frames": 31,
    },
    "NATURAL": {
        "bendiness": 0.45,
        "root_bendiness": 0.22,
        "stretchiness": 0.0,
        "linear_damping": 3.5,
        "angular_damping": 3.0,
        "mass": 0.010,
        "friction": 0.22,
        "surface_friction": 0.25,
        "target_droop_mm": 89.0,
        "target_settle_frames": 24,
    },
    "COARSE": {
        "bendiness": 0.25,
        "root_bendiness": 0.12,
        "stretchiness": 0.0,
        "linear_damping": 4.5,
        "angular_damping": 4.0,
        "mass": 0.014,
        "friction": 0.35,
        "surface_friction": 0.32,
        "target_droop_mm": 72.0,
        "target_settle_frames": 18,
    },
    "STYLED": {
        "bendiness": 0.10,
        "root_bendiness": 0.05,
        "stretchiness": 0.0,
        "linear_damping": 6.0,
        "angular_damping": 5.5,
        "mass": 0.012,
        "friction": 0.25,
        "surface_friction": 0.28,
        "target_droop_mm": 52.0,
        "target_settle_frames": 11,
    },
}

QUALITY_PRESET_PARAMS = {
    "DRAFT": {"substeps": 10, "constraint_steps": 16, "edge_contacts": False},
    "GOOD": {"substeps": 16, "constraint_steps": 30, "edge_contacts": True},
    "FINAL": {"substeps": 22, "constraint_steps": 40, "edge_contacts": True},
}

# Verified modifier input map for scene_catalog_graphs.py (read-only metadata audit).
HAIR_DYNAMICS_TRACKED_SOCKETS = (
    ("mode", "Mode", "menu"),
    ("substeps", "Substeps", "int"),
    ("constraint_steps", "Constraint Steps", "int"),
    ("mass", "Mass", "float"),
    ("friction", "Friction", "float"),
    ("stretchiness", "Stretchiness", "float"),
    ("bendiness", "Bendiness", "float"),
    ("root_bendiness", "Root Bendiness", "float"),
    ("linear_damping", "Linear", "float"),
    ("angular_damping", "Angular", "float"),
    ("surface_collision", "Surface Collision", "bool"),
    ("deforming", "Deforming", "bool"),
    ("edge_contacts", "Edge Contacts", "bool"),
    ("surface_friction", "Surface Friction", "float"),
)

HAIR_DYNAMICS_SIM_SCHEMA = obj({
    "operation": enum(HAIR_DYNAMICS_OPERATIONS, "SETUP"),
    "groom_object": text(64),
    "surface_object": nullable(text(64)),
    "collider_object": nullable(text(64)),
    "collider_objects": array(text(64), 0, 16, []),
    "collider_role": enum(COLLIDER_ROLES, "BODY"),
    "proxy_mode": enum(PROXY_MODES, "AUTO"),
    "preset": enum(HAIR_FEEL_PRESETS, "NATURAL"),
    "quality": enum(HAIR_QUALITY_PRESETS, "GOOD"),
    "bendiness": nullable(number(0.0, 1.0)),
    "root_bendiness": nullable(number(0.0, 1.0)),
    "stretchiness": nullable(number(0.0, 1.0)),
    "linear_damping": nullable(number(0.0, 20.0)),
    "angular_damping": nullable(number(0.0, 20.0)),
    "mass": nullable(number(0.0005, 0.2)),
    "friction": nullable(number(0.0, 1.0)),
    "surface_collision": nullable(boolean(True)),
    "edge_contacts": nullable(boolean(True)),
    "margin_mm": nullable(number(0.5, 25.0)),
    "wind": nullable(array(number(-25.0, 25.0), 3, 3)),
    "substeps": nullable(integer(1, 64)),
    "constraint_steps": nullable(integer(4, 64)),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "child_pushout": boolean(True),
    "convert_input": boolean(True),
    "resample_for_fingers": boolean(False),
    "fibre_preset": enum(HAIR_COSSERAT_FIBRES, "HUMAN_HAIR"),
    "hold_groom": number(0.0, 1.0, 0.65),
    "frames": integer(1, 240, 24),
    "airflow": nullable(AIRFLOW_HAIR_SOLVER_SCHEMA),
}, required=("operation", "groom_object"))

HAIR_DYNAMICS_SCHEMAS = {"hair_dynamics_sim": HAIR_DYNAMICS_SIM_SCHEMA}
HAIR_DYNAMICS_SCENE_KINDS = frozenset({"hair_dynamics_sim"})
HAIR_DYNAMICS_MUTATIONS = {
    "hair_dynamics_sim": ("object", "curves", "modifiers", "collection"),
}
HAIR_DYNAMICS_GEOMETRY_KEEPS = frozenset({"hair_dynamics_sim"})

HAIR_DYNAMICS_NOTES = {
    "hair_dynamics_sim": (
        "hair_dynamics_sim: strand-level XPBD & direct banded O(N) Cosserat-rod hair/fur dynamics "
        "(BAKE_COSSERAT with 8 keratin fibre presets, bending EI + torsion GJ, hold_groom, and optional "
        "two-way/one-way coupled Eulerian airflow via airflow={...}) and deforming-mesh collision "
        "(head, body, articulated hand/fingers, props) on Blender 5.3 CURVES/CURVE/Particle Hair grooms."
    ),
}


def canon_hair_dynamics(result, _raw):
    """Cross-field schema canonicalizer for ``hair_dynamics_sim`` (NO_NUMPY_OK)."""
    p = result["parameters"]
    op = str(p.get("operation", "SETUP")).upper()
    gref = p.get("groom_object")
    if not isinstance(gref, str) or not gref.strip():
        raise ValueError(f"hair_dynamics_sim {op} requires groom_object")
    if op in {"ADD_COLLIDER", "REMOVE_COLLIDER"}:
        has_col = bool((isinstance(p.get("collider_object"), str) and p["collider_object"].strip())
                       or any(isinstance(c, str) and c.strip() for c in (p.get("collider_objects") or ())))
        if not has_col:
            raise ValueError(f"hair_dynamics_sim {op} requires collider_object or collider_objects")
    fs, fe = p.get("frame_start"), p.get("frame_end")
    if fs is not None and fe is not None and int(fe) < int(fs):
        raise ValueError("hair_dynamics_sim requires frame_end >= frame_start")


def validate_staged_hair_dynamics(context, p, op, queued, prior_created, resolve_ref_fn):
    """Fail-closed staged PREVIEW / transactional APPLY validator (NO_NUMPY_OK)."""
    from ...refusal_codes import RefusalError

    gref = p.get("groom_object")
    if not isinstance(gref, str) or not gref.strip():
        raise RefusalError(f"hair_dynamics_sim {op} requires groom_object", code="VALIDATION")
    fs, fe = p.get("frame_start"), p.get("frame_end")
    if fs is not None and fe is not None and int(fe) < int(fs):
        raise RefusalError("hair_dynamics_sim requires frame_end >= frame_start", code="VALIDATION")

    if gref not in prior_created:
        g_obj = resolve_ref_fn(
            context, gref, "groom_object", expected_type=None, require_editable=(op != "INSPECT"),
        )
        if g_obj is not None and op != "INSPECT":
            if g_obj.type == "MESH":
                has_psys = any(
                    ps.settings is not None and ps.settings.type == "HAIR"
                    for ps in getattr(g_obj, "particle_systems", ())
                )
                if not has_psys:
                    raise RefusalError(
                        f"hair_dynamics_sim: '{g_obj.name}' is a polygon/card mesh without a HAIR particle system; "
                        "use hair_physics_rig for stylized polygon/card hair.",
                        code="UNSUPPORTED",
                    )
            elif g_obj.type not in {"CURVES", "CURVE"}:
                raise RefusalError(
                    f"hair_dynamics_sim: '{g_obj.name}' has type {g_obj.type!r}, expected CURVES, CURVE, or Particle Hair MESH",
                    code="VALIDATION",
                )

    sref = p.get("surface_object")
    if sref and sref not in prior_created:
        resolve_ref_fn(context, sref, "surface_object", expected_type="MESH", require_editable=(op == "SETUP"))

    col_refs = []
    if p.get("collider_object"):
        col_refs.append(p["collider_object"])
    for c in (p.get("collider_objects") or ()):
        if isinstance(c, str) and c.strip() and c not in col_refs:
            col_refs.append(c)
    if op in {"ADD_COLLIDER", "REMOVE_COLLIDER"} and not col_refs:
        raise RefusalError(f"hair_dynamics_sim {op} requires collider_object or collider_objects", code="VALIDATION")
    for cref in col_refs:
        if cref not in prior_created:
            resolve_ref_fn(context, cref, "collider_object", expected_type=None, require_editable=False)
