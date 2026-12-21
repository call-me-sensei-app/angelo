# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for v3.0.0 Native Live OpenUSD Stage Editor, Scene Batch Pipeline Flows & Procedural Engine Link (NO_NUMPY_OK)."""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

USD_OPS = (
    "CREATE_STAGE", "ADD_SUBLAYER", "SET_VARIANT",
    "TOGGLE_PAYLOAD", "AUTHOR_OVERRIDE", "INSPECT_STAGE",
    "INSPECT_TREE", "SYNC_TO_SCENE", "SYNC_INPLACE",
)
BATCH_STEPS = (
    "VALIDATE_BUDGET", "RETOPOLOGY_DECIMATE", "DRAPING", "UV_REAL_WORLD",
    "PBR_BAKE_MAPS", "RUN_MACRO", "EXPORT_GLB", "EXPORT_USD",
)
ENGINE_TARGETS = ("UNITY", "UNREAL", "GODOT", "ALL")

USD_STAGE_SCHEMA = obj({
    "operation": enum(USD_OPS, "CREATE_STAGE"),
    "stage_path": text(512),
    "sublayer_path": nullable(text(512)),
    "prim_path": text(256, "/World/Asset"),
    "variant_set": nullable(text(64)),
    "variant_name": nullable(text(64)),
    "load_payload": boolean(True),
    "payload_path": nullable(text(512)),
    "override_translate": nullable(array(number(-1e5, 1e5), 3, 3)),
    "override_scale": nullable(array(number(1e-4, 1e4), 3, 3)),
    "override_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "override_visibility": nullable(enum(("INHERITED", "INVISIBLE"), "INHERITED")),
}, required=("operation", "stage_path"))

BATCH_PIPELINE_SCHEMA = obj({
    "input_files": array(text(512), 1, 512),
    "output_dir": text(512),
    "steps": array(enum(BATCH_STEPS, "VALIDATE_BUDGET"), 1, 16, ["VALIDATE_BUDGET", "EXPORT_GLB"]),
    "max_triangles": integer(100, 2000000, 50000),
    "decimate_ratio": number(0.05, 1.0, 0.5),
    "macro_name": nullable(text(96)),
    "worker_server_url": nullable(text(256)),
    "max_workers": integer(1, 8, 2),
    "skip_cached": boolean(False),
    "dry_run": boolean(False),
}, required=("input_files", "output_dir"))

ENGINE_ASSET_SCHEMA = obj({
    "operation": enum(("EXPORT_ASSET_BRIDGE", "UPDATE_PARAM", "INSPECT_PARAMS"), "EXPORT_ASSET_BRIDGE"),
    "target_object": text(64),
    "modifier_name": nullable(text(64)),
    "target_engine": enum(ENGINE_TARGETS, "ALL"),
    "output_dir": nullable(text(512)),
    "param_name": nullable(text(64)),
    "float_val": nullable(number(-1e5, 1e5)),
    "int_val": nullable(integer(-100000, 100000)),
    "bool_val": nullable(boolean(False)),
    "stream_glb": boolean(True),
}, required=("operation", "target_object"))

V30_PIPELINE_SCHEMAS = {
    "usd_stage_edit": USD_STAGE_SCHEMA,
    "batch_pipeline_flow": BATCH_PIPELINE_SCHEMA,
    "engine_asset_link": ENGINE_ASSET_SCHEMA,
}
V30_PIPELINE_SCENE_KINDS = frozenset({"usd_stage_edit", "batch_pipeline_flow", "engine_asset_link"})
V30_PIPELINE_MUTATIONS = {
    "usd_stage_edit": ("object", "mesh"),
    "batch_pipeline_flow": ("object",),
    "engine_asset_link": ("object", "modifiers"),
}
V30_PIPELINE_GEOMETRY_KEEPS = frozenset(V30_PIPELINE_SCHEMAS.keys())
V30_PIPELINE_NOTES = {
    "usd_stage_edit": (
        "usd_stage_edit: native live OpenUSD stage editor managing sublayers, variant sets, "
        "payload loading/unloading, and non-destructive over overrides without flattening geometry."
    ),
    "batch_pipeline_flow": (
        "batch_pipeline_flow: executes declarative multi-step asset pipelines (budget check, decimation, "
        "metric UV, PBR bake, GLB/USD export) across entire asset libraries with JSON telemetry."
    ),
    "engine_asset_link": (
        "engine_asset_link: exposes Blender Geometry Nodes parameters live to Unity, Unreal Engine, and "
        "Godot 4 via generated C#/GDScript/DataAsset bridges and Angelo Link GLB streaming."
    ),
}


def v30_pipeline_spec_rules():
    def _canon_usd(result, _raw):
        p = result["parameters"]
        if not str(p["prim_path"]).startswith("/"):
            raise ValueError("usd_stage_edit prim_path must start with '/'")
        if p["operation"] == "ADD_SUBLAYER" and not p.get("sublayer_path"):
            raise ValueError("usd_stage_edit ADD_SUBLAYER requires sublayer_path")
        if p["operation"] == "SET_VARIANT" and (not p.get("variant_set") or not p.get("variant_name")):
            raise ValueError("usd_stage_edit SET_VARIANT requires variant_set and variant_name")
    def _canon_eng(result, _raw):
        p = result["parameters"]
        if p["operation"] == "UPDATE_PARAM" and not p.get("param_name"):
            raise ValueError("engine_asset_link UPDATE_PARAM requires param_name")
        if p["operation"] == "EXPORT_ASSET_BRIDGE" and not p.get("output_dir"):
            raise ValueError("engine_asset_link EXPORT_ASSET_BRIDGE requires output_dir")
    return {"usd_stage_edit": _canon_usd, "engine_asset_link": _canon_eng}


def v30_pipeline_references(_operation):
    return []
