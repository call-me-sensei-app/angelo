# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Is any eval task answered in what the model can read? (benchmark integrity: never game a benchmark, fix the class.)

The model-facing side, found from the tree:
- every string literal of the shipped add-on (``scripts/addons_core/angelo_agent``): guides and their examples, tool
  and property descriptions, rules, messages, suggestions. Docstrings never reach the model and are left out, except a
  registered class's docstring when it has no ``bl_description`` (Blender makes it the RNA description). Pieces
  joined with ``+`` or an f-string are scanned joined too;
- every data file there (.md, .txt, .json, .rst, .toml, .yaml);
- the C++ refusal texts of Angelo's script guard (``source/blender/python/intern/bpy_angelo_guard*.cc``).
NOT covered: the bundled Codex fork's own instructions (built outside this repository) and the providers' system
prompts.

The task side: every set of ``eval_live_tasks.TASK_SETS`` (and ``long`` at its longest) through ``tasks_for``, and
every set an ``eval_*_tasks.py`` beside this file names in ``TASK_SETS`` with its own ``tasks()``; a task is keyed by
(set, id), since one-shot sets share the id "brief". A task's model-visible text is its ``prompt`` and its steer's
``text`` (``MODEL_FIELDS``).

What would answer a task is declared beside it, keyed by (set, id), in module-level dicts of any eval or helper module
(never a ``test_`` module) loaded from beside this file once the tasks are built (``declarations``), never in the task
itself (``task["answer"]`` is a question's graded spec, and the task's digest must not change):
- ``ANSWERS``: {(set, id): tuple of the case's graded literals}, together never in one entry, or a list of such tuples
  (alternative answers: a construction, or the measures it gives). A part is a string or a tuple of alternatives; an
  alternative is a string (dates and times also match restated: "21 June", "5:40 pm"), ``{"near": (lat, lon)}`` (two
  numbers in one entry within ``NEAR`` degrees of it), or a value or vector however it is written
  (``{"value": x, "tol": t}``, ``{"vector": (...), "tol": t, "any_order": True}``: eval_leaks_values). A
  ``task["answer"]`` that is a tuple or list counts the same way; a dict (a question's spec) is never read.
- ``ANSWERS_NONE``: {(set, id): why its grade has no case-specific literal}.
- ``ANSWER_PARAMS``: {(set, id): alternatives of graded operator arguments}; a ``bpy.ops.angelo.*(...)`` call in one
  entry whose keyword arguments hold every one of them answers the case. A call with an object argument (a JSON
  ``request``) is read by that object's keys alone, at any depth (Sky uses the request wholesale and ignores its
  fields); a graded value is a literal, a set (held within the argument's), ``{"min", "max"}`` (a number in range),
  ``{"any": [...]}``, ``{"only": [...]}`` (a set that is exactly these), or ``{"unset": True}`` among the
  alternatives (the operator's default gives it: an argument left out counts, once some other graded argument is
  stated; one stated as no literal, ``roles=role_set``, never does).
  A measure is matched by value (every number, vector and simple constant expression an entry states), never by its
  spelling (coordinator ruling on the review of b84e839c987).
  What the scan leaves (maintainer ruling relayed 11-30, review of b97e5624656: "General technique is OK"): a guide
  may teach a technique common to a type of task (Join as Shapes with the standard ARKit names, a material from an
  image attachment, writing vertex coordinates), which no literal or value scan can tell from a case's answer. What is
  shaped by one case, its object names, its values or its exact sequence of steps, never ships, and the scan
  catches it. The scan also leaves values composed across statements (a primitive made at one size and reshaped by
  a matrix in another, so no single stated value is the graded one): per the same ruling, an agent-facing example's
  numbers never compose to any graded answer, wherever they are split, and authors keep it so (no shipped example
  does today).
``unchecked`` lists the tasks declared in neither ``ANSWERS`` nor ``ANSWERS_NONE``; ``UNDECLARED_FILE`` holds today's,
a list that may only shrink.

Checks (``leaks``):
- a run of ``RUN`` words of a task's text in any entry (its whole text when shorter, down to ``RUN_FLOOR`` words);
- a case's answer parts all together in ONE entry (orchestrator ruling, 11-28): a .py string literal (joined pieces
  included) is one entry; a data file splits into its own entries, a JSON object or list item (its strings together),
  a markdown or reStructuredText paragraph. So a guide teaching a fix in general passes, and only an entry that copies
  the held-out case's specifics fails;
- a ``bpy.ops.angelo.*`` call in one entry holding a case's ``ANSWER_PARAMS``;
- an eval scene's object name (``SCENE_OBJECTS`` of an eval module) quoted in any entry.
"""

import ast
import functools
import importlib
import json
import re
import sys
from pathlib import Path

import eval_leaks_values as values
from eval_leaks_calls import (OBJECT_VIEW, UNKNOWN, calls, operator_json, operator_keywords,  # noqa: F401
                              reads_objects, runs)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
GUARD = ROOT / "source/blender/python/intern"
DATA = {".md", ".txt", ".json", ".rst", ".toml", ".yaml", ".yml"}
RUN = 8          # Words: a prompt's clause copied whole, never a stock phrase two texts share by chance.
RUN_FLOOR = 4    # A shorter text is checked whole down to this many words.
NEAR = 0.05      # Degrees of latitude and longitude that name the same place.
MODEL_FIELDS = ("prompt", "steer.text")
UNDECLARED_FILE = HERE / "eval_leaks_undeclared.json"
# A word: a run of letters and digits in any script, an apostrophe's tail included; in a script written without spaces
# (Chinese, Japanese kana and kanji) each character is one.
_CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_WORD = re.compile(r"[%s]|[^\W_%s]+(?:'[^\W_%s]+)?" % (_CJK, _CJK, _CJK))
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATES = (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
          re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"(?:,?\s+(\d{4}))?", re.I),
          re.compile(r"\b" + _MONTH + r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b", re.I))
_TIMES = (re.compile(r"(?<![\d.\u2212-])(\d{1,2})([:.h])(\d{2})\s*(a\.?m\.?|p\.?m\.?)?(?![\d])", re.I),
          re.compile(r"(?<![\d:.])(\d{1,2})\s*(a\.?m\.?|p\.?m\.?)(?![a-z])", re.I))
_NUMBER = re.compile(r"[-−]?\d+(?:\.\d+)?")


def words(text):
    return _WORD.findall(text.casefold())


# -- the model's side ------------------------------------------------------------------------------------------------
def _joined(node):
    """The text of ``+``-joined literals and f-strings (a placeholder reads as a space), or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else " " for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _joined(node.left), _joined(node.right)
        return None if left is None or right is None else left + right
    return None


def literals(source):
    """A module's string literals, its joined ones too; docstrings left out, except a registered class's with no
    ``bl_description`` (Blender's RNA description then)."""
    tree = ast.parse(source)
    docs, kept = set(), []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(
                    first.value.value, str):
                docs.add(id(first.value))
                names = {t.id for s in node.body if isinstance(s, ast.Assign) for t in s.targets
                         if isinstance(t, ast.Name)} if isinstance(node, ast.ClassDef) else set()
                if "bl_idname" in names and "bl_description" not in names:
                    kept.append(first.value.value)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            kept.append(node.value)
        elif isinstance(node, (ast.JoinedStr, ast.BinOp)):
            text = _joined(node)
            if text is not None and not isinstance(node, ast.Constant):
                kept.append(text)
    return kept


def cxx_literals(source):
    """A C++ file's string literals, adjacent ones joined as the compiler joins them."""
    source = re.sub(r"//[^\n]*|/\*.*?\*/", " ", source, flags=re.S)
    out = []
    for run in re.finditer(r'(?:"(?:[^"\\\n]|\\.)*"\s*)+', source):
        out.append("".join(re.findall(r'"((?:[^"\\\n]|\\.)*)"', run.group(0))).replace('\\"', '"'))
    return out


def _numbers_only(value):
    """A number, or a (nested) list of numbers: a size, a location, a list of points."""
    if isinstance(value, list):
        return bool(value) and all(_numbers_only(item) for item in value)
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def data_entries(text, suffix):
    """A data file's own entries: a JSON object's own strings together (its nested objects and lists are entries of
    their own) and each string item of a list; any other file's paragraphs."""
    if suffix == ".json":
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if data is not None:
            out = []

            def walk(value):
                if isinstance(value, dict):   # Its strings as written and quoted as code quotes a name, its numbers.
                    texts = [item for item in value.values() if isinstance(item, str)]
                    own = texts + [json.dumps(item, ensure_ascii=False) for item in texts] + [
                        json.dumps(item) for item in value.values() if _numbers_only(item)]
                    if own:
                        out.append("\n".join(own))
                    for item in value.values():
                        walk(item) if isinstance(item, (dict, list)) else None
                elif isinstance(value, list):
                    for item in value:
                        out.append(item) if isinstance(item, str) else walk(item)
                elif isinstance(value, str):
                    out.append(value)
            walk(data)
            return out
    return [part for part in re.split(r"\n\s*\n", text) if part.strip()]


def shipped_texts(root=ADDON, guard=GUARD):
    """``{path: [entry, ...]}``: each entry the app can hand the model, by file."""
    texts = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name.upper().startswith(("LICENSE", "COPYING")):
            continue
        name = path.relative_to(ROOT).as_posix()
        if path.suffix == ".py":
            texts[name] = literals(path.read_text(encoding="utf-8"))
        elif path.suffix in DATA:
            texts[name] = data_entries(path.read_text(encoding="utf-8", errors="replace"), path.suffix)
    for path in sorted(guard.glob("bpy_angelo_guard*.cc")):
        if not path.stem.endswith("_test"):
            texts[path.relative_to(ROOT).as_posix()] = cxx_literals(path.read_text(encoding="utf-8"))
    return texts


# -- the tasks' side -------------------------------------------------------------------------------------------------
def eval_modules(here=HERE):
    """Every eval task module in the tree, imported: ``{name: module}``."""
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    return {path.stem: importlib.import_module(path.stem) for path in sorted(here.glob("eval_*_tasks.py"))}


def own_sets(module):
    """The task sets a module names and builds itself, or () for a task builder."""
    if not callable(getattr(module, "tasks", None)):
        return ()
    return tuple(name if isinstance(name, str) else name["name"] for name in getattr(module, "TASK_SETS", ()))


def imported_by_helpers(here=HERE):
    """The modules some non-test helper beside this file imports (how the live sets are built from a builder)."""
    names = set()
    for path in here.glob("*.py"):
        if path.name.startswith("test_"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names |= {(alias.name, path.stem) for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add((node.module, path.stem))
    return {name for name, importer in names if name != importer}


def set_names():
    """Every task set: the live sets (``long`` at its longest) and each eval module's own."""
    import eval_live_tasks as live
    names = list(dict.fromkeys(live.TASK_SETS))
    for module in eval_modules().values():
        names += [name for name in own_sets(module) if name not in names]
    return names


def tasks_of(task_set):
    import eval_live_tasks as live
    if task_set == "long":
        return live.tasks_for("long", live.MAX_LONG_SESSION_TASKS)
    if task_set in live.TASK_SETS:
        return live.tasks_for(task_set)
    module = next(m for m in eval_modules().values() if task_set in own_sets(m))
    return module.tasks(task_set)


def every_task():
    """``({(set, id): task}, unread)``: every task of every set, and the eval modules no set reads."""
    modules = eval_modules()
    tasks = {(name, task["id"]): task for name in set_names() for task in tasks_of(name)}
    used = imported_by_helpers()
    unread = [name for name, module in modules.items() if not own_sets(module) and name not in used]
    return tasks, unread


def model_texts(task):
    """What the person says to the model in a task (``MODEL_FIELDS``)."""
    out = []
    for field in MODEL_FIELDS:
        value = task
        for part in field.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if isinstance(value, str) and value:
            out.append(value)
    return out


def declarations():
    """``{"answers", "nones", "params"}``: every module's ``ANSWERS``, ``ANSWERS_NONE`` and ``ANSWER_PARAMS``, from
    the modules loaded from beside this file (build the tasks first: their builders load them), test modules left
    out."""
    found = {"answers": {}, "nones": {}, "params": {}}
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None) or ""
        if Path(path).parent != HERE or Path(path).stem.startswith("test_"):
            continue   # A test module's own ANSWERS (a stub's replies) declares no task, and which ran first varies.
        for name, key in (("ANSWERS", "answers"), ("ANSWERS_NONE", "nones"), ("ANSWER_PARAMS", "params")):
            found[key].update(getattr(module, name, None) or {})
    return found


def answer_of(key, task, found):
    """A task's declared answers, as a list of alternatives (each a tuple of parts): ``ANSWERS`` (a tuple, or a list of
    tuples), else a tuple or list ``task["answer"]``; [] when none."""
    if key in found["answers"]:
        answer = found["answers"][key]
        return [tuple(each) for each in answer] if isinstance(answer, list) else [tuple(answer)]
    answer = task.get("answer")
    return [tuple(answer)] if isinstance(answer, (tuple, list)) and answer else []


def unchecked(tasks=None, found=None):
    """``[(set, id)]`` of the tasks declared in neither ``ANSWERS`` (or a tuple answer) nor ``ANSWERS_NONE``."""
    if tasks is None:
        tasks = every_task()[0]
    found = found or declarations()
    return sorted(key for key, task in tasks.items() if not answer_of(key, task, found) and key not in found["nones"])


def undeclared_allowed():
    return {tuple(entry) for entry in json.loads(UNDECLARED_FILE.read_text(encoding="utf-8"))}


def scene_objects(modules=None):
    """Every name an eval scene declares (``SCENE_OBJECTS`` of the eval modules loaded from beside this file)."""
    names = []
    for module in list(sys.modules.values()) if modules is None else modules:
        path = getattr(module, "__file__", None) or ""
        if Path(path).parent == HERE and Path(path).stem.startswith("eval_") and hasattr(module, "SCENE_OBJECTS"):
            names += list(module.SCENE_OBJECTS)
    return sorted(set(names))


# -- matching --------------------------------------------------------------------------------------------------------
def _day(day, month, year=None):
    return ("%s-%02d-%02d" % (year, month, day)) if year else "--%02d-%02d" % (month, day)


@functools.lru_cache(maxsize=None)
def dates(text):
    """Every date ``text`` states, as ``YYYY-MM-DD`` and, for one without a year, ``--MM-DD``."""
    out = set()
    for year, month, day in _DATES[0].findall(text):
        out |= {_day(int(day), int(month), year), _day(int(day), int(month))}
    for pattern, order in ((_DATES[1], (0, 1, 2)), (_DATES[2], (1, 0, 2))):
        for found in pattern.findall(text):
            day, month, year = (found[i] for i in order)
            month = next((i + 1 for i, m in enumerate(_MONTHS) if m.startswith(month.casefold().rstrip("."))), None)
            if month and 1 <= int(day) <= 31:
                out.add(_day(int(day), month))
                if year:
                    out.add(_day(int(day), month, year))
    return out


@functools.lru_cache(maxsize=None)
def times(text):
    """Every clock time ``text`` states, as ``HH:MM``."""
    out = set()
    for hour, mark, minute, half in _TIMES[0].findall(text):
        if mark != ":" and len(hour) < 2 and not half:
            continue   # "1.29" is a number; "07.15", "7.15 pm" and "7h15" are times.
        hour, half = int(hour), half.casefold().replace(".", "")
        hour = hour % 12 + (12 if half == "pm" else 0) if half else hour
        if hour < 24 and int(minute) < 60:
            out.add("%02d:%s" % (hour, minute))
    for hour, half in _TIMES[1].findall(text):
        hour = int(hour) % 12 + (12 if half.casefold().replace(".", "") == "pm" else 0)
        out.add("%02d:00" % hour)
    return out


def _part_in(part, entry):
    """Whether one answer part (a string, ``{"near": ...}`` or a tuple of alternatives) is stated in ``entry``."""
    if isinstance(part, tuple):
        return any(_part_in(alternative, entry) for alternative in part)
    if isinstance(part, dict) and ("value" in part or "vector" in part):
        return values.stated(part, entry)   # A measure however it is spelled (eval_leaks_values).
    if isinstance(part, dict):
        lat, lon = part["near"]
        numbers = [float(n.replace("\u2212", "-")) for n in _NUMBER.findall(entry)]
        return any(abs(a - lat) <= NEAR for a in numbers) and any(abs(b - lon) <= NEAR for b in numbers)
    if part.casefold() in entry.casefold():
        return True
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", part):
        return part in dates(entry) or "--" + part[5:] in dates(entry)
    if re.fullmatch(r"\d{2}:\d{2}", part):
        return part in times(entry)
    return False


def normal(value):
    """An argument's value compared as the case's: text casefolded (a date or time as stated), a collection as a
    frozenset, a number rounded."""
    if isinstance(value, str):
        found = times(value) if re.fullmatch(r"\s*\d{1,2}[:.h]\d{2}\s*(?:[ap]\.?m\.?)?\s*", value, re.I) else ()
        return next(iter(found)) if found else value.strip().casefold()
    if isinstance(value, (set, frozenset, list, tuple)):
        return frozenset(normal(v) for v in value)
    if isinstance(value, dict):   # Any shape a call can give compares, never stops the scan.
        return frozenset((normal(k), normal(v)) for k, v in value.items())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return round(float(value), 2)
        except OverflowError:   # An int too big for a float: compared as itself (equal to no graded value).
            return value
    return value


def _matches(have, want):
    """One graded argument: a value (as ``normal`` compares it), a set (held within the argument's), ``{"min",
    "max"}`` (a number in that range, as stored when ``"stored"`` names the property's type) or ``{"any": [...]}``
    (any of those)."""
    if have is UNKNOWN:
        return False
    if isinstance(want, dict) and "any" in want:
        return any(_matches(have, alternative) for alternative in want["any"])
    if isinstance(want, dict) and "unset" in want:
        return False   # Only an argument left out is unset.
    if isinstance(want, dict) and "only" in want:   # A set that is exactly these (a lone role).
        return normal(have) == normal(set(want["only"]))
    if isinstance(want, dict) and "with_more" in want:   # These and at least one more (a role among others).
        have, need = normal(have), normal(set(want["with_more"]))
        return isinstance(have, frozenset) and need < have
    if isinstance(want, dict):   # A range (eval_leaks_values.in_range: as given, as stored, as RNA holds it).
        return values.in_range(have, want)
    have, want = normal(have), normal(want)
    if isinstance(want, frozenset):
        return isinstance(have, frozenset) and want <= have
    return have == want


def _unset_ok(want):
    """The operator's default gives this graded value: an argument left out holds it."""
    return isinstance(want, dict) and bool(want.get("unset") or any(_unset_ok(a) for a in want.get("any", ())))


def _safe_holds(arguments, params):
    """``_holds``; one call no comparison can read (a value nested past Python's recursion limit) holds nothing,
    never stopping the scan before the entries after it."""
    try:
        return _holds(arguments, params)
    except Exception:   # noqa: BLE001  The scan's continuity is the contract (eval_leaks_calls.calls).
        return False


def _holds(arguments, params):
    """Every graded argument stated as graded, or left out where its default gives it, with at least one stated.
    ``"_object"`` True: only a call whose request is a JSON object holds it (Sky then reads only the object)."""
    graded = {name: want for name, want in params.items() if not name.startswith("_")}
    if "_object" in params and bool(arguments.get(OBJECT_VIEW)) != params["_object"]:
        return False
    return any(name in arguments for name in graded) and all(
        _matches(arguments[name], want) if name in arguments else _unset_ok(want) for name, want in graded.items())


def leaks(tasks, texts, objects, declared=None):
    """Every way the model's text answers a task (module docstring), as readable lines; [] when none. ``declared``:
    the declarations (``declarations()`` when None)."""
    declared = declarations() if declared is None else declared
    entries = [(name, entry) for name, strings in texts.items() for entry in strings]
    wanted = {}   # Each task text's runs, by their first word: only those are looked for in the entries.
    for (task_set, task_id), task in sorted(tasks.items()):
        for text in model_texts(task):
            said = words(text)
            size = min(RUN, len(said))
            if size >= RUN_FLOOR:
                for index in range(len(said) - size + 1):
                    run = tuple(said[index:index + size])
                    wanted.setdefault(run[0], {}).setdefault(run, []).append((task_set, task_id))
    hits = {}
    for name, entry in entries:
        shown = words(entry)
        for index, word in enumerate(shown):
            for run, keys in wanted.get(word, {}).items():
                if tuple(shown[index:index + len(run)]) == run:
                    for key in keys:
                        hits.setdefault(key, (run, name))
    keywords, json_keywords = operator_keywords(str(ADDON)), operator_json(str(ADDON))
    every_call = [(name, arguments) for name, entry in entries if "bpy.ops.angelo." in entry
                  for operator, arguments in calls(entry)
                  if runs(operator, arguments, keywords) and reads_objects(operator, arguments, json_keywords)]
    out = []
    for (task_set, task_id), task in sorted(tasks.items()):
        label = "%s (%s)" % (task_id, task_set)
        if (task_set, task_id) in hits:
            run, where = hits[(task_set, task_id)]
            out.append("%s: its words %r are in %s" % (label, " ".join(run), where))
        for answer in answer_of((task_set, task_id), task, declared):
            hit = next((name for name, entry in entries if all(_part_in(part, entry) for part in answer)), None)
            if hit:
                out.append("%s: its answer %r is in one entry of %s" % (label, answer, hit))
                break
        for params in declared["params"].get((task_set, task_id), ()):
            hit = next((name for name, arguments in every_call if _safe_holds(arguments, params)), None)
            if hit:
                out.append("%s: a call in %s holds its graded arguments %r" % (label, hit, params))
    for obj in objects:
        quoted = ("'%s'" % obj, '"%s"' % obj)
        hit = next((name for name, entry in entries if entry == obj or any(q in entry for q in quoted)), None)
        if hit:
            out.append("the eval scene's object %r is named in %s" % (obj, hit))
    return out


def short_texts(tasks):
    """``[(set, id)]`` whose model text is too short to check by its words (under ``RUN_FLOOR``)."""
    return sorted(key for key, task in tasks.items() if any(len(words(t)) < RUN_FLOOR for t in model_texts(task)))
