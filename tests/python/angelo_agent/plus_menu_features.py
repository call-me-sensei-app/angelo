# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every + menu feature the add-on's modules register, read from their source, for host tests without Blender.

A module registers its feature at its ``register`` (which needs Blender); this reads the same ``Feature(...)`` call:
its id, title and description (``n_`` text, directly or through a module constant), order, section, placement and
whether it is a group, so a host test lays out the menu people get, not a stand-in. ``chat_destinations``' own
features are registered when it is imported.
"""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import chat_destinations as cd  # noqa: E402


def _text(node, constants):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "n_" and isinstance(node.args[0], ast.Constant):
        return node.args[0].value
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.Attribute):
        if node.attr == "bl_idname":
            return "angelo.feature"
        owner = getattr(node.value, "id", "")
        if owner and owner not in ("cd", "chat_destinations") and (ADDON / (owner + ".py")).exists():
            return _module_constants(owner).get(node.attr)   # decal_tool.TITLE: a sibling module's constant.
        return getattr(cd, node.attr, None)
    return None


def _opens(node, constants):
    """A declared ``opens=`` value: its text, or a tuple of texts (a state-dependent first surface); None when the
    value is not written that way (an expression read at run time)."""
    if isinstance(node, ast.Tuple):
        values = tuple(_text(item, constants) for item in node.elts)
        return values if values and all(isinstance(value, str) for value in values) else None
    value = _text(node, constants)
    return value if isinstance(value, str) else None


_MODULE_CONSTANTS = {}


def _module_constants(module):
    """The text constants of add-on module ``module``: its own assignments only, read again when its file changes."""
    source = ADDON / (module + ".py")
    if not source.exists():
        return {}
    key = _stat_key(source)
    if _MODULE_CONSTANTS.get(module, (None,))[0] != key:
        _MODULE_CONSTANTS[module] = (key, _constants(_tree(source), follow=False))
    return _MODULE_CONSTANTS[module][1]


def _constants(tree, follow=True):
    """Module-level text constants and, with ``follow``, those imported by name from another add-on module
    (``from .skeleton_menu import GLYPH``; one level, so the reader stays linear in the add-on's size)."""
    found = {}
    for node in tree.body:
        if follow and isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            theirs = _module_constants(node.module)
            for alias in node.names:
                if alias.name in theirs:
                    found[alias.asname or alias.name] = theirs[alias.name]
            continue
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = _text(node.value, found)
            if isinstance(value, str):
                found[node.targets[0].id] = value
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Tuple)
              and isinstance(node.value, ast.Tuple) and len(node.targets[0].elts) == len(node.value.elts)):
            for target, item in zip(node.targets[0].elts, node.value.elts):   # TURN_ON, TURN_ON_WHY = n_(..), n_(..)
                value = _text(item, found)
                if isinstance(target, ast.Name) and isinstance(value, str):
                    found[target.id] = value
    return found


_TREES = {}


def _stat_key(path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def _tree(path):
    """``path``'s syntax tree, parsed once per run while its file stays the same (the add-on's ~1,000 modules take
    seconds to parse); a file rewritten since (a fixture's) is parsed again, and only its newest tree is kept."""
    key = _stat_key(path)
    if _TREES.get(str(path), (None,))[0] != key:
        _TREES[str(path)] = (key, ast.parse(path.read_text(encoding="utf-8")))
    return _TREES[str(path)][1]


def shipped_features(strict=False, folder=None):
    """``chat_destinations.Feature`` for every feature a module other than ``chat_destinations`` constructs. With
    ``strict``, an id, a positional title or a section this reader cannot read raises instead of standing in the
    feature's id or nothing (or skipping the call); a title given only by keyword still stands in the id."""
    features = []
    for path in sorted((folder or ADDON).glob("*.py")):
        if path.stem == "chat_destinations":
            continue
        tree = _tree(path)
        constants = _constants(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "Feature"):
                continue
            if not (node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                if strict:
                    raise ValueError("%s:%d: a + menu feature whose id is not written as text" % (path.stem, node.lineno))
                continue
            values = [_text(argument, constants) for argument in node.args[:3]] + ["", ""]
            keywords = {keyword.arg: keyword.value for keyword in node.keywords}

            def get(name, default=None):
                return _text(keywords[name], constants) if name in keywords else default
            group = "children" in keywords
            if strict and (not isinstance(values[1], str) or ("section" in keywords and not get("section"))):
                raise ValueError("%s: cannot read the title or section of + menu feature %r"
                                 % (path.stem, values[0]))
            opens = _opens(keywords["opens"], constants) if "opens" in keywords else ""
            if strict and (group or opens) and not cd.valid_opens(opens or "", group=group):
                raise ValueError("%s: + menu feature %r declares opens=%r, not one of %s (or a tuple of them; a group "
                                 "none)" % (path.stem, values[0], opens, "/".join(cd.OPENS)))
            if strict and not group and not opens:
                raise ValueError("%s: + menu row %r declares no opens= (%s)"
                                 % (path.stem, values[0], "/".join(cd.OPENS)))
            features.append(cd.Feature(
                values[0], values[1] or values[0], values[2] or "",
                # A glyph this reader cannot resolve is named as written, never taken for the placeholder.
                glyph=(get("glyph") or "?" + ast.unparse(keywords["glyph"])) if "glyph" in keywords else "dot",
                order=get("order", 100), section=get("section", "") or "", placement=get("placement", "grid"),
                children=(lambda chosen, fit, worker=False: []) if group else None,
                action="" if group else (get("action") or ""),   # A feature-owned action (attach, choose, ...).
                operator="" if group or get("action") else (get("operator") or "angelo.feature"),
                lead_only=bool(get("lead_only", False)), owner=path.stem, opens="" if group else (opens or "")))
    return features


LEAF_ARGUMENTS = ("feature_id", "row_id", "title", "subtitle", "glyph", "operator", "properties", "translate", "opens")


def _opens_from_rows(tree, constants, module, strict):
    """The declaration a row reads from its own dict (render_engines: ``row["opens"]``): "from its rows". With
    ``strict``, every dict the module builds with an ``"operator"`` key must hold an ``"opens"`` key whose value is a
    readable, non-empty declaration (each branch of a conditional), or a row would raise or go undeclared."""
    if not strict:
        return "from its rows"
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = {key.value: value for key, value in zip(node.keys, node.values) if isinstance(key, ast.Constant)}
        if "operator" not in keys:
            continue
        value = keys.get("opens")
        branches = [value.body, value.orelse] if isinstance(value, ast.IfExp) else [value]
        for branch in branches:
            declared = _opens(branch, constants) if branch is not None else None
            if not (declared and cd.valid_opens(declared)):
                raise ValueError("%s:%d: a row (operator %s) declares no valid opens"
                                 % (module, node.lineno, ast.unparse(keys["operator"])))
    return "from its rows"


def _opens_by_key(tree, name, constants, module, line, strict):
    """The declaration a row reads from module-level dict ``name`` by key (render_engines.ROW_OPENS[operator]): the
    value "from its map". With ``strict``, every value must be a valid declaration and every row operator the module
    writes in a dict (``"operator": "..."``) must be a key, or a row would raise at run time."""
    if not strict:
        return "from its map"
    table = next((node.value for node in tree.body if isinstance(node, ast.Assign) and len(node.targets) == 1
                  and getattr(node.targets[0], "id", "") == name and isinstance(node.value, ast.Dict)), None)
    if table is None:
        raise ValueError("%s:%d: opens= reads %s, which is no module-level dict" % (module, line, name))
    keys = {_text(key, constants) for key in table.keys}
    for value in table.values:
        declared = _opens(value, constants)
        if not (declared and cd.valid_opens(declared)):   # Readable and not empty: "" is no declaration here.
            raise ValueError("%s: %s holds %s, not a valid opens" % (module, name, ast.unparse(value)))
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (isinstance(key, ast.Constant) and key.value == "operator" and isinstance(value, ast.Constant)
                        and value.value not in keys):
                    raise ValueError("%s:%d: a row's operator %r has no entry in %s"
                                     % (module, value.lineno, value.value, name))
    return "from its map"


def _leaf_names(tree, own):
    """(the names that call chat_destinations.leaf directly, the names of chat_destinations itself) in a module."""
    names, modules = ({"leaf"} if own else set()), {"chat_destinations"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == "chat_destinations":
            names.update(alias.asname or alias.name for alias in node.names if alias.name == "leaf")
        elif isinstance(node, ast.ImportFrom) and node.level >= 1 and not node.module:
            modules.update(alias.asname or alias.name for alias in node.names if alias.name == "chat_destinations")
    return names, modules


def group_rows(strict=False, folder=None):
    """``{group feature id: {row title: {opens, ...}}}`` for every ``leaf(feature_id, row_id, title, ..., opens=)`` call
    an add-on module makes, each call's own declaration (a set: rows of one title from several calls or states keep
    every declaration). A row whose title is read at run time (a template's, a flow's) is keyed
    ``("call", <its row id as written>)``, one key per call, for ``runtime_rows``. With ``strict``, every call is
    checked before any is combined: one that declares no valid ``opens=`` raises, naming its file and line."""
    rows = {}
    for path in sorted((folder or ADDON).glob("*.py")):
        tree = _tree(path)
        constants = _constants(tree)
        if path.stem == "chat_destinations":
            constants = dict(constants, **_module_constants("chat_destinations"))
        names, modules = _leaf_names(tree, path.stem == "chat_destinations")
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and (
                    (isinstance(node.func, ast.Name) and node.func.id in names)
                    or (isinstance(node.func, ast.Attribute) and node.func.attr == "leaf"
                        and getattr(node.func.value, "id", "") in modules))):
                continue   # Only chat_destinations.leaf: another module's own leaf() is not a + menu row.
            arguments = dict(zip(LEAF_ARGUMENTS, node.args))
            arguments.update((keyword.arg, keyword.value) for keyword in node.keywords if keyword.arg)
            group = arguments.get("feature_id")
            if not (isinstance(group, ast.Constant) and isinstance(group.value, str) and "title" in arguments):
                if strict:
                    raise ValueError("%s:%d: a + menu row whose group id or title is not written as text"
                                     % (path.stem, node.lineno))
                continue
            written = arguments.get("opens")
            opens = _opens(written, constants) if written is not None else ""
            if (isinstance(written, ast.Subscript) and isinstance(written.slice, ast.Constant)
                    and written.slice.value == "opens"):
                opens = _opens_from_rows(tree, constants, path.stem, strict)   # row["opens"]: each row declares it.
            elif isinstance(written, ast.Subscript) and isinstance(written.value, ast.Name):
                opens = _opens_by_key(tree, written.value.id, constants, path.stem, node.lineno, strict)
            elif strict and not (opens and cd.valid_opens(opens)):
                raise ValueError("%s:%d: + menu row of %r declares no valid opens= (%s, or a tuple of them)"
                                 % (path.stem, node.lineno, group.value, "/".join(cd.OPENS)))
            titles = [_text(arguments["title"], constants)]
            if isinstance(arguments["title"], ast.Subscript) and isinstance(arguments["title"].value, ast.Name):
                # INSTALL_ROW[engine]: each value of a module-level dict; entry["title"]: read at run time.
                titles = _dict_values(tree, arguments["title"].value.id, constants) or [None]
            row_id = ast.unparse(arguments["row_id"]) if "row_id" in arguments else ""
            for title in titles:
                key = title if isinstance(title, str) else ("call", row_id)
                rows.setdefault(group.value, {}).setdefault(key, set()).add(opens)
    return rows


def _dict_values(tree, name, constants):
    """The texts of module-level dict literal ``name``'s values (a row title chosen by key at run time)."""
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and getattr(node.targets[0], "id", "") == name
                and isinstance(node.value, ast.Dict)):
            return [_text(value, constants) for value in node.value.values]
    return []


def runtime_rows():
    """``{group feature id: {row title: {opens, ...}}}`` for rows built at run time from text the product states,
    through the product's own builders: Connect / connected rows for each external app in each state
    (``chat_destinations._app_row``; each state's own declaration kept), the Generation Flows templates
    (``flow_templates.listing``, with the declaration of the call that builds them: row id ``TEMPLATE_ROW + ...``) and
    the bundled base meshes (``chosen_tools.base_mesh_rows`` with no fit target: their names only). A person's own
    flows and assets are their data, and stay out; scene-dependent rows are not read: the Render Engine rows
    (``render_engines`` reads the scene) and the base meshes' "Match the size of {name}" toggle."""
    from angelo_agent import chosen_tools, flow_templates
    templates = next(opens for key, opens in group_rows(strict=True).get("flows", {}).items()
                     if isinstance(key, tuple) and key[1].startswith("TEMPLATE_ROW"))
    rows = {"flows": {entry["title"]: set(templates) for entry in flow_templates.listing()},
            "base_mesh": {}}
    for row in chosen_tools.base_mesh_rows():
        if isinstance(row["label"], str):
            rows["base_mesh"].setdefault(row["label"], set()).add(row.get("opens", ""))
    for app in cd.CONNECTED_APPS:
        for state in ("connected", "found", "missing"):
            row = cd._app_row(app, state, None)
            template, fields = row["label"] if isinstance(row["label"], tuple) else (row["label"], {})
            rows.setdefault("apps_settings", {}).setdefault(template.format(**fields), set()).add(row.get("opens", ""))
    return rows
