# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Python stand-in for script confinement, built once by ``build`` (doc/angelo/script_confinement.rst).

Uses resolved path checks and STARTUP for registered startup paths; everything called is bound in ``build``'s
closure so script rebinds change nothing it relies on.
"""

import functools
import sys
import threading
import uuid

from .script_confinement import (DRIVER, EXTENSIONS, FILE_EVENTS, GENERIC, GUARD, GUARD_EVENTS, GUARDED_ATTRIBUTES,
                                 MARK, NATIVE, NETWORK, POLICY, PRIVATE, PROCESS_EVENTS, PROGRAMS, STARTUP,
                                 TOOL_OUTPUT, UNREADABLE_PATH, THREAD_EVENTS, ScriptConfined)


def build(checks, parts):
    """Every function the hook calls is bound here, once."""
    import _thread
    import os
    from .policy_globs import PolicyMatcher
    resolve, sep, windows, altsep = checks.resolve, checks.sep, checks.on_windows, ("/" if checks.sep == "\\" else None)
    private_roots, write_roots, trusted_roots, tool_roots, discovery_roots = (checks.roots() for _ in range(5))
    policy_rules = PolicyMatcher(checks)
    open_names, key, chat_parents, family = set(), checks.key, checks.roots(), checks.families()
    from .script_confinement_moves import MOVED_PROTECTED as moved_protected, build as build_moves
    moved_refusal = build_moves(key, sep, (private_roots, policy_rules.roots, write_roots, discovery_roots, tool_roots), family,
                                lambda resolved: own_chat_folder(resolved), open_names, GUARD)
    getframe, _isinstance, _str, _bytes, _int, _type = sys._getframe, isinstance, str, bytes, int, type
    _fsdecode, _split = os.fsdecode, os.path.split
    _isdir, _join, _basename = os.path.isdir, os.path.join, os.path.basename
    _id, _len, _OSError, _TypeError, _ValueError = id, len, OSError, TypeError, ValueError
    _getattr, _any, _AttributeError, _zip, _Exception = getattr, any, AttributeError, zip, Exception
    Refusal, function_type, partial, module_type = ScriptConfined, _type(build), functools.partial, _type(sys)
    code_type = _type(build.__code__)
    # Constants as they are now: a script that rebinds this module's names changes nothing the hook reads.
    mark, driver, generic, extensions = MARK, DRIVER, GENERIC, EXTENSIONS
    file_events, process_events, guard_events = dict(FILE_EVENTS), PROCESS_EVENTS, GUARD_EVENTS
    thread_events, guarded_attributes = THREAD_EVENTS, GUARDED_ATTRIBUTES
    private_reason, programs, native, guard, startup = PRIVATE, PROGRAMS, NATIVE, GUARD, STARTUP
    network, tool_output, unreadable_path, policy_reason = NETWORK, TOOL_OUTPUT, UNREADABLE_PATH, POLICY
    network_prefixes = ("socket.", "http.client.", "urllib.Request", "ftplib.", "smtplib.", "imaplib.", "poplib.",
                        "nntplib.", "telnetlib.")
    local = threading.local()
    names = {}            # File names of code made while confined (not installed files): the agent's.
    codes = {}            # id(code) -> code: code objects run while confined (exec of strings, unknown files).
    armed = [False]       # Whether any agent code has run in this process (until then nothing walks the stack).

    # The executor's own ``run_confined`` frame: what it runs is agent code whatever file name it was compiled under
    # (a script may rebind ``script_source.SCRIPT_FILE`` for the next one).
    from .script_confinement import _run_python
    runner_code = _run_python.__code__
    trampoline_namespace = {}
    exec(compile("def confined_call(function, /, *args, **kwargs):\n    return function(*args, **kwargs)\n",
                 mark, "exec"), trampoline_namespace)   # Before the hook exists: it does not arm it.
    confined_call = trampoline_namespace["confined_call"]

    def agent_code(code):
        name = code.co_filename
        return name == mark or name == driver or name in names or _id(code) in codes

    def on_stack(depth):
        """Whether agent code is on this thread's stack, from the frame ``depth`` levels above the caller."""
        try:
            frame = getframe(depth)
        except _ValueError:
            return False
        while frame is not None:
            if agent_code(frame.f_code):
                return True
            frame = frame.f_back
        return False

    def judged_here(depth):
        """Confined: agent code on the stack, or a script started on this thread and not yet reported ended."""
        return _getattr(local, "pending", False) or on_stack(depth + 1)

    def is_confined():
        return armed[0] and judged_here(2)

    def defer_function(function):
        if _isinstance(function, partial) and function.func is confined_call:
            return function
        pin = _getattr(local, "write_pin", None)
        wrapped = partial(confined_call, write_policy.bind_pin(local, pin, function) if pin is not None else function)
        try:
            wrapped.__dict__.update(_getattr(function, "__dict__", {}))   # bpy.app.handlers.persistent and the like.
        except (_TypeError, _AttributeError):
            pass
        return wrapped

    def taint(code, depth=0):
        if depth > 64 or _id(code) in codes:
            return
        codes[_id(code)] = code
        for constant in code.co_consts:
            if _type(constant) is _type(code):
                taint(constant, depth + 1)

    def fspath_or_none(path, _fspath=os.fspath):
        try:
            return _fspath(path)
        except _TypeError:
            return None

    def installed_file(name):
        if not _isinstance(name, _str):
            return False
        if name.startswith("<frozen "):
            return True
        if name.startswith("<"):
            return False
        try:
            resolved = resolve(name)
        except (_OSError, _TypeError, _ValueError):
            return False
        return resolved is not None and trusted_roots.holds(resolved)

    def refuse(reason, what=""):
        raise Refusal(reason, what if _isinstance(what, _str) else "")

    from .write_roots_standin import StandinWriteRoots
    write_policy = StandinWriteRoots(checks, is_confined, refuse, guard)
    flags_write, flags_create = write_policy.flags_write, write_policy.flags_create

    def judge_path(value, role, dir_fd, event, mode=None, is_create=False):
        if role == "move" and not _isinstance(value, (_str, _bytes)):
            refuse(unreadable_path, event)   # Past the ``shutil.move`` wrapper, which makes paths text.
        if role == "db":
            if not _isinstance(value, (_str, _bytes)) or value in ("", ":memory:", b"", b":memory:"):
                return
            if _isinstance(value, _bytes):
                value = value.decode("utf-8", "surrogateescape")
            if value.startswith("file:"):
                value = value[5:].split("?", 1)[0]
                if value.startswith("//"):
                    value = value[2:]
            role = "w"
        elif role == "pattern":
            if not _isinstance(value, (_str, _bytes)):
                return
            text = value if _isinstance(value, _str) else value.decode("utf-8", "surrogateescape")
            cut = _len(text)
            for wildcard in "*?[":
                found = text.find(wildcard)
                if found >= 0 and found < cut:
                    cut = found
            text = text[:cut]
            last = max(text.rfind(sep), text.rfind(altsep) if altsep else -1)
            value = text[:last + 1] if last >= 0 else "."
            role = "r"
        if value is None:
            return
        try:
            resolved = resolve(value, dir_fd)
        except (_OSError, _TypeError, _ValueError):
            refuse(private_reason, event)   # Fail closed: a path that cannot be resolved is not opened while confined.
        if resolved is None:
            return   # A pipe or a socket: no file.
        chain = checks.ancestors(resolved)
        if private_here(resolved, chain):
            refuse(private_reason, resolved)
        if policy_rules.holds(resolved, chain) or (role == "target" and policy_rules.above(resolved)):
            refuse(policy_reason, resolved)
        if role == "move":   # Carries what it holds to a path no root names (C: ``Folders::move_refusal``).
            role = "w"
            if (private_roots.above(resolved) or policy_rules.above(resolved) or write_roots.above(resolved)
                    or discovery_roots.above(resolved) or tool_roots.above(resolved) or family.parent_within(resolved)):
                refuse(moved_protected, resolved)
            text = value if _isinstance(value, _str) else _fsdecode(value)
            stripped = text.rstrip(sep + "/")   # The entry itself, never what a trailing separator would follow.
            drive_root = windows and _len(stripped) == 2 and stripped[1] == ":"   # ``C:\\``: the drive's root.
            head, tail = _split(stripped if stripped and not drive_root else text)
            try:   # Its folder resolved, its own name as given: the walk follows nothing at the source.
                base = resolve(head or ".", dir_fd) if tail else None
            except (_OSError, _TypeError, _ValueError):
                base = None
            reason = moved_refusal(base.rstrip(sep) + sep + tail if base else resolved, resolved)
            if reason is not None:
                refuse(reason, resolved)
        if role == "target" and (private_roots.above(resolved) or write_roots.above(resolved)
                                 or discovery_roots.above(resolved) or tool_roots.above(resolved)):
            refuse(private_reason, resolved)
        if role == "move_to":
            if write_roots.above(resolved) or discovery_roots.above(resolved):
                refuse(startup, resolved)
            if tool_roots.above(resolved):
                refuse(tool_output, resolved)
            role = "w"
        if role in ("w", "src", "target") and (write_roots.holds(resolved, chain)
                                                or discovery_roots.holds(resolved, chain)):
            refuse(startup, resolved)
        if role in ("w", "src", "target") and tool_roots.holds(resolved, chain):
            refuse(tool_output, resolved)
        if role == "w" and write_policy.active:
            write_policy.check_write(resolved, event, _getattr(local, "write_pin", None), mode,
                                     is_create=is_create, raw=value, dir_fd=dir_fd)

    def open_writes(args):
        mode = args[1] if _len(args) > 1 else None
        if _isinstance(mode, _str):
            return _any(letter in mode for letter in "wax+")
        return flags_write(args[2] if _len(args) > 2 else 0)

    def judge(event, args):
        if event in file_events:
            for index, role, dir_fd_index in file_events[event]:
                if index >= _len(args):
                    continue
                dir_fd = args[dir_fd_index] if dir_fd_index is not None and dir_fd_index < _len(args) else None
                if not _isinstance(dir_fd, _int):
                    dir_fd = None
                if role == "open":
                    role = "w" if open_writes(args) else "r"
                value = args[index]
                if role == "move_to" and event == "shutil.move":
                    if not _isinstance(value, (_str, _bytes)):
                        refuse(unreadable_path, event)
                    if _isdir(value):
                        value = _join(_fsdecode(value), _basename(_fsdecode(args[0]).rstrip(sep + "/")))
                mode = args[1] if event == "os.chmod" and _len(args) > 1 and _isinstance(args[1], _int) else None
                judge_path(value, role, dir_fd, event, mode)
        elif event == "os.add_dll_directory":   # An installed package's own folder only (as in C): nothing planted.
            if not (args and installed_file(fspath_or_none(args[0]))):
                refuse(native, event)
        elif event in process_events:
            refuse(programs, event)
        elif event in guard_events:
            refuse(guard, event)
        elif event in thread_events:
            function = args[0] if args else None
            if not (_isinstance(function, partial) and function.func is confined_call):
                refuse(guard, event)
        elif event.startswith("ctypes."):
            refuse(native, event)
        elif event.startswith(network_prefixes):
            refuse(network, event)
        elif event == "import":
            filename = args[1] if _len(args) > 1 else None
            if _isinstance(filename, _str) and filename.lower().endswith(extensions) and not installed_file(filename):
                refuse(native, filename)
        elif event == "object.__setattr__" or event == "object.__delattr__":
            name = args[1] if _len(args) > 1 else None
            if name in guarded_attributes and (_type(args[0]) is function_type or name == "__code__"
                                               or _type(args[0]) is module_type):
                refuse(guard, name)

    judged = frozenset(file_events) | process_events | guard_events | thread_events | {
        "import", "object.__setattr__", "object.__delattr__"}

    def hook(event, args):
        if event == "exec":
            code = args[0] if args else None
            if _type(code) is not code_type:
                return
            if _getattr(local, "busy", False):
                return
            try:
                from_runner = armed[0] and getframe(1).f_code is runner_code
            except _ValueError:
                from_runner = False
            if code.co_filename == mark or from_runner:
                armed[0] = True
                local.busy = True
                try:
                    if from_runner and not agent_code(code):
                        taint(code)
                    if not on_stack(2):
                        start()   # A script starts (not agent code running more of its own).
                finally:
                    local.busy = False
                return
            if not armed[0]:
                return
            if agent_code(code):
                return
            local.busy = True
            try:
                if on_stack(2) and not installed_file(code.co_filename):
                    taint(code)
            finally:
                local.busy = False
            return
        if not armed[0]:
            return
        if event == "angelo.script.end":
            finish(args)
            return
        if event == "compile":
            name = args[1] if _len(args) > 1 else None
            if not _isinstance(name, _str) or name in generic or name in names or _getattr(local, "busy", False):
                return
            local.busy = True
            try:
                if on_stack(2) and not installed_file(name):
                    names[name] = True
            finally:
                local.busy = False
            return
        if event not in judged and not event.startswith("ctypes.") and not event.startswith(network_prefixes):
            return
        if _getattr(local, "busy", False):
            return
        local.busy = True
        try:
            if judged_here(2):
                judge(event, args)
        finally:
            local.busy = False

    # A script's start and end on its thread: confined until the executor's end event (fails closed).
    sweeps = []   # (begin, end) from ``set_sweep``, once.

    def start():
        snapshots = []
        for begin, _end in sweeps:   # Before the thread is confined: the snapshots run as Angelo.
            try:
                snapshots.append(begin())
            except _Exception:   # noqa: BLE001 - a snapshot that fails leaves its end nothing to do.
                snapshots.append(None)
        local.snapshots = snapshots
        local.write_pin = write_policy.pin_from_stack(getframe)
        local.pending = True

    def finish(args):
        if _getattr(local, "busy", False):
            return
        local.busy = True
        try:
            if on_stack(2):
                refuse(guard, "end")   # Only the executor, after the script's code has left the stack.
            local.chat = ""   # Whatever ran, this thread runs for no chat now.
            if not _getattr(local, "pending", False):
                return
            local.pending = False   # The script has ended; its sweep runs as Angelo.
            local.write_pin = None
            findings = []
            for (_begin, end), snapshot in _zip(sweeps, _getattr(local, "snapshots", ())):
                if snapshot is not None:
                    try:
                        findings.extend(end(snapshot))
                    except _Exception:   # noqa: BLE001 - one sweep failing never stops the others.
                        findings.append("sweep failed")
            local.snapshots = ()
            box = args[0] if args else None
            if _type(box) is _type([]):
                box.extend(findings)
        finally:
            local.busy = False

    def set_sweep(begin, end):
        if on_stack(2) or _getattr(local, "pending", False):
            refuse(guard, "set_sweep")
        sweeps.append((begin, end))

    def check_path(path, role="w"):
        """Refuse ``path`` for a confined thread as a file event would (the operator gate's path arguments)."""
        if not is_confined():
            return
        local.busy = True
        try:
            judge_path(path, role, None, "operator")
        finally:
            local.busy = False

    def add_roots(private=(), write_only=(), families=(), trusted=(), tool_output=(), *, discovery=None):
        for group, items in ((private_roots, private), (write_roots, write_only),
                             (trusted_roots, trusted), (tool_roots, tool_output)):
            for folder in items:
                group.add(folder)
        for parent, prefix in families:
            family.add(parent, prefix)
        if discovery is not None:
            discovery_roots.reset(discovery)

    def own_chat_folder(resolved):
        """Key of this run's chat workspace holding ``resolved``, else None (C: Folders::chat_parents)."""
        chat = _getattr(local, "chat", "")
        if not chat:
            return None
        path_key, chat_key = key(resolved), key(chat)
        for root in chat_parents.keys:
            own = (root if root.endswith(sep) else root + sep) + chat_key
            if path_key == own or path_key.startswith(own + sep):
                return own
        return None

    def private_here(resolved, chain):
        """Private unless inside this chat's own folder or a trusted write-only folder; deeper private/family/names stay private."""
        opened = own_chat_folder(resolved) or (trusted_roots.deepest(resolved) if write_roots.holds(resolved, chain) else None)
        if opened is None:
            return private_roots.holds(resolved, chain) or family.holds(resolved)
        parent = opened[:opened.rstrip(sep).rfind(sep)] or sep
        below = key(resolved)[_len(opened):].split(sep)
        return (family.holds(resolved) or _any(part in open_names for part in below if part)
                or private_roots.inside_of(resolved, opened, chain, checks.ancestors(parent)))

    def add_chat_workspaces_guarded(parents, private_names):
        if on_stack(2):
            refuse(guard, "add_chat_workspaces")
        for name in private_names:
            open_names.add(key(name))
        for folder in parents:
            chat_parents.add(folder)

    def run_chat(chat):
        """Executor-only: bind this thread's run to canonical UUID ``chat`` (or none); deferred work gets none."""
        if on_stack(2):
            refuse(guard, "run_chat")
        try:
            local.chat = chat if _isinstance(chat, _str) and str(uuid.UUID(chat)) == chat else ""
        except _ValueError:
            local.chat = ""

    def add_roots_guarded(*args, **kwargs):
        if on_stack(2):
            refuse(guard, "add_roots")   # Only Angelo's own code can register folders.
        add_roots(*args, **kwargs)

    def add_policy_guarded(paths=(), patterns=()):
        if on_stack(2):
            refuse(guard, "add_policy")
        policy_rules.add(paths, patterns)

    # Work started while confined runs confined (backed by the thread audit check above).
    def start_wrapper(original):
        return lambda function, *args, **kwargs: original(defer_function(function) if is_confined() else function, *args, **kwargs)

    for module, name in ((_thread, "start_new_thread"), (_thread, "start_new"), (_thread, "start_joinable_thread"),
                         (sys.modules.get("threading"), "_start_joinable_thread"),
                         (sys.modules.get("threading"), "_start_new_thread")):
        original = getattr(module, name, None) if module is not None else None
        if original is not None and not getattr(original, "_angelo_confined", False):
            wrapper = start_wrapper(original)
            wrapper._angelo_confined = True
            setattr(module, name, wrapper)

    # 3.13 does not audit ``_posixsubprocess.fork_exec``: refuse direct calls while confined.
    try:
        import _posixsubprocess
    except ImportError:
        _posixsubprocess = None
    if _posixsubprocess is not None and not getattr(_posixsubprocess.fork_exec, "_angelo_confined", False):
        fork_exec = _posixsubprocess.fork_exec

        def guarded_fork_exec(*args, **kwargs):
            if is_confined():
                refuse(programs, "fork_exec")
            return fork_exec(*args, **kwargs)
        guarded_fork_exec._angelo_confined = True
        _posixsubprocess.fork_exec = guarded_fork_exec

    # ``os.open`` audits its path but not ``dir_fd``: resolve ``dir_fd`` and apply write-root checks.
    raw_open = os.open
    if not getattr(raw_open, "_angelo_confined", False):
        def guarded_open(path, flags, mode=0o777, *, dir_fd=None):
            writing = flags_write(flags)
            if is_confined() and (dir_fd is not None or (write_policy.active and writing)):
                local.busy = True
                try:
                    creating = flags_create(flags)
                    judge_path(path, "w" if writing else "r", dir_fd, "os.open", mode if creating else None, creating)
                finally:
                    local.busy = False
            return raw_open(path, flags, mode, dir_fd=dir_fd)
        guarded_open._angelo_confined = True
        for capability in (os.supports_dir_fd, os.supports_fd, os.supports_follow_symlinks):
            if raw_open in capability:   # Callers test capability membership by identity.
                capability.add(guarded_open)
        os.open = guarded_open
        system = sys.modules.get("nt" if os.name == "nt" else "posix")
        if system is not None and getattr(system, "open", None) is raw_open:
            system.open = guarded_open

    # ``shutil.move`` converts PathLike arguments via ``os.fspath`` first so the audit check sees text (C: wrap_move.cc).
    import shutil
    raw_move = shutil.move
    if not getattr(raw_move, "_angelo_confined", False):
        _fspath = os.fspath

        def guarded_move(src, dst, *args, **kwargs):
            if is_confined():
                src = src if _isinstance(src, (_str, _bytes)) else _fspath(src)
                dst = dst if _isinstance(dst, (_str, _bytes)) else _fspath(dst)
            return raw_move(src, dst, *args, **kwargs)
        guarded_move._angelo_confined = True
        shutil.move = guarded_move

    parts.update(confined=is_confined, defer=defer_function, add_roots=add_roots_guarded, add_policy=add_policy_guarded,
                 confined_call=confined_call, add_chat_workspaces=add_chat_workspaces_guarded, run_chat=run_chat,
                 agent_code=agent_code, armed=lambda: armed[0], set_sweep=set_sweep,
                 check_path=check_path, installed_file=installed_file,
                 set_write_roots=write_policy.set_write_roots, clear_write_roots=write_policy.clear_write_roots,
                 set_live_verifier=write_policy.set_live_verifier, freeze_job_pin=write_policy.freeze_job_pin,
                 writes_refused=write_policy.writes_refused, judge_path=write_policy.judge_path)
    sys.addaudithook(hook)
