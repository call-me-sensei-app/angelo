# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for Coding-Agent UX: Named Scene Checkpoints, 1-Call Verify Diff/4-View & Catalog Search (NO_NUMPY_OK)."""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    obj,
    text,
)

CHECKPOINT_OPS = ("SAVE", "RESTORE", "DIFF", "LIST", "DELETE")
VERIFY_AUDIT_KINDS = ("PROVENANCE", "RIG_BIND", "SHAPE_KEYS", "FACE_SWEEP", "CLOTH_AUDIT", "RUNTIME_EVIDENCE")

SCENE_CHECKPOINT_SCHEMA = obj({
    "operation": enum(CHECKPOINT_OPS, "SAVE"),
    "checkpoint_name": nullable(text(64)),
    "compare_to": nullable(text(64)),
}, required=("operation",))

SCENE_VERIFY_SCHEMA = obj({
    "compare_checkpoint": nullable(text(64)),
    "budget_max_triangles": integer(100, 10000000, 100000),
    "contact_sheet_path": nullable(text(512)),
    "contact_sheet_size": integer(128, 2048, 512),
    "check_uvs": boolean(True),
    "check_manifold": boolean(True),
    "audits": array(enum(VERIFY_AUDIT_KINDS, "PROVENANCE"), 0, len(VERIFY_AUDIT_KINDS), []),
    "expected_provenance": nullable(text(512)),
}, required=())

ACTION_CATALOG_SCHEMA = obj({
    "query": text(128, ""),
    "category": nullable(text(32)),
    "limit": integer(1, 25, 6),
}, required=("query",))

AGENT_UX_SCHEMAS = {
    "scene_checkpoint": SCENE_CHECKPOINT_SCHEMA,
    "scene_verify_snapshot": SCENE_VERIFY_SCHEMA,
    "action_catalog_search": ACTION_CATALOG_SCHEMA,
}
AGENT_UX_SCENE_KINDS = frozenset(AGENT_UX_SCHEMAS.keys())
AGENT_UX_MUTATIONS = {
    "scene_checkpoint": ("object", "mesh", "transforms"),
    "scene_verify_snapshot": (),
    "action_catalog_search": (),
}
AGENT_UX_GEOMETRY_KEEPS = frozenset(AGENT_UX_SCHEMAS.keys())
AGENT_UX_NOTES = {
    "scene_checkpoint": (
        "scene_checkpoint: saves, lists, diffs, deletes, or restores named lightweight scene checkpoints "
        "(transforms, mesh coordinates, modifiers, materials) so coding agents can branch and compare safely."
    ),
    "scene_verify_snapshot": (
        "scene_verify_snapshot: 1-call verification returning structured scene diff (vs optional checkpoint), "
        "world AABBs, triangle/manifold/UV budget warnings, optional 4-view contact sheet PNG, and optional "
        "audits (PROVENANCE, RIG_BIND, SHAPE_KEYS, FACE_SWEEP, CLOTH_AUDIT, RUNTIME_EVIDENCE)."
    ),
    "action_catalog_search": (
        "action_catalog_search: on-demand compact schema search across all Angelo actions returning top matches, "
        "allowed enums, and minimal copy-pasteable runnable examples."
    ),
}


def agent_ux_spec_rules():
    def _canon_cp(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"SAVE", "RESTORE", "DELETE"} and not p.get("checkpoint_name"):
            raise ValueError(f"scene_checkpoint {p['operation']} requires checkpoint_name")
    return {"scene_checkpoint": _canon_cp}


def agent_ux_references(_operation):
    return []
