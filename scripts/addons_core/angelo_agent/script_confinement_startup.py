# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the operating system, a shell or a desktop session runs later on its own (script_confinement_blender's
never-write list): a script that writes there starts a program outside its confinement, so these places are read,
never changed (doc/angelo/script_confinement.rst).

Since 2.3.0 a confined script writes only inside its chat's work folders (S1: ``write_roots`` publishes them, the C
confinement's ``write_allowed`` judges each write), so these fixed places are a backstop inside a work folder, never
the protection itself. The places are not discovered per system: what runs on its own outside the work folders is
outside them, and inside them the inner rules (hidden entries, code and loader suffixes, Git's names) hold."""

import os
import sys


def os_startup(environ=None, platform=None, home=None):
    """What the operating system or a shell runs later on its own, so a script that writes there starts a program
    outside its confinement: login items, autostart entries, shell startup files and the user's Python
    site-packages (``usercustomize`` and ``.pth`` files run in every Python). Also the audio stack's per-user
    configuration, read when Angelo opens a sound device: an ALSA ``~/.asoundrc`` can load a library or pipe to a
    command, OpenAL Soft's can redirect the stream to any file, PulseAudio's and PipeWire's can connect out or load
    modules, JACK's ``~/.jackdrc`` names a server to start (BREAKIT break-it-confine-fixes-b31e34840ca MUST-3), with
    the other places the same libraries read (alsa-lib's ``$XDG_CONFIG_HOME/alsa/asoundrc``, libpulse's legacy
    ``~/.pulse``; review-confine-fixes-3cb71ae002d S-4). Read, never changed. The list names the places these
    libraries read today; an environment variable pointing one elsewhere is set before Angelo starts, by the person.
    A library's places are the same on every platform outside Windows, resolved the same way (``$XDG_CONFIG_HOME``,
    else ``~/.config``): OpenAL Soft reads ``$XDG_CONFIG_HOME/alsoft.conf`` on macOS as on Linux (its
    ``alconfig.cpp``), and macOS once listed only the libraries' home-folder files (iso-mac's macOS run of
    7181095e954's suite: a write to ``$XDG_CONFIG_HOME/alsoft.conf`` went through)."""
    environ = os.environ if environ is None else environ
    platform = platform or sys.platform
    home = home or os.path.expanduser("~")
    found = [os.path.join(home, name) for name in (".bashrc", ".bash_profile", ".bash_login", ".profile", ".zshrc",
                                                    ".zprofile", ".zshenv", ".zlogin", ".config/fish")]
    if platform != "win32":
        config = environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
        found.extend(os.path.join(home, name) for name in (".asoundrc", ".asoundrc.asoundconf", ".alsoftrc",
                                                           ".jackdrc", ".pulse"))
        # Each name written out: the grant inventory classifies the names path arguments spell (alsa, pulse, ...).
        found.extend([os.path.join(config, "alsoft.conf"), os.path.join(config, "pulse"),
                      os.path.join(config, "pipewire"), os.path.join(config, "alsa")])
    if platform == "darwin":
        found.append(os.path.join(home, "Library", "LaunchAgents"))
        found.append(os.path.join(home, "Library", "Preferences", "alsoft.conf"))
    elif platform == "win32":
        appdata = environ.get("APPDATA")
        if appdata:
            found.append(os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup"))
            found.append(os.path.join(appdata, "alsoft.ini"))
        # PowerShell runs its per-user profiles (``profile.ps1``, ``Microsoft.PowerShell_profile.ps1``) from these
        # folders in Documents on every start (Windows PowerShell 5 and PowerShell 7). Documents is the known folder,
        # followed where it is redirected (OneDrive), and its default spelling under the home folder.
        for documents in dict.fromkeys(filter(None, (_windows_documents(), os.path.join(home, "Documents")))):
            found.extend([os.path.join(documents, "PowerShell"), os.path.join(documents, "WindowsPowerShell")])
    else:
        found.extend(linux_session_startup(environ, home, config))
    try:
        import site
        found.append(site.getusersitepackages())
    except (ImportError, AttributeError):
        pass
    return found


def _windows_documents():
    """The Documents known folder (``FOLDERID_Documents``, redirection followed), or None off Windows or on failure."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        folder = uuid.UUID("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}")
        guid = (ctypes.c_byte * 16).from_buffer_copy(folder.bytes_le)
        path = ctypes.c_wchar_p()
        shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p))
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path)) != 0:
            return None
        try:
            return path.value
        finally:
            ole32.CoTaskMemFree(path)
    except (OSError, AttributeError, ValueError):
        return None


def linux_session_startup(environ, home, config):
    """What a Linux desktop session reads and runs on its own, from the specifications that define each place
    (break-it-linux-launch-path SHOULD-2), each per user (the system's are root's):

    - XDG Autostart: ``$XDG_CONFIG_HOME/autostart`` (programs a session starts at login).
    - systemd user units, ``$XDG_CONFIG_HOME/systemd/user``, and ``environment.d``: ``$XDG_CONFIG_HOME/environment.d``
      sets the whole next session's environment (an ``LD_PRELOAD=`` reaches every program).
    - D-Bus session service activation: ``$XDG_DATA_HOME/dbus-1/services`` (a call to an unowned name starts the
      program a file there names).
    - Desktop entries and default applications: ``$XDG_DATA_HOME/applications`` (what the apps menu and a
      double-click start, Angelo's own entry included) and ``$XDG_CONFIG_HOME/mimeapps.list`` with the
      desktop-specific ``$XDG_CONFIG_HOME/*-mimeapps.list`` (which entry opens a type).
    - X session scripts the display managers source: ``~/.xprofile``, ``~/.xsessionrc``, ``~/.xinitrc``,
      ``~/.xsession``; PAM's ``~/.pam_environment``.
    - KDE Plasma's session scripts: ``$XDG_CONFIG_HOME/plasma-workspace/env`` and ``.../shutdown``.
    """
    data = environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    found = [os.path.join(config, "autostart"), os.path.join(config, "systemd", "user"),
             os.path.join(config, "environment.d"), os.path.join(data, "dbus-1", "services"),
             os.path.join(data, "applications"), os.path.join(config, "mimeapps.list"),
             os.path.join(config, "plasma-workspace", "env"), os.path.join(config, "plasma-workspace", "shutdown")]
    found.extend(os.path.join(home, name) for name in (".xprofile", ".xsessionrc", ".xinitrc", ".xsession",
                                                       ".pam_environment"))
    desktops = [name.strip().lower() for name in environ.get("XDG_CURRENT_DESKTOP", "").split(":") if name.strip()]
    found.extend(os.path.join(config, "%s-mimeapps.list" % name) for name in desktops)
    return found


def register_app_folders(bpy, private, write_only, families, trusted, output):
    """Install the confinement's folders with these fixed places held, and republish the write roots after the
    person opens or saves a document. Returns (first install, trusted)."""
    from . import script_confinement

    first = script_confinement.install(private=private, write_only=write_only, families=families, trusted=trusted,
                                       tool_output=output, os_startup=os_startup())
    handlers = getattr(bpy.app, "handlers", None)
    if handlers is not None and hasattr(handlers, "persistent"):
        callback = handlers.persistent(refresh_active_roots)
        for events in (handlers.load_post, handlers.save_post):
            if callback not in events:
                events.append(callback)
    return first, trusted


def _refresh_write_roots(bpy, *, allow_fast_path=False):
    """Publish each chat's write roots through the collector (``write_roots``), when the C confinement takes them.
    A build without the collector module publishes none: every chat then has the shared roots only (fail closed)."""
    from . import script_confinement

    if not hasattr(script_confinement._guard, "set_write_roots"):
        return
    try:
        from . import write_roots
    except ImportError:
        from importlib.util import find_spec

        if find_spec(f"{__package__}.write_roots") is not None:
            raise   # The collector exists but fails to import: never hide that.
        return
    if allow_fast_path:
        write_roots.refresh(bpy, allow_fast_path=True)
    else:
        write_roots.refresh(bpy)


def refresh_active_roots(*_event):
    """After load or save, or a change to a chat's folders: republish the write roots, once no script runs."""
    if (bpy := sys.modules.get("bpy")) is None:
        return
    from . import script_confinement

    if script_confinement.confined():
        return
    if script_confinement.agent_modal():
        timers = bpy.app.timers
        if not timers.is_registered(_settle_active_roots):
            timers.register(_settle_active_roots, first_interval=0.0, persistent=True)
        return
    if _event:
        # When write_roots_hooks owns live load_post/save_post handlers on this bpy, avoid duplicate work.
        if (hooks := sys.modules.get(f"{__package__}.write_roots_hooks")) is not None and hooks.document_handlers_active(bpy):
            return
    _refresh_write_roots(bpy, allow_fast_path=bool(_event))


def refresh_before_script(bpy):
    """Before a script runs: the write roots it is pinned to are current."""
    from . import script_confinement

    if script_confinement.confined() or script_confinement.agent_modal():
        return
    _refresh_write_roots(bpy, allow_fast_path=False)


def _settle_active_roots():
    from . import script_confinement

    if script_confinement.confined() or script_confinement.agent_modal():
        return 0.05
    refresh_active_roots()
    return None
