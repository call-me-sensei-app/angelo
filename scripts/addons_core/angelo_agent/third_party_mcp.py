# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Detect active third-party Blender MCP add-ons, remember one-time dismissals, and disable them safely.

Unmanaged Angelo never hard-blocks third-party add-ons (``AllowAddOnServers`` in ``addon_servers`` is the org
policy for that). ``draw()`` reads only ``cached_detected()`` (in-memory, zero disk I/O or ``addon_utils`` calls).
"""

from dataclasses import dataclass
from pathlib import Path
import json, math, re, sys, time, tomllib, traceback, unicodedata, uuid

from . import external_clients, grant_guard, owned_paths
from .team_org_policy import read_regular

OWN = "angelo_agent"
DISMISSED_FILENAME = "dismissed_third_party.json"
MAX_DISMISSED = 256
DISPLAY_NAME_LIMIT = 64

_CAMEL = re.compile(r"([a-z0-9])([A-Z])|([A-Z]+)([A-Z][a-z])")
_TOKEN = re.compile(r"[a-z0-9]+")
_URL_MATCH = re.compile(
    r"(?<![a-z0-9])(?:blender(?:[-_][a-z0-9]+)?[-_]?mcp|mcp(?:[-_][a-z0-9]+)?[-_]?blender)(?![a-z0-9])",
    re.IGNORECASE,
)
_COMPOUND_WORDS = frozenset({"blendermcp", "mcpblender"})
_MCP_SERVER_TOKENS = frozenset({"server", "bridge", "claude", "cursor", "codex", "socket"})
_MCP = r"(?:mcp|model\s+context\s+protocol)"
_MOD = r"(?:(?!(?:as|into|via|over|using|with|through|from)\b)[a-z0-9'-]+\s+){0,4}"
_EXT_TAIL = r"(?:\s+servers?\b|(?!\s+(?:clients?|apps?|agents?|hosts?)\b)\b)"
_MCP_CONSUMER_CLAUSE = re.compile(
    rf"\bconnect(?:s|ing)?\s+to\s+{_MOD}{_MCP}{_EXT_TAIL}|"
    rf"\bconnect(?:s|ing)?\s+blender\s+to\s+{_MOD}{_MCP}\s+servers?\b|"
    rf"\b(?:query(?:ing)?|queries|fetch(?:es|ing)?|pull(?:s|ing)?|download(?:s|ing)?|import(?:s|ing)?|browse(?:s|ing)?|search(?:es|ing)?|read(?:s|ing)?|load(?:s|ing)?|call(?:s|ing)?|invoke(?:s|ing)?|consume(?:s|ing)?|access(?:es|ing)?|inspect(?:s|ing)?|monitor(?:s|ing)?|debug(?:s|ging)?|watch(?:es|ing)?)\s+{_MOD}{_MCP}\s+servers?\b|"
    rf"\b(?:use[ds]?|using)\s+{_MOD}{_MCP}\s+servers?\b(?!\s+to\s+(?:control|automate|edit|operate|drive|run|execute)\b)|"
    rf"\b(?:talk(?:s|ing)?|sync(?:s|ing)?|communicate(?:s|ing)?|chat(?:s|ting)?)\s+(?:to|with)\s+{_MOD}{_MCP}\s+servers?\b|"
    rf"\b(?:send(?:s|ing)?|upload(?:s|ing)?|push(?:es|ing)?|export(?:s|ing)?|post(?:s|ing)?|submit(?:s|ting)?|stream(?:s|ing)?)\b[^.!?\n]{{0,32}}\bto\s+{_MOD}{_MCP}\s+servers?\b|"
    rf"(?<!-)\b(?:from|on|at|via)\s+{_MOD}{_MCP}\s+servers?\b|"
    rf"\b(?:clients?|consumers?|connectors?)\s+(?:for|to)\s+{_MOD}{_MCP}(?:\s+servers?\b|\b)|"
    rf"\b(?:external|remote|hosted|cloud|third-party)\s+{_MCP}{_EXT_TAIL}",
    re.IGNORECASE,
)
_OUTBOUND_REMOTE = re.compile(
    r"\b(?:remote|another|other|external)\s+(?:blender|scenes?|instances?|machines?|hosts?|computers?|workstations?)\b|"
    r"\b(?:on|to)\s+(?:(?:a|an)\s+)?(?:remote|another|external)\s+(?:machine|host|computer|instance|blender|server)\b",
    re.IGNORECASE,
)
_SELF_CLIENT_START = re.compile(
    rf"^(?:(?:a|an|the)\s+)?(?:(?!(?:allows?|lets?|enables?|connects?|bridges?|links?|supports?|works?|your|any)\b)[a-z0-9'-]+\s+){{0,2}}(?:{_MCP}\s+clients?\s+(?:for|to)\b|clients?\s+for\b)",
    re.IGNORECASE,
)
_MCP_CLIENT_PHRASE = re.compile(
    rf"\bconnect(?:s|ing)?\s+to\s+{_MOD}{_MCP}{_EXT_TAIL}|"
    rf"\bconnect(?:s|ing)?\s+blender\s+to\s+{_MOD}{_MCP}\s+servers?\b|"
    rf"(?:^|[.!?;:\n]\s*)(?:(?:a|an|the)\s+)?(?:(?!(?:allows?|lets?|enables?|connects?|bridges?|links?|supports?|works?|your|any)\b)[a-z0-9'-]+\s+){{0,2}}(?:{_MCP}\s+clients?(?!\s+(?:can|may|will|connect|control|automate|edit|operate|drive|run|execute|send|call|access|interact)\b)|clients?\s+for)\b|\bclient[- ]only\b|"
    rf"\b(?:is|acts?\s+as|serves?\s+as|provides?|includes?|adds?|implements?|ships?|bundles?)\s+(?:an?\s+)?(?:[a-z0-9'-]+\s+){{0,2}}{_MCP}\s+clients?\b|"
    rf"\b(?:not|never|no(?!-))\s+(?:[a-z0-9'-]+\s+){{0,2}}(?:{_MCP}\s+)?(?:server|bridge|socket)\b|"
    rf"\b(?:remote|external|hosted|cloud)\s+{_MCP}(?!\s+(?:clients?|apps?|agents?|hosts?)\b)\b",
    re.IGNORECASE,
)
_LOCAL_TARGET = r"(?:(?:your|the|local|this)\s+){0,2}(?:blender|python|scenes?|3d)"
_MCP_HOST_PHRASE = re.compile(
    rf"\b(?:built-in|embedded|integrated|in-process|blender(?:'s)?)\s+{_MCP}\s+(?:server|bridge|socket)\b|"
    rf"\b(?:turns?|turning|makes?|making|converts?|converting)\s+(?:blender|this|it)\s+into\s+(?:[a-z0-9',-]+\s+){{0,4}}{_MCP}\s+(?:server|bridge|socket)\b|"
    rf"\b(?:acts?|acting|serves?|serving|runs?|running|functions?|functioning|operates?|operating|works?|working|blender)\s+as\s+(?:[a-z0-9',-]+\s+){{0,4}}{_MCP}\s+(?:server|bridge|socket)\b|"
    rf"(?:^|[.!?;:\n]\s*)(?:(?:a|an|the)\s+)?(?:(?!(?:a|an|the|your|my|our|any|this|that|some|for|with|to|from|on|in|at|into|via|of|not|no(?!-)|never|without|clients?|consumers?|connectors?)\b)[a-z0-9',-]+\s+){{0,4}}{_MCP}\s+(?:server|bridge|socket)\s+(?:for\s+(?:(?:controlling|automating|editing|operating|driving)\s+)?(?:blender|claude|cursor|codex|ai|llms?|agents?|assistants?|scene\w*|3d)\b|(?:in|inside)\s+blender\b|to\s+(?:control|automate|edit|operate|drive|run|execute)\b|add-?on\b|extension\b|plugin\b)|"
    rf"\b{_MCP}\s+(?:server|bridge|socket)\b[^.!?\n]{{0,30}}\b(?:accept(?:s|ing)?|receiv(?:e[sd]?|ing)|handl(?:e[sd]?|ing)|listen(?:s|ing)?)\b|"
    rf"\b{_MCP}\s+(?:server|bridge|socket)\s+to\s+(?:control|automate|edit|operate|drive|run|execute)\s+{_LOCAL_TARGET}\b|"
    rf"\b(?:{_MCP}\s+(?:bridge|socket)|(?:bridge|socket)\s+(?:for|over|using)\s+{_MCP})\b|"
    rf"\b(?:start|run|host|expose|serve|provide|embed|launch|implement|include|create|bundle|ship)s?\b(?:(?!\bclients?\b)[^.!?\n]){{0,40}}\b{_MCP}\s+(?:server|bridge|socket|endpoint|daemon|service)\b|"
    rf"\b(?:(?:host|expose|serve)s?|listens?\s+(?:on|for))\b(?:(?!\bclients?\b)[^.!?\n]){{0,40}}\b{_MCP}\b|"
    rf"\b(?:control|controls|controlling|automate|automates|automating|operate|operates|operating|drive|drives|driving)\s+(?:(?:your|the|local|this)\s+){{0,2}}(?:blender|scenes?|3d)\b[^.!?\n]{{0,40}}\b(?:{_MCP}|claude|cursor|codex|llm|agent|assistant)\b|"
    rf"\b(?:connect|connects|connecting|bridge|bridges|bridging|link|links|linking)\s+(?:blender\s+to\b[^.!?\n]{{0,40}}\b(?:{_MCP}|claude|cursor|codex|llm|agent|assistant)\b|to\s+(?:(?:your|the|local|this)\s+){{0,2}}(?:blender|scenes?)\b[^.!?\n]{{0,40}}\b(?:{_MCP}|claude|cursor|codex|llm|agent|assistant)\b|(?:[a-z0-9'-]+\s+){{0,3}}(?:{_MCP}\s+clients?|claude|cursor|codex|ai\s+clients?|llm\s+clients?)\s+to\s+(?:(?:your|the|local|this)\s+){{0,2}}(?:blender|scenes?)\b)|"
    rf"\b(?:lets?|letting|allows?|allowing|enables?|enabling)\b[^.!?\n]{{0,25}}\b(?:claude|cursor|codex|ai|llm|agents?|assistants?|clients?|apps?)\b[^.!?\n]{{0,20}}\b(?:control|automate|edit|modify|operate|drive|run|execute)\s+{_LOCAL_TARGET}\b|"
    rf"\b(?:claude|cursor|codex|ai|llm|agents?|assistants?|{_MCP}\s+clients?|external\s+(?:clients?|apps?))\b\s+(?:(?:can|may|will)\s+)?(?:controls?|automates?|edits?|modifies|operates?|drives?|runs?|executes?)\s+{_LOCAL_TARGET}\b",
    re.IGNORECASE,
)
_CLAUSE_SPLIT = re.compile(r"[.!?;:\n]+|\b(?:but|however|though|although|yet)\b", re.IGNORECASE)
_NEG_PREFIX = re.compile(
    r"\b(?:not|never|no(?!-)|without|neither|nor|cannot|(?:does|do|did|is|are|was|were|has|have|ca|wo|would|should|must)n['’]t)\s+"
    r"(?:(?:a|an|the|any|blender|it|this|really|actually|even|ever|currently|directly|allow(?:s|ing)?|let(?:s|ting)?|enable(?:s|ing)?|try(?:ing)?|attempt(?:s|ing)?|need(?:s|ing)?|require(?:s|ing)?|want(?:s|ing)?|have|be|to)\s+){0,3}$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DetectedAddon:
    """One active third-party Blender MCP add-on or extension."""
    module: str; name: str; is_extension: bool = False; reason: str = ""; identity: str = ""

@dataclass(frozen=True)
class DisableResult:
    """Outcome of disabling one third-party Blender MCP add-on."""
    ok: bool; already_disabled: bool = False; error: str = ""; still_active: bool = False

_LOADED_SCAN_INTERVAL = 2.0
_cache = {"active": None, "detected": (), "loaded": None, "sys_len": -1, "scan_at": 0.0}
_dismissed_cache = {"key": None, "modules": frozenset()}

def _raw_tokens(text): return frozenset(_TOKEN.findall(str(text).lower())) if text else frozenset()
def _tokens(text): return frozenset(_TOKEN.findall(_CAMEL.sub(lambda m: f"{m.group(1) or m.group(3)} {m.group(2) or m.group(4)}", str(text)).lower())) if text else frozenset()
def _package_id(module):
    parts = module.split(".", 2) if module.startswith("bl_ext.") else ()
    return parts[2] if len(parts) == 3 and parts[2] else module


def clean_display_name(value, fallback=""):
    """Sanitize untrusted add-on display metadata: strip control/bidi chars, collapse whitespace, bound length."""
    for raw in (value, fallback):
        chars = [" " if ch in ("\r", "\n", "\t") else ch for ch in str(raw or "")
                 if ch in ("\r", "\n", "\t") or not unicodedata.category(ch).startswith("C")]
        cleaned = " ".join("".join(chars).split())
        if len(cleaned) > DISPLAY_NAME_LIMIT: cleaned = cleaned[: DISPLAY_NAME_LIMIT - 1].rstrip() + "…"
        if cleaned: return cleaned
    return "MCP Add-on"


def display_labels(addons):
    """Map ``module -> display label``, adding the package/module id only when two active add-ons share a display name."""
    counts = {}
    for item in addons:
        k = item.name.casefold()
        counts[k] = counts.get(k, 0) + 1
    return {item.module: (f"{item.name} ({item.module.removeprefix('bl_ext.')})"
                          if counts.get(item.name.casefold(), 0) > 1 else item.name)
            for item in addons}


def _host_clause_flags(text):
    """Per-clause ``(has_positive, has_negated)`` host-phrase evidence, excluding outbound remote/self-client clauses."""
    pos = neg = False
    for raw in _CLAUSE_SPLIT.split(text):
        clause = raw.lstrip()
        if _OUTBOUND_REMOTE.search(clause) or _SELF_CLIENT_START.search(clause):
            neg = True; continue
        for match in _MCP_HOST_PHRASE.finditer(clause):
            if _NEG_PREFIX.search(clause[:match.start()]): neg = True
            else: pos = True
    return pos, neg


def _addon_identity(module, display, url=""):
    norm_url = " ".join(str(url or "").strip().lower().split())
    return f"{module}:{grant_guard.value_digest((module, display.casefold(), norm_url))[:16]}"


def dismiss_key(item):
    """Stable dismissal identity for a detected add-on (survives restarts/updates, distinguishes replacements)."""
    if isinstance(item, str): return item
    return item.identity or _addon_identity(item.module, item.name)


_AUDIENCE_CLIENTS = re.compile(r"\bfor\s+(?:[a-z0-9'-]+\s+){0,3}clients?\b", re.IGNORECASE)


def classify_addon(module, *, name="", description="", url="", is_shipped=False):
    """Return a ``DetectedAddon`` if the add-on looks like a third-party Blender MCP add-on, else ``None``."""
    if type(module) is not str or not module or is_shipped or module == OWN or module.startswith(OWN + "."): return None
    is_ext, pkg = module.startswith("bl_ext."), _package_id(module)
    display, (pkg_raw, pkg_tokens) = clean_display_name(name, pkg), (_raw_tokens(pkg), _tokens(pkg))
    name_text, desc_text, url_text = str(name or ""), str(description or ""), str(url or "")
    name_lower, desc_role = name_text.lower(), _MCP_CONSUMER_CLAUSE.sub(" ", desc_text)
    name_raw, name_tokens, url_tokens = _raw_tokens(name_text), _tokens(name_text), _tokens(url_text)
    head_tokens, desc_role_lower = pkg_tokens | name_tokens, desc_role.lower()
    text_tokens = head_tokens | _tokens(desc_role)
    head_server = bool(head_tokens & {"server", "bridge", "socket"})
    name_no_aud = _AUDIENCE_CLIENTS.sub(" ", name_text)
    head_client = bool((pkg_tokens | _tokens(name_no_aud)) & {"client", "clients"}) or bool(_MCP_CLIENT_PHRASE.search(name_no_aud))
    has_pos_host, has_neg_host = _host_clause_flags(desc_role)
    has_client_desc = bool(_MCP_CONSUMER_CLAUSE.search(desc_text)) or bool(_MCP_CLIENT_PHRASE.search(desc_text)) or has_neg_host
    has_mcp = ("mcp" in text_tokens or "model context protocol" in desc_role_lower
               or "model context protocol" in name_lower or bool((pkg_raw | name_raw) & _COMPOUND_WORDS))
    has_mcp_host = has_mcp and has_pos_host
    has_host_role = has_mcp_host or (head_server and has_mcp and not head_client and not has_client_desc)
    is_client = (head_client or bool(url_tokens & {"client", "clients"}) or has_client_desc)
    if is_client and not has_host_role: return None
    ident = _addon_identity(module, display, url_text)
    if bool(pkg_raw & _COMPOUND_WORDS) or ("mcp" in pkg_tokens and ("blender" in pkg_tokens or bool(pkg_tokens & _MCP_SERVER_TOKENS))):
        return DetectedAddon(module=module, name=display, is_extension=is_ext, reason="module", identity=ident)
    if (bool(name_raw & _COMPOUND_WORDS) or "model context protocol" in name_lower
            or ("mcp" in name_tokens and ("blender" in name_tokens or bool(name_tokens & _MCP_SERVER_TOKENS)))):
        return DetectedAddon(module=module, name=display, is_extension=is_ext, reason="name", identity=ident)
    if has_mcp_host: return DetectedAddon(module=module, name=display, is_extension=is_ext, reason="description", identity=ident)
    if url_text and _URL_MATCH.search(url_text): return DetectedAddon(module=module, name=display, is_extension=is_ext, reason="url", identity=ident)
    return None


def dismissed_path(state_directory): return Path(state_directory) / "mcp" / DISMISSED_FILENAME

def _load_dismissed_list(state_directory):
    if not state_directory: return []
    try: raw = json.loads(read_regular(dismissed_path(state_directory)))
    except (OSError, ValueError, RecursionError): return []
    items = raw.get("dismissed") if isinstance(raw, dict) else None
    return list(dict.fromkeys(item for item in items if isinstance(item, str) and item.strip()))[:MAX_DISMISSED] if isinstance(items, list) else []

def load_dismissed(state_directory): return frozenset(_load_dismissed_list(state_directory))

def save_dismissed(state_directory, modules):
    """Merge ``modules`` into ``dismissed_third_party.json`` atomically (newest first) and update cache."""
    key = str(state_directory) if state_directory else None
    cached = _dismissed_cache["modules"] if _dismissed_cache["key"] == key else frozenset()
    incoming = sorted({m for m in modules if isinstance(m, str) and m.strip()})
    merged = list(dict.fromkeys([*incoming, *_load_dismissed_list(state_directory), *sorted(cached)]))[:MAX_DISMISSED]
    result = cached | frozenset(incoming) | frozenset(merged)
    if not state_directory: _dismissed_cache.update(key=None, modules=result); return result
    path = dismissed_path(state_directory)
    if path.parent.is_symlink() or path.is_symlink(): raise OSError("refusing symlinked dismissal path")
    owned_paths.require_writable(path.parent).mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink(): raise OSError("refusing symlinked dismissal directory")
    external_clients._make_private(path.parent)
    temporary = path.with_name("." + DISMISSED_FILENAME + "." + uuid.uuid4().hex + ".tmp")
    external_clients._write_new(temporary, "utf-8", lambda h: json.dump({"version": 1, "dismissed": merged}, h, ensure_ascii=False, indent=2), path)
    _dismissed_cache.update(key=key, modules=result)
    return result

def cached_dismissed(state_directory):
    """Cached dismissed add-on ids for ``state_directory`` (reads disk once per state directory)."""
    key = str(state_directory) if state_directory else None
    if key is None: return _dismissed_cache["modules"]
    if _dismissed_cache["key"] != key: _dismissed_cache.update(key=key, modules=load_dismissed(state_directory))
    return _dismissed_cache["modules"]

def dismiss(state_directory, modules):
    """Persist one-time dismissal for ``modules``; falls back to in-memory dismissal if disk is read-only."""
    incoming = frozenset(m for m in modules if isinstance(m, str) and m.strip())
    if not incoming: return cached_dismissed(state_directory)
    try: return save_dismissed(state_directory, incoming)
    except grant_guard.Refused: raise
    except OSError as error:
        print("Angelo: could not save dismissed third-party MCP notice:", error)
        key = str(state_directory) if state_directory else None
        merged = (_dismissed_cache["modules"] if _dismissed_cache["key"] == key else frozenset()) | incoming
        _dismissed_cache.update(key=key, modules=merged)
        return merged

def enabled_modules():
    """Fast in-memory tuple of enabled add-on module names from Blender preferences; ``()`` outside Blender."""
    bpy = sys.modules.get("bpy")
    try:
        addons = getattr(getattr(getattr(bpy, "context", None), "preferences", None), "addons", None)
        return tuple(m for entry in addons if type(m := getattr(entry, "module", None)) is str and m) if addons is not None else ()
    except Exception: return ()  # noqa: BLE001 - restricted context during startup/registration.

def _module_dict(mod):
    """Read a module's ``__dict__`` directly without invoking any custom ``__getattr__`` hooks."""
    try: raw = object.__getattribute__(mod, "__dict__") if mod is not None else None
    except AttributeError: return None
    return raw if type(raw) is dict else None

def is_loaded(module):
    """O(1) in-memory loaded check matching ``addon_utils.check(module)[1]`` without RNA scans or ``__getattr__``."""
    ns = _module_dict(sys.modules.get(module)) if type(module) is str and module else None
    return bool(ns is not None and ns.get("__addon_enabled__") is True)

def _inside_roots(path, roots):
    try: resolved = Path(path).resolve()
    except OSError: return False
    return any(resolved == root or root in resolved.parents for root in roots)


def _loaded_module_path(module):
    """Source path of loaded ``module`` from ``__dict__`` (zero ``__getattr__`` hooks), or ``""``."""
    ns = _module_dict(sys.modules.get(module)) if type(module) is str and module else None
    if ns is None: return ""
    if type(ns.get("__file__")) is str and ns["__file__"]: return ns["__file__"]
    mod_path = ns.get("__path__")
    return next((p for p in mod_path if type(p) is str and p), "") if type(mod_path) in (list, tuple) else ""


def _shipped_predicate():
    """True only for add-ons shipped with Angelo (loaded out-of-path add-ons are never defaulted to shipped)."""
    bpy = sys.modules.get("bpy")
    if bpy is not None:
        try:
            import addon_utils, angelo_safe_start
            safe_shipped = angelo_safe_start.shipped_here(bpy)
            roots = [Path(p).resolve() for p in (bpy.utils.system_resource('SCRIPTS'),
                                                 bpy.utils.system_resource('EXTENSIONS')) if p]
            hidden = getattr(addon_utils, "_addons_hidden_core", frozenset())

            def shipped(module):
                if module == OWN or module.startswith(OWN + ".") or module in hidden: return True
                if module.startswith("bl_ext."): return bool(safe_shipped(module))
                if (loaded_path := _loaded_module_path(module)): return _inside_roots(loaded_path, roots)
                if is_loaded(module):
                    for folder in addon_utils.paths():
                        for candidate in (Path(folder) / module / "__init__.py", Path(folder) / (module + ".py")):
                            if candidate.is_file(): return _inside_roots(candidate, roots)
                    return False
                return bool(safe_shipped(module))

            return shipped
        except Exception:  # noqa: BLE001 - fallback when angelo_safe_start or bpy resources are unavailable.
            pass
    return lambda module: module == OWN or module.startswith(OWN + ".")


def _loaded_addon_modules(*, force=False):
    """Loaded add-on modules (covers preferences, CLI ``--addons``, and session-only ``addon_utils.enable``)."""
    now, cur_len = time.monotonic(), len(sys.modules)
    if (not force and _cache["loaded"] is not None and _cache["sys_len"] == cur_len
            and now - _cache["scan_at"] < _LOADED_SCAN_INTERVAL):
        return _cache["loaded"]
    result = tuple(name for name, mod in tuple(sys.modules.items())
                   if type(name) is str and name and (ns := _module_dict(mod)) is not None
                   and ns.get("__addon_enabled__") is True)
    _cache.update(loaded=result, sys_len=cur_len, scan_at=now)
    return result


def _raw_active_modules(*, refresh_persistent=False):
    """Purely in-memory tuple of active loaded add-on modules (deduped by module object, preferring prefs/__name__)."""
    prefs, loaded = enabled_modules(), _loaded_addon_modules(force=refresh_persistent)
    if not prefs and not loaded: return ()
    canonical = [n for name in loaded if (ns := _module_dict(sys.modules.get(name))) is not None
                 and type(n := ns.get("__name__")) is str and sys.modules.get(n) is sys.modules.get(name)]
    out, seen_ids = [], set()
    for mod in dict.fromkeys((*prefs, *canonical, *loaded)):
        if is_loaded(mod) and (obj_id := id(sys.modules.get(mod))) not in seen_ids:
            seen_ids.add(obj_id); out.append(mod)
    return tuple(out)


def _fp_str(val): return val if type(val) is str else id(val)
def _fp_time(val): return val if (type(val) is int or (type(val) is float and math.isfinite(val))) else id(val)


def module_fingerprint(module):
    """Pre-hashed plain-``str`` identity for one loaded module (exact primitives only; zero ``__repr__``/``__getattr__``)."""
    if type(module) is not str or not module: return ""
    obj = sys.modules.get(module)
    ns = _module_dict(obj)
    au = sys.modules.get("addon_utils")
    fakes = getattr(au, "addons_fake_modules", None) if au is not None else None
    seq = getattr(au, "_enable_seq", None) if au is not None else None
    gen = dict.get(seq, module) if type(seq) is dict else None
    fake = dict.get(fakes, module) if type(fakes) is dict else None
    fns = _module_dict(fake)
    raw = (module, id(obj), gen if type(gen) is int else None, _fp_str(ns.get("__file__")) if ns else None,
           _fp_time(ns.get("__time__")) if ns else None, id(ns.get("bl_info")) if ns else None,
           id(ns.get("register")) if ns else None, id(ns.get("unregister")) if ns else None, id(fake),
           _fp_time(fns.get("__time__")) if fns else None, _fp_str(fns.get("__file_manifest__")) if fns else None,
           id(fns.get("bl_info")) if fns else None)
    return grant_guard.value_digest(raw)


def cached_fingerprint(module):
    """Cached pre-hashed ``str`` identity observed when ``cached_detected()`` was built (zero module access)."""
    active = _cache["active"]
    if type(module) is not str or not module or type(active) is not tuple: return None
    return next((e[1] for e in active if type(e) is tuple and len(e) == 2
                 and type(e[0]) is str and e[0] == module and type(e[1]) is str), None)


def _active_fingerprint(modules):
    """In-memory ``((module, sha256), ...)`` fingerprint so reloading/replacing an add-on invalidates caches safely."""
    return tuple((mod, module_fingerprint(mod)) for mod in modules)


def active_modules(*, refresh_persistent=False):
    """Tuple of non-shipped add-on modules that are active and loaded now."""
    raw = _raw_active_modules(refresh_persistent=refresh_persistent)
    if not raw: return ()
    shipped = _shipped_predicate()
    return tuple(mod for mod in raw if not shipped(mod))


def _str_field(info, key): return value if isinstance(value := info.get(key), str) else ""
def _has_metadata(info): return isinstance(info, dict) and any(_str_field(info, k) for k in ("name", "description", "doc_url", "tracker_url", "website"))


def _fake_matches_loaded(loaded_path, fake_ns):
    """True when ``fake_ns`` matches ``loaded_path``'s provenance (or when loaded provenance is unavailable)."""
    if not loaded_path or fake_ns is None: return True
    ff, fm = fake_ns.get("__file__"), fake_ns.get("__file_manifest__")
    fake_path = ff if (type(ff) is str and ff) else (fm if type(fm) is str else "")
    if not fake_path: return True
    try: lp, fp = Path(loaded_path).resolve(), Path(fake_path).resolve()
    except OSError: return False
    return (lp == fp or lp == fp.parent
            or (lp.parent == fp.parent and (fp.name == "blender_manifest.toml" or lp.name == "__init__.py" or fp.name == "__init__.py")))


def _extension_manifest(module, loaded, fake_modules):
    """Read an active Blender 5.3 extension's ``blender_manifest.toml`` (prefers loaded module over stale fake cache)."""
    if not module.startswith("bl_ext."): return {}
    if (loaded_path := _loaded_module_path(module)):
        lp = Path(loaded_path)
        path = (lp / "blender_manifest.toml") if lp.is_dir() else (lp.parent / "blender_manifest.toml")
    else:
        fake_ns = _module_dict(dict.get(fake_modules, module) if type(fake_modules) is dict else None)
        manifest = fake_ns.get("__file_manifest__") if fake_ns is not None else None
        if type(manifest) is not str or not manifest: return {}
        path = Path(manifest)
    try: data = tomllib.loads(read_regular(path))
    except (OSError, ValueError, RecursionError): return {}
    if not isinstance(data, dict): return {}
    return {dst: data[src] for src, dst in (("name", "name"), ("tagline", "description"), ("website", "website"),
                                            ("doc_url", "doc_url"), ("tracker_url", "tracker_url"))
            if isinstance(data.get(src), str) and data[src]}


def _metadata_for(module, fake_modules):
    """Best-effort metadata for active ``module`` without scanning disabled add-ons or trusting stale fake entries."""
    loaded = sys.modules.get(module)
    ns = _module_dict(loaded)
    info = dict(ns["bl_info"]) if ns is not None and _has_metadata(ns.get("bl_info")) else {}
    if module.startswith("bl_ext."):
        for key, value in _extension_manifest(module, loaded, fake_modules).items():
            if not _str_field(info, key): info[key] = value
    loaded_path = _loaded_module_path(module)
    fake = dict.get(fake_modules, module) if type(fake_modules) is dict else None
    fake_ns = _module_dict(fake)
    fake_ok = fake is not None and _fake_matches_loaded(loaded_path, fake_ns)
    if not info and fake_ok and fake_ns is not None and _has_metadata(fake_ns.get("bl_info")): info = dict(fake_ns["bl_info"])
    return info

def detect_live(active=None):
    """Inspect ``active`` add-ons off ``draw()`` and outside C grant scopes; return sorted ``DetectedAddon`` records."""
    modules = active_modules(refresh_persistent=True) if active is None else tuple(active)
    if not modules: return ()
    shipped = _shipped_predicate()
    candidates = [module for module in dict.fromkeys(modules) if not shipped(module)]
    if not candidates: return ()
    try:
        import addon_utils
        # Read existing cache directly: never call addon_utils.modules(refresh=False) (scans all installed add-ons).
        fake_modules = getattr(addon_utils, "addons_fake_modules", None) or {}
    except Exception: fake_modules = {}  # noqa: BLE001
    found = []
    for module in candidates:
        info = _metadata_for(module, fake_modules)
        urls = " ".join(_str_field(info, field) for field in ("doc_url", "tracker_url", "website")).strip()
        if (detected := classify_addon(module, name=_str_field(info, "name"),
                                       description=_str_field(info, "description"), url=urls, is_shipped=False)) is not None:
            found.append(detected)
    found.sort(key=lambda item: (item.name.casefold(), item.module))
    return tuple(found)

def cached_detected(): return _cache["detected"]

def refresh(active=None, *, force=False):
    """Refresh cached detected add-ons only when the active/loaded fingerprint changes (zero disk I/O on idle)."""
    current = _raw_active_modules(refresh_persistent=force) if active is None else tuple(active)
    fingerprint = _active_fingerprint(current) if active is None else current
    if not force and _cache["active"] == fingerprint: return _cache["detected"]
    detected = detect_live(current)
    _cache.update(active=_active_fingerprint(current) if active is None else current, detected=detected)
    return detected

def unseen_detected(state_directory):
    """Currently detected third-party MCP add-ons whose one-time warning has not been dismissed yet."""
    if not _cache["detected"]: return ()
    dismissed = cached_dismissed(state_directory)
    return tuple(item for item in _cache["detected"] if dismiss_key(item) not in dismissed and item.module not in dismissed)

def save_preferences_if_auto(context=None):
    """Persist Blender preferences only when Auto-Save is enabled and not suppressed by a factory-settings session."""
    bpy = sys.modules.get("bpy")
    if bpy is None or getattr(getattr(bpy, "app", None), "use_userpref_skip_save_on_exit", False): return
    prefs = getattr(context, "preferences", None) if context is not None else getattr(bpy.context, "preferences", None)
    if prefs is not None and getattr(prefs, "use_preferences_save", False):
        try: bpy.ops.wm.save_userpref()
        except Exception as error: print("Angelo: could not save preferences:", error, file=sys.stderr)  # noqa: BLE001

def disable_addon(module, *, save=False):
    """Disable an active third-party Blender MCP add-on cleanly outside any C consent scope (never deletes files)."""
    if not module or module == OWN or module.startswith(OWN + "."): return DisableResult(ok=False, error="protected")
    from . import grant_authority
    if grant_authority.available() and grant_authority.GUARD.granting():
        raise PermissionError("Refusing to run third-party add-on unregister inside a consent scope.")
    if module not in active_modules(refresh_persistent=True):
        refresh(force=True); return DisableResult(ok=True, already_disabled=True)
    import addon_utils, bpy
    errors = []
    def on_error(exc): errors.append(exc); traceback.print_exception(type(exc), exc, exc.__traceback__)
    try: addon_utils.disable(module, default_set=True, handle_error=on_error); bpy.context.preferences.is_dirty = True
    finally: refresh(force=True)
    still_active = is_loaded(module) or module in enabled_modules()
    if errors or still_active:
        return DisableResult(ok=False, error=str(errors[0]) if errors else "add-on remained loaded", still_active=still_active)
    if save: save_preferences_if_auto()
    return DisableResult(ok=True)

save_dismissed = grant_guard.entry(save_dismissed)
dismiss = grant_guard.entry(dismiss)
disable_addon = grant_guard.entry(disable_addon)

def reset_cache():
    """Clear in-memory caches (for add-on reload and unit tests)."""
    _cache.update(active=None, detected=(), loaded=None, sys_len=-1, scan_at=0.0)
    _dismissed_cache.update(key=None, modules=frozenset())
