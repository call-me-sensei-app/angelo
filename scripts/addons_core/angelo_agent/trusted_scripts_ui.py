# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The approval policy menu and operator, the explicit trust dialog and Always allow scripts' controls.

Registered in the existing chat UI (``ui.CLASSES``); the consent itself is
owned by ``trusted_scripts`` (per chat) and ``always_allow`` (per person).
"""
from bpy.props import StringProperty
from bpy.types import Menu, Operator
from . import grant_guard  # noqa: E402  (only the person grants: grant_guard.grant)
from .chat_settings import APPROVALS, clean_options
from .display_text import shown
from .ui_text import iface_, n_, rpt_


def get_controller():
    from . import ui
    return ui.get_controller()


class ANGELO_OT_trusted_scripts(Operator):
    bl_idname = "angelo.trusted_scripts"
    bl_label = "Trust Scripts for This Chat"

    def consent_target(self, context):
        """Nothing beyond the chat, which ``dialog_target`` binds already."""
        return None

    def invoke(self, context, event):
        self._consent_owner = None
        controller = get_controller()
        if controller.trusted_scripts:
            controller.set_trusted_scripts(False)
            return {'FINISHED'}
        self._consent_owner = (controller, controller.state["id"], controller.document)
        return context.window_manager.invoke_props_dialog(self, width=560)

    def draw(self, context):
        from . import script_access
        from .text_layout import label_rows
        layout = self.layout
        layout.label(text=iface_("Allow future scripts in this chat without individual code review?"), translate=False)
        for line in label_rows(iface_(script_access.SENTENCE), 90):   # What every such offer says (script_access).
            layout.label(text=line, translate=False)
        for text in (
            n_("External effects are not guaranteed undoable; scene Undo is limited."),
            n_("Stop cannot interrupt an atomic Python script."),
            n_("Consent lasts only in this open chat/document; restart clears it."),
            n_("Disable it here at any time. Already queued scripts still ask."),
        ):
            layout.label(text=iface_(text), translate=False)
        link = layout.operator("wm.url_open", text=iface_(script_access.LINK), translate=False, icon='URL')
        link.url = script_access.LIMITS_URL

    def cancel(self, context):
        self._consent_owner = None

    def execute(self, context):
        owner = getattr(self, "_consent_owner", None)
        self._consent_owner = None  # Confirmation is single-use, including failed or revoked confirmation.
        controller = get_controller()
        if owner != (controller, controller.state["id"], controller.document):
            self.report({'ERROR'}, rpt_("Open the trust dialog for the current chat first"))
            return {'CANCELLED'}
        try:
            controller.set_trusted_scripts(True)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_set_approval(Operator):
    bl_idname = "angelo.set_approval"
    bl_label = "Set Approval Policy"
    mode: StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return APPROVALS.get(properties.mode, ("", ""))[1]

    def widens(self, context):
        """Only Auto widens; Ask before changes and Read only narrow, so anything may choose them (grant_guard)."""
        return self.mode not in {"ASK", "READ_ONLY"}

    def execute(self, context):
        from . import managed_policy
        if self.mode not in APPROVALS:  # Only the three modes; never a typo read as some other mode.
            return {'CANCELLED'}
        policy = managed_policy.current()
        if self.mode == "AUTO_BOUNDED" and policy.require_ask_for_edits:
            # RequireAskForEdits: the chat reads as Ask either way (chat_settings.clean_options); say why.
            self.report({'ERROR'}, shown(managed_policy.off_reason(policy, "require_ask_for_edits",
                                                                   managed_policy.ASK_REQUIRED)))
            return {'CANCELLED'}
        controller = get_controller()
        try:
            controller.set_options(approval=self.mode)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        from . import worker_consent_lead
        worker_consent_lead.changed()   # Hosted worker chats: returns once a revocation is acknowledged.
        return {'FINISHED'}


class ANGELO_MT_approval(Menu):
    bl_label = "Approval Policy"

    def draw(self, context):
        current = clean_options(get_controller().state.get("options"))["approval"]
        for mode, (name, _) in APPROVALS.items():
            self.layout.operator("angelo.set_approval", text=iface_(name), translate=False, icon='CHECKMARK' if mode == current else 'NONE').mode = mode
        self.layout.separator()
        controller = get_controller()
        self.layout.operator_context = 'INVOKE_DEFAULT'   # Its dialog first: the confirm runs it (a menu would exec).
        self.layout.operator("angelo.trusted_scripts", text="Disable trusted scripts" if controller.trusted_scripts
                             else "Trust scripts for this chat…", icon='CHECKMARK' if controller.trusted_scripts else 'NONE')
        from . import script_access   # Its dialog says the sentence before any grant; the menu offers the limits.
        link = self.layout.operator("wm.url_open", text=iface_(script_access.LINK), translate=False, icon='URL')
        link.url = script_access.LIMITS_URL


class ANGELO_OT_approval_policy(Operator):
    """The Approval Policy menu, from the chat bar's + menu (Apps and settings: chat_destinations), where every
    feature is reached; nothing else in Angelo's UI opened it, so Trust scripts for this chat could not be reached.
    Opening a menu grants nothing (grant_operators.rst): each of its items is a guarded operator that takes only the
    person's own press, and this runs in the ticket of the press or key that chose the row (chat_add_nav.dispatch)."""
    bl_idname = "angelo.approval_policy"
    bl_label = "Approval Policy"
    bl_description = "Choose when the agent asks before changing your scene, and whether this chat's scripts are trusted"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        import bpy
        from .script_confinement import ScriptConfined
        try:
            bpy.ops.wm.call_menu(name="ANGELO_MT_approval")
        except (ScriptConfined, RuntimeError) as error:   # An agent script's call: C opens no menu under the pointer.
            self.report({'ERROR'}, str(error))   # Said as an operator's refusal, never a traceback.
            return {'CANCELLED'}
        return {'FINISHED'}


# A change to the person's choice that did not come from the person (a script, an add-on, a keymap entry).
NOT_YOURS = n_("Always allow scripts was not changed: only you can change it, in Preferences or on a script's approval "
               "card.")


def agent_script_running():
    """Whether an agent script is executing in any chat now, whichever tool runs it (an app's script file too: Copy
    setup break-it review M1), so its own code never changes the choice (``grant_guard.script_running``)."""
    from . import grant_guard
    return grant_guard.script_running()


def always_allow_get(prefs):
    """``ANGELO_Preferences.always_allow_scripts`` shows the saved choice (always_allow), never a stored value."""
    from . import always_allow
    return always_allow.enabled()


def always_allow_set(prefs, value):
    """The Preferences toggle: turned on only by the person's real press on its own checkbox (its ticket in C,
    grant_guard.person_set) or in the grant scope of their click on Angelo's page (grant_guard.setting_allowed),
    while no agent script runs and never in background mode; turned off by anything but a running script.

    Any other assignment (a script, an add-on, a keymap entry) changes nothing and the chat says so (a press made
    before the control armed is answered quietly with its hint, grant_hints).
    """
    from . import always_allow, grant_authority, grant_guard, grant_hints, ui
    from .ui_text import notice
    value, current = bool(value), always_allow.enabled()
    running = agent_script_running()
    if value == current:
        if not running:
            grant_guard.person_set("always_allow_scripts")   # Spend any press ticket; leaves none for a later On.
        return
    if not running and grant_guard.setting_allowed(value, current, "always_allow_scripts"):
        grant_guard.person_set("always_allow_scripts")   # Spend any checkbox ticket; leaves none for a later On.
        try:   # Turning it off, or the person's press (C's checkbox ticket or page grant scope): held in C. Its
            grant_authority.automatic(always_allow.set_enabled, value)   # worker chats learn it there (always_allow).
        except OSError as error:   # Turning it on is lost (stays off); turning it off holds for this session.
            print("Angelo: Always allow scripts could not be saved:", error)
        if always_allow.enabled() != current:   # Every open chat updates its standing line and composer right away.
            for controller in list(getattr(ui, "_controllers", {}).values()):
                controller.version += 1
        return
    if not running and not grant_guard._background() and grant_hints.refused("prop.always_allow_scripts"):
        return
    controller = ui._controller
    if controller is not None:
        controller.emit("message", {"role": "system", **notice(NOT_YOURS)})


def draw_always_allow(layout, prefs):
    """Preferences: the Always allow scripts toggle, or the organization's lock in its place (AllowAutoApproval)."""
    from . import managed_policy
    policy = managed_policy.current()
    if not policy.allow_auto_approval:
        row = layout.row()
        row.label(text="Always allow scripts")
        why = managed_policy.off_reason(policy, "allow_auto_approval", managed_policy.AUTO_APPROVAL_OFF)
        row.label(text=shown(why), icon='LOCKED', translate=False)
    elif prefs is not None:
        from . import script_access   # The toggle's description holds SENTENCE; the link sits under it.
        layout.prop(prefs, "always_allow_scripts")
        link = layout.operator("wm.url_open", text=iface_(script_access.LINK), translate=False, icon='URL')
        link.url = script_access.LIMITS_URL


def always_allow_from_card(context, controller, call_id):
    """The script card's Always allow scripts: save the person's choice, and let it cover this script too.

    Offered only for a script in an Auto chat outside a recovery review
    (``offers_always_allow``); the pump then runs the script through the
    usual identity and consent checks. False when nothing was allowed.
    """
    from . import always_allow
    call = controller.pending.get(call_id)
    if call is None or not controller.offers_always_allow(call) or agent_script_running():
        return False
    try:
        if not always_allow.enabled():   # A repeated click keeps the current consent (never re-mints it).
            always_allow.set_enabled(True)   # Saved at once (always_allow), before it takes effect.
        elif getattr(controller, "external_client", "") and not always_allow.covers_external():
            always_allow.cover_external()   # A 2.0.0 consent: this press widens it to connected apps' chats.
    except OSError as error:
        print("Angelo: Always allow scripts could not be saved:", error)
        return False
    return controller.always_allow_script(call)


def session_allow_from_card(context, controller, call_id):
    """The script card's Allow for this session: Trust scripts for this chat (in memory, this chat and document),
    covering this script. Never while an agent script runs. False when nothing was allowed."""
    call = controller.pending.get(call_id)
    if call is None or not controller.offers_session_allow(call) or agent_script_running():
        return False
    try:
        return controller.session_allow_script(call)
    except RuntimeError as error:
        print("Angelo: scripts could not be allowed for this session:", error)
        return False


def remember_script_from_card(context, controller, call_id):
    """The script card's Always run this exact script in this project: remember these bytes for this project
    (``reviewed_scripts``) and let that cover this run too. Offered only once the person opened the exact text
    (``offers_remember_script``); never while an agent script is running, so a script can't approve itself."""
    call = controller.pending.get(call_id)
    if call is None or not controller.offers_remember_script(call) or agent_script_running():
        return False
    try:
        return controller.remember_script(call)
    except (OSError, ValueError) as error:
        print("Angelo: the script approval could not be saved:", error)   # i18n: a log line
        return False


def turn_off_standing(controller, kind):
    """The chat's line's Turn off: end the consent it names ("session": Trust scripts for this chat; else the person's
    Always allow scripts). Narrowing: anything but an agent script may (C refuses one, G2)."""
    from . import always_allow
    if kind == "session":
        controller.set_trusted_scripts(False)
    else:
        try:
            always_allow.set_enabled(False)
        except OSError as error:   # Off holds for this session; its save is tried again (always_allow.sync).
            print("Angelo: Always allow scripts is off for this session; saving it was refused:", error)
    controller.version += 1
    return True


grant_guard.guard(ANGELO_OT_trusted_scripts, ANGELO_OT_set_approval)   # Only the person's click grants (grant_guard).
