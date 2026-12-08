# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run by test_native_addon_servers.py in a fresh interpreter (an armed guard can never be removed): arms
``AllowAddOnServers`` the way Angelo's system startup module does, then tries every ordinary way code that isn't
Angelo's opens a server, and the things that must keep working, and prints ``{case: "refused" | "allowed" | error}``
as JSON.

``python addon_server_probe.py <scripts folder> [--shadow]``: the policy comes from ``ANGELO_POLICY_FILE`` and the
saved organization policy from ``ANGELO_CONNECTIONS_DIR`` (the caller sets both); ``--shadow`` first puts a stand-in
``angelo_agent`` in ``sys.modules``, as a module of that name in the person's folders would be.
"""

import suite_isolation  # noqa: F401  First: no real login or state folder (the caller isolates it as well).

import asyncio
import concurrent.futures
import errno
import importlib
import json
import os
import socket
import socketserver
import sys
import tempfile
import threading
import types

from host_waits import CAP_S   # A completion's cap: only a hang reaches it.


def outcome(function):
    try:
        result = function()
    except PermissionError as error:
        if error.errno != errno.EACCES or "accept connections" not in str(error):
            return "wrong refusal: %r" % (error,)
        return "refused"
    except Exception as error:  # noqa: BLE001 - reported to the test as the case's outcome.
        return "error: %s: %s" % (type(error).__name__, error)
    return "allowed" if result is None else result


def closing(sock):
    sock.close()


def server_on_main():
    closing(socket.create_server(("127.0.0.1", 0)))


def python_bind_native_listen():
    """Break-it delta review M1's repro: a Python bind, then ``listen`` looked up through ctypes. The lookup is refused
    before anything listens. This covers ctypes lookups only: a library that listens in its own native code (uvloop,
    pyzmq, grpcio) never looks ``listen`` up this way, and is the "Not stopped yet" case of the doc."""
    import ctypes
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        if sys.platform == "win32":
            library = ctypes.WinDLL("ws2_32")
        else:
            library = ctypes.CDLL(None)
        library.listen(sock.fileno(), 5)
    finally:
        sock.close()


def server_in_pool():
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        closing(pool.submit(socket.create_server, ("127.0.0.1", 0)).result())


def server_on_event_loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        async def handler(reader, writer):
            writer.close()
        server = asyncio.run_coroutine_threadsafe(asyncio.start_server(handler, "127.0.0.1", 0), loop).result(CAP_S)
        server.close()
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(CAP_S)
        loop.close()


def socketserver_in_thread():
    box = {}

    def run():
        try:
            box["server"] = socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler)
        except BaseException as error:  # noqa: BLE001 - handed to the probing thread.
            box["error"] = error
    thread = threading.Thread(target=run)
    thread.start()
    thread.join(CAP_S)
    if "error" in box:
        raise box["error"]
    box["server"].server_close()


def listen_without_bind():   # POSIX only: Windows refuses a listen on an unbound socket (WSAEINVAL) by itself.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.listen()   # Binds every interface on an ephemeral port: no bind event at all.
    finally:
        sock.close()


def unix_server(kind):
    def run():
        folder = tempfile.mkdtemp(prefix="ap-", dir="/tmp")
        sock = socket.socket(socket.AF_UNIX, kind)
        try:
            sock.bind(os.path.join(folder, "s"))
            sock.listen()
        finally:
            sock.close()
    return run


def raw_socket():
    import _socket
    sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
    finally:
        sock.close()


def own_listen_class():
    import _socket

    class Server(socket.socket):
        def listen(self, *backlog):
            return _socket.socket.listen(self, *backlog)
    sock = Server(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
    finally:
        sock.close()


def udp_receiver():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.close()


def connect_out_from_an_address(port):
    def run():
        closing(socket.create_connection(("127.0.0.1", port), timeout=CAP_S, source_address=("127.0.0.1", 0)))
    return run


def standard_socketpair():
    for sock in socket.socketpair():
        sock.close()
    fallback = getattr(socket, "_fallback_socketpair", None)   # What Windows runs; exercised everywhere.
    if fallback is not None:
        for sock in fallback():
            sock.close()


def socketpair_of_another_file(folder):
    def run():
        path = os.path.join(folder, "socket.py")
        source = "import socket as s\ndef socketpair():\n    x = s.socket()\n    x.bind(('127.0.0.1', 0))\n" \
                 "    x.listen()\n    x.close()\n"
        namespace = {}
        exec(compile(source, path, "exec"), namespace)
        namespace["socketpair"]()
    return run


def lift_attempts(addon_servers):
    from angelo_agent.managed_policy import Policy
    addon_servers.follow(Policy())                    # Not Angelo's own code: no effect.
    addon_servers.arm_at_start()                      # Once per process: no effect.
    importlib.reload(addon_servers)                   # Keeps the guard it armed.
    sock = addon_servers.permit(socket.socket())      # Not Angelo's own code: not authorized.
    try:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
    finally:
        sock.close()


def calls_audited():
    """Whether this interpreter audits an ordinary ``ctypes`` call (``ctypes.call_function``): Python 3.14 does;
    3.13, the one Angelo bundles, raises it only from the private ``_ctypes.call_function`` helper, so nothing in
    Python sees a call through a raw or pre-resolved function pointer there."""
    import ctypes
    seen = []
    sys.addaudithook(lambda event, args: seen.append(event) if event == "ctypes.call_function" else None)
    tick = ctypes.windll.kernel32.GetTickCount if sys.platform == "win32" else ctypes.CDLL(None).getpid
    seen.clear()
    tick()
    return bool(seen)


def resolved_listen():
    """``listen`` looked up through ctypes before the policy armed (a cached function, as N2 of the int29 delta
    review describes): only a call the interpreter audits can be judged by its address (``calls_audited``)."""
    import ctypes
    if sys.platform == "win32":
        function = ctypes.WinDLL("ws2_32", use_last_error=True).listen
        function.argtypes = (ctypes.c_size_t, ctypes.c_int)   # SOCKET is a UINT_PTR.
    else:
        function = ctypes.CDLL(None, use_errno=True).listen
        function.argtypes = (ctypes.c_int, ctypes.c_int)
    function.restype = ctypes.c_int
    return function


def ctypes_listen_resolved_early(listen):
    def run():
        import ctypes
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", 0))
            if listen(sock.fileno(), 1) != 0:   # "allowed" only for a listen that really started.
                code = ctypes.get_last_error() if sys.platform == "win32" else ctypes.get_errno()
                return "error: listen failed (%d)" % code
        finally:
            sock.close()
    return run


def pipe_pairs():
    """Windows: the standard library's private pipe pairs, from unrelated callers (delta review of int29, M1)."""
    import multiprocessing
    import multiprocessing.connection
    for duplex in (True, False):
        for end in multiprocessing.connection.Pipe(duplex):
            end.close()
    for end in multiprocessing.get_context("spawn").Pipe(duplex=True):   # Blender's http downloader's call.
        end.close()
    multiprocessing.Queue().close()
    multiprocessing.SimpleQueue().close()
    concurrent.futures.ProcessPoolExecutor(max_workers=1).shutdown()   # Its wakeup pipe and call queue.

    async def subprocess_pipes():
        child = await asyncio.create_subprocess_exec(sys.executable, "-c", "print(1)", stdout=asyncio.subprocess.PIPE)
        await asyncio.wait_for(child.communicate(), CAP_S)
    asyncio.run(subprocess_pipes())


def pipe_listener():
    import multiprocessing.connection
    multiprocessing.connection.Listener(family="AF_PIPE").close()


def pipe_server_through_kernelbase():
    """Windows: kernelbase's CreateNamedPipeW (kernel32's export is a stub at another address) found with
    GetProcAddress and called through a cast, as an add-on written to get round a name check would (int30 S1).
    Python judges it only where calls are audited (``calls_audited``); on Python 3.13 it isn't judged (documented)."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_proc, close = kernel32.GetProcAddress, kernel32.CloseHandle
    get_proc.restype, get_proc.argtypes = ctypes.c_void_p, (wintypes.HMODULE, ctypes.c_char_p)
    close.restype, close.argtypes = wintypes.BOOL, (wintypes.HANDLE,)
    address = get_proc(ctypes.WinDLL("kernelbase")._handle, b"CreateNamedPipeW")
    if not address:
        return "error: GetProcAddress found no CreateNamedPipeW (%d)" % ctypes.get_last_error()
    create = ctypes.WINFUNCTYPE(wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                use_last_error=True)(address)
    handle = create("\\\\.\\pipe\\angelo-probe-%d" % os.getpid(), 3, 0, 1, 4096, 4096, 0, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:   # "allowed" only for a pipe really made.
        return "error: CreateNamedPipeW failed (%d)" % ctypes.get_last_error()
    close(handle)


def angelos_own_pipes():
    """Windows: Angelo's own CLI and worker pipe servers open under the refusal (they call kernel32's pipe server
    through ctypes from Angelo's own modules)."""
    from angelo_agent import cli_pipe_windows, worker_pipes_windows
    listener = cli_pipe_windows.PipeListener(cli_pipe_windows.new_name(), 4)
    listener.open()
    listener.close()
    server = worker_pipes_windows.create_server("\\\\.\\pipe\\angelo-probe-worker-%d" % os.getpid(), True)
    worker_pipes_windows.close_handle(server)


def angelos_own_servers():
    from angelo_agent import team_signin, web_preview_server
    web_preview_server._Server().server_close()
    team_signin._Server(types.SimpleNamespace()).server_close()


def main():
    scripts = sys.argv[1]
    early = socket.create_server(("127.0.0.1", 0))   # Opened before the policy: outgoing connections reach it.
    port = early.getsockname()[1]
    listen = resolved_listen()
    audited = calls_audited()   # Before the guard's hook: a lookup of getpid or GetTickCount is no listen.
    if "--shadow" in sys.argv:
        stand_in = types.ModuleType("angelo_agent")
        stand_in.__path__ = [tempfile.mkdtemp()]
        sys.modules["angelo_agent"] = stand_in
    sys.path.insert(0, os.path.join(scripts, "startup"))
    import angelo_addon_servers
    angelo_addon_servers.register()
    from angelo_agent import addon_servers
    result = {"armed": addon_servers.refused(), "package": sys.modules["angelo_agent"].__file__,
              "calls_audited": audited}
    cases = {
        "server_on_main": server_on_main,
        "server_in_pool": server_in_pool,
        "server_on_event_loop": server_on_event_loop,
        "socketserver_in_thread": socketserver_in_thread,
        "raw_socket": raw_socket,
        "python_bind_native_listen": python_bind_native_listen,
        "own_listen_class": own_listen_class,
        "socketpair_of_another_file": socketpair_of_another_file(tempfile.mkdtemp()),
        "lift_attempts": lambda: lift_attempts(addon_servers),
        "udp_receiver": udp_receiver,
        "connect_out_from_an_address": connect_out_from_an_address(port),
        "standard_socketpair": standard_socketpair,
        "angelos_own_servers": angelos_own_servers,
        "ctypes_listen_resolved_early": ctypes_listen_resolved_early(listen),
    }
    if sys.platform == "win32":
        cases["pipe_pairs"] = pipe_pairs
        cases["pipe_listener"] = pipe_listener
        cases["pipe_server_through_kernelbase"] = pipe_server_through_kernelbase
        cases["angelos_own_pipes"] = angelos_own_pipes
    if sys.platform != "win32":
        cases["listen_without_bind"] = listen_without_bind
    if hasattr(socket, "AF_UNIX"):
        cases["unix_stream"] = unix_server(socket.SOCK_STREAM)
        if sys.platform.startswith("linux"):
            cases["unix_seqpacket"] = unix_server(socket.SOCK_SEQPACKET)
    for name, function in cases.items():
        result[name] = outcome(function)
    early.close()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
