# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Why a connection to a model server failed, in plain words (no bpy).

Find models (``endpoint_discovery``) and Test connection (``endpoint_check``) say what went wrong when nothing
answers. Python's own text ("[Errno 111] Connection refused", "<urlopen error timed out>") is the operating system's,
in English, with its number: a person reads a phrase for the kind of failure instead, translated at display time.
The kinds come from the error's class and its errno on every platform (Linux, macOS and Windows number them
differently); anything else is "the connection failed".
"""

import errno
import socket
import urllib.error

from .display_text import Text
from .ui_text import n_

REFUSED = n_("the connection was refused")
TIMED_OUT = n_("it didn't answer in time")
NO_NAME = n_("its name couldn't be found")
RESET = n_("the connection was closed")
NO_ROUTE = n_("the network can't reach it")
FAILED = n_("the connection failed")
# Windows' socket error numbers for the same kinds (WSAECONNREFUSED ...), beside the errno module's.
_WINSOCK = {10061: REFUSED, 10060: TIMED_OUT, 10054: RESET, 10053: RESET, 10065: NO_ROUTE, 10051: NO_ROUTE}
_ERRNO = {getattr(errno, name): phrase for name, phrase in (
    ("ECONNREFUSED", REFUSED), ("ETIMEDOUT", TIMED_OUT), ("ECONNRESET", RESET), ("ECONNABORTED", RESET),
    ("EPIPE", RESET), ("EHOSTUNREACH", NO_ROUTE), ("ENETUNREACH", NO_ROUTE), ("EHOSTDOWN", NO_ROUTE),
    ("ENETDOWN", NO_ROUTE)) if hasattr(errno, name)}


def reason(error):
    """A ``Text`` phrase for ``error`` (an exception, or a URLError's ``reason``), never Python's own wording."""
    if isinstance(error, urllib.error.URLError):   # urllib wraps the socket's own error in ``reason``.
        error = error.reason
    if isinstance(error, socket.gaierror):
        return Text(NO_NAME)
    if isinstance(error, (TimeoutError, socket.timeout)):
        return Text(TIMED_OUT)
    if isinstance(error, ConnectionRefusedError):
        return Text(REFUSED)
    if isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return Text(RESET)
    number = getattr(error, "winerror", None) or getattr(error, "errno", None)
    if number in _WINSOCK:
        return Text(_WINSOCK[number])
    if number in _ERRNO:
        return Text(_ERRNO[number])
    if isinstance(error, str) and "timed out" in error.lower():   # urllib's reason for a socket timeout is a string.
        return Text(TIMED_OUT)
    return Text(FAILED)
