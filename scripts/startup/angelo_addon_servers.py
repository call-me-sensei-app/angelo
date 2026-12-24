# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The organization's ``AllowAddOnServers`` is in force before any user startup script or add-on runs
(``angelo_agent.addon_servers``).

A system startup module: Blender registers the system ``startup`` folder's modules first, before it adds the
person's script folders (``bpy.utils.load_scripts``: their startup scripts, then ``load_scripts_extensions`` enables
the add-ons), so arming here precedes every script but Angelo's own. Angelo's add-on folder is not on ``sys.path``
yet, so the package is imported from this file's own installation by path, under its own name, as the start-up
layout imports it before Blender enables it (``angelo_agent.__time__``): a module of that name the person's folders
provide is never the one that arms. An ``angelo_agent`` already imported from anywhere else is replaced.
"""

import os
import sys

PACKAGE = "angelo_agent"

# Environment variable suffixes (and legacy prefixes) that can supply a policy or connections directory.
_POLICY_ENV_VARS = (
    "ANGELO_POLICY_FILE",
    "SENSEI_POLICY_FILE",
    "TOONLAB_POLICY_FILE",
    "ANGELO_CONNECTIONS_DIR",
    "SENSEI_CONNECTIONS_DIR",
    "TOONLAB_CONNECTIONS_DIR",
)
_MAC_DOMAIN_PLIST = "studio.hyperbond.angelo.plist"
_MAC_MANAGED_DIR = "/Library/Managed Preferences"
_WIN_POLICY_KEY = r"SOFTWARE\Policies\Hyperbond\Angelo"
_LINUX_POLICY_FILE = "/etc/angelo/policy.json"
_ORG_POLICY_FILES = ("team-org-policy.json", "team-org-policy.json.pending")


def _path_definitely_absent(path):
    """Fail-closed absence check: True only when `lstat` proves the path does not exist."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _has_no_policy_sources():
    """Fail-closed check that no machine or kept organization policy exists on this system.

    When True, `addon_servers.arm_at_start()` would arm the default unmanaged policy
    (`allow_add_on_servers=True`, no hooks installed). Any uncertainty, override env var,
    pre-imported package, unsupported platform, or non-ENOENT stat error returns False so full
    arming runs immediately.
    """
    if "bpy" not in sys.modules or PACKAGE in sys.modules:
        return False
    platform = sys.platform
    if platform != "darwin" and platform != "win32" and not platform.startswith("linux"):
        return False
    environ = os.environ
    for var in _POLICY_ENV_VARS:
        if environ.get(var):
            return False

    home = os.path.expanduser("~")
    if not home or not os.path.isabs(home):
        return False

    if platform == "darwin":
        try:
            import pwd
            user = pwd.getpwuid(os.getuid()).pw_name
        except Exception:  # noqa: BLE001 - fail-closed on any user-lookup issue.
            return False
        paths = [os.path.join(_MAC_MANAGED_DIR, _MAC_DOMAIN_PLIST)]
        if user and "/" not in user and user not in {".", ".."}:
            paths.append(os.path.join(_MAC_MANAGED_DIR, user, _MAC_DOMAIN_PLIST))
        conn_dir = os.path.join(home, "Library", "Application Support", "Angelo", "connections")
    elif platform == "win32":
        # Match policy_windows.sources() (HKLM then HKCU, 64-bit view) and storage.connection_directory().
        try:
            import winreg
        except ImportError:
            return False
        reg_flags = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                key = winreg.OpenKey(hive, _WIN_POLICY_KEY, 0, reg_flags)
            except FileNotFoundError:
                continue
            except OSError:
                return False
            winreg.CloseKey(key)
            return False
        local_app_data = environ.get("LOCALAPPDATA")
        if local_app_data:
            if not os.path.isabs(local_app_data):
                return False
            data_base = local_app_data
        else:
            data_base = os.path.join(home, "AppData", "Local")
        paths = []
        conn_dir = os.path.join(data_base, "Angelo", "connections")
    else:
        xdg_state = environ.get("XDG_STATE_HOME")
        if xdg_state:
            if not os.path.isabs(xdg_state):
                return False
            state_base = xdg_state
        else:
            state_base = os.path.join(home, ".local", "state")
        paths = [_LINUX_POLICY_FILE]
        conn_dir = os.path.join(state_base, "Angelo", "connections")

    for name in _ORG_POLICY_FILES:
        paths.append(os.path.join(conn_dir, name))

    return all(_path_definitely_absent(path) for path in paths)


def package_folder(start_file=__file__):
    """Angelo's own ``angelo_agent`` folder: ``<scripts>/addons_core/angelo_agent`` beside this ``startup`` folder."""
    scripts = os.path.dirname(os.path.dirname(os.path.realpath(start_file)))
    return os.path.join(scripts, "addons_core", PACKAGE)


def genuine_package(folder):
    """The ``angelo_agent`` package of ``folder``, imported now unless it already is (from there)."""
    import importlib.util
    init = os.path.join(folder, "__init__.py")
    module = sys.modules.get(PACKAGE)
    path = getattr(module, "__file__", None)
    if module is not None and isinstance(path, str) and os.path.realpath(path) == os.path.realpath(init):
        return module
    spec = package_spec(folder, init)
    module = importlib.util.module_from_spec(spec)
    for name in [name for name in sys.modules if name == PACKAGE or name.startswith(PACKAGE + ".")]:
        del sys.modules[name]   # Whatever another folder put under Angelo's name never arms or is armed.
    sys.modules[PACKAGE] = module
    spec.loader.exec_module(module)
    return module


def package_spec(folder, init):
    """The spec that imports ``init`` (``folder``'s ``__init__.py``) as ``angelo_agent``, found through the import
    system's path hooks, so inside the app it is the shipped-bytecode loader's (``sitecustomize``) and a cold start
    reads the shipped ``.pyc`` instead of compiling the package (first_launch_frames' cold check on b6edc4dae33: a
    file-location spec is a plain ``SourceFileLoader`` that never asks the hooks). Only that exact file: a spec the
    hooks resolve elsewhere (another file or a namespace package) falls back to importing ``init`` by its path."""
    import importlib.machinery
    import importlib.util
    spec = importlib.machinery.PathFinder.find_spec(PACKAGE, [os.path.dirname(folder)])
    if spec is not None and isinstance(spec.origin, str) and os.path.realpath(spec.origin) == os.path.realpath(init):
        return spec
    return importlib.util.spec_from_file_location(PACKAGE, init, submodule_search_locations=[folder])


def register():
    try:
        skip_policy_arm = _has_no_policy_sources()
        folder = package_folder()
        if os.path.isfile(os.path.join(folder, "__init__.py")):
            # Always bind the installation's genuine `angelo_agent` package before user script
            # directories join `sys.path`, so a same-named user module can never shadow it.
            genuine_package(folder)
            if skip_policy_arm:
                return
            from angelo_agent import addon_servers
            addon_servers.arm_at_start()
    except Exception as error:  # noqa: BLE001 - startup never fails here; the first tick still decides.
        print("Angelo: add-on server policy:", type(error).__name__, error)


def unregister():
    pass
