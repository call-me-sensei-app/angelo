# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Face Expressions card (``card_host``; doc/angelo/face_expressions.rst), opened from the chat bar's + menu.

A corner card, never modal, so the person moves markers in the 3D view while it stays open. It walks the steps on the
face mesh it was opened on (and the eyeball, teeth and tongue meshes selected with it):

* **markers**: Find Landmarks, then each landmark as a row saying whether it was found on the mesh, placed by
  proportion, moved and not yet confirmed, or confirmed; those to check first, in amber (click a row to select its
  marker and centre the view on it); a notice listing the same markers (``face_rig_trust.to_check``) and the
  face-wide doubts, in the person's words, with Markers Look Right (their own vouching, a guarded entry); Make
  Expressions; Find Again asks first when it would move markers the person moved;
* **made**: the checks of the run, the landmark check's doubts with Markers Look Right, the keys kept (the person's
  own, and changed ones by name with Remake Edited); Make Again (first when a marker moved since the run), Add
  Controls, Find Again. A step refused for the meshes' size offers Allow Large Meshes, the switch its refusal names;
* **live**: on a face with expressions, a phone's face tracking streamed onto it (``face_rig_live``): the app (its
  default port), Go Live; then waiting for the phone (this computer's address and the port to type into the app),
  receiving (frames, the app, the phone's address), the phone gone quiet, recording, another device also sending
  (left out; Use This Device), the receiver stopped; Record (only once frames arrive), Stop and Key, Stop Live.

Every step runs the same operators the agent and F3 run (``face_rig_ops``, ``face_rig_controls``).
"""

import json

import bpy

from . import (card_fold, card_keep_clear as keep, card_kit as kit, face_rig_blender as fb,
               face_rig_card_live as card_live, face_rig_live as live, face_rig_spec as spec, face_rig_stream as stream,
               face_rig_trust as trust, live_windows)
from .face_rig_card_live import QUIET_AFTER, RECORD, STOP_LIVE, STOP_RECORD
from .face_rig_spec import CHECK_NAMES as CHECKS, LANDMARK_NAMES as LANDMARKS, NAMES
from .ui_text import iface_, join, list_join, n_, plural_, rpt_

WIDTH = 400
TITLE = n_("Face Expressions")   # The feature's name, as the menu row (v12 delta check, N-c).
SUBTITLE = n_("The 52 standard expression shape keys, fitted to this face from its features.")
NO_FACE = n_("Select the face mesh, with its eyeball, teeth and tongue meshes if they are separate, then open this "
             "again.")
FIND, FIND_AGAIN, MAKE, MAKE_AGAIN = n_("Find Landmarks"), n_("Find Again"), n_("Make Expressions"), n_("Make Again")
CONTROLS, CAPTURE, CLOSE, CANCEL = n_("Add Controls"), n_("Import Capture"), n_("Close"), n_("Cancel")
MOVED_SINCE = n_("A marker moved since the expressions were made: make them again to follow it.")
REPLACE_MOVED = n_("Find Again moves every marker back to where it was found, including the ones you moved.")
FOUND, GUESSED = n_("Found on the mesh"), n_("Placed by proportion: check it")
CHECK, ALL_PASSED = n_("Check"), n_("Every check passed")
CHECK_FIRST = n_("Move any marker that is off, then make the expressions.")
MADE = n_("{expressions} on {objects}")
FAILED_STEP = n_("That step could not run")
STATUS = {"FOUND": FOUND, "GUESSED": GUESSED, "SET": n_("Set")}
CONFIRMED_ROW, CONFIRM = n_("Confirmed by you"), n_("Markers Look Right")
DOUBTS = n_("Check the markers before relying on them")
DOUBT = {"guessed": n_("Placed by proportion, not found on the mesh: {names}"),
         "set": n_("Moved by you or set by the agent, not yet confirmed: {names}"),
         "forward": n_("The way the face looks was chosen, not found"),
         "feet": n_("The feet and the face disagree on the way it looks"),
         "unclear": n_("The way the face looks is unclear"),
         "lids": n_("The eyes were read from faint lid bulges")}
REPLACE_EDITED = n_("Remake Edited")
MOVED_ROW = n_("Moved: confirm it")
MADE_DOUBTS = n_("If one is off, move it, then choose Make Again.")
MADE_KEPT = n_("{expressions} on {objects} ({kept})")   # kept: "1 kept as edited"
ALLOW_LARGE = n_("Allow Large Meshes")   # The switch the size refusal names, on the card that shows it.
WARN, ERROR, SUCCESS, INFO = "warn", "error", "success", "info"   # i18n: notice kinds (ui_kit_status), never shown


class FaceCard(kit.BaseCard):
    kind, priority, cancel_action, default_action, outside_dismisses = "face_expressions", 50, "close", None, False
    STEPS = frozenset({"find", "find_confirmed", "make", "controls", "capture", "record", "live", "confirm",
                       "replace_edited", "allow_large", "select"})

    def scene_actions(self, action):
        """Steps on its face in its window's scene run only while that is the card's own (card_scene); Record while
        recording stops, which always runs, as Stop Live does (it keys into the card's own scene, ``_run``)."""
        if action == "record" and live.receiver() is not None and live.receiver().status().get("recording"):
            return False
        return action in self.STEPS
    modal = False

    def __init__(self, head, parts):
        """``head`` and ``parts``: the face and the other selected meshes (objects; a name is read once, now). Held
        by identity (doc/angelo/ui_kit.rst, "Cards hold user data by identity"): followed through renames, gone once
        deleted, never another object that takes an old name."""
        from .card_identity import Held, Ref

        def block(item):
            return bpy.data.objects.get(item) if isinstance(item, str) else item
        self._head = Ref(block(head))
        self._parts = Held([found for found in map(block, parts) if found is not None])
        self.error, self._version, self.port = "", 0, stream.PORT
        self.confirm_find, self.copied, self.large = False, False, None
        # It acts on the face: it opens in the corner that hides least of it, folded when every corner hides more than
        # a quarter (card_fold; 2.2.0 UI/UX audit CK-1, decided for every object card).
        self.fold, self.screen = card_fold.Fold(), keep.NOTHING
        self.shown_folded = False

    @property
    def animated(self):   # While live, the card follows the stream (frames, the phone going quiet, recording).
        return live.receiver() is not None

    @property
    def head(self):
        return self._head.name or None

    def _face(self):
        return self._head.get()

    def _scene(self):
        """The face's scene for this card (``card_scene.scene_of``): only that scene's markers are read, moved or
        vouched for (``face_rig_blender.markers``; W-20 r2 MUST-1)."""
        from . import card_scene
        return card_scene.scene_of(self)

    def part_objects(self):
        """The held parts still there (deleted ones dropped), never another object of their names."""
        return [part for part in self._parts.resolve().values() if part is not None]

    def version(self):
        face = self._face()
        if face is None:
            return (self._version, None)
        key = face.data.shape_keys
        marks = tuple(sorted((n, e.get(fb.STATUS, "")) for n, e in fb.markers(face, self._scene()).items()))
        # Where the markers are and what was confirmed: a moved marker changes the doubts and Make Again's emphasis.
        places = tuple(sorted((n, tuple(round(c, 5) for c in p))
                              for n, p in fb.read_markers(face, self._scene()).items()))
        self.screen = keep.view_screen([face, *self.part_objects()])   # Where the face is on screen, as it draws.
        return (self._version, marks, places, face.get(fb.STATUS),
                key.get("angelo_face_checks") if key is not None else None,
                self._live_eligible(face), self._live_key(), self.screen, self.fold.folded)

    def _live_key(self):
        receiver = live.receiver()
        if receiver is None:
            return (live.error(), self.port)
        state = receiver.status()
        return (state["packets"] // 15, state["since"] is None or state["since"] > QUIET_AFTER, state["recording"],
                int(state["seconds"] * 2), state["unreadable"] > 0)

    def layout(self, view, region_w, region_h, scale, ui):
        from .ui_text import is_rtl
        fold = self.fold
        if live.receiver() is not None:   # Never folded while its port is open: the port, the recording and Stop Live
            fold = card_fold.Fold(False)  # always show (v11 break-it review, SHOULD-3); the person's fold comes back.
            fold.corner = self.fold.corner
        plan = card_fold.layout(fold, lambda size, folded: self._build(view, size, region_w, ui, folded),
                                region_w, region_h, scale, self.screen, is_rtl())
        self.fold.corner, self.shown_folded = fold.corner, bool(fold.folded)   # What it draws (folded or open).
        return plan

    def _folded(self, b, face):
        """Its title bar only: the name, the face and what it holds; the whole row opens it (card_fold)."""
        record = self._record(face)
        held = [face.name] if face is not None else []
        if record is not None:
            mine = record.get("own") or record.get("written", {}).get(face.name, {})
            count = len(mine.get("written", [])) + len(mine.get("kept", []))
            held.append(plural_(count, "{count} expression", "{count} expressions"))
        # In reading order (ui_text.join): the kit's plain join read last-first in Arabic (v11 break-it review, S4).
        b.heading(join([iface_(TITLE), *held], card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle("expand", b.y + 6 * b.s)
        b.collapse_button("collapse", True)
        b.close_button("close")
        return b

    @staticmethod
    def _record(face):
        key = face.data.shape_keys if face is not None and face.type == "MESH" else None
        return json.loads(key["angelo_face_checks"]) if key is not None and key.get("angelo_face_checks") else None

    def _live_eligible(self, face):
        """Whether the bound face or any bound part has compatible expression keys (or a control board) for Live."""
        for obj in (face, *self.part_objects()):
            key = obj.data.shape_keys if obj is not None and obj.type == "MESH" else None
            if key is not None and (key.get("angelo_face_controls") is not None or
                                    any(spec.canonical(block.name) is not None for block in key.key_blocks)):
                return True
        return False

    def _build(self, view, scale, region_w, ui, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=22)
        face = self._face()
        if folded:
            return self._folded(b, face)
        top = b.y
        b.icon("face", b.pad, b.y, 40)
        text_x = b.pad + 54 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s   # Clear of the chevron and the x.
        b.paragraph(iface_(TITLE), 17, kit.TEXT, x=text_x, width=room, leading=1.3)
        # A card too tall for its view scrolls below its icon and title (card_kit_fit.auto_scroll); the subtitle
        # scrolls with the rest, so at 4x in a small view the title bar stays small enough to leave room for it.
        b.header_bottom = max(b.y, top + 40 * b.s)
        b.paragraph(iface_(SUBTITLE), 13, kit.MUTED, x=text_x, width=room)
        b.y = max(b.y, top + 40 * b.s) + 12 * b.s
        if face is None or face.type != "MESH":
            b.notice(WARN, iface_(NO_FACE))
            b.gap(14)
            b.buttons([("close", None, iface_(CLOSE), "primary", True)])
            b.close_button("close")
            return b
        found = fb.markers(face, self._scene())
        record = self._record(face)
        if self.error:   # One verdict per card (UI audit FR-7): a refusal comes first, and nothing says "passed".
            large = self.large and self.error == getattr(self, "large_error", None)   # Never beside another reason.
            b.notice(ERROR, self.error, actions=[("allow_large", self.large, iface_(ALLOW_LARGE), "secondary")]
                     if large else ())
            b.gap(10)
        if record is not None:
            mine = record.get("own") or record.get("written", {}).get(face.name, {})   # By the Key, not the name (S2).
            edited = record.get("edited") or []
            on_face = len(mine.get("written", [])) + len([n for n in mine.get("kept", []) if n in edited])
            fields = dict(expressions=plural_(on_face, "{count} expression", "{count} expressions"),
                          objects=plural_(len(record.get("written", {})), "{count} object", "{count} objects"))
            if edited:   # Kept keys still count as the face's expressions, and the summary says which are kept.
                fields["kept"] = plural_(len(edited), "{count} kept as edited", "{count} kept as edited")
            b.paragraph(iface_(MADE_KEPT if edited else MADE, **fields), 13, kit.TEXT)
            b.gap(6)
            failed = [c for c in record.get("checks", ()) if not c["passed"]]
            if not failed and not self.error:
                b.notice(SUCCESS, iface_(ALL_PASSED))
            moved = self._moved(face, record)
            for check in failed:   # Only what needs the person's eye, by its name in their language.
                if check["name"] == "landmarks_trusted" and check.get("items") is not None:
                    self._doubts(b, check["items"], not moved, made=True)
                    continue
                b.list_row("noop", check["name"], iface_(CHECKS.get(check["name"], check["name"])),
                           lead=("dot", kit.AMBER), trailing=iface_(CHECK), enabled=False)
            self._kept(b, record)
            if moved:
                b.gap(6)
                b.notice(INFO, iface_(MOVED_SINCE))
        elif found:
            b.paragraph(iface_(CHECK_FIRST), 13, kit.MUTED)
            b.gap(6)
            # Those to check first, each with an amber mark; then those found on the mesh.
            names = [n for n in NAMES if n in found]
            proposal, now = self._proposal(face), fb.read_markers(face, self._scene())
            # One source for the rows and the notice (UI audit FR-8): each marker to check says why on its own row,
            # in amber, and the notice lists exactly those markers.
            reasons = trust.to_check(proposal, now, {n: found[n].get(fb.STATUS, "SET") for n in names})
            person = trust.at(now, proposal.get("confirmed"), trust.spacing(now))
            for name in sorted(names, key=lambda n: n not in reasons):
                reason = reasons.get(name)
                text = MOVED_ROW if reason == "set" else GUESSED if reason == "guessed" else \
                    CONFIRMED_ROW if name in person else STATUS[found[name].get(fb.STATUS, "SET")]
                b.list_row("select", name, iface_(LANDMARKS[name]), iface_(text),
                           lead=("dot", kit.AMBER if reason else kit.TEAL), trailing=iface_(CHECK) if reason else None)
            items = [{"kind": kind, "names": [n for n in NAMES if reasons.get(n) == kind]}
                     for kind in ("guessed", "set") if kind in reasons.values()]
            if set(spec.REQUIRED) <= set(now):   # The face-wide doubts (which way it looks, the eyes) too.
                items += [i for i in trust.check(proposal, now)["items"] if i["kind"] not in {"guessed", "set"}]
            self._doubts(b, items, True)
        if self.confirm_find:
            b.gap(10)
            b.notice(WARN, iface_(REPLACE_MOVED))
        key = face.data.shape_keys
        board = key is not None and key.get("angelo_face_controls") is not None   # face_rig_controls.LINK
        can_live = record is not None or self._live_eligible(face)
        if can_live:
            self._live(b, face, board)
        b.gap(14)
        if self.confirm_find:
            b.buttons([("find_cancel", None, iface_(CANCEL), "secondary", True),
                       ("find_confirmed", None, iface_(FIND_AGAIN), "destructive", True)])
        elif can_live and live.receiver() is not None:
            state = live.receiver().status()
            recording, arrived = state["recording"], state["packets"] > 0
            b.buttons([("live_stop", None, iface_(STOP_LIVE), "ghost", True),
                       ("record", None, iface_(STOP_RECORD if recording else RECORD),
                        "primary" if recording else "secondary", recording or arrived)])
        elif record is not None:   # The board once: built, it is there (Add controls again rebuilds it from F3).
            moved = self._moved(face, record)
            b.buttons([("find", None, iface_(FIND_AGAIN), "ghost", True),
                       ("make", None, iface_(MAKE_AGAIN), "primary" if moved else "secondary", True)]
                      + ([] if board else [("controls", None, iface_(CONTROLS), "secondary" if moved else "primary",
                                            True)]))
        elif found:
            b.buttons([("find", None, iface_(FIND_AGAIN), "ghost", True),
                       ("make", None, iface_(MAKE), "primary", True)])
        else:
            b.buttons([("close", None, iface_(CLOSE), "secondary", True),
                       ("find", None, iface_(FIND), "primary", True)])
        if live.receiver() is None:   # While live it never folds (``layout``), so no chevron.
            b.collapse_button("collapse", False)
        b.close_button("close")
        return b

    @staticmethod
    def _proposal(face):
        try:
            return json.loads(face.get(fb.STATUS) or "{}")
        except ValueError:
            return {}

    @staticmethod
    def _off(places, now):
        """Whether a marker in ``now`` stands off its place in ``places``: by the face's own measure (``trust.MOVED``
        eye spacings), so a head in centimetres reads no float rounding as a move (v5 break-it review, N2)."""
        shared = {name: point for name, point in now.items() if name in (places or {})}
        return len(trust.at(shared, places, trust.spacing(now))) < len(shared)

    def _moved(self, face, record):
        """Whether a marker is somewhere else than when the expressions were made (``record["landmarks"]``)."""
        return FaceCard._off(record.get("landmarks") or {}, fb.read_markers(face, self._scene()))

    def _person_moved(self, face):
        """Whether a marker was moved from where Find landmarks put it (its record's ``proposed``)."""
        return FaceCard._off(FaceCard._proposal(face).get("proposed") or {}, fb.read_markers(face, self._scene()))

    @staticmethod
    def _doubts(b, items, confirmable, made=False):
        """The doubts in the person's words, with their Markers Look Right; after the expressions were made, what to
        do when a marker is off (UI audit FR-10)."""
        if not items:
            return
        lines = [iface_(DOUBT[item["kind"]],
                        names=list_join(iface_(LANDMARKS.get(n, n)) for n in item.get("names", ())))
                 for item in items if item["kind"] in DOUBT]
        if made:
            lines.append(iface_(MADE_DOUBTS))
        b.gap(6)
        b.notice(WARN, iface_(DOUBTS), "\n".join(lines),
                 actions=[("confirm", None, iface_(CONFIRM), "secondary")] if confirmable else ())

    @staticmethod
    def _kept(b, record):
        """Keys the run kept: the person's own of an expression's name, and changed ones by name (with Remake
        Edited; UI audit FR-11)."""
        edited = record.get("edited") or []
        own = [name for name in record.get("kept") or [] if name not in edited]
        if own:
            b.gap(6)
            b.notice(INFO, plural_(len(own), "{count} key of your own with an expression's name was kept",
                                   "{count} keys of your own with expressions' names were kept"))
        if edited:
            b.gap(6)
            b.notice(INFO, plural_(len(edited), "Kept {count} expression you edited: {names}. Make Again left it as "
                                   "you made it.", "Kept {count} expressions you edited: {names}. Make Again left "
                                   "them as you made them.", names=list_join(edited)),
                     actions=[("replace_edited", None, iface_(REPLACE_EDITED), "secondary")])

    def closed(self, how):
        """Closing the card closes the port: a port stays open only while the card shows it (a recording in
        progress is keyed first)."""
        if live.receiver() is None:
            return
        from . import card_scene
        scene = card_scene.scene_of(self)   # The face's scene, whichever window shows the card.
        try:
            if live.receiver().status()["recording"] and scene is not None:
                live.record_stop(scene)
        except Exception as reason:   # The card is gone: the port closes anyway, and the loss is said (SHOULD-2).
            live.stop()
            live.lost(reason.__cause__ or reason)   # The refusal itself, not the "still recording" around it.
            return
        live.stop()

    def _live(self, b, face, board):
        card_live.draw(self, b, face, board)

    def _live_act(self, action, value, face, host):
        return card_live.act(self, action, value, face, host)

    def act(self, action, value, host):
        if action in {"collapse", "expand"}:   # The person's own fold stands (card_fold.Fold.toggle).
            self.fold.toggle()
            self._version += 1
            host.redraw()
            return
        if action in {"close", "dismiss"}:
            host.close("closed")
            return
        face = self._face()
        if face is None:
            return
        if action == "copy":   # The phone app's target, to paste on a computer's keyboard or into a message.
            bpy.context.window_manager.clipboard = value
            self.copied = True
            self._version += 1
            host.redraw()
            return
        if action == "switch":   # The device the card showed, never a third that sent since.
            if live.receiver() is not None:
                live.receiver().switch(value)
            self._version += 1
            host.redraw()
            return
        if action == "find" and self._person_moved(face):   # It would move markers the person placed: ask first.
            self.confirm_find = True
            self._version += 1
            host.redraw()
            return
        if action in {"find_cancel", "find_confirmed"}:
            self.confirm_find = False
            action = "find" if action == "find_confirmed" else "noop"
        if action in {"port", "live", "live_stop", "record", "face_stabilize", "face_toggle_raw", "face_revert_raw"}:
            self.error = self._live_act(action, value, face, host)
            self._version += 1
            host.redraw()
            return
        options = {}
        if action == "confirm":   # The person's own vouching (face_rig_confirm.confirm_markers, a guarded entry).
            from . import face_rig_confirm
            self.error = face_rig_confirm.confirm_markers(face, self._scene())
            if not self.error:   # Its own undo step, as the operator's (v7 break-it review, N1).
                try:
                    bpy.ops.ed.undo_push(message=iface_(CONFIRM))
                except RuntimeError:
                    pass
            self._version += 1
            host.redraw()
            return
        if action == "replace_edited":
            action, options = "make", {"replace_edited": True}
        elif action == "allow_large":   # The person's Run Anyway on a step refused for the meshes' size.
            action, options = value, {"allow_large": True}
        self.large = None
        operator = action if action in {"find", "make", "controls", "capture"} else None
        if action == "select":   # In the launch's view layer (card_scene.layer_of), named: never another layer's.
            from . import launch_view
            empty, window = fb.markers(face, self._scene()).get(value), host.window()
            layer = launch_view.layer_of(self, window)
            if empty is not None and layer is not None and any(obj == empty for obj in layer.objects):
                for obj in layer.objects:
                    obj.select_set(obj == empty, view_layer=layer)
                layer.objects.active = empty
                self._frame(host, empty.matrix_world.translation.copy())
        elif operator is not None:
            self.error = self._run(face, operator, host, **options)
            if self.error and operator in {"find", "make"} and not options.get("allow_large") and \
                    self._vertices(face) > spec.MAX_VERTICES:
                self.large, self.large_error = operator, self.error   # Run Anyway answers only this refusal.
            if action == "find" and not self.error and face.data.shape_keys is not None:
                face.data.shape_keys.pop("angelo_face_checks", None)   # New markers: the old checks no longer hold.
        self._version += 1
        host.redraw()

    def _vertices(self, face):
        """What the size refusal counts: the face and its parts inside its bounds (v7 break-it review, N3)."""
        chosen = [o for o in (face, *self.part_objects()) if o.type == "MESH" and (o is face or fb.within(o, face))]
        return sum(len(o.data.vertices) for o in chosen)

    def _run(self, face, operator, host, **options):
        """One step on the face in its own scene and view layer (``face_rig_card_run``, split for size)."""
        from .face_rig_card_run import run
        return run(self, face, operator, host, **options)

    @staticmethod
    def _frame(host, point):
        """The card's 3D view centred on ``point`` (a marker to check), its zoom kept: a marker is a point, and framing
        it alone would zoom in until nothing around it shows."""
        window = host.window()
        area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
        if area is not None and area.spaces.active.region_3d is not None:
            area.spaces.active.region_3d.view_location = point
            area.tag_redraw()


class ANGELO_OT_face_card(bpy.types.Operator):
    bl_idname = "angelo.face_card"
    bl_label = "Face Expressions"
    bl_description = "Fit the 52 standard expression shape keys to the selected face, add controls, import capture"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import card_host, card_scene
        try:   # The face and its parts from one scene, the scene its card then rigs.
            scope = card_scene.resolve(context)
            active, selected = scope.active(), scope.selected()
            face = fb.face_of_object(active)
            marker_only = (active is not None and active is not face and face is not None
                           and not any(o.type == "MESH" for o in selected))
            parts = [o for o in selected if o.type == "MESH" and o is not face]
            scope.take([face, *parts])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        if card_host.is_active("face_expressions"):
            current = card_host.active_card()
            same_scene = current is not None and current._scene() is scope.scene
            same_parts = marker_only or (current is not None and (
                {getattr(p, "session_uid", id(p)) for p in current.part_objects()} ==
                {getattr(p, "session_uid", id(p)) for p in parts}))
            if same_scene and (face is None or (current._face() is face and same_parts)):
                if getattr(getattr(current, "fold", None), "folded", False):
                    current.fold.toggle()
                current._version += 1
                card_host.refresh("face_expressions")
                return {"FINISHED"}
            if live.receiver() is not None:
                other = current._face().name if current is not None and current._face() is not None else ""
                self.report({"ERROR"}, rpt_("Stop Live Face Capture on {face} before switching faces", face=other)
                            if other else rpt_("Stop Live Face Capture before switching faces"))
                return {"CANCELLED"}
            card_host.close("replaced")
        card_host.request(FaceCard(face, parts), scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_face_card,)
