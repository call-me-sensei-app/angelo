# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which add-on a live trial's Angelo side imports: this checkout's, or the app's own.

``eval_live_agent.py`` refuses a run whose checkout add-on is not the app's bundled one (``bench_addon_pin``), and
``--allow-addon-mismatch`` runs it anyway "to test the app as it is". The session used to put the checkout's
``scripts/addons_core`` first on ``sys.path`` and enable the add-on from there whatever that flag said, so an
overridden run tested the checkout's Python on the app's binary while its warning said the results were the app's:
an A/B's "before" arm (an older app) ran the change under test (bake lane, 2026-11-27; 20 saved trials of four
lanes). Now the harness names the source in ``ENV`` and the session follows it:

* ``CHECKOUT`` when the checkout's add-on is the app's bundled one (the normal run; both are the same files);
* ``APP`` when the run went ahead on a mismatch: the checkout's add-on stays off ``sys.path`` and the app's bundled
  one is enabled, as the flag's text says.

The session then checks the imported ``angelo_agent`` came from where it was asked to (``loaded_problem``) and ends
the trial with the reason when it did not.

The class is every process a launcher starts inside an app, not one session: under ``--factory-startup`` only Angelo's
own system startup module has imported ``angelo_agent`` (the app's copy, ``started_from_app``) when a ``--python``
script runs, and the suites, drivers and probes put the checkout's
``scripts/addons_core`` on ``sys.path`` before they import it. So every launcher names the source (``child_env``,
``export``) and every in-app script that puts the checkout first honours it: through ``suite_isolation`` (which each
suite and driver imports first) or by calling ``install`` itself, whose import finder resolves ``angelo_agent`` from
that source whatever ``sys.path`` says (its submodules follow the package). Nothing is guessed: with no source named,
a process imports the checkout's add-on only when it is the app's bundled one (about 0.3 s to compare), and on a
mismatch it stops and asks for ``ANGELO_EVAL_ADDON=app`` (the app as it ships) or ``=checkout`` (this checkout's add-on
on that app's binary). ``run_native_suites --allow-addon-mismatch`` names ``checkout`` unless told otherwise, as its
warning says; a live trial on that flag names ``app``. ``test_native_eval_addon_source`` lists every launcher and every
such script and fails on one that does neither. A launch without ``--factory-startup`` (a first launch) has the app
enable its bundled add-on at startup, before any script runs: that copy is used for a checkout run only when it is
the checkout's file for file (``startup_twin``), and any other already-loaded copy stops the process with the reason.
Contract: doc/angelo/oneshot_tests.rst, "Pinned run worktrees".
"""

import importlib.abc
import importlib.machinery
import os
import sys
from pathlib import Path

CHECKOUT_ROOT = Path(__file__).resolve().parents[3]

ENV = "ANGELO_EVAL_ADDON"
CHECKOUT, APP = "checkout", "app"


def choose(matches_app):
    """The source for a trial whose checkout add-on does (or does not) match the app's bundled one."""
    return CHECKOUT if matches_app else APP


def session_paths(here, source):
    """What the session puts first on ``sys.path`` inside the app: the harness folder (``here``) always, and the
    checkout's ``scripts/addons_core`` only when the trial runs the checkout's add-on."""
    here = Path(here)
    harness = [str(here)]
    return ([str(here.parents[2] / "scripts" / "addons_core")] if source == CHECKOUT else []) + harness


def loaded_problem(module_file, source, checkout_root):
    """None when the imported add-on (``angelo_agent.__file__``) is the one ``source`` names, else the reason."""
    checkout_addons = (Path(checkout_root) / "scripts" / "addons_core").resolve()
    loaded = Path(module_file).resolve()
    from_checkout = loaded.is_relative_to(checkout_addons)
    if source == APP and from_checkout:
        return "the trial was to run the app's own add-on but imported this checkout's (%s)" % loaded
    if source == CHECKOUT and not from_checkout:
        return "the trial was to run this checkout's add-on but imported another (%s)" % loaded
    if source not in (CHECKOUT, APP):
        return "unknown add-on source %r" % (source,)
    return None


def from_app_bundle(module_file, binary):
    """Whether ``module_file`` lies in the app's own bundled ``addons_core`` (what its startup imports)."""
    import native_addon_guard as guard
    scripts = guard.bundled_scripts(binary) if binary else None
    return scripts is not None and Path(module_file).resolve().is_relative_to((Path(scripts) / "addons_core").resolve())


def startup_twin(module_file, binary, root=CHECKOUT_ROOT):
    """Whether ``angelo_agent`` was imported (``module_file``) from the app's own bundled add-on, and that add-on is
    this checkout's file for file (``native_addon_guard.check``). A launch without ``--factory-startup`` (a first
    launch, the default chat) enables the add-on at startup, before any ``--python`` script can choose a source
    (first_launch_frames on release f674a359160, 2026-11-28); the copy it loaded is the checkout's code only then."""
    import native_addon_guard as guard
    return from_app_bundle(module_file, binary) and bool(guard.check(binary, root)["matches"])


STARTUP_LOADED = ("angelo_agent was imported from %s by the app's own startup, "
                  "before the %s add-on could be chosen, and that copy is not this checkout's: run it with %s=app to "
                  "test the app as it ships, or on an app built from this checkout")


UNNAMED = ("this app's bundled add-on is not this checkout's (%s), and nothing named which one its processes import: "
           "set %s=app to test the app as it ships, or %s=checkout to run this checkout's add-on on that app's binary")


def source_for(binary, root=CHECKOUT_ROOT, environ=None):
    """The source a process started on ``binary`` imports: the one ``environ`` (default ``os.environ``) names, else the
    checkout's add-on when it is the app's bundled one, or for a binary with no Angelo add-on (stock Blender, whose
    scripts never import it). Raises SystemExit on an unknown name, and on a mismatch nobody named (``UNNAMED``)."""
    environ = os.environ if environ is None else environ
    if (named := environ.get(ENV)) is not None:
        if named not in (CHECKOUT, APP):
            raise SystemExit("unknown add-on source %r in %s (app or checkout)" % (named, ENV))
        return named
    import native_addon_guard as guard
    if guard.bundled_scripts(binary) is None or guard.check(binary, root)["matches"]:
        return CHECKOUT
    raise SystemExit(UNNAMED % (binary, ENV, ENV))


def export(binary, environ=None, root=CHECKOUT_ROOT):
    """Name the source for every app this launcher starts on ``binary`` (in ``environ``, default ``os.environ``, which
    the launcher's children inherit or copy); the source named."""
    environ = os.environ if environ is None else environ
    environ[ENV] = source_for(binary, root, environ)
    return environ[ENV]


def child_env(env, binary, root=CHECKOUT_ROOT):
    """A copy of ``env`` (the environment a launcher starts an app on ``binary`` with) naming the add-on source."""
    return dict(env, **{ENV: source_for(binary, root, env)})


class _Finder(importlib.abc.MetaPathFinder):
    """Resolves the top-level ``angelo_agent`` from one folder only; everything else is left to the other finders."""

    def __init__(self, folder):
        self.folder = str(folder)

    def find_spec(self, fullname, path=None, target=None):
        if fullname != "angelo_agent":
            return None
        return importlib.machinery.PathFinder.find_spec(fullname, [self.folder])


def install(environ=None, app_scripts=None, binary=None):
    """In the app: make ``angelo_agent`` import from the source the launcher named, whatever ``sys.path`` says, and
    return the folder it imports from. A process started by hand (no source named) decides here as a launcher would
    (``source_for``: the app's binary, ``binary`` or ``bpy.app.binary_path``, against this checkout, about 0.3 s; a
    mismatch stops it) and records the choice in ``environ`` so the processes it starts inherit it. Raises SystemExit
    with the reason when the add-on was already imported from elsewhere."""
    environ = os.environ if environ is None else environ
    import provider_isolation
    if app_scripts is None and binary is None and not provider_isolation.in_blender():
        return None   # A host test importing an app script (bpy stood in): there is no app to import from.
    if binary is None and environ.get(ENV) is None:
        import bpy
        binary = bpy.app.binary_path
    source = environ[ENV] = source_for(binary, environ=environ)
    if source == APP:
        if app_scripts is None:
            import bpy
            app_scripts = bpy.utils.system_resource('SCRIPTS')
        folder = Path(app_scripts) / "addons_core"
    else:
        folder = CHECKOUT_ROOT / "scripts" / "addons_core"
    loaded = sys.modules.get("angelo_agent")
    if loaded is not None and not Path(loaded.__file__).resolve().is_relative_to(folder.resolve()):
        # Already imported by Angelo's own start-up (angelo_addon_servers, every process): that copy serves a checkout
        # run only when it is the checkout's files (started_from_app); anything else stops the process with the reason.
        app = started_from_app(loaded, source, app_scripts, binary)
        if app is None:
            if binary is None:
                import bpy
                binary = bpy.app.binary_path
            if from_app_bundle(loaded.__file__, binary):
                raise SystemExit(STARTUP_LOADED % (loaded.__file__, source, ENV))
            raise SystemExit("angelo_agent was imported from %s before the %s add-on was chosen" % (loaded.__file__,
                                                                                                    source))
        source = environ[ENV] = APP   # This process and those it starts: the same files, one copy.
        folder = app
    if not any(isinstance(finder, _Finder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _Finder(folder))
    return folder


def started_from_app(loaded, source, app_scripts=None, binary=None):
    """The app's ``addons_core`` when Angelo's own start-up imported its add-on before the checkout's was chosen and
    that add-on is this checkout's files, else None. Angelo's system startup module (``scripts/startup/
    angelo_addon_servers.py``) imports the app's ``angelo_agent`` in every process, ``--factory-startup`` included,
    before any ``--python`` script, so a ``CHECKOUT`` process finds it there; it is chosen only when the two match
    (``source_for``), so running the app's copy tests the checkout's code with no mix. A named ``checkout`` on a
    mismatch still stops (about 0.3 s to compare, only on this path)."""
    if source != CHECKOUT:
        return None
    if app_scripts is None or binary is None:
        import bpy
        app_scripts = bpy.utils.system_resource('SCRIPTS') if app_scripts is None else app_scripts
        binary = bpy.app.binary_path if binary is None else binary
    folder = Path(app_scripts) / "addons_core"
    if not Path(loaded.__file__).resolve().is_relative_to(folder.resolve()):
        return None
    import native_addon_guard as guard
    # The folder it was imported from, never the bundle's newest version folder (delta review of 1cf0673c950, N5).
    return folder if guard.check(binary, CHECKOUT_ROOT, scripts=folder.parent)["matches"] else None


def verify(environ=None, checkout_root=CHECKOUT_ROOT):
    """After the first import of ``angelo_agent`` in an app: raise SystemExit with the reason when it did not come from
    the source the launcher named (no source named: nothing to check)."""
    environ = os.environ if environ is None else environ
    source = environ.get(ENV)
    loaded = sys.modules.get("angelo_agent")
    if source is None or loaded is None:
        return None
    problem = loaded_problem(loaded.__file__, source, checkout_root)
    if problem and source == CHECKOUT and checkout_root == CHECKOUT_ROOT:
        import bpy
        if startup_twin(loaded.__file__, bpy.app.binary_path, checkout_root):
            problem = None   # the startup's copy is this checkout's code (``install``)
    if problem:
        raise SystemExit(problem)
    return None


def verified_module_origin(module, *, require_checkout_match=False, require_bundle_match=False):
    """Record a submodule's resolved origin, imported from the folder ``install`` chose, and require the checkout's
    code where it is claimed. Imported from this checkout's own folder (a checkout run, ``--allow-addon-mismatch``,
    a stock Blender binary), the path is the proof: no bundle need match. The app's bundled copy standing in for the
    checkout (a checkout run that adopted the startup's twin, or ``require_checkout_match`` on an app run) must be
    the checkout's files byte for byte. ``require_bundle_match`` asks for that comparison whatever the folder (the
    release launcher's exact-match gate keeps its own check; the 2026-12-01 audit, #311)."""
    import bpy
    import native_addon_guard as guard

    # Reuse the startup selection. If an exact bundled twin was already loaded, install selected APP after checking
    # the actual startup folder's files. A checkout still selected here must also match the running app.
    binary = bpy.app.binary_path
    folder = install(binary=binary).resolve() / "angelo_agent"
    source = os.environ[ENV]
    package_file = Path(sys.modules["angelo_agent"].__file__).resolve()
    module_file = Path(module.__file__).resolve()
    name = module.__name__
    origin = {"source": source, "package": str(package_file), "module": str(module_file)}
    assert name.startswith("angelo_agent.") and sys.modules.get(name) is module, (name, origin)
    relative = Path(*name.split(".")[1:]).with_suffix(".py")
    assert (package_file == folder / "__init__.py" and module_file.is_relative_to(folder)
            and module_file == folder / relative), (name, origin, str(folder))
    on_checkout = folder == (CHECKOUT_ROOT / "scripts" / "addons_core" / "angelo_agent").resolve()
    origin["folder"] = "checkout" if on_checkout else "bundle"
    if (not on_checkout and (source == CHECKOUT or require_checkout_match)) or require_bundle_match:
        comparison = guard.check(binary, CHECKOUT_ROOT, scripts=bpy.utils.system_resource('SCRIPTS'))
        assert comparison["matches"], (origin, comparison["app"], comparison["differing"])
    return origin
