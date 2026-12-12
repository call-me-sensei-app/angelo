# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where Codex 0.171 and Angelo keep the documents a deny-read rule can come from (policy_deny_read), each read as a
``Source``: its text, or why it can't be read. Only a source that is genuinely absent is left out: a missing file, an
absent registry value, a managed preference that isn't forced. A source that exists but can't be read, listed,
decoded or (for the registry) has the wrong type is kept, unreadable, with what failed. Standard library only; no bpy.
"""

import base64
import json
import os
import sys
from collections import namedtuple
from pathlib import Path

from .ui_text import n_

WINDOWS_POLICY_KEY = r"SOFTWARE\Policies\OpenAI\Codex"
WINDOWS_POLICY_VALUE = "RequirementsPath"
MDM_DOMAIN = "com.openai.codex"
MDM_KEYS = (("config_toml_base64", "config"), ("requirements_toml_base64", "requirements"))
CLOUD_CACHE = "cloud-config-bundle-cache.json"   # And every managed-config-<namespace>.json beside it.
UNIX_SYSTEM = "/etc/codex"   # requirements.toml, config.toml and the legacy managed_config.toml (Linux, macOS).

# Captured once at import so an agent script mutating HOME/USERPROFILE cannot redirect ~-relative rules.
_HOME = os.path.expanduser("~")

# label: what the person reads (a path, a registry value, a preference key); runtime: "Codex", "Claude Code" or
# "Angelo"; form: "toml", "json" or "data"; kind: "requirements", "config", "claude" or "angelo"; base: folder for
# resolving relative paths; text: None when unreadable, ``detail`` says why (``(template, fields)``); personal:
# positively the person's own file (``personal_file``); place: for an organization's source, how the person reads
# where it is (a ``PLACE_*`` template, ``organization``); None for a file of the person's own.
Source = namedtuple("Source", "label runtime form kind base text detail personal place", defaults=(None, False, None))

# Where an organization's policy lives, in plain words ({runtime}: Codex, Claude Code or Angelo; {name}: path or key).
PLACE_FILE = n_("the {runtime} policy file {name}")
PLACE_GROUP_POLICY = n_("the Group Policy setting {name}")
PLACE_PROFILE = n_("the {runtime} device management profile ({name})")
PLACE_CLOUD = n_("the {runtime} cloud policy {name}")
PLACE_ANGELO = n_("your organization's Angelo policy ({name})")

CANT_READ = n_("the file can't be read")
CANT_LIST = n_("the folder can't be listed")
NOT_TEXT = n_("it isn't UTF-8 text")
REGISTRY_UNREADABLE = n_("the registry value can't be read")
REGISTRY_TYPE = n_("the registry value isn't text")
NAMED_MISSING = n_("the file it names isn't there")
PREFERENCE_UNREADABLE = n_("the managed preference can't be read or decoded")
CACHE_INVALID = n_("it isn't a cloud policy cache Angelo can read")
NOT_FILE = n_("it isn't a regular file")
TOO_LARGE = n_("it is larger than a policy file Angelo reads")
VANISHED = n_("it was listed but couldn't be opened")


def home():
    """The person's home folder captured at import."""
    return _HOME


def organization(source, place, name=None):
    """``source`` (or None) as an organization's, read as ``place`` with ``name`` (default: its label)."""
    return None if source is None else source._replace(place=(place, {"runtime": source.runtime,
                                                                          "name": name or source.label}))


def text_file(path, runtime, form, kind="config", personal=False, listed=False):
    """``path`` as a ``Source``; None only when nothing is there at all (a link to nothing is there, and unreadable;
    so is a file ``listed`` in its folder a moment ago). Read via ``policy_owner.read``: regular file, bounded."""
    from . import policy_owner
    p = Path(path)
    label, base = str(p), str(p.parent)
    try:
        data = policy_owner.read(p)
    except FileNotFoundError:
        if listed:
            return Source(label, runtime, form, kind, base, None, (VANISHED, {}), personal)
        return Source(label, runtime, form, kind, base, None, (CANT_READ, {}), personal) if os.path.lexists(p) else None
    except policy_owner.NotRegular:
        return Source(label, runtime, form, kind, base, None, (NOT_FILE, {}), personal)
    except policy_owner.TooLarge:
        return Source(label, runtime, form, kind, base, None, (TOO_LARGE, {}), personal)
    except OSError:   # A folder in its place, no permission, a failing disk: it exists, and isn't read.
        return Source(label, runtime, form, kind, base, None, (CANT_READ, {}), personal)
    try:
        return Source(label, runtime, form, kind, base, data.decode("utf-8"), None, personal)
    except UnicodeError:
        return Source(label, runtime, form, kind, base, None, (NOT_TEXT, {}), personal)


def listing(folder, keep, runtime):
    """``(names, problem)``: the names in ``folder`` that ``keep`` accepts, sorted; no names and no problem when the
    folder isn't there; a ``Source`` naming the folder when it exists and can't be listed."""
    try:
        with os.scandir(folder) as entries:
            return sorted(entry.name for entry in entries if keep(entry.name)), None
    except FileNotFoundError:
        return [], None
    except OSError:
        return [], Source(str(folder), runtime, "toml", "requirements", str(folder), None, (CANT_LIST, {}))


def personal_file(path, default, environ_value):
    """Whether ``path`` is positively the person's own file: the default per-user location ``default`` (never one
    reached through a configured folder that differs from it), and ``policy_owner.personal``: neither it nor its
    folder a link or reparse point, both owned by the person (POSIX uid; Windows owner SID), the folder strictly inside
    the home folder. Anything Angelo can't establish is not personal (review MUST 6)."""
    from . import policy_owner
    try:
        if environ_value and os.path.normcase(os.path.abspath(environ_value)) != os.path.normcase(
                os.path.abspath(str(Path(default).parent))):
            return False
        if os.path.normcase(os.path.abspath(str(path))) != os.path.normcase(os.path.abspath(str(default))):
            return False
        return policy_owner.personal(str(path), str(Path(path).parent), str(Path.home()))
    except (OSError, ValueError):
        return False


def _windows_program_data():
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
        program_data = GUID(0x62AB5D82, 0xFDC1, 0x4DC3, (ctypes.c_ubyte * 8)(0xA9, 0xDD, 0x07, 0x0D, 0x1D, 0x49, 0x5D,
                                                                               0x97))
        found = ctypes.c_wchar_p()
        shell = ctypes.windll.shell32
        if shell.SHGetKnownFolderPath(ctypes.byref(program_data), 0, None, ctypes.byref(found)) == 0 and found.value:
            text = found.value
            ctypes.windll.ole32.CoTaskMemFree(found)
            return text
    except (OSError, AttributeError, ValueError):
        pass
    return r"C:\ProgramData"   # Codex's own fallback (DEFAULT_PROGRAM_DATA_DIR_WINDOWS).


def _winreg():
    import winreg
    return winreg


def registry_text(hive, key_path, name, registry=None):
    """``(value, problem detail)`` of a policy string value: ``(None, None)`` only when the key or the value is
    absent; an access failure or a value that isn't a string is a problem, never absence."""
    try:
        registry = registry or _winreg()
    except ImportError:
        return None, None
    try:
        key = registry.OpenKey(getattr(registry, hive), key_path, 0,
                               registry.KEY_READ | getattr(registry, "KEY_WOW64_64KEY", 0))
    except FileNotFoundError:
        return None, None
    except OSError:
        return None, (REGISTRY_UNREADABLE, {})
    try:
        value, kind = registry.QueryValueEx(key, name)
    except FileNotFoundError:
        return None, None
    except OSError:
        return None, (REGISTRY_UNREADABLE, {})
    finally:
        registry.CloseKey(key)
    if kind not in (getattr(registry, "REG_SZ", 1), getattr(registry, "REG_EXPAND_SZ", 2)) or not isinstance(value, str):
        return None, (REGISTRY_TYPE, {})
    if kind == getattr(registry, "REG_EXPAND_SZ", 2):
        from .policy_windows import Variables
        value = Variables(registry).expand(value)   # From the machine's values only, never the process environment.
    return value, None


def _windows_requirements(registry=None):
    """The Group Policy value's file, else ProgramData's requirements.toml. Once the value names a file, that file
    must be there (Codex would read it); a value Angelo can't read is a problem."""
    label = "HKEY_LOCAL_MACHINE\\%s (%s)" % (WINDOWS_POLICY_KEY, WINDOWS_POLICY_VALUE)
    value, problem = registry_text("HKEY_LOCAL_MACHINE", WINDOWS_POLICY_KEY, WINDOWS_POLICY_VALUE, registry)
    if problem is not None:
        return organization(Source(label, "Codex", "toml", "requirements", _windows_program_data(), None, problem),
                            PLACE_GROUP_POLICY)
    if value is None:
        path = os.path.join(_windows_program_data(), "OpenAI", "Codex", "requirements.toml")
        return organization(text_file(path, "Codex", "toml", "requirements"), PLACE_FILE)
    if not value.strip():
        return organization(Source(label, "Codex", "toml", "requirements", _windows_program_data(), None,
                                   (REGISTRY_TYPE, {})), PLACE_GROUP_POLICY)
    found = organization(text_file(value, "Codex", "toml", "requirements"), PLACE_FILE)
    return found if found is not None else organization(
        Source("%s: %s" % (label, value), "Codex", "toml", "requirements", str(Path(value).parent), None,
               (NAMED_MISSING, {})), PLACE_GROUP_POLICY)


def mdm_value(key, cf=None):
    """``(text or None, problem)`` of a forced ``MDM_DOMAIN`` preference (macOS): ``(None, None)`` when it isn't
    forced; a forced value that can't be copied, isn't a string or can't be converted is a problem."""
    try:
        if cf is None:
            import ctypes
            cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        return _mdm_copy(cf, key)
    except (OSError, AttributeError, ValueError, UnicodeError):
        return None, (PREFERENCE_UNREADABLE, {})


def _mdm_copy(cf, key):
    import ctypes
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFPreferencesCopyAppValue.restype = ctypes.c_void_p
    cf.CFPreferencesCopyAppValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    cf.CFPreferencesAppValueIsForced.restype = ctypes.c_bool
    cf.CFPreferencesAppValueIsForced.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    cf.CFGetTypeID.restype, cf.CFGetTypeID.argtypes = ctypes.c_ulong, [ctypes.c_void_p]
    cf.CFStringGetTypeID.restype = ctypes.c_ulong
    cf.CFStringGetLength.restype, cf.CFStringGetLength.argtypes = ctypes.c_long, [ctypes.c_void_p]
    cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
    cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    utf8 = 0x08000100
    domain = cf.CFStringCreateWithCString(None, MDM_DOMAIN.encode(), utf8)
    name = cf.CFStringCreateWithCString(None, key.encode(), utf8)
    if not domain or not name:
        raise ValueError("CoreFoundation strings")
    try:
        if not cf.CFPreferencesAppValueIsForced(name, domain):
            return None, None
        value = cf.CFPreferencesCopyAppValue(name, domain)
        if not value:   # Forced, yet nothing to copy: unreadable, never absent (fork review, MUST 3).
            return None, (PREFERENCE_UNREADABLE, {})
        try:
            if cf.CFGetTypeID(value) != cf.CFStringGetTypeID():
                return None, (PREFERENCE_UNREADABLE, {})
            size = cf.CFStringGetMaximumSizeForEncoding(cf.CFStringGetLength(value), utf8) + 1
            buffer = ctypes.create_string_buffer(max(size, 1))
            if size <= 0 or not cf.CFStringGetCString(value, buffer, len(buffer), utf8):
                return None, (PREFERENCE_UNREADABLE, {})
            return buffer.value.decode("utf-8"), None
        finally:
            cf.CFRelease(value)
    finally:
        cf.CFRelease(name)
        cf.CFRelease(domain)


def _mdm(key, kind):
    label = "%s %s (managed preferences)" % (MDM_DOMAIN, key)
    name = "%s %s" % (MDM_DOMAIN, key)
    encoded, problem = mdm_value(key)
    if problem is not None:
        return organization(Source(label, "Codex", "toml", kind, "/", None, problem), PLACE_PROFILE, name)
    if encoded is None:
        return None
    try:
        text = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
        return organization(Source(label, "Codex", "toml", kind, "/", text), PLACE_PROFILE, name)
    except (ValueError, UnicodeError):
        return organization(Source(label, "Codex", "toml", kind, "/", None, (PREFERENCE_UNREADABLE, {})),
                            PLACE_PROFILE, name)


def _is_cache(name):
    name = name.lower()   # Codex opens its fixed name on a case-insensitive volume too (review MUST 7).
    return name == CLOUD_CACHE or (name.startswith("managed-config-") and name.endswith(".json"))


def _cloud(home_dir):
    """Every fragment of each cloud bundle cache in ``home_dir`` (Codex's signed cache, read whatever its age, account
    or signature: one can only add a rule). A cache whose shape isn't Codex 0.171's is unreadable, never empty."""
    names, problem = listing(home_dir, _is_cache, "Codex")
    found = [organization(problem, PLACE_CLOUD)] if problem else []
    for name in names:
        path = Path(home_dir) / name
        source = text_file(path, "Codex", "json", "requirements", listed=True)
        if source.text is None:
            found.append(organization(source, PLACE_CLOUD))
            continue
        fragments = _fragments(source.text)
        if fragments is None:
            found.append(organization(Source(str(path), "Codex", "json", "requirements", str(home_dir), None,
                                             (CACHE_INVALID, {})), PLACE_CLOUD))
            continue
        found += [organization(Source("%s (%s)" % (path, label), "Codex", "toml", kind, str(home_dir), contents),
                               PLACE_CLOUD, frag_name)
                  for label, frag_name, kind, contents in fragments]
    return found


def _fragments(text):
    """``[(label, name, kind, contents)]`` of a cache file's bundle, or None when it isn't the shape Codex writes."""
    try:
        envelope = json.loads(text)
        payload = envelope["signed_payload"]
        if (not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(envelope.get("signature"), str)
                or not all(isinstance(payload.get(name), str) for name in ("cached_at", "expires_at"))):
            return None   # The envelope Codex writes (cache.rs CloudConfigBundleCacheFile), never null or partial.
        bundle = payload["bundle"]
        found = []
        for kind, table in (("config", "config_toml"), ("requirements", "requirements_toml")):
            fragments = bundle[table]["enterprise_managed"]
            if not isinstance(fragments, list):
                return None
            for fragment in reversed(fragments):   # Highest priority first in bundle; merged lowest first.
                if not isinstance(fragment, dict) or not all(isinstance(fragment.get(key), str)
                                                             for key in ("id", "name", "contents")):
                    return None   # cloud_config_layers.rs CloudConfigFragment: id, name and contents, all required.
                name = fragment["name"] or fragment["id"]
                found.append(("%s %s" % (table, name), str(name), kind, fragment["contents"]))
        return found
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


def person_codex_home(environ=None):
    environ = os.environ if environ is None else environ
    return environ.get("CODEX_HOME") or str(Path.home() / ".codex")


def codex_sources(homes, workspace=None, platform=None, environ=None):
    """Every Codex source on this machine for a launch with these CODEX_HOMEs and working folder."""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    found = []
    if platform == "win32":
        system = os.path.join(_windows_program_data(), "OpenAI", "Codex")
        found += [organization(text_file(os.path.join(system, "config.toml"), "Codex", "toml", "config"), PLACE_FILE),
                  _windows_requirements()]
    else:
        found += [
            organization(text_file(os.path.join(UNIX_SYSTEM, "config.toml"), "Codex", "toml", "config"), PLACE_FILE),
            organization(text_file(os.path.join(UNIX_SYSTEM, "requirements.toml"), "Codex", "toml", "requirements"),
                         PLACE_FILE),
            organization(text_file(os.path.join(UNIX_SYSTEM, "managed_config.toml"), "Codex", "toml", "requirements"),
                         PLACE_FILE),
        ]
    if platform == "darwin":
        found += [_mdm(key, kind) for key, kind in MDM_KEYS]
    default_home = Path.home() / ".codex"
    for home_dir in homes:
        found += _cloud(home_dir)
        # config.toml, and every profile file a --profile selects (<name>.config.toml; review MUST 5).
        names, problem = listing(home_dir, lambda name: name == "config.toml" or name.endswith(".config.toml"), "Codex")
        found += [problem] if problem else []
        for name in names:
            path = Path(home_dir) / name
            found.append(text_file(path, "Codex", "toml", "config",
                                   personal_file(path, default_home / name, environ.get("CODEX_HOME")), listed=True))
    if workspace:   # A project layer at the working folder.
        found.append(text_file(Path(workspace) / ".codex" / "config.toml", "Codex", "toml", "config"))
    return [source for source in found if source is not None]


def signature(homes, workspace=None, claude_folder=None, projects=(), platform=None, environ=None):
    """What ``policy_deny_read.current`` keys its cache by: each source file's identity and time, plus Angelo policy."""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    if platform == "win32":
        req_val, req_prob = registry_text("HKEY_LOCAL_MACHINE", WINDOWS_POLICY_KEY, WINDOWS_POLICY_VALUE)
        req_path = req_val if req_val else os.path.join(_windows_program_data(), "OpenAI", "Codex", "requirements.toml")
        paths = [req_path, os.path.join(_windows_program_data(), "OpenAI", "Codex", "config.toml")]
    else:
        req_prob = None
        paths = [os.path.join(UNIX_SYSTEM, name) for name in ("requirements.toml", "config.toml", "managed_config.toml")]
    for home_dir in homes:
        paths.append(os.path.join(home_dir, "config.toml"))
        try:
            paths += sorted(str(p) for p in Path(home_dir).iterdir()
                            if p.name.endswith(".config.toml") or _is_cache(p.name))
        except OSError:
            pass
    if workspace:
        paths.append(str(Path(workspace) / ".codex" / "config.toml"))
    for project in projects:
        if project:
            paths.append(str(Path(project) / ".codex" / "config.toml"))
    from . import change_clock, managed_policy, policy_claude
    paths += policy_claude.signature_paths(workspace, claude_folder, projects, platform, environ)
    stamp = []
    for path in paths:
        try:
            info = os.stat(path)
            stamp.append(change_clock.cache_key(info, (path, info.st_mtime_ns, info.st_size, info.st_ino)))
        except OSError:
            stamp.append((path, None))
    mp = managed_policy.current()
    stamp.append(("angelo-policy", mp.denied_read_folders, "DeniedReadFolders" in mp.problems,
                  "DeniedReadFolders" in mp.file_problems))
    if platform == "win32":
        stamp.append(("codex-req-prob", req_prob))
        stamp.append(("claude-registry",) + policy_claude.registry_stamp())
    if platform.startswith("linux") and policy_claude.wsl(environ):
        stamp.append(("claude-wsl-registry",) + policy_claude.wsl_registry_stamp())
    if platform == "darwin":
        stamp.append(("mdm", tuple(mdm_value(key) for key, _kind in MDM_KEYS)))
    return tuple(stamp)
