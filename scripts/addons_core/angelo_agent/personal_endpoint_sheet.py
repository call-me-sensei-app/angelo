# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The sheet that adds and manages one of the person's own model servers, on Angelo's canvas over AI Providers.

Contract: doc/angelo/ai_providers.rst, "Personal model servers". A ``card_kit``
card like the connection sheet (``providers_sheet``), in two modes:

* **Add** (no endpoint): the server's address (one-click addresses for the usual
  local servers), an optional key, Find models (``personal_endpoint_ui.start_discovery``,
  off the main thread), the models to offer (every listed one can be chosen; none is
  picked by its name), which agent runtime speaks to it (Codex over OpenAI's
  Responses API, or Claude Code over Anthropic's Messages API), an optional name,
  and Add server. The new server is tested at once and the sheet turns to it.
* **Manage** (an endpoint): what it is, its last Test connection, Test connection,
  Change key (a server added with a key), and Remove, which asks once more.

The typed key lives only in the field and the ``personal_endpoint_ui`` call: it is
wiped on save, cancel, close and file load, and never drawn unmasked unless Show is on.
"""

import uuid

import bpy

from . import (card_kit as kit, credential_binding, endpoint_connections, endpoint_routes,
               personal_endpoint_ui as personal, ui_kit_field as field)
from . import ui_tokens as tk
from .card_kit import BaseCard
from .endpoint_check import OK, Finding
from .endpoint_sheet import draw_findings, finding_line
from .display_text import shown
from .ui_text import iface_, n_
from . import grant_guard as _grant_guard  # noqa: E402  (the entry behind a grant: grant_guard.entry)

POLL = 0.4
MAX_SHOWN = 24           # Models listed for choosing; a server with more lists the first ones it names.
ERROR, WARN, INFO = "error", "warn", "info"   # i18n: notice kinds
# One-click addresses: each server's documented default on this computer. Product names stay as written.
PRESETS = (("Ollama", "http://localhost:11434"), ("LM Studio", "http://localhost:1234"),  # i18n: product names
           ("vLLM", "http://localhost:8000"), ("llama.cpp", "http://localhost:8080"))
RUNTIMES = (("openai-responses", n_("Codex · OpenAI Responses")), ("anthropic-messages", n_("Claude Code · Anthropic Messages")))
# Measured (ai_providers.rst, "Measured on real servers"): qwen3:8b 6 of 18, Llama 3.2 3B 1 and 3 of 18 with Codex.
SMALL_MODELS = n_("Small models that run on one computer often can't drive Angelo's tools. In Angelo's tests with "
                  "Codex, an 8-billion-parameter model finished a third of six basic tasks and a 3-billion-parameter "
                  "one almost none, often writing its tool calls as text. Test connection shows whether a model calls "
                  "tools at all; AI Providers in Angelo's documentation lists what was measured.")


class PersonalEndpointSheet(BaseCard):
    kind = "personal_endpoint_sheet"
    modal = True
    priority = 60
    cancel_action = "cancel"
    default_action = "submit"

    def __init__(self, endpoint_id=""):
        self.endpoint_id = endpoint_id or ""
        self._address_route = None
        self._key_route = None
        self._found_route = None
        self._shown_route = endpoint_routes.route(self._endpoint()) if self.endpoint_id and self._endpoint() else None
        self.address = field.WatchedField(on_text=self._on_address_text)
        self.name = field.FieldState()
        self.key = field.WatchedField(secret=True, on_text=self._on_key_text)
        self.format_id = "openai-responses"
        self.remember = True
        self.chosen = []          # Model names the person ticked, in the server's order.
        self.found = []           # The last search's model names.
        self.found_images = {}    # Model name -> bool, when /v1/models advertised image support.
        self.token = ""           # The running or last model search (personal_endpoint_ui.discovery).
        self.confirm_remove = False
        self.findings_open = False   # The passed checks, folded behind their disclosure.
        self.status = None        # (notice kind, title, body)
        self._version = 0

    # -- state -----------------------------------------------------------------------------------------------
    def _endpoint(self):
        return endpoint_connections.find_personal(self.endpoint_id) if self.endpoint_id else None

    def _model_images_map(self, endpoint):
        format_id = endpoint.formats[0][0]
        mode = endpoint_connections.mode_for(endpoint.id, format_id, personal=True)
        spec_entry = endpoint_connections.spec(mode) or {}
        return {m["id"]: bool(m.get("images", True)) for m in spec_entry.get("models", ())}

    def _draft_route(self):
        if self.endpoint_id:
            endpoint = self._endpoint()
            return endpoint_routes.route(endpoint) if endpoint is not None else None
        return credential_binding.personal_discovery_route(self.address.text)

    def _on_address_text(self, value):
        if self.endpoint_id:
            return
        new_route = credential_binding.personal_discovery_route(value)
        changed = (new_route != self._address_route) or (new_route is None and bool(self.key.text or self.found or self.token))
        self._address_route = new_route
        if changed:
            self._destination_changed()

    def _on_key_text(self, value):
        if not (value or "").strip():
            self._key_route = None
            return
        route = self._draft_route()
        if self._key_route is None:
            self._key_route = route
        elif self._key_route != route:
            self.wipe()

    def _destination_changed(self):
        self.wipe()
        self.found, self.found_images, self.chosen, self._found_route = [], {}, [], None
        if self.token:
            personal.forget_discovery(self.token)
            self.token = ""
        self.status = None

    def _fields(self):
        return {"address": self.address, "name": self.name, "key": self.key}

    def version(self):
        search = personal.discovery(self.token) if self.token else None
        report = personal.check_report(self.endpoint_id) if self.endpoint_id else None
        return (self._version, tuple((f.text, f.editing, f.cursor, f.revealed) for f in self._fields().values()),
                search[0] if search else None, personal.checking(self.endpoint_id), id(report),
                personal.has_key(self.endpoint_id), bool(self._endpoint()))

    def _changed(self, host):
        self._version += 1
        host.redraw()

    def wipe(self):
        self._key_route = None
        self.key.text, self.key.cursor, self.key.revealed = "", None, False

    # -- layout --------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        return kit.fit(lambda s: self._plan(view, region_w, region_h, s, ui), region_w, region_h, scale)

    def _plan(self, view, region_w, region_h, s, ui):
        width = min(560 * s, region_w - 32 * s)
        b = kit.Builder(view, s, width, ui, padding=24)
        width = b.width   # A side strip over the view may narrow it (card_room).
        if self.endpoint_id:
            self._plan_manage(b, s)
        else:
            self._plan_add(b, s)
        b.limit(region_h - 40 * s)   # A long model list scrolls inside the card.
        height = b.height()
        return b.place((region_w - width) / 2, min(region_h - 16 * s, (region_h + height) / 2), True,
                       (region_w, region_h))

    def _plan_add(self, b, s):
        from . import saved_keys_ui
        b.heading(iface_("Add a model server"), 21, width=b.inner - 40 * s)
        b.close_button("cancel")
        b.gap(8)
        b.paragraph(iface_("A server on this computer or your own network that runs models, such as Ollama, "
                           "LM Studio, vLLM or llama.cpp. Angelo's agent sends its requests straight to it: no "
                           "account, and no key unless the server asks for one."), 12.5, tk.MUTED)
        b.gap(12)
        typed = self.address.text.strip().rstrip("/")
        b.buttons([("preset", url, name, "selected" if typed in (url, url + "/v1") else "secondary", True)
                   for name, url in PRESETS], align="left", size=12.5, height=30)
        b.gap(8)
        b.text_field("field", "address", self.address, placeholder="http://localhost:11434", label=iface_("Address"))
        b.gap(8)
        b.text_field("field", "key", self.key, placeholder=iface_("Only if the server asks for one"),
                     label=iface_("Key (optional)"))
        if self.key.text.strip() and saved_keys_ui.available():
            b.gap(4)
            b.toggle("remember", None, saved_keys_ui.TEXT.remember, self.remember)
        b.gap(10)
        search = personal.discovery(self.token) if self.token else None
        running = bool(search and search[0] == "running")
        b.buttons([("find", None, iface_("Searching…") if running else iface_("Find models"), "secondary",
                    not running and bool(self.address.text.strip()))], align="left")
        if search and search[0] == "failed":
            b.gap(8)
            b.notice(ERROR, iface_("No models found"), shown(search[1]))
        if self.found:
            b.gap(10)
            b.paragraph(iface_("Models to offer in the chat"), 12.5)
            b.gap(4)
            b.scroll_begin("models")
            for name in self.found[:MAX_SHOWN]:
                b.checkbox("model", name, name, name in self.chosen)
                b.gap(2)
            b.scroll_end()
            if len(self.found) > MAX_SHOWN:
                b.paragraph(iface_("The server lists {count} more; the first {shown} are shown.",
                                   count=len(self.found) - MAX_SHOWN, shown=MAX_SHOWN), 12, tk.MUTED)
            b.gap(10)
            b.paragraph(iface_("Agent runtime"), 12.5)
            b.gap(4)
            b.segmented("runtime", [(f, iface_(label)) for f, label in RUNTIMES], self.format_id, width=b.inner)
            b.gap(8)
            b.text_field("field", "name", self.name, placeholder=self._default_name(), label=iface_("Name (optional)"))
            b.gap(10)
            b.paragraph(iface_(SMALL_MODELS), 12, tk.MUTED)
        if self.status:
            b.gap(12)
            kind, title, body = self.status
            b.notice(kind, title, body)
        b.gap(14)
        b.buttons([("cancel", None, iface_("Cancel"), "secondary", True),
                   ("submit", None, iface_("Add server"), "primary", bool(self.chosen) and not running)])

    def _plan_manage(self, b, s):
        endpoint = self._endpoint()
        b.heading(endpoint.name if endpoint else iface_("Model server removed"), 21, width=b.inner - 40 * s)
        b.close_button("cancel")
        b.gap(8)
        if endpoint is None:
            b.paragraph(shown(endpoint_connections.PERSONAL_REMOVED), 13, tk.MUTED)
            b.gap(18)
            b.buttons([("cancel", None, iface_("Close"), "secondary", True)])
            return
        route = endpoint_routes.route(endpoint)
        if getattr(self, "_shown_route", None) not in (None, route) and self.key.text:
            self.wipe()
        self._shown_route = route
        format_id = endpoint.formats[0][0]
        b.paragraph(iface_("Address: {url}", url=endpoint.base_url), 13, tk.TEXT)
        b.paragraph(iface_("Agent runtime: {runtime}", runtime=iface_(dict(RUNTIMES)[format_id])), 12.5, tk.MUTED)
        b.paragraph(iface_("Models: {models}", models=", ".join(m.id for m in endpoint.models)), 12.5, tk.MUTED)
        vision_map = self._model_images_map(endpoint)
        for model in endpoint.models[:MAX_SHOWN]:
            b.gap(3)
            b.toggle("toggle_vision", model.id, iface_("Vision (image input): {model}", model=model.id),
                     vision_map.get(model.id, True))
        b.paragraph(iface_("Requests go only to {host}, straight from this computer.", host=endpoint.host), 12, tk.MUTED)
        keyed = endpoint.credential == "member_key"
        if keyed:
            b.gap(10)
            has_key = personal.has_key(self.endpoint_id)
            b.text_field("field", "key", self.key, label=iface_("Key"),
                         placeholder=iface_("Leave blank to keep the current key") if has_key
                         else iface_("Enter the server's key"))
            from . import saved_keys_ui
            if saved_keys_ui.available():
                b.gap(4)
                b.toggle("remember", None, saved_keys_ui.TEXT.remember, self.remember)
        # The report scrolls inside the card (``limit``): at a large interface scale the sheet keeps that scale and
        # scrolls, never shrinks below the page behind it (UI/UX audit 2.2.0, PE-11).
        b.scroll_begin("report")
        report = self._report(b)
        if self.status and not (self.status[0] == "success" and report is not None):   # The report says it now.
            b.gap(12)
            kind, title, body = self.status
            b.notice(kind, title, body)
        b.scroll_end()
        b.gap(14)
        if self.confirm_remove:
            b.notice(WARN, iface_("Remove {name}?", name=endpoint.name),
                     iface_("Chats that use it stop, and its saved key is erased. The server itself is not touched.")
                     if keyed else iface_("Chats that use it stop. The server itself is not touched."))
            b.gap(10)
            b.buttons([("keep", None, iface_("Keep"), "secondary", True),
                       ("remove_confirm", None, iface_("Remove"), "destructive", True)])
            return
        checking = personal.checking(self.endpoint_id)
        # Remove apart on the left, in the destructive style its confirmation uses (it still asks once more).
        left = [("remove", None, iface_("Remove"), "destructive", not checking)]
        right = [("test", None, iface_("Testing…") if checking else iface_("Test connection"), "secondary", not checking),
                 ("cancel", None, iface_("Close"), "secondary", True)]
        if keyed:
            right.append(("submit", None, iface_("Save key"), "primary", bool(self.key.text.strip())))
        b.buttons(right, left=left)

    def _report(self, b):
        """Draw the running or last Test connection; the report drawn, or None."""
        report = personal.check_report(self.endpoint_id)
        if personal.checking(self.endpoint_id):
            b.gap(12)
            step = personal.check_step(self.endpoint_id)
            b.notice(INFO, iface_("Testing the connection…"),
                     iface_("{step} ({seconds} s)", step=finding_line(Finding(OK, step[0]))[0], seconds=int(step[1]))
                     if step
                     else iface_("Starting…"))
            return None
        if report is None:
            return None
        b.gap(12)
        title = (iface_("Test connection: everything works") if report.ok and not report.warnings
                 else iface_("Test connection: works, with notes") if report.ok
                 else iface_("Test connection found a problem"))
        kind = "success" if report.ok and not report.warnings else "warn" if report.ok else "error"  # i18n: notice kinds
        b.notice(kind, title, iface_("It is available in the chat's model picker.") if report.ok else
                 iface_("Chats on it may fail until this is fixed on the server."))
        draw_findings(b, report.findings, self.findings_open)
        return report

    def _default_name(self):
        """What the server is and where it runs, in the interface language when it is added (then the person's data,
        never translated again): "Ollama on this computer", "Model server on 192.168.1.20". The row shows the address
        once, below it (UI/UX audit 2.2.0, PE-13). A name another server already has gets the port, so two servers
        never share one by default."""
        from urllib.parse import urlsplit
        from .custom_endpoints import _loopback as loopback_host   # localhost and 127.x / ::1
        address = self.address.text.strip().rstrip("/")
        preset = next((name for name, url in PRESETS if address in (url, url + "/v1")), "")
        try:
            parts = urlsplit(address if "://" in address else "http://" + address)
            host, port = parts.hostname or "", parts.port
        except ValueError:
            host, port = "", None
        if not host:
            return iface_("My model server")
        where = iface_("this computer") if loopback_host(host) else host
        name = iface_("{server} on {where}", server=preset, where=where) if preset else \
            iface_("Model server on {where}", where=where)
        taken = {endpoint.name for endpoint in personal.endpoints()}
        if name in taken and port:
            name = "%s (%d)" % (name, port)   # i18n: data, the port number
        return name

    # -- actions -------------------------------------------------------------------------------------------
    def act(self, action, value, host):
        if action == "cancel":
            self.wipe()
            if self.token:
                personal.forget_discovery(self.token)
            host.close("cancel")
            return
        if action == "field":
            for name, state in self._fields().items():
                state.editing = name == value
        elif action == "reveal":
            self.key.revealed = not self.key.revealed
        elif action == "paste":
            clip = (bpy.context.window_manager.clipboard or "").strip()
            target = self._fields().get(value) or self.key
            if clip:
                field.paste(target, clip)
        elif action == "preset":
            if credential_binding.personal_discovery_route(value) != self._address_route:
                self.address.text, self.address.cursor = value, None
        elif action == "remember":
            self.remember = not self.remember
        elif action == "find":
            self._find(host)
        elif action == "model":
            self.chosen = [m for m in self.found if (m != value) == (m in self.chosen)] if value in self.found else \
                self.chosen
        elif action == "runtime":
            self.format_id = value
        elif action == "submit":
            self.submit()
            if self.endpoint_id:
                self._follow(host)
        elif action == "test":
            self._test(host)
        elif action == "findings":
            self.findings_open = not self.findings_open
        elif action == "toggle_vision":
            endpoint = self._endpoint()
            if endpoint is not None:
                current = self._model_images_map(endpoint).get(value, True)
                try:
                    personal.set_model_images(self.endpoint_id, value, not current)
                except (ValueError, OSError) as error:
                    reason = error.strerror if isinstance(error, OSError) and error.strerror else (
                        error.args[0] if error.args else "")
                    self.status = ("error", iface_("Could not update model vision setting"),
                                   shown(reason) if reason else "")
        elif action == "remove":
            self.confirm_remove = True
        elif action == "keep":
            self.confirm_remove = False
        elif action == "remove_confirm":
            if self._remove():
                host.close("done")
                return
        self._changed(host)

    def key_event(self, event, host):
        editing = next((state for state in self._fields().values() if state.editing), None)
        if editing is None:
            return False
        result = field.handle_event(editing, event, clipboard=lambda: bpy.context.window_manager.clipboard)
        if result == "submit":
            editing.editing = False
            if editing is self.address and not self.endpoint_id:
                self._find(host)
            elif self.endpoint_id or self.chosen:
                self.submit()
        elif result == "cancel":
            editing.editing = False
        elif result is None:
            return False
        self._changed(host)
        return True

    def _find(self, host):
        if self.token:
            personal.forget_discovery(self.token)
        self.token, self.found, self.found_images, self.chosen, self._found_route, self.status = (
            uuid.uuid4().hex, [], {}, [], None, None)
        address = self.address.text.strip()
        target = credential_binding.personal_discovery_route(address)
        secret = self.key.text.strip()
        if secret:
            try:
                secret = credential_binding.enforce_binding(secret, self._key_route, target)
            except ValueError as error:
                self.token = ""
                self.status = (ERROR, iface_("This key can't be used"), shown(error.args[0]) if error.args else "")
                return
        self._found_route = target
        personal.start_discovery(self.token, address, secret, bound_route=self._key_route if secret else None)
        self._wait_for_models(host)

    def _wait_for_models(self, host):
        personal.pump()
        search = personal.discovery(self.token) if self.token else None
        if search and search[0] == "done" and self._found_route is not None and self._found_route == self._draft_route():
            self.found = list(search[1])
            self.found_images = personal.discovery_images(self.token)
            self.chosen = self.found[:1]   # The first the server lists; the person ticks any other.
        self._changed(host)
        if search and search[0] == "running":
            host.after(POLL, lambda: self._wait_for_models(host))

    def submit(self):
        """Add the server described (add mode) or use the typed key (manage mode); True when it was taken."""
        secret, bound_route = self.key.text.strip(), self._key_route
        self.wipe()
        try:
            if self.endpoint_id:
                if not secret:
                    return False
                endpoint = self._endpoint()
                target = endpoint_routes.route(endpoint) if endpoint is not None else None
                if self._shown_route is not None and self._shown_route != target:
                    raise ValueError("Destination changed after the key was entered; re-enter the key")
                secret = credential_binding.enforce_binding(secret, bound_route, target, endpoint=endpoint)
                personal.set_key(self.endpoint_id, secret, self.remember, expected_route=target)
                self.status = ("success", iface_("The key is saved."), "")
                return True
            if not self.chosen:
                return False
            address = self.address.text.strip()
            target = credential_binding.personal_discovery_route(address)
            if self._found_route is not None and self._found_route != target:
                raise ValueError("Destination changed after models were discovered; search again")
            if secret:
                secret = credential_binding.enforce_binding(secret, bound_route, target)
            model_images = {m: self.found_images[m] for m in self.chosen if m in self.found_images}
            self.endpoint_id = personal.add(self.name.text.strip() or self._default_name(), address,
                                            self.format_id, list(self.chosen), secret, self.remember,
                                            bound_route=bound_route if secret else None,
                                            model_images=model_images or None)
            self._shown_route = endpoint_routes.route(self._endpoint())
        except (ValueError, RuntimeError, OSError) as error:
            reason = error.strerror if isinstance(error, OSError) and error.strerror else (
                error.args[0] if error.args else "")
            self.status = ("error", iface_("The server was not added") if not self.endpoint_id
                           else iface_("This key can't be used"), shown(reason) if reason else "")
            return False
        finally:
            secret = ""
        if self.token:
            personal.forget_discovery(self.token)
        self.status = ("success", iface_("Added"), iface_("Angelo tests the connection now."))
        return True

    def _test(self, host):
        try:
            personal.start_check(self.endpoint_id, expected_route=getattr(self, "_shown_route", None))
        except ValueError as error:
            self.status = ("error", iface_("Can't test now"), shown(error.args[0]) if error.args else "")
            return
        self.status = None
        self._follow(host)

    def _follow(self, host):
        """Redraw until the check finishes (``personal_endpoint_ui.pump`` applies its report)."""
        personal.pump()
        self._changed(host)
        if personal.checking(self.endpoint_id):
            host.after(POLL, lambda: self._follow(host))

    def _remove(self):
        try:
            personal.remove(self.endpoint_id)
        except (RuntimeError, OSError) as error:
            reason = error.strerror if isinstance(error, OSError) and error.strerror else (
                error.args[0] if error.args else "")
            self.status, self.confirm_remove = ("error", iface_("The server was not removed"), shown(reason)), False
            return False
        return True

    def closed(self, how):
        self.wipe()


_grant_guard.entry_methods(PersonalEndpointSheet, "submit")
