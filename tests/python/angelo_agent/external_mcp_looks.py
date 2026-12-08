# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The External AI apps card in each of its states, captured in one interface language and window size: the looks
phase of test_blender_external_mcp (``--native-phase looks``), run once per look the caller lists in
ANGELO_QA_EXTERNAL_LOOKS (``de_DE@1024x700,ar_EG@1280x800``: Blender's language codes). Normal runs list none,
so CI is unchanged.

States, each captured as ``external-apps-<state>-<language>-<width>x<height>.png`` after the card redraws:

* ``not-connected``: access turned on by the person's own press on the card's switch; no app connected.
* ``connected``: Codex connected, a Claude Code Connect result line, and an other MCP app connected that named
  itself in its MCP handshake (``external_clients.record_reported``; UI audit 2.2.0, MW-5).
* ``unavailable``: the listener's own Windows failure, another process holding the pipe's name (MW-4's translated
  status), set on the card's status for the capture.
* ``managed``: a managed policy that turns access off (the card's lock).
* ``copied``: Claude Desktop and Cursor set up by Copy setup (their own clients), and a Connect whose settings could not
  be written, its fallback to Copy setup on the row.
* ``configured``: Claude Code installed with an ``angelo`` entry that starts another Angelo's server (another build or
  copy), Codex installed and not yet connected: the rows Connect would change or add.

The page is shown in the main window's largest area, so the window is exactly the asked size. UI audit 2.2.0, MW-2.
"""

import dataclasses
import time

import bpy

STATES = ("not-connected", "connected", "unavailable", "managed", "copied", "configured")
NOTICE_STATES = ("unavailable",)   # Drawn with the card's warning notice above the access switch (MW-9).


class Looks:
    def __init__(self, out, state_directory, look, report, finish, check):
        self.out, self.state_directory, self.report = out, state_directory, report
        self.finish, self.check = finish, check
        self.language, _, size = look.partition("@")
        self.size = size or "1280x800"
        self.phase, self.since, self.states = "open", time.monotonic(), list(STATES)
        self.lifted = False
        self.restore = []
        self.reveal = None

    def catalogue(self):
        """This checkout's catalogue for the look's language, registered over the installed app's: a build compiles it
        into the app, so a capture on an older app shows the text the release ships. None for English."""
        from pathlib import Path
        if self.language.startswith("en"):
            return 0
        folder = Path(__file__).resolve().parents[3] / "locale" / "angelo" / "po"
        name = next((n for n in (self.language, self.language.split("_")[0]) if (folder / (n + ".po")).is_file()), None)
        if name is None:
            return 0
        entries, msgid, msgstr, field = {}, None, None, None
        unquote = lambda text: text[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
        for line in (folder / (name + ".po")).read_text(encoding="utf-8").splitlines() + [""]:
            if line.startswith("msgid "):
                if msgid and msgstr:
                    entries[(bpy.app.translations.contexts.default, msgid)] = msgstr
                msgid, msgstr, field = unquote(line[6:]), "", "id"
            elif line.startswith("msgstr "):
                msgstr, field = unquote(line[7:]), "str"
            elif line.startswith('"') and field:
                if field == "id":
                    msgid += unquote(line)
                else:
                    msgstr += unquote(line)
            elif not line.strip():
                if msgid and msgstr:
                    entries[(bpy.app.translations.contexts.default, msgid)] = msgstr
                msgid, msgstr, field = None, None, None
        bpy.app.translations.register("angelo_qa_looks", {self.language: entries})
        return len(entries)

    # The page ---------------------------------------------------------------------------------------

    def place(self):
        window = bpy.context.window_manager.windows[0]
        area = next((a for a in window.screen.areas if a.type == 'PREFERENCES'), None)
        if area is None:
            area = max(window.screen.areas, key=lambda a: a.width * a.height)
            area.ui_type = 'PREFERENCES'
        region = next(r for r in area.regions if r.type == 'WINDOW')
        return window, area, region

    def redraw(self):
        from angelo_agent import external_ui
        external_ui._redraw()

    def hit(self, action, value):
        from angelo_agent import providers_page_host as page
        window, area, region = self.place()
        plan = page.plan_for(region)
        rect = next((r for r, a, v in (plan.hits if plan else ()) if a == action and v == value), None)
        return window, area, region, rect

    def capture(self, name):
        window, area, region = self.place()
        path = self.out / ("external-apps-%s-%s-%s.png" % (name, self.language, self.size))
        with bpy.context.temp_override(window=window):
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
            bpy.ops.screen.screenshot(filepath=str(path))
        self.report["screenshots"].append(str(path))
        self.report.setdefault("looks", {})[name] = {"width": window.width, "height": window.height}

    # States -----------------------------------------------------------------------------------------

    def enter(self, name):
        from angelo_agent import external_host, external_setup, external_ui, managed_policy
        from angelo_agent.display_text import Text
        from angelo_agent.external_cli import PIPE_TAKEN
        from angelo_agent.external_clients import APP_NAMES, AppRegistry, record_reported
        registry = AppRegistry(self.state_directory)

        def connect(app, client=None):   # Each state starts from no app connected and leaves none behind.
            client = registry.connect(app, client)
            self.restore.append(lambda: registry.disconnect(client))
            return client

        def result(app, outcome):
            external_ui.results[app] = outcome
            self.restore.append(lambda: external_ui.results.pop(app, None))

        if name == "connected":
            connect("codex")
            client = connect("other", "mcp-app")
            record_reported(self.state_directory, client, {"name": "zed", "title": "Zed"})
            result("claude_code", (True, external_ui.ADDED_SESSION, {"app": APP_NAMES["claude_code"]}))
        elif name == "unavailable":
            failure = Text(external_host.UNAVAILABLE, reason=Text(PIPE_TAKEN))   # The listener's own words for it.
            original = external_host.status_text
            external_host.status_text = lambda: failure
            self.restore.append(lambda: setattr(external_host, "status_text", original))
        elif name == "managed":
            original = managed_policy.current
            locked = dataclasses.replace(original(), allow_local_cli_access=False)
            managed_policy.current = lambda: locked
            self.restore.append(lambda: setattr(managed_policy, "current", original))
        elif name == "copied":
            for app in ("claude_desktop", "cursor"):
                connect(app)
            # Connect's own failure path, with Windows' own words (untranslated, as the person's Windows says them).
            result("codex", external_setup.failure_line("codex", PermissionError(13, "Access is denied."),
                                                        external_ui.NOT_CHANGED))
        elif name == "configured":
            where = r"C:\Program Files\Angelo 2.1"
            replaced = {"installed": lambda app, *a, **k: app in external_ui.OFFERED,
                        "has_entry": lambda app, *a, **k: app == "claude_code",
                        "elsewhere": lambda app, *a, **k: where if app == "claude_code" else ""}
            for attribute, stand_in in replaced.items():
                original = getattr(external_setup, attribute)
                setattr(external_setup, attribute, stand_in)
                self.restore.append(lambda attribute=attribute, original=original:
                                    setattr(external_setup, attribute, original))
        self.redraw()

    def leave(self):
        while self.restore:
            self.restore.pop()()
        self.redraw()

    # The timer --------------------------------------------------------------------------------------

    def tick(self):
        import qa_hit
        import qa_input
        import view_scroll
        from angelo_agent import external_host, preferences_ui, ui
        if self.phase == "open":
            self.report["catalogue_entries"] = self.catalogue()
            preferences_ui.select()
            self.place()
            self.redraw()
            self.phase, self.since = "scroll", time.monotonic()
            return 1.0
        if self.phase == "scroll":
            window, area, region, rect = self.hit("toggle", "allow_local_cli")
            if rect is None and time.monotonic() - self.since < 20:
                view_scroll.down(window, area, region, 600)
                return 0.3
            if rect is None:
                raise AssertionError("The External AI apps card's access switch is not drawn")
            if not (0 <= rect[1] and rect[1] + rect[3] <= region.height):
                (view_scroll.down if rect[1] < 0 else view_scroll.up)(window, area, region, region.height // 2)
                return 0.3
            if not ui.preferences().allow_local_cli:
                qa_input.press(window, *qa_hit.point(qa_hit.PIXELS, region, rect))   # The person's own press.
            self.phase, self.since = "listening", time.monotonic()
            return 0.3
        if self.phase == "listening":
            if str(external_host.status_text()) != external_host.LISTENING and time.monotonic() - self.since < 20:
                return 0.3
            self.check("looks_access_listens", str(external_host.status_text()) == external_host.LISTENING)
            window, _area, _region = self.place()   # Asked size vs what Blender reports (pixels, scaled on Windows).
            self.report["window"] = {"asked": self.size, "pixels": "%dx%d" % (window.width, window.height)}
            self.phase = "state"
            return 0.1
        if self.phase == "state":
            if not self.states:
                self.report["success"] = all(self.report["checks"].values())
                return self.finish()
            self.enter(self.states[0])
            # What the state is about, in view: the connected rows, else the access switch (UI audit: the shots
            # showed only the card's top).
            self.reveal = {"connected": ("mcp_disconnect", "other/mcp-app"),
                           "copied": ("mcp_disconnect", "cursor"),
                           "configured": ("mcp_connect", "codex")}.get(self.states[0], ("toggle", "allow_local_cli"))
            self.phase, self.since = "reveal", time.monotonic()
            return 0.8
        if self.phase == "reveal":
            window, area, region, rect = self.hit(*self.reveal)
            if rect is not None and not (0 <= rect[1] and rect[1] + rect[3] <= region.height) \
                    and time.monotonic() - self.since < 10:
                (view_scroll.down if rect[1] < 0 else view_scroll.up)(window, area, region, region.height // 3)
                return 0.3
            if self.states[0] in NOTICE_STATES and not self.lifted:   # The notice sits above the switch: in view.
                self.lifted = True
                view_scroll.up(window, area, region, region.height // 4)
                return 0.5
            self.lifted = False
            self.phase = "shot"
            return 0.5
        if self.phase == "shot":
            self.capture(self.states.pop(0))
            self.leave()
            self.phase = "state"
            return 0.3
        return 0.3
