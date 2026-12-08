# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared fixtures of the Gemini subscription's host tests (test_native_antigravity_races, test_native_antigravity_fence):
an account store with one connection and the CLI faked (``Accounts``), the parts of a chat's runtime context the
provider reads (``Context``), and the parts of ``claude_direct.DirectRequest`` a tool call reaches (``Direct``)."""

import os
import shutil
import sys
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from fake_acp_agent import Credentials, Launcher
from angelo_agent import antigravity_cli as cli
from angelo_agent import antigravity_home as homes
from angelo_agent import antigravity_signin, managed_policy, policy_cache
from angelo_agent import gemini_subscription as gemini
from angelo_agent.team_view import AccountView


HOST_TEST_ACCOUNT = "angelo-host-test"   # The account name isolated host tests read the macOS per-user plist under.


class EmptyRegistry:
    """A ``winreg`` with nothing in it: the computer running the tests (a Windows CI VM whose registry another test
    left an Angelo policy key in, say) is never a Gemini test's policy source (VM CI c4d1d91d87c)."""
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER, KEY_READ, KEY_WOW64_64KEY = 1, 2, 1, 0
    REG_SZ, REG_EXPAND_SZ, REG_DWORD, REG_MULTI_SZ = 1, 2, 4, 7

    def OpenKey(self, *_args):   # noqa: N802 - winreg's name.
        raise FileNotFoundError(2, "no policy key in a host test")

    OpenKeyEx = OpenKey

    def CloseKey(self, _key):   # noqa: N802
        pass

    def QueryValueEx(self, *_args):   # noqa: N802
        raise FileNotFoundError(2, "no value in a host test")


def isolate_policy_sources():
    """For ``setUpModule``: this computer's own policy sources read as absent for the whole module, whatever the host
    has: the Linux and macOS machine policy files (into a temp folder), the Windows policy key (an empty registry
    wherever a policy reader would use the host's native ``winreg``, at the registry dispatch both loaders share:
    ``policy_windows.sources`` and ``gemini._registry_key_present``), the person's own ``ANGELO_POLICY_FILE`` (every
    spelling, cleared), and the macOS account lookup the per-user plist path needs (a fixed name wherever the readers
    would ask the host's own ``pwd``: a host whose directory service can't name the account would otherwise read as a
    machine policy, r28). A test about a source sets its own after this (a later patch, its own ``winreg`` or ``pwd``
    stand-in in ``sys.modules``, or the variable). The host's ``winreg`` and ``pwd`` modules themselves are never
    replaced. Returns the undo, for ``tearDownModule``."""
    import types
    from angelo_agent import policy_windows, product_env
    folder = tempfile.mkdtemp(prefix="angelo no host policy ")
    try:
        import pwd as native_pwd   # The host's own account database, as the readers would import it.
    except ImportError:
        native_pwd = EmptyRegistry   # None on this host (Windows): a sentinel no test's stand-in can be.

    def own(registry):
        """The registry a policy reader is to use: a test's own, else an empty one instead of the host's native module
        (a module object, imported before or after setup), else None to let the reader import a test's stand-in."""
        if registry is not None:
            return registry
        current = sys.modules.get("winreg", EmptyRegistry)
        if current is None:
            return None   # A test's "no winreg here": the reader's ImportError path.
        if current is EmptyRegistry or isinstance(current, types.ModuleType):
            return EmptyRegistry()   # Not imported yet, absent (not Windows), or the native module: the host's.
        return None   # A test's own stand-in: the reader imports it as usual.

    def account(real):
        """An account lookup: a fixed name where the host's own ``pwd`` would answer (not imported, or the native
        module), else the real lookup, so a test's own ``pwd`` stand-in (or None: no ``pwd``) still decides."""
        def lookup():
            current = sys.modules.get("pwd", EmptyRegistry)
            return HOST_TEST_ACCOUNT if current is EmptyRegistry or current is native_pwd else real()
        return lookup
    present, sources = gemini._registry_key_present, policy_windows.sources
    patches = [patch.object(managed_policy, "LINUX_FILE", os.path.join(folder, "policy.json")),
               patch.object(managed_policy, "MAC_DIRECTORY", os.path.join(folder, "Managed Preferences")),
               patch.object(gemini, "_registry_key_present",
                            lambda key_path, registry=None: present(key_path, own(registry))),
               patch.object(policy_windows, "sources",
                            lambda policy_key, registry=None, failed=None, opened=None:
                            sources(policy_key, own(registry), failed, opened)),
               patch.object(gemini, "_mac_user", account(gemini._mac_user)),
               patch.object(managed_policy, "_user_name", account(managed_policy._user_name))]
    for item in patches:
        item.start()
    saved = {name: os.environ.pop(name) for name in product_env.names(managed_policy.TEST_FILE_VARIABLE)
             if name in os.environ}
    policy_cache.reset()

    def undo():
        for name in product_env.names(managed_policy.TEST_FILE_VARIABLE):
            os.environ.pop(name, None)
        os.environ.update(saved)
        for item in reversed(patches):
            item.stop()
        shutil.rmtree(folder, ignore_errors=True)
        policy_cache.reset()
    return undo


class Accounts(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="angelo accounts ")
        self.addCleanup(lambda: shutil.rmtree(self.directory, ignore_errors=True))
        self.identity = str(uuid.uuid4())
        self.settings = {"connection_id": self.identity, "auth_directory": self.directory}
        self.credentials = Credentials()
        self.launcher = Launcher(self.credentials)
        for patcher in (patch.object(cli, "find", return_value="/opt/agy/agy"),
                        patch.object(cli, "version", return_value=(1, 5, 12)),
                        patch.object(managed_policy, "current", return_value=managed_policy.Policy()),
                        patch.object(managed_policy, "reload", return_value=managed_policy.Policy()),
                        patch.object(managed_policy, "load", return_value=managed_policy.Policy()),   # Fresh reads.
                        patch("angelo_agent.remote_features.enabled", return_value=True),
                        patch.object(gemini, "_live_team", return_value=AccountView()),
                        patch("angelo_agent.cli_runtime.launch", self.launcher)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(antigravity_signin._revoked.clear)
        self.addCleanup(antigravity_signin._published.clear)
        self.addCleanup(homes._refused.clear)
        self.addCleanup(policy_cache.reset)   # What reads made under the patched loader published.

    def sign_in(self):
        return antigravity_signin.sign_in(self.settings, self.directory)


class Context:
    def __init__(self, directory, identity):
        self.cancelled, self._epoch, self._persons_send = False, 1, True
        self.state = {"provider": gemini.MODE, "native_id": None, "options": {}, "messages": []}
        self.settings = {"connection_id": identity, "auth_directory": directory}
        self.store, self.turn_options, self.models = SimpleNamespace(directory=directory), None, []
        self.base_instructions, self.allowed_tools = "BASE INSTRUCTIONS", None
        self.events = []

    def emit(self, kind, data):
        self.events.append((kind, data))


class Direct:
    """The parts of ``claude_direct.DirectRequest`` a tool call reaches: one run per call id, cached answers."""

    def __init__(self, owner):
        self.owner, self.waiting, self.answers, self.runs, self.closed = owner, {}, {}, 0, None

    def admit(self, key, put):
        if key in self.answers:
            put(self.answers[key])
            return False
        self.waiting[key] = put
        return True

    def arrived(self):
        return 1

    def call(self, name, arguments, ticket):
        self.runs += 1
        return {"content": [], "isError": False}

    def left(self):
        pass

    def answered(self, key, value):
        self.answers[key] = value
        self.waiting.pop(key)(value)

    def close(self, _reason):
        pass
