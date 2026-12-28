# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Human-triggered operator for creating single-use expiring external-app pairing codes.

Guarded by ``grant_guard.guard`` so agent scripts, add-ons, and keymap entries cannot mint pairing codes;
only the person's click in Angelo can invoke it. Keeps ``external_pairing.py`` pure standard library.
"""

import sys

import bpy
from bpy.props import EnumProperty, IntProperty, StringProperty
from bpy.types import Operator

from . import external_clients, external_pairing, grant_guard, state_paths
from .ui_text import rpt_


def _state():
    from . import ui
    return ui.state_directory()


def _python():
    return sys.executable


class ANGELO_OT_external_app_pair_code(Operator):
    bl_idname = "angelo.external_app_pair_code"
    bl_label = "Create External App Pairing Code"
    bl_description = "Mint a single-use expiring pairing code and copy its --pair command for an external AI app"
    bl_options = {'INTERNAL'}

    app: StringProperty(name="External App", default="codex", options={'SKIP_SAVE'})
    mode: EnumProperty(
        name="Initial Approval Floor",
        items=(
            ("ask", "Ask before changes", "Edits wait for your approval in Angelo"),
            ("read_only", "Read only", "Inspection only; edits are refused"),
        ),
        default="ask",
        options={'SKIP_SAVE'},
    )
    client: StringProperty(name="Client Label", default="", options={'SKIP_SAVE'})
    ttl_seconds: IntProperty(
        name="Expires In (Seconds)",
        default=external_pairing.DEFAULT_TTL_SECONDS,
        min=1,
        max=external_pairing.MAX_TTL_SECONDS,
        options={'SKIP_SAVE'},
    )

    def execute(self, context):
        if self.app not in external_pairing.APPS:
            self.report({'ERROR'}, rpt_("Unknown external AI app."))
            return {'CANCELLED'}
        state = _state()
        try:
            created = external_pairing.create_pairing_code(
                state, self.app, ttl_seconds=int(self.ttl_seconds), mode=self.mode, client=self.client or None,
            )
        except grant_guard.Refused:
            self.report({'ERROR'}, rpt_(grant_guard.SCRIPT_RUNS))
            return {'CANCELLED'}
        except (external_pairing.PairingError, ValueError, OSError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}

        try:
            server_name = state_paths.resolve_server_name()
        except ValueError:
            server_name = state_paths.DEFAULT_SERVER
        use_server = (
            server_name if server_name != state_paths.DEFAULT_SERVER
            and state_paths.same_place(state, state_paths.resolve_state_directory(None, server_name=server_name))
            else None
        )
        command = external_pairing.pair_command(
            created["code"], self.app, python=_python(), client=created["client"],
            state_dir=state, server_name=use_server,
        )
        if getattr(context, "window_manager", None) is not None:
            context.window_manager.clipboard = command
        app_name = external_clients.APP_NAMES.get(self.app, self.app)
        self.report(
            {'INFO'},
            rpt_(
                "Pairing code for {app} copied ({code}, expires in {seconds}s, mode: {mode}).",
                app=app_name,
                code=created["code"],
                seconds=int(created["ttl_seconds"]),
                mode=created["approval"],
            ),
        )
        return {'FINISHED'}


CLASSES = (ANGELO_OT_external_app_pair_code,)
grant_guard.guard(ANGELO_OT_external_app_pair_code)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
