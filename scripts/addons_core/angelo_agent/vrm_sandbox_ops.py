# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender UI operators for VRM import, VTuber Sandbox preview, and audio lip-sync."""

try:
    import bpy
    from bpy_extras.io_utils import ImportHelper
except ImportError:  # pragma: no cover - host unit-test mode without bpy
    bpy = None
    ImportHelper = type("_ImportHelper", (), {})

from . import face_audio_lipsync as lipsync, grant_guard
from .ui_text import iface_, n_, rpt_

_Operator = bpy.types.Operator if bpy is not None else type("_Op", (), {})
_Props = bpy.props if bpy is not None else type("_P", (), {
    "StringProperty": staticmethod(lambda **_k: ""),
    "BoolProperty": staticmethod(lambda **_k: False),
    "FloatProperty": staticmethod(lambda **_k: 1.0),
    "IntProperty": staticmethod(lambda **_k: 1),
    "EnumProperty": staticmethod(lambda **_k: ""),
})

MOCAP_SOURCE_ITEMS = (
    ("none", n_("SpringBone Preview Only"), n_("Run VRM SpringBone physics preview without webcam or UDP tracking")),
    ("auto", n_("Auto Webcam"), n_("Best available local webcam tracker across macOS, Windows, and Linux")),
    ("mediapipe_tasks", n_("MediaPipe Face Landmarker"), n_("Native 52 ARKit blendshapes + head pose (macOS/Windows/Linux)")),
    ("mediapipe_mesh", n_("MediaPipe FaceMesh + OpenCV"), n_("468-landmark webcam tracker (macOS/Windows/Linux)")),
    ("openseeface", n_("OpenSeeFace (Local Webcam)"), n_("CPU ONNX tracker launched locally on loopback")),
    ("apple_vision", n_("System Vision Backend"), n_("Platform-native facial vision backend when available")),
    ("vmc", n_("VMC / OSC (:39539)"), n_("XR Animator, VSeeFace, Warudo, Waidayo, SlimeVR (face + full body)")),
    ("rokoko", n_("Rokoko Studio Live (:14043)"), n_("Rokoko Vision webcam AI MoCap, Smartsuit & Smartgloves")),
    ("livelink", n_("Live Link Face (:11111)"), n_("Epic Games iOS ARKit face capture (LAN)")),
    ("ifacialmocap", n_("iFacialMocap / MeowFace (:49983)"), n_("iOS iFacialMocap & Android MeowFace ARKit (LAN)")),
    ("openseeface_udp", n_("OpenSeeFace UDP (:11573)"), n_("Listen for local OpenSeeFace UDP packets")),
)
VRMA_ACTION_MODE_ITEMS = (
    ("STASH", n_("Stash Previous in NLA"), n_("Preserve existing Action in an NLA track before activating imported clip")),
    ("REPLACE", n_("Replace Active Action"), n_("Assign imported clip directly as the active Action")),
    ("NEW_LAYER", n_("Add Action Layer"), n_("Add imported clip as a new Blender 5.3 Action layer when possible")),
)
STREAM_PORTS = {"vmc": 39539, "rokoko": 14043, "livelink": 11111, "ifacialmocap": 49983, "openseeface_udp": 11573}
LAN_STREAM_SOURCES = frozenset({"livelink", "ifacialmocap"})
WEBCAM_SOURCES = frozenset({"auto", "mediapipe_tasks", "mediapipe_mesh", "openseeface", "apple_vision"})


class ANGELO_OT_import_vrm(_Operator, ImportHelper):
    bl_idname = "angelo.import_vrm"
    bl_label = "Import VRM (.vrm)"
    bl_description = "Import a VRM 1.0 or 0.x avatar with humanoid bones, expressions, MToon and SpringBones"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".vrm"
    filter_glob: _Props.StringProperty(default="*.vrm", options={"HIDDEN"})
    build_mtoon_shaders: _Props.BoolProperty(
        name="Build MToon Viewport Shaders",
        default=True,
        description="Rebuild imported MToon materials as live EEVEE NPR + Cycles Toon viewport shaders",
    )

    def execute(self, context):
        from . import vrm_sandbox
        from .ui_text import rpt_
        try:
            res = vrm_sandbox.import_vrm_file(
                self.filepath, context=context, build_mtoon_shaders=bool(self.build_mtoon_shaders),
            )
            warns = res.get("warnings") or ()
            if warns:
                self.report({"WARNING"}, rpt_(
                    "Imported VRM {version} ({target}) with {n} warnings",
                    version=res["vrm"]["spec_version"], target=res["armature"] or "mesh", n=len(warns),
                ))
            else:
                self.report({"INFO"}, rpt_("Imported VRM {version} ({target})",
                                           version=res["vrm"]["spec_version"], target=res["armature"] or "mesh"))
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, rpt_("VRM import failed: {error}", error=exc))
            return {"CANCELLED"}


class ANGELO_OT_import_vrma(_Operator, ImportHelper):
    bl_idname = "angelo.import_vrma"
    bl_label = "Import VRM Animation (.vrma)"
    bl_description = "Import a VRM 1.0 Animation (.vrma) clip onto the active humanoid armature or a new VRM Humanoid"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".vrma"
    filter_glob: _Props.StringProperty(default="*.vrma", options={"HIDDEN"})
    frame_start: _Props.IntProperty(name="Start Frame", default=1)
    create_armature_if_missing: _Props.BoolProperty(
        name="Create Armature If Missing",
        default=True,
        description="Create a canonical 55-bone VRM Humanoid armature when no armature exists in the scene",
    )
    apply_expressions: _Props.BoolProperty(
        name="Import Expression Tracks",
        default=True,
        description="Key VRM expression tracks onto matching face shape keys",
    )
    apply_look_at: _Props.BoolProperty(
        name="Import LookAt Gaze",
        default=True,
        description="Retarget VRMA lookAt rotation tracks onto leftEye and rightEye bones",
    )
    action_mode: _Props.EnumProperty(
        name="Action Mode",
        items=VRMA_ACTION_MODE_ITEMS,
        default="STASH",
        description="How to apply the imported clip relative to any existing Action on the armature",
    )
    update_frame_range: _Props.BoolProperty(
        name="Set Scene Frame Range",
        default=True,
        description="Update scene start and end frames to fit the imported animation",
    )

    def invoke(self, context, event):
        if getattr(context, "scene", None) is not None:
            self.frame_start = context.scene.frame_start
        return super().invoke(context, event)

    def execute(self, context):
        from . import vrm_vrma_import
        from .ui_text import rpt_
        try:
            res = vrm_vrma_import.import_vrma_file(
                self.filepath,
                context=context,
                frame_start=self.frame_start,
                create_armature_if_missing=bool(self.create_armature_if_missing),
                apply_expressions=bool(self.apply_expressions),
                apply_look_at=bool(self.apply_look_at),
                update_frame_range=bool(self.update_frame_range),
                action_mode=str(self.action_mode),
            )
            self.report({"INFO"}, rpt_(
                "Imported VRMA ({action}) onto {arm}: {bones} bones, {exprs} expressions",
                action=res["action"], arm=res["armature"],
                bones=res["bones_keyed"], exprs=res["expressions_keyed"],
            ))
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, rpt_("VRMA import failed: {error}", error=exc))
            return {"CANCELLED"}


class ANGELO_OT_vrm_sandbox_toggle(_Operator):
    bl_idname = "angelo.vrm_sandbox_toggle"
    bl_label = "Toggle VTuber Sandbox Preview"
    bl_description = "Start, switch, or stop live VRM 1.0 expressions, SpringBone physics, and cross-platform MoCap"
    bl_options = {"REGISTER"}
    use_webcam: _Props.BoolProperty(name="Enable Webcam MoCap", default=False, options={"SKIP_SAVE"})
    mocap_source: _Props.EnumProperty(name="MoCap Source", items=MOCAP_SOURCE_ITEMS, default="none", options={"SKIP_SAVE"})
    stop_only: _Props.BoolProperty(name="Stop Sandbox", default=False, options={"SKIP_SAVE"})

    def consent_target(self, _context):
        return f"vrm_sandbox:{getattr(self, 'mocap_source', 'none')}"  # i18n: internal grant consent id

    def execute(self, context):
        from . import face_rig_stream, face_webcam_mocap, vrm_export, vrm_sandbox
        src = str(getattr(self, "mocap_source", "none") or "none")
        if src == "none" and self.use_webcam:
            src = "auto"
        st = vrm_sandbox.sandbox_status()
        if self.stop_only or (st["active"] and src == st["source"]):
            vrm_sandbox.stop_vtuber_sandbox()
            self.report({"INFO"}, rpt_("Stopped VTuber Sandbox preview."))
            return {"FINISHED"}
        arm = vrm_export.find_target_armature(context)
        if arm is None:
            self.report({"ERROR"}, rpt_("Select a VRM humanoid armature first."))
            return {"CANCELLED"}
        cam, rec = None, None
        if src in STREAM_PORTS:
            bind_host = "0.0.0.0" if src in LAN_STREAM_SOURCES else "127.0.0.1"
            rec = face_rig_stream.Receiver(port=STREAM_PORTS[src], host=bind_host)
            try:
                rec.start()
            except OSError as exc:
                self.report({"ERROR"}, rpt_("Could not open MoCap UDP port {port}: {err}", port=STREAM_PORTS[src], err=str(exc)))
                return {"CANCELLED"}
        elif src in WEBCAM_SOURCES:
            cam = face_webcam_mocap.start_webcam_capture(backend=src)
            if cam is None:
                err = face_webcam_mocap.last_start_error() or iface_("backend unavailable")
                self.report({"ERROR"}, rpt_("Webcam MoCap failed to start: {err}", err=err))
                return {"CANCELLED"}
        vrm_sandbox.start_vtuber_sandbox(arm.name, receiver=rec, webcam=cam, source=src)
        if rec:
            self.report({"INFO"}, rpt_("Started VTuber Sandbox on '{name}' ({host}:{port}).", name=arm.name, host=rec.host, port=rec.port))
        elif cam:
            self.report({"INFO"}, rpt_("Started VTuber Sandbox on '{name}' ({backend}).", name=arm.name, backend=cam.active_backend))
        else:
            self.report({"INFO"}, rpt_("Started VTuber Sandbox preview on '{name}'.", name=arm.name))
        return {"FINISHED"}


class ANGELO_OT_face_audio_lipsync(_Operator, ImportHelper):
    bl_idname = "angelo.face_audio_lipsync"
    bl_label = "Audio to Lip-Sync (ARKit-52)"
    bl_description = "Generate multilingual ARKit-52 lip-sync keyframes from a WAV file or VSE audio strip"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".wav"
    filter_glob: _Props.StringProperty(default="*.wav", options={"HIDDEN"})
    language: _Props.StringProperty(name="Language", default="auto")
    strength: _Props.FloatProperty(name="Strength", default=1.0, min=0.1, max=2.5)
    start_frame: _Props.IntProperty(name="Start Frame", default=1)

    def execute(self, context):
        from .ui_text import rpt_
        obj = context.active_object
        if obj is None or obj.type != "MESH" or obj.data.shape_keys is None:
            self.report({"ERROR"}, rpt_("Select a face mesh with ARKit shape keys first."))
            return {"CANCELLED"}
        try:
            res = lipsync.apply_audio_lipsync(
                context.scene, obj, self.filepath or None,
                start_frame=self.start_frame, language=self.language, strength=self.strength,
            )
            self.report({"INFO"}, rpt_("Keyed {count} lip-sync curves ({duration}s).",
                                       count=res["shapes_keyed"], duration=res["duration_s"]))
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, rpt_("Audio lip-sync failed: {error}", error=exc))
            return {"CANCELLED"}


grant_guard.guard(ANGELO_OT_vrm_sandbox_toggle)
SANDBOX_CLASSES = (
    ANGELO_OT_import_vrm,
    ANGELO_OT_import_vrma,
    ANGELO_OT_vrm_sandbox_toggle,
    ANGELO_OT_face_audio_lipsync,
) if bpy is not None else ()
