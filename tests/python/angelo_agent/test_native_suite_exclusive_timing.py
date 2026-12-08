# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every timing-bound background suite either runs alone (``serial=True``) or records measured headroom.

Evidence (2026-12-04, Linux 64-core integrator A/B): ``test_blender_rig_auto_inputs`` scale cases take ~58-66 s alone
(within the 120 s ``SCALE_SECONDS`` bound) but 106-128 s under ``run_native_suites.py --jobs 8``, flaking on CPU
contention; ``test_blender_wrapped_op_guards`` also flaked red under ``--jobs 8`` (``retarget_target_is_timed``
0.0042 s without vs 0.0037 s with), and ``test_blender_web_link_cost`` reached 0.752 of its ``cost.bounded`` ceiling.
Serializing all 32 timing-bound suites added +26 min (+71%) per background run, so serialization is headroom-based:

* A timing-bound ``BACKGROUND`` suite runs ``serial=True`` when its ``--jobs 8`` concurrent max exceeds
  ``0.7 * budget`` (headroom ``budget / concurrent < 1 / 0.7``), when its hardware-specific budget cannot be
  verified on CPU-only runners (``test_blender_view_warm``), or when its ``--jobs 8`` concurrency was skipped and is
  unverified (OpenGL-dependent suites skipped under ``ANGELO_QA_NO_OPENGL=1``: ``test_blender_parallel_workers``,
  ``test_blender_worker_python``, ``test_blender_rail_main_view``).
* Every other timing-bound ``BACKGROUND`` suite stays parallel and records
  ``timing_headroom=TimingHeadroom(budget, alone, concurrent, metric, unit)`` in ``native_suite_manifest.py``
  (or ``native_suite_manifest_motion.py``) with positive values, ``budget / concurrent >= 1 / 0.7``, and ``budget``
  matching an actual timing ceiling asserted by the suite's AST (or imported local helpers). Each entry covers its
  named measured check only; other ceilings in a multi-ceiling suite (such as the 200 ms box-read and 50 ms
  early-refusal checks in ``test_blender_motion_candidates``) remain unmeasured unless separately recorded.

Known limit: ``_CANDIDATE_TOKENS`` is a substring prefilter, so a multi-module alias such as ``import os, time as t``
with no other timing token in the file can be skipped before AST alias recognition runs.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import functools
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADDON_DIR = HERE.parents[2] / "scripts" / "addons_core" / "angelo_agent"
sys.path.insert(0, str(HERE))
import native_suite_manifest as manifest  # noqa: E402

MAX_CONCURRENT_RATIO = 0.7
MIN_HEADROOM_RATIO = 1.0 / MAX_CONCURRENT_RATIO

CLOCK_FUNCS = frozenset({
    "perf_counter", "perf_counter_ns", "monotonic", "monotonic_ns",
    "process_time", "process_time_ns", "time_ns",
})
# Constants naming a wall-clock ceiling/budget (excluding polling/wait timeouts and lower-bound thresholds).
BUDGET_CONST_RE = re.compile(
    r"^(?!.*(?:TIMEOUT|WAIT|GRACE|STARTUP|CAP|PROBE|CALL|TURN|BUSY|OPEN|SOUND|NOTE|SLACK|POLL|INTERVAL|DEADLINE|HOLD))"
    r"[A-Z][A-Z0-9_]*(?:_SECONDS|_MS|_BOUND_S|_LIMIT_S|_BUDGET_S)$"
    r"|^(?:WALL_LIMIT|BLOCKED_LIMIT)$"
)
# Dict keys carrying real wall-clock elapsed time even when produced by product code rather than a suite's own clock.
TIMING_KEYS = frozenset({"busy_s", "evaluation_s", "overhead_ms"})
# Shared timing/wait libraries whose call sites are checked directly, plus suite_isolation (imported by every suite).
SKIP_MODULES = frozenset({"suite_isolation", "pump_blocking", "machine_clock", "qa_waits", "cost_timing"})
NUMERIC_WRAPPERS = frozenset({"round", "abs", "max", "min", "sum", "sorted", "float", "int",
                              "median", "mean", "percentile"})
# Fast pre-filter: a module with none of these substrings cannot contain any clock call, budget constant, or timing key.
_CANDIDATE_TOKENS = (
    "perf_counter", "monotonic", "process_time", "time.time", "time_ns", "import time", "from time import",
    "busy_s", "evaluation_s", "overhead_ms",
    "machine_limit", "within_budget", "pump_blocking", ".bounded(", "_SECONDS", "_MS",
    "_BOUND_S", "_LIMIT_S", "_BUDGET_S", "WALL_LIMIT", "BLOCKED_LIMIT",
)


def _clock_imports(tree):
    """Module aliases for ``import time`` and bare clock names imported via ``from time import ...``."""
    time_modules, extra_names = {"time"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "time":
                    time_modules.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "time" and node.level == 0:
            for alias in node.names:
                if alias.name in CLOCK_FUNCS or alias.name == "time":
                    extra_names.add(alias.asname or alias.name)
    return frozenset(time_modules), frozenset(extra_names)


def _is_clock_call(node, time_modules=frozenset({"time"}), extra_names=frozenset()):
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Attribute):
        if node.func.attr in CLOCK_FUNCS:
            return True
        return (node.func.attr == "time" and isinstance(node.func.value, ast.Name)
                and node.func.value.id in time_modules and not node.args and not node.keywords)
    if isinstance(node.func, ast.Name):
        if node.func.id in CLOCK_FUNCS:
            return True
        return node.func.id in extra_names and not node.args and not node.keywords
    return False


def _contains_clock_call(node, time_modules=frozenset({"time"}), extra_names=frozenset()):
    return any(_is_clock_call(sub, time_modules, extra_names) for sub in ast.walk(node))


def _is_zero(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and node.value == 0


def _is_deadline_expr(node, time_modules=frozenset({"time"}), extra_names=frozenset()):
    return (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)
            and (_contains_clock_call(node.left, time_modules, extra_names)
                 or _contains_clock_call(node.right, time_modules, extra_names)))


def _is_wait_guard_if(node):
    """An ``if`` whose body only breaks/returns/raises a non-assertion timeout error (polling loop guard)."""
    if not isinstance(node, ast.If) or node.orelse:
        return False
    for stmt in node.body:
        if isinstance(stmt, (ast.Break, ast.Continue, ast.Return, ast.Pass)):
            continue
        if isinstance(stmt, ast.Raise) and "AssertionError" not in ast.unparse(stmt):
            continue
        return False
    return True


def _is_tracker_if(node):
    """``if elapsed > slowest: slowest = elapsed`` bookkeeping update, not a pass/fail assertion."""
    return isinstance(node, ast.If) and not node.orelse and all(isinstance(s, (ast.Assign, ast.AugAssign))
                                                               for s in node.body)


def _has_budget_const(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and BUDGET_CONST_RE.match(sub.id):
            return True
        if isinstance(sub, ast.Attribute) and BUDGET_CONST_RE.match(sub.attr):
            return True
    return False


def _root_container(node):
    """For dynamic keys (``state["seconds"][obj.name]``), taint the mapping; for fixed keys, only that key."""
    if isinstance(node, ast.Subscript):
        if not isinstance(node.slice, ast.Constant):
            inner = node.value
            if (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute)
                    and inner.func.attr == "setdefault"):
                return ast.unparse(inner.func.value)
            return ast.unparse(inner)
        return ast.unparse(node)
    return ast.unparse(node)


def _call_name(node):
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


@functools.lru_cache(maxsize=None)
def _parse_and_imports(path):
    text = Path(path).read_text(encoding="utf-8")
    tree = ast.parse(text)
    folder = Path(path).parent
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name.split(".")[0]
                if name not in SKIP_MODULES and (folder / (name + ".py")).is_file():
                    mods.add(name)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            name = node.module.split(".")[0]
            if name in SKIP_MODULES or not (folder / (name + ".py")).is_file():
                continue
            if all(alias.name.isupper() for alias in node.names):
                continue   # Pure constant imports (e.g. V11_WALK_FLOOR) never invoke timing checks in the helper.
            mods.add(name)
    has_candidate = any(token in text for token in _CANDIDATE_TOKENS)
    return (tree if has_candidate else None), tuple(sorted(mods))


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@functools.lru_cache(maxsize=None)
def _module_constants(path):
    """Evaluate simple numeric top-level constants in ``path`` (literals, tuples, basic arithmetic)."""
    p = Path(path)
    if not p.is_file():
        return {}
    tree = ast.parse(p.read_text(encoding="utf-8"))
    return _collect_constants(tree, str(p.parent))


def _eval_const(node, consts, folder):
    if isinstance(node, ast.Constant) and _is_number(node.value):
        return float(node.value)
    if isinstance(node, (ast.Tuple, ast.List)):
        values = tuple(_eval_const(elt, consts, folder) for elt in node.elts)
        return values if all(v is not None for v in values) else None
    if isinstance(node, ast.Name):
        if node.id in consts:
            return consts[node.id]
        if node.id == "scale":
            return 1.0
        return None
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        mod, attr = node.value.id, node.attr
        for base in (Path(folder), HERE, ADDON_DIR):
            candidate = base / (mod + ".py")
            if candidate.is_file():
                found = _module_constants(str(candidate)).get(attr)
                if found is not None:
                    return found
        return None
    if isinstance(node, ast.Subscript):
        seq = _eval_const(node.value, consts, folder)
        idx = _eval_const(node.slice, consts, folder)
        if isinstance(seq, tuple) and _is_number(idx) and int(idx) == idx:
            pos = int(idx)
            if -len(seq) <= pos < len(seq):
                return seq[pos]
        return None
    if isinstance(node, ast.Call):
        name = _call_name(node)
        if name == "machine_limit" and node.args:
            return _eval_const(node.args[0], consts, folder)
        if name == "timeout_scale":
            return 1.0
        return None
    if isinstance(node, ast.UnaryOp):
        val = _eval_const(node.operand, consts, folder)
        if not _is_number(val):
            return None
        if isinstance(node.op, ast.UAdd):
            return +val
        if isinstance(node.op, ast.USub):
            return -val
        return None
    if isinstance(node, ast.BinOp):
        left = _eval_const(node.left, consts, folder)
        right = _eval_const(node.right, consts, folder)
        if not (_is_number(left) and _is_number(right)):
            return None
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div) and right != 0:
            return left / right
        return None
    return None


def _collect_constants(tree, folder):
    consts = {}
    for _ in range(3):
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign):
                val = _eval_const(stmt.value, consts, folder)
                if val is not None:
                    for target in stmt.targets:
                        if isinstance(target, ast.Name):
                            consts[target.id] = val
    return consts


def analyze_source(source, folder=HERE):
    """Return ``((lineno, description), ...)`` of wall-clock budget assertions in Python ``source``."""
    if not any(token in source for token in _CANDIDATE_TOKENS):
        return ()
    findings, _limits = _analyze_tree(ast.parse(source), str(folder))
    return findings


def _analyze_tree(tree, folder=str(HERE)):
    consts = _collect_constants(tree, folder)
    time_modules, extra_clock_names = _clock_imports(tree)
    assigns, augassigns, calls, funcs, subscripts, comps = [], [], [], [], [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            assigns.append(node)
        elif isinstance(node, ast.AugAssign):
            augassigns.append(node)
        elif isinstance(node, ast.Call):
            calls.append(node)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs.append(node)
        elif isinstance(node, ast.Subscript):
            subscripts.append(node)
        elif isinstance(node, ast.comprehension):
            comps.append(node)

    timestamps, deadlines = set(), set()
    elapsed_vars, elapsed_funcs, elapsed_paths, elapsed_dict_keys = set(), {}, set(), {}

    def is_clock(node):
        return _is_clock_call(node, time_modules, extra_clock_names)

    def direct_delta(node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub):
            if (_contains_clock_call(node.left, time_modules, extra_clock_names)
                    or _contains_clock_call(node.right, time_modules, extra_clock_names)):
                return True
            for side in (node.left, node.right):
                if isinstance(side, ast.Name) and side.id in timestamps:
                    return True
                if isinstance(side, ast.Subscript) and isinstance(side.value, ast.Name) and side.value.id in timestamps:
                    return True
            if isinstance(node.left, ast.Attribute) and isinstance(node.right, ast.Attribute):
                if (node.left.attr in ("ended", "end", "finished", "answered")
                        and node.right.attr in ("started", "start", "asked", "sent")):
                    return True
        return False

    def is_elapsed(node):
        if direct_delta(node):
            return True
        if isinstance(node, ast.Name) and node.id in elapsed_vars:
            return True
        if isinstance(node, ast.Subscript):
            if isinstance(node.slice, ast.Constant) and node.slice.value in TIMING_KEYS:
                return True
            if is_elapsed(node.value):
                return True
            if (isinstance(node.value, ast.Name) and node.value.id in elapsed_dict_keys
                    and isinstance(node.slice, ast.Constant)
                    and node.slice.value in elapsed_dict_keys[node.value.id]):
                return True
            if elapsed_paths:
                if ast.unparse(node) in elapsed_paths or ast.unparse(node.value) in elapsed_paths:
                    return True
                if isinstance(node.value, ast.Subscript) and ast.unparse(node.value.value) in elapsed_paths:
                    return True
        if isinstance(node, ast.Call):
            name = _call_name(node)
            if name in elapsed_funcs and elapsed_funcs[name] is None:
                return True
            if name in ("best_ms", "decisions"):
                return True
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("items", "values", "get"):
                if (node.func.attr == "get" and node.args and isinstance(node.args[0], ast.Constant)
                        and node.args[0].value in TIMING_KEYS):
                    return True
                if elapsed_paths and ast.unparse(node.func.value) in elapsed_paths:
                    return True
            if name in NUMERIC_WRAPPERS:
                return any(is_elapsed(arg) for arg in node.args)
            return False
        if isinstance(node, ast.BinOp):
            return is_elapsed(node.left) or is_elapsed(node.right)
        if isinstance(node, ast.UnaryOp):
            return is_elapsed(node.operand)
        if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
            return is_elapsed(node.elt) or any(is_elapsed(gen.iter) for gen in node.generators)
        if isinstance(node, ast.IfExp):
            return is_elapsed(node.body) or is_elapsed(node.orelse)
        return False

    for _ in range(4):
        for node in assigns:
            val = node.value
            if _is_deadline_expr(val, time_modules, extra_clock_names):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        deadlines.add(target.id)
                continue
            if is_clock(val):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        timestamps.add(target.id)
                    elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
                        timestamps.add(target.value.id)
                continue
            if isinstance(val, ast.Tuple) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Tuple):
                for elt_t, elt_v in zip(node.targets[0].elts, val.elts):
                    if isinstance(elt_t, ast.Name):
                        if is_clock(elt_v):
                            timestamps.add(elt_t.id)
                        elif _is_deadline_expr(elt_v, time_modules, extra_clock_names):
                            deadlines.add(elt_t.id)
                        elif is_elapsed(elt_v):
                            elapsed_vars.add(elt_t.id)
                    elif isinstance(elt_t, ast.Subscript) and is_elapsed(elt_v):
                        elapsed_paths.add(_root_container(elt_t))
                continue
            if isinstance(val, ast.Call):
                name = _call_name(val)
                slots = elapsed_funcs.get(name)
                if isinstance(slots, set) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Tuple):
                    for index, elt_t in enumerate(node.targets[0].elts):
                        if index in slots and isinstance(elt_t, ast.Name):
                            elapsed_vars.add(elt_t.id)
                    continue
                if name in elapsed_dict_keys:
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            elapsed_dict_keys.setdefault(target.id, set()).update(elapsed_dict_keys[name])
            if isinstance(val, ast.Dict):
                for key, item in zip(val.keys, val.values):
                    if isinstance(key, ast.Constant) and isinstance(key.value, str) and is_elapsed(item):
                        for target in node.targets:
                            if isinstance(target, ast.Subscript):
                                elapsed_dict_keys.setdefault(ast.unparse(target.value), set()).add(key.value)
                            elif isinstance(target, ast.Name):
                                elapsed_paths.add("%s[%r]" % (target.id, key.value))
                continue
            if is_elapsed(val):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        elapsed_vars.add(target.id)
                    elif isinstance(target, ast.Tuple):
                        for elt in target.elts:
                            if isinstance(elt, ast.Name):
                                elapsed_vars.add(elt.id)
                    elif isinstance(target, ast.Subscript):
                        elapsed_paths.add(_root_container(target))
        for node in augassigns:
            if is_elapsed(node.value):
                if isinstance(node.target, ast.Name):
                    elapsed_vars.add(node.target.id)
                elif isinstance(node.target, ast.Subscript):
                    elapsed_paths.add(_root_container(node.target))
                    elapsed_paths.add(ast.unparse(node.target))
        for node in calls:
            if isinstance(node.func, ast.Attribute) and node.func.attr == "append" and node.args:
                arg = node.args[0]
                if is_elapsed(arg):
                    elapsed_paths.add(ast.unparse(node.func.value))
                    if isinstance(node.func.value, ast.Name):
                        elapsed_vars.add(node.func.value.id)
                elif isinstance(arg, ast.Dict) and isinstance(node.func.value, ast.Name):
                    for key, item in zip(arg.keys, arg.values):
                        if isinstance(key, ast.Constant) and isinstance(key.value, str) and is_elapsed(item):
                            elapsed_dict_keys.setdefault(node.func.value.id, set()).add(key.value)
                elif isinstance(arg, ast.Tuple):
                    if any(is_clock(elt) for elt in arg.elts):
                        if (isinstance(node.func.value, ast.Call)
                                and isinstance(node.func.value.func, ast.Attribute)
                                and isinstance(node.func.value.func.value, ast.Name)):
                            timestamps.add(node.func.value.func.value.id)
                    elif arg.elts and all(is_elapsed(elt) for elt in arg.elts):
                        if isinstance(node.func.value, ast.Name):
                            elapsed_vars.add(node.func.value.id)
        for fn in funcs:
            for sub in ast.walk(fn):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    if isinstance(sub.value, (ast.BoolOp, ast.Compare)):
                        continue
                    if isinstance(sub.value, ast.Tuple):
                        slots = {i for i, elt in enumerate(sub.value.elts) if is_elapsed(elt)}
                        if slots:
                            current = elapsed_funcs.setdefault(fn.name, set())
                            if isinstance(current, set):
                                current |= slots
                    elif is_elapsed(sub.value):
                        elapsed_funcs[fn.name] = None
                    elif isinstance(sub.value, ast.Dict):
                        for key, item in zip(sub.value.keys, sub.value.values):
                            if isinstance(key, ast.Constant) and isinstance(key.value, str) and is_elapsed(item):
                                elapsed_dict_keys.setdefault(fn.name, set()).add(key.value)
        if elapsed_dict_keys:
            for node in subscripts:
                if isinstance(node.value, ast.Subscript) and isinstance(node.slice, ast.Constant):
                    base = ast.unparse(node.value.value)
                    if base in elapsed_dict_keys and node.slice.value in elapsed_dict_keys[base]:
                        elapsed_paths.add(ast.unparse(node))
            for node in comps:
                if (isinstance(node.iter, ast.Name) and node.iter.id in elapsed_dict_keys
                        and isinstance(node.target, ast.Name)):
                    elapsed_dict_keys.setdefault(node.target.id, set()).update(elapsed_dict_keys[node.iter.id])

    findings, limits = [], []

    def _mult_factor(expr):
        """For ``K * elapsed`` or ``elapsed * K``, return positive float ``K``, else None."""
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Mult):
            for factor_side, other_side in ((expr.left, expr.right), (expr.right, expr.left)):
                k = _eval_const(factor_side, consts, folder)
                if _is_number(k) and k > 0 and is_elapsed(other_side):
                    return float(k)
        return None

    def _record_pair_limits(left, op, right):
        """Extract numeric upper-bound budget(s) from one ordered comparison ``left <op> right``."""
        if isinstance(op, (ast.Gt, ast.GtE)):
            left, right = right, left
        elif not isinstance(op, (ast.Lt, ast.LtE)):
            return
        tl, tr = is_elapsed(left), is_elapsed(right)
        if tl and not tr:
            val = _eval_const(right, consts, folder)
            if _is_number(val) and val > 0:
                limits.append(float(val))
            else:
                limits.append(1.0)   # Dynamic expression bound (e.g. MAX_SECONDS + 3 * one + 0.25): normalized <= 1.0.
        elif tl and tr:
            rk = _mult_factor(right)
            lk = _mult_factor(left)
            if rk is not None:
                limits.append(rk)
            if lk is not None and lk > 0:
                limits.append(1.0 / lk)
            limits.append(1.0)
        elif not tl and tr:
            # Lower bound on a ratio/time (e.g. ESTIMATE_RATIO[0] <= ratio): inverse upper bound is 1 / lo.
            val = _eval_const(left, consts, folder)
            if _is_number(val) and val > 0:
                limits.append(1.0 / float(val))
            limits.append(1.0)
        else:
            val = _eval_const(right, consts, folder)
            if _is_number(val) and val > 0:
                limits.append(float(val))

    def walk(node, in_while_test=False, in_wait_if=False):
        if isinstance(node, ast.While):
            walk(node.test, True, False)
            for stmt in node.body + node.orelse:
                walk(stmt, False, False)
            return
        if isinstance(node, ast.If):
            wait_if = _is_wait_guard_if(node) or _is_tracker_if(node)
            walk(node.test, False, wait_if)
            for stmt in node.body + node.orelse:
                walk(stmt, False, False)
            return
        if isinstance(node, ast.Call) and not in_while_test:
            name = _call_name(node)
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                if node.func.value.id == "pump_blocking" and node.func.attr == "reading":
                    findings.append((node.lineno, "pump_blocking.reading()"))
                    pb_consts = _module_constants(str(HERE / "pump_blocking.py"))
                    for key in ("BLOCKED_LIMIT", "WALL_LIMIT"):
                        val = pb_consts.get(key)
                        if _is_number(val) and val > 0:
                            limits.append(float(val))
                elif node.func.value.id in ("cost", "cost_timing") and node.func.attr == "bounded":
                    findings.append((node.lineno, ast.unparse(node)))
                    limits.append(1.0)
            if name in ("machine_limit", "within_budget"):
                findings.append((node.lineno, ast.unparse(node)))
                if name == "machine_limit" and node.args:
                    val = _eval_const(node.args[0], consts, folder)
                    if _is_number(val) and val > 0:
                        limits.append(float(val))
            if name in ("assertLess", "assertLessEqual", "assertGreater", "assertGreaterEqual") and len(node.args) >= 2:
                left, right = node.args[0], node.args[1]
                tl, tr = is_elapsed(left), is_elapsed(right)
                bl, br = _has_budget_const(left), _has_budget_const(right)
                if tl and tr:
                    findings.append((node.lineno, ast.unparse(node)))
                    op = ast.Lt() if name in ("assertLess", "assertLessEqual") else ast.Gt()
                    _record_pair_limits(left, op, right)
                elif name in ("assertLess", "assertLessEqual") and (tl or br) and not _is_zero(right):
                    findings.append((node.lineno, ast.unparse(node)))
                    _record_pair_limits(left, ast.Lt(), right)
                elif name in ("assertGreater", "assertGreaterEqual") and (tr or bl) and not _is_zero(left):
                    findings.append((node.lineno, ast.unparse(node)))
                    _record_pair_limits(left, ast.Gt(), right)
        if isinstance(node, ast.Compare) and not in_while_test and not in_wait_if:
            if any(isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for op in node.ops):
                exprs = [node.left] + list(node.comparators)
                if {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name)} & deadlines:
                    return
                if len(node.ops) == 1 and (_is_zero(node.left) or _is_zero(node.comparators[0])):
                    return
                tainted = [is_elapsed(expr) for expr in exprs]
                budgeted = [_has_budget_const(expr) for expr in exprs]
                flagged = False
                if any(tainted):
                    if (sum(tainted) >= 2 or len(node.ops) > 1
                            or (tainted[0] and isinstance(node.ops[0], (ast.Lt, ast.LtE)))
                            or (tainted[1] and isinstance(node.ops[0], (ast.Gt, ast.GtE)))):
                        flagged = True
                elif any(budgeted):
                    if (len(node.ops) > 1
                            or (budgeted[1] and isinstance(node.ops[0], (ast.Lt, ast.LtE)))
                            or (budgeted[0] and isinstance(node.ops[0], (ast.Gt, ast.GtE)))):
                        flagged = True
                if flagged:
                    findings.append((node.lineno, ast.unparse(node)))
                    for left, op, right in zip(exprs, node.ops, exprs[1:]):
                        _record_pair_limits(left, op, right)
        for child in ast.iter_child_nodes(node):
            walk(child, in_while_test, in_wait_if)

    walk(tree)
    return tuple(findings), tuple(limits)


@functools.lru_cache(maxsize=None)
def _analyze_file(path):
    tree, _ = _parse_and_imports(path)
    if tree is None:
        return (), ()
    return _analyze_tree(tree, str(Path(path).parent))


def timing_budget_findings(script, folder=HERE):
    """``[(filename, lineno, expr), ...]`` of wall-clock budget assertions in ``script`` and imported local helpers."""
    pending, seen, found = [Path(folder) / script], set(), []
    while pending:
        path = pending.pop(0)
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        file_findings, _ = _analyze_file(str(path))
        for lineno, desc in file_findings:
            found.append((path.name, lineno, desc))
        _, helpers = _parse_and_imports(str(path))
        for name in helpers:
            pending.append(Path(folder) / (name + ".py"))
    return found


def timing_budget_limits(script, folder=HERE):
    """Numeric real budget ceiling(s) extracted from ``script`` and its imported local helpers."""
    pending, seen, found = [Path(folder) / script], set(), []
    while pending:
        path = pending.pop(0)
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        _, file_limits = _analyze_file(str(path))
        found.extend(file_limits)
        _, helpers = _parse_and_imports(str(path))
        for name in helpers:
            pending.append(Path(folder) / (name + ".py"))
    return tuple(found)


def validate_timing_suites(suites, folder=HERE):
    """Return ``{suite_name: reason}`` for every timing-bound BACKGROUND suite violating the headroom policy."""
    errors = {}
    for suite in suites:
        if suite.kind != manifest.BACKGROUND:
            if suite.timing_headroom is not None:
                errors[suite.name] = "non-BACKGROUND suite must not declare timing_headroom"
            continue
        findings = timing_budget_findings(suite.script, folder)
        headroom = suite.timing_headroom
        if not findings:
            if headroom is not None:
                errors[suite.name] = "untimed suite declares stale timing_headroom=%r" % (headroom,)
            continue
        if suite.serial:
            if headroom is not None:
                errors[suite.name] = "serial timing suite must not also declare timing_headroom"
            continue
        if headroom is None:
            hits = "; ".join("%s:%d: %s" % item for item in findings)
            errors[suite.name] = (
                "timing-bound BACKGROUND suite has neither serial=True nor timing_headroom: %s" % hits
            )
            continue
        if not isinstance(headroom, manifest.TimingHeadroom):
            errors[suite.name] = "timing_headroom must be a TimingHeadroom, got %r" % (type(headroom).__name__,)
            continue
        budget, alone, concurrent = headroom.budget, headroom.alone, headroom.concurrent
        if not (_is_number(budget) and _is_number(alone) and _is_number(concurrent)):
            errors[suite.name] = "timing_headroom values must be finite numbers: %r" % (headroom,)
            continue
        if budget <= 0 or alone <= 0 or concurrent <= 0:
            errors[suite.name] = "timing_headroom requires budget > 0, alone > 0, concurrent > 0: %r" % (headroom,)
            continue
        if alone > budget:
            errors[suite.name] = "timing_headroom alone (%g) exceeds budget (%g)" % (alone, budget)
            continue
        ratio = budget / concurrent
        if concurrent > MAX_CONCURRENT_RATIO * budget + 1e-12 or ratio < MIN_HEADROOM_RATIO - 1e-12:
            errors[suite.name] = (
                "insufficient headroom: concurrent=%g exceeds 0.7 * budget=%g (budget/concurrent=%.3f < %.3f); "
                "mark serial=True" % (concurrent, MAX_CONCURRENT_RATIO * budget, ratio, MIN_HEADROOM_RATIO)
            )
            continue
        real_limits = timing_budget_limits(suite.script, folder)
        if not real_limits:
            errors[suite.name] = "could not verify recorded budget=%g against AST limits" % budget
            continue
        if budget > max(real_limits) + 1e-9 or not any(
            math.isclose(budget, lim, rel_tol=1e-6, abs_tol=1e-9) for lim in real_limits
        ):
            errors[suite.name] = (
                "recorded budget=%g does not match real asserted limit(s) %r"
                % (budget, sorted(set(round(lim, 6) for lim in real_limits)))
            )
    return errors


class TimingBoundBackgroundSuitesHeadroomTests(unittest.TestCase):
    maxDiff = None

    def test_every_timing_bound_background_suite_is_serial_or_has_valid_headroom(self):
        errors = validate_timing_suites(manifest.SUITES, HERE)
        lines = "\n".join("  %s: %s" % (name, reason) for name, reason in sorted(errors.items()))
        self.assertEqual(
            errors, {},
            "%d BACKGROUND suite(s) violate the timing headroom policy in "
            "native_suite_manifest.py (or native_suite_manifest_motion.py):\n%s" % (len(errors), lines),
        )

    def test_rig_auto_inputs_is_serial(self):
        by_script = {suite.script: suite for suite in manifest.SUITES}
        rig_auto_inputs = by_script["test_blender_rig_auto_inputs.py"]
        self.assertTrue(rig_auto_inputs.serial, "test_blender_rig_auto_inputs must stay serial=True (106-128s vs 120s)")
        self.assertIsNone(rig_auto_inputs.timing_headroom)

    def test_unverified_opengl_timing_suites_stay_serial(self):
        by_script = {suite.script: suite for suite in manifest.SUITES}
        for script in ("test_blender_parallel_workers.py", "test_blender_worker_python.py",
                       "test_blender_rail_main_view.py"):
            with self.subTest(suite=script):
                suite = by_script[script]
                self.assertTrue(suite.serial, "%s must stay serial=True until --jobs 8 OpenGL concurrency is verified" % script)
                self.assertIsNone(suite.timing_headroom)

    def test_new_timing_bound_suite_without_serial_or_headroom_fails(self):
        with tempfile.TemporaryDirectory(prefix="timing-headroom-missing-") as tmp:
            folder = Path(tmp)
            (folder / "test_blender_synthetic_unflagged.py").write_text(
                "import time\nBUDGET_SECONDS = 10.0\ns = time.monotonic()\nwork()\n"
                "assert time.monotonic() - s < BUDGET_SECONDS\n",
                encoding="utf-8",
            )
            suite = manifest.Suite(
                "test_blender_synthetic_unflagged.py", manifest.BACKGROUND, "synthetic",
                manifest.Report("results.json"),
            )
            errors = validate_timing_suites((suite,), folder)
        self.assertIn("test_blender_synthetic_unflagged", errors)
        self.assertIn("neither serial=True nor timing_headroom", errors["test_blender_synthetic_unflagged"])

    def test_undeclared_time_time_wall_clock_suite_fails(self):
        with tempfile.TemporaryDirectory(prefix="timing-headroom-time-time-") as tmp:
            folder = Path(tmp)
            (folder / "test_blender_synthetic_wall_clock.py").write_text(
                "import time\nbegan = time.time()\nwork()\nassert time.time() - began < 0.05\n",
                encoding="utf-8",
            )
            suite = manifest.Suite(
                "test_blender_synthetic_wall_clock.py", manifest.BACKGROUND, "synthetic",
                manifest.Report("results.json"),
            )
            errors = validate_timing_suites((suite,), folder)
        self.assertIn("test_blender_synthetic_wall_clock", errors)
        self.assertIn("neither serial=True nor timing_headroom", errors["test_blender_synthetic_wall_clock"])

    def test_headroom_below_threshold_or_invalid_fails(self):
        with tempfile.TemporaryDirectory(prefix="timing-headroom-bad-") as tmp:
            folder = Path(tmp)
            script = "test_blender_synthetic_tight.py"
            (folder / script).write_text(
                "import time\nLIMIT_SECONDS = 10.0\ns = time.perf_counter()\nwork()\n"
                "assert time.perf_counter() - s < LIMIT_SECONDS\n",
                encoding="utf-8",
            )
            bad_cases = (
                ("tight_concurrent", manifest.TimingHeadroom(10.0, 4.0, 7.1, "op_s", "s"), "insufficient headroom"),
                ("zero_budget", manifest.TimingHeadroom(0.0, 1.0, 1.0, "op_s", "s"), "budget > 0"),
                ("zero_alone", manifest.TimingHeadroom(10.0, 0.0, 2.0, "op_s", "s"), "alone > 0"),
                ("negative_concurrent", manifest.TimingHeadroom(10.0, 1.0, -1.0, "op_s", "s"), "concurrent > 0"),
                ("inflated_budget", manifest.TimingHeadroom(50.0, 2.0, 8.0, "op_s", "s"), "does not match"),
                ("alone_over_budget", manifest.TimingHeadroom(10.0, 11.0, 5.0, "op_s", "s"), "exceeds budget"),
            )
            for label, headroom, expected in bad_cases:
                with self.subTest(case=label):
                    suite = manifest.Suite(
                        script, manifest.BACKGROUND, "synthetic", manifest.Report("results.json"),
                        timing_headroom=headroom,
                    )
                    errors = validate_timing_suites((suite,), folder)
                    self.assertIn("test_blender_synthetic_tight", errors)
                    self.assertIn(expected, errors["test_blender_synthetic_tight"])

            both = manifest.Suite(
                script, manifest.BACKGROUND, "synthetic", manifest.Report("results.json"),
                serial=True, timing_headroom=manifest.TimingHeadroom(10.0, 1.0, 2.0, "op_s", "s"),
            )
            self.assertIn("test_blender_synthetic_tight", validate_timing_suites((both,), folder))

            untimed = "test_blender_synthetic_untimed.py"
            (folder / untimed).write_text("assert 1 + 1 == 2\n", encoding="utf-8")
            stale = manifest.Suite(
                untimed, manifest.BACKGROUND, "synthetic", manifest.Report("results.json"),
                timing_headroom=manifest.TimingHeadroom(10.0, 1.0, 2.0, "op_s", "s"),
            )
            self.assertIn("test_blender_synthetic_untimed", validate_timing_suites((stale,), folder))

    def test_valid_headroom_suite_passes(self):
        with tempfile.TemporaryDirectory(prefix="timing-headroom-ok-") as tmp:
            folder = Path(tmp)
            script = "test_blender_synthetic_ok.py"
            (folder / script).write_text(
                "import time\nLIMIT_SECONDS = 10.0\ns = time.perf_counter()\nwork()\n"
                "assert time.perf_counter() - s < LIMIT_SECONDS\n",
                encoding="utf-8",
            )
            suite = manifest.Suite(
                script, manifest.BACKGROUND, "synthetic", manifest.Report("results.json"),
                timing_headroom=manifest.TimingHeadroom(10.0, 2.0, 6.5, "op_s", "s"),
            )
            self.assertEqual(validate_timing_suites((suite,), folder), {})

    def test_the_scan_finds_known_timing_suites_and_spares_untimed_ones(self):
        for script in ("test_blender_rig_auto_inputs.py", "test_blender_rig_auto_engine.py",
                       "test_blender_cycles_device_default.py", "test_blender_rail_main_view.py",
                       "test_blender_parallel_merge_privacy.py", "test_blender_script_confinement.py",
                       "test_blender_motion_control_rig.py", "test_blender_parallel_workers.py",
                       "test_blender_web_link_cost.py", "test_blender_w2_modeling.py"):
            with self.subTest(timing_suite=script):
                self.assertTrue(timing_budget_findings(script), script)
        for script in ("test_blender_rig_auto.py", "test_blender_bake_auto_smooth.py",
                       "test_blender_anim_layers.py", "test_blender_detail_frame.py",
                       "test_blender_script_operator_time.py", "test_blender_batch.py"):
            with self.subTest(untimed_suite=script):
                self.assertEqual(timing_budget_findings(script), [], script)

    def test_the_scan_sees_timing_budgets_and_ignores_waits_and_telemetry(self):
        flagged_samples = (
            "import time\ns = time.perf_counter()\nwork()\nassert time.perf_counter() - s < 2.0\n",
            "import time\nbegan = time.time()\nwork()\nassert time.time() - began < 0.05\n",
            "import time as t\nbegan = t.time()\nwork()\nassert t.time() - began < 0.05\n",
            "from time import time\nbegan = time()\nwork()\nassert time() - began < 0.05\n",
            "import time\nbegan = time.time_ns()\nwork()\nassert time.time_ns() - began < 50_000_000\n",
            "import time\nSCALE_SECONDS = 120.0\ns = time.monotonic()\nwork()\n"
            "elapsed = time.monotonic() - s\ncheck('ok', elapsed < SCALE_SECONDS)\n",
            "OVERHEAD_MS = 8.0\ncheck('ok', timing['overhead_ms'] <= OVERHEAD_MS)\n",
            "import time\ns = time.perf_counter()\nwork()\ne = time.perf_counter() - s\nself.assertLess(e, 1.5)\n",
            "import time\ns = time.perf_counter()\na()\ncold = time.perf_counter() - s\n"
            "s = time.perf_counter()\nb()\nwarm = time.perf_counter() - s\ncheck('fast', warm < cold)\n",
            "check('no_eval', skinned['busy_s'] <= 1.5 * bare['busy_s'] + 0.2)\n",
            "check('fast', cost.bounded(small, large, 2.0, 2.0))\n",
            "check('ok', pump_blocking.reading(seen, busy=True)['passed'])\n",
            "check('ok', timings['x'] < machine_limit(1.5))\n",
        )
        for source in flagged_samples:
            with self.subTest(flagged=source):
                self.assertTrue(analyze_source(source), source)

        clean_samples = (
            "import time\ndeadline = time.monotonic() + 30\nwhile not done() and time.monotonic() < deadline:\n"
            "    time.sleep(0.05)\n",
            "import time\ns = time.perf_counter()\nwhile True:\n"
            "    if time.perf_counter() - s > 60:\n        break\n",
            "import time\ndeadline = time.monotonic() + 10\nif time.monotonic() >= deadline:\n"
            "    raise TimeoutError('hung')\n",
            "import time\ns = time.perf_counter()\nwork()\nreport['ms'] = round((time.perf_counter() - s) * 1000, 1)\n",
            "import time\ns = time.perf_counter()\nwork()\nt = time.perf_counter() - s\ncheck('ran', t > 0)\n",
            "import time\ns = time.perf_counter()\ntime.sleep(3)\ncheck('slept', time.perf_counter() - s >= 3)\n",
            "check('slow_fact', facts.get('seconds', 0) >= mod.NOTE_SECONDS)\n",
            "import os, time\nos.utime(p, ns=(time.time_ns(), time.time_ns() + 10**9))\n",
            "import datetime\nassert datetime.time(12, 0) < datetime.time(13, 0)\n",
            "BUDGET = 5000\ncheck('tris', tris <= BUDGET)\n",
            '"""Never exceeds SCALE_SECONDS; time.perf_counter() - s < 1.0."""\ncheck("ok", True)\n',
        )
        for source in clean_samples:
            with self.subTest(clean=source):
                self.assertEqual(analyze_source(source), (), source)

    def test_the_scan_follows_local_helper_modules(self):
        with tempfile.TemporaryDirectory(prefix="timing-scan-") as tmp:
            folder = Path(tmp)
            (folder / "helper_budget.py").write_text(
                "LONG_SECONDS = 30.0\ndef verify(check, seconds):\n    check('fast', seconds < LONG_SECONDS)\n",
                encoding="utf-8",
            )
            (folder / "suite_a.py").write_text(
                "import helper_budget\nhelper_budget.verify(check, 1.0)\n",
                encoding="utf-8",
            )
            (folder / "helper_consts.py").write_text(
                "LIMIT_COUNT = 10\ndef unused():\n    import time\n    s = time.perf_counter()\n"
                "    assert time.perf_counter() - s < 1.0\n",
                encoding="utf-8",
            )
            (folder / "suite_b.py").write_text(
                "from helper_consts import LIMIT_COUNT\nassert LIMIT_COUNT == 10\n",
                encoding="utf-8",
            )
            found_a = timing_budget_findings("suite_a.py", folder)
            found_b = timing_budget_findings("suite_b.py", folder)
        self.assertEqual(len(found_a), 1)
        self.assertEqual(found_a[0][:2], ("helper_budget.py", 3))
        self.assertEqual(found_b, [])


if __name__ == "__main__":
    unittest.main()
