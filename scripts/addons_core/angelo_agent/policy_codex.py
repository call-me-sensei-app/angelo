# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex TOML deny-read rule parser (``policy_deny_read``): parses ``[permissions.filesystem] deny_read``,
permission profiles (``[permissions.<name>.filesystem]``) and legacy ``[profiles.<name>.permissions]`` tables.

Every malformed value, unknown key under ``[permissions.filesystem]`` (fork review MUST 4), unknown access mode,
or unsupported special token (``:root``, ``:minimal``, unknown ``:token``) is reported as a fail-closed ``Finding``.
Standard library only; no bpy.
"""

import os
import tempfile

from . import policy_globs, policy_sources

MODES = frozenset({"read", "write", "deny", "none"})
PROFILE_KEYS = frozenset({"description", "extends", "workspace_roots", "filesystem", "network"})


def resolve_path(text, base, platform):
    """Resolve ``~`` against startup home and relative paths against ``base``."""
    import ntpath
    import posixpath
    module = ntpath if platform == "win32" else posixpath
    home = policy_sources.home()
    if text == "~" or text.startswith("~/") or (platform == "win32" and text.startswith("~\\")):
        text = module.join(home, text[2:]) if len(text) > 1 else home
    elif not module.isabs(text):
        text = module.join(base, text)
    return module.normpath(text)


def absolute_rule(rule, base, platform):
    if rule.kind == "path":
        return resolve_path(rule.text, base, platform)
    prefix, rest = policy_globs.literal_prefix(rule.text, platform != "win32")
    return resolve_path(prefix or ".", base, platform).rstrip("/\\") + "/" + rest


def _deny_list(value, key, source, platform, problems, make_rule, finding, bad_value):
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        problems.append(finding(source, (bad_value, {"key": key})))
        return []
    rules = []
    for item in value:
        rules += [rule._replace(text=absolute_rule(rule, source.base, platform))
                  for rule in make_rule(item, source, platform, problems)]
    return rules


def _entry_rules(key, subpath, source, platform, problems, make_rule, finding, special):
    if key.startswith(":"):
        token, _, rest = key.partition("/")
        joined = "/".join(part for part in (rest, subpath) if part)
        if token in (":project_roots", ":cwd"):
            if not joined:
                problems.append(finding(source, (special, {"token": key})))
                return []
            return make_rule(joined, source, platform, problems, relative=True)
        bases = {":tmpdir": os.environ.get("TMPDIR") or tempfile.gettempdir(),
                 ":slash_tmp": "/tmp" if platform != "win32" else None}
        if bases.get(token) is None:
            problems.append(finding(source, (special, {"token": key})))
            return []
        key = bases[token] + ("/" + rest if rest else "")
    text = key if not subpath else key.rstrip("/\\") + "/" + subpath
    return [rule._replace(text=absolute_rule(rule, source.base, platform))
            for rule in make_rule(text, source, platform, problems)]


def _filesystem_table(table, key, source, platform, problems, make_rule, finding, bad_value, special):
    rules = []
    for name, value in table.items():
        if name == "glob_scan_max_depth":
            if type(value) is not int or value < 1:
                problems.append(finding(source, (bad_value, {"key": key + ".glob_scan_max_depth"})))
        elif name == "deny_read":
            rules += _deny_list(value, key + ".deny_read", source, platform, problems, make_rule, finding, bad_value)
        elif isinstance(value, str):
            if value not in MODES:
                problems.append(finding(source, (bad_value, {"key": key})))
            elif value in ("deny", "none"):
                rules += _entry_rules(name, "", source, platform, problems, make_rule, finding, special)
        elif isinstance(value, dict):
            for subpath, mode in value.items():
                if not isinstance(mode, str) or mode not in MODES:
                    problems.append(finding(source, (bad_value, {"key": key})))
                elif mode in ("deny", "none"):
                    rules += _entry_rules(name, subpath, source, platform, problems, make_rule, finding, special)
        else:
            problems.append(finding(source, (bad_value, {"key": key})))
    return rules


def _permissions(table, key, source, platform, problems, make_rule, finding, bad_value, unknown_key, special,
                 requirements_only=False):
    if not isinstance(table, dict):
        problems.append(finding(source, (bad_value, {"key": key})))
        return []
    rules = []
    for name, profile in table.items():
        where = "%s.%s" % (key, name)
        if not isinstance(profile, dict):
            problems.append(finding(source, (bad_value, {"key": where})))
            continue
        if name == "filesystem" and not any(item in profile for item in PROFILE_KEYS):
            for item, value in profile.items():
                if item == "deny_read":
                    rules += _deny_list(value, where + ".deny_read", source, platform, problems, make_rule, finding,
                                        bad_value)
                else:
                    problems.append(finding(source, (unknown_key, {"key": "%s.%s" % (where, item)})))
            continue
        if requirements_only:
            continue
        if "deny_read" in profile:
            rules += _deny_list(profile["deny_read"], where + ".deny_read", source, platform, problems, make_rule,
                                finding, bad_value)
        filesystem = profile.get("filesystem")
        if filesystem is not None:
            if isinstance(filesystem, dict):
                rules += _filesystem_table(filesystem, where + ".filesystem", source, platform, problems, make_rule,
                                           finding, bad_value, special)
            else:
                problems.append(finding(source, (bad_value, {"key": where + ".filesystem"})))
    return rules


def extract(data, source, platform, problems, make_rule, finding, bad_value, unknown_key, special,
            requirements_only=False):
    """Extract deny-read rules and shape problems from a parsed Codex TOML document."""
    rules = []
    if "permissions" in data:
        rules += _permissions(data["permissions"], "permissions", source, platform, problems, make_rule, finding,
                              bad_value, unknown_key, special, requirements_only)
    if not requirements_only:
        profiles = data.get("profiles")
        if isinstance(profiles, dict):
            for name, profile in profiles.items():
                if isinstance(profile, dict) and "permissions" in profile:
                    rules += _permissions(profile["permissions"], "profiles.%s.permissions" % name, source, platform,
                                          problems, make_rule, finding, bad_value, unknown_key, special)
    return rules
