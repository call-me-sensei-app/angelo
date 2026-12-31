# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Writing a linked asset (.glb, .fbx) back from the saved working .blend, in a background Angelo. No ``bpy``; a
thread waits.

Blender's glTF exporter changes the scene's frame (to frame 0, and through the frame range to sample animations),
which puts animated values back to their keys: in the person's session that would undo a pose they haven't keyed.
So the write-back runs as an engine's own .blend import does (Godot's), in a background Angelo reading the file
just saved
(``--background --factory-startup <file>``), and the person's session is never touched. The child writes to a
hidden temporary file beside the asset and replaces it in one step, keeping the asset's permissions, so a failure
leaves the last good file. The exporter (``gltf`` or ``fbx``) and its options are the engine adapter's ``durable``.
The child also records the new file's digest (``stamp``, ``engine_link_assets.write_stamp``'s format, with the
save, link and process it wrote for): the file is replaced whatever became of the session that asked, which may end,
or quit, while it runs, and a next link must find its working .blend current and never re-import over it. The digest
is of the bytes the child wrote, taken before its replace, and the session reads it from there (``written_stamp``),
never digesting the asset again: a write to the asset after the replace would otherwise be stamped as Angelo's own.
A glTF write-back gives the objects ``export_baked.plan`` found current their baked material first (``baked``,
``[(object, material)]``), on their own copy of a shared or linked mesh (a linked object stays linked), in the child's
own copy of the file only, so the file carries what the live export writes and its read-back expects. One write-back runs at a time; several
files may have one write waiting per file and link, in the order they were first asked for, and a newer save of a file
by the same link replaces the write that link has waiting for it (the replaced one ends ``REPLACED``).
The child's arguments go in a private file (``child_spec``), never on its command line: ``baked`` grows with the
scene, and Windows refuses a command line past 32,767 characters.
"""

import contextlib
import json
import os
import subprocess
import threading

from . import owned_paths, thread_start

TIMEOUT_SECONDS = 600
# The child's refusal when the .blend it read is not the save that asked for it (``saved``): the file was written
# again (a newer save, or another program) between the save and the child's read. Nothing is written.
SUPERSEDED = "the working file changed after this save"
REPLACED = "a newer save of the same file replaced this one before it was written"

CHILD = r"""
import hashlib, json, os, sys, tempfile
import addon_utils, bpy
from angelo_agent import shared_replace   # Every add-on replace (the engine re-imports the asset as it changes).
with open(sys.argv[-1], encoding="utf-8") as handle:
    spec = json.load(handle)
stamp, target, exporter, options, baked = (spec[name] for name in ("stamp", "target", "exporter", "options", "baked"))
blend = spec["blend"]


def seen():
    try:
        info = os.stat(blend)
    except OSError:
        return None
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def read():   # The file Blender's load read, identified on the descriptor it read through; else a stat after it.
    try:
        from _bpy import _angelo_saved
        found = _angelo_saved.read_file()
    except Exception:
        found = None
    if found is None or os.path.normcase(os.path.abspath(found[0])) != os.path.normcase(os.path.abspath(blend)):
        return seen()
    return list(found[1:5])


# The file read must be the save that asked (its stat then), else nothing is written: the file the load read itself,
# so a version put at the path and moved away again around the read (ABA) is never taken for it.
if spec.get("saved") is not None and seen() != spec["saved"]:
    raise RuntimeError(spec["superseded"])
if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=blend, load_ui=False, use_scripts=False):
    raise RuntimeError("Blender couldn't read the saved file")
if spec.get("saved") is not None and read() != spec["saved"]:
    raise RuntimeError(spec["superseded"])
if spec.get("engine"):   # Collision in the form this engine reads, on this copy only (collision_conventions).
    addon_utils.enable("io_scene_gltf2", default_set=False, persistent=False)   # Registers Game Physics.
    from angelo_agent import collision_conventions
    collision_conventions.apply(bpy.context.scene, spec["engine"])
folder = os.path.dirname(target)
descriptor, scratch = tempfile.mkstemp(prefix=".angelo-link-", suffix=os.path.splitext(target)[1], dir=folder)
os.close(descriptor)
from angelo_agent.engine_export_state import suppress_camera_flatten as _suppress_cam_flatten
try:
    with _suppress_cam_flatten():
        if exporter == "fbx":
            addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)
            if "object_types" in options:
                options["object_types"] = set(options["object_types"])
            result = bpy.ops.export_scene.fbx(filepath=scratch, check_existing=False, use_selection=False, **options)
        else:
            addon_utils.enable("io_scene_gltf2", default_set=False, persistent=False)
            for item in baked:   # export_baked.plan's "used": this copy only, never saved.
                # By (name, library) when given (engine_link_assets.baked_for_save): a linked object or material may share
                # a local one's name.
                keys = (item[0], item[1]) if len(item) == 2 else ((item[0], item[2]), (item[1], item[3]))
                obj, material = bpy.data.objects.get(keys[0]), bpy.data.materials.get(keys[1])
                if obj is not None and material is not None:
                    # A linked object stays linked (made local, its linked children and users would lose it), so its
                    # parents, constraints and collections hold; this copy's own writes reach it all the same.
                    data = obj.data
                    if data.library is not None or data.override_library is not None or data.users > 1:
                        obj.data = data.copy()   # Its own mesh: an object sharing it keeps its materials, a linked one too.
                    if not obj.material_slots:   # As the web export writes it (export_baked.substitute).
                        obj.data.materials.append(material)
                    for slot in obj.material_slots:   # On the mesh: the exporter reads a modified mesh's materials.
                        slot.link, slot.material = 'DATA', material
            result = bpy.ops.export_scene.gltf(filepath=scratch, check_existing=False, export_format="GLB",
                                               will_save_settings=False, use_active_scene=True, use_selection=False,
                                               **options)
    if "FINISHED" not in result or not os.path.getsize(scratch):
        raise RuntimeError("Blender's %s exporter didn't write the file" % exporter)
    if os.path.exists(target):
        os.chmod(scratch, os.stat(target).st_mode & 0o7777)
    else:
        mask = os.umask(0)
        os.umask(mask)
        os.chmod(scratch, 0o666 & ~mask)
    with open(scratch, "rb") as handle:   # Before the replace: the stamp follows it at once, and names these bytes.
        sha256 = hashlib.file_digest(handle, "sha256").hexdigest()
    shared_replace.replace(scratch, target)   # Held by the engine's import: tried again, else exit 1, said.
except BaseException:
    if os.path.exists(scratch):
        os.remove(scratch)
    raise
if stamp:
    temporary = "%s.%d.tmp" % (stamp["path"], os.getpid())
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(temporary, flags, 0o644), "w", encoding="utf-8") as handle:
            json.dump({"sha256": sha256, "asset": stamp["asset"], "save": stamp.get("save"),
                       "link": stamp.get("link"), "writer": stamp.get("writer")}, handle)
        shared_replace.replace(temporary, stamp["path"])
    except OSError:   # The asset is written; a session still there stamps it again (engine_link_saves.written).
        if os.path.exists(temporary):
            os.remove(temporary)
"""


class WriteBack:
    """Background write-backs of linked assets, one at a time. ``request`` from the main thread; ``finished`` reports
    them there. Each destination file has at most one write waiting per link (``link``: engine_link's number), in the
    order they were first asked for: a newer save of the file by the same link replaces its waiting one in place (that
    one ends ``REPLACED``, never silently); a later link's save of it waits behind it. An older save never overwrites a
    newer one, and every request ends exactly once (2.3.0 engine link fix)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._running = None      # (key, slot) of the write-back running (engine_link's key: its save).
        self._waiting = {}        # slot -> request arguments, in arrival order.
        self._done = []           # (key, error) ended, not yet taken by ``finished``.

    def request(self, key, blend, target, exporter, options, baked=(), stamp=None, saved=None, engine=None, link=None):
        """Write ``target`` from the saved ``blend`` with ``exporter`` ("gltf", "fbx") and its ``options``, glTF with
        the ``baked`` ``[(object, material)]`` assigned first, and ``stamp`` ({"path", "asset"}) after; one write-back
        at a time. ``saved``: the .blend's stat at the save, settled here off the UI thread before the child reads the
        file (``_expected``); the child writes nothing (``SUPERSEDED``) when the file it read is another."""
        args = (key, blend, target, exporter, options, [list(pair) for pair in baked], stamp, saved, engine)
        slot = (_slot(target), link)
        with self._lock:
            if self._running is not None:
                replaced = self._waiting.get(slot)
                self._waiting[slot] = args   # In place: the file keeps its turn.
                if replaced is not None:
                    self._done.append((replaced[0], REPLACED))
                return
            self._running = (key, slot)
        self._start(args)

    def _start(self, args):
        try:
            thread_start.start(threading.Thread(target=self._drain, args=(args,),
                                                name="Angelo engine link write-back", daemon=True), self._idle)
        except Exception as failure:   # noqa: BLE001 - this save ends unwritten, said (``finished``); the next starts.
            with self._lock:
                self._done.append((args[0], type(failure).__name__))
                following = self._next()
            if following is not None:
                self._start(following)

    def _drain(self, args):
        """Run ``args`` and every write waiting after it, in turn. Each end is published, and the next taken, under
        the lock: ``busy``/``pending`` never show a gap between them, nor this write after its end is published."""
        while args is not None:
            try:
                error = self._run(*args)
            except Exception as failure:   # noqa: BLE001 - never a writer stuck running: it ends, said, the next runs.
                error = type(failure).__name__
            with self._lock:
                self._done.append((args[0], error))
                args = self._next()

    def _next(self):
        """(Under the lock.) The first waiting request, now running; None, and idle, when none waits."""
        if not self._waiting:
            self._running = None
            return None
        slot = next(iter(self._waiting))
        args = self._waiting.pop(slot)
        self._running = (args[0], slot)
        return args

    def _idle(self):   # The thread couldn't start (thread_start): nothing runs.
        with self._lock:
            self._running = None

    def busy(self, target=None):
        """Whether a write-back runs or waits (for ``target`` only, when given)."""
        with self._lock:
            if target is None:
                return self._running is not None
            path = _slot(target)
            return (self._running is not None and self._running[1][0] == path
                    or any(slot[0] == path for slot in self._waiting))

    def pending(self):
        """The keys of the write-backs whose end the caller has yet to take: running, waiting, or ended since the
        last ``finished`` (one view under the lock, so none is ever between two of them)."""
        with self._lock:
            running = [self._running[0]] if self._running is not None else []
            return running + [args[0] for args in self._waiting.values()] + [key for key, _error in self._done]

    def ended(self):
        """The keys of the write-backs ended and not yet taken by ``finished``."""
        with self._lock:
            return [key for key, _error in self._done]

    def finished(self):
        """[(key, error or None)] completed since the last call (``REPLACED``: a newer save of its file took its
        place before it ran)."""
        with self._lock:
            items, self._done = self._done, []
        return items

    def _run(self, key, blend, target, exporter, options, baked=(), stamp=None, saved=None, engine=None):
        error = None
        try:
            with child_spec({"stamp": stamp, "target": target, "exporter": exporter, "options": options,
                             "baked": list(baked), "saved": _expected(saved), "superseded": SUPERSEDED,
                             "blend": blend, "engine": engine},
                            writes=(target, (stamp or {}).get("path"))) as spec:
                # The child opens the .blend itself, between two stats of it (``CHILD``), never from its arguments.
                command = [angelo_binary(), "--background", "--factory-startup", "--python-exit-code", "1",
                           "--python-expr", CHILD, "--", spec]
                owned_paths.require_runnable(command[0])
                completed = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                           timeout=TIMEOUT_SECONDS, env=_child_environment(command[0]))
            if completed.returncode != 0:
                text = (completed.stderr or b"").decode("utf-8", "replace")
                error = text.strip().splitlines()[-1:] or ["failed"]
                error = error[0][:4096]   # Whole, so engine_link_facts.plain sees any path in it before a cut.
                if SUPERSEDED in text:   # Its own refusal, wherever Blender's exit lines put it.
                    error = SUPERSEDED
        except (OSError, subprocess.SubprocessError) as failure:
            error = type(failure).__name__
        return error


def _slot(target):
    """A destination file's queue slot: its path as the file system compares it."""
    return os.path.normcase(os.path.abspath(target))


def _expected(saved):
    """``saved`` as the child compares it: [device, inode, size, modification time] of the stat taken at the save,
    once its times are past (``change_clock``: a write in their tick would share them), so any write after it shows;
    one no stat equals when that can't be told. A list (already one no stat equals) or None is as given."""
    if saved is None or isinstance(saved, list):
        return saved
    from . import change_clock
    try:
        change_clock.settle(saved, change=False)
    except change_clock.Unsettled:
        return list(change_clock.unique())
    return [saved.st_dev, saved.st_ino, saved.st_size, saved.st_mtime_ns]


@contextlib.contextmanager
def child_spec(values, *, writes):
    """A background child's arguments as a JSON file in a private folder, removed when the child has ended; yields
    its path, the one argument the child reads. Lists like ``baked`` grow with the scene, and a command line has a
    limit (32,767 characters on Windows), so nothing unbounded goes there. ``writes``: every file the child writes
    outside its own private folder. The child runs where C answers yes (no script region ever began there), so C is
    asked here, about the paths as Python state holds them now: ``PermissionError`` and no child when one is refused."""
    from . import owned_paths, private_roots
    for path in writes:
        if path is not None:
            owned_paths.require_writable(path)
    # A folder Windows can't remove yet (an antivirus scan holding spec.json) is left to its family, private: the
    # child's outcome stands, never a write-back that worked reported as failed (1.0.10 break-it).
    with private_roots.TemporaryDirectory("angelo-engine-link-", ignore_cleanup_errors=True) as folder:
        path = os.path.join(folder, "spec.json")
        with open(path, "x", encoding="utf-8") as handle:
            json.dump(values, handle)
        yield path


def angelo_binary():
    """The program a background child is: this Angelo's own executable, read from C (``bpy.app.binary_path``) as the
    child starts, never a path an object of Angelo's holds, which a script could change in place to have Angelo start
    another program outside the confinement."""
    import bpy
    return bpy.app.binary_path


def _child_environment(binary=None):
    """The child writes nothing of Angelo's own: no engine link, no update checks, no chat. On Linux it also gets the
    package's library folder and the launcher's preload (app_launch.child_environment), for ``binary``, the program
    the caller starts (this Angelo's executable when None)."""
    from . import app_launch
    environ = dict(os.environ)
    environ.update(ANGELO_DISABLE_INTRO="1", ANGELO_AGENT_RUNTIME="off")
    environ.pop("ANGELO_LINK_RECORD", None)
    return app_launch.child_environment(environ, binary or angelo_binary())
