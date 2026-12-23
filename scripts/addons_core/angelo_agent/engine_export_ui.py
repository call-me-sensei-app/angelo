# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's engine export: File > Export > Game Engine (.fbx, .glb) and the chat bar's + menu (Inspect).

It calls what the agent's ``angelo_engine_export`` calls (``engine_export.export``), with the same presets, so a
person and the agent get the same file; once the file is written and read back, the report card
(``engine_export_card``) shows the verdict and what differs. The approval card of the agent's call is here too.
doc/angelo/engine_export.rst.
"""

import os

import bpy
from bpy_extras.io_utils import ExportHelper

from .engine_export_menu import GLYPH, MENU_TITLE, MENU_WHY
from .ui_text import iface_, n_, rpt_

# Engine names are product names, never translated.
TARGET_ITEMS = (("UNITY", "Unity", n_("Unity's own FBX profile (as Unity converts a .blend), without leaf bones")),
                ("UNREAL", "Unreal Engine",  # i18n: product name
                 n_("FBX with smoothing groups and without leaf bones")),
                ("GODOT", "Godot", n_("glTF, Godot's recommended format, or FBX (Godot 4.3 and later)")),
                ("ROBLOX", "Roblox Studio",  # i18n: product name
                 n_("glTF (.glb) or FBX checked for Roblox Studio limits (20k tris, 4 bone weights, 20 MB)")),
                ("VRCHAT", "VRChat",  # i18n: product name
                 n_("Unity/VRChat Avatar FBX (-Z Forward, Y Up, no leaf bones) with PC & Quest hair advisories")))
FORMAT_ITEMS = (("AUTO", n_("Engine's Usual"), n_("FBX for Unity and Unreal Engine, glTF for Godot and Roblox Studio")),
                ("FBX", "FBX", n_("Autodesk FBX (.fbx)")),
                ("GLB", n_("glTF (.glb)"), n_("glTF 2.0 binary (.glb)")),
                ("VRM", n_("VRM 1.0 (.vrm)"), n_("Verified VRM 1.0 humanoid avatar (.vrm)")),
                ("VRM0", n_("VRM 0.x (.vrm)"), n_("Verified legacy VRM 0.x humanoid avatar (.vrm)")),
                ("PROCEDURAL", n_("Procedural Motion (.zip)"),
                 n_("Active Pose Connector take and runtime source for a matching skeleton. Excludes the mesh")))
EXTENSIONS = {"FBX": ".fbx", "GLB": ".glb", "VRM": ".vrm", "VRM0": ".vrm", "PROCEDURAL": ".zip"}
DEFAULT_FORMAT = {"GODOT": "GLB", "UNITY": "FBX", "UNREAL": "FBX", "ROBLOX": "GLB", "VRCHAT": "FBX"}
EXPORTED = n_("Exported {file} for {engine}. {verdict}")   # {verdict}: the report card's (engine_export_card)


def resolved_format(target, fmt):
    return DEFAULT_FORMAT[target] if fmt == "AUTO" else fmt


def _has_extension(path, extension):
    return path[-len(extension):].lower() == extension


def _name_is_free(path):
    # Let the volume decide name equivalence. A dangling link or a failed lookup does not free a name.
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


class ANGELO_OT_engine_export(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.engine_export"
    bl_label = "Export for Game Engine"
    bl_description = ("Export for Unity, Unreal Engine, Godot or Roblox Studio with the engine's preset, then read "
                      "the file back and compare it with the scene")
    bl_options = {'PRESET'}
    filename_ext = ".fbx"
    filter_glob: bpy.props.StringProperty(default="*.fbx;*.glb;*.vrm;*.zip", options={'HIDDEN'})
    target: bpy.props.EnumProperty(name="Engine", items=TARGET_ITEMS, default="UNITY")
    file_format: bpy.props.EnumProperty(name="Format", items=FORMAT_ITEMS, default="AUTO")
    selection_only: bpy.props.BoolProperty(name="Selected Only", default=False)

    def check(self, context):
        """Adjust the suffix only when the resulting name is free, even before mouse execution."""
        wanted = EXTENSIONS[resolved_format(self.target, self.file_format)]
        self.filename_ext = wanted
        path = self.filepath
        if os.path.basename(path) and not _has_extension(path, wanted):
            swapped = os.path.splitext(path)[0] + wanted
            if _name_is_free(swapped):
                self.filepath = swapped
            else:
                appended = bpy.path.ensure_ext(path, wanted)
                if appended != swapped and _name_is_free(appended):
                    self.filepath = appended
        return self.filepath != path

    def execute(self, context):
        from .engine_export_errors import ExportFailure, REASONS
        from .engine_export_files import export_chosen
        from .engine_export_card import VERDICT
        fmt = resolved_format(self.target, self.file_format)
        path, extension = self.filepath, EXTENSIONS[fmt]
        if not _has_extension(path, extension):
            self.report({'ERROR'}, rpt_(REASONS["filename"], extension=extension))
            return {'CANCELLED'}
        name, folder = os.path.basename(path), os.path.dirname(path)
        try:
            report = export_chosen(context.window, path, {"target": self.target, "format": fmt,
                                                          "selection_only": self.selection_only})
        except ExportFailure as error:
            messages = [rpt_(REASONS[error.phase], **error.details)]
            messages.extend(rpt_(REASONS[phase], **details) for phase, details in error.cleanup_error.items())
            self.report({'ERROR'}, " ".join(messages))
            return {'CANCELLED'}
        engine = dict((item[0], item[1]) for item in TARGET_ITEMS)[self.target]
        self.report({'WARNING'} if report["verdict"] != "clean" else {'INFO'},
                    rpt_(EXPORTED, file=name, engine=engine, verdict=iface_(VERDICT[report["verdict"]][1])))
        self._show_report(context, report, name, folder)
        return {'FINISHED'}

    def _show_report(self, context, report, name, folder):
        if context.window is None:
            return
        from .engine_export_errors import REASONS, diagnostic
        try:
            from . import card_host
            from .engine_export_card import KIND, EngineExportCard
            if card_host.is_active(KIND):
                card_host.close("replaced")
            card_host.request(EngineExportCard(report, name, folder))
            card_host.pump(lambda: True)
        except Exception as error:
            diagnostic("report", error)
            self.report({'WARNING'}, rpt_(REASONS["report"]))


def message(name, args, usage_label=""):
    """The approval card of the agent's ``angelo_engine_export`` (``approval_families``)."""
    from . import file_place   # Where it goes and whether that name is taken, in the person's words (FX-3, FX-2).
    from .engine_rules import DISPLAY
    kind = "FBX" if args["format"] == "FBX" else "glTF"
    if args["format"] in ("VRM", "VRM0"):
        ver = "VRM 1.0" if args["format"] == "VRM" else "VRM 0.x"
        return {"title": iface_("Export {output} ({ver})", output=args["output"], ver=ver),
                "body": iface_("Write a verified {ver} humanoid avatar with MToon materials, expressions and spring bones.", ver=ver),
                "warning": iface_("Nothing is overwritten. The scene doesn't change.")}
    if args["format"] == "PROCEDURAL":
        return {"title": iface_("Export {output} for {engine}", output=args["output"], engine=DISPLAY[args["target"]]),
                "body": iface_("Write a ZIP with the active rig's motion and game runtime source. No mesh is included."),
                "warning": iface_("Nothing is overwritten. The exported code does not run in Angelo.")}
    place = file_place.effective_kind()
    if place == "override":
        body = iface_("One {format} file in this project's custom save folder, with the engine's preset, then read "
                      "back and compared with the scene.", format=kind)
    elif place == "default_project":
        body = iface_("One {format} file in your default project folder, with the engine's preset, then read back and "
                      "compared with the scene.", format=kind)
    elif place == "blend":
        body = iface_("One {format} file in your .blend file's folder, with the engine's preset, then read back and "
                      "compared with the scene.", format=kind)
    else:
        body = iface_("One {format} file in this chat's own folder, with the engine's preset, then read back and "
                      "compared with the scene.", format=kind)
    return {"title": iface_("Export {output} for {engine}", output=args["output"], engine=DISPLAY[args["target"]]),
            "body": body,
            "warning": iface_("{output} already exists: this writes a new file next to it, never over it. The scene "
                              "doesn't change.", output=args["output"]) if file_place.taken(args["output"]) else
            iface_("Nothing is overwritten. The scene doesn't change.")}


def draw_menu(self, context):
    self.layout.operator(ANGELO_OT_engine_export.bl_idname, text=iface_("Game Engine (.fbx, .glb)"),
                         translate=False)
    motion = self.layout.operator(ANGELO_OT_engine_export.bl_idname, text=iface_("Procedural Motion (.zip)"),
                                  translate=False)
    motion.file_format = "PROCEDURAL"


def register():
    from . import chat_destinations
    bpy.utils.register_class(ANGELO_OT_engine_export)
    chat_destinations.register(chat_destinations.Feature(
        "engine_export", MENU_TITLE, MENU_WHY, glyph=GLYPH, order=50, section=n_("Inspect"),
        operator=ANGELO_OT_engine_export.bl_idname, owner="engine_export_ui", opens="files"))
    bpy.types.TOPBAR_MT_file_export.append(draw_menu)


def unregister():
    from . import chat_destinations
    chat_destinations.unregister("engine_export")
    bpy.types.TOPBAR_MT_file_export.remove(draw_menu)
    bpy.utils.unregister_class(ANGELO_OT_engine_export)
