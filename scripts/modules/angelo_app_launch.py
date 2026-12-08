# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How Angelo starts another Angelo process (a background child, a relaunch, the animation player, a worker): the
executable itself, ``bpy.app.binary_path``, with the environment the person's own launch gave this one.

It lives outside the agent package (the add-on reads it as ``angelo_agent.app_launch``, the same module object)
because ``angelo_render_device`` starts a GPU listing child from a plain background render, which must load no agent
module (``test_blender_cycles_device_default``: 2026-11-28 the Windows release build found ``angelo_agent`` loaded by
this import). It imports only the standard library.

On Linux the person starts the ``angelo`` launcher at the package's top, which runs upstream's ``blender-launcher``:
that puts the package's ``lib`` folder first on ``LD_LIBRARY_PATH`` and preloads the system's TBB when it is newer
than the bundled one (Intel's ray-tracing library otherwise loads two TBBs and can crash). The executable then undoes
the preload for every program it starts (``creator.cc`` ``restore_ld_preload``), keeping what the launcher set in
``ANGELO_LAUNCH_LD_PRELOAD``. A child of this Angelo gets both back from :func:`child_environment`.

Nothing Python holds decides what a child loads (r2 review MUST-1): the record is read from ``os.environ`` at each
start, whose changes C refuses a confined script (``doc/angelo/script_confinement.rst``), never from a module value a
script could add to; and only a preload that is a library the system or this package installed goes on, never one
an agent script wrote or named (C's change record), so even a forged record loads nothing of a script's.

Never the launcher: a shell script runs other programs (``blender-launcher``, the executable it ``exec``s and the
tools it finds on ``PATH``), none of which C checked, so what C allowed (``owned_paths.require_runnable`` on the
executable) would not be what runs (break-it-linux-launch-path MUST-2). Starting the executable runs exactly the file
C judged, keeps the child's pid and ``/proc/<pid>/exe`` the executable's, and forks no shell.

:func:`launcher` answers a different question, which program outside Angelo starts it as the person does (the
apps-menu entry, Godot's Blender path): the executable launcher beside the executable, judged by what it is, never by
C's run permission.
"""
import os
import sys

# The launcher's name at the top of the Linux package (release/bin/angelo; the product's slug in angelo_identity.json).
LAUNCHER = "angelo"
# What the launcher preloaded, kept by the executable before it restores LD_PRELOAD (creator.cc).
LAUNCH_PRELOAD = "ANGELO_LAUNCH_LD_PRELOAD"
RESTORE_PRELOAD = "BLENDER_RESTORE_LD_PRELOAD"



def _entries(value):
    """The libraries an ``LD_PRELOAD`` value names: ld.so splits it at colons and spaces."""
    return [part for part in (value or "").replace(":", " ").split() if part]


def _owned_paths():
    """The add-on's ``owned_paths`` (C's record of what agent scripts wrote; it imports nothing of the add-on): the
    loaded module when the add-on is loaded, so its state and a test's patches are shared, else its file loaded under a
    private name, so a plain background render never imports the agent package."""
    loaded = sys.modules.get("angelo_agent.owned_paths")
    if loaded is not None:
        return loaded
    private = sys.modules.get("_angelo_app_launch_owned_paths")
    if private is None:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "addons_core", "angelo_agent",
                            "owned_paths.py")
        spec = importlib.util.spec_from_file_location("_angelo_app_launch_owned_paths", path)
        private = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(private)
        sys.modules["_angelo_app_launch_owned_paths"] = private
    return private


def _agent_made(path):
    owned_paths = _owned_paths()
    return owned_paths.script_made(path) or owned_paths.script_made(os.path.realpath(path))


def _root_only(path):
    """Whether ``path`` and every folder above it belong to root and nobody else may change them. A group-writable
    system folder fails it (NixOS's ``/nix/store`` is ``1775 root:nixbld``), so a TBB there is not preloaded for a
    child; NixOS is not a target platform."""
    while True:
        try:
            info = os.stat(path)
        except OSError:
            return False
        if info.st_uid != 0 or info.st_mode & 0o022:
            return False
        parent = os.path.dirname(path)
        if parent == path:
            return True
        path = parent


def installed_library(path, lib):
    """Whether the preload entry ``path`` is a library this package (its ``lib`` folder, which scripts cannot write)
    or the system (a root-only folder) installed, which no agent script wrote or named."""
    if not os.path.isabs(path):
        return False
    real = os.path.realpath(path)
    if not os.path.isfile(real) or _agent_made(path):
        return False
    if lib and os.path.dirname(real) == os.path.realpath(lib):
        return True
    return _root_only(real)


def launch_preload(lib, environ=None):
    """What the person's launch preloaded and what a child restores for its own children, as two values for
    ``LD_PRELOAD`` and ``BLENDER_RESTORE_LD_PRELOAD``: read from ``environ`` (``os.environ``, C-guarded) now. The
    launch's entries must be installed libraries (:func:`installed_library`); the restore value is the person's own
    preload from their shell, which may name a library anywhere, so only one an agent script wrote or named is left
    out of it."""
    environ = os.environ if environ is None else environ
    launched = [entry for entry in _entries(environ.get(LAUNCH_PRELOAD)) if installed_library(entry, lib)]
    restore = [entry for entry in _entries(environ.get(RESTORE_PRELOAD)) if not _agent_made(entry)]
    return ":".join(launched), ":".join(restore)


def child_environment(env=None, binary=None, platform=None, environ=None):
    """The environment for another Angelo process: ``env`` (``os.environ`` when None), with, on Linux, the package's
    ``lib`` folder first on ``LD_LIBRARY_PATH`` and the launcher's preload back on ``LD_PRELOAD`` (and
    ``BLENDER_RESTORE_LD_PRELOAD`` set to what the child restores for its own children), both from
    :func:`launch_preload` on ``environ`` (``os.environ`` when None), never from ``env``, which a caller built. A
    cleaned environment (``essential_environment``) gets them too. Elsewhere ``env`` unchanged (None stays None: the
    child inherits)."""
    if not (platform or sys.platform).startswith("linux"):
        return env
    result = dict(os.environ if env is None else env)
    binary = binary or _binary()
    lib = os.path.join(os.path.dirname(binary), "lib") if binary else ""
    if lib and os.path.isdir(lib):
        rest = [part for part in result.get("LD_LIBRARY_PATH", "").split(":") if part and part != lib]
        result["LD_LIBRARY_PATH"] = ":".join([lib] + rest)
    preload, restore = launch_preload(lib, environ)
    if preload:
        result["LD_PRELOAD"] = preload
        result[RESTORE_PRELOAD] = restore
    elif result.get("LD_PRELOAD"):   # What this process already restored (creator.cc), judged as the restore value.
        kept = [entry for entry in _entries(result["LD_PRELOAD"]) if not _agent_made(entry)]
        if kept:
            result["LD_PRELOAD"] = ":".join(kept)
        else:
            del result["LD_PRELOAD"]
    return result


def launcher(binary, platform=None):
    """The program that starts Angelo as the person does, for a program outside Angelo: on Linux the executable,
    regular ``angelo`` beside ``binary`` (a development build has none: then ``binary``); elsewhere ``binary``."""
    binary = str(binary)
    if not (platform or sys.platform).startswith("linux") or os.path.basename(binary) == LAUNCHER:
        return binary
    candidate = os.path.join(os.path.dirname(binary), LAUNCHER)
    if os.path.isfile(candidate) and not os.path.islink(candidate) and os.access(candidate, os.X_OK):
        return candidate
    return binary


def _binary():
    try:
        import bpy
        return bpy.app.binary_path
    except (ImportError, AttributeError):
        return ""
