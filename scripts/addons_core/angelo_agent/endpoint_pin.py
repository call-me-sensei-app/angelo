# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A personal model server's name is looked up on every connection, and every address it gives must be the person's own.

Contract: doc/angelo/ai_providers.rst, "Personal model servers". ``custom_endpoints.own_network``
judges what the person typed: an address of their own network, or a name for one computer or
one home network (``localhost``, ``.local``, ``.home.arpa``). A name is only as good as what it
resolves to, and that can change after the server was added. So each connection to a personal
server looks the name up again, and goes ahead only when every address it gives is on the
person's own network; it then connects to the address it checked, never to the name again:

- Angelo's own requests (Find models, Test connection) connect through ``opener``, whose
  connections dial the checked address; HTTPS still checks the certificate against the name.
- A chat's runtime gets the server at launch (``launch``): a plain ``http://`` network name
  becomes the checked address itself, so the runtime does no lookup of its own. ``localhost``
  stays: it is this computer by definition and never asked of a DNS server. An ``https://``
  name keeps the name, which its certificate is checked against: no public authority issues
  certificates for these names, so a lookup that turned public could only reach a server the
  person's own certificate authority vouches for.

One launch looks each server up once (``one_launch``): its URL, its network fence (``NO_PROXY``)
and every other setting come from that one answer. A name with several addresses can answer
in a different order on each lookup, and settings from two lookups could send the runtime to
one address while its fence admits only another.

Standard library only; no bpy. Every function here may block on a lookup: call them off the main thread.
"""

import contextlib
import http.client
import ipaddress
import socket
import threading
import urllib.request
from urllib.parse import urlsplit, urlunsplit

from .display_text import Text
from .ui_text import n_

PROBE_SECONDS = 2.0   # A launch's test connection to one address of a server on the person's own network.

NOT_FOUND = n_("{host} could not be found on your network. Check that the computer serving it is on.")
NOT_OWN = n_("{host} now points to {address}, which is not on this computer or your own network. Angelo connects "
             "only to personal model servers there.")


class Refused(OSError):
    """A personal server's name that is not, at this moment, on the person's own network; ``text`` says why."""

    def __init__(self, text):
        super().__init__(text.template)
        self.text = text


def _literal(host):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _resolve(host, port):
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


def addresses(host, port, resolve=None):
    """The addresses ``host`` has now, every one on the person's own network, in the order the lookup gave them.

    Raises ``Refused`` when the name gives no address, or any address outside the person's own network: a name half
    of whose addresses are public is not one of their computers.
    """
    from .custom_endpoints import own_network
    if _literal(host) is not None:
        if not own_network(str(_literal(host))):
            raise Refused(Text(NOT_OWN, host=host, address=host))
        return [str(_literal(host))]
    try:
        found = (resolve or _resolve)(host, port)
    except (OSError, UnicodeError):
        raise Refused(Text(NOT_FOUND, host=host)) from None
    output = []
    for _family, _type, _proto, _name, sockaddr in found:
        address = str(ipaddress.ip_address(sockaddr[0].split("%")[0]))
        if address not in output:
            output.append(address)
    if not output:
        raise Refused(Text(NOT_FOUND, host=host))
    for address in output:
        if not own_network(address):
            raise Refused(Text(NOT_OWN, host=host, address=address))
    return output


def _port(parts):
    return parts.port or (443 if parts.scheme == "https" else 80)


def _loopback_name(host):
    """``localhost`` and ``*.localhost`` (RFC 6761): this computer by definition, never sent to a DNS server."""
    return host == "localhost" or host.endswith(".localhost")


def _answers(address, port, timeout=PROBE_SECONDS):
    try:
        socket.create_connection((address, port), timeout).close()
        return True
    except OSError:
        return False


_launch = threading.local()


@contextlib.contextmanager
def one_launch():
    """One runtime launch: within it ``launch`` looks each server up once, and every later call returns that answer.

    Nested scopes share the outermost one. Each launch looks the name up again: a server's addresses may change
    between launches, never within one.
    """
    if getattr(_launch, "pins", None) is not None:
        yield
        return
    _launch.pins = {}
    try:
        yield
    finally:
        _launch.pins = None


def in_launch():
    """Whether a ``one_launch`` scope is open on this thread."""
    return getattr(_launch, "pins", None) is not None


def launch(base_url, resolve=None, answers=None):
    """``_launch_once``, looked up once per ``one_launch`` scope (every call in it gets the first call's answer)."""
    pins = getattr(_launch, "pins", None)
    if pins is None:
        return _launch_once(base_url, resolve, answers)
    if base_url not in pins:
        pins[base_url] = _launch_once(base_url, resolve, answers)   # A refusal raises and pins nothing.
    url, hosts = pins[base_url]
    return url, list(hosts)


def _launch_once(base_url, resolve=None, answers=None):
    """``(base_url, hosts)`` for a chat's runtime: the URL it is given and the hosts its network fence admits.

    The name is looked up and checked now (``addresses``). A plain ``http://`` network name becomes the first of its
    addresses that accepts a connection (a server may listen on IPv4 only while its name also has an IPv6 address),
    so the runtime looks nothing up. Kept as they are: an address, a name of this computer (``localhost``, never
    looked up elsewhere, so the runtime's own choice of IPv4 or IPv6 stays), and an ``https://`` name, which its
    certificate is checked against.
    """
    parts = urlsplit(base_url)
    host, port = parts.hostname, _port(parts)
    found = addresses(host, port, resolve)
    if _literal(host) is not None or _loopback_name(host) or parts.scheme == "https":
        return base_url, [host]
    chosen = next((address for address in found if (answers or _answers)(address, port)), found[0])
    shown = "[%s]" % chosen if ":" in chosen else chosen
    netloc = shown + (":%d" % parts.port if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)), [chosen]


def _dial(resolve):
    def connect(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, **kwargs):
        host, port = address
        errors = []
        for checked in addresses(host, port, resolve):
            try:
                return socket.create_connection((checked, port), timeout, source_address, **kwargs)
            except OSError as error:
                errors.append(error)
        raise errors[-1]
    return connect


class _PinnedHTTP(http.client.HTTPConnection):
    resolve = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _dial(self.resolve)


class _PinnedHTTPS(http.client.HTTPSConnection):
    resolve = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _dial(self.resolve)   # The handshake still names the host (server_hostname).


class _HTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, connection):
        super().__init__()
        self._connection = connection

    def http_open(self, req):
        return self.do_open(self._connection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, connection, context):
        super().__init__(context=context)
        self._connection = connection

    def https_open(self, req):
        return self.do_open(self._connection, req, context=self._context)


def handlers(context, resolve=None):
    """urllib handlers whose connections dial only addresses ``addresses`` checked, looked up per connection."""
    plain = type("PinnedHTTP", (_PinnedHTTP,), {"resolve": staticmethod(resolve) if resolve else None})
    secure = type("PinnedHTTPS", (_PinnedHTTPS,), {"resolve": staticmethod(resolve) if resolve else None})
    return [_HTTPHandler(plain), _HTTPSHandler(secure, context)]
