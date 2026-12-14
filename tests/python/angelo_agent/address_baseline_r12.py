# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The address-identity gate's ratchet for the 2.3.0 R12 address sites (converted in 2.4.0).

All 46 R12 baseline entries across 25 files have been converted to session-UID / lifetime identity or moved to
exact occurrence proofs in ``address_identity_audited.py``. ``BASELINE`` is now empty and never grows again: any
unproven finding fails the gate, and any stale entry fails as stale.
"""

REASON = "R12 2.3.0 UI code, converted in 2.4.0"

# (file, function, kind): (statement, ...). Kept empty: every finding must be eliminated or proven in address_identity_audited.py.
BASELINE = {}


def _key(finding):
    return finding.site.file, finding.scope, finding.kind


def check_baseline(findings, baseline=None):
    """Problems for ``findings`` no proof claimed: each one whose statement its entry does not list (one listed
    statement covers one finding), and each listed statement no finding has."""
    baseline = BASELINE if baseline is None else baseline
    left = {key: list(statements) for key, statements in baseline.items()}
    problems = []
    for finding in sorted(findings, key=lambda f: (f.site.file, f.site.line, f.site.column, f.site.occurrence)):
        listed = left.get(_key(finding), [])
        if finding.statement in listed:
            listed.remove(finding.statement)
        else:
            problems.append("unaudited " + finding.display())
    for key, statements in sorted(left.items()):
        for statement in statements:
            problems.append("stale baseline %s:%s %s %r (no such finding): remove it" % (key + (statement,)))
    return sorted(problems)


def emit(findings):
    """The BASELINE body for ``findings`` (every unproven finding), one entry per line."""
    listed = {}
    for finding in findings:
        listed.setdefault(_key(finding), []).append(finding.statement)
    return "\n".join("    (%r, %r, %r): %r," % (key + (tuple(sorted(statements)),))
                     for key, statements in sorted(listed.items()))
