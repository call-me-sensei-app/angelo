# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``AllowAddOnServers`` false: nothing in Angelo but Angelo's own servers accepts connections (enterprise_policy.rst).

Blender MCP add-ons (Blender Lab's MCP add-on, the BlenderMCP add-on on port 9876) and other remote-control bridges
open a listening socket inside Blender and run the Python an outside program sends, past Angelo's approvals, Undo,
script confinement and the organization's policy. The class they share is "something in Angelo accepts connections",
so while the policy refuses add-on servers every connection-oriented listening socket (TCP, a Unix-domain stream or
SEQPACKET socket, any family) that listens through Python's ``socket`` module is refused unless Angelo's own listener
code authorized that socket (``permit``): from any thread or event loop that listens through it (``socketserver``,
``http.server``, the standard ``asyncio`` loop) and wherever its code was installed (an add-on, an extension in any
repository, a package in ``site-packages``, a startup script, the Text editor). A library that listens in its own
native code (ZeroMQ and Jupyter kernels, gRPC, uvloop) is refused by the native layer this guard drives
(``_bpy._angelo_listen``, bpy_angelo_listen.hh: every ``listen()`` in the process; break-it delta review M1), which
lets Angelo's own listen through for its descriptor and that call only; looking ``listen`` up through ``ctypes`` is
refused here too. The refusal is ``PermissionError(EACCES)`` whose text says why in the person's language (an add-on's Start
reports it). Outgoing connections (also from a bound address) and datagram sockets (UDP, motion capture, OSC) are
untouched, and so is the standard library's ``socket.socketpair`` (Windows' event loops listen on loopback for one).
On Windows a named-pipe server accepts connections with no listen(): creating one (``_winapi.CreateNamedPipe``, or
``CreateNamedPipeW`` looked up through ``ctypes``) is refused unless the first frame above Python's standard
library and installed packages is Angelo's own code (its CLI and workers' pipes) (delta review of 1cf0673c950, S2).
The standard library's private pipe pairs are no server, as ``socketpair`` isn't: ``multiprocessing``'s ``Pipe`` (so
its ``Queue``, ``Pool`` and ``ProcessPoolExecutor``) and ``asyncio``'s subprocess pipes make both ends at once of a
one-instance pipe of a random name (delta review of int29, M1). A ``ctypes`` call of ``listen`` or of the pipe server
through a function pointer (one looked up before arming, by ordinal or with ``GetProcAddress``: int29 N2, int30 S1)
is judged here by its address only where the interpreter audits each foreign call (Python 3.14 on). Python 3.13,
which Angelo bundles, audits none: there the native layer still refuses a ``listen()`` where it interposes, and a
call of Windows' pipe server through a pointer isn't judged at all (a documented limit).

How (break-it review 1ba66edb0e0, M1 and S2): ``socket.socket.listen`` is replaced, so a listen is judged on whatever
thread makes it, and a listen without a bind on a ``socket.socket`` (which binds every interface) too; a Python audit
hook (PEP 578) refuses a bind of a connection-oriented socket whose class doesn't listen through that replacement
(``_socket.socket``, or a class that overrides ``listen``) and a ``ctypes`` lookup of ``listen``; each tick puts the
guard's ``listen`` back if something replaced it (Python audits no class attribute write, so a replacement holds a
tick at most). Calling the base ``_socket.socket.listen`` directly passes here (delta review N1) and is refused
by the native layer. Both are installed the
first time the policy refuses add-on servers in this process, so an unmanaged Angelo pays nothing.

Armed by the system startup module ``scripts/startup/angelo_addon_servers.py`` before any user startup script or
add-on runs, from this computer's policy and the organization's policy the window kept (``team_org_policy``); when
the computer's policy requires the team sign-in and no organization policy is known (no saved copy, or an unreadable
one), add-on servers stay refused until the signed-in organization's policy says otherwise. Then the effective policy
is followed every tick (``external_host.ExternalHost.follow_policy``). Everything that decides is held in ``build``'s
closure, not in module state, and only Angelo's own code changes it through this module's functions (``genuine``);
this computer's refusal can't be lifted through them in the process at all (break-it delta review N5: the closure
itself is reachable to code written to get round this, as below). Not a sandbox: code the person installed runs as
them, and an add-on written to get round this can (native code that makes the system call itself, a helper program,
patching Angelo's own modules); outgoing and UDP bridges are out of scope by design.
"""

import collections
import errno
import os
import socket
import sys
import threading
import types
import weakref

from .ui_text import n_

REFUSED = n_(  # app-name: names the third-party Blender MCP add-ons (a product), not the running app
    "Your organization doesn't allow add-ons to accept connections in Angelo, so this add-on's server can't start. "
    "Blender MCP add-ons let other programs run code in Angelo this way.")
# The same refusal while it is only because a required team sign-in hasn't happened yet (delta review S3).
REFUSED_SIGN_IN = n_("Add-ons can accept connections in Angelo only once you're signed in to your organization's "
                     "Angelo team, so this add-on's server can't start.")
PACKAGE = __name__.rpartition(".")[0] or __name__   # angelo_agent
CONNECTION_KINDS = frozenset(kind for kind in (getattr(socket, "SOCK_STREAM", None),
                                               getattr(socket, "SOCK_SEQPACKET", None)) if kind is not None)
LOOKUPS = frozenset({"ctypes.dlsym", "ctypes.dlsym/handle"})   # ctypes resolving a native function by name.
LISTEN_NAMES = frozenset({"listen", "_listen", b"listen", b"_listen"})   # libc's, ws2_32's (and Mach-O's underscore).
# Windows' named-pipe servers accept connections with no listen(): multiprocessing's AF_PIPE Listener and asyncio's
# start_serving_pipe through _winapi, any code through kernel32 (delta review of 1cf0673c950, S2).
PIPE_EVENTS = frozenset({"_winapi.CreateNamedPipe"})
PIPE_NAMES = frozenset({"CreateNamedPipeW", "CreateNamedPipeA", b"CreateNamedPipeW", b"CreateNamedPipeA"})
# The standard library's private pipe pairs on Windows: (module, function) that creates a pipe and its other end.
PIPE_PAIRS = (("multiprocessing.connection", "Pipe"), ("asyncio.windows_utils", "pipe"))
# A foreign call through ctypes, (address, arguments), where the interpreter audits each one (Python 3.14 on);
# Python 3.13 raises it only from the private ``_ctypes.call_function`` helper, never for an ordinary call.
CALL = "ctypes.call_function"
FIRST_PIPE_INSTANCE = 0x00080000   # FILE_FLAG_FIRST_PIPE_INSTANCE: the open mode every private pair asks for.
# Every Windows module that implements the pipe server: kernel32's export is a stub into kernelbase at another
# address, and the API set resolves to kernelbase (delta review of int30, S1).
# The C functions a private pair makes and connects its two ends with, as the guard first saw them (int31 review N1).
WINAPI_NAMES = ("CreateNamedPipe", "CreateFile", "ConnectNamedPipe")
PIPE_LIBRARIES = ("kernel32", "kernelbase", "api-ms-win-core-namedpipe-l1-2-0", "api-ms-win-core-namedpipe-l1-1-0")


def library_folders():
    """The folders of Python's standard library and installed packages (normcased, with a trailing separator): their
    frames are never a caller of their own, only the code that called into them."""
    import sysconfig
    folders = set()
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        path = sysconfig.get_path(key)
        if path:
            folders |= {os.path.normcase(os.path.join(form, "")) for form in (path, os.path.realpath(path))}
    return tuple(sorted(folders))


# Each refusal as the main thread last translated it. Blender translates on the main thread only (blt_translation.cc,
# ``BLI_thread_is_main``: elsewhere it returns the English text), and add-on servers usually start on a thread.
_shown = globals().get("_shown") or {}   # template -> its translation (a reload keeps what it had).


def message(template=REFUSED):
    """``template`` (``REFUSED`` or ``REFUSED_SIGN_IN``) in the person's language (the add-on reports it): translated
    on the main thread, which remembers it for every other thread; English before the main thread first translates it."""
    if threading.current_thread() is not threading.main_thread():
        return _shown.get(template, template)
    try:
        from .ui_text import rpt_
        _shown[template] = text = rpt_(template)
        return text
    except Exception:  # noqa: BLE001 - the refusal never depends on its translation.
        return _shown.get(template, template)


def remember_message():
    """Main thread, each tick while add-on servers are refused: keeps the refusal other threads raise in the current
    interface language (one catalogue lookup)."""
    if _guard.refused():
        message(_guard.why())


def connection_oriented(sock):
    """Whether ``sock`` can accept connections once it listens (stream or seqpacket, any family)."""
    return getattr(sock, "type", None) in CONNECTION_KINDS


def socketpair_codes(module=socket):
    """The standard library's own socketpair functions written in Python (Windows' fallback listens on loopback for
    the one connection it makes): judged by code object, so a function of that name in another file never counts."""
    codes = set()
    for name in ("socketpair", "_fallback_socketpair"):
        function = getattr(module, name, None)
        if isinstance(function, types.FunctionType) and os.path.realpath(function.__code__.co_filename) == \
                os.path.realpath(module.__file__):
            codes.add(function.__code__)
    return frozenset(codes)


def pipe_pair_codes(pairs=PIPE_PAIRS, platform=sys.platform):
    """``{code: module globals}`` of the standard library's private pipe pairs (``PIPE_PAIRS``), from the standard
    library's own files as for ``socketpair_codes``; none off Windows (no import). A frame counts only when it runs
    that code with that module's own globals, and only for a pipe opened FIRST_PIPE_INSTANCE (int30 review N1). Each makes a one-instance pipe of a random
    name with FILE_FLAG_FIRST_PIPE_INSTANCE and connects its own client end at once: never a listener another program
    can reach (delta review of int29, M1). ``multiprocessing``'s AF_PIPE Listener and asyncio's pipe server stay
    refused: they create their pipes elsewhere (``PipeListener._new_handle``, ``PipeServer._server_pipe_handle``)."""
    if platform != "win32":
        return {}   # The same kind everywhere: the hook looks a frame's code up in it.
    import importlib
    codes = {}
    for module_name, name in pairs:
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        function = getattr(module, name, None)
        if isinstance(function, types.FunctionType) and isinstance(getattr(module, "__file__", None), str) and \
                os.path.realpath(function.__code__.co_filename) == os.path.realpath(module.__file__) and \
                function.__globals__ is module.__dict__:
            codes[function.__code__] = module.__dict__
    return codes


def winapi_capture(platform=sys.platform):
    """``(_winapi, ((name, function), ...))`` at the first install, Windows only (None elsewhere): a pair frame counts
    only while its module's ``_winapi`` is that module and those functions are unchanged, so monkeypatching the
    standard library (a shim whose CreateFile or ConnectNamedPipe does nothing) makes the pipe a server again."""
    if platform != "win32":
        return None
    try:
        import _winapi
    except ImportError:
        return None
    return _winapi, tuple((name, getattr(_winapi, name, None)) for name in WINAPI_NAMES)


def native_addresses(platform=sys.platform, strict=False):
    """(``listen``'s addresses, the pipe server's addresses): what a ``ctypes`` call of them calls, resolved once
    through fresh library objects (never a cache an add-on shares). Empty where they can't be resolved; ``strict``
    (the Windows proof's test) raises instead, and requires every pipe library to load and resolve."""
    try:
        import ctypes
        if platform == "win32":
            listens = ((ctypes.WinDLL("ws2_32"), ("listen",)),)   # wsock32's listen forwards to it: one address.
            pipes = tuple((library, ("CreateNamedPipeW", "CreateNamedPipeA"))
                          for library in _libraries(ctypes, PIPE_LIBRARIES, ctypes.WinDLL))
        else:   # The process's (Angelo's own executable's where it exports one) and the C library's own.
            libc = "/usr/lib/libSystem.B.dylib" if platform == "darwin" else "libc.so.6"
            listens, pipes = tuple((library, ("listen",)) for library in _libraries(ctypes, (None, libc))), ()

        def resolve(targets):
            found = set()
            for library, names in targets:
                for name in names:
                    try:
                        found.add(ctypes.cast(getattr(library, name), ctypes.c_void_p).value)
                    except AttributeError:
                        if strict and not name.endswith("A"):   # The API sets hold the W form only.
                            raise
            return frozenset(address for address in found if address)
        if strict and (len(pipes) != len(PIPE_LIBRARIES) if platform == "win32" else not listens):
            raise OSError("a library that implements listen or the pipe server didn't load")
        return resolve(listens), resolve(pipes)
    except Exception:  # noqa: BLE001 - no ctypes, or no library: the name checks still hold.
        if strict:
            raise
        return frozenset(), frozenset()


def _libraries(ctypes, names, kind=None):
    """The libraries of ``names`` that load (``None``: the process itself)."""
    found = []
    for name in names:
        try:
            found.append((kind or ctypes.CDLL)(name))
        except OSError:
            pass
    return found


def genuine_module(frame, package=PACKAGE, folder=None):
    """Whether ``frame`` runs code of one of Angelo's own modules: a module of ``package`` in ``sys.modules`` whose
    globals the frame uses, loaded from ``folder`` (this package's real folder)."""
    folder = folder or os.path.join(os.path.dirname(os.path.realpath(__file__)), "")
    scope = frame.f_globals
    name = scope.get("__name__")
    if not isinstance(name, str) or not (name == package or name.startswith(package + ".")):
        return False
    module = sys.modules.get(name)
    path = getattr(module, "__file__", None)
    return getattr(module, "__dict__", None) is scope and isinstance(path, str) and \
        os.path.realpath(path).startswith(folder)


def stack_modules(frame, limit=64):
    """The module names of ``frame`` and its callers, innermost first (no file read, any thread)."""
    names = []
    while frame is not None and len(names) < limit:
        name = frame.f_globals.get("__name__")
        if isinstance(name, str) and (not names or names[-1] != name):
            names.append(name)
        frame = frame.f_back
    return tuple(names)


def modules_of(path):
    """The modules a native refusal's image (``_bpy._angelo_listen``) belongs to, innermost first, as the notice names
    code (``stack_modules``): the module whose file it is, then each package whose folder holds it, deepest first. A
    plain module beside it is not one (its folder is its package's). Main thread; only after a refusal."""
    real, found = os.path.realpath(path), []
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if not isinstance(file, str):
            continue
        file = os.path.realpath(file)
        folder = os.path.dirname(file)
        package = os.path.basename(file).startswith("__init__.")
        if real == file or (package and real.startswith(folder + os.sep)):
            found.append((real == file, len(folder), name))
    return tuple(name for _exact, _length, name in sorted(found, reverse=True))


def native():
    """``(module, token)`` of the native layer (bpy_angelo_listen.hh: every ``listen()`` in the process, Python's or a
    native library's), claimed once; None outside Angelo (host tests) or when something claimed it first."""
    try:
        import _bpy
        module = _bpy._angelo_listen
        return module, module.claim()
    except (ImportError, AttributeError, PermissionError):
        return None


def build(install=sys.addaudithook, socket_class=socket.socket, genuine=genuine_module, getframe=sys._getframe,
          refusal=message, pair_codes=None, log=None, libraries=None, pipe_pairs=pipe_pair_codes,
          addresses=native_addresses, winapi=winapi_capture, native=None):
    """The guard: its functions, with everything they decide by held in this closure (``install`` puts the audit
    hook in; tests pass a list's ``append`` and a ``socket.socket`` subclass). ``pipe_pairs`` and ``addresses`` are
    called once, when the guard is first installed, so an unmanaged Angelo imports nothing for them."""
    import _socket
    base_listen = _socket.socket.listen
    pairs = socketpair_codes() if pair_codes is None else pair_codes
    kinds, lookups, listen_names, pipes, pipe_names, call = CONNECTION_KINDS, LOOKUPS, LISTEN_NAMES, PIPE_EVENTS, \
        PIPE_NAMES, CALL
    first_instance = FIRST_PIPE_INSTANCE
    libraries = library_folders() if libraries is None else libraries
    _normcase = os.path.normcase
    permitted = weakref.WeakSet()
    state = {"refused": False, "installed": False, "armed": False, "machine": False, "why": REFUSED}
    found = {"pairs": {}, "listen": frozenset(), "pipes": frozenset(), "winapi": None}   # Filled at the first install.

    def intact(scope):
        """The pair's module still calls the ``_winapi`` the guard captured, its functions unchanged (int31 N1)."""
        captured = found["winapi"]
        if captured is None or scope.get("_winapi") is not captured[0]:
            return False
        return all(_getattr(captured[0], name, None) is function for name, function in captured[1])
    known = {}   # id(globals) -> globals of Angelo modules already checked (``genuine``).
    _PermissionError, _getattr, _type, _id, _EACCES, _TypeError = PermissionError, getattr, type, id, errno.EACCES, \
        TypeError

    def authorized(sock):
        try:
            return sock in permitted
        except _TypeError:   # No weak reference to it (``_socket.socket``): never one Angelo authorized.
            return False

    # Each refusal, for the person's notice (addon_server_notice, main thread): the module names on the refused code's
    # stack, innermost first. Appended on whatever thread refused (a deque's append is atomic); it decides nothing.
    # The guard's own log: a guard built elsewhere (a test's) never fills the app guard's notice queue.
    refusals = collections.deque(maxlen=16)
    record = refusals.append if log is None else log

    def refuse():
        try:
            record(stack_modules(getframe(2)))   # The code that listened or bound, for the person's notice.
        except Exception:  # noqa: BLE001 - the refusal never depends on its notice.
            pass
        raise _PermissionError(_EACCES, refusal(state["why"]))

    def why(policy):
        """The refusal's text: to sign in while only a required team sign-in's absence refuses (delta review S3)."""
        awaiting = not state["machine"] and "allow_add_on_servers" in _getattr(policy, "awaiting_sign_in", ())
        state["why"] = REFUSED_SIGN_IN if awaiting else REFUSED

    def ours(depth):
        """The function ``depth`` frames up runs Angelo's own code (checked once per module)."""
        return genuine_frame(getframe(depth + 1))

    def angelos_caller(frame):
        """The first frame above the standard library and installed packages runs Angelo's own code: the caller of
        a library, never the library (an add-on's multiprocessing Listener is the add-on's). A standard-library
        callable that an Angelo frame runs counts as Angelo's (an event loop Angelo runs, say): no Angelo code runs
        others' callables that create pipes today, and one that does must not (delta review of int29, N3)."""
        while frame is not None and _normcase(frame.f_code.co_filename).startswith(libraries):
            frame = frame.f_back
        return frame is not None and genuine_frame(frame)

    def genuine_frame(frame):
        scope = frame.f_globals
        if known.get(_id(scope)) is scope:
            return True
        if genuine(frame):
            known[_id(scope)] = scope
            return True
        return False

    listen_layer, token = native if native is not None else (None, None)

    def listen(self, *backlog):
        if state["refused"]:
            if not authorized(self) and getframe(1).f_code not in pairs:
                refuse()
            if listen_layer is not None:   # Allowed here: past the native layer too, for this descriptor and this call only.
                fd = self.fileno()
                listen_layer.allow(token, fd)
                try:
                    return base_listen(self, *backlog)
                finally:
                    listen_layer.done(token, fd)
        return base_listen(self, *backlog)

    def hook(event, args):
        if event != "socket.bind":
            if not state["refused"]:
                return
            if event in pipes:
                caller = getframe(1)
                pair = found["pairs"].get(caller.f_code)
                private = pair is not None and caller.f_globals is pair and len(args) > 1 and \
                    _type(args[1]) is int and args[1] & first_instance and intact(pair)
                if not private and not angelos_caller(caller):
                    refuse()   # A named-pipe server: Angelo's own CLI and workers only (delta review S2; M1).
            elif event == call and args:
                address = args[0]
                if address in found["listen"] or (address in found["pipes"] and not angelos_caller(getframe(1))):
                    refuse()   # listen or the pipe server called through ctypes, however looked up (int29 N2),
                    # where the interpreter audits each call: 3.13 raises this only from _ctypes.call_function.
            elif event in lookups and len(args) > 1:
                name = args[1]
                if name in listen_names:
                    refuse()   # ctypes resolving ``listen`` would listen past this guard (delta review M1's repro).
                elif name in pipe_names and not angelos_caller(getframe(1)):
                    refuse()   # kernel32's pipe server by name (by ordinal: at its call, above, where calls are audited).
            return
        if not state["refused"]:
            return
        sock = args[0]
        if _getattr(sock, "type", None) in kinds and _getattr(_type(sock), "listen", None) is not listen and \
                not authorized(sock):
            refuse()   # A socket whose listen this guard never sees: judged at its bind.

    def set_refused(value):
        if value and not state["installed"]:
            found["pairs"] = pipe_pairs()                       # Before the hook: their imports and lookups pass.
            found["winapi"] = winapi()
            found["listen"], found["pipes"] = addresses()
            socket_class.listen = listen
            install(hook)   # Never removed (PEP 578): ``refused`` decides, so a later allow costs a comparison.
            state["installed"] = True
        if value:   # Python's side first, so a listen it allows is allowed natively too; lifted, the native side first.
            state["refused"] = True
        if listen_layer is not None and state["installed"]:   # Never asked while nothing was ever refused (unmanaged).
            listen_layer.set_refused(token, bool(value))
        state["refused"] = bool(value)

    def arm(machine, policy=None):
        """Once per process, at startup: ``machine`` the computer's policy (its refusal holds for the process),
        ``policy`` what applies until the first tick (``managed_policy.with_kept_organization``; None: the machine's).
        ``machine`` None: the policy couldn't be read, so refused until the first tick decides (delta review N3)."""
        if not ours(1) or state["armed"]:
            return
        state.update(armed=True, machine=machine is not None and not machine.allow_add_on_servers)
        effective = machine if policy is None else policy
        why(effective)
        set_refused(state["machine"] or effective is None or not effective.allow_add_on_servers)

    def follow(policy):
        """Every tick: the effective policy (``managed_policy.current``: the strictest while a required team sign-in
        has no organization policy known)."""
        if not ours(1):
            return
        state["armed"] = True
        why(policy)
        refused = state["machine"] or not policy.allow_add_on_servers
        if refused != state["refused"]:
            set_refused(refused)
        if state["installed"] and socket_class.__dict__.get("listen") is not listen:
            socket_class.listen = listen   # Python audits no class attribute write: one put back holds a tick at most.
        if listen_layer is not None and state["installed"]:
            if refused:
                listen_layer.rescan()   # Windows: modules mapped since the last look (a backstop for the loader's notice).
            for path in listen_layer.refusals():   # Native libraries refused since the last tick, for the person's notice.
                refusals.append(modules_of(path) or (path,))

    def permit(sock):
        """Angelo's own listener authorizes ``sock`` (before its bind and listen); returns it."""
        if ours(1):
            permitted.add(sock)
        return sock

    return types.SimpleNamespace(arm=arm, follow=follow, permit=permit, refused=lambda: state["refused"],
                                 why=lambda: state["why"],
                                 installed=lambda: state["installed"], hook=hook, listen=listen, refusals=refusals,
                                 native=lambda: listen_layer is not None and listen_layer.installed())


_guard = globals().get("_guard") or build(native=native())   # A reload keeps the guard it already armed.
follow, permit, refused, refusals = _guard.follow, _guard.permit, _guard.refused, _guard.refusals


def arm_at_start(storage_directory=None):
    """Before any user startup script or add-on runs (``scripts/startup/angelo_addon_servers.py``): this computer's
    policy and the organization's policy the window kept from its last sign-in (an unreadable copy counts as the
    strictest; none under a required team sign-in too). Once per process; a failure to read refuses until the first
    tick decides, never a crash at startup."""
    try:
        from . import managed_policy, storage
        machine = managed_policy.machine()
        _guard.arm(machine, managed_policy.with_kept_organization(
            machine, storage_directory or storage.connection_directory()))
    except Exception as error:  # noqa: BLE001 - startup never fails here.
        print("Angelo: the add-on server policy could not be read at startup:", type(error).__name__, error)
        _guard.arm(None, None)
