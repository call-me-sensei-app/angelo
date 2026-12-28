# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``cad_bim_remodel_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

CAD_BIM_REMODEL_OPS = (
    "DIAGNOSE",
    "CLEAN_PLANAR",
    "RESOLVE_ZFIGHTING",
    "AUTO_INSTANCE",
    "METRIC_UV",
    "REBUILD_ARCHITECTURAL",
    "REGISTER_BASELINE",
    "INSPECT_REVISION_DIFF",
    "APPLY_REVISION_SYNC",
    "CLEAR_DIFF_OVERLAY",
)
ARCH_REBUILD_ROLES = ("AUTO", "WALL", "WINDOW", "CURTAIN_WALL", "DOOR", "SLAB", "COLUMN")
RECEIPT_MODES = ("SUMMARY", "FULL")

CAD_BIM_REMODEL_SCHEMA = obj(
    {
        "operation": enum(CAD_BIM_REMODEL_OPS, "DIAGNOSE"),
        "target_objects": array(text(128), 0, 512, []),
        "collection": nullable(text(128)),
        "source_path": nullable(text(1024)),
        "staging_collection": nullable(text(128)),
        "revision_id": nullable(text(64)),
        "angle_deg": number(0.05, 30.0, 1.5),
        "weld_dist_m": number(1e-6, 0.05, 1e-4),
        "rebase_origins": boolean(True),
        "add_arch_bevel": boolean(True),
        "bevel_width_m": number(0.0002, 0.05, 0.003),
        "plane_tol_m": number(1e-5, 0.02, 0.001),
        "offset_m": number(1e-5, 0.01, 0.0015),
        "shape_tol_m": number(1e-4, 0.05, 0.005),
        "tile_size_m": number(0.05, 100.0, 1.0),
        "uv_layer": text(64, "UVMap"),
        "role": enum(ARCH_REBUILD_ROLES, "AUTO"),
        "frame_width_m": number(0.01, 0.5, 0.06),
        "frame_depth_m": number(0.01, 0.8, 0.08),
        "mullion_cols": integer(1, 24, 2),
        "mullion_rows": integer(1, 16, 1),
        "force": boolean(False),
        "move_tol_m": number(1e-4, 0.1, 0.002),
        "show_overlay": boolean(False),
        "quarantine_deleted": boolean(True),
        "auto_instance_added": boolean(True),
        "preserve_remodeled_backup": boolean(True),
        "replace_baseline": boolean(False),
        "allow_mass_delete": boolean(False),
        "dry_run": boolean(True),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    },
    required=("operation",),
)

CAD_BIM_REMODEL_SCHEMAS = {"cad_bim_remodel_ops": CAD_BIM_REMODEL_SCHEMA}
CAD_BIM_REMODEL_SCENE_KINDS = frozenset({"cad_bim_remodel_ops"})
CAD_BIM_REMODEL_CREATE_KINDS = frozenset()
CAD_BIM_REMODEL_MUTATIONS = {
    "cad_bim_remodel_ops": ("scene", "object", "mesh", "materials", "uv", "modifiers", "collections"),
}
CAD_BIM_REMODEL_GEOMETRY_KEEPS = frozenset({"cad_bim_remodel_ops"})
CAD_BIM_REMODEL_NOTES = {
    "cad_bim_remodel_ops": (
        "Agentic CAD/BIM/Revit Remodeling & 3-Way Architect Revision Sync: DIAGNOSE sloppy IFC/Revit/CAD exports "
        "(tri soup, intra-/inter-object z-fighting, baked origins, uninstanced repeated families, missing UVs); "
        "CLEAN_PLANAR (material/sharp-safe planar dissolve + origin rebase + subtle architectural bevel + weighted normals); "
        "RESOLVE_ZFIGHTING; transform-invariant AUTO_INSTANCE (links 200+ repeated windows/doors/columns to one master mesh); "
        "real-world gravity-aligned METRIC_UV (1 UV = 1 m); REBUILD_ARCHITECTURAL (clean beveled quad walls/windows/curtain-walls/doors); "
        "and REGISTER_BASELINE / INSPECT_REVISION_DIFF / APPLY_REVISION_SYNC to ingest architect Rev 2 updates without losing remodeling work."
    ),
}


def cad_bim_remodel_spec_rules():
    def _canon(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op in {"INSPECT_REVISION_DIFF", "APPLY_REVISION_SYNC"} and not p.get("source_path") and not p.get("staging_collection"):
            raise ValueError(f"cad_bim_remodel_ops {op} requires source_path or staging_collection")
    return {"cad_bim_remodel_ops": _canon}


__all__ = (
    "ARCH_REBUILD_ROLES",
    "CAD_BIM_REMODEL_CREATE_KINDS",
    "CAD_BIM_REMODEL_GEOMETRY_KEEPS",
    "CAD_BIM_REMODEL_MUTATIONS",
    "CAD_BIM_REMODEL_NOTES",
    "CAD_BIM_REMODEL_OPS",
    "CAD_BIM_REMODEL_SCENE_KINDS",
    "CAD_BIM_REMODEL_SCHEMA",
    "CAD_BIM_REMODEL_SCHEMAS",
    "cad_bim_remodel_spec_rules",
)
