# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Connect locally installed ACP coding-agent harnesses to Angelo chat. No credentials enter the form."""

import threading

import bpy
from bpy.props import StringProperty
from bpy.types import Operator

from . import acp_harness_specs as specs
from . import acp_harness_ui_text as ui_text
from . import grant_guard
from .ui_text import iface_, rpt_


def draw_connect_buttons(layout):
    for h_mode in specs.HARNESS_MODES:
        layout.operator("angelo.connect_acp_harness",
                        text=iface_(ui_text.CONNECT_LABELS[h_mode]), translate=False).mode = h_mode


def choose_paths(cli_runtime, prefs):
    cli_runtime.choose(
        prefs.codex_path if prefs else "", prefs.claude_path if prefs else "", getattr(prefs, "opencode_path", ""),
        dsh=getattr(prefs, "deepseek_harness_path", ""), qwen=getattr(prefs, "qwen_code_path", ""),
        mcode=getattr(prefs, "minimax_code_path", ""), kimi=getattr(prefs, "kimi_code_path", ""),
    )


class ANGELO_OT_connect_acp_harness(Operator):
    bl_idname = "angelo.connect_acp_harness"
    bl_label = "Connect Local CLI Harness"
    bl_description = "Use your locally configured coding-agent CLI in Angelo chat"

    mode: StringProperty(name="Harness", default="deepseek_harness", options={'SKIP_SAVE'})
    executable: StringProperty(name="CLI executable", subtype='FILE_PATH', options={'SKIP_SAVE'})

    def _spec(self):
        return specs.spec_for(self.mode) if specs.is_harness_mode(self.mode) else None

    def consent_target(self, context):
        from . import ui
        spec = self._spec()
        if spec is None:
            return None
        record = next((r["id"] for r in ui.connections().records.values() if r["mode"] == self.mode), None)
        return (self.mode, record)

    def invoke(self, context, event):
        from . import ui
        spec = self._spec()
        if spec is None:
            return {'CANCELLED'}
        prefs = ui.preferences()
        self.executable = getattr(prefs, spec["pref_path"], "") if prefs else ""
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        layout = self.layout
        spec = self._spec()
        if spec is None:
            return
        layout.label(text=iface_(ui_text.SETUP_LINES[self.mode]), translate=False)
        layout.label(text=iface_("Leave the path empty to detect {name} automatically.", name=spec["name"]),
                     translate=False)
        layout.prop(self, "executable", text=iface_("{name} executable", name=spec["name"]), translate=False)
        layout.label(text=iface_("Choose the model and effort in chat. Provider charges may apply."), translate=False)
        layout.label(text=iface_("Your prompts and scene data go to {name} and the selected provider.",
                                 name=spec["name"]), translate=False)

    def execute(self, context):
        from . import ui
        spec = self._spec()
        if spec is None:
            return {'CANCELLED'}
        if refused := ui.report_refusal(self):
            return refused
        store = ui.connections()
        record = next((r for r in store.records.values() if r["mode"] == self.mode), None)
        if record and (ui.connection_in_use(record["id"]) or record["id"] in ui._authentication.running):
            self.report({'ERROR'}, rpt_("Wait for {name} to finish before changing this connection.", name=spec["name"]))
            return {'CANCELLED'}
        prefs = ui.preferences()
        setattr(prefs, spec["pref_path"], bpy.path.abspath(self.executable.strip()) if self.executable.strip() else "")
        try:
            record = record or store.add(spec["provider"], "LOCAL")
            identity = record["id"]
            for controller in ui._controllers.values():
                if controller.state.get("connection_id") == identity and controller.provider:
                    threading.Thread(target=controller.provider.close, daemon=True).start()
                    controller.provider, controller.models = None, []
            ui.catalogs().invalidate(identity)
            ui._authentication.start(self.mode, ui.connection_settings(self.mode, record=record),
                                     ui.state_directory(), identity=identity)
        except (RuntimeError, ValueError, OSError) as error:
            self.report({'ERROR'}, ui.error_message(error))
            return {'CANCELLED'}
        ui.preferences_ui.redraw()
        return {'FINISHED'}


grant_guard.guard(ANGELO_OT_connect_acp_harness)
