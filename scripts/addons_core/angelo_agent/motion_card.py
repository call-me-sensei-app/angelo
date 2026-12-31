# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Motion from Words card (``card_host``): describe what the character does, get it on the rig as an action.

Contract: doc/angelo/ai_motion.rst, "The card". Opened by ``angelo.ai_motion`` from the chat bar's + menu (Rig) and
F3. Drawn with ``card_kit``; its phases:

* **checking**: the one capability check (``motion_capability``) on a worker thread, a moment;
* **unavailable**: what this computer lacks, in plain words (no download, no degraded mode);
* **setup**: each licence to accept (with Read), the download's size and Built with Meta Llama 3; Download starts
  only when every licence is accepted (``motion_install.Installer``), then the private runtime (``motion_runtime``);
* **downloading** / **failed download**: progress, Stop keeps what arrived;
* **compose** (centred, modal): the character (the selected rig, or the rig of a selected mesh), the steps (text and
  seconds each), where it goes (its own way, along a selected curve, or to a selected object) and root motion; Make
  the motion is the person's approval of exactly that MOTION job, through the agent's own admission;
* **running** (corner): the job's progress; Stop cancels it, Close leaves it running;
* **done** / **failed** (corner): the checks measured on the rig, Make Another (a new seed), or the reason.
"""

import threading

import bpy
from bpy.types import Operator

from . import card_kit as kit, motion_text as T, ui_kit_field as field
from .motion_target import _humanoid, character, destination  # noqa: F401  (split for size: rig and target)
from .ui_text import iface_

WIDTH, CORNER_WIDTH = 560, 400
SECOND_CHOICES = (2, 3, 4, 6, 8, 10)
BIG_WHEEL = 50e6   # Bytes: a package this big shows its own download progress (torch is about 2.5 GB).
WARN, ERROR = "warn", "error"   # i18n: notice kinds (ui_kit_status), never shown


def switch_card(host, scope, card):
    """Keep the launching scene and rig when switching between the pose strip and a gap."""
    from . import card_host
    if not scope.holds(card.rig_object()):
        raise ValueError("the character has left the scene")
    host.close()
    card_host.request(card, scope=scope)
    card_host.pump(lambda: True)


class MotionCard(kit.BaseCard):
    kind, priority, cancel_action, default_action, outside_dismisses = "ai_motion", 50, "close", None, False
    # Generate submits a job on its window's scene: only while that is the card's own (card_scene).
    scene_actions = frozenset({"generate"})
    pack = engine = "kimodo"   # What it downloads and runs (motion_models.PACKS, motion_runtime).
    T = T                      # Its words (motion_text); a sibling card brings its own.

    def __init__(self, rig, where):
        self.phase, self.error, self._version = "checking", "", 0
        from .card_identity import Ref
        # Character and destination held by identity, never by name (doc/angelo/ui_kit.rst, card_identity).
        self._rig, (self.where_kind, where_block) = Ref(rig), where
        self._where = Ref(where_block if not isinstance(where_block, str) else None)
        self.verdict, self.accepted, self.setup = None, {}, None
        self.steps = [[field.FieldState(text="", editing=True), 4]]
        self.root_motion, self.seed, self.job, self.record = "KEEP", 0, None, None
        self.applying = self.playing = self.start_pose_snap = self.end_pose_snap = self._real_rig = None
        self._apply_target = self.start_frame = self._play_restore_frame = None
        self.apply_notice, self.local_bundle_field = "", field.FieldState(text="", editing=False)
        self.local_importing = self.keep_poses = self.comparing_previous = self.ggml_capable = False
        self.humanoid = _humanoid(rig)
        if self.engine is None:   # Direct pose editing needs no hardware probe, text fields or model setup.
            self.phase, self.steps, self.base = "compose", [], None
            return
        from . import motion_install
        self.base = motion_install.root()   # Main thread: it asks bpy; the check below runs on a worker (NIT 3).
        threading.Thread(target=self._check, daemon=True, name="angelo-motion-check").start()

    @property
    def rig(self): return self._rig.name
    @rig.setter
    def rig(self, name):
        from .card_identity import Ref
        self._rig = Ref(bpy.data.objects.get(name) if name else None)
    @property
    def where(self): return self._where.name
    def rig_object(self): return self._rig.get()
    def where_object(self): return self._where.get()

    def editor_fields(self):
        return (self.local_bundle_field,) if self.phase == "setup_local" else (fs for fs, _ in self.steps)

    # -- state ---------------------------------------------------------------------------------------------
    def _check(self):
        from . import motion_capability, motion_card_extras, motion_install, motion_models, motion_runtime
        base = self.base
        if base is None:   # No folder to download into: said as such, never as a missing graphics card (NIT 7).
            self.verdict, self.phase = motion_capability.Verdict("", False, (("no_folder", {}),)), "unavailable"
            return
        try:
            facts = motion_capability.probe(str(base))
            sizes = {p: motion_models.pack_size(p) / 1e9 for p in motion_models.PACKS}
            self.verdict, ready, phase_override = motion_card_extras.resolve_card_readiness(self, base, facts, sizes)
        except Exception as error:   # noqa: BLE001 - never stuck on "Checking": said on the card instead.
            self.verdict = motion_capability.Verdict("", False, (("check_failed", {"error": type(error).__name__}),))
            self.phase = "unavailable"
            return
        from . import motion_setup
        running = motion_setup.current(self.pack)
        if running is not None:   # Closed during its setup and opened again: the same download, never a second one.
            self.setup, self.phase = running, "downloading"
            return
        self.phase = phase_override if phase_override is not None else (
            "unavailable" if self.verdict is None or not self.verdict.ok else ("compose" if ready else "setup"))

    @property
    def modal(self):
        return self.phase in {"checking", "unavailable", "setup", "setup_local", "compose", "confirm_remove", "removing"}

    @property
    def animated(self):
        return self.phase in {"checking", "downloading", "running", "removing"} or bool(self.local_importing)

    def version(self):
        progress = round(self.record.get("progress", 0.0), 3) if self.record else 0
        state = self.setup.state if self.setup is not None else {}
        if self.phase == "downloading" and state.get("phase") in ("done", "failed", "cancelled"):
            if state["phase"] == "done":
                self.phase = "compose"
            else:
                self.phase, self.error = "download_failed", state.get("error") or "io"
        return (self._version, self.phase, progress, state.get("phase"), state.get("done"),
                tuple((fs.text, fs.editing, s) for fs, s in self.steps))

    # -- layout --------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        from .update_card import corner_plan
        if self.modal:
            def plan(size):   # Taller than the window: its body scrolls, at the person's own scale (S13).
                b = self._centred(view, size, region_w, ui)
                b.limit(region_h - 32 * size)
                top = min(region_h - 16 * b.s, (region_h + b.height()) / 2)
                return b.place((region_w - b.width) / 2, top, True, (region_w, region_h))
            return kit.fit(plan, region_w, region_h, scale)

        def corner(size):   # The same at the person's scale: a short window scrolls its words, never shrinks it.
            b = self._corner(view, size, region_w, ui)
            b.limit(region_h - 30 * size)
            return corner_plan(b, region_w, region_h)
        return kit.fit(corner, region_w, region_h, scale)

    def _heading(self, b, icon, title, subtitle):
        top = b.y
        b.icon(icon, b.pad, b.y, 40)
        text_x = b.pad + 54 * b.s
        text_w = b.width - text_x - b.pad - 24 * b.s
        b.paragraph(title, 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
        if subtitle:
            b.paragraph(subtitle, 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
        b.y = max(b.y, top + 40 * b.s) + 14 * b.s

    def _label(self, b, text):
        b.paragraph(text, 12.5, x=b.pad + 2 * b.s)
        b.y += 4 * b.s

    def _centred(self, view, scale, region_w, ui):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=26)
        getattr(self, "_draw_" + self.phase)(b)
        b.close_button("close")
        return b

    def _draw_checking(self, b):
        self._heading(b, "motion", iface_(self.T.TITLE), iface_(self.T.CHECKING))
        b.chip("running")

    def _draw_confirm_remove(self, b):
        from . import motion_capability, motion_ggml, motion_models
        pack_gb = motion_ggml.GGML_PACK_GB if self.pack == "kimodo_ggml" else motion_models.pack_size(self.pack) / 1e9
        size = "%.1f GB" % (pack_gb + motion_capability.RUNTIME_GB[self.engine])
        from .motion_card_actions import removal_busy
        self._heading(b, "alert", iface_(self.T.REMOVE_TITLE), iface_(self.T.REMOVE_WHY, size=size))
        busy = removal_busy(self)
        if busy:   # Never under a running job or download (it would fail mid-way): said, Remove off.
            b.gap(10)
            b.notice(WARN, iface_(self.T.REMOVE_BUSY))
        b.gap(10)
        b.buttons([("cancel_remove", None, iface_(self.T.CANCEL), "secondary", True),
                   ("remove_confirmed", None, iface_(self.T.REMOVE_CONFIRM), "primary", not busy)])

    def _draw_removing(self, b):
        self._heading(b, "motion", iface_(self.T.REMOVING), "")
        b.chip("running")

    def remove_row(self, b):
        """Remove Models… (S15): the downloaded models and engine, freed from this disk after a confirmation."""
        b.buttons([("remove_models", None, iface_(self.T.REMOVE), "ghost", True)], align="left", size=12, height=26)
        b.gap(4)

    def _draw_unavailable(self, b):
        self._heading(b, "alert", iface_(self.T.CANT_RUN), iface_(self.T.CANT_RUN_WHY))
        missing = self.verdict.missing if self.verdict else (("nvidia_gpu", {}),)
        b.bullets([iface_(self.T.MISSING.get(code, code), **details) for code, details in missing])
        b.gap(18)
        b.buttons([("close", None, iface_(self.T.CLOSE), "primary", True)])

    def _draw_setup_local(self, b):
        from . import motion_card_local; motion_card_local.draw_setup_local(self, b)

    def _draw_setup(self, b):
        from . import motion_models
        size = "%.1f GB" % (motion_models.pack_size(self.pack) / 1e9)
        self._heading(b, "motion", iface_(self.T.SETUP), iface_(self.T.SETUP_WHY, size=size))
        b.scroll_begin("setup")   # Scrolls at the person's scale when the window is short (break-it S13).
        for licence in motion_models.pack_licences(self.pack):
            b.checkbox("accept", licence.id, iface_(self.T.ACCEPT, licence=licence.title), bool(self.accepted.get(
                licence.id)), whole=True)   # Accepting a licence: only wholly in view (disclosure_gate, 2.2.0).
            b.caption(iface_(licence.summary), 12, x=b.pad + 30 * b.s, width=b.inner - 30 * b.s)
            b.covers("accept", licence.id)   # Its terms summary in view with it, or no acceptance (disclosure_gate).
            b.buttons([("read", licence.id, iface_(self.T.READ), "ghost", True)], align="left", size=12.5, height=28)
            b.gap(14)   # Read belongs to the licence above it.
        for licence in motion_models.pack_licences(self.pack):   # "Built with Meta Llama 3" where a licence asks:
            if licence.attribution:                              # the licence's own words, never translated.
                b.paragraph(licence.attribution, 12, kit.MUTED)
        ready = motion_models.installable(self.pack)
        if not ready:
            b.gap(10)
            b.notice(WARN, iface_(self.T.NOT_READY))
        if self.error:
            b.gap(10)
            b.notice(ERROR, self.error)
        b.gap(18)
        everything = all(self.accepted.get(l.id) for l in motion_models.pack_licences(self.pack))
        b.buttons([("close", None, iface_(self.T.CANCEL), "secondary", True),
                   ("download", None, iface_(self.T.DOWNLOAD), "primary", ready and everything)])
        b.scroll_end()   # Its buttons scroll with the licences: a short view never pins them over the room a licence
        # group needs to be accepted whole (review ce3a73892c5 MUST 6); Escape still cancels.

    def _draw_compose(self, b):
        from . import motion_card_extras as extras
        self._heading(b, "motion", iface_(self.T.TITLE), iface_(self.T.SUBTITLE))
        rig = self.rig_object()
        if rig is None:
            b.notice(WARN, iface_(self.T.NO_CHARACTER))
            b.gap(18)
            extras.draw_no_character_actions(b)
            return
        self._label(b, iface_(self.T.CHARACTER))
        extras.draw_character_picker(b, self, rig)
        if not self.humanoid:
            b.gap(8)
            b.notice(WARN, iface_(self.T.NOT_HUMANOID, name=rig.name))
            b.gap(18)
            extras.draw_no_character_actions(b)
            return
        b.gap(12)
        b.scroll_begin("compose")
        self._label(b, iface_(self.T.STEPS))
        for index, (fs, seconds) in enumerate(self.steps):
            placeholder = self.T.FIRST_PLACEHOLDER if index == 0 else self.T.NEXT_PLACEHOLDER
            b.text_field("field", str(index), fs, placeholder=iface_(placeholder))
            b.gap(4)
            extras.draw_step_duration(b, index, seconds, SECOND_CHOICES)
            if len(self.steps) > 1:
                b.buttons([("remove", str(index), iface_(self.T.REMOVE_STEP), "ghost", True)], align="left", size=12.5,
                          height=28)
            b.gap(8)
        from .job_motion_spec import MAX_SEGMENTS, MAX_TOTAL_SECONDS
        if len(self.steps) < MAX_SEGMENTS:
            b.buttons([("add", None, iface_(self.T.ADD_STEP), "secondary", True)], align="left", size=12.5, height=30)
        b.paragraph(iface_(self.T.TIP), 12, kit.MUTED)
        b.gap(12)
        self._label(b, iface_(self.T.WHERE))
        options = [("free", iface_(self.T.FREE))]
        if self.where_kind == "path":
            options.append(("path", iface_(self.T.ALONG, curve=self.where)))
        elif self.where_kind == "reach":
            options.append(("reach", iface_(self.T.TO, object=self.where)))
        b.segmented("where", options, self.where_choice())
        if len(options) == 1:
            b.paragraph(iface_(self.T.WHERE_NEEDS), 12, kit.MUTED)
        elif self.where_choice() == "reach":
            b.paragraph(iface_(self.T.WHERE_WHY_TO, object=self.where), 12, kit.MUTED)
        b.gap(12)
        self._draw_poses(b, rig)
        extras.draw_compose_options(b, self, rig)
        self._label(b, iface_(self.T.ROOT_MOTION))
        b.segmented("root", [(k, iface_(v)) for k, v in self.T.ROOT_LABELS.items()], self.root_motion)
        total = sum(s for _, s in self.steps)
        if total > MAX_TOTAL_SECONDS:
            b.gap(8)
            b.notice(WARN, iface_(self.T.TOO_LONG, seconds=int(MAX_TOTAL_SECONDS)))
        if self.error:
            b.gap(10)
            b.notice(ERROR, self.error)
        b.scroll_end()
        b.gap(12)
        self.remove_row(b)
        ready = all(fs.text.strip() for fs, _ in self.steps) and total <= MAX_TOTAL_SECONDS
        b.buttons([("close", None, iface_(self.T.CANCEL), "secondary", True),
                   ("generate", None, iface_(self.T.GENERATE), "primary", ready)])

    def pose_keys(self, rig):
        """(the rig's keyed frames inside the motion's span, the span's first and last frame, the frames a job keeps:
        all of them, or ``MAX_POSES`` spread evenly)."""
        from .job_motion_spec import MAX_POSES
        from . import card_scene, motion_between_card
        scene = card_scene.scene_of(self) or bpy.context.scene   # The card's own scene, whichever window shows it.
        fps = scene.render.fps / scene.render.fps_base
        first = scene.frame_current
        last = first + max(1, int(round(sum(s for _, s in self.steps) * fps)) - 1)
        inside = [f for f in motion_between_card.key_frames(rig) if first <= f <= last]
        if len(inside) <= MAX_POSES:
            return inside, first, last, inside
        step = (len(inside) - 1) / (MAX_POSES - 1)
        return inside, first, last, [inside[round(i * step)] for i in range(MAX_POSES)]

    def _draw_poses(self, b, rig):
        """Keep My Key Poses: the character's own keyed poses inside the motion, held by the model (whole body)."""
        inside, first, last, kept = self.pose_keys(rig)
        b.checkbox("poses", None, iface_(self.T.KEEP_POSES, count=len(inside)), self.keep_poses and bool(inside),
                   enabled=bool(inside))
        if not inside:
            text = iface_(self.T.KEEP_POSES_NONE, first=first, last=last)
        elif len(kept) < len(inside):
            text = iface_(self.T.KEEP_POSES_SOME, kept=len(kept), count=len(inside))
        else:
            text = iface_(self.T.KEEP_POSES_WHY, first=first, last=last)
        b.paragraph(text, 12, kit.MUTED, x=b.pad + 30 * b.s, width=b.inner - 30 * b.s)
        b.gap(12)

    def fields(self):
        """The values the running and done sentences fill in (a sibling card adds its own)."""
        return {"character": self.rig}

    def where_choice(self):
        return getattr(self, "_where_choice", self.where_kind)

    def _done_buttons(self, b):
        from . import motion_card_extras as extras
        extras.draw_done_controls(b, self)

    def _corner(self, view, scale, region_w, ui):
        b = kit.Builder(view, scale, min(CORNER_WIDTH * scale, region_w - 40 * scale), ui, padding=22)
        b.scroll_begin("corner")   # Its words scroll above its buttons when the window is short (break-it S13).
        if self.phase == "posing":
            from . import motion_card_extras as extras; extras.draw_posing_corner(b, self)
        elif self.phase == "downloading":
            state = self.setup.state if self.setup is not None else {"phase": "downloading", "done": 0, "total": 1}
            step = state.get("phase", "downloading")
            if step == "packages" and state.get("total"):
                self._heading(b, "motion", iface_(self.T.INSTALLING[step]), iface_(
                    self.T.INSTALLING_COUNT, done=state["done"], total=state["total"]))
                if state.get("file_total", 0) > BIG_WHEEL:   # A big wheel (torch): its own bytes move the bar.
                    b.progress(state["file_done"] / state["file_total"])
                else:
                    b.progress(state["done"] / max(state["total"], 1))
            elif step in self.T.INSTALLING:
                self._heading(b, "motion", iface_(self.T.DOWNLOADING), iface_(self.T.INSTALLING[step]))
                b.chip("running")
            else:
                done, total = "%.1f GB" % (state["done"] / 1e9), "%.1f GB" % (state["total"] / 1e9)
                self._heading(b, "motion", iface_(self.T.DOWNLOADING), iface_(self.T.DOWNLOADING_WHY, done=done,
                                                                              total=total))
                b.progress(state["done"] / max(state["total"], 1))
            b.gap(14)
            b.scroll_end()
            b.buttons([("stop_download", None, iface_(self.T.STOP), "ghost", True)])
        elif self.phase == "download_failed":
            code = self.error or "io"
            why = self.T.DOWNLOAD_FAILED_WHY.get(code)
            self._heading(b, "alert", iface_(self.T.DOWNLOAD_FAILED), iface_(why) if why else iface_(
                self.T.DOWNLOAD_FAILED_OTHER, code=code))
            b.scroll_end()
            b.buttons([("close", None, iface_(self.T.CLOSE), "secondary", True),
                       ("download", None, iface_(self.T.TRY_AGAIN), "primary", True)])
        elif self.phase == "running" and self.applying is not None:   # On the character, in time slices.
            fields = self.fields()
            self._heading(b, "motion", iface_(self.T.APPLYING, character=fields.get("character", "")),
                          iface_(self.T.APPLYING_WHY, character=fields.get("character", "")))
            b.progress(self.applying)
            b.gap(14)
            b.scroll_end()
            b.buttons([("stop", None, iface_(self.T.STOP), "ghost", True),
                       ("close", None, iface_(self.T.CLOSE), "secondary", True)])
        elif self.phase == "running":
            self._heading(b, "motion", iface_(self.T.RUNNING), iface_(self.T.RUNNING_WHY, **self.fields()))
            b.progress((self.record or {}).get("progress", 0.0))
            b.gap(14)
            b.scroll_end()
            b.buttons([("stop", None, iface_(self.T.STOP), "ghost", True),
                       ("close", None, iface_(self.T.CLOSE), "secondary", True)])
        elif self.phase == "done":
            receipt = (self.record or {}).get("receipt", {})
            self._heading(b, "check", iface_(self.T.DONE), iface_(self.T.DONE_WHY, action=receipt.get("action", ""),
                                                                  **self.fields()))
            from .motion_card_checks import lines
            for ok, text in lines(receipt.get("checks") or {}, self.where, self.T):
                top = b.y   # An icon at the line's start (mirrored right to left with the card), then its words.
                b.icon("check" if ok else "alert", b.pad, b.y, 18)
                b.paragraph(text, 12.5, kit.TEXT if ok else kit.AMBER, x=b.pad + 28 * b.s,
                            width=b.inner - 28 * b.s)
                b.y = max(b.y, top + 20 * b.s) + 2 * b.s
            b.gap(14)
            b.scroll_end()
            self._done_buttons(b)
        else:
            reason = self.failure_reason()
            self._heading(b, "alert", iface_(self.T.FAILED), reason)
            b.scroll_end()
            b.buttons([("close", None, iface_(self.T.CLOSE), "primary", True)])
        b.close_button("close")
        return b

    def failure_reason(self):
        from .job_chat import STATUS_LABELS
        record = self.record or {}
        code = (record.get("receipt") or {}).get("error")
        why = self.T.ERRORS.get(code) if code else None
        refused = (record.get("receipt") or {}).get("refusal")
        if refused:   # Refused at its start, while it ran, or at the hand-over: its own words, translated.
            from .motion_card_actions import refusal_text
            reason = refusal_text(refused)
        elif why:
            reason = iface_(why)
        elif code:
            reason = iface_(self.T.ERRORS_OTHER, code=code)
        else:   # Cancelled or never started: the status, never a raw technical text.
            reason = iface_(STATUS_LABELS.get(record.get("status"), ""))
        return reason

    # -- input ---------------------------------------------------------------------------------------------
    def key_event(self, event, host):
        if self.phase == "setup_local":
            from . import motion_card_local
            return motion_card_local.key_event(self, event)
        if self.phase != "compose":
            return False
        editing = next((fs for fs, _ in self.steps if fs.editing), None)
        if editing is None:
            return False
        outcome = field.handle_event(editing, event, clipboard=lambda: bpy.context.window_manager.clipboard)
        if outcome in {"submit", "cancel"}:
            editing.editing = False
        elif outcome is None:
            return False
        from .job_motion_spec import MAX_TEXT
        editing.text = editing.text[:MAX_TEXT]
        self._version += 1
        return True

    def act(self, action, value, host):
        from . import motion_card_actions as actions, motion_card_extras as extras
        if action in {"close", "dismiss"}:
            extras.restore_on_close(self)
            host.close("closed")
            return
        actions.act(self, action, value, host)
        self._version += 1
        host.redraw()


class ANGELO_OT_ai_motion(Operator):
    bl_idname = "angelo.ai_motion"
    bl_label = "Motion from Words"
    bl_description = ("Describe what the selected character does, step by step, and get it on the rig as a new "
                      "action, made locally on this computer")

    def execute(self, context):
        from . import card_host, card_scene
        if card_host.is_active("ai_motion"):
            return {'FINISHED'}
        try:   # The rig and where it goes from one scene, the scene its motion is then made for.
            scope = card_scene.resolve(context)
            rig = character(scope)
            where = destination(scope, rig)
            scope.take([rig, where[1]])
        except card_scene.Refused as why:
            self.report({'ERROR'}, str(why))
            return {'CANCELLED'}
        card_host.request(MotionCard(rig, where), scope=scope)
        card_host.pump(lambda: True)
        return {'FINISHED'}


def register():
    from . import chat_destinations, motion_workspace
    from .ui_text import n_
    motion_workspace.register()   # Work scenes a crash or an undo left behind are removed.
    bpy.utils.register_class(ANGELO_OT_ai_motion)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "ai_motion", n_("Motion from Words…"), n_("Describe what your character does; get it on the rig"),
        glyph="motion", order=46, operator="angelo.ai_motion", owner="motion_card", opens="card"))


def unregister():
    from . import chat_destinations, motion_runtime, motion_setup, motion_workspace
    motion_workspace.unregister()
    motion_setup.stop_all()     # A download or runtime install in flight ends with the add-on (S15),
    motion_runtime.stop_all()   # and so does a worker holding the model in memory.
    chat_destinations.unregister("ai_motion")
    bpy.utils.unregister_class(ANGELO_OT_ai_motion)
