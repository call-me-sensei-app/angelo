# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-Token Reusable Agent Macros Blender operators and chat + menu registration."""

import json
import sys
from pathlib import Path

import bpy

from . import (
    agent_macro_card as card_mod,
    agent_macro_library as lib,
    agent_macro_recorder as recorder,
    agent_macro_runner as runner,
    app_hooks,
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Agent Macros")
WHY = n_("Save verified AI sequences as deterministic zero-token pipeline buttons for 1 or 100+ assets")
GLYPH = "v30_pipeline"

_BATCH_EXTS = frozenset({".glb", ".gltf", ".obj", ".usd", ".usda", ".usdc", ".blend"})


class _AgentMacroSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh = card_ctx.scope_active_mesh(self.scope)
        sel = sum(1 for o in (scene.objects if scene else ()) if o.type == "MESH" and o.select_get())
        seq = recorder.get_last_sequence()
        macros = tuple(
            (name, len(m.get("steps") or ()), len(m.get("parameters") or ()))
            for name, m in lib.list_macros().items()
        )
        kc = card_keep_clear.view_screen([mesh] if mesh is not None else [])
        out_dir = pal.resolve_project_output_dir("Exports/Macros")  # i18n: project folder path
        return card_mod.Snapshot(
            mesh_name=mesh.name if mesh else "",
            selected_count=sel,
            recorded_steps=len(seq.get("steps") or ()),
            macros=macros,
            keep_clear=kc,
            default_output_dir=out_dir,
        )

    def apply(self, action, *, macro_name="", new_name="", folder="", output_dir="", host=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if action == "save_last":
            name = str(new_name or "").strip() or iface_("Angelo Pipeline Macro")
            try:
                saved = recorder.save_last_sequence_as_macro(name)
            except lib.MacroError as err:
                return (False, "warn", str(err))
            return (
                True, "done",
                iface_("Saved '{name}' ({steps} steps, 0 tokens on replay).", name=saved["name"], steps=len(saved["steps"])),
            )

        if action == "delete_macro":
            try:
                lib.delete_macro(macro_name)
            except lib.MacroError as err:
                return (False, "warn", str(err))
            return (True, "done", iface_("Deleted macro '{name}'.", name=macro_name))

        if action == "run_selected":
            if ctx is None:
                return (False, "warn", iface_("No active scene available."))
            try:
                res = runner.run_macro_on_scene(ctx, macro_name)
            except (lib.MacroError, RefusalError, ValueError, RuntimeError, ImportError, AttributeError) as err:
                return (False, "warn", str(err))
            return (
                True, "done",
                iface_(
                    "Ran '{name}' on {targets} in {ms} ms (0 tokens).",
                    name=macro_name,
                    targets=plural_(res["targets_processed"], "{count} target", "{count} targets"),
                    ms=res["elapsed_ms"],
                ),
            )

        if action == "batch_run":
            src_dir = Path(str(folder or "").strip()).expanduser()
            if not src_dir.is_dir():
                return (False, "warn", iface_("Enter a valid asset folder path first."))
            files = sorted(p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() in _BATCH_EXTS)
            if not files:
                return (False, "warn", iface_("No supported 3D assets (.glb/.obj/.usd/.blend) found in folder."))
            out_path = pal.resolve_project_output_dir("Exports/Macros", custom_path=str(output_dir or "").strip())  # i18n: project folder path
            try:
                rep = runner.run_macro_batch(macro_name, files[:512], out_path)
            except (lib.MacroError, RefusalError, ValueError, RuntimeError, OSError) as err:
                return (False, "warn", str(err))
            return (
                True, "done",
                iface_(
                    "Batch ran '{name}': {passed}/{total} passed (0 tokens).",
                    name=macro_name, passed=rep["passed_assets"], total=rep["total_assets"],
                ),
            )
        return (False, "warn", iface_("Unknown macro action: {action}", action=action))


class ANGELO_OT_agent_macros_card(bpy.types.Operator):
    """Open the Zero-Token Agent Macros card."""
    bl_idname = "angelo.agent_macros_card"
    bl_label = "Agent Macros"
    bl_description = "Open the Zero-Token Agent Macros card"
    bl_options = {"REGISTER"}

    def invoke(self, context, _event):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _AgentMacroSource(scope)
        card = card_mod.AgentMacroCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}

    def execute(self, context):
        return self.invoke(context, None)


class ANGELO_OT_macro_save_last(bpy.types.Operator):
    """Save the last verified AI sequence as a deterministic zero-token Angelo macro."""
    bl_idname = "angelo.macro_save_last"
    bl_label = "Save Last AI Sequence as Macro"
    bl_description = "Save the last verified AI sequence as a deterministic zero-token Angelo macro"
    bl_options = {"REGISTER"}

    name: bpy.props.StringProperty(name="Name", default="Angelo Pipeline Macro")
    description: bpy.props.StringProperty(name="Description", default="")

    def execute(self, _context):
        try:
            saved = recorder.save_last_sequence_as_macro(self.name, description=self.description)
        except lib.MacroError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Saved macro '{name}' ({steps} steps)", name=saved["name"], steps=len(saved["steps"])))
        return {"FINISHED"}


class ANGELO_OT_macro_run(bpy.types.Operator):
    """Replay a saved Agent Macro deterministically at zero LLM tokens."""
    bl_idname = "angelo.macro_run"
    bl_label = "Run Agent Macro (Zero Tokens)"
    bl_description = "Replay a saved Agent Macro deterministically at zero LLM tokens"
    bl_options = {"REGISTER", "UNDO"}

    name: bpy.props.StringProperty(name="Macro Name", default="")
    params_json: bpy.props.StringProperty(name="Parameters JSON", default="{}")

    def execute(self, context):
        try:
            params = json.loads(self.params_json or "{}")
            if not isinstance(params, dict):
                params = {}
            res = runner.run_macro_on_scene(context, self.name, params=params, push_undo=False)
        except (lib.MacroError, RefusalError, ValueError, RuntimeError, ImportError, AttributeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_(
                "Ran macro '{name}' on {targets} in {ms} ms (0 tokens)",
                name=res["macro"],
                targets=plural_(res["targets_processed"], "{count} target", "{count} targets"),
                ms=res["elapsed_ms"],
            ),
        )
        return {"FINISHED"}


class ANGELO_OT_macro_batch_run(bpy.types.Operator):
    """Batch-run a saved Agent Macro across an asset folder (100+ assets, zero tokens)."""
    bl_idname = "angelo.macro_batch_run"
    bl_label = "Batch Run Agent Macro"
    bl_description = "Batch-run a saved Agent Macro across an asset folder"
    bl_options = {"REGISTER"}

    name: bpy.props.StringProperty(name="Macro Name", default="")
    input_dir: bpy.props.StringProperty(name="Input Folder", default="")
    output_dir: bpy.props.StringProperty(name="Output Folder", default="")
    export_format: bpy.props.StringProperty(name="Export Format", default="GLB")
    params_json: bpy.props.StringProperty(name="Parameters JSON", default="{}")

    def execute(self, _context):
        src_dir = Path(self.input_dir).expanduser()
        if not src_dir.is_dir():
            self.report({"ERROR"}, rpt_("Input folder does not exist"))
            return {"CANCELLED"}
        files = sorted(p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() in _BATCH_EXTS)
        if not files:
            self.report({"ERROR"}, rpt_("No supported 3D assets found in input folder"))
            return {"CANCELLED"}
        try:
            params = json.loads(self.params_json or "{}")
            rep = runner.run_macro_batch(
                self.name, files[:512], self.output_dir,
                params=params if isinstance(params, dict) else {},
                export_format=self.export_format,
            )
        except (lib.MacroError, RefusalError, ValueError, RuntimeError, OSError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Batch macro '{name}': {ok}/{tot} assets (0 tokens)",
                 name=self.name, ok=rep["passed_assets"], tot=rep["total_assets"]),
        )
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_agent_macros_card,
    ANGELO_OT_macro_save_last,
    ANGELO_OT_macro_run,
    ANGELO_OT_macro_batch_run,
)


_LOAD_PRE_HANDLER = None


def _clear_scene_caches_on_load_pre(*_args):
    """Clear per-scene memory caches and idle GPU scratch pools when a new .blend loads."""
    pkg = __package__ or "angelo_agent"
    for mod_name, fn_name in (
        ("pbr_udim_stream", "clear_pbr_stream_caches"),
        ("hair_collision_native", "clear_hair_bvh_cache"),
        ("visual_3d_diff", "clear_baseline"),
        ("agent_auto_qa_hooks", "clear"),
        ("gpu_sim_v31_bridge", "purge_gpu_sim_pool"),
    ):
        mod = sys.modules.get(f"{pkg}.{mod_name}")
        fn = getattr(mod, fn_name, None) if mod is not None else None
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
    try:
        import gc
        gc.collect()
    except Exception:
        pass


def register():
    global _LOAD_PRE_HANDLER
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "agent_macros", TITLE, WHY, glyph=GLYPH, order=67,
        operator="angelo.agent_macros_card", owner="agent_macro_ui", opens="card",
        keywords=("macro", "zero token", "batch", "pipeline", "repeat", "record"),  # i18n: search keywords
    ))
    handlers = getattr(bpy.app, "handlers", None)
    load_pre = getattr(handlers, "load_pre", None)
    if load_pre is not None:
        persistent = getattr(handlers, "persistent", None)
        _LOAD_PRE_HANDLER = persistent(_clear_scene_caches_on_load_pre) if callable(persistent) else _clear_scene_caches_on_load_pre
        app_hooks.add_handler(load_pre, _LOAD_PRE_HANDLER)


def unregister():
    global _LOAD_PRE_HANDLER
    if _LOAD_PRE_HANDLER is not None:
        load_pre = getattr(getattr(bpy.app, "handlers", None), "load_pre", None)
        if load_pre is not None:
            try:
                app_hooks.remove_handler(load_pre, _LOAD_PRE_HANDLER)
            except Exception:
                pass
        _LOAD_PRE_HANDLER = None
    chat_destinations.unregister("agent_macros")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
