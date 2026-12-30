# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The update notice and the small result notices, as corner cards (``card_host``).

The update notice follows the update through its phases (``live``, the
``update_ready`` module, says which one):

* **notify**: "Angelo 1.1 is available", the release's highlights, Download
  (opens the link in the browser), Release notes, Later (three days; one day
  for a critical update) and Skip this version (not offered for a critical
  update or an unsupported version). Shown when this install can't update
  itself, with one line saying why.
* **two options**: when the feed has a newer release line, the card always shows
  the person's own version and that line side by side: the update of their line
  (or "You're up to date"), and the newer line, which Angelo fetches only when
  they press Update. Stay on Angelo 1.0 keeps that line quiet. The feed's
  ``recommended`` puts the newer line first and says so; it installs nothing.
* **downloading** / **preparing**: a progress bar, or a spinner while the new
  version is unpacked and verified. Shown only when the person asked (Check
  for Updates…, the status-bar item); an automatic check stays quiet.
* **ready**: "Angelo 1.1 is ready" and **Restart to Update**, which is disabled
  with the reason while work a restart would stop is running (``work_guard``).
* **restarting**: a spinner until Angelo quits.

It never takes the keyboard or blocks the 3D view. ``NoticeCard`` is the same
card with a message and one or two buttons: the result of "Check for Updates…"
and the confirmation after a crash report was sent.

Text is translated where it is laid out (``ui_text``). The highlights come from Angelo's signed feed and
go through the interface translations too: a line that matches a catalogue entry (the bundled release's
lines are extracted) is shown translated, any other line stays English.
"""

from pathlib import Path

from . import app_version, card_kit as kit, update_card_addons, update_feed
from .ui_text import file_text, iface_, n_

ADDON_REASONS = update_card_addons.ADDON_REASONS

TITLE = n_("Angelo {version} is available")
TITLE_IMPORTANT = n_("Angelo {version} is an important update")
TITLE_DOWNLOADING = n_("Downloading Angelo {version}")
TITLE_PREPARING = n_("Getting Angelo {version} ready")
TITLE_READY = n_("Angelo {version} is ready")
TITLE_RESTARTING = n_("Restarting Angelo")
SUBTITLE = n_("You have Angelo {current}.")
SUBTITLE_IMPORTANT = n_("This update contains important fixes. You have Angelo {current}.")
SUBTITLE_UNSUPPORTED = n_("Angelo {current} is no longer supported. Please update.")
SUBTITLE_PREPARING = n_("Angelo is checking the new version. This takes a minute.")
SUBTITLE_READY = n_("Restart Angelo to finish updating. Your file opens again afterwards.")
SUBTITLE_RESTARTING = n_("Angelo opens again in a moment.")
PROGRESS = n_("{done} MB of {total} MB")
DOWNLOAD, RELEASE_NOTES, LATER, SKIP = n_("Download"), n_("Release notes"), n_("Later"), n_("Skip this version")
RESTART, HIDE = n_("Restart to Update"), n_("Hide")
UPDATE, STAY = n_("Update"), n_("Stay on Angelo {line}")
TITLE_RECOMMENDED = n_("We recommend moving to Angelo {version}")
OPTION, OPTION_RECOMMENDED = n_("Angelo {version}"), n_("Angelo {version} (recommended)")
OPTION_UP_TO_DATE = n_("You're up to date. This version keeps getting fixes.")
OPTION_UPDATE = n_("An update to your version, which keeps getting fixes.")
OPTION_LATER = n_("A newer version. Your chats, snapshots and sign-ins come with you.")
# Why Angelo can't install this update itself (notify phase), by ``update_ready.unsupported_reason``.
WHY_MANUAL = {
    "location": n_("To get updates automatically, move Angelo to your Applications folder and open it from there."),
    "location_windows": n_("This copy of Angelo can't update itself. Install Angelo with its installer to get "
                           "updates automatically."),
    "permission": n_("An administrator installed Angelo here, so Angelo can't update itself."),
    "machine": n_("Angelo is installed for all users of this computer, so an administrator installs its updates."),
    "failed": n_("Angelo couldn't prepare this update by itself. Download it to install it."),
    # Linux (update_stage_linux.support): each says why, and the download is the way on.
    "location_linux": n_("This copy of Angelo can't update itself where it is. Download the update and extract it "
                         "into a folder of your own to install it."),
    "shared": n_("Other people can change this Angelo folder, so Angelo won't replace it by itself. Download the "
                 "update to install it."),
    "untrusted": n_("This copy of Angelo has no key to check Linux updates with, so it doesn't install them by "
                    "itself. Download the update to install it."),
    "modified": n_("This Angelo folder holds files that aren't part of Angelo, and an automatic update would remove "
                   "them. Download the update to install it."),
}
# Linux: what the installer's two-rename fallback leaves beside the install until the swap is done (a stop between
# the renames leaves them for the person): the kept previous folder's name and a note, in the person's language.
KEPT_NAME = n_("{name} (previous)")
NOTE_NAME = n_("{name} - update interrupted.txt")
NOTE_LINES = (n_("Angelo was being updated to {version} when the update stopped."),
              n_("Your previous Angelo is in: {previous}"),
              n_("To use it again, rename that folder back to: {folder}"))


def linux_recovery(root, version):
    """``(kept folder, note file, note text)`` for the Linux installer's fallback, in the person's language and in
    reading order (``file_text``: they are a file system's names and a file's text, never drawn by Blender). Names
    that exist already are never reused (a number is added) and the note always ends in ``.txt``. Angelo records the
    two paths (``update_flow.record_recovery``) and finds them again by that record, never by their translated text."""
    root = Path(root)

    def free(template, extension=""):
        name = file_text(template, name=root.name).replace("/", "-").strip()
        if extension and not name.endswith(extension):
            name += extension
        stem = name[:-len(extension)] if extension else name
        candidate, number = root.parent / name, 2
        while candidate.exists() or candidate.is_symlink():
            candidate, number = root.parent / ("%s %d%s" % (stem, number, extension)), number + 1
        return candidate
    kept, note = free(KEPT_NAME), free(NOTE_NAME, ".txt")
    text = "".join(file_text(line, version=app_version.display(version), previous=str(kept), folder=str(root)) + "\n"
                   for line in NOTE_LINES)
    return str(kept), str(note), text


# Why Restart to Update waits (ready phase), by ``work_guard`` reason.
WHY_WAIT = {
    "scene": n_("You can restart when the chat waiting for its scene finishes: switch back to that scene, or stop "
                "the chat."),
    "agent": n_("You can restart when the agent finishes its task."),
    "preview": n_("You can restart after you accept or discard the agent's preview."),
    "flow": n_("You can restart when the Generation Flow run finishes."),
    "generation": n_("You can restart when the current generation finishes."),
    "job": n_("You can restart when the render, bake or export finishes."),
    "render": n_("You can restart when the render, bake or export finishes."),
    "task": n_("You can restart when the current background task finishes."),
    "interaction": n_("You can restart when you finish using the current tool."),
    "unknown": n_("You can restart when Angelo finishes its current work."),
}
WIDTH = 392
MB = 1000 * 1000


def open_link(url):
    """The one place the notices leave the app, so window fixtures can record the link instead of opening a browser."""
    import bpy
    bpy.ops.wm.url_open(url=url)


def corner_plan(builder, region_w, region_h):
    """Places a built card at the 3D view's bottom-right corner, above an asset shelf covering the view's bottom
    (``UiState.bottom_inset``)."""
    s = builder.s
    inset = getattr(builder.ui, "bottom_inset", 0.0)
    top = min(inset + 20 * s + builder.height(), region_h - 10 * s)   # A card that cannot fit keeps its heading in view.
    return builder.place(region_w - builder.width - 20 * s, top, False, (region_w, region_h))


class UpdateCard(kit.BaseCard):
    kind, modal, priority, cancel_action = "update", False, 10, "later"

    def __init__(self, offer, current, decide, live=None, addons=None):
        """``decide(choice, offer)`` records "later" or "skip" (``update_check.Checker.snooze`` / ``skip``).

        ``live`` (``update_ready``) reports the phase and runs a restart; without it the card is the notice only.
        ``addons(offer)`` (``addon_compat_live.summary_for``) is the ``addon_compat.Summary`` for the version an
        offer installs, or None while there is none; without it the card says nothing about add-ons.
        """
        self.offer, self.current, self.decide, self.live, self.addons = offer, current, decide, live, addons
        self.addons_open = False

    @property
    def animated(self):
        return self.phase() in {"downloading", "preparing", "restarting"}

    def phase(self):
        """The phase of what Angelo prepares (``update_ready.target``)."""
        return self.live.phase(self._chosen()) if self.live is not None else "notify"

    def _chosen(self):
        return self.live.target(self.offer) if self.live is not None and self.offer.later is not None else self.offer

    def layout(self, view, region_w, region_h, scale, ui):
        return kit.fit(lambda size: corner_plan(self._build(view, size, region_w, ui), region_w, region_h),
                       region_w, region_h, scale)

    def _heading(self, b, title, subtitle):
        scale = b.s
        icon = 40 * scale
        b.icon("update", b.pad, b.y, 40)
        text_x = b.pad + icon + 14 * scale
        text_w = b.width - text_x - b.pad - 20 * scale
        top = b.y
        b.paragraph(title, 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
        b.paragraph(subtitle, 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
        b.y = max(b.y, top + icon) + 12 * scale

    def _build(self, view, scale, region_w, ui):
        width = min(WIDTH * scale, region_w - 40 * scale)
        b = kit.Builder(view, scale, width, ui, padding=22)
        phase = self.phase()
        version = app_version.display(self.offer.release.version)
        later = self.offer.newer_line
        if phase == "restarting":
            self._heading(b, iface_(TITLE_RESTARTING), iface_(SUBTITLE_RESTARTING))
            b.spinner(b.width - b.pad - 10 * scale, b.pad + 20 * scale, 9)
            return b
        if later is not None:
            self._build_options(b, later)
            self._addons(b, self._chosen())
        elif phase in {"downloading", "preparing"}:
            self._build_progress(b, phase, version)
        elif phase == "ready":
            self._build_ready(b, version)
        else:
            self._build_notice(b, version)
        b.gap(6)
        progress = phase in {"downloading", "preparing"}
        if later is not None:   # Stay is about the newer line, whatever the own update is.
            left = [] if self.offer.unsupported else [("skip", None, self._skip_label(), "ghost", True)]
        else:
            left = [] if self.offer.critical or progress else [("skip", None, self._skip_label(), "ghost", True)]
        b.buttons([("later", None, iface_(HIDE if progress else LATER), "ghost", True)], left=left)
        b.close_button("later")
        return b

    def _skip_label(self):
        if self.offer.newer_line is not None:
            return iface_(STAY, line=update_feed.line_of(self.current))
        return iface_(SKIP)

    def _build_notice(self, b, version):
        offer, current = self.offer, app_version.display(self.current)
        title = iface_(TITLE_IMPORTANT if offer.critical else TITLE, version=version)
        subtitle = (iface_(SUBTITLE_UNSUPPORTED, current=current) if offer.unsupported
                    else iface_(SUBTITLE_IMPORTANT if offer.critical else SUBTITLE, current=current))
        self._heading(b, title, subtitle)
        self._highlights(b)
        why = self.live.unsupported_reason(offer) if self.live is not None else ""
        if why in WHY_MANUAL:
            b.paragraph(iface_(WHY_MANUAL[why]), 12.5, kit.MUTED, leading=1.45)
            b.gap(8)
        if offer.download is not None:
            b.buttons([("notes", None, iface_(RELEASE_NOTES), "secondary", True),
                       ("download", None, iface_(DOWNLOAD), "primary", True)])
        else:  # No build for this platform in the feed: the release page is the way forward.
            b.buttons([("notes", None, iface_(RELEASE_NOTES), "primary", True)])

    def _build_options(self, b, later):
        """The person's own version and the newer line, side by side; the recommended one first. Each side follows
        its own preparation: Angelo prepares the one the person's choice says (``update_ready.target``)."""
        offer, recommended, current = self.offer, later.release.recommended, app_version.display(self.current)
        chosen = self._chosen()
        ready = self.phase() == "ready"
        version = app_version.display(chosen.release.version)
        if ready:
            title = iface_(TITLE_IMPORTANT if chosen.critical else TITLE_READY, version=version)
        elif offer.critical and not offer.choice:
            title = iface_(TITLE_IMPORTANT, version=app_version.display(offer.release.version))
        else:
            name = app_version.display(later.release.version)
            title = iface_(TITLE_RECOMMENDED if recommended else TITLE, version=name)
        subtitle = SUBTITLE_UNSUPPORTED if offer.unsupported else SUBTITLE
        self._heading(b, title, iface_(subtitle, current=current))
        options = [lambda: self._own_option(b), lambda: self._later_option(b, later)]
        for draw in reversed(options) if recommended else options:
            draw()
            b.gap(10)

    def _option_text(self, b, name, detail):
        b.paragraph(name, 14.5, kit.TEXT, leading=1.3)
        b.paragraph(detail, 12.5, kit.MUTED, leading=1.45)
        b.gap(4)

    def _is_chosen(self, offer):
        return self._chosen().release.version == offer.release.version

    def _option_phase(self, b, offer, name):
        """The side Angelo prepares while it is being prepared or is ready, with the only Restart to Update on the
        card; the other side is text. False when neither applies."""
        if not self._is_chosen(offer):
            return False
        phase = self.live.phase(offer) if self.live is not None else "notify"
        if phase in {"downloading", "preparing"}:
            done, total = self.live.progress(offer)
            detail = (iface_(PROGRESS, done="%d" % (done // MB), total="%d" % max(1, total // MB))
                      if phase == "downloading" else iface_(SUBTITLE_PREPARING))
            self._option_text(b, name, detail)
            return True
        if phase == "ready":
            self._option_text(b, name, iface_(SUBTITLE_READY))
            wait = self.live.wait_reason()
            b.buttons([("restart", None, iface_(RESTART), "primary", not wait)])
            if wait:
                b.gap(8)
                b.paragraph(iface_(WHY_WAIT.get(wait, WHY_WAIT["unknown"])), 12.5, kit.MUTED, leading=1.45)
            return True
        return False

    def _own_option(self, b):
        offer = self.offer
        if offer.choice:
            self._option_text(b, iface_(OPTION, version=app_version.display(self.current)), iface_(OPTION_UP_TO_DATE))
            return
        name = iface_(OPTION, version=app_version.display(offer.release.version))
        if self._option_phase(b, offer, name):
            return
        self._option_text(b, name, iface_(SUBTITLE_IMPORTANT, current=app_version.display(self.current))
                          if offer.critical else iface_(OPTION_UPDATE))
        if not self._is_chosen(offer):
            return   # The person chose the newer line; this side comes back if they change their mind.
        why = self.live.unsupported_reason(offer) if self.live is not None else ""
        if why in WHY_MANUAL:
            b.paragraph(iface_(WHY_MANUAL[why]), 12.5, kit.MUTED, leading=1.45)
            b.gap(8)
        buttons = [("notes", None, iface_(RELEASE_NOTES), "secondary", True)]
        if offer.download is not None:
            buttons.append(("download", None, iface_(DOWNLOAD), "primary", True))
        b.buttons(buttons)

    def _later_option(self, b, later):
        recommended, version = later.release.recommended, app_version.display(later.release.version)
        name = iface_(OPTION_RECOMMENDED if recommended else OPTION, version=version)
        if self._option_phase(b, later, name):
            return
        self._option_text(b, name, iface_(OPTION_LATER))
        if later.release.highlights:
            b.bullets([iface_(line) for line in later.release.highlights[:3]], size=13, color=kit.MUTED)
            b.gap(6)
        why = self.live.unsupported_reason(later) if self.live is not None else ""
        if why in WHY_MANUAL:
            b.paragraph(iface_(WHY_MANUAL[why]), 12.5, kit.MUTED, leading=1.45)
            b.gap(8)
        style = "primary" if recommended or self.offer.choice else "secondary"
        buttons = [("notes", "later", iface_(RELEASE_NOTES), "secondary", True)]
        if later.download is not None:
            buttons.append(("accept", None, iface_(UPDATE), style, True) if why == "choice"
                           else ("download", "later", iface_(DOWNLOAD), style, True))
        b.buttons(buttons)

    def _build_progress(self, b, phase, version):
        title = TITLE_DOWNLOADING if phase == "downloading" else TITLE_PREPARING
        done, total = self.live.progress(self.offer)
        subtitle = (iface_(PROGRESS, done="%d" % (done // MB), total="%d" % max(1, total // MB))
                    if phase == "downloading" else iface_(SUBTITLE_PREPARING))
        self._heading(b, iface_(title, version=version), subtitle)
        if phase == "downloading":
            b.progress(done / total if total else 0.0)
        else:
            b.spinner(b.width - b.pad - 10 * b.s, b.pad + 20 * b.s, 9)
        b.gap(14)
        b.buttons([("notes", None, iface_(RELEASE_NOTES), "secondary", True)])

    def _build_ready(self, b, version):
        title = TITLE_IMPORTANT if self.offer.critical else TITLE_READY
        self._heading(b, iface_(title, version=version), iface_(SUBTITLE_READY))
        self._highlights(b)
        wait = self.live.wait_reason()
        b.buttons([("notes", None, iface_(RELEASE_NOTES), "secondary", True),
                   ("restart", None, iface_(RESTART), "primary", not wait)])
        if wait:
            b.gap(8)
            b.paragraph(iface_(WHY_WAIT.get(wait, WHY_WAIT["unknown"])), 12.5, kit.MUTED, leading=1.45)

    def _highlights(self, b):
        if self.offer.release.highlights:
            b.bullets([iface_(line) for line in self.offer.release.highlights[:3]], size=13, color=kit.MUTED)
            b.gap(6)
        self._addons(b, self.offer)

    def _summary(self, offer):
        if self.addons is None:
            return None
        try:
            return self.addons(offer)
        except Exception as error:   # The card never fails over what it can say about add-ons.
            print("Angelo: add-on check:", error)
            return None

    def _addons(self, b, offer):
        """The person's add-ons that are not yet known to work on the version ``offer`` installs."""
        update_card_addons.section(b, self._summary(offer), offer.release.version, self.addons_open)

    def act(self, action, value, host):
        if self.phase() == "restarting":
            return
        later = self.offer.newer_line
        chosen = later if value == "later" else self.offer
        if action == "download" and chosen.download is not None:
            open_link(chosen.download.url)
            self.decide("later", self.offer)
            host.close("download")
        elif action == "accept" and self.live is not None and later is not None:
            if self.live.accept(later, self.offer) is False:
                host.close("superseded")
        elif action == "notes":
            open_link(chosen.release.notes_url)
        elif action == "addons":
            self.addons_open = not self.addons_open
            host.redraw()
        elif action == "restart" and self.live is not None:
            self.live.restart(self.offer, host)
        elif action in {"later", "skip"}:
            self.decide(action, later if action == "skip" and later is not None else self.offer)
            host.close(action)

    def version(self):
        addons = (self.addons_open, self._summary(self._chosen()))
        if self.live is None:
            return self.offer.release.version, addons
        later = self.offer.newer_line
        done, total = self.live.progress(self._chosen())
        step = int(100 * done / total) if total else 0
        return (self.offer.release.version, self.phase(), step, self.live.wait_reason(),
                self.live.unsupported_reason(self.offer), later and self.live.unsupported_reason(later), addons)


class NoticeCard(kit.BaseCard):
    """A message with up to two buttons. ``buttons`` is ``[(action, label, style)]``; ``on_action(action, host)``."""

    kind, modal, priority, cancel_action = "notice", False, 30, "close"

    def __init__(self, icon, title, body, buttons=(), on_action=None, lifetime=0):
        self.icon, self.title, self.body, self.buttons = icon, title, body, tuple(buttons)
        self.on_action, self.lifetime = on_action, lifetime

    def layout(self, view, region_w, region_h, scale, ui):
        return kit.fit(lambda size: corner_plan(self._build(view, size, region_w, ui), region_w, region_h),
                       region_w, region_h, scale)

    def _build(self, view, scale, region_w, ui):
        width = min(WIDTH * scale, region_w - 40 * scale)
        b = kit.Builder(view, scale, width, ui, padding=22)
        width = b.width   # A side strip over the view may narrow it (card_room).
        icon = 40 * scale
        b.icon(self.icon, b.pad, b.y, 40)
        text_x = b.pad + icon + 14 * scale
        text_w = width - text_x - b.pad - 20 * scale
        top = b.y
        b.paragraph(self.title, 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
        if self.body:
            b.paragraph(self.body, 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
        b.y = max(b.y, top + icon)
        if self.buttons:
            b.gap(14)
            b.buttons([(action, None, label, style, True) for action, label, style in self.buttons])
        b.close_button("close")
        return b

    def act(self, action, value, host):
        if self.on_action is not None:
            self.on_action(action, host)
        if action == "close":
            host.close("closed")

    def opened(self, host):
        if self.lifetime:
            host.after(self.lifetime, lambda: host.close("expired"))
