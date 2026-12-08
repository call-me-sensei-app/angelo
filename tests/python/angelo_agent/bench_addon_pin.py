# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The add-on a bench's Angelo side runs must be the app's own, and every trial records which it was.

An Angelo trial runs the checkout's host Python on the app's binary when the two match, and the app's own bundled
add-on when they do not (``eval_addon_source``; each trial records which in ``imports``). When merges land in the
worktree a bench runs from, its later trials would run newer host Python than the run's head, with identical
model-facing text but changed host behaviour.

So the bench (``bench_mcp_vs_angelo.py``, before anything runs) and each ``eval_live_agent.py`` run (before its
first trial, and again before each trial) refuse when the checkout's add-on and startup modules are not the app's
bundled ones (``native_addon_guard``, the native suites' check); ``--allow-addon-mismatch`` runs anyway and prints
the guard's warning. Every trial records ``stamp``: the add-on digest it imported, the app's bundled digest, the
commit and whether the checkout had uncommitted add-on changes. Measured runs come from pinned, detached run
worktrees that nobody merges into (doc/angelo/oneshot_tests.rst, "Pinned run worktrees").
"""

import os
import subprocess
from pathlib import Path

import eval_addon_source as addon_source
import native_addon_guard as guard

OVERRIDE = guard.OVERRIDE
SOURCE_ENV = addon_source.ENV   # Names the add-on a trial imports (eval_addon_source).
ROOT = Path(__file__).resolve().parents[3]
WATCHED = ("scripts/addons_core/angelo_agent", "scripts/startup")


def add_argument(parser):
    parser.add_argument(OVERRIDE, action="store_true",
                        help="run although the checkout's add-on, which the Angelo side imports, is not the app's "
                             "bundled one (native_addon_guard); the run prints a warning and every trial records both")


def _git(*arguments, root=ROOT):
    """``git`` output, or None. Popen, not ``subprocess.run``: the harness tests replace ``run`` to count trials."""
    import own_checkout   # Git about this tree only: None in a tree that is not its own checkout.
    try:
        line = own_checkout.command(root, *arguments)
    except own_checkout.NotOwnCheckout:
        line = None
    if line is None:
        return None
    try:
        process = subprocess.Popen(line, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True,
                                   env={"GIT_LFS_SKIP_SMUDGE": "1", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})
        output, _error = process.communicate(timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return output.strip() if process.returncode == 0 else None


def stamp(binary, root=ROOT, compared=None):
    """What a trial ran: the checkout's add-on digest, the app's bundled one (None without ``binary``, an MCP-only
    run), whether they match, the commit, and whether the add-on files had uncommitted changes."""
    if binary is not None:
        compared = compared or guard.check(binary, root)
    status = _git("status", "--porcelain", "--", *WATCHED, root=root)
    return {"addon_digest": compared["source"]["digest"] if compared else guard.source_digest(root),
            "app_addon_digest": compared["app"].get("digest") if compared else None,
            "matches_app": compared["matches"] if compared else None, "commit": _git("rev-parse", "HEAD", root=root),
            "uncommitted_addon_changes": None if status is None else bool(status), "checkout": str(root)}


def imports(matches, environ=None):
    """The add-on a trial imports: the one ``ANGELO_EVAL_ADDON`` names (a deliberate run of this checkout's add-on on
    another app's binary names ``checkout``), else the checkout's when it is the app's bundled one, else the app's own
    (``--allow-addon-mismatch`` tests the app as it is). SystemExit on an unknown name."""
    named = (os.environ if environ is None else environ).get(addon_source.ENV)
    if named is not None and named not in (addon_source.CHECKOUT, addon_source.APP):
        raise SystemExit("unknown add-on source %r in %s (app or checkout)" % (named, addon_source.ENV))
    return named or addon_source.choose(matches)


def problem(binary, allow, root=ROOT, warn=print):
    """The refusal text when the checkout's add-on is not ``binary``'s bundled one, else None (``allow`` warns,
    naming any Git LFS pointer the trials would import, as every difference)."""
    compared = guard.check(binary, root)
    if compared["matches"]:
        return None
    if allow:
        warn(guard.warning(compared, imports(False)), end="", flush=True)   # Which add-on the trials import.
        return None
    return guard.refusal(compared).replace(
        "the app would test another add-on than this checkout's, so no suite ran",
        "the Angelo side imports this checkout's add-on, which is not the app's bundled one, so nothing ran").replace(
        "not the files, so no suite ran", "not the files, so nothing ran").replace(
        "The suites import", "The trials import")


def trial_stamp(binary, allow, root=ROOT):
    """One trial's ``stamp``, taken as it starts, with the add-on the trial imports (``imports``, as ``imports``
    decides); a trial report that ends the
    run instead (``aborted``) when the checkout's add-on no longer matches the app's (changed since the run began) and
    ``allow`` is off."""
    compared = guard.check(binary, root)
    pinned = stamp(binary, root, compared)
    if compared["matches"] or allow:
        return dict(pinned, imports=imports(compared["matches"]))
    return {"tasks": [], "success": False, "addon": pinned,
            "aborted": "the checkout's add-on is no longer the app's bundled one (it changed after the run began); "
                       "no further trial runs: " + "; ".join(compared["differing"][:guard.LISTED])}
