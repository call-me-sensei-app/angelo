# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Organization file rules: enforce deny-read rules across Angelo's tools, scripts, workspaces, context folders and
attachments on macOS, Windows and Linux (doc/angelo/script_confinement.rst, "Deny-read policies").

Unions Angelo's managed ``DeniedReadFolders``, Codex requirements/config/MDM/GPO/cloud/runtime ``denyRead``
(``policy_sources``), and Claude Code managed/user/project settings (``policy_claude``). Enforceable rules load into
C/Python ``script_confinement.add_policy``; unreadable or unapplicable rules fail closed (``DenyReadRefused``), except
verified personal settings (``policy_owner.personal``), which are skipped and shown once (``SKIPPED``). Stdlib only.
"""

import json
import os
import sys
import threading
import tomllib
from collections import namedtuple
from pathlib import Path
from time import monotonic as _clock

from . import policy_claude, policy_codex, policy_globs, policy_sources
from .protocol import RpcError
from .ui_text import n_

Rule = namedtuple("Rule", "kind text source runtime personal", defaults=("", False))   # kind: path, glob, workspace
Finding = namedtuple("Finding", "source detail")   # Unreadable, malformed or unapplicable rule (fails closed).
Policy = namedtuple("Policy", "rules problems skipped", defaults=((),))
Enforced = namedtuple("Enforced", "paths globs")   # paths: resolved literals; globs: folded glob patterns

# Refusals and notices (English to the agent; translated where the person reads them).
DENIED = n_("An agent script can't open this file or folder: a deny-read rule (yours or your organization's) covers it.")
TOOL_DENIED = n_("A file access rule (yours or your organization's) blocks this file or folder, so the agent can't "
                 "read or write it. Do not retry this path; use another allowed file or ask the person.")
ORGANIZATION_UNREADABLE = n_("Your organization set a file access rule ({source}) that Angelo couldn't apply "
                             "({detail}). Angelo keeps the agent out of every folder such a rule names, so chat is "
                             "turned off until it can be applied. Contact your IT administrator.")
OWN_UNREADABLE = n_("Angelo couldn't apply a file access rule from your {runtime} settings file {file} ({detail}). "
                    "Angelo keeps the agent out of every folder such a rule names, so chat is turned off until it can "
                    "be applied. Fix or remove that rule, then start a new chat.")
NEUTRAL_UNREADABLE = n_("Angelo couldn't apply a file access rule from the {runtime} settings file {file} ({detail}). "
                        "Angelo keeps the agent out of every folder such a rule names, so chat is turned off until it "
                        "can be applied. If the file is yours, fix or remove that rule; if your organization manages "
                        "it, contact your IT administrator.")
SKIPPED = n_("Angelo couldn't read your {runtime} settings file {file}, so its file access rules aren't applied. Fix "
             "the file, then start a new chat to apply them.")
SANDBOX_REFUSED = n_("Codex stopped because its sandbox can't enforce a file rule of your Codex policy on this "
                     "computer, and it never runs without one. Angelo applies file access rules itself, so another "
                     "kind of file rule in your Codex policy (requirements.toml or your organization's managed "
                     "settings) needs changing. The details are in the system console.")
NOT_TOML = n_("it isn't valid TOML")
NOT_JSON = n_("it isn't valid JSON")
BAD_VALUE = n_("{key} isn't in a form Angelo, Codex or Claude Code accepts")
UNKNOWN_KEY = n_("{key} isn't a setting Codex knows")
SPECIAL = n_("the rule names {token}, which Angelo can't map to folders")
ALTERNATIVES = n_("the pattern has too many {{...}} alternatives")
INVALID = n_("a rule entry is not a valid path")
SANDBOX_REFUSALS = ("refusing to run unsandboxed", "failed to prepare fs sandbox", "filesystem sandbox cannot be enforced")
RUNTIME_SOURCE = "Codex (configRequirements/read)"
RECHECK_SECONDS = 1.0

_lock = threading.Lock()
_homes = set()       # Every CODEX_HOME a launch named (add-only).
_projects = set()    # Every workspace/project root a launch or open_workspace named (add-only until reset).
_runtime = []        # Codex's own composed set (``note_runtime``), add-only.
_cache = {}
_required = None


class Denied(ValueError):
    """A file tool's refusal: a deny-read rule covers the path (``TOOL_DENIED``)."""


class DenyReadRefused(RpcError):
    """``require``'s refusal when a deny-read policy cannot be read or applied; crosses to workers as WRK-DENY-READ."""


def reset():
    """Tests and add-on reload: clear cached policy state (never removes rules already in C confinement)."""
    global _required
    with _lock:
        _homes.clear()
        _projects.clear()
        _runtime.clear()
        _cache.clear()
        _required = None


def note_projects(*roots):
    with _lock:
        for root in roots:
            if root:
                _projects.add(str(root))


def _active_projects(workspaces=()):
    with _lock:
        known = tuple(sorted(_projects))
    return tuple(dict.fromkeys((*known, *(str(root) for root in workspaces if root))))


def note_codex_home(home):
    if home:
        with _lock:
            _homes.add(str(home))


def codex_homes(home=None, environ=None):
    with _lock:
        if home:
            _homes.add(str(home))
        homes = set(_homes)
    homes.add(policy_sources.person_codex_home(environ))
    return sorted(homes)


def _comparable(text, platform):
    import ntpath
    import posixpath
    module = ntpath if platform == "win32" else posixpath
    return policy_globs.fold(module.normpath(text), platform).rstrip("/")


def note_runtime(patterns, platform=None):
    """Unions Codex's ``configRequirements/read`` ``denyRead`` set with Angelo's reading and logs any disagreement."""
    if not isinstance(patterns, list):
        return
    platform = platform or sys.platform
    texts = [item for item in patterns if isinstance(item, str) and item.strip()]
    with _lock:
        added = [item for item in texts if item not in _runtime]
        _runtime.extend(added)
        _cache.clear()
    ours = {_comparable(rule.text, platform) for rule in read(platform=platform, runtime=False, requirements_only=True).rules}
    theirs = {_comparable(text, platform) for text in texts}
    if ours != theirs:
        print("Angelo: deny-read sources disagree (both apply): only Codex lists %s; only Angelo read %s"
              % (sorted(theirs - ours), sorted(ours - theirs)))
    apply(platform=platform)


_resolve = policy_codex.resolve_path
_absolute = policy_codex.absolute_rule


def _rule(text, source, platform, problems, relative=False):
    if not isinstance(text, str) or not text.strip():
        problems.append(Finding(source, (INVALID, {})))
        return []
    escapes = platform != "win32"
    try:
        alternatives = policy_globs.expand(text.strip(), escapes)
    except policy_globs.TooManyAlternatives:
        problems.append(Finding(source, (ALTERNATIVES, {})))
        return []
    runtime = getattr(source, "runtime", "")
    personal = bool(getattr(source, "personal", False))
    if relative:
        return [Rule("workspace", item.replace("\\", "/") if platform == "win32" else item, source.label, runtime,
                     personal) for item in alternatives]
    return [Rule("glob" if policy_globs.is_glob(item) else "path", item, source.label, runtime, personal)
            for item in alternatives]


def _codex_document(data, source, platform, problems, requirements_only=False):
    return policy_codex.extract(data, source, platform, problems, _rule, Finding, BAD_VALUE, UNKNOWN_KEY, SPECIAL, requirements_only=requirements_only)


def _claude_document(data, source, platform, problems):
    rules = []
    extracted, doc_problems = policy_claude.extract(data, BAD_VALUE)
    for detail in doc_problems:
        problems.append(Finding(source, detail))
    for kind, text in extracted:
        if kind == "everything":
            problems.append(Finding(source, (policy_claude.EVERYTHING, {})))
            continue
        mapped = policy_claude.to_rule(kind, text, platform)
        if mapped is None:
            policy_claude.say_once("%s: a carve-out rule is not applied; Angelo denies wider, never narrower"
                                   % source.label)
            continue
        where, value = mapped
        for rule in _rule(value, source, platform, problems, relative=where == "workspace"):
            rules.append(rule if rule.kind == "workspace" else rule._replace(text=_absolute(rule, source.base, platform)))
    return rules


def _angelo_managed_rules(platform, problems):
    """Rules from Angelo's managed ``DeniedReadFolders`` policy (MDM, GPO/Registry, Linux JSON, console policy)."""
    from . import managed_policy, policy_cache
    machine_policy, unverified = policy_cache.machine_checked()
    policy = managed_policy.current(machine_policy)
    label = ", ".join(policy.sources) if policy.sources else "DeniedReadFolders"
    source = policy_sources.organization(policy_sources.Source(label, "Angelo", "data", "angelo", "/", None), policy_sources.PLACE_ANGELO, label)
    rules = []
    for entry in policy.denied_read_folders:
        rules += [rule._replace(text=_absolute(rule, "/", platform)) for rule in _rule(entry, source, platform, problems)]
    # policy_cache.machine_checked() returns MACHINE_POLICY (a prompt string) when a policy key exists but only contains non-policy settings such as CustomEndpoints. Only literal True means unreadable.
    if unverified is True:
        problems.append(Finding(source, (policy_sources.CANT_READ, {})))
    if "DeniedReadFolders" in policy.problems:
        problems.append(Finding(source, (BAD_VALUE, {"key": "DeniedReadFolders"})))
    return rules


def _unique_problems(problems):
    seen, kept = set(), []
    for item in problems:
        key = (item.source.label, item.detail[0], tuple(sorted(item.detail[1].items())))
        if key not in seen:
            seen.add(key)
            kept.append(item)
    return tuple(kept)


def read(homes=None, workspace=None, claude_folder=None, projects=(), platform=None, environ=None, runtime=True, requirements_only=False):
    """Read and parse all Angelo, Codex and Claude Code deny-read sources into ``Policy(rules, problems, skipped)``."""
    platform = platform or sys.platform
    rules, problems, skipped = [], [], []
    if runtime:
        with _lock:
            listed = list(_runtime)
        rt_source = policy_sources.organization(policy_sources.Source(RUNTIME_SOURCE, "Codex", "data", "requirements", "/", None),
                                                policy_sources.PLACE_CLOUD, RUNTIME_SOURCE)
        for text in listed:
            rules += [rule._replace(text=_absolute(rule, "/", platform)) for rule in _rule(text, rt_source, platform, problems)]
    if not requirements_only:
        rules += _angelo_managed_rules(platform, problems)
    all_homes = codex_homes(environ=environ) if homes is None else list(homes)
    found = policy_sources.codex_sources(all_homes, workspace, platform=platform, environ=environ)
    for project in dict.fromkeys(str(folder) for folder in projects if folder):
        for folder, name, form, kind, rt in ((".codex", "config.toml", "toml", "config", "Codex"),
                                             (".claude", "settings.json", "json", "claude", policy_claude.RUNTIME),
                                             (".claude", "settings.local.json", "json", "claude", policy_claude.RUNTIME)):
            src = policy_sources.text_file(Path(project) / folder / name, rt, form, kind)
            if src is not None:
                found.append(src)
    if not requirements_only:
        found += policy_claude.claude_sources(workspace, claude_folder, platform=platform, environ=environ)
    for source in found:
        if source.text is None:
            if source.personal:
                skipped.append((source.runtime, source.label))
            else:
                problems.append(Finding(source, source.detail))
            continue
        if source.form == "toml":
            try:
                data = tomllib.loads(source.text)
            except (ValueError, RecursionError):
                if source.personal:
                    skipped.append((source.runtime, source.label))
                else:
                    problems.append(Finding(source, (NOT_TOML, {})))
                continue
            local_problems = []
            rules += _codex_document(data, source, platform, local_problems, requirements_only=requirements_only)
            problems += local_problems
        else:
            data = source.text
            if source.form == "json":
                try:
                    data = json.loads(source.text)
                except (ValueError, RecursionError):
                    if source.personal:
                        skipped.append((source.runtime, source.label))
                    else:
                        problems.append(Finding(source, (NOT_JSON, {})))
                    continue
            if not isinstance(data, dict):
                if source.personal:
                    skipped.append((source.runtime, source.label))
                else:
                    problems.append(Finding(source, (NOT_JSON, {})))
                continue
            rules += _claude_document(data, source, platform, problems)
    return Policy(tuple(dict.fromkeys(rules)), _unique_problems(problems), tuple(dict.fromkeys(skipped)))


def current(homes=None, workspace=None, claude_folder=None, projects=(), platform=None, environ=None):
    """``read``, cached for ``RECHECK_SECONDS`` and keyed by source file stamps."""
    platform = platform or sys.platform
    homes = codex_homes(environ=environ) if homes is None else list(homes)
    now = _clock()
    key = (tuple(homes), workspace, claude_folder, tuple(projects), platform)
    with _lock:
        cached = _cache.get(key)
        if cached and now - cached[2] < RECHECK_SECONDS:
            return cached[1]
    sig = policy_sources.signature(homes, workspace, claude_folder, projects, platform, environ)
    with _lock:
        cached = _cache.get(key)
        if cached and cached[0] == sig:
            _cache[key] = (sig, cached[1], now)
            return cached[1]
    policy = read(homes, workspace, claude_folder, projects, platform=platform, environ=environ)
    with _lock:
        _cache[key] = (sig, policy, now)
    return policy


def _real(text):
    try:
        return os.path.realpath(text)
    except (OSError, ValueError):
        return os.path.abspath(text)


def enforced(policy=None, workspaces=(), platform=None):
    """Literal paths (resolved) and folded glob patterns (with workspace rules rooted at each folder in ``workspaces``)."""
    platform = platform or sys.platform
    if policy is None:
        policy = current(projects=_active_projects(workspaces), platform=platform)
    if not policy.rules:
        return Enforced((), ())
    memo = (policy, tuple(str(root) for root in workspaces), platform)
    with _lock:
        if _cache.get("enforced", (None,))[0] == memo:
            return _cache["enforced"][1]
    escapes = platform != "win32"
    paths, globs = [], []
    for rule in policy.rules:
        if rule.kind == "path":
            paths.append(_real(rule.text))
            continue
        if rule.kind == "glob":
            prefix, rest = policy_globs.literal_prefix(rule.text, escapes)
            globs.append(policy_globs.fold(_real(prefix).rstrip("/\\") + "/" + rest, platform))
            continue
        for root in workspaces:
            globs.append(policy_globs.fold(_real(str(root)).rstrip("/\\") + "/" + rule.text, platform))
    result = Enforced(tuple(dict.fromkeys(paths)), tuple(dict.fromkeys(globs)))
    with _lock:
        _cache["enforced"] = (memo, result)
    return result


def denies(path, policy=None, workspaces=(), platform=None):
    """Whether a deny-read rule covers ``path`` (or a folder above it), resolved as the system opens it."""
    platform = platform or sys.platform
    rules = enforced(policy, workspaces, platform)
    if not rules.paths and not rules.globs:
        return False
    target = policy_globs.fold(_real(str(path)), platform)
    for literal in rules.paths:
        folded = policy_globs.fold(literal, platform).rstrip("/")
        if target == folded or target.startswith(folded + "/"):
            return True
    escapes = platform != "win32"
    return any(policy_globs.matches(pattern, target, escapes) for pattern in rules.globs)


def _rule_matches(rule, target, workspaces, platform, escapes):
    if rule.kind == "path":
        folded = policy_globs.fold(_real(rule.text), platform).rstrip("/")
        return target == folded or target.startswith(folded + "/")
    if rule.kind == "glob":
        prefix, rest = policy_globs.literal_prefix(rule.text, escapes)
        pattern = policy_globs.fold(_real(prefix).rstrip("/\\") + "/" + rest, platform)
        return policy_globs.matches(pattern, target, escapes)
    return any(policy_globs.matches(policy_globs.fold(_real(str(root)).rstrip("/\\") + "/" + rule.text, platform),
                                    target, escapes) for root in workspaces)


def source_is_personal(path, policy=None, workspaces=(), platform=None):
    """Whether ``path`` is denied exclusively by verified personal settings (False if any org/system rule covers it)."""
    platform = platform or sys.platform
    if policy is None:
        policy = current(projects=_active_projects(workspaces), platform=platform)
    if not policy.rules:
        return False
    target, escapes = policy_globs.fold(_real(str(path)), platform), platform != "win32"
    matched = [rule for rule in policy.rules if _rule_matches(rule, target, workspaces, platform, escapes)]
    return bool(matched) and all(rule.personal for rule in matched)


_SOURCE_LABELS = {"Angelo": n_("Angelo policy"), "Codex": "Codex", "Claude Code": "Claude Code"}
_SOURCE_ORDER = (n_("Angelo policy"), "Codex", "Claude Code")


def active_summary(policy=None, platform=None):
    """``(rule_count, source_names)`` of active file access rules with sanitized source labels only (zero paths)."""
    policy = current(platform=platform) if policy is None else policy
    if not policy.rules:
        return 0, ()
    seen = set()
    for rule in policy.rules:
        label = _SOURCE_LABELS.get(rule.runtime)
        if label is None:
            low = str(rule.source).lower()
            label = "Codex" if "codex" in low else "Claude Code" if "claude" in low else _SOURCE_LABELS["Angelo"]
        seen.add(label)
    return len(policy.rules), tuple(name for name in _SOURCE_ORDER if name in seen)


def apply(workspaces=(), platform=None, policy=None):
    """Push all enforceable rules to script confinement (add-only; refused while confined) and return ``Policy``."""
    policy = current(platform=platform) if policy is None else policy
    rules = enforced(policy, workspaces, platform)
    if rules.paths or rules.globs:
        from . import script_confinement
        script_confinement.add_policy(rules.paths, rules.globs)
    return policy


def open_workspace(root):
    """A workspace or context folder opens at ``root``: workspace-relative rules reach scripts there too."""
    note_projects(root)
    policy = current(projects=_active_projects((root,)))
    if policy.rules:
        from . import script_confinement
        try:
            apply(workspaces=(root,), policy=policy)
        except script_confinement.ScriptConfined:
            pass


def refuse_tool_path(path, root):
    """Refuse ``path`` in ``root`` with ``Denied`` when a deny-read rule covers it."""
    if denies(path, workspaces=(root,)):
        raise Denied(TOOL_DENIED)


def refusal_text(finding, owner=None):
    """Ownership-aware translated ``Text`` for an unapplicable rule or unreadable policy (never leaks a deny target)."""
    from . import policy_owner
    from .display_text import Text
    source = finding.source
    place = source.place
    owned = "user" if source.personal else (owner or policy_owner.owner)(source.label) if place is None else None
    if place is None and owned == "other":
        place = (policy_sources.PLACE_FILE, {"runtime": source.runtime, "name": source.label})
    detail = Text(finding.detail[0], **finding.detail[1])
    if place is not None:
        return Text(ORGANIZATION_UNREADABLE, source=Text(place[0], **place[1]), detail=detail)
    fields = {"runtime": source.runtime, "file": source.label, "detail": detail}
    return Text(OWN_UNREADABLE if owned == "user" else NEUTRAL_UNREADABLE, **fields)


def refuse(finding):
    """Raise ``DenyReadRefused`` with its translated recipe for ``finding``."""
    print("Angelo: cannot apply deny-read policy %s (%s)" % (finding.source.label, finding.detail[0]))
    text = refusal_text(finding)
    failure = DenyReadRefused(text)
    from .ui_text import notice
    failure.i18n = notice(text.template, **text.fields).get("i18n")
    raise failure


def require(runtime=None, workspace=None, codex_home=None, claude_folder=None, environ=None, projects=(), platform=None):
    """Enforce all readable deny-read rules in confinement; fail closed (``DenyReadRefused``) only on unreadable/invalid sources."""
    global _required
    note_codex_home(codex_home)
    workspaces = tuple(dict.fromkeys(str(w) for w in (workspace, *projects) if w))
    note_projects(*workspaces)
    policy = read(codex_homes(codex_home, environ), workspace, claude_folder, projects, platform=platform, environ=environ)
    apply(workspaces=workspaces, platform=platform, policy=policy)
    with _lock:
        _required = policy
    for name, path in policy.skipped:
        print("Angelo: the deny-read rules of %s's %s aren't applied: Angelo couldn't read the file" % (name, path))
    if policy.problems:
        refuse(policy.problems[0])
    return policy


def notify_skipped(controller, policy=None):
    """Show ``SKIPPED`` once per chat for each unreadable personal settings file (file name only, never full path)."""
    if policy is None:
        with _lock:
            policy = _required
    skipped = set(policy.skipped) if policy is not None else set()
    said = getattr(controller, "_deny_read_skipped", None)
    said = said & skipped if isinstance(said, set) else set()
    from .ui_text import notice
    for name, path in sorted(skipped - said):
        controller.emit("message", {"role": "system", "notice": True, **notice(SKIPPED, runtime=name, file=Path(path).name)})
    controller._deny_read_skipped = skipped


def sandbox_refusal(message):
    """``SANDBOX_REFUSED`` when Codex refuses a sandbox it can't enforce, else None."""
    if not isinstance(message, str) or not any(words in message for words in SANDBOX_REFUSALS):
        return None
    from .display_text import Text
    return Text(SANDBOX_REFUSED)
