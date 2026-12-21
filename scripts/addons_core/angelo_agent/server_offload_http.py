# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Redirect-disabled HTTP transport helper for desktop ``angelo-server`` offload clients."""

import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"Redirects disabled ({msg})", headers, fp)


def http_open(req, *, timeout=30.0):
    """Open an HTTP(S) request with redirects disabled."""
    return urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout)
