# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Agent scripts run confined (doc/angelo/script_confinement.rst; the maintainer's ruling of 2026-11-14, "close it
fully"): while agent code runs, in every review mode, Always allow scripts included, it cannot open Angelo's private
state, cannot start other programs, cannot load native code and cannot take the guard off, and what it leaves to run
later runs under the same confinement. Enforced at run time by a Python audit hook (PEP 578), never by reading the
script's text.

* **Confined is a property of the running stack, not a flag.** A thread is confined while a frame of agent code is on
  its stack: code compiled under the script's file name (``MARK``, ``script_source.SCRIPT_FILE``) or a driver
  expression's (``DRIVER``), code the confined thread compiled or ran from anything but an installed file
  (``exec`` of a string, a ``.py`` it wrote and imported, a text it ran), and the trampoline ``defer`` puts under
  work it leaves for later (threads, timers, handlers). A script cannot take its own frame off the stack, and making
  code or functions, or replacing a function's ``__code__``, is refused while confined, so it cannot launder its code.
* **One hook, installed once** (``install``), at the add-on's registration and in the worker and headless mains,
  before any agent code. ``sys.addaudithook`` hooks cannot be removed. Its state (which code is the agent's, which
  folders are private) and every function it calls are bound in its closure at install, so a script that rebinds
  ``os.path``, a builtin or this module's attributes changes nothing it relies on.
* **Cost.** Until the first agent script in a process the hook returns after one dictionary lookup; afterwards only
  the events it judges (files, programs, native code, introspection) walk the stack (``confined``).

``grant_guard.script_running`` reads ``confined()`` first: the one signal (shared with lane v201-local-models).
This module needs no ``bpy``; the Blender side (operators, timers, handlers) is ``script_confinement_blender``.
"""

import os
import sys

from .ui_text import n_

MARK = "<angelo-reviewed-script>"   # script_source.SCRIPT_FILE: every agent script's code (pinned by the tests).
DRIVER = "<bpy driver>"             # A driver's Python expression (bpy_driver.cc), whoever wrote it.
GENERIC = frozenset({"<string>", "<unknown>", "<stdin>", "<expression>", "<frozen>", "<fstring>"})

# The refusals, English to the agent (the script's error), translated where a person reads them (script_errors).
PRIVATE = n_("An agent script can't open Angelo's private settings, keys, approvals or connection records.")
PROGRAMS = n_("An agent script can't start other programs. Ask the person to run it, or to approve it as its own "
              "step outside the script.")
NATIVE = n_("An agent script can't load native code.")
GUARD = n_("An agent script can't change how Angelo checks scripts.")
STARTUP = n_("An agent script can't change what Angelo loads at startup.")
# The places the person's system, desktop, shells and other programs run code from on their own, and a repository's
# hooks and configuration (C's ``Refusal::OsStartup``; review of 9e10d3476f3 S1).
OS_STARTUP = n_("An agent script can't change files your system, your shells or other programs run on their own.")
OUTSIDE = "An agent script can write only in this chat's work folders. Write in its workspace or ask the person."
# The same startup policy has its own refusal for workspace file tools.
STARTUP_MESSAGE = n_("Files your system, shells or other programs run on their own aren't file-tool inputs or outputs")
AUTORUN = n_("An agent script can't make code run when a file opens.")
TOOL_OUTPUT = n_("An agent script can't change files Angelo's tools saved for it to read. Write a copy somewhere "
                 "else.")
OPERATOR = n_("An agent script can't run this operator: it opens another program, installs code or saves "
              "preferences.")
GRANT = n_("Not while an agent script is running: only your own click in Angelo can do this.")
NETWORK = n_("An agent script can't use the network. Downloads go through Angelo's download tool.")
PROCESS = n_("An agent script can't change how Angelo's process runs: its limits, priority, identity or what runs at "
             "fork.")
PREFERENCES = n_("An agent script can't change Preferences. Ask the person to change them.")
DRIVER_CODE = n_("An agent script can't write a driver expression that runs Python. A simple expression (math on the "
                 "driver's variables) works.")
STYLE_MODULE = n_("An agent script can't set a style module: its Python runs when the scene renders.")
POLICY = n_("An agent script can't open this file or folder: a deny-read rule (yours or your organization's) covers it.")
COLOR_LIBRARY = n_("An agent script can't give OpenImageIO a colour configuration, context or option of its own, or "
                   "have OpenColorIO merge or pack configurations. OpenImageIO's colour work uses the default "
                   "configuration; for a configuration of your own, apply a PyOpenColorIO processor to the pixels.")
COLOR_UNCHECKED = n_("An agent script can't make this OpenColorIO or OpenImageIO call: Angelo couldn't check which files "
                     "it would read.")
UNREADABLE_PATH = n_("An agent script can't name a file with a value Angelo can't read as a path, such as a "
                     "bytearray or text with a null character. Use a plain string.")
LIBRARY_CRASH = n_("An agent script can't call this OpenImageIO function: in the version Angelo bundles it crashes the "
                   "app. To read an image's details, use ImageInput.open(path).spec() or "
                   "ImageCache.get_imagespec(path).")
LIBRARY_SUBCLASS = n_("An agent script can't make an object of its own subclass of this library class: in the version "
                      "Angelo bundles, such an object crashes the app when it is freed. Use the library's class itself.")
REASONS = (PRIVATE, PROGRAMS, NATIVE, GUARD, STARTUP, OS_STARTUP, TOOL_OUTPUT, AUTORUN, OPERATOR, GRANT, NETWORK,
           PROCESS, PREFERENCES, DRIVER_CODE, STYLE_MODULE, POLICY, COLOR_LIBRARY, COLOR_UNCHECKED,
           UNREADABLE_PATH, LIBRARY_CRASH, LIBRARY_SUBCLASS)


def _native():
    """``_bpy._angelo_guard``: the confinement kept in C (the app). None outside Blender (host tests) or in a build
    without it, where the Python hook below stands in."""
    try:
        import _bpy
    except ImportError:
        return None
    return getattr(_bpy, "_angelo_guard", None)


_guard = _native()


class _PythonConfined(PermissionError):
    """Raised inside the script for an action the confinement refuses; ``reason`` is one of ``REASONS``.

    A network refusal names nothing (as the C ``refuse()`` does): no path, URL, share, host or entry point, in its
    text or on the exception, since whatever the script reads reaches the agent; a share goes to the person only
    (share_refusal_notice). The script knows what it asked for.
    """

    def __init__(self, reason, what=""):
        what = "" if reason in (NETWORK, OUTSIDE, POLICY) else what
        super().__init__(reason + (" (" + what + ")" if what else ""))
        self.reason, self.what = reason, what


ScriptConfined = _guard.ScriptConfined if _guard is not None else _PythonConfined


def reason_of(error):
    """The reason of a ScriptConfined or the corresponding text from a Blender writer."""
    return getattr(error, "reason", None) or next((reason for reason in (*REASONS, OUTSIDE) if reason in str(error)),
                                                  None)


# What each judged event is. Files: (argument index, role, dir_fd argument index or None).
#   role "open": read or write by the open mode; "r": reads; "w": writes; "src": an alias's source (a private file
#   may not get another name); "target": a link's target (may not reach into or above a private folder); "move": a
#   moved path, a write that may carry no protected folder (C: ``Folders::move_refusal``); "fd": a descriptor;
#   "move_to": a move destination; "pattern": a glob pattern's folder; "db": an sqlite database name.
FILE_EVENTS = {
    "open": ((0, "open", None),),
    "os.rename": ((0, "move", 2), (1, "move_to", 3)),
    "os.remove": ((0, "w", 1),), "os.rmdir": ((0, "w", 1),), "os.mkdir": ((0, "w", 2),),
    "os.chmod": ((0, "w", 2),), "os.chown": ((0, "w", 3),), "os.utime": ((0, "w", 3),),
    "os.truncate": ((0, "w", None),), "os.chflags": ((0, "w", None),), "os.lchflags": ((0, "w", None),),
    "os.link": ((0, "src", 2), (1, "w", 3)), "os.symlink": ((0, "target", None), (1, "w", 2)),
    "os.listdir": ((0, "r", None),), "os.scandir": ((0, "r", None),), "os.chdir": ((0, "r", None),),
    "os.fwalk": ((0, "r", 4),), "os.listxattr": ((0, "r", None),), "os.getxattr": ((0, "r", None),),
    "os.setxattr": ((0, "w", None),), "os.removexattr": ((0, "w", None),),
    "shutil.copyfile": ((0, "r", None), (1, "w", None)), "shutil.copymode": ((0, "r", None), (1, "w", None)),
    "shutil.copystat": ((0, "r", None), (1, "w", None)), "shutil.copytree": ((0, "r", None), (1, "w", None)),
    "shutil.move": ((0, "move", None), (1, "move_to", None)), "shutil.rmtree": ((0, "w", 1),),
    "shutil.chown": ((0, "w", None),), "shutil.make_archive": ((0, "w", None), (2, "r", None)),
    "shutil.unpack_archive": ((0, "r", None), (1, "w", None)),
    "sqlite3.connect": ((0, "db", None),), "glob.glob": ((0, "pattern", None),),
    "glob.glob/2": ((0, "pattern", 3),), "tempfile.mkstemp": ((0, "w", None),),
    "tempfile.mkdtemp": ((0, "w", None),), "mmap.__new__": ((0, "fd", None),),
    "_winapi.CreateJunction": ((0, "target", None), (1, "w", None)),
}
PROCESS_EVENTS = frozenset({"subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork",
                            "os.forkpty", "os.startfile", "os.startfile/2", "_winapi.CreateProcess", "pty.spawn",
                            "os.add_dll_directory", "webbrowser.open"})
GUARD_EVENTS = frozenset({"sys.addaudithook", "sys.settrace", "sys.setprofile", "sys.monitoring.register_callback",
                          "sys._current_frames", "gc.get_objects", "gc.get_referrers", "gc.get_referents",
                          "function.__new__", "code.__new__", "cpython._PySys_ClearAuditHooks"})
GUARDED_ATTRIBUTES = frozenset({"__code__", "__defaults__", "__kwdefaults__", "__globals__", "__closure__"})
THREAD_EVENTS = frozenset({"_thread.start_new_thread", "_thread.start_joinable_thread"})
EXTENSIONS = (".so", ".pyd", ".dylib", ".dll")
# Running platform's write/create/truncate flags (never a hard-coded cross-OS mask, which overlaps Linux O_NONBLOCK).
WRITE_FLAGS = (getattr(os, "O_WRONLY", 1) | getattr(os, "O_RDWR", 2) | getattr(os, "O_CREAT", 0)
               | getattr(os, "O_TRUNC", 0) | getattr(os, "O_APPEND", 0) | getattr(os, "O_TEMPORARY", 0))

_hook = {}   # Set once by ``install``: the closures it built (``confined``, ``defer``, ``begin``, ``end``...).


def native():
    """Whether the confinement is the C one (``_bpy._angelo_guard``)."""
    return _guard is not None


def installed():
    return _guard is not None or bool(_hook)


def confined():
    """Whether agent code runs on this thread now (the one signal; False before ``install``)."""
    if _guard is not None:
        return _guard.confined()
    check = _hook.get("confined")
    return check() if check is not None else False


def agent_modal():
    """Whether this thread is inside the modal of an operator an agent script started. Such a modal runs unconfined
    (C tags its handler), yet what it does is the agent's: a tool that commits on the person's key refuses then. False
    without the C module (a host test's stand-in may answer through ``_hook["agent_modal"]``)."""
    if _guard is not None:
        return bool(_guard.in_agent_modal())
    check = _hook.get("agent_modal")
    return bool(check()) if check is not None else False


def agent_modal_pending():
    """Whether an agent modal is still registered, including intervals between callbacks."""
    return agent_modal() or (_guard is not None and bool(_guard.agent_modal_pending()))


def defer(function):
    """``function`` wrapped to run confined wherever it runs later (a timer, a handler, a thread)."""
    return _guard.defer(function) if _guard is not None else _hook["defer"](function)


_audit = sys.audit


def end(findings=None):
    """The executor's report that the script it ran has left the stack (``finally`` right after ``exec``): the sweep
    runs and the thread is no longer confined. ``findings`` (a list) gets what the sweep put back."""
    _audit("angelo.script.end", findings if findings is not None else [])


def run_confined(source, namespace, compiler=None, call_id="", finish=None):
    """Run an agent script's text for the executor (``BlenderExecutor``); returns what its end put back or confined,
    and with ``finish``, ``(findings, finish(namespace))``.

    In the app, ``_angelo_guard.run_confined`` digests the text in C, runs it only when the authority admits that
    text for ``call_id``, compiles it (``compiler``: Angelo's own registered one, the parent-inverse rewrite, called
    as ``compiler(source, namespace=namespace)``) and runs it confined. ``finish`` (the executor's read-back, turning
    the result into plain data) runs inside the confinement, and the garbage is collected there too, so Angelo reads
    none of the script's objects afterwards; what the script made and left is confined at its end. Without the C
    module, the Python hook confines the same run.

    The C confinement installs itself here when nothing installed it yet (a worker, a headless run, a process that
    runs scripts without the add-on registered): through the same ``install_app`` the add-on calls, once. It can't
    be installed while confined, and a run it can't install for is refused (the C side fails closed)."""
    from . import share_refusal_notice, write_refusal_notice
    _ensure_sealed()   # No agent code before the wrapped operators' seal exists (AUD-PB-01).
    with share_refusal_notice.attributed(call_id), write_refusal_notice.attributed(call_id):
        if _guard is not None:
            _ensure_installed()
            return _guard.run_confined(source, MARK, namespace, call_id, compiler, finish)
        code = (compiler(source, namespace=namespace) if compiler is not None
                else compile(source, MARK, "exec", dont_inherit=True))
        return _run_python(code, namespace, finish, call_id.split("/", 1)[0] if "/" in call_id else "")


def _ensure_sealed():
    """The agent's wrapped operators registered and sealed before the first agent code (``wrapped_op_seal``), in a
    window and in a worker alike; nothing when Blender is not here (a host test)."""
    try:
        import bpy  # noqa: F401
    except ImportError:
        return
    if confined():   # Agent code never seals (a script's nested run): the seal is already there or never will be.
        return
    from . import wrapped_op_seal
    try:
        wrapped_op_seal.ensure_sealed()
    except Exception as error:   # noqa: BLE001  A seal failure refuses only the wrapped operations, never a script.
        print("Angelo: the agent's wrapped operations could not be sealed: %s" % error)


def _ensure_installed():
    """Install the C confinement for this app if nothing has (``script_confinement_blender.install_app``)."""
    try:
        import bpy
    except ImportError:   # Not in the app: nothing to install for.
        return
    from . import script_confinement_blender, script_confinement_startup
    if not script_confinement_blender._native_installed:
        script_confinement_blender.install_app(bpy)
    script_confinement_startup.refresh_before_script(bpy)   # The write roots this run pins are current (S1).
    if not _tls_prepared:
        _tls_prepared.append(True)
        try:
            from . import team_http
            team_http.prepare_tls()   # Angelo's own TLS context, built before the first script (net_integrity).
        except Exception:   # noqa: BLE001 - no network setup is no reason not to run; the request builds it later.
            pass


_tls_prepared = []


def refresh_active_roots():
    """Republish the chats' write roots after a change to a chat's folders (``context_folder_host``)."""
    from .script_confinement_startup import refresh_active_roots as refresh

    refresh()


def blender_script_roots(bpy):
    """Blender's script search directories, including those declared in Preferences."""
    scripts = [bpy.utils.user_resource("SCRIPTS")]
    try:
        scripts.extend(directory.directory for directory in bpy.context.preferences.filepaths.script_directories)
    except (AttributeError, TypeError):
        pass
    return list(dict.fromkeys(filter(None, scripts)))


def _run_python(code, namespace, finish=None, chat=""):
    """``exec`` then ``end``, raise or not (the Python hook's runner: what runs here is agent code), for the chat
    ``chat`` (its own folder open to it, as in C: ``open_chat_workspaces``)."""
    findings, finished = [], None
    if _hook:
        _hook["run_chat"](chat)
    try:
        exec(code, namespace)
        if finish is not None:
            finished = finish(namespace)
    finally:
        end(findings)
    return findings if finish is None else (findings, finished)


_chat_parents = []   # What ``open_chat_workspaces`` was given before the Python hook was built (applied at install).
_pending_policy = []   # Deny-read rules added before ``install`` (``add_policy``).


def add_policy(paths=(), patterns=()):
    """Deny-read rules (``policy_deny_read.enforced``): resolved folders/files and folded globs (add-only; refused
    while confined). Before confinement is installed (host tests), queued until ``install``."""
    if _guard is not None:
        _guard.add_policy(list(paths), list(patterns))
    elif _hook:
        _hook["add_policy"](list(paths), list(patterns))
    else:
        _pending_policy.append((tuple(paths), tuple(patterns)))


def open_chat_workspaces(parent, private_names=()):
    """``parent`` holds one folder per chat (``chat_workspace``): a confined script uses the folder of the chat it runs
    for (``run_confined``'s ``<chat id>/<call id>``) freely, though it lies inside a private folder, and no other
    chat's. Below it, a folder named one of ``private_names`` stays private. Add-only; refused while confined."""
    if _guard is not None:
        _guard.add_chat_workspaces([str(parent)], list(private_names))
    elif _hook:
        _hook["add_chat_workspaces"]([str(parent)], list(private_names))
    else:
        _chat_parents.append((str(parent), tuple(private_names)))


def retire_chat(chat_id):
    """The chat ``chat_id`` was deleted: what its scripts left (a timer, a thread, a job) runs for no chat from now on,
    so it opens no chat's folder; a restore runs the chat under a new handle (C, ``chat_retire``). Refused while
    confined. Outside the app there is nothing to retire."""
    retire = getattr(_guard, "retire_chat", None) if _guard is not None else None
    return bool(retire(str(chat_id))) if retire is not None else False


def set_sweep(begin, end):
    """Register a start and end sweep (Angelo's own, at install; refused while confined)."""
    return _guard.set_sweep(begin, end) if _guard is not None else _hook["set_sweep"](begin, end)


def is_agent_code(code):
    return _guard.is_agent_code(code) if _guard is not None else _hook["agent_code"](code)


def findings_fields(findings):
    """The script result's fields for what its end put back or confined (``end``'s findings)."""
    return {"confinement_restored": list(findings[:20])} if findings else {}


def install(private=(), write_only=(), families=(), trusted=(), platform=None, tool_output=(), *, os_startup=()):
    """Install the hook once (later calls only add folders, through ``add_roots``). ``private``: folders a confined
    thread may neither read nor write; ``write_only``: folders it may read but never change (Blender's user config and
    script folders, the app's own); ``families``: (parent, prefix) pairs of private folders; ``trusted``: folders whose
    ``.py`` files are installed code (never the agent's); ``tool_output``: folders it may read but never change,
    where Angelo's own tools save files for scripts (downloads), never trusted. ``os_startup``: the fixed places the
    system, a shell or a desktop session runs on its own (``script_confinement_startup.os_startup``), refused by C
    with their own reason and read-only to the Python hook; a backstop inside the work folders (S1)."""
    global _hook
    if _guard is not None:
        _guard.add_roots(list(private), list(write_only), list(families), list(trusted), list(tool_output),
                         list(os_startup))
        return False
    write_only = (*write_only, *os_startup)
    if _hook:
        _hook["add_roots"](private, write_only, families, trusted, tool_output)
        return False
    from types import MappingProxyType
    from . import script_confinement_paths
    checks = script_confinement_paths.make(platform)
    parts = {}
    from . import script_confinement_hook
    script_confinement_hook.build(checks, parts)
    parts["add_roots"](private, write_only, families, trusted, tool_output)
    for parent, names in _chat_parents:
        parts["add_chat_workspaces"]([parent], list(names))
    for paths, patterns in _pending_policy:
        parts["add_policy"](paths, patterns)
    _pending_policy.clear()
    _hook = MappingProxyType(parts)   # Read-only: a script cannot swap what Angelo's own callers reach here.
    return True
