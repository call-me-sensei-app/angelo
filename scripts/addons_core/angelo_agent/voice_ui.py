# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform Voice & Non-Blocking Dictation UI (macOS, Windows, Linux).

Probes microphones and dictation engines once on dialog invoke (never inside 60 Hz draw),
targets only the initiating chat composer when inserting dictated text, and runs dictation
capture + transcription in a cancellable background modal session so Blender never freezes.
"""

import threading
import bpy
from bpy.props import IntProperty, StringProperty
from bpy.types import Operator

EnumProperty = getattr(bpy.props, "EnumProperty", lambda **_kw: None)

from . import document_scene, input_policy, voice, voice_backends
from .display_text import shown
from .ui_text import iface_, n_, rpt_

_AUDIO_BACKEND_ITEMS = (
    ("auto", n_("Auto"), n_("Use the best available OS audio backend")),
    ("ffmpeg", n_("FFmpeg OS Audio"), n_("Use installed ffmpeg and ffplay across macOS, Windows, and Linux")),
    ("sounddevice", n_("PortAudio (sounddevice)"), n_("Use optional sounddevice package (native WASAPI / CoreAudio / PipeWire)")),
)

_DICTATION_ENGINE_ITEMS = (
    ("auto", n_("Auto"), n_("Choose the best available on-device dictation engine")),
    ("os_native", n_("OS Native Speech"), n_("Bundled Angelo dictation helper (Apple Speech / Windows SAPI / Linux)")),
    ("whisper_cpp", n_("whisper.cpp"), n_("Local offline whisper-cli with a GGML/GGUF model")),
    ("faster_whisper", n_("faster-whisper"), n_("Local CTranslate2 Whisper transcription")),
    ("vosk_sherpa", n_("Vosk"), n_("Lightweight offline CPU speech recognition with a local model folder")),
)

_cached_mic_items = [("__default__", n_("OS Default Microphone"), n_("Use the operating system's default input device"))]
_cached_engine_probe = None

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


def _refresh_mic_items(backend="auto"):
    global _cached_mic_items
    items = [("__default__", iface_("OS Default Microphone"), iface_("Use the first available input device"))]
    seen = {"__default__"}
    for dev in voice_backends.list_microphones(backend=backend):
        did = str(dev.get("id") or "").strip()
        name = str(dev.get("name") or did).strip()
        if did and did not in seen:
            seen.add(did)
            items.append((did, name[:64], name))
    items.append(("__custom__", iface_("Custom device..."), iface_("Enter a manual OS microphone index or device name")))
    _cached_mic_items = items


def _mic_enum_items(_self, _context):
    return _cached_mic_items


def enabled(preferences):
    return bool(getattr(preferences, "experimental_voice", False))


def dictation_summary(platform=None, binary=None, environ=None, cloud_stt_configured=False):
    info = voice.dictation_backend(
        platform=platform, binary=binary, environ=environ, cloud_stt_configured=cloud_stt_configured,
    )
    return iface_(info["label"]), iface_(info["status"])


def mic_visible(controller):
    from . import ui
    return voice.control_visible(controller, enabled(ui.preferences()))


def _resolve_chosen_mic(op):
    choice = str(getattr(op, "microphone_choice", "__default__") or "__default__")
    manual = str(getattr(op, "microphone", "") or "").strip()
    if choice == "__custom__" and manual:
        return manual
    if choice not in {"__default__", "__custom__"}:
        return choice
    return manual or voice_backends.default_microphone_device()


class ANGELO_OT_voice(Operator):
    bl_idname = "angelo.voice"
    bl_label = "Voice · Experimental"
    bl_description = "Opt-in cross-platform microphone and speaker relay through the selected native Codex account"
    audio_backend: EnumProperty(name="Audio Backend", items=_AUDIO_BACKEND_ITEMS, default="auto")
    microphone_choice: EnumProperty(name="Microphone", items=_mic_enum_items)
    microphone: StringProperty(name="Custom Microphone", default="", description="Optional manual OS audio-device index or name")

    def consent_target(self, context):
        return None

    def invoke(self, context, event):
        from . import ui
        controller = ui.get_controller()
        if controller.voice or controller.status == "Starting voice":  # i18n: internal controller state sentinel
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
        voice.refresh_availability()
        unavailable = voice.availability(backend=getattr(self, "audio_backend", "auto") or "auto")
        if unavailable:
            self.report({'ERROR'}, shown(unavailable))
            return {'CANCELLED'}
        _refresh_mic_items(getattr(self, "audio_backend", "auto") or "auto")
        return context.window_manager.invoke_props_dialog(self, width=480, confirm_text=iface_("Start voice"))

    def draw(self, context):
        layout = self.layout
        layout.label(text=iface_(VOICE_INTRO), translate=False)
        layout.label(text=iface_(VOICE_STREAM), translate=False)
        layout.label(text=iface_(VOICE_LOCAL), translate=False)
        layout.label(text=iface_(VOICE_HEADPHONES), translate=False)
        layout.label(text=iface_(VOICE_BILLING), translate=False)
        layout.separator()
        layout.prop(self, "audio_backend")
        layout.prop(self, "microphone_choice")
        if getattr(self, "microphone_choice", "__default__") == "__custom__":
            layout.prop(self, "microphone")
        layout.label(text=iface_("{hint}", hint=voice_backends.microphone_hint()), translate=False)

    def execute(self, context):
        try:
            from . import edit_tool_hold, ui, worker_routing
            if edit_tool_hold.running():
                self.report({'INFO'}, rpt_("Finish the tool you are using, then start voice"))
                return {'CANCELLED'}
            ui.prepare_controller()
            controller = ui.get_controller()
            document_scene.refuse(controller)
            turn = worker_routing.prepare_turn(controller, ui.main_window(), "", fresh_context=True)
            mic = _resolve_chosen_mic(self)
            backend = getattr(self, "audio_backend", "auto") or "auto"
            controller.start_voice(turn.observation, mic, recovery_evidence=turn.recovery_evidence, backend=backend)
            turn.commit()
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


def _find_target_console_area(context, preferred_area=None):
    """Return ONLY the initiating Angelo chat console area (never broadcast to other windows)."""
    if preferred_area is not None:
        space = getattr(getattr(preferred_area, "spaces", None), "active", None)
        if space is not None and getattr(space, "type", "") == "CONSOLE":
            if getattr(space, "language", "") == "angelo" or getattr(space, "is_coding_agent", False):
                return preferred_area
    ctx_area = getattr(context, "area", None)
    if ctx_area is not None:
        space = getattr(getattr(ctx_area, "spaces", None), "active", None)
        if space is not None and getattr(space, "type", "") == "CONSOLE":
            if getattr(space, "language", "") == "angelo" or getattr(space, "is_coding_agent", False):
                return ctx_area
    from . import live_windows
    win = getattr(context, "window", None)
    for area in (live_windows.areas(win) if win is not None else ()):
        space = getattr(getattr(area, "spaces", None), "active", None)
        if space is not None and getattr(space, "type", "") == "CONSOLE":
            if getattr(space, "language", "") == "angelo" or getattr(space, "is_coding_agent", False):
                return area
    return None


def _insert_dictated_text(context, text, *, target_area=None):
    """Append dictated text ONLY into the initiating Angelo chat composer draft."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return False
    try:
        from . import editor_types, ui
        area = _find_target_console_area(context, preferred_area=target_area)
        inserted = False
        if area is not None:
            space = area.spaces.active
            cur_text, _caret = editor_types.read_chat_draft(space) or ("", 0)
            merged = (cur_text.rstrip() + " " + cleaned) if cur_text.strip() else cleaned
            editor_types.write_chat_draft(space, (merged, len(merged)))
            area.tag_redraw()
            inserted = True
        controller = editor_types.open_chat(ui)
        if controller is not None and isinstance(getattr(controller, "state", None), dict):
            sid = controller.state.get("id")
            if sid:
                if not inserted:
                    prev_text, _prev_caret = ui._drafts.get(sid, ("", 0))
                    merged = (prev_text.rstrip() + " " + cleaned) if prev_text.strip() else cleaned
                    ui._drafts[sid] = (merged, len(merged))
                    inserted = True
                else:
                    ui.remember_draft(controller)
        return inserted
    except Exception:  # noqa: BLE001
        return False


def _run_dictation_job(chosen_engine, *, locale, model_path, max_seconds, mic, stop_event, cancel_event):
    """Execute one dictation run off the UI thread; returns ``(ok, text_or_error, kind)``."""
    engine = chosen_engine
    if engine == "auto":
        engine = voice_backends.probe_dictation_engines()["preferred"]
    if engine == "os_native":
        info = voice.dictation_backend()
        if info["mode"] not in voice.ON_DEVICE_HELPER_MODES or not info["helper_path"]:
            return False, iface_(info["status"]), "info"
        probe = voice.probe_dictation_helper(info["helper_path"], locale=locale)
        verdict = voice.evaluate_dictation_probe(probe)
        # Do not dead-end macOS first-run permission ("not_determined"); let capture trigger the OS prompt.
        if verdict["status"] == "permission_required" and verdict.get("authorization") != "not_determined":
            return False, rpt_(DICTATION_PERMISSION_REQUIRED, authorization=verdict["authorization"]), "error"
        if verdict["status"] not in {"ready", "permission_required"}:
            reason = verdict.get("reason")
            msg = (rpt_(reason, **verdict.get("reason_fields", {})) if reason
                   else rpt_(DICTATION_UNAVAILABLE, locale=verdict["locale"] or locale or "default"))
            return False, msg, "error"
        text = voice.run_dictation_capture(info["helper_path"], locale=locale, max_seconds=max_seconds)
        return True, text, "ok"
    text = voice_backends.run_dictation_with_engine(
        engine, locale=locale, model_path=model_path, max_seconds=max_seconds,
        device=mic, stop_event=stop_event, cancel_event=cancel_event,
    )
    return True, text, "ok"


class ANGELO_OT_voice_dictate(Operator):
    bl_idname = "angelo.voice_dictate"
    bl_label = "Voice Dictation"
    bl_description = "Run on-device speech dictation (OS Native, whisper.cpp, faster-whisper, or Vosk)"
    bl_options = set(input_policy.modal_options("angelo.voice_dictate"))
    engine: EnumProperty(name="Dictation Engine", items=_DICTATION_ENGINE_ITEMS, default="auto")
    microphone_choice: EnumProperty(name="Microphone", items=_mic_enum_items)
    locale: StringProperty(name="Locale", default="", description="Optional BCP-47 speech recognition locale")
    model_path: StringProperty(name="Model Path", default="", description="Local model file/folder for whisper.cpp, faster-whisper, or Vosk")
    max_seconds: IntProperty(name="Max Seconds", default=30, min=1, max=300, description="Maximum recording duration in seconds")

    def consent_target(self, context):
        return None

    def invoke(self, context, event):
        global _cached_engine_probe
        _cached_engine_probe = voice_backends.probe_dictation_engines()
        _refresh_mic_items("auto")
        self._target_area = getattr(context, "area", None)
        return context.window_manager.invoke_props_dialog(self, width=520, confirm_text=iface_("Start Dictation"))

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "engine")
        layout.prop(self, "microphone_choice")
        probe = _cached_engine_probe or {"engines": ()}
        if probe.get("engines"):
            box = layout.box()
            for eng in probe["engines"]:
                mark = 'CHECKMARK' if eng["available"] else 'RADIOBUT_OFF'
                box.label(
                    text=iface_("{name}: {detail}", name=eng["label"], detail=eng["detail"]),
                    icon=mark, translate=False,
                )
        layout.prop(self, "locale")
        if self.engine in {"whisper_cpp", "faster_whisper", "vosk_sherpa"}:
            layout.prop(self, "model_path")
        layout.prop(self, "max_seconds")
        layout.label(text=iface_("Press SPACE or ENTER while listening to finish early, or ESC to cancel."),
                     icon='INFO', translate=False)

    def _finish_result(self, context, ok, payload, kind):
        if kind == "cancelled":
            self.report({'INFO'}, rpt_("Dictation cancelled."))
            return {'CANCELLED'}
        if not ok:
            self.report({'INFO'} if kind == "info" else {'ERROR'}, payload)
            return {'FINISHED'} if kind == "info" else {'CANCELLED'}
        if not payload:
            self.report({'WARNING'}, rpt_(DICTATION_NO_SPEECH))
            return {'CANCELLED'}
        inserted = _insert_dictated_text(context, payload, target_area=getattr(self, "_target_area", None))
        self.report({'INFO'}, rpt_(DICTATION_INSERTED if inserted else DICTATION_CAPTURED, text=payload))
        return {'FINISHED'}

    def execute(self, context):
        from . import managed_policy
        policy = managed_policy.current()
        if not policy.allow_voice:
            self.report({'ERROR'}, shown(managed_policy.off_reason(policy, "allow_voice", managed_policy.VOICE_OFF)))
            return {'CANCELLED'}
        chosen = (getattr(self, "engine", None) or "auto").strip().lower()
        loc = (self.locale or "").strip() or None
        model = (getattr(self, "model_path", "") or "").strip() or None
        secs = int(self.max_seconds)
        mic = _resolve_chosen_mic(self)
        wm = getattr(context, "window_manager", None)
        win = getattr(context, "window", None)
        # Interactive UI session: run non-blocking modal worker with SPACE/ENTER stop & ESC cancel.
        if wm is not None and win is not None and hasattr(wm, "modal_handler_add") and not getattr(bpy.app, "background", False):
            self._stop_ev = threading.Event()
            self._cancel_ev = threading.Event()
            self._done_ev = threading.Event()
            self._result = (False, "", "cancelled")

            def _worker():
                try:
                    self._result = _run_dictation_job(
                        chosen, locale=loc, model_path=model, max_seconds=secs, mic=mic,
                        stop_event=self._stop_ev, cancel_event=self._cancel_ev,
                    )
                except Exception as error:  # noqa: BLE001
                    self._result = (False, rpt_(DICTATION_CAPTURE_FAILED, detail=str(error)), "error")
                finally:
                    self._done_ev.set()

            self._thread = threading.Thread(target=_worker, daemon=True, name="AngeloDictation")
            self._thread.start()
            self._timer = wm.event_timer_add(0.1, window=win)
            wm.modal_handler_add(self)
            area = getattr(context, "area", None)
            if area is not None and hasattr(area, "header_text_set"):
                area.header_text_set(iface_("Listening... Press SPACE/ENTER to transcribe, ESC to cancel"))
            return {'RUNNING_MODAL'}
        try:
            ok, payload, kind = _run_dictation_job(
                chosen, locale=loc, model_path=model, max_seconds=secs, mic=mic,
                stop_event=None, cancel_event=None,
            )
        except Exception as error:  # noqa: BLE001
            ok, payload, kind = False, rpt_(DICTATION_CAPTURE_FAILED, detail=str(error)), "error"
        return self._finish_result(context, ok, payload, kind)

    def modal(self, context, event):
        if self._done_ev.is_set():
            wm = getattr(context, "window_manager", None)
            if wm is not None and getattr(self, "_timer", None) is not None:
                wm.event_timer_remove(self._timer)
                self._timer = None
            area = getattr(context, "area", None)
            if area is not None and hasattr(area, "header_text_set"):
                area.header_text_set(None)
            if self._cancel_ev.is_set():
                return self._finish_result(context, False, "", "cancelled")
            ok, payload, kind = self._result
            return self._finish_result(context, ok, payload, kind)
        if input_policy.overlay_passes(event, context.window_manager):
            return {'PASS_THROUGH'}
        if event.type == 'ESC' and event.value == 'PRESS':
            self._cancel_ev.set()
            self._stop_ev.set()
        elif event.type in {'SPACE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            self._stop_ev.set()
            area = getattr(context, "area", None)
            if area is not None and hasattr(area, "header_text_set"):
                area.header_text_set(iface_("Transcribing dictation..."))
        return {'PASS_THROUGH'}


def register():
    bpy.utils.register_class(ANGELO_OT_voice)
    bpy.utils.register_class(ANGELO_OT_voice_dictate)


def unregister():
    bpy.utils.unregister_class(ANGELO_OT_voice_dictate)
    bpy.utils.unregister_class(ANGELO_OT_voice)


from . import grant_guard as _grant_guard  # noqa: E402
_grant_guard.guard(ANGELO_OT_voice)
_grant_guard.guard(ANGELO_OT_voice_dictate)
