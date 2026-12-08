# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the operating system, a shell or a desktop session runs later on its own (script_confinement_blender's
never-write list): a script that writes there starts a program outside its confinement, so these places are read,
never changed (doc/angelo/script_confinement.rst)."""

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
    else:
        found.extend(linux_session_startup(environ, home, config))
    try:
        import site
        found.append(site.getusersitepackages())
    except (ImportError, AttributeError):
        pass
    return found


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
