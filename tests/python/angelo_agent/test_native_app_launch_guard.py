# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The class guard of test_native_app_launch.py: every start of the Angelo executable carries
``app_launch.child_environment``'s result, wherever the command is built (break-it-linux-launch-path SHOULD-4, r2
review NIT-3). Source-level, over every add-on and startup module.
"""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import app_launch  # noqa: E402
from test_native_app_launch import POSIX_PATHS, package  # noqa: E402

# ---- The class guard: every start of the executable carries the child environment ---------------------------------

FOLDERS = ("scripts/addons_core/angelo_agent", "scripts/modules", "scripts/startup", "scripts/addons_core/ui_translate")
# A command builder (module, function) -> where its command is started; that start applies the environment.
BUILDERS = {
    ("job_render_child", "command"): ("job_render_child", "Child.__init__"),
    ("job_render_video", "command"): ("job_render_video", "Encoder.__init__"),
    ("worker_launch", "worker_command"): ("worker_launch", "start_process"),
    ("fab_convert", "command"): ("fab_convert", "run"),
    ("web_environment", "_start_bake"): ("web_environment", "_wait_for_bake"),
    ("screen_play_rendered_anim", "guess_player_path"): ("screen_play_rendered_anim", "PlayRenderedAnim.execute"),
    ("headless_window_busy", "relaunch_command"): ("headless_window_busy", "_restart"),   # The person's launch again.
}
# Starts that are not Angelo's to give an environment, with the reason.
NOT_A_START = {
    ("update_repo", "UI_OT_i18n_updatetranslation_work_repo.execute"):
        "upstream's translation developer tool (ui_translate, off by default): it builds the POT in its own "
        "environment, never at an agent's request",
}
START_CALLS = {"Popen", "run", "call", "check_call", "check_output", "popen", "launch", "job_run", "start_process"}


def _name(node):
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None


def _executable(node, aliases, executable_functions):
    """``bpy.app.binary_path``, ``str``/``Path``/``os.path.realpath`` of it, a function that returns it, or a name
    bound to one of those in the same function."""
    if isinstance(node, ast.Call) and len(node.args) == 1 and ast.unparse(node.func) in {"str", "Path",
                                                                                     "os.path.realpath"}:
        return _executable(node.args[0], aliases, executable_functions)
    if isinstance(node, ast.Call) and _name(node.func) in executable_functions and not node.args:
        return True
    return (isinstance(node, ast.Attribute) and node.attr == "binary_path") or \
        (isinstance(node, ast.Name) and node.id in aliases)


def _functions(tree):
    """(qualname, node) of every function, methods as Class.method."""
    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + child.name
                yield name, child
                yield from walk(child, name + ".")
            elif isinstance(child, ast.ClassDef):
                yield from walk(child, prefix + child.name + ".")
            else:
                yield from walk(child, prefix)
    yield from walk(tree, "")


_PARSED = []


def _sources():
    """(path, tree) of every add-on source, parsed once per test process."""
    if not _PARSED:
        _PARSED.extend(_parse())
    return iter(_PARSED)


def _parse():
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*.py")):
            if "/tests/" in path.as_posix():
                continue
            try:
                yield path, ast.parse(path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue


_SCANNED = []


def _scan():
    if not _SCANNED:
        _SCANNED.append(scan())
    return _SCANNED[0]


def scan():
    """({(module, qualname): [(line, text)]} of every list, tuple or start call whose first item is the executable,
    {(module, qualname): whether the function applies child_environment})."""
    trees = list(_sources())
    executable_functions, applying = set(), set()
    for _path, tree in trees:
        for _qualname, node in _functions(tree):
            returns = [sub.value for sub in ast.walk(node) if isinstance(sub, ast.Return) and sub.value is not None]
            if returns and all(isinstance(value, ast.Attribute) and value.attr == "binary_path" for value in returns):
                executable_functions.add(node.name)   # angelo_binary(), _binary(), default_binary() ...
            if any(isinstance(sub, ast.Call) and _name(sub.func) == "child_environment" for sub in ast.walk(node)):
                applying.add(node.name)   # app_launch's own, and wrappers (_child_environment, _probe_environment)
    starts, applies = {}, {}
    for path, tree in trees:
        for qualname, node in _functions(tree):
            aliases = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assign) and _executable(sub.value, aliases, executable_functions):
                    aliases.update(target.id for target in sub.targets if isinstance(target, ast.Name))
            calls = {_name(sub.func) for sub in ast.walk(node) if isinstance(sub, ast.Call)}
            applies[(path.stem, qualname)] = bool(calls & ({"child_environment"} | applying))
            for sub in ast.walk(node):
                first = None
                if isinstance(sub, (ast.List, ast.Tuple)) and sub.elts:
                    first = sub.elts[0]
                elif isinstance(sub, ast.Call) and _name(sub.func) in START_CALLS and sub.args:
                    first = sub.args[0]
                if first is not None and _executable(first, aliases, executable_functions):
                    starts.setdefault((path.stem, qualname), []).append((sub.lineno, ast.unparse(sub)[:100]))
    return starts, applies


def _derived(value, bound, applying):
    """Whether ``value`` is ``child_environment(...)`` (or a wrapper that applies it) or a name bound to one."""
    if isinstance(value, ast.Call):
        return _name(value.func) in {"child_environment"} | applying
    return isinstance(value, ast.Name) and value.id in bound


def env_of_starts(applying):
    """{(module, qualname): [(line, text)]} of every start call (START_CALLS) in a function that starts the executable
    or is a BUILDERS start, whose environment is not what ``child_environment`` returned (NIT-3): ``env=`` from such a
    call, a name bound to one, or ``**options`` whose dict carries one."""
    starters = {start for start in BUILDERS.values()}
    direct = set(_scan()[0])
    wrong = {}
    for path, tree in _sources():
        for qualname, node in _functions(tree):
            key = (path.stem, qualname)
            if key not in starters and key not in direct or key in NOT_A_START:
                continue
            bound, dicts = set(), set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                    if _derived(sub.value, bound, applying):
                        bound.add(sub.targets[0].id)
                    elif isinstance(sub.value, ast.Dict) and any(
                            isinstance(k, ast.Constant) and k.value == "env" and _derived(v, bound, applying)
                            for k, v in zip(sub.value.keys, sub.value.values)):
                        dicts.add(sub.targets[0].id)
                    elif isinstance(sub.value, ast.Call) and _name(sub.value.func) == "dict" and any(
                            kw.arg == "env" and _derived(kw.value, bound, applying) for kw in sub.value.keywords):
                        dicts.add(sub.targets[0].id)   # options = dict(options, env=child_environment(...))
            for sub in ast.walk(node):
                if not (isinstance(sub, ast.Call) and _name(sub.func) in START_CALLS and sub.args):
                    continue
                env = next((kw.value for kw in sub.keywords if kw.arg == "env"), None)
                spread = [kw.value for kw in sub.keywords if kw.arg is None]
                if (env is not None and _derived(env, bound, applying)) or \
                        any(isinstance(value, ast.Name) and value.id in dicts for value in spread):
                    continue
                if env is None and not spread and key not in direct:
                    continue   # a start of something else in a BUILDERS start function (judged by its own args)
                wrong.setdefault(key, []).append((sub.lineno, ast.unparse(sub)[:100]))
    return wrong


def parameter_builders():
    """{(module, qualname)} of every function building a list or tuple whose first item is one of its parameters and
    called somewhere with the executable at that parameter (NIT-3: such a builder is caught only when listed)."""
    trees = list(_sources())
    executable_functions = set()
    candidates = {}
    for path, tree in trees:
        for qualname, node in _functions(tree):
            returns = [sub.value for sub in ast.walk(node) if isinstance(sub, ast.Return) and sub.value is not None]
            if returns and all(isinstance(value, ast.Attribute) and value.attr == "binary_path" for value in returns):
                executable_functions.add(node.name)
            params = [arg.arg for arg in node.args.args]
            unpacked = {id(sub.value) for sub in ast.walk(node)   # a, b = x, y: values, not a command
                        if isinstance(sub, ast.Assign) and any(isinstance(t, ast.Tuple) for t in sub.targets)}
            for sub in ast.walk(node):
                if id(sub) in unpacked:
                    continue
                if isinstance(sub, (ast.List, ast.Tuple)) and sub.elts and isinstance(sub.elts[0], ast.Name) \
                        and sub.elts[0].id in params:
                    position = params.index(sub.elts[0].id) - (1 if params and params[0] in ("self", "cls") else 0)
                    candidates.setdefault(node.name, set()).add(((path.stem, qualname), position, sub.elts[0].id))
    found = set()
    for path, tree in trees:
        for _qualname, node in _functions(tree):
            aliases = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assign) and _executable(sub.value, aliases, executable_functions):
                    aliases.update(target.id for target in sub.targets if isinstance(target, ast.Name))
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call):
                    continue
                for key, position, param in candidates.get(_name(sub.func), ()):
                    given = [kw.value for kw in sub.keywords if kw.arg == param]
                    given += sub.args[position:position + 1] if 0 <= position < len(sub.args) else []
                    if any(_executable(value, aliases, executable_functions) for value in given):
                        found.add(key)
    return found


class EveryStartCarriesTheChildEnvironment(unittest.TestCase):
    """The class guard (break-it-linux-launch-path SHOULD-4): every list or tuple whose first item is the executable
    (an alias, a ``str``/``Path`` of it, a function returning it), and every start call given it, sits in a function
    that applies ``app_launch.child_environment``, or in a command builder whose start does."""

    def test_every_start_of_the_executable_applies_child_environment(self):
        starts, applies = scan()
        missing = []
        for key, sites in sorted(starts.items()):
            if key in NOT_A_START:
                continue
            start = BUILDERS.get(key, key)
            if not applies.get(start):
                missing.append("%s.%s (started in %s.%s) line %d: %s" % (key + start + sites[0]))
        self.assertEqual(missing, [], "another Angelo starts as bpy.app.binary_path with env=app_launch."
                                      "child_environment(...) where it is started (or a BUILDERS entry naming that)")

    def test_each_start_passes_what_child_environment_returned(self):
        applying = {name for (_module, qualname), applied in _scan()[1].items() if applied
                    for name in [qualname.rsplit(".", 1)[-1]] if name.startswith("_") and "environment" in name}
        self.assertEqual(env_of_starts(applying), {}, "a start that applies child_environment somewhere in the "
                                                      "function but passes another environment")

    def test_every_builder_taking_the_executable_is_listed(self):
        missing = sorted(parameter_builders() - set(BUILDERS) - set(NOT_A_START))
        self.assertEqual(missing, [], "a function builds a command from the executable it is given: add it to "
                                      "BUILDERS with the function that starts that command")

    def test_the_lists_name_real_places(self):
        starts, applies = scan()
        for builder, start in BUILDERS.items():   # A builder takes the executable as an argument: the builder test
            self.assertIn(builder, applies, "a BUILDERS entry that is no function any more")   # pins its argv[0].
            self.assertTrue(applies.get(start), "a BUILDERS start that is gone or applies nothing: %s" % (start,))
        for key in NOT_A_START:
            self.assertIn(key, starts, "a NOT_A_START entry that starts nothing any more")

    def test_no_start_runs_the_shell_launcher(self):
        hits = [str(path.relative_to(ROOT)) for path, tree in _sources()
                for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "launch_path"]
        self.assertEqual(hits, [], "starts never go through the launcher's shell (app_launch.launcher is for "
                                   "programs outside Angelo)")

    def test_the_command_builders_start_the_checked_executable(self):
        """argv[0] is the very file owned_paths.require_runnable judges: bpy.app.binary_path."""
        from angelo_agent import fab_convert, job_render_child, job_render_video, worker_launch
        with tempfile.TemporaryDirectory() as tmp:
            binary = str(package(tmp) / "blender")
            commands = {
                "fab_convert": fab_convert.command(binary, "job.json", "result.json", tmp, platform="linux"),
                "job_render_child": job_render_child.command(binary, "copy.blend", {}),
                "job_render_video": job_render_video.command(binary, {}),
                "worker_launch": worker_launch.worker_command(binary, "worker.py", "part.blend", "channel", "private"),
            }
            for name, command in commands.items():
                self.assertEqual(command[0], binary, name)

    @POSIX_PATHS
    def test_a_worker_start_carries_the_environment(self):
        from angelo_agent import worker_launch
        seen = {}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(worker_launch.subprocess, "Popen", lambda cmd, **kw: seen.update(kw)), \
                mock.patch.dict(os.environ, {app_launch.LAUNCH_PRELOAD: "placeholder"}):
            binary = str(package(tmp) / "blender")
            bundled = Path(binary).parent / "lib" / "libtbb.so.12"
            bundled.write_bytes(b"\x7fELF")
            os.environ[app_launch.LAUNCH_PRELOAD] = str(bundled)
            worker_launch.start_process([binary, "--background"], {"env": {"HOME": "/h"}}, "linux")
            self.assertEqual(seen["env"]["LD_PRELOAD"], str(bundled))
            self.assertTrue(seen["env"]["LD_LIBRARY_PATH"].startswith(str(Path(binary).parent / "lib")))
            self.assertEqual(seen["env"]["HOME"], "/h")


if __name__ == "__main__":
    unittest.main()
