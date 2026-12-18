# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Connect an existing OpenCode profile to Angelo's chat. No credentials enter the form."""

import threading

import bpy
from bpy.props import StringProperty
from bpy.types import Operator

from . import grant_guard
from .ui_text import rpt_


class ANGELO_OT_connect_opencode(Operator):
    bl_idname = "angelo.connect_opencode"
    bl_label = "Connect OpenCode"
    bl_description = "Use your locally configured OpenCode providers in Angelo chat"

    executable: StringProperty(name="OpenCode executable", subtype='FILE_PATH', options={'SKIP_SAVE'})
    agent: StringProperty(name="OpenCode agent", options={'SKIP_SAVE'})

    def consent_target(self, context):
        from . import ui
        return next((r["id"] for r in ui.connections().records.values() if r["mode"] == "opencode"), None)

    def invoke(self, context, event):
        from . import ui
        prefs = ui.preferences()
        self.executable, self.agent = prefs.opencode_path, prefs.opencode_agent
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Install OpenCode and sign in with opencode auth login.")
        layout.label(text="Leave the path empty to detect OpenCode automatically.")
        layout.prop(self, "executable")
        layout.prop(self, "agent")
        layout.label(text="Use build, plan or an agent ID from your OpenCode profile.")
        layout.label(text="Choose the provider and model in chat. Provider charges may apply.")
        layout.label(text="Your prompts and scene data go to OpenCode and the selected provider.")

    def execute(self, context):
        from . import ui
        if refused := ui.report_refusal(self):
            return refused
        store = ui.connections()
        record = next((r for r in store.records.values() if r["mode"] == "opencode"), None)
        if record and (ui.connection_in_use(record["id"]) or record["id"] in ui._authentication.running):
            self.report({'ERROR'}, rpt_("Wait for OpenCode to finish before changing this connection."))
            return {'CANCELLED'}
        prefs = ui.preferences()
        prefs.opencode_path = bpy.path.abspath(self.executable.strip()) if self.executable.strip() else ""
        prefs.opencode_agent = self.agent.strip() or "build"
        try:
            record = record or store.add("OPENCODE", "LOCAL")
            identity = record["id"]
            for controller in ui._controllers.values():
                if controller.state.get("connection_id") == identity and controller.provider:
                    threading.Thread(target=controller.provider.close, daemon=True).start()
                    controller.provider, controller.models = None, []
            ui.catalogs().invalidate(identity)
            ui._authentication.start("opencode", ui.connection_settings("opencode", record=record),
                                     ui.state_directory(), identity=identity)
        except (RuntimeError, ValueError, OSError) as error:
            self.report({'ERROR'}, ui.error_message(error))
            return {'CANCELLED'}
        ui.preferences_ui.redraw()
        return {'FINISHED'}


grant_guard.guard(ANGELO_OT_connect_opencode)
