# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat's voice control, hidden at 1.0 unless the person opts in.

Until voice can be properly tested, the
microphone is hidden everywhere by default, behind the off-by-default
Experimental voice preference. Even when it is on, the control shows only where
voice can work (``first_run.voice_supported``). The relay itself is unchanged
in ``voice.py``.
"""

import bpy
from bpy.props import IntProperty, StringProperty
from bpy.types import Operator

from . import document_scene, voice
from .display_text import shown
from .ui_text import iface_, n_, rpt_

DICTATION_HEADING = n_("Voice Dictation")
DICTATION_READY_ON_DEVICE = n_("On-device offline Speech helper detected and ready ({locale}).")
DICTATION_PROBE_FAILED = n_("Could not check the offline dictation helper: {detail}")
DICTATION_PERMISSION_REQUIRED = n_("Speech Recognition & Microphone permission is required ({authorization}). Enable access in system Privacy settings.")
DICTATION_UNAVAILABLE = n_("On-device offline Speech dictation is unavailable ({locale}).")
DICTATION_CAPTURE_FAILED = n_("Dictation failed: {detail}")
DICTATION_NO_SPEECH = n_("No speech was detected during dictation.")
DICTATION_CAPTURED = n_("Dictated: {text}")
DICTATION_INSERTED = n_("Inserted dictated text into chat: {text}")
VOICE_INTRO = n_("Experimental native Codex voice connection.")
VOICE_STREAM = n_("Your microphone streams to your selected provider while active.")
VOICE_LOCAL = n_("No audio is saved locally. Stop turns the microphone off.")
VOICE_HEADPHONES = n_("Use headphones: echo cancellation is not implemented yet.")
VOICE_BILLING = n_("Provider voice access, limits and charges apply; no API fallback.")
VOICE_MIC_HINT = n_("0 is AVFoundation's first microphone; use another index/name if needed.")


def enabled(preferences):
    return bool(getattr(preferences, "experimental_voice", False))


def dictation_summary(platform=None, binary=None, environ=None, cloud_stt_configured=False):
    """Return translated ``(label, status)`` strings describing dictation on the current OS."""
    info = voice.dictation_backend(
        platform=platform, binary=binary, environ=environ, cloud_stt_configured=cloud_stt_configured,
    )
    return iface_(info["label"]), iface_(info["status"])


def mic_visible(controller):
    """Drawn by the chat composer; reads only cached state."""
    from . import ui
    return voice.control_visible(controller, enabled(ui.preferences()))


class ANGELO_OT_voice(Operator):
    bl_idname = "angelo.voice"
    bl_label = "Voice · Experimental"
    bl_description = "Opt-in microphone and speaker relay through the selected native Codex account. Requires runtime access; no API billing fallback"
    microphone: StringProperty(name="Microphone", default="0", description="macOS AVFoundation audio-device index or name", options={'SKIP_SAVE'})

    def consent_target(self, context):
        """Nothing beyond the chat and its scene, which ``dialog_target`` binds already."""
        return None

    def invoke(self, context, event):
        from . import ui
        controller = ui.get_controller()
        if controller.voice or controller.status == "Starting voice":
            controller.stop()
            return {'FINISHED'}
        if controller.busy:
            self.report({'INFO'}, rpt_("Stop the current turn before starting voice"))
            return {'CANCELLED'}
        if not enabled(ui.preferences()):
            self.report({'INFO'}, rpt_("Voice is off. Turn on Experimental voice in the Angelo add-on preferences"))
            return {'CANCELLED'}
        if not ui.connection_available():
            self.report({'INFO'}, rpt_("Connect a ChatGPT account in the chat to use voice"))
            return {'CANCELLED'}
        if not controller.selection_provider.startswith("codex_"):
            self.report({'INFO'}, rpt_("Claude Code doesn't expose Codex realtime voice. Choose a Codex connection for this feature."))
            return {'CANCELLED'}
        from .voice import availability
        unavailable = availability()
        if unavailable:
            self.report({'ERROR'}, shown(unavailable))
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=480, confirm_text=iface_("Start voice"))

    def draw(self, context):
        layout = self.layout
        layout.label(text=iface_(VOICE_INTRO), translate=False)
        layout.label(text=iface_(VOICE_STREAM), translate=False)
        layout.label(text=iface_(VOICE_LOCAL), translate=False)
        layout.label(text=iface_(VOICE_HEADPHONES), translate=False)
        layout.label(text=iface_(VOICE_BILLING), translate=False)
        label, status = dictation_summary()
        layout.separator()
        layout.label(text=label, translate=False)
        layout.label(text=status, translate=False)
        layout.prop(self, "microphone")
        layout.label(text=iface_(VOICE_MIC_HINT), translate=False)

    def execute(self, context):
        try:
            from . import edit_tool_hold, ui, worker_routing
            if edit_tool_hold.running():   # Its observation reads the scene under the person's tool (edit_tool_hold).
                self.report({'INFO'}, rpt_("Finish the tool you are using, then start voice"))
                return {'CANCELLED'}
            ui.prepare_controller()
            controller = ui.get_controller()
            document_scene.refuse(controller)   # Its scene not shown: no voice (R5-M-1 M-5).
            turn = worker_routing.prepare_turn(controller, ui.main_window(), "", fresh_context=True)   # Voice starts a fresh thread.
            controller.start_voice(turn.observation, self.microphone, recovery_evidence=turn.recovery_evidence)
            turn.commit()
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


def _insert_dictated_text(context, text):
    """Append dictated text into an open Angelo chat composer draft when available."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return False
    try:
        from . import editor_types, live_windows, ui
        wm = getattr(context, "window_manager", None) or getattr(bpy.context, "window_manager", None)
        inserted = False
        if wm is not None:
            for _win, area in live_windows.window_areas(wm):
                space = getattr(getattr(area, "spaces", None), "active", None)
                if space is None or getattr(space, "type", "") != "CONSOLE":
                    continue
                if getattr(space, "language", "") != "angelo" and not getattr(space, "is_coding_agent", False):
                    continue
                cur_text, _caret = editor_types.read_chat_draft(space) or ("", 0)
                merged = (cur_text.rstrip() + " " + cleaned) if cur_text.strip() else cleaned
                editor_types.write_chat_draft(space, (merged, len(merged)))
                area.tag_redraw()
                inserted = True
        controller = editor_types.open_chat(ui)
        if controller is not None and isinstance(getattr(controller, "state", None), dict):
            sid = controller.state.get("id")
            if sid:
                prev_text, _prev_caret = ui._drafts.get(sid, ("", 0))
                if not inserted:
                    merged = (prev_text.rstrip() + " " + cleaned) if prev_text.strip() else cleaned
                    ui._drafts[sid] = (merged, len(merged))
                    inserted = True
                else:
                    ui.remember_draft(controller)
        return inserted
    except Exception:  # noqa: BLE001
        return False


class ANGELO_OT_voice_dictate(Operator):
    bl_idname = "angelo.voice_dictate"
    bl_label = "Voice Dictation"
    bl_description = "Check and run on-device offline speech dictation (macOS, Windows, Linux) or view cloud STT fallback status"
    locale: StringProperty(name="Locale", default="", description="Optional BCP-47 speech recognition locale", options={'SKIP_SAVE'})
    max_seconds: IntProperty(name="Max Seconds", default=30, min=1, max=300, description="Maximum duration in seconds for one dictation capture", options={'SKIP_SAVE'})

    def consent_target(self, context):
        return None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=480, confirm_text=iface_(DICTATION_HEADING))

    def draw(self, context):
        layout = self.layout
        label, status = dictation_summary()
        layout.label(text=label, translate=False)
        layout.label(text=status, translate=False)
        if voice.dictate_helper_path():
            layout.prop(self, "locale")
            layout.prop(self, "max_seconds")

    def execute(self, context):
        from . import managed_policy
        policy = managed_policy.current()
        if not policy.allow_voice:
            self.report({'ERROR'}, shown(managed_policy.off_reason(policy, "allow_voice", managed_policy.VOICE_OFF)))
            return {'CANCELLED'}
        info = voice.dictation_backend()
        if info["mode"] in voice.ON_DEVICE_HELPER_MODES and info["helper_path"]:
            try:
                probe = voice.probe_dictation_helper(info["helper_path"], locale=self.locale or None)
            except Exception as error:
                self.report({'ERROR'}, rpt_(DICTATION_PROBE_FAILED, detail=str(error)))
                return {'CANCELLED'}
            verdict = voice.evaluate_dictation_probe(probe)
            if verdict["status"] == "permission_required":
                self.report({'ERROR'}, rpt_(DICTATION_PERMISSION_REQUIRED, authorization=verdict["authorization"]))
                return {'CANCELLED'}
            if verdict["status"] != "ready":
                reason = verdict.get("reason")
                if reason:
                    self.report({'ERROR'}, rpt_(reason, **verdict.get("reason_fields", {})))
                else:
                    self.report({'ERROR'}, rpt_(DICTATION_UNAVAILABLE, locale=verdict["locale"] or self.locale or "default"))
                return {'CANCELLED'}
            try:
                text = voice.run_dictation_capture(
                    info["helper_path"], locale=self.locale or None, max_seconds=int(self.max_seconds),
                )
            except Exception as error:
                self.report({'ERROR'}, rpt_(DICTATION_CAPTURE_FAILED, detail=str(error)))
                return {'CANCELLED'}
            if not text:
                self.report({'WARNING'}, rpt_(DICTATION_NO_SPEECH))
                return {'CANCELLED'}
            inserted = _insert_dictated_text(context, text)
            self.report({'INFO'}, rpt_(DICTATION_INSERTED if inserted else DICTATION_CAPTURED, text=text))
            return {'FINISHED'}
        self.report({'INFO'}, rpt_(info["status"]))
        return {'FINISHED'}


def register():
    bpy.utils.register_class(ANGELO_OT_voice)
    bpy.utils.register_class(ANGELO_OT_voice_dictate)


def unregister():
    bpy.utils.unregister_class(ANGELO_OT_voice_dictate)
    bpy.utils.unregister_class(ANGELO_OT_voice)


from . import grant_guard as _grant_guard  # noqa: E402  (the microphone to a provider: grant_operators.rst)
_grant_guard.guard(ANGELO_OT_voice)
_grant_guard.guard(ANGELO_OT_voice_dictate)
