# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun card's live preview (doc/angelo/sky_atmosphere.rst, "The card"): while the card is open, the sky
its choices give is on the scene, so the clouds, haze and light are seen before Apply (2.2.0 UI/UX audit, LS-3).

A change waits ``DELAY`` for the next one (typing a place or a date), then the still sky goes on through
``sky_system.apply``, the same path as Apply, with no Undo step. A run through the day is previewed at its start, so
the preview never keys the World. Closing the card without Apply (Cancel, Esc, the close button, a file opening)
puts back what the scene had when it opened: the sky it had, re-applied, or the person's own World
(``sky_system.clear``). Apply and Take Off stop the preview first, and their own result stays.

The preview is never kept as history. Blender has no hook before an Undo push, so a push while the preview is on (a
click while the card is folded, an agent edit) records it. The scene therefore carries ``MARK`` while a preview is on
it: what to put back. After an Undo, a Redo, a file load or an append (``reloaded``, a handler that only marks),
``settle``, a guarded timer, takes any marked scene back to that, or shows the live card's choices again. So Ctrl+Z
after Apply gives the scene as it was before the card, never a previewed sky (break-it review of ab463e585ef,
SHOULD-3).

The card is bound to the scene it opened on (``scene_of``): switching the window to another scene while it is open
leaves the preview on that first scene (review of d8fad66c626, MUST-3), and Apply, Key at Frame and Take Off run only
while the card's window shows it again (``card_scene``: the card is bound to it, ``card_scene.resolve``). What Cancel puts back is
what the scene showed: its sky only while the scene shows it, never one the person replaced with a World of their own.
Before a save and after a load or an Undo, ``sky_system.settle_clips`` gives back a camera clip end no remaining scene's
sky needs (a scene deleted with its sky on).
"""

import datetime
import json
import time

DELAY = 0.25   # Seconds after the last change.
# Scene property while a preview is on: {"applied": what to put back (None: the World), "today": the card's day}. The
# leading underscore keeps it out of Scene > Custom Properties.
MARK = "_angelo_sky_preview"
_LIVE = {}   # Scene session id -> the open card's Preview.


class Preview:
    def __init__(self, applied, today, scene=None):
        """``applied``: the request on ``scene`` when the card opened (None: the person's own World). ``scene``: the
        scene the card was opened for (Sky and Sun's own scene, whichever window the card shows in), kept as its
        session id (``ID.session_uid``: kept across a rename and an Undo, never another scene's); None: the window's
        scene when the card opens."""
        self.applied, self.today = applied, today
        self.host = self.request_of = None
        self.scene = scene.session_uid if scene is not None else None
        self.shown = None          # The request (JSON) a preview put on the scene, None while the scene is as it was.
        self.due, self.waiting = 0.0, False
        self.seconds = []          # How long each preview took to put on, for the latency record.

    def start(self, host, request_of):
        """Show the card's sky now and after each change; ``request_of()`` is the still request, or None."""
        import bpy
        from . import sky_system
        if self.scene is None:
            window = host.window()
            self.scene = (window.scene if window is not None else bpy.context.scene).session_uid
        scene = self._scene()
        if scene is None:   # Its scene went before the card opened: nothing to preview.
            return
        if self.applied and not sky_system.facts(scene)["applied"]:
            self.applied = None   # A World picked over the sky: Cancel leaves that World, not the sky.
        self.host, self.request_of = host, request_of
        _LIVE[self.scene] = self
        self.changed(0.0)

    def changed(self, delay=DELAY):
        if self.host is None:
            return
        self.due = time.monotonic() + delay
        if not self.waiting:
            self.waiting = True
            from . import edit_tool_hold   # It puts a sky on the scene: never during the person's own operation.
            self.host.after(max(delay, 0.01), edit_tool_hold.guarded(self._tick))

    def _tick(self):
        if self.host is None:
            self.waiting = False
            return None
        left = self.due - time.monotonic()
        if left > 0.005:
            return left
        self.waiting = False
        self.show()
        return None

    def _scene(self):
        import bpy
        return next((scene for scene in bpy.data.scenes if scene.session_uid == self.scene), None)

    def scene_of(self):
        """The scene the card opened on (its preview's), renamed or not; None once it is gone: Apply and Take Off act
        there or nowhere, never on another scene the window shows."""
        return self._scene()

    def show(self):
        request = self.request_of() if self.request_of is not None else None
        scene = self._scene()
        if request is None or scene is None:
            return
        key = json.dumps(request, sort_keys=True)
        if key == self.shown:
            return
        from . import sky_spec, sky_system
        if sky_system.chosen(scene):
            self.applied = None   # A World picked since the card opened: Cancel (or a reload) leaves that pick.
        start = time.perf_counter()
        try:
            sky_system.apply(scene, request, today=self.today)
        except sky_spec.SkyError:
            return   # The card shows the reason; the last good preview stays.
        self.seconds.append(time.perf_counter() - start)
        self.shown = key
        scene[MARK] = json.dumps({"applied": self.applied, "today": _day(self.today)})

    def stop(self):
        """Apply or Take Off: no more previews, and what they leave stays."""
        self.host, self.shown = None, None
        self._unmark()

    def refusal(self):
        """Why Cancel would keep the previewed sky (``put_back`` refusing: a person's animation on the World it would
        change or remove), checked before anything changes; None when Cancel can put the scene back."""
        scene = self._scene() if self.shown is not None else None
        if scene is None:
            return None
        from . import sky_system
        return sky_system.refusal(scene, removing=sky_system.chosen(scene) or not self.applied)

    def restore(self):
        """Put back what the scene had when the card opened; nothing when no preview changed it."""
        self.host = None
        if self.shown is None:
            self._unmark()
            return
        self.shown = None
        scene = self._scene()
        if scene is None:
            self._unmark()   # Its scene is gone: nothing to put back, and the card is no longer live.
            return
        from . import sky_system
        # A World the person picked while the preview was on is theirs: Cancel takes the preview off, never puts the
        # earlier sky over their pick.
        put_back(scene, None if sky_system.chosen(scene) else self.applied, self.today)
        self._unmark()

    def _unmark(self):
        if _LIVE.get(self.scene) is self:
            del _LIVE[self.scene]
        scene = self._scene()
        if scene is not None and hasattr(scene, "get") and scene.get(MARK) is not None:
            del scene[MARK]


def put_back(scene, applied, today=None):
    """The sky ``applied`` (a request) again, or the person's own World (None). A sky Apply refuses to put back is
    left as it is: the refusal means the World holds a person's own animation now (a key added to the preview's
    World), which taking the sky off would remove (r9); the reason is returned, else None."""
    from . import sky_spec, sky_system
    try:
        if applied:
            sky_system.apply(scene, applied, today=today)
        else:   # Taking the preview's World off never takes a person's edits to it with it (r10, r11).
            reason = sky_system.refusal(scene, removing=True)
            if reason:
                raise sky_spec.SkyError(reason)
            sky_system.clear(scene)
    except sky_spec.SkyError as error:
        print("Angelo: Sky and Sun kept the previewed sky:", error)
        return str(error)
    return None


_PENDING = [False]


def _day(today):
    return today.isoformat() if hasattr(today, "isoformat") else None


def reloaded(*_args):
    """undo_post, redo_post, load_post, blend_import_post: only marks; ``settle`` acts once nothing is in progress.
    The timer is persistent: a file load drops every other pending timer before load_post (wm_file_read_pre), which
    would leave ``_PENDING`` set and settling off for the session (an Undo and a load in one tick: an agent script)."""
    import bpy
    from . import edit_tool_hold
    if not _PENDING[0]:
        _PENDING[0] = True
        bpy.app.timers.register(edit_tool_hold.guarded(_settle), first_interval=0.0, persistent=True)


def settle(scenes):
    """Each scene a preview was on when this state was recorded: the open card's choices shown again, or what the scene
    had before the card put back."""
    from . import sky_system
    for scene in scenes:
        raw, live = scene.get(MARK), _LIVE.get(scene.session_uid)
        if raw is not None and not sky_system.state(scene):
            # A mark on a scene with no sky state this build reads (an internal build's, ignored): nothing it says to
            # put back is this build's, so it is dropped and the scene left as it shows (review of bae34bd9e6a).
            del scene[MARK]
            continue
        if raw is None and live is not None and live.host is not None:
            live.shown = None   # A state from before the preview: the open card shows its choices again.
            live.changed(0.0)
            continue
        if raw is None:
            continue
        if live is not None and live.host is not None:
            live.shown = None   # The state came back with some preview: show the card's choices again.
            live.changed(0.0)
            continue
        try:
            mark = json.loads(raw)
            applied, today = mark.get("applied"), mark.get("today")
            today = datetime.date.fromisoformat(today) if today else None   # A request with no date: the card's day.
        except (ValueError, AttributeError, TypeError):
            applied, today = None, None
        put_back(scene, None if sky_system.chosen(scene) else applied, today)   # A pick shown when saved stays.
        del scene[MARK]


def _settle():
    import bpy
    from . import sky_system
    _PENDING[0] = False
    settle(list(bpy.data.scenes))
    sky_system.settle_clips()
    return None



def saving(*_args):
    """save_pre: a camera no remaining scene's sky needs stretched is saved with its own clip end."""
    from . import sky_system
    sky_system.settle_clips()


def stats(preview):
    """Preview latency for the record: count, median and slowest, in milliseconds."""
    seconds = sorted(preview.seconds)
    if not seconds:
        return {"count": 0}
    return {"count": len(seconds), "median_ms": round(1000 * seconds[len(seconds) // 2], 1),
            "max_ms": round(1000 * seconds[-1], 1)}


def register():
    import bpy
    bpy.app.handlers.persistent(reloaded)   # Kept across file loads: load_post is one of its moments.
    bpy.app.handlers.persistent(saving)
    unregister()
    bpy.app.handlers.undo_post.append(reloaded)
    bpy.app.handlers.redo_post.append(reloaded)
    bpy.app.handlers.load_post.append(reloaded)
    bpy.app.handlers.blend_import_post.append(reloaded)   # An appended scene saved during a preview settles too.
    bpy.app.handlers.save_pre.append(saving)


def unregister():
    import bpy
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post, bpy.app.handlers.load_post,
                     bpy.app.handlers.blend_import_post):
        while reloaded in handlers:
            handlers.remove(reloaded)
    while saving in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.remove(saving)
