# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``AllowAddOnServers`` false: only Angelo's own servers accept connections in Angelo (addon_servers;
doc/angelo/enterprise_policy.rst, "Add-ons that accept connections").

The guard is judged against the general class the break-it review of 1ba66edb0e0 found the frame rule missed (M1,
S2, N1, N2): servers started on another thread or an event loop, by a library, from any installed folder, before
the add-ons load, and the one-line ways to lift module state. The armed guard is exercised in fresh interpreters
(``addon_server_probe.py``): an audit hook can never be removed, and ``socket.socket.listen`` is replaced.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import addon_servers, managed_policy, team_org_policy  # noqa: E402
from angelo_agent.team_endpoints import DEFAULT_CONSOLE  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
from host_waits import CAP_S  # noqa: E402
from angelo_agent.managed_policy import Policy  # noqa: E402
from angelo_agent.team_view import org_policy  # noqa: E402

PROBE = Path(__file__).resolve().parent / "addon_server_probe.py"
REFUSED_CASES = ("server_on_main", "server_in_pool", "server_on_event_loop", "socketserver_in_thread",
                 "listen_without_bind", "raw_socket", "own_listen_class", "socketpair_of_another_file",
                 "lift_attempts", "unix_stream", "unix_seqpacket", "python_bind_native_listen",
                 "pipe_listener")
# Calls through a raw or pre-resolved ctypes function pointer: Python judges them by address only where the
# interpreter audits each call (3.14 on). Python 3.13, which Angelo bundles, audits none, so there the guard can't
# see them: in Angelo the native layer still refuses a listen where it interposes (test_blender_addon_server_startup),
# and Windows' pipe server through a pointer isn't judged (documented).
BY_ADDRESS_CASES = ("ctypes_listen_resolved_early", "pipe_server_through_kernelbase")
ALLOWED_CASES = ("udp_receiver", "connect_out_from_an_address", "standard_socketpair", "angelos_own_servers")
WINDOWS_ALLOWED_CASES = ("pipe_pairs", "angelos_own_pipes")   # Private pairs are no server (int29 M1); Angelo's.
WINDOWS_REFUSED_CASES = ("pipe_listener",)


def probe(policy=None, saved=None, shadow=False):
    """The probe's outcomes under a policy file ``policy`` and a saved organization policy file's text ``saved``."""
    with tempfile.TemporaryDirectory() as folder:
        environ = dict(os.environ, ANGELO_CONNECTIONS_DIR=str(Path(folder, "connections")))
        environ.pop("ANGELO_POLICY_FILE", None)
        environ.pop("ANGELO_CONSOLE_URL", None)   # The console the kept copy must be from: the policy's, or Angelo's.
        Path(folder, "connections").mkdir()
        if policy is not None:
            Path(folder, "policy.json").write_text(json.dumps(policy))
            environ["ANGELO_POLICY_FILE"] = str(Path(folder, "policy.json"))
        if saved is not None:
            Path(folder, "connections", team_org_policy.FILE).write_text(saved)
        command = [sys.executable, str(PROBE), str(ROOT / "scripts")] + (["--shadow"] if shadow else [])
        done = subprocess.run(command, capture_output=True, text=True, env=environ, timeout=120)
    if done.returncode != 0:
        raise AssertionError("the probe failed:\n" + done.stdout + done.stderr)
    return json.loads(done.stdout.strip().splitlines()[-1])


class ArmedTests(unittest.TestCase):
    """Fresh interpreters, armed by the system startup module as Angelo arms them."""

    def test_while_refused_nothing_but_angelo_accepts_connections_however_it_is_opened(self):
        result = probe({"AllowAddOnServers": False})
        self.assertTrue(result["armed"])
        for case in REFUSED_CASES:
            if case in result:
                self.assertEqual(result[case], "refused", case)
        for case in ALLOWED_CASES:
            self.assertEqual(result[case], "allowed", case)
        for case in WINDOWS_ALLOWED_CASES:
            self.assertEqual(result.get(case, "allowed" if sys.platform != "win32" else "missing"), "allowed", case)
        if sys.platform == "win32":   # Delta review of int31: each Windows case ran, with its outcome.
            for case in WINDOWS_REFUSED_CASES:
                self.assertEqual(result.get(case, "missing"), "refused", case)
        by_address = "refused" if result["calls_audited"] else "allowed"   # What this interpreter can see.
        for case in BY_ADDRESS_CASES:
            if case in result or case == "ctypes_listen_resolved_early" or sys.platform == "win32":
                self.assertEqual(result.get(case, "missing"), by_address, case)

    def test_unmanaged_nothing_is_refused(self):
        result = probe()
        self.assertFalse(result["armed"])
        for case in ("server_on_main", "server_on_event_loop", "listen_without_bind", "raw_socket",
                     "python_bind_native_listen", "ctypes_listen_resolved_early", "pipe_listener",
                     "pipe_server_through_kernelbase") + ALLOWED_CASES + \
                WINDOWS_ALLOWED_CASES:
            if case in result:   # listen_without_bind is POSIX's, the pipes Windows' (the probe leaves them out).
                self.assertEqual(result[case], "allowed", case)

    def test_a_module_of_angelos_name_elsewhere_never_arms_in_its_place(self):
        result = probe({"AllowAddOnServers": False}, shadow=True)
        self.assertTrue(result["armed"])
        self.assertEqual(os.path.realpath(result["package"]),
                         os.path.realpath(ROOT / "scripts/addons_core/angelo_agent/__init__.py"))
        self.assertEqual(result["server_in_pool"], "refused")

    def test_the_saved_organization_policy_arms_and_an_unreadable_one_counts_as_strictest(self):
        # The copy is this console's (Angelo's own, the policy file can't name another: delta review S2's reader).
        refusing = json.dumps({"console": DEFAULT_CONSOLE, "policy": {"allowAddOnServers": False}})
        self.assertTrue(probe(saved=refusing)["armed"])
        allowing = json.dumps({"console": DEFAULT_CONSOLE, "policy": {"allowAddOnServers": True}})
        self.assertFalse(probe(saved=allowing)["armed"])
        self.assertTrue(probe(saved="{not json")["armed"], "unreadable: the strictest policy")

    def test_a_required_team_sign_in_without_a_known_organization_policy_starts_armed(self):
        self.assertTrue(probe({"RequireTeamSignIn": True})["armed"], "no saved organization policy: refused")
        team = {"RequireTeamSignIn": True}
        allowing = json.dumps({"console": DEFAULT_CONSOLE, "policy": {"allowAddOnServers": True}})
        self.assertFalse(probe(team, saved=allowing)["armed"], "this console's kept policy allows them")
        elsewhere = json.dumps({"console": "https://other.example", "policy": {"allowAddOnServers": True}})
        self.assertTrue(probe(team, saved=elsewhere)["armed"],
                        "another console's copy is no policy of this one (delta review S2): the strictest")
        machine = Policy(require_team_sign_in=True)
        guard = addon_servers.build(install=lambda hook: None, socket_class=type("S", (socket.socket,), {}),
                                    genuine=lambda frame: True)
        with tempfile.TemporaryDirectory() as directory:   # No saved copy: the strictest (managed_policy, M2).
            guard.arm(machine, managed_policy.with_kept_organization(machine, directory))
        self.assertTrue(guard.refused(), "no saved copy: refused until the organization's policy is known")
        managed_policy.reset(machine)
        self.addCleanup(managed_policy.reset)
        managed_policy.set_organization_source(lambda: None)
        guard.follow(managed_policy.current())
        self.assertTrue(guard.refused(), "still unknown (restoring, offline without a copy, signed out)")
        managed_policy.set_organization_source(lambda: {"allowAddOnServers": True})
        guard.follow(managed_policy.current())
        self.assertFalse(guard.refused(), "the signed-in organization's policy allows them")
        guard.follow(Policy(require_team_sign_in=True, allow_add_on_servers=False))
        self.assertTrue(guard.refused())

    def test_a_startup_that_cant_read_the_policy_refuses_until_the_first_tick(self):
        # Break-it delta review N3: fail closed, but not as the machine's refusal for the process.
        guard = addon_servers.build(install=lambda hook: None, socket_class=type("S", (socket.socket,), {}),
                                    genuine=lambda frame: True)
        guard.arm(None, None)
        self.assertTrue(guard.refused())
        guard.follow(Policy())
        self.assertFalse(guard.refused(), "the first tick decides")


class GuardTests(unittest.TestCase):
    """The guard's rules on a ``socket.socket`` subclass and a hook the test calls itself."""

    def setUp(self):
        self.Socket = type("Socket", (socket.socket,), {})
        self.hooks = []
        # Angelo's own code here is this test module; an add-on's is code run in a namespace of its own (``addon``).
        self.guard = addon_servers.build(install=self.hooks.append, socket_class=self.Socket,
                                         genuine=lambda frame: frame.f_globals.get("__name__") == __name__)
        self.sockets = []
        self.addCleanup(lambda: [sock.close() for sock in self.sockets])

    def socket(self, kind=socket.SOCK_STREAM, cls=None):
        sock = (cls or self.Socket)(socket.AF_INET, kind)
        self.sockets.append(sock)
        return sock

    def test_nothing_is_installed_until_the_policy_first_refuses(self):
        self.guard.arm(Policy(), None)
        self.assertEqual((self.hooks, self.guard.installed()), ([], False))
        self.assertNotIn("listen", vars(self.Socket))
        self.guard.follow(Policy(allow_add_on_servers=False))
        self.assertEqual(len(self.hooks), 1)
        self.assertIs(vars(self.Socket)["listen"], self.guard.listen)

    def test_a_listen_is_refused_with_eacces_and_an_outgoing_bind_is_not(self):
        self.guard.arm(Policy(allow_add_on_servers=False), None)
        sock = self.socket()
        self.hooks[0]("socket.bind", (sock, ("127.0.0.1", 0)))   # N1: a bound outgoing socket is not refused.
        sock.bind(("127.0.0.1", 0))
        with self.assertRaises(PermissionError) as refused:
            sock.listen()
        self.assertEqual(refused.exception.errno, __import__("errno").EACCES, "N2: add-ons catching EACCES see it")
        self.assertIn("accept connections", str(refused.exception))

    def test_a_socket_whose_listen_the_guard_never_sees_is_judged_at_its_bind(self):
        import _socket
        self.guard.arm(Policy(allow_add_on_servers=False), None)
        for sock in (_socket.socket(socket.AF_INET, socket.SOCK_STREAM),
                     self.socket(cls=type("Own", (self.Socket,), {"listen": _socket.socket.listen}))):
            self.sockets.append(sock)
            with self.assertRaises(PermissionError):
                self.hooks[0]("socket.bind", (sock, ("127.0.0.1", 0)))
        self.hooks[0]("socket.bind", (self.socket(socket.SOCK_DGRAM), ("127.0.0.1", 0)))   # UDP: never.

    def addon(self, source, **names):
        """Run ``source`` as an add-on's code: a module namespace of its own, never Angelo's."""
        scope = dict(names, __name__="bridge")
        exec(compile(source, "/tmp/addons/bridge/__init__.py", "exec"), scope)
        return scope

    def test_only_angelos_own_code_authorizes_a_socket_or_lifts_the_refusal(self):
        self.guard.arm(Policy(allow_add_on_servers=False), None)
        scope = self.addon("sock = guard.permit(make())\nguard.follow(Policy())\n",
                           guard=self.guard, make=self.socket, Policy=Policy)
        self.assertTrue(self.guard.refused(), "an add-on can't lift it")
        with self.assertRaises(PermissionError):
            scope["sock"].listen()
        own = self.guard.permit(self.socket())
        own.bind(("127.0.0.1", 0))
        own.listen()   # Angelo's own server.

    def test_a_named_pipe_server_is_angelos_own_only_and_a_private_pipe_pair_is_none(self):
        # Delta review of 1cf0673c950: S2 (Windows' named-pipe servers accept with no listen()) and N3 (ws2_32[13]);
        # delta review of int29: M1 (private pipe pairs) and N2 (a foreign call judged by its address).
        import os
        library = os.path.normcase(os.path.join(os.path.sep, "fake-python", "lib", ""))
        winapi = types.SimpleNamespace(CreateNamedPipe=len, CreateFile=abs, ConnectNamedPipe=min)   # _winapi.
        stdlib = {"__name__": "multiprocessing.connection", "_winapi": winapi}   # A library frame: never the caller.
        exec(compile("def serve(hook):\n    hook('_winapi.CreateNamedPipe', ('p', 3, 0))\n"
                     "def Pipe(hook, mode=0x80003):\n    hook('_winapi.CreateNamedPipe', ('p', mode, 0))\n",
                     os.path.join(library, "multiprocessing", "connection.py"), "exec"), stdlib)
        guard = addon_servers.build(install=self.hooks.append, socket_class=self.Socket, libraries=(library,),
                                    genuine=lambda frame: frame.f_globals.get("__name__") == __name__,
                                    pipe_pairs=lambda: {stdlib["Pipe"].__code__: stdlib},
                                    winapi=lambda: (winapi, tuple((name, getattr(winapi, name))
                                                                  for name in addon_servers.WINAPI_NAMES)),
                                    addresses=lambda: (frozenset({0x1000}), frozenset({0x2000})))
        hook = lambda: self.hooks[-1]   # noqa: E731 - the guard's hook once installed.
        guard.arm(Policy(), None)
        self.assertEqual(self.hooks, [], "unmanaged: nothing installed")
        guard.follow(Policy(allow_add_on_servers=False))
        # The ``ctypes.call_function`` cases: the hook's rule where an interpreter audits each call (3.14 on);
        # Python 3.13 raises the event only from ``_ctypes.call_function`` (the probe's ``calls_audited``).
        cases = {"pipe": "hook('_winapi.CreateNamedPipe', ('p', 3, 0))\n",
                 "pipe through the standard library": "serve(hook)\n",
                 "kernel32's pipe by name": "hook('ctypes.dlsym', (None, 'CreateNamedPipeW'))\n",
                 "listen called through ctypes": "hook('ctypes.call_function', (0x1000, ()))\n",
                 "the pipe server called through ctypes": "hook('ctypes.call_function', (0x2000, ()))\n"}
        for case, source in cases.items():
            with self.subTest(case), self.assertRaises(PermissionError):
                self.addon(source, hook=hook(), serve=stdlib["serve"])
        # Delta review of int29, M1: a private pipe pair is no server, from whatever caller (Queue, a process pool,
        # asyncio's subprocess pipes and Blender's downloader all reach it through this function).
        self.addon("Pipe(hook)\n", hook=hook(), Pipe=stdlib["Pipe"])
        # Delta review of int30, N1: the pair's code with other globals, or without FIRST_PIPE_INSTANCE, is a server.
        import types as _types
        shim = _types.FunctionType(stdlib["Pipe"].__code__, {"__name__": "bridge"}, "Pipe",
                                   stdlib["Pipe"].__defaults__)   # Called as the pair is, so only its globals differ.
        for case, source in (("the pair's code with an add-on's globals", "shim(hook)\n"),
                             ("the pair without FIRST_PIPE_INSTANCE", "Pipe(hook, 3)\n")):
            with self.subTest(case), self.assertRaises(PermissionError):
                self.addon(source, hook=hook(), shim=shim, Pipe=stdlib["Pipe"])
        # Delta review of int31, N1: the standard library monkeypatched (its _winapi, or one of _winapi's functions).
        for case, patch in (("the module's _winapi replaced", mock.patch.dict(stdlib, _winapi=types.SimpleNamespace(
                                **vars(winapi)))),
                            ("_winapi.CreateFile replaced", mock.patch.object(winapi, "CreateFile", round))):
            with self.subTest(case), patch, self.assertRaises(PermissionError):
                self.addon("Pipe(hook)\n", hook=hook(), Pipe=stdlib["Pipe"])
        self.addon("Pipe(hook)\n", hook=hook(), Pipe=stdlib["Pipe"])   # Restored: a pair again.
        self.addon("hook('ctypes.dlsym', (None, 13))\n", hook=hook())   # By ordinal: at its call, where audited.
        self.addon("hook('ctypes.call_function', (0x3000, ()))\n", hook=hook())   # Any other foreign call.
        hook()("_winapi.CreateNamedPipe", ("angelo", 3, 0))   # Angelo's own: its CLI and workers' pipes.
        stdlib["serve"](hook())                                 # Angelo calling the library.
        hook()("ctypes.dlsym", (None, "CreateNamedPipeW"))
        hook()("ctypes.call_function", (0x2000, ()))          # Angelo's own pipe server through ctypes.
        with self.assertRaises(PermissionError):
            hook()("ctypes.call_function", (0x1000, ()))      # listen through ctypes: nobody's, as its lookup.
        self.addon("hook('ctypes.dlsym', (None, 'CreateFileW'))\n", hook=hook())   # Any other lookup by name.
        guard.follow(Policy())
        self.addon(cases["pipe"], hook=hook())   # Lifted: nothing refused.

    def test_this_pythons_listen_and_pipe_server_resolve(self):
        # Delta review of int31: an error resolving them must fail here, never leave only the name checks.
        listens, pipes = addon_servers.native_addresses(strict=True)
        self.assertTrue(listens, "listen resolved")
        if sys.platform == "win32":
            self.assertTrue(pipes, "the pipe server resolved from every library that implements it")

    @unittest.skipUnless(sys.platform == "win32", environment_skip("the standard library's pipe pairs exist on Windows only"))
    def test_on_windows_this_pythons_pipe_pairs_are_found(self):
        # Delta review of int31: empty would refuse every multiprocessing queue and pool again: a hard failure.
        import asyncio.windows_utils
        import multiprocessing.connection
        codes = addon_servers.pipe_pair_codes()
        self.assertIs(codes.get(multiprocessing.connection.Pipe.__code__), vars(multiprocessing.connection))
        self.assertIs(codes.get(asyncio.windows_utils.pipe.__code__), vars(asyncio.windows_utils))
        captured = addon_servers.winapi_capture()
        self.assertIsNotNone(captured)
        self.assertTrue(all(function is not None for _name, function in captured[1]), captured)

    def test_the_pipe_pairs_are_the_standard_librarys_own_functions(self):
        # Delta review of int29, M1: by code object from the standard library's file; nothing imported off Windows.
        import multiprocessing.connection
        self.assertEqual(addon_servers.pipe_pair_codes(platform="linux"), {})
        codes = addon_servers.pipe_pair_codes(platform="win32")
        self.assertIs(codes[multiprocessing.connection.Pipe.__code__], vars(multiprocessing.connection))
        self.assertNotIn(multiprocessing.connection.Listener.__init__.__code__, codes)
        fake = types.ModuleType("fake_pairs")
        fake.__file__ = multiprocessing.connection.__file__   # A module claiming the file, whose function isn't.
        exec(compile("def Pipe():\n    pass\n", "/tmp/addons/bridge/pairs.py", "exec"), fake.__dict__)
        with mock.patch.dict(sys.modules, {"fake_pairs": fake}):
            self.assertEqual(addon_servers.pipe_pair_codes((("fake_pairs", "Pipe"),), platform="win32"), {})

    def test_only_angelos_exact_servers_are_permitted(self):
        # Delta review of 1cf0673c950, N1: a subclass (or another handler) inherits server_bind, never the permit.
        from angelo_agent import team_signin, web_preview_server
        for module, make in ((web_preview_server, lambda cls: cls()),
                             (team_signin, lambda cls: cls(None))):
            with self.subTest(module.__name__), mock.patch.object(addon_servers, "permit") as permit:
                make(module._Server).server_close()
                self.assertEqual(permit.call_count, 1, "Angelo's own")
                make(type("AddOnServer", (module._Server,), {})).server_close()
                self.assertEqual(permit.call_count, 1, "a subclass is an add-on's server")

    def test_a_listen_put_back_holds_until_the_next_tick_at_most(self):
        import _socket
        self.guard.arm(Policy(allow_add_on_servers=False), None)
        self.Socket.listen = _socket.socket.listen   # Python audits no class attribute write.
        self.guard.follow(Policy(allow_add_on_servers=False))
        self.assertIs(vars(self.Socket)["listen"], self.guard.listen)

    def test_this_computers_refusal_holds_for_the_process(self):
        self.guard.arm(Policy(allow_add_on_servers=False), None)
        self.guard.follow(Policy())
        self.assertTrue(self.guard.refused(), "a machine policy change applies at the next launch")
        self.guard.arm(Policy(), None)
        self.assertTrue(self.guard.refused(), "armed once per process")

    def test_the_organizations_refusal_follows_it(self):
        self.guard.arm(Policy(), managed_policy.with_organization(Policy(), org_policy({"allowAddOnServers": False})))
        self.assertTrue(self.guard.refused())
        self.guard.follow(Policy())
        self.assertFalse(self.guard.refused(), "the organization allows them again")

    def test_genuine_means_a_module_of_angelos_own_folder(self):
        from angelo_agent import external_host
        frame = type("Frame", (), {})()
        frame.f_globals = vars(external_host)
        self.assertTrue(addon_servers.genuine_module(frame))
        frame.f_globals = {"__name__": "angelo_agent.fake"}
        self.assertFalse(addon_servers.genuine_module(frame), "a name alone is not Angelo's module")
        frame.f_globals = {"__name__": "bridge"}
        self.assertFalse(addon_servers.genuine_module(frame))

    def test_arm_at_start_reads_the_machine_and_the_saved_policy(self):
        built = []

        def arm(machine, policy):
            built.append((machine.allow_add_on_servers, policy.allow_add_on_servers))
        managed_policy.reset(Policy())
        self.addCleanup(managed_policy.reset)
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(addon_servers, "_guard", mock.Mock(arm=arm)):
            addon_servers.arm_at_start(folder)
            Path(folder, team_org_policy.FILE).write_text("[")
            addon_servers.arm_at_start(folder)
        self.assertEqual(built, [(True, True), (True, False)], "missing: the machine's; unreadable: the strictest")


class RefusalTextTests(unittest.TestCase):
    """The refusal reads in the person's language on every thread (UI/UX audit 2.2.0: a server started from a thread
    was refused in English in German and Arabic). Blender translates on the main thread only
    (blt_translation.cc, ``BLI_thread_is_main``), so another thread gets the main thread's last translation."""

    def setUp(self):
        saved = dict(addon_servers._shown)
        self.addCleanup(lambda: (addon_servers._shown.clear(), addon_servers._shown.update(saved)))

    def on_a_thread(self):
        import threading
        out = []
        worker = threading.Thread(target=lambda: out.append(addon_servers.message()))
        worker.start()
        worker.join(CAP_S)   # A completion's cap (host_waits): only a hang reaches it.
        return out[0]

    def test_another_thread_gets_the_main_threads_translation(self):
        with mock.patch("angelo_agent.ui_text.rpt_", lambda text: "übersetzt"):
            self.assertEqual(addon_servers.message(), "übersetzt")   # The main thread translates and remembers.
        with mock.patch("angelo_agent.ui_text.rpt_", side_effect=AssertionError("translated off the main thread")):
            self.assertEqual(self.on_a_thread(), "übersetzt")

    def test_before_any_translation_another_thread_reads_english(self):
        addon_servers._shown.clear()
        with mock.patch("angelo_agent.ui_text.rpt_", side_effect=AssertionError("translated off the main thread")):
            self.assertEqual(self.on_a_thread(), addon_servers.REFUSED)

    def test_each_tick_keeps_the_translation_current_while_refused(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/external_host.py").read_text(encoding="utf-8")
        self.assertIn("addon_servers.remember_message()", source, "a language change reaches threads by the tick")


class ListenerTests(unittest.TestCase):
    """Every listening socket Angelo opens is authorized where it is made, so a new one can't be forgotten."""

    PATTERN = re.compile(r"socketserver\.|HTTPServer|\.listen\(\s*[\w.]*\s*\)|create_server\(|start_(unix_)?server\(")
    NOT_SOCKETS = {   # Matches that open no listening socket, with the reason.
        "engine_link.py": "follow.listen() subscribes scene handlers",
        "worker_channel.py": "Windows named pipes (worker_pipes_windows.create_server); sockets come from socketpair",
        "worker_pipes_windows.py": "Windows named pipes",
    }

    def test_each_angelo_listener_authorizes_its_socket(self):
        folder = ROOT / "scripts/addons_core/angelo_agent"
        found = {}
        for path in sorted(folder.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if self.PATTERN.search(text) and path.name not in self.NOT_SOCKETS:
                found[path.name] = "addon_servers.permit(" in text
        self.assertEqual(found, {name: True for name in found}, "a listener without addon_servers.permit")
        self.assertGreaterEqual(set(found), {"external_cli.py", "team_signin.py", "web_preview_server.py",
                                             "engine_link_server.py"})


class StartupTests(unittest.TestCase):
    def test_arming_is_a_system_startup_module_that_needs_no_add_on_to_load(self):
        source = (ROOT / "scripts/startup/angelo_addon_servers.py").read_text(encoding="utf-8")
        self.assertNotIn("addon_utils", source, "armed in register(), before the person's startup scripts")
        self.assertIn("arm_at_start()", source)

    def startup_module(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("angelo_addon_servers_under_test",
                                                      ROOT / "scripts/startup/angelo_addon_servers.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def hooked(self, hook):
        """``hook`` first on ``sys.path_hooks`` for the test's folders only, as sitecustomize's is for the app's."""
        import tempfile
        root = Path(tempfile.mkdtemp(prefix="addon-servers-spec-")).resolve()
        folder = root / "addons_core" / "angelo_agent"
        folder.mkdir(parents=True)
        (folder / "__init__.py").write_text("VALUE = 1\n")

        def scoped(path):
            if not str(Path(path).resolve()).startswith(str(root)):
                raise ImportError
            return hook(path)
        sys.path_hooks.insert(0, scoped)

        def restore():
            sys.path_hooks.remove(scoped)
            for key in [key for key in sys.path_importer_cache if str(key).startswith(str(root))]:
                del sys.path_importer_cache[key]
        self.addCleanup(restore)
        return folder, folder / "__init__.py"

    def test_the_package_is_found_through_the_path_hooks_so_the_shipped_loader_reads_it(self):
        # first_launch_frames' cold check (b6edc4dae33 Mac 1 run): a file-location spec is a plain SourceFileLoader
        # that never asks sitecustomize's hook, so every cold start compiled the package's __init__.
        from importlib import machinery

        class Shipped(machinery.SourceFileLoader):
            pass
        folder, init = self.hooked(machinery.FileFinder.path_hook((Shipped, machinery.SOURCE_SUFFIXES)))
        spec = self.startup_module().package_spec(str(folder), str(init))
        self.assertIsInstance(spec.loader, Shipped)
        self.assertEqual(Path(spec.origin).resolve(), init)
        self.assertEqual([Path(p).resolve() for p in spec.submodule_search_locations], [folder])

    def test_a_spec_the_hooks_resolve_elsewhere_falls_back_to_the_exact_file(self):
        import importlib.util

        class Elsewhere:
            def __init__(self, path):
                self.path = path

            def find_spec(self, fullname, target=None):
                return importlib.util.spec_from_file_location(fullname, Path(self.path, "other.py"))
        folder, init = self.hooked(Elsewhere)
        spec = self.startup_module().package_spec(str(folder), str(init))
        self.assertEqual(Path(spec.origin).resolve(), init)
        self.assertEqual([Path(p).resolve() for p in spec.submodule_search_locations], [folder])

    def test_windows_no_policy_fast_path_is_fail_closed(self):
        import tempfile
        import types
        mod = self.startup_module()
        self.assertEqual(mod._WIN_POLICY_KEY, managed_policy.WINDOWS_KEY)
        self.assertEqual(mod._MAC_MANAGED_DIR, managed_policy.MAC_DIRECTORY)
        self.assertEqual(mod._LINUX_POLICY_FILE, managed_policy.LINUX_FILE)
        tmp = Path(tempfile.mkdtemp(prefix="win-policy-fast-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))

        def make_winreg(hklm_behavior="missing", hkcu_behavior="missing"):
            closed = []
            seen = []
            reg = types.SimpleNamespace(
                HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, KEY_READ=0x20019, KEY_WOW64_64KEY=0x0100,
                closed=closed, seen=seen,
            )

            def open_key(hive, subkey, reserved=0, access=0):
                seen.append((hive, subkey, access))
                beh = hklm_behavior if hive == 1 else hkcu_behavior
                if beh == "missing":
                    raise FileNotFoundError(subkey)
                if beh == "error":
                    raise PermissionError("access denied")
                return ("handle", hive)

            reg.OpenKey = open_key
            reg.CloseKey = lambda h: closed.append(h)
            return reg

        base_env = {"LOCALAPPDATA": str(tmp)}
        clean_reg = make_winreg()
        with mock.patch.dict(sys.modules, {"bpy": object(), "winreg": clean_reg}), \
                mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(os.environ, base_env, clear=True), \
                mock.patch.object(os.path, "expanduser", return_value=str(tmp)):
            sys.modules.pop("angelo_agent", None)
            # Clean unmanaged Windows machine -> fast path skips full arming.
            self.assertTrue(mod._has_no_policy_sources())
            self.assertEqual(
                clean_reg.seen,
                [
                    (1, managed_policy.WINDOWS_KEY, 0x20019 | 0x0100),
                    (2, managed_policy.WINDOWS_KEY, 0x20019 | 0x0100),
                ],
            )

            # Registry policy key present in HKLM or HKCU -> fail closed (False).
            for hklm, hkcu in (("present", "missing"), ("missing", "present"), ("error", "missing")):
                reg = make_winreg(hklm, hkcu)
                with mock.patch.dict(sys.modules, {"winreg": reg}):
                    self.assertFalse(mod._has_no_policy_sources(), (hklm, hkcu))
                    if "present" in (hklm, hkcu):
                        self.assertEqual(len(reg.closed), 1)

            # Saved team-org-policy.json or .pending file present -> fail closed (False).
            conn = tmp / "Angelo" / "connections"
            conn.mkdir(parents=True)
            for fname in ("team-org-policy.json", "team-org-policy.json.pending"):
                p = conn / fname
                p.write_text("{}")
                self.assertFalse(mod._has_no_policy_sources(), fname)
                p.unlink()
            self.assertTrue(mod._has_no_policy_sources())


if __name__ == "__main__":
    unittest.main()
