# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blockout Video Guides Blender operators, card adapter, and menu registration."""

import bpy

from . import (
    blockout_video_card as card_mod,
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    studio_command_palette as pal,
)
from .blockout_video_spec import (
    BLOCKOUT_PASSES,
    BLOCKOUT_PRESETS,
)
from .ui_text import n_, rpt_

TITLE = n_("Blockout Video Guides")
WHY = n_("Export synchronized multi-pass clay, color-ID, linear depth, camera normal, and edge guide videos")
GLYPH = "blockout_video"

_MSG_DONE = n_("Exported blockout guides ({passes} passes, {frames} frames) to {folder}.")
_MSG_DONE_CACHED = n_("Exported blockout guides ({passes} passes, {rendered} rendered, {cached} cached) to {folder}.")
_MSG_DRY_RUN = n_("Planned blockout guides ({passes} passes across {frames} frames).")
_MSG_LINKED = n_("Cannot render blockout guides on a linked scene.")


class _BlockoutSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def _scene_and_layer(self, host=None):
        _win, scene, layer = card_scene.scene_and_layer(self.card, self.scope, host)
        return scene, layer

    def snapshot(self):
        scene, _layer = self._scene_and_layer()
        out_dir = pal.resolve_project_output_dir("Exports/Blockout")
        if scene is None:
            return card_mod.Snapshot(default_output_dir=out_dir)
        tracked = [scene.camera] if scene.camera is not None else []
        return card_mod.Snapshot(
            camera_name=scene.camera.name if scene.camera is not None else "",
            frame_start=int(scene.frame_start),
            frame_end=int(scene.frame_end),
            fps=int(scene.render.fps),
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
            default_output_dir=out_dir,
        )

    def apply(self, _action, _value, opts, host=None):
        scene, layer = self._scene_and_layer(host)
        if scene is None:
            return (False, "warn", rpt_(_MSG_LINKED), "")
        out_dir = pal.resolve_project_output_dir("Exports/Blockout", custom_path=opts.get("output_dir", ""))
        from . import blockout_video_ops as eng
        try:
            res = eng.render_blockout_video(scene, layer, {
                "passes": list(opts["passes"]),
                "camera_move": opts["camera_move"],
                "width": int(opts.get("width", 768)),
                "height": int(opts.get("height", 432)),
                "fps": int(opts.get("fps", 24)),
                "edge_threshold": float(opts.get("edge_threshold", 0.18)),
                "output_dir": out_dir,
                "invert_depth": opts["invert_depth"],
                "edge_invert": opts["edge_invert"],
                "use_frame_store": bool(opts.get("use_frame_store", True)),
                "export_mp4": opts["export_mp4"],
                "burn_frame_counter": bool(opts.get("burn_frame_counter", False)),
            })
        except Exception as exc:  # noqa: BLE001
            return (False, "error", str(exc), "")
        fs_info = res.get("frame_store") if isinstance(res.get("frame_store"), dict) else {}
        cached_n = int(fs_info.get("cached_frames") or 0)
        if cached_n > 0:
            msg = rpt_(
                _MSG_DONE_CACHED,
                passes=len(res["passes"]),
                rendered=int(fs_info.get("rendered_frames") or 0),
                cached=cached_n,
                folder=res["output_dir"],
            )
        else:
            msg = rpt_(
                _MSG_DONE,
                passes=len(res["passes"]),
                frames=res["frame_count"],
                folder=res["output_dir"],
            )
        return (True, "success", msg, "")


class ANGELO_OT_blockout_video_render(bpy.types.Operator):
    """Export synchronized multi-pass 3D blockout reference videos"""

    bl_idname = "angelo.blockout_video_render"
    bl_label = "Export Blockout Video Guides"
    bl_description = "Export synchronized multi-pass 3D blockout reference videos"
    bl_options = {"REGISTER"}

    preset: bpy.props.EnumProperty(
        name="Preset",
        items=(
            ("VIDEO_GEN_4PASS", "4-Pass Video Guide", ""),
            ("VIDEO_GEN_5PASS", "5-Pass Full Guide", ""),
            ("COLOR_CLAY_CEL", "Color + Clay + Cel", ""),
            ("ANIME_LINE_CONTROL", "Anime Line Control", ""),
            ("CLAY_AND_DEPTH", "Clay & Depth", ""),
            ("CUSTOM", "Custom", ""),
        ),
        default="VIDEO_GEN_5PASS",
    )
    camera_move: bpy.props.EnumProperty(
        name="Camera Move",
        items=(
            ("SCENE_CAMERA", "Scene Camera", ""),
            ("TURNTABLE", "Turntable", ""),
            ("ORBIT", "Orbit", ""),
            ("DOLLY", "Dolly", ""),
            ("CRANE", "Crane", ""),
        ),
        default="SCENE_CAMERA",
    )
    engine: bpy.props.EnumProperty(
        name="Engine",
        items=(
            ("AUTO", "Auto", ""),
            ("BLENDER_EEVEE", "EEVEE", ""),
            ("CYCLES", "Cycles", ""),
            ("BLENDER_WORKBENCH", "Workbench", ""),
        ),
        default="AUTO",
    )
    width: bpy.props.IntProperty(name="Width", default=768, min=64, max=4096)
    height: bpy.props.IntProperty(name="Height", default=432, min=64, max=4096)
    fps: bpy.props.IntProperty(name="FPS", default=24, min=1, max=120)
    invert_depth: bpy.props.BoolProperty(name="Invert Depth", default=True)
    edge_invert: bpy.props.BoolProperty(name="White Edges on Black", default=True)
    use_frame_store: bpy.props.BoolProperty(name="Use Frame Cache", default=True)
    export_mp4: bpy.props.BoolProperty(name="Export MP4", default=True)
    burn_frame_counter: bpy.props.BoolProperty(name="Burn Frame Counter & Hash", default=False)
    output_dir: bpy.props.StringProperty(name="Output Folder", default="", subtype="DIR_PATH")
    dry_run: bpy.props.BoolProperty(name="Plan Only", default=False)

    def execute(self, context):
        scene = context.scene
        if scene.library is not None or getattr(scene, "override_library", None) is not None:
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        from . import blockout_video_ops as eng
        passes = list(BLOCKOUT_PRESETS.get(self.preset, BLOCKOUT_PASSES))
        res = eng.render_blockout_video(scene, context.view_layer, {
            "preset": self.preset,
            "passes": passes,
            "camera_move": self.camera_move,
            "engine": self.engine,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "invert_depth": self.invert_depth,
            "edge_invert": self.edge_invert,
            "use_frame_store": self.use_frame_store,
            "export_mp4": self.export_mp4,
            "burn_frame_counter": self.burn_frame_counter,
            "output_dir": self.output_dir.strip(),
            "dry_run": self.dry_run,
        })
        if self.dry_run:
            self.report({"INFO"}, rpt_(_MSG_DRY_RUN, passes=len(res["passes"]), frames=res["frame_count"]))
        else:
            fs_info = res.get("frame_store") if isinstance(res.get("frame_store"), dict) else {}
            cached_n = int(fs_info.get("cached_frames") or 0)
            if cached_n > 0:
                self.report({"INFO"}, rpt_(
                    _MSG_DONE_CACHED, passes=len(res["passes"]),
                    rendered=int(fs_info.get("rendered_frames") or 0), cached=cached_n, folder=res["output_dir"]))
            else:
                self.report({"INFO"}, rpt_(
                    _MSG_DONE, passes=len(res["passes"]), frames=res["frame_count"], folder=res["output_dir"]))
        return {"FINISHED"}


class ANGELO_OT_blockout_video_card(bpy.types.Operator):
    """Open the Blockout Video Guides card"""

    bl_idname = "angelo.blockout_video_card"
    bl_label = "Blockout Video Guides"
    bl_description = "Open the Blockout Video Guides corner card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _BlockoutSource(scope)
        card = card_mod.BlockoutGuideCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_blockout_video_render, ANGELO_OT_blockout_video_card)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "blockout_video", TITLE, WHY, glyph=GLYPH, order=62,
        operator="angelo.blockout_video_card", owner="blockout_video_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("blockout_video")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
