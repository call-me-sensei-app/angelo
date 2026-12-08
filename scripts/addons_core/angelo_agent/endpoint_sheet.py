# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The key sheet of an organization's model server, on Angelo's canvas over the AI Providers page.

A ``card_kit`` card like the connection sheet (``providers_sheet``): the server's
name, address and models, fixed by the organization; the person's own key in a
masked field, with the same Remember choice as personal API keys; Save; Test
connection (``endpoint_check``, which says it sends a few short requests to the
organization's server) and its findings; Remove key. The typed key lives only in
the field and the ``endpoint_ui.set_key`` call: it is wiped on save, cancel, close
and file load, and never drawn unmasked unless Show is on.
"""

import bpy

from . import (card_kit as kit, credential_binding, disclosure_cards, disclosure_gate,
               endpoint_connections, endpoint_ui, ui_kit_field as field)
from . import ui_tokens as tk
from .card_kit import BaseCard
from .display_text import Text, shown
from .ui_text import grouped, iface_, n_
from . import grant_guard as _grant_guard  # noqa: E402  (the entry behind a grant: grant_guard.entry)

POLL = 0.4
ICONS = {"ok": "check", "warning": "alert", "error": "cross"}
ORDER = {"error": 0, "warning": 1, "ok": 2}
PASSED = n_("Passed checks ({count})")
TEST_HIDDEN = n_("Enlarge the window to test")   # Test connection's label while its notes are out of view.
_MARK = "\u2063"   # Stands in for a finding's {format} while its line is rendered, then is taken out with its colon.


def _summaries():
    """A finding's one-line summary for a row (AI Providers), by its template; the full finding stays in the sheet."""
    from . import endpoint_check as check, endpoint_check_context as context
    return {check.KEY_REFUSED: n_("The server refused your key"),
            check.UNREACHABLE: n_("Couldn't reach the server"),
            check.TLS_FAILED: n_("Couldn't verify the server's certificate"),
            check.NOT_FOUND: n_("The address or format doesn't match the server"),
            check.TOOL_AS_TEXT: n_("{model} writes tool calls as text"),
            check.TOOL_MISSING: n_("{model} didn't call a tool"),
            check.BUFFERED: n_("The server holds replies back until they are complete"),
            context.CONTEXT_CUT: n_("Context too short: the server kept {kept} of {tokens} tokens"),
            context.CONTEXT_SERVED_SHORT: n_("Context too short: {window} of {tokens} tokens"),
            context.CONTEXT_REFUSED: n_("Context too short: the server refused {tokens} tokens"),
            context.CONTEXT_MODEL_MAX: n_("{model} reads at most {maximum} of the {tokens} tokens needed"),
            context.CONTEXT_SLOW: n_("{model} is too slow for Angelo's requests")}


def summary(report):
    """The first problem of ``report`` in one line (digits grouped), or None when it has no summary of its own."""
    problem = next((f for f in report.findings if f.level == "error"), None)
    template = _summaries().get(problem.text.template) if problem and isinstance(problem.text, Text) else None
    return shown(with_groups(Text(template, **problem.text.fields))) if template else None


def with_groups(text):
    """``text`` (a ``Text``) with its whole-number fields of four digits or more in the interface language's digit
    groups (``ui_text.grouped``), nested ``Text`` fields too; a status code or a count of seconds stays as it is."""
    if not isinstance(text, Text):
        return text
    def field(value):
        if isinstance(value, Text):
            return with_groups(value)
        if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= 1000:
            return grouped(value)
        return value
    return Text(text.template, **{key: field(value) for key, value in text.fields.items()})


def finding_line(finding):
    """``(line without its format, the format's label or None)``: a finding's text, its ``{format}: `` prefix taken
    out wherever the translation puts it (first in most languages, last in right-to-left visual order)."""
    text = with_groups(finding.text)
    label = text.fields.get("format") if isinstance(text, Text) else None
    if label is None:
        return shown(text), None
    line = shown(Text(text.template, **dict(text.fields, format=_MARK)))
    marks = " :：\u00a0\u202f"
    if line.startswith(_MARK):
        line = line[1:].lstrip(marks)
        line = line[:1].upper() + line[1:]
    elif line.endswith(_MARK):
        line = line[:-1].rstrip(marks)
    else:
        line = line.replace(_MARK, shown(label))
    return line, shown(label)


def draw_findings(b, findings, passed_open, action="findings"):
    """Test connection's findings, grouped under each format's name: problems, then notes, each with its icon, in the
    bright text colour; what passed folded behind a disclosure (``action`` toggles it). Order within a level is the
    check's own."""
    groups = {}
    for finding in sorted(findings, key=lambda f: ORDER.get(f.level, 1)):
        line, label = finding_line(finding)
        groups.setdefault(label, []).append((finding.level, line))
    passed = [(label, line) for label, rows in groups.items() for level, line in rows if level == "ok"]
    for label, rows in groups.items():
        shown_rows = [(level, line) for level, line in rows if level != "ok"]
        if not shown_rows:
            continue
        if label:
            b.gap(8)
            b.paragraph(label, 12, tk.MUTED)
        for level, line in shown_rows:
            _finding_row(b, level, line)
    if passed:
        b.gap(8)
        b.disclosure(action, iface_(PASSED, count=len(passed)), passed_open, 12.5)
        if passed_open:
            label_now = object()
            for label, line in passed:
                if label != label_now and label and len(groups) > 1:
                    b.gap(4)
                    b.paragraph(label, 12, tk.MUTED)
                label_now = label
                _finding_row(b, "ok", line)


def _finding_row(b, level, line):
    s, icon = b.s, 16
    b.gap(5)
    top = b.y
    b.paragraph(line, 12.5, tk.TEXT if level != "ok" else tk.MUTED, x=b.pad + (icon + 8) * s,
                width=b.inner - (icon + 8) * s)
    b.icon(ICONS.get(level, "alert"), b.pad, top + 1.5 * s, icon)


class EndpointSheet(BaseCard):
    kind = "endpoint_sheet"
    modal = True
    priority = 60
    cancel_action = "cancel"
    default_action = "submit"

    def __init__(self, endpoint_id):
        from . import saved_keys_ui
        self.endpoint_id = endpoint_id
        self._shown_route = _route(self._endpoint())
        self._key_route = None
        self.key = field.WatchedField(secret=True, on_text=self._on_key_text)
        slot = endpoint_ui.key_slot(endpoint_id)
        self.remember = saved_keys_ui.is_remembered(slot) is not False if slot else True
        self.status = None        # (notice kind, title, body)
        self.findings_open = False   # The passed checks, folded behind their disclosure.
        self._version = 0

    def _endpoint(self):
        return endpoint_connections.find(self.endpoint_id)

    def _on_key_text(self, value):
        if not (value or "").strip():
            self._key_route = None
            return
        route = _route(self._endpoint())
        if self._key_route is None:
            self._key_route = route
        elif self._key_route != route:
            self.wipe()

    def version(self):
        report = endpoint_ui.check_report(self.endpoint_id)
        return (self._version, self.key.text, self.key.editing, self.key.revealed, self.key.cursor,
                endpoint_ui.has_key(self.endpoint_id), endpoint_ui.checking(self.endpoint_id), id(report))

    def _changed(self, host):
        self._version += 1
        host.redraw()

    def wipe(self):
        self._key_route = None
        self.key.text, self.key.cursor, self.key.revealed = "", None, False

    # -- layout --------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        # Test connection only while both notes saying what it sends and who bills it are in view (disclosure_cards).
        return kit.fit(lambda s: disclosure_cards.plan(
            lambda in_view: self._plan(view, region_w, region_h, s, ui, in_view), lambda placed: placed, ui),
            region_w, region_h, scale)

    def _plan(self, view, region_w, region_h, s, ui, offer=True):
        """``(plan, in_view)``: the sheet placed, offering Test connection only when ``offer`` (its notes were wholly
        in view where the sheet was last placed), and ``in_view()`` saying whether they are in this one. Test
        connection sends billed model requests to the organization's server (Codex review of c20323b5aa7)."""
        from . import saved_keys_ui
        endpoint = self._endpoint()
        width = min(540 * s, region_w - 32 * s)
        b = kit.Builder(view, s, width, ui, padding=24)
        width = b.width   # A side strip over the view may narrow it (card_room).
        b.heading(endpoint.name if endpoint else iface_("Model server removed"), 21, width=b.inner - 40 * s)
        b.close_button("cancel")
        b.gap(8)
        if endpoint is None:
            b.paragraph(shown(endpoint_connections.REMOVED), 13, tk.MUTED)
            b.gap(18)
            b.buttons([("cancel", None, iface_("Close"), "secondary", True)])
            return self._place(b, region_w, region_h, width, s), lambda: True
        where, _left_out = endpoint_ui.source()
        b.paragraph(iface_("Set up by your organization's IT policy") if where == "policy"
                    else iface_("Set up by your organization in the Angelo console"), 12.5, tk.MUTED)
        b.gap(10)
        b.paragraph(iface_("Address: {url}", url=endpoint.base_url), 13, tk.TEXT, mono=False)
        for format_id, _form in endpoint.formats:
            names = [model_label(m) for m in endpoint.models_in(format_id)]
            if names:
                b.paragraph(iface_("{format} models: {models}", format=_format_label(format_id), models=", ".join(names)),
                            12.5, tk.MUTED)
        b.gap(14)
        has_key = endpoint_ui.has_key(self.endpoint_id)
        own_key = endpoint.credential == "member_key"
        if own_key:
            hint = (iface_("Leave blank to keep your current key") if has_key
                    else iface_("Paste the key your organization gave you"))
            b.text_field("field", "key", self.key, placeholder=hint, label=iface_("Your key"))
            b.gap(6)
        else:
            from .providers_page_endpoints import CREDENTIAL_LINES
            b.paragraph(iface_(CREDENTIAL_LINES[endpoint.credential]), 13, tk.TEXT)
            b.gap(6)
        spans = [b.y]
        b.paragraph(iface_("Requests go only to {host}, straight from this computer. Your organization's server "
                           "bills their use.", host=endpoint.host), 12, tk.MUTED)
        spans[0] = (spans[0], b.y)
        b.gap(8)
        if own_key and saved_keys_ui.available():
            b.toggle("remember", None, saved_keys_ui.TEXT.remember, self.remember)
            b.paragraph(iface_(saved_keys_ui.TEXT.remember_description), 12, tk.MUTED)
        elif own_key:
            b.paragraph(shown(saved_keys_ui.unavailable_reason()), 12, tk.MUTED)
        b.scroll_begin("report")   # The report scrolls inside the card at any interface scale (``_place``'s limit).
        self._report(b)
        if self.status:
            b.gap(12)
            kind, title, body = self.status
            b.notice(kind, title, body)
        b.scroll_end()
        b.gap(12)
        top = b.y
        b.paragraph(iface_("Test connection sends a few short requests to {host} with your key.", host=endpoint.host),
                    12, tk.MUTED)
        spans.append((top, b.y))
        b.gap(14)
        gate = disclosure_gate.Gate('endpoint_test')   # Both notes wrapped whole by the builder; in view once placed.
        gate.part(offer)
        self._test_offered = gate.offered()
        route = _route(endpoint)   # The server the notes name: Test reaches only this one (Codex r3-r5).
        if getattr(self, "_shown_route", None) not in (None, route) and self.key.text:
            self.wipe()   # A key typed for the server shown before never travels to another one.
            self.status = ("error", iface_("Can't test yet"), "")
        self._shown_route = route
        checking = endpoint_ui.checking(self.endpoint_id)
        usable = has_key or bool(self.key.text.strip()) or not endpoint_connections.needs_key(endpoint.credential)
        label = (iface_("Testing…") if checking else iface_("Test connection") if gate.offered()
                 else iface_(TEST_HIDDEN))
        left = [("test", _token(self._shown_route), label, "secondary", not checking and usable and gate.offered())]
        if has_key and own_key:
            left.append(("forget", None, iface_("Remove key"), "ghost", not checking))
        right = [("cancel", None, iface_("Close"), "secondary", True)]
        if own_key:
            right.append(("submit", None, iface_("Save"), "primary", bool(self.key.text.strip())))
        b.buttons(right, left=left)
        return self._place(b, region_w, region_h, width, s), lambda: (
            b.height() <= region_h - 16 * s + 0.5   # The whole sheet inside the view (``_place``).
            and all(disclosure_gate.inside(*disclosure_cards.span(b, *span), scale=1.0) for span in spans))

    def _report(self, b):
        report = endpoint_ui.check_report(self.endpoint_id)
        if endpoint_ui.checking(self.endpoint_id):
            b.gap(12)
            kind = "info"  # i18n: notice kind
            b.notice(kind, iface_("Testing the connection…"), "")
            return
        if report is None:
            return
        b.gap(12)
        title = (iface_("Test connection: everything works") if report.ok and not report.warnings
                 else iface_("Test connection: works, with notes") if report.ok
                 else iface_("Test connection found a problem"))
        kind = "success" if report.ok and not report.warnings else "warn" if report.ok else "error"  # i18n: notice kinds
        b.notice(kind, title, "")
        draw_findings(b, report.findings, self.findings_open)

    @staticmethod
    def _place(b, region_w, region_h, width, s):
        b.limit(region_h - 40 * s)   # A long report scrolls inside the card, which keeps the interface scale (PE-11).
        height = b.height()
        y_top = min(region_h - 16 * s, (region_h + height) / 2)
        return b.place((region_w - width) / 2, y_top, True, (region_w, region_h))

    # -- actions -------------------------------------------------------------------------------------------
    def act(self, action, value, host):
        if action == "cancel":
            self.wipe()
            host.close("cancel")
            return
        if action == "field":
            self.key.editing = True
        elif action == "reveal":
            self.key.revealed = not self.key.revealed
        elif action == "paste":
            clip = (bpy.context.window_manager.clipboard or "").strip()
            if clip:
                field.paste(self.key, clip)
        elif action == "remember":
            self.remember = not self.remember
        elif action == "submit":
            self.submit()
        elif action == "test":
            if not getattr(self, "_test_offered", False):
                return   # Its last pass didn't show what Test connection sends and who bills it.
            if value != _token(_route(self._endpoint())) or value != _token(getattr(self, "_shown_route", None)):
                # The server changed under the same entry since the sheet named it (an organization refresh):
                # nothing is saved or sent until the sheet shows the new one.
                self.wipe()
                self._test_offered = False
                self.status = ("error", iface_("Can't test yet"), "")
                self._changed(host)
                return
            if self.key.text.strip() and not self.submit():
                self._changed(host)
                return
            self._test(host)
        elif action == "findings":
            self.findings_open = not self.findings_open
        elif action == "forget":
            endpoint_ui.forget_key(self.endpoint_id)
            self.status = ("info", iface_("Your key was removed"), "")
        self._changed(host)

    def key_event(self, event, host):
        if not self.key.editing:
            return False
        result = field.handle_event(self.key, event, clipboard=lambda: bpy.context.window_manager.clipboard)
        if result == "submit":
            self.key.editing = False
            self.submit()
        elif result == "cancel":
            self.key.editing = False
        elif result is None:
            return False
        self._changed(host)
        return True

    def submit(self):
        """Use (and remember) the typed key; True when it was taken."""
        secret, bound_route = self.key.text.strip(), getattr(self, "_key_route", None)
        self.wipe()
        if not secret:
            return False
        endpoint = self._endpoint()
        current = _route(endpoint)
        shown_route = getattr(self, "_shown_route", None)
        try:
            if endpoint is None:
                raise ValueError(endpoint_connections.REMOVED)
            if shown_route is not None and shown_route != current:
                raise ValueError("Destination changed after the key was entered; re-enter the key")
            bound = bound_route[0] if isinstance(bound_route, tuple) else None
            target = current[0] if isinstance(current, tuple) else None
            secret = credential_binding.enforce_binding(secret, bound, target, endpoint=endpoint)
            endpoint_ui.set_key(self.endpoint_id, secret, self.remember, expected_route=target)
        except (ValueError, RuntimeError) as error:
            self.status = ("error", iface_("This key can't be used"), shown(error.args[0]) if error.args else "")
            return False
        finally:
            secret = ""
        self.status = ("success", iface_("Your key is saved. The model server is available in the chat."), "")
        return True

    def _test(self, host):
        shown_route = getattr(self, "_shown_route", None)
        expected = shown_route[0] if isinstance(shown_route, tuple) else None
        try:
            endpoint_ui.start_check(self.endpoint_id, expected_route=expected)
        except ValueError as error:
            self.status = ("error", iface_("Can't test yet"), shown(error.args[0]) if error.args else "")
            return
        self.status = None
        self._follow(host)

    def _follow(self, host):
        """Redraw until the check finishes (``endpoint_ui.pump`` applies its report)."""
        endpoint_ui.pump()
        self._changed(host)
        if endpoint_ui.checking(self.endpoint_id):
            host.after(POLL, lambda: self._follow(host))

    def closed(self, how):
        self.wipe()


def _route(endpoint):
    """Where Test connection's requests go and how its key travels (``endpoint_routes.route``: origin, each format's
    URL and auth header, extra headers), with the credential kind: any change refuses a Test the sheet didn't show."""
    if endpoint is None:
        return None
    from . import endpoint_routes
    return (endpoint_routes.route(endpoint), endpoint.host, endpoint.credential)


def _token(route):
    """A short name for ``route`` carried by the Test button: a press made on one route never runs on another."""
    import hashlib
    import json
    return hashlib.sha256(json.dumps(route, sort_keys=True, default=str).encode()).hexdigest()[:16] if route else ""


def model_label(model):
    """A configured model's name as AI Providers shows it: untested when it maps to no Angelo model."""
    return iface_(endpoint_connections.MODEL_UNRATED, model=model.id) if model.profile is None else model.id


def _format_label(format_id):
    from .custom_endpoints import FORMATS
    return FORMATS[format_id][2]


_grant_guard.entry_methods(EndpointSheet, "submit")
