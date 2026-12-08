# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Why access for external apps can't listen, as Angelo's own words: translated on the card, English in logs and to
apps (MW-4); an ``os_reason`` sentence after ".". ``external_cli`` raises them, the host's status and the card's
notice show them (``external_host``, ``providers_page_external``).

Who holds access when another Angelo build has it is one of them (``held_by``). It once reached the status as English
text (``external_build.holder_note``), which the card then showed as "the details are in the system console".
"""

from .display_text import Text
from .ui_text import n_

ABSOLUTE = n_("{variable} must be an absolute path")
NO_PRIVATE_FOLDER = n_("Cannot create the private directory {path}. {reason}")
UNSAFE_FOLDER = n_("Refusing an unsafe private directory: {reason}")
NOT_HERE = n_("Local CLI access is not implemented on this platform")
SOCKET_TOO_LONG = n_("The socket path is longer than {limit} bytes; set {variable} to a shorter private directory")
NO_BIND = n_("Cannot bind the local CLI socket. {reason}")
NO_PUBLISH = n_("Cannot publish the local CLI endpoint. {reason}")
NO_PIPE = n_("Cannot create the local CLI pipe. {reason}")
NO_LISTENER = n_("Cannot start the local CLI listener: {reason}")
UNSAFE_RECORD = n_("Refusing an unsafe endpoint record: {reason}. Remove it manually.")
NOT_YOURS = n_("Refusing to replace {path}: it is not this user's socket")
SOCKET_TAKEN = n_("Another process is listening on this profile's CLI socket")
PIPE_TAKEN = n_("Another program on this computer is already using Angelo's connection for apps.")

HELD = n_("Angelo {version} (PID {pid}) has access for external apps for your user. Quit it, or turn off access "
          "there; this Angelo takes over once it is free.")
HELD_UNKNOWN = n_("Another Angelo (PID {pid}) has access for external apps for your user. Quit it, or turn off "
                  "access there; this Angelo takes over once it is free.")


def held_by(version, pid):
    """Who holds access (``Text``): by its version when it published one."""
    return Text(HELD, version=version, pid=pid) if version else Text(HELD_UNKNOWN, pid=pid)
