# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The AI Providers page's "Your model servers" section (personal endpoints), and its operators.

Contract: doc/angelo/ai_providers.rst, "Personal model servers". Page model data
(``providers_page_layout``): one row per server the person added
(``personal_endpoint_ui``) with its address, agent runtime, models (each untested:
no Angelo model profile is claimed for a server's own model), status and last
Test connection, and two buttons: Test connection (``angelo.personal_endpoint_test``)
and Manage (``angelo.personal_endpoint``, the sheet ``personal_endpoint_sheet``,
which also removes it); the section's Add opens the same sheet empty. Shown only
while the policy allows personal connections. Strings are translated here.
"""

import bpy
from bpy.props import StringProperty
from bpy.types import Operator

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard.grant)
from . import endpoint_connections, personal_endpoint_ui as personal
from .display_text import Text, shown
from .ui_text import iface_, n_

TITLE = n_("Your model servers")
DESCRIPTION = n_("Models running on this computer or your own network, such as Ollama, LM Studio, vLLM or llama.cpp. "
                 "Angelo's agent talks to them directly: no account, and nothing leaves your network.")
EMPTY = n_("Run a model on your own computer, then add its server here.")
SECTION_ID = "personal_endpoints"   # The section's place on the page (``Plan.anchors``), the same in every language.
OPERATORS = {"personal_endpoint": ("personal_endpoint", 'INVOKE_DEFAULT', "endpoint"),
             "personal_endpoint_test": ("personal_endpoint_test", 'EXEC_DEFAULT', "endpoint")}


def section():
    """The section; while the policy doesn't allow personal connections, its locked form (``locked``)."""
    if not personal.allowed():
        return locked(personal.reason(None))
    rows = [_row(endpoint) for endpoint in personal.endpoints()]
    output = {"id": SECTION_ID, "title": iface_(TITLE), "description": iface_(DESCRIPTION), "rows": rows,
              "add": (iface_("Add"), "personal_endpoint", "")}
    if personal.left_out():
        output["description"] += " " + shown(Text(personal.LEFT_OUT, count=personal.left_out()))
    if not rows:
        output["empty"] = iface_(EMPTY)
    return output


def locked(reason):
    """The section while a policy keeps personal connections off: its title, and why (the policy's own sentence)
    under a lock, as a managed setting shows, so the section never just vanishes (UI/UX audit 2.2.0, PE-6)."""
    return {"id": SECTION_ID, "title": iface_(TITLE), "description": iface_(DESCRIPTION), "rows": [], "lock": shown(reason)}


def _runtime_label(format_id):
    from .personal_endpoint_sheet import RUNTIMES
    return iface_(dict(RUNTIMES)[format_id])


def _row(endpoint):
    from .endpoint_sheet import model_label, summary
    records = [r for r in personal.records().values() if r["endpoint"] == endpoint.id]
    ready = bool(records) and all(personal.ready(r) for r in records)
    status = shown(personal.reason(records[0])) if records and not ready else ""
    lines = [iface_("{host} · {runtime}", host=endpoint.base_url, runtime=_runtime_label(endpoint.formats[0][0])),
             iface_("Models: {models}", models=", ".join(model_label(m) for m in endpoint.models))]
    if status:
        lines.append(status)
    checking = personal.checking(endpoint.id)
    report = personal.check_report(endpoint.id)
    problem = None
    if report is not None and not checking:   # One line here; the findings and what to change are in Manage.
        problem = summary(report) if not report.ok else None
        lines.append(iface_("{problem} · Manage… shows what to change", problem=problem) if problem
                     else iface_("Test connection found a problem. Open Manage… to see what to change.") if not report.ok
                     else iface_("Test connection: works, with notes") if report.warnings
                     else iface_("Test connection: everything works"))
    buttons = [(iface_("Testing…") if checking else iface_("Test connection"), "personal_endpoint_test", endpoint.id,
                "ghost"),
               (iface_("Manage…"), "personal_endpoint", endpoint.id, "secondary")]
    if checking:
        chip = (iface_("Testing…"), "muted", True)
    elif ready and report is not None and not report.ok:
        chip = (iface_("Problem found"), "amber", False)
    elif ready:
        chip = (iface_("Available in chat"), "teal", False)
    else:
        chip = (iface_("Not ready"), "amber", False)
    dot = "muted" if checking or not ready else "amber" if report is not None and not report.ok else "teal"
    return {"kind": "connection", "glyph": "server", "dot": dot, "name": endpoint.name,
            "tag": iface_("Yours"), "lines": lines, "chip": chip, "buttons": buttons}


class ANGELO_OT_personal_endpoint(Operator):
    bl_idname = "angelo.personal_endpoint"
    bl_label = "Your Model Server"
    bl_description = "Add a model server on this computer or your own network, or manage one you added"
    bl_options = {'INTERNAL'}

    endpoint: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def consent_target(self, context):
        """The server its sheet opens for (empty: a new one); a removed one is not what was pressed."""
        return endpoint_connections.find_personal(self.endpoint) if self.endpoint else "new"

    def invoke(self, context, event):
        return self.execute(context)

    def execute(self, context):
        if self.endpoint and endpoint_connections.find_personal(self.endpoint) is None:
            self.report({'ERROR'}, shown(endpoint_connections.PERSONAL_REMOVED))
            return {'CANCELLED'}
        if not personal.allowed():
            self.report({'ERROR'}, shown(personal.reason(None)))
            return {'CANCELLED'}
        from .personal_endpoint_sheet import PersonalEndpointSheet
        from .providers_page_host import open_sheet
        open_sheet(PersonalEndpointSheet(self.endpoint))
        return {'FINISHED'}


class ANGELO_OT_personal_endpoint_test(Operator):
    bl_idname = "angelo.personal_endpoint_test"
    bl_label = "Test Connection"
    bl_description = "Send a few short requests to your own model server and report what works"
    bl_options = {'INTERNAL'}

    endpoint: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def execute(self, context):
        try:
            personal.start_check(self.endpoint)
        except ValueError as error:
            self.report({'ERROR'}, shown(error.args[0]) if error.args else "")
            return {'CANCELLED'}
        if not bpy.app.timers.is_registered(_follow):
            bpy.app.timers.register(_follow, first_interval=0.4)
        return {'FINISHED'}


def _follow():
    """Redraw AI Providers until every running check has reported (``personal_endpoint_ui.pump``)."""
    from . import preferences_ui
    personal.pump()
    preferences_ui.redraw()
    return 0.4 if personal.busy() else None


CLASSES = (ANGELO_OT_personal_endpoint, ANGELO_OT_personal_endpoint_test)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    if bpy.app.timers.is_registered(_follow):
        bpy.app.timers.unregister(_follow)
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass   # Never registered (the add-on stopped before its page was set up).


grant_guard.guard(ANGELO_OT_personal_endpoint)   # Only the person grants (grant_guard).
