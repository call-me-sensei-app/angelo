# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The connection sheet: add or edit an AI connection on Angelo's canvas (replaces the stock dialog).

A ``card_host`` card (``BaseCard``): ``card_host`` shows it over the 3D view when the chat's "Use an API key"
row opens it, and ``providers_page_host`` over the AI Providers page. It lays out with ``card_kit.Builder`` and
the kit's components (segmented control, dropdown, text field with a masked secret, toggle, notice), and saves
through the same operator as before (``angelo.new_connection`` with ``EXEC_DEFAULT``), then shows the live check:
checking, works, or the reason in coral with a fix. The key lives only in the sheet's ``FieldState`` and the
operator call: it is cleared once a save commits (whether credential setup or the live check succeeds or not)
and on cancel, close, or file load, while staying in the field if validation, a policy check, a pre-save
operator error, or a grant refusal declines the save before a record is committed. It is never logged or drawn
unmasked unless Show is on.
"""

import time

import bpy

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard)
from . import alibaba_models, card_kit as kit, connection_form, credential_binding, display_text, ui_kit_field as field
from .card_kit import BaseCard
from . import ui_tokens as tk
from .provider_registry import CODING, GENAI, PROVIDER_NAMES, is_mcp
from .ui_text import iface_, n_

POLL = 0.4
CHECK_SECONDS = 610


class ConnectionSheet(BaseCard):
    kind = "connection_sheet"
    modal = True
    priority = 60
    cancel_action = "cancel"
    default_action = "submit"
    grants = frozenset({"submit"})   # Reaches new_connection: card_host shields it and never runs it as a default.

    def __init__(self, group=CODING, connection_id="", provider="", method="", reuse_existing=None):
        from . import saved_keys_ui, ui
        record = ui.connections().records.get(connection_id) if connection_id else None
        self.connection_id = connection_id if record else ""
        self.editing = bool(record)   # The title and the primary keep saying Add/Connect after a new one is saved.
        self.group = ui.spec_for(record["mode"])["group"] if record else (group if group in {CODING, GENAI} else CODING)
        self.provider = record["provider"] if record else provider or self._providers()[0][0]
        self.method = record["method"] if record else method or "SUBSCRIPTION"
        self.name = field.FieldState(text=record["name"] if record else "")
        self.workspace = field.WatchedField(text=(record.get("workspace_id") or "") if record else "", on_text=self._on_workspace_text)
        self.region = (record.get("region") or alibaba_models.DEFAULT_REGION) if record else alibaba_models.DEFAULT_REGION
        self._key_route = self._key_target = None
        self.key = field.WatchedField(secret=True, on_text=self._on_key_text)
        self.secret = field.WatchedField(secret=True, on_text=self._on_key_text)
        self.model = field.FieldState(text=(record.get("model") or "") if record else "")
        self.remember = saved_keys_ui.is_remembered(record["id"]) is not False if record else True
        self.reuse_chosen, self.reuse = reuse_existing is not None, bool(reuse_existing)
        self.advanced = bool(self.model.text)
        self.select_open = self.region_open = self._retry_signin = self.animated = False
        self.highlight = self.status = None
        self.record_id, self.started, self._version = "", 0.0, 0
        self._fix_method()

    # -- data ----------------------------------------------------------------------------------------------
    def _providers(self):
        from .provider_registry import provider_choice_items
        from .providers_page_groups import provider_dropdown_label
        return [(item[0], provider_dropdown_label(self.group, item[0], item[1])) for item in provider_choice_items(self.group)]

    def _methods(self):
        from . import ui
        return ui.methods(self.group, self.provider)

    def _mode(self):
        from .provider_registry import MODE_BY_CONNECTION
        return MODE_BY_CONNECTION.get((self.group, self.provider, self.method))

    def _uses_key(self):
        from .provider_registry import uses_key
        mode = self._mode()
        return uses_key(mode) if mode else self.method == "API_KEY"

    def _key_url(self):
        """The provider's key page for a key-authenticated connection (``key_url`` in its registry entry), or ""."""
        from .provider_registry import SPECS
        mode = self._mode()
        return SPECS[mode].get("key_url", "") if mode and self._uses_key() else ""

    def _default_reuse(self):
        from . import native_suggestions, ui
        if not self.reuse_chosen:
            self.reuse = native_suggestions.reuse_by_default(self.provider, ui._authentication.status)

    def _subscription_note(self):
        """The welcome card's words for what Connect does: reuse the sign-in found here, or open the browser."""
        from . import first_run, native_suggestions, ui
        from .provider_registry import MODE_BY_CONNECTION
        mode = MODE_BY_CONNECTION.get((CODING, self.provider, "SUBSCRIPTION"))
        if mode not in first_run.CONNECT:
            return ""
        found = native_suggestions.reuse_by_default(self.provider, ui._authentication.status)
        note = first_run.CONNECT[mode]["signed_in" if found and self.reuse else "browser"]  # A marked message id.
        return iface_(note)

    def _fix_method(self):
        supported = self._methods()
        if supported and self.method not in supported:
            self.method = supported[0]

    def _route(self):
        if self.connection_id:
            from . import ui
            record = ui.connections().records.get(self.connection_id)
            return credential_binding.record_route(record) if record else None
        return credential_binding.form_route(self.group, self.provider, self.method, workspace_id=getattr(getattr(self, "workspace", None), "text", ""), region=getattr(self, "region", ""))

    def _has_secret(self):
        sec = getattr(self, "secret", None)
        return bool((self.key.text or "").strip() or (sec is not None and (sec.text or "").strip()))

    def _on_workspace_text(self, _value):
        if self._has_secret():
            self.wipe()
            self._key_target = None

    def _on_key_text(self, value):
        if getattr(self, "_wiping", False):
            return
        if not (value or "").strip() and not self._has_secret():
            self._key_route = None
            return
        route = self._route()
        if self._key_route is None:
            self._key_route = route
        elif self._key_route != route:
            self.wipe()   # Destination changed out from under a buffered key: drop it rather than rebind it.

    def version(self):
        from . import native_suggestions, ui
        found = native_suggestions.reuse_by_default(self.provider, ui._authentication.status)  # A check that finishes.
        sec = getattr(self, "secret", None)
        return (self._version, self.key.text, sec.text if sec else "", self.name.text, self.model.text,
                self.workspace.text, self.region, self.key.editing, sec.editing if sec else False, self.name.editing,
                self.model.editing, self.workspace.editing, self.key.revealed, sec.revealed if sec else False,
                self.key.cursor, sec.cursor if sec else None, self.name.cursor, self.model.cursor,
                self.workspace.cursor, self.select_open, self.region_open, self.highlight, found)

    def _changed(self, host):
        self._version += 1
        host.redraw()

    def _fields(self):
        fields = {"name": self.name, "key": self.key, "model": self.model}
        if self._mode() in connection_form.PAIR_MODES and getattr(self, "secret", None) is not None:
            fields["secret"] = self.secret
        if self._mode() == "model_studio_api" and hasattr(self, "workspace"):
            fields["workspace"] = self.workspace
        return fields

    def _end_editing(self):
        for state in self._fields().values():
            state.editing = False

    def _close_select(self):
        self.select_open = self.region_open = False
        self.highlight = None

    def wipe(self):
        """Forget typed keys and bound route (destination change, committed save, cancel, close, file load)."""
        self._wiping = True
        try:
            for fld in (self.key, getattr(self, "secret", None)):
                if fld is not None:
                    fld.text, fld.cursor, fld.revealed = "", None, False
            self._key_route = self._key_target = None
        finally:
            self._wiping = False

    # -- layout --------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        from . import connect_settle
        plan = kit.fit(lambda s: self._plan(view, region_w, region_h, s, ui), region_w, region_h, scale)
        connect_settle.tracker(self, connect_settle.EVERY).drawn(plan.hits)   # This sheet's own history (lands).
        return plan

    def _plan(self, view, region_w, region_h, s, ui):
        from . import saved_keys_ui
        width = min(520 * s, region_w - 32 * s)
        b = kit.Builder(view, s, width, ui, padding=24)
        width = b.width   # A side strip over the view may narrow it (card_room).
        editing = bool(self.connection_id)
        self._default_reuse()  # The start-up sign-in check may finish while the sheet is open.
        b.heading(iface_("Edit connection") if self.editing else iface_("Add connection"), 21, width=b.inner - 40 * s)
        b.close_button("cancel")
        b.gap(10)
        names = dict(self._providers())
        provider = names.get(self.provider, PROVIDER_NAMES.get(self.provider, self.provider))
        if editing:
            b.paragraph(iface_("{provider} · fixed for this connection", provider=provider), 13, tk.MUTED)
        else:
            b.paragraph(iface_("What it is for"), 12.5)
            b.gap(4)
            b.segmented("group", [(CODING, iface_("Coding agents")), (GENAI, iface_("Media generation"))], self.group,
                        width=b.inner)
            b.gap(14)
            b.select("provider_open", None, self._providers(), self.provider,
                     open=lambda: not self.connection_id and self.select_open,
                     highlighted=self.highlight, label=iface_("Provider"), option_action="provider",
                     close_action="provider_close")
            if len(self._methods()) > 1:
                b.gap(14)
                b.paragraph(iface_("Connect with"), 12.5)
                b.gap(4)
                sub_lbl = iface_("Subscription (MCP)") if self.group == GENAI else iface_("Subscription")
                b.segmented("method", [("SUBSCRIPTION", sub_lbl), ("API_KEY", iface_("API key"))], self.method, width=b.inner)
        b.gap(14)
        b.text_field("field", "name", self.name, placeholder=provider, label=iface_("Name (optional)"))
        connection_form.plan_workspace_fields(self, b, editing)
        if self._uses_key():
            from .provider_registry import plan_terms
            mode = self._mode()
            terms = plan_terms(mode) if mode else None
            b.gap(14)
            b.text_field("field", "key", self.key, placeholder=connection_form.key_placeholder(mode, editing),
                         label=connection_form.key_label(mode, editing))
            connection_form.plan_secret_field(self, b, mode, editing)
            b.gap(6)
            b.paragraph(iface_(terms["note"]) if terms else
                        iface_("API usage is billed to your {provider} account.", provider=provider), 12, tk.MUTED)
            if (extra_hint := connection_form.key_hint(mode)):
                b.paragraph(extra_hint, 12, tk.MUTED)
            if self._key_url():   # Where the provider issues keys, opened in the browser (only on a click).
                b.gap(6)
                b.buttons([], left=[("get_key", None, iface_("Get a {provider} key in your browser", provider=provider),
                                     "secondary", True)], size=12.5, height=30)
            b.gap(8)
            if saved_keys_ui.available():
                b.toggle("remember", None, saved_keys_ui.TEXT.remember, self.remember)
                b.paragraph(iface_(saved_keys_ui.TEXT.remember_description), 12, tk.MUTED)
            else:
                b.paragraph(saved_keys_ui.unavailable_reason(), 12, tk.MUTED)
        elif self._mode() and is_mcp(self._mode()):
            from . import mcp_sessions
            b.gap(8); b.paragraph(mcp_sessions.sheet_subscription_note(self._mode(), editing), 12, tk.MUTED)
        elif not editing:
            b.gap(10); b.checkbox("reuse", None, iface_("Use existing sign-in on this computer"), self.reuse)
            if (note := self._subscription_note()):
                b.gap(4); b.paragraph(note, 12, tk.MUTED)
        else:
            b.gap(8); b.paragraph(iface_("Your subscription sign-in stays with its official runtime."), 12, tk.MUTED)
        b.gap(12)
        b.disclosure("advanced", iface_("Advanced"), self.advanced)
        if self.advanced:
            b.gap(6)
            b.text_field("field", "model", self.model, placeholder=iface_("Runtime default"), label=iface_("Model ID"))
            b.gap(4)
            b.paragraph(iface_("Blank uses the runtime's default model."), 12, tk.MUTED)
        if self.status:
            b.gap(14)
            kind, title, body = self.status
            b.notice(kind, title, body)
        b.gap(18)
        busy = bool(self.status and self.status[0] in {"info", "success"})
        confirm = iface_("Save") if self.editing else iface_("Connect")
        b.buttons([("cancel", None, iface_("Close") if busy else iface_("Cancel"), "secondary", True),
                   ("submit", None, confirm, "primary", not busy)])
        height = b.height()
        y_top = min(region_h - 16 * s, (region_h + height) / 2)
        return b.place((region_w - width) / 2, y_top, True, (region_w, region_h))

    # -- actions -------------------------------------------------------------------------------------------
    def _target(self):
        return connection_form.sheet_target(self)

    def act(self, action, value, host):
        if action == "cancel":
            self.wipe()
            self._key_target = None
            host.close("cancel")
            return
        before = self._target()
        if action == "group" and not self.connection_id:
            if value == self.group or value not in {CODING, GENAI}:
                return
            self._close_select()
            self._end_editing()
            self.group, self.provider = value, None
            self.provider = self._providers()[0][0]
            self._fix_method()
        elif action == "provider_open" and not self.connection_id:
            self.select_open = not self.select_open
            if self.select_open:
                self._end_editing()   # A focused field beneath the open dropdown never keeps its keys.
                self.highlight = self.provider
            else:
                self.highlight = None
        elif action == "provider_close":
            self._close_select()
        elif connection_form.sheet_region_act(self, action, value):
            pass
        elif action == "provider" and not self.connection_id:
            self.select_open, self.highlight = False, None
            self._end_editing()
            if value in [item[0] for item in self._providers()]:
                self.provider = value
                self._fix_method()
        elif action == "method" and not self.connection_id:
            self._close_select()
            self._end_editing()
            if value in self._methods():
                self.method = value
        elif action == "field":
            self._close_select()
            for name, state in self._fields().items():
                state.editing = name == value
        elif action == "reveal":
            self._close_select()
            target = self._fields().get(value) or self.key
            target.revealed = not target.revealed
        elif action == "paste":
            self._close_select()
            clip = (bpy.context.window_manager.clipboard or "").strip()
            target = self._fields().get(value) or self.key
            if clip:
                field.paste(target, clip)
                if target in (self.key, getattr(self, "secret", None)):
                    self._key_target = self._target() if self._has_secret() else None
        elif action in {"remember", "reuse", "advanced", "submit", "get_key"}:
            self._close_select()
            self._end_editing()
            if action == "remember":
                self.remember = not self.remember
            elif action == "reuse":
                self.reuse, self.reuse_chosen = not self.reuse, True
            elif action == "advanced":
                self.advanced = not self.advanced
            elif action == "submit":
                self.submit(host)
            elif self._key_url():
                bpy.ops.wm.url_open(url=self._key_url())
        if self._target() != before:
            self.wipe()
            self._key_target = None
            self.status = None
        self._changed(host)

    def key_event(self, event, host):
        if self.select_open or getattr(self, "region_open", False):
            return True   # Selection/dismissal of displayed or hidden pickers lives in card_kit.popover_key.
        editing = next((state for state in self._fields().values() if state.editing), None)
        if editing is None:
            return False
        result = field.handle_event(editing, event, clipboard=lambda: bpy.context.window_manager.clipboard)
        if result == "submit":
            editing.editing = False
            self.submit(host)
        elif result == "cancel":
            editing.editing = False
        elif result is None:
            return False
        elif editing in (self.key, getattr(self, "secret", None)):
            self._key_target = self._target() if self._has_secret() else None
        self._changed(host)
        return True

    def submit(self, host):
        from . import connections, grant_hints, ui
        if self.status and self.status[0] in {"info", "success"}:
            return
        sec_field = getattr(self, "secret", None)
        secret = connection_form.combine_credential(self._mode(), self.key.text, sec_field.text if sec_field else "")
        if not self._uses_key() or getattr(self, "_key_target", None) not in (None, self._target()):
            self.wipe()
            secret = ""
        if (ws_error := connection_form.sheet_validate_workspace(self)) is not None:
            self.status = ws_error
            return
        if self._uses_key() and not self.connection_id and not secret:
            self.status = ("error", iface_("Enter an API key to create this connection"), "")
            self.key.editing = True
            return
        if secret:
            try:
                secret = connection_form.enforce_sheet_key(self, secret)
            except ValueError as error:
                self.status = ("error", iface_("This key can't be used"),
                               display_text.shown(error.args[0]) if error.args else "")
                if sec_field is not None and self._mode() in connection_form.PAIR_MODES and self.key.text.strip() and not sec_field.text.strip():
                    sec_field.editing = True
                return
        from . import connection_access
        if (refusal := connection_access.personal_refusal_now(self.group)) is not None:   # Before anything is saved: the
            self.status = ("error", ui.shown(refusal), "")   # sheet says why (the one rule; 2.2.0 final audit).
            return
        existing = ui.connections().records.get(self.connection_id) if self.connection_id else None
        retry_signin = bool(existing and existing.get("method") == "SUBSCRIPTION"
                            and (self._retry_signin or (not self.editing and not existing.get("reuse_native")
                                                        and not ui.connection_ready(existing))))
        error_status = None
        self._cred_changed = bool(secret) or not self.editing or retry_signin
        with connections.capture_added() as added:
            try:
                ws_kwargs = {"workspace_id": self.workspace.text.strip(), "region": self.region} if self._mode() == "model_studio_api" else {}
                result = grant_guard.clicked(bpy.ops.angelo).new_connection(
                    'EXEC_DEFAULT', connection_id=self.connection_id,
                    group=self.group, provider=self.provider, method=self.method,
                    connection_name=self.name.text, api_key=secret,
                    remember_key=self.remember, model=self.model.text.strip(),
                    reuse_existing=self.reuse, **ws_kwargs)
            except RuntimeError as error:
                result = {'CANCELLED'}
                error_status = ("error", iface_("The connection was not saved"), str(error).strip().split("\n")[-1].strip())
            finally:
                secret = ""
        committed_id = added[-1] if added else ""
        if committed_id:   # Persisted before a credential setup error (ui.py:778,:803): bind so a retry never duplicates.
            self.record_id = committed_id
            self.connection_id = self.connection_id or committed_id
        if 'FINISHED' not in result:
            if grant_hints.answered():   # Declined quietly for a hint (unfocused Return, lost focus, unarmed click):
                return                   # keep the unsaved key and show no save error alongside the hint.
            if committed_id:   # Record saved, then credential setup (e.g. missing runtime) reported an error.
                self.wipe()
                saved = ui.connections().records.get(committed_id)
                self._retry_signin = bool(saved and saved.get("method") == "SUBSCRIPTION" and not saved.get("reuse_native"))
                detail = (error_status[2] if error_status else "") or (
                    ui.shown(ui.connection_status(saved)) if saved else "")
                self.status = ("error", iface_("Not connected yet"), detail)
                return
            self.status = error_status or self.status or ("error", iface_("The connection was not saved"), "")
            return
        target_id = committed_id or self.connection_id
        if not target_id:   # Never bind or wipe without a committed connection ID.
            self.status = error_status or self.status or ("error", iface_("The connection was not saved"), "")
            return
        self.wipe()
        self.record_id = target_id
        self.connection_id = self.connection_id or target_id
        if retry_signin and not self._start_signin(ui):
            return
        self._retry_signin = False
        self.started = time.monotonic()
        self._check(host)

    def _start_signin(self, ui):
        """Retry subscription sign-in for a saved record through its guarded Sign in again action."""
        from . import grant_hints
        error_detail = ""
        try:
            result = grant_guard.clicked(bpy.ops.angelo).connection_signin('EXEC_DEFAULT', connection_id=self.connection_id)
        except RuntimeError as error:
            result = {'CANCELLED'}
            error_detail = str(error).strip().split("\n")[-1].strip()
        if 'FINISHED' in result:
            return True
        if grant_hints.answered():
            return False
        saved = ui.connections().records.get(self.connection_id)
        detail = error_detail or (ui.shown(ui.connection_status(saved)) if saved else "")
        self._retry_signin = True
        self.status = ("error", iface_("Not connected yet"), detail)
        return False

    def _check(self, host):
        """Follow the saved connection's own status: checking, works, or the reason with a fix."""
        from . import ui
        record = ui.connections().records.get(self.record_id)
        if record is None:
            self.status, self.animated = None, False
            host.close("done")
            return None
        identity = record["mode"] if record.get("reuse_native") else record["id"]
        running = ((record["id"] in getattr(ui._api_connections, "running", ()) or identity in ui._authentication.running)
                   and time.monotonic() - self.started < CHECK_SECONDS)
        action, self.status = connection_form.sheet_check_status(record, ui, running, editing=self.editing, cred_changed=getattr(self, "_cred_changed", True))
        self.animated = action == "poll"
        if action == "close":
            self._changed(host); host.after(1.2, lambda: host.close("done")); return None
        if action == "poll":
            self._changed(host); host.after(POLL, lambda: self._check(host)); return None
        if action == "error_key":
            self.key.editing = True
        if str(ui.connection_status(record)).startswith("Connected to "):
            host.close("done"); return None
        self._changed(host)
        return None

    def closed(self, how):
        self.wipe()


def open_over_chat(**values):
    """The chat's "Use an API key": the sheet over the 3D view, never Preferences."""
    from . import card_host
    card_host.request(ConnectionSheet(**values))
    card_host.pump(lambda: True)


TITLES = (n_("Add connection"), n_("Edit connection"))
