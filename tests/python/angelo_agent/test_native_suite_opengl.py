# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A suite that renders with a GPU-drawn engine is marked ``needs_opengl`` (native_suite_manifest). No Blender.

EEVEE, Workbench and Hydra Storm render through the GPU, and so does ``bpy.ops.render.opengl`` whatever the engine.
On a machine without a GPU (the Windows release builder runs the windowless suites with ``ANGELO_QA_NO_OPENGL``),
such a render is refused (``WM_gpu_is_available``; test_blender_gpu_unavailable proves it on every machine). Before
2.1.0 it ended Blender with an access violation after its OpenGL contexts failed: test_blender_render_region_pixels did
so on build4 (1.0.8, a486d96a9e8) because it was not marked, and test_blender_custom_normals_transform's Workbench
render did so on build4 (1.0.11, 116c309e9f6) and build3 (1.1) while it passed on the T4. 2.3.0's R3 run on build5
refused the Hydra Storm renders of test_blender_native_access and test_blender_confinement_usd_unconfined (Storm was
not in the list, and the second keeps its render in a confined script's string). GPU-less machines are out of scope
for Angelo, so such a suite runs on a GPU machine instead: there it would only show the refusal. A suite never turns
a GPU refusal into a pass: where it runs the GPU is there, and a refusal is a failure.

The check reads every windowless suite's source, and the local test modules it imports. A suite that names a GPU-drawn
engine in code (docstrings and comments do not count; Python a suite runs from a string does), or declares an engine
with ``bl_use_gpu_context``, and refers to a render operator (``bpy.ops.render.render`` or ``bpy.ops.render.opengl``),
or that draws on the GPU itself (``bpy.ops.render.opengl``, the ``gpu`` or ``gpu_extras`` modules, ``GPUOffScreen``),
must be ``needs_opengl``, unless EXEMPT says why it never renders on the GPU. The scan is a heuristic (``source_facts``
names what it does not see); a suite-level skip also skips that suite's checks that need no GPU, which run on the GPU
machines instead. And no windowless suite reads a caught exception's text for a GPU refusal's words (``'<words>' in
str(error)``, directly or through a local), but test_blender_gpu_unavailable, whose subject is the refusal, and the
deliberate reads REFUSAL_READS counts: test_blender_w25_anime passed its EEVEE check that way and
test_blender_parallel_workers its ordinary thumbnail, so a wrong refusal on a GPU machine passed too. That check guards
the idiom, not every way a suite could read an error's text.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import native_suite_manifest as manifest  # noqa: E402

# Every engine Blender draws with the GPU (Hydra Storm included: it is the GPU's own Hydra delegate). Cycles and
# add-on engines (a Python RenderEngine) render without it.
GPU_ENGINES = frozenset({"BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH", "HYDRA_STORM"})
RENDER_OPERATORS = frozenset({"render", "opengl"})
GPU_MODULES = frozenset({"gpu", "gpu_extras"})   # Blender's drawing modules: using one needs an OpenGL context.
# Words without which a string cannot be code that renders or draws: only such strings are parsed as Python.
_EMBEDDED_HINTS = ("render", "gpu", "GPUOffScreen", *GPU_ENGINES)
EXEMPT = {
    "test_blender_sky_light": "renders on Cycles only; its scene helper (sky_light_scenes) can make EEVEE scenes for "
                              "test_blender_sky_light_eevee, which is the suite marked needs_opengl",
    "test_blender_sky_scene_data": "renders nothing: it builds its scenes with sky_light_scenes, whose EEVEE helpers "
                                   "serve test_blender_sky_light_eevee, and reads the scene's data",
    "test_blender_sky_scene_users": "renders nothing: the same scenes as test_blender_sky_scene_data, read as data",
    "test_blender_sky_scene_edges": "renders nothing: the same scenes as test_blender_sky_scene_data, read as data",
    "test_blender_sky_star_keys": "renders on Cycles on the CPU only; its scene helper (sky_light_scenes) can make "
                                  "EEVEE scenes for test_blender_sky_light_eevee, which is marked needs_opengl",
    "test_blender_sky_star_denoise": "renders on Cycles on the CPU only (OpenImageDenoise on the CPU); its scene "
                                     "helper (sky_light_scenes) can make EEVEE scenes for test_blender_sky_light_eevee",
    "test_blender_sky_world_keys": "renders nothing: the sky's keys read as data; its scene helper (sky_light_scenes) "
                                   "can make EEVEE scenes for test_blender_sky_light_eevee",
    "test_blender_light_shared_scenes": "renders nothing: lights and collections across scenes, read as data",
    "test_blender_light_rig_owner": "renders nothing: Light Rig's ownership checks, read as data",
    "test_blender_light_rig_shadow": "renders nothing: Light Rig's shadowed-name refusals and rollback, read as data",
    "test_blender_decals": "renders only with Cycles on the CPU; EEVEE is named by shader_graph and heavy_scene_blend, "
                           "which it reaches through scenario_checks to grade the decal one-shots' closed checks (facts "
                           "read from the scene, never a render)",
    "test_blender_render_extensions": "sets EEVEE and Workbench only to inspect the extension policy; its one render "
                                      "runs on Cycles",
    "test_blender_report_untranslated": "sets Workbench only to leave its probe engine; its renders run on that "
                                        "Python engine",
    "test_blender_autofocus": "renders only with Cycles on the CPU; it sets EEVEE and Workbench only to read which "
                              "surfaces autofocus sees under each engine (no render); EEVEE's renders are "
                              "test_blender_autofocus_eevee's, which is needs_opengl",
    "test_blender_autofocus_bake": "renders only with Cycles on the CPU (its two renders: a multilayer EXR frame and a "
                                   "render in progress); EEVEE and Workbench are named by test_blender_autofocus, whose"
                                   " fixtures it imports",
    "test_blender_gpu_unavailable": "its EEVEE and Workbench renders are refused on purpose: a QA knob makes the GPU "
                                    "context refuse, so it runs on every machine, GPU-less builders included",
}


def _docstrings(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(
                    first.value.value, str):
                found.add(id(first.value))
    return found


def _render_operator(node):
    """``"render"`` or ``"opengl"`` for ``<...>.ops.render.render`` / ``<...>.ops.render.opengl``, called or passed
    on; None for anything else."""
    if (isinstance(node, ast.Attribute) and node.attr in RENDER_OPERATORS
            and isinstance(node.value, ast.Attribute) and node.value.attr == "render"
            and isinstance(node.value.value, ast.Attribute) and node.value.value.attr == "ops"):
        return node.attr
    return None


def _gpu_context_engine(tree):
    """Whether ``tree`` declares a render engine that draws with the GPU context (``bl_use_gpu_context = True``):
    Blender gates such an engine on a usable GPU whatever its name (engine.cc, RE_USE_GPU_CONTEXT)."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if (any(isinstance(target, ast.Name) and target.id == "bl_use_gpu_context" for target in targets)
                    and isinstance(node.value, ast.Constant) and node.value.value is True):
                return True
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "type"
                and len(node.args) == 3 and isinstance(node.args[2], ast.Dict)):   # type(name, bases, namespace)
            namespace = node.args[2]
            if any(isinstance(key, ast.Constant) and key.value == "bl_use_gpu_context"
                   and isinstance(value, ast.Constant) and value.value is True
                   for key, value in zip(namespace.keys, namespace.values)):
                return True
    return False


# Calls that run their first argument as Python (a confined agent script, the suite's own exec): a one-line script
# passed to one is code, though a one-line string elsewhere (a check's label) is not.
RUNNERS = frozenset({"run", "exec", "run_script", "execute", "_angelo_call"})


def _runner_arguments(tree):
    """``id`` of every string passed first to a call named in RUNNERS."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name in RUNNERS:
                found.add(id(node.args[0]))
    return found


def _embedded(text, run=False):
    """``text`` parsed as the Python a suite runs from a string (a confined script), or None: prose, a quoted
    diagnostic or a fragment that is no Python is never code, and a comment inside the script never counts. A script
    spans lines, or is a one-line string literal passed as the first positional argument to a recognized runner
    (``RUNNERS``: ``run``, ``exec``, ``run_script``, ``execute``, ``_angelo_call``; ``run=True``); any other one-line
    string, a check's label above all (``check("bpy.ops.render.opengl()", ok)``), is never taken for one."""
    if ("\n" not in text and not run) or not any(hint in text for hint in _EMBEDDED_HINTS):
        return None
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    return tree


def source_facts(source, embedded=False):
    """(names a GPU-drawn engine in code, refers to a render operator, draws on the GPU itself, local modules it
    imports) of one module. Drawing itself is ``render.opengl``, importing a GPU module, or naming ``GPUOffScreen``.
    A GPU-drawn engine is a stock one by name, or an engine declared with ``bl_use_gpu_context``. Code the module
    keeps in a string and runs counts as its code (``_embedded``), once: its imports are not followed. A heuristic:
    what it does not see (a helper outside this folder or in a package, an image's ``gl_load``, a light probe bake, a
    viewport capture through the product's helpers, a child process's renders, a render that keeps the default
    engine, EEVEE, without naming it: test_blender_video_card_picture's renders are the Sequencer's) a suite
    declares itself (``needs_opengl``)."""
    tree = source if isinstance(source, ast.AST) else ast.parse(source)
    skip = _docstrings(tree)
    gpu_engine = any(isinstance(node, ast.Constant) and node.value in GPU_ENGINES and id(node) not in skip
                     for node in ast.walk(tree)) or _gpu_context_engine(tree)
    operators = {_render_operator(node) for node in ast.walk(tree)} - {None}
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imports.add(node.module.split(".")[0])
    offscreen = any((isinstance(node, ast.Name) and node.id == "GPUOffScreen")
                    or (isinstance(node, ast.Attribute) and node.attr == "GPUOffScreen") for node in ast.walk(tree))
    draws = "opengl" in operators or bool(imports & GPU_MODULES) or offscreen
    render = bool(operators)
    if not embedded:
        runs = _runner_arguments(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
                inner = _embedded(node.value, run=id(node) in runs)
                if inner is not None:
                    facts = source_facts(inner, embedded=True)
                    gpu_engine, render, draws = gpu_engine or facts[0], render or facts[1], draws or facts[2]
    return gpu_engine, render, draws, imports


def renders_on_gpu(script):
    """Whether a suite's script, with the local test modules it imports (transitively), renders on the GPU."""
    gpu_engine = render = draws = False
    pending, seen = [HERE / script], set()
    while pending:
        path = pending.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        names_engine, refers_render, draws_itself, imports = source_facts(path.read_text(encoding="utf-8"))
        gpu_engine, render, draws = gpu_engine or names_engine, render or refers_render, draws or draws_itself
        pending.extend(HERE / (name + ".py") for name in imports)
    return draws or (gpu_engine and render)


# The refusal's own words (WM_gpu_unavailable_message), as suites matched them in an error's text.
# The refusals' own words: WM_gpu_unavailable_message ("... graphics card (GPU) ...") and a worker's offscreen refusal
# (remote_executor: "... cannot draw offscreen pictures ..."). "gpu" alone counts only as the whole searched text.
REFUSAL_WORD = "gpu"
REFUSAL_PHRASES = ("graphics card", "cannot draw offscreen")
# Suites that read the refusal's text on purpose, with how many such reads (None: any) and why. Every other read is
# a suite passing on a refusal where it runs with a GPU.
REFUSAL_READS = {
    "test_blender_gpu_unavailable": (None, "the refusal is its subject: a QA knob makes the GPU context refuse"),
    "test_blender_parallel_workers": (1, "its forced offscreen failure (ANGELO_QA_GPU_PROBE_CRASH) checks the "
                                         "refusal's text; its ordinary picture must be drawn"),
}


def _refusal_words(text):
    lowered = text.lower()
    return lowered == REFUSAL_WORD or any(phrase in lowered for phrase in REFUSAL_PHRASES)


def _errors(tree):
    """Names that hold a caught exception: ``except ... as name``, and plain aliases of one (``refused = error``)."""
    names = {node.name for node in ast.walk(tree) if isinstance(node, ast.ExceptHandler) and node.name}
    for _ in range(2):   # An alias of an alias.
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name) and node.value.id in names:
                names.update(target.id for target in node.targets if isinstance(target, ast.Name))
    return names


def _is_text_of(node, errors, texts):
    """Whether ``node`` holds ``str(<caught exception>)``, or names a local assigned from one (``texts``)."""
    return any((isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "str" and sub.args
                and isinstance(sub.args[0], ast.Name) and sub.args[0].id in errors)
               or (isinstance(sub, ast.Name) and sub.id in texts) for sub in ast.walk(node))


def gpu_refusal_reads(source):
    """How many times ``source`` tests a caught exception's text for the refusals' words: ``'<words>' in
    str(error)`` (lowered or not), directly or through a local assigned from it. An idiom scan: a helper that
    reads the text elsewhere is not traced."""
    tree = ast.parse(source)
    errors, texts = _errors(tree), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_text_of(node.value, errors, ()):
            texts.update(target.id for target in node.targets if isinstance(target, ast.Name))
    reads = 0
    for node in ast.walk(tree):
        if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str)
                and any(isinstance(op, ast.In) for op in node.ops) and _refusal_words(node.left.value)
                and any(_is_text_of(right, errors, texts) for right in node.comparators)):
            reads += 1
    return reads


def reads_gpu_refusal(source):
    return gpu_refusal_reads(source) > 0


def windowless():
    """The suites the runner starts without a window: the ones a machine without OpenGL runs."""
    return [suite for suite in manifest.SUITES if not suite.host_args and not suite.needs_window]


class GpuRenderNeedsOpenGLTests(unittest.TestCase):
    def test_a_windowless_suite_that_renders_on_the_gpu_is_marked_needs_opengl(self):
        unmarked = [suite.name for suite in windowless()
                    if not suite.needs_opengl and suite.name not in EXEMPT and renders_on_gpu(suite.script)]
        self.assertEqual(unmarked, [], "these suites render with EEVEE, Workbench, Hydra Storm or a GPU-context "
                                       "engine, or draw with render.opengl or the gpu module: mark them "
                                       "needs_opengl in native_suite_manifest.py, or say in EXEMPT why they never do")

    def test_no_suite_passes_on_the_gpu_refusal(self):
        readers = {}
        for suite in windowless():
            reads = gpu_refusal_reads((HERE / suite.script).read_text(encoding="utf-8"))
            allowed = REFUSAL_READS.get(suite.name.split("@")[0], (0, ""))[0]
            if reads and allowed is not None and reads != allowed:
                readers[suite.name] = reads
        self.assertEqual(readers, {}, "these suites read an error's text for a GPU refusal (count): a suite that "
                                      "renders on the GPU is needs_opengl and fails on a refusal, never passes; "
                                      "a deliberate read of a forced refusal is listed in REFUSAL_READS")
        caught = "try:\n    go()\nexcept RuntimeError as err:\n    refused = err\n"
        self.assertTrue(reads_gpu_refusal(caught + "ok = 'graphics card' in str(err).lower()\n"))
        self.assertTrue(reads_gpu_refusal(caught + "ok = 'gpu' in str(err)\n"))
        self.assertTrue(reads_gpu_refusal(caught + "ok = 'cannot draw offscreen pictures' in str(refused)\n"))
        self.assertTrue(reads_gpu_refusal(caught + "text = str(err).lower()\nok = 'graphics card' in text\n"))
        self.assertFalse(reads_gpu_refusal(caught + "ok = 'gpu' in names\n"))
        self.assertFalse(reads_gpu_refusal(caught + "ok = 'gpu' in str(device)\n"))   # Not an error's text.
        for name, (count, reason) in REFUSAL_READS.items():
            self.assertTrue(reason)
            if count is not None:
                self.assertEqual(gpu_refusal_reads((HERE / (name + ".py")).read_text(encoding="utf-8")), count, name)

    def test_every_exemption_is_still_needed(self):
        suites = {suite.name: suite for suite in windowless()}
        for name, reason in EXEMPT.items():
            self.assertIn(name, suites, name)
            self.assertTrue(reason)
            self.assertFalse(suites[name].needs_opengl, "%s is needs_opengl: drop its exemption" % name)
            self.assertTrue(renders_on_gpu(suites[name].script), "%s no longer looks like it renders on the GPU" % name)

    def test_the_scan_sees_gpu_renders_and_ignores_prose(self):
        self.assertTrue(renders_on_gpu("test_blender_render_region_pixels.py"))
        self.assertTrue(renders_on_gpu("test_blender_custom_normals_transform.py"))   # Workbench (build4, 1.0.11).
        render = "import bpy\nbpy.ops.render.render()\n"
        self.assertEqual(source_facts(render + "scene.render.engine = 'BLENDER_EEVEE'\n")[:3], (True, True, False))
        self.assertEqual(source_facts(render + "scene.render.engine = 'BLENDER_WORKBENCH'\n")[:3], (True, True, False))
        self.assertEqual(source_facts(render + "scene.render.engine = 'HYDRA_STORM'\n")[:3], (True, True, False))
        self.assertEqual(source_facts('"""Renders with BLENDER_EEVEE."""\n' + render)[:3], (False, True, False))
        self.assertEqual(source_facts("run(bpy.ops.render.opengl, 'BLENDER_EEVEE_NEXT')\n")[:3], (True, True, True))
        self.assertEqual(source_facts("scene.render.engine = 'CYCLES'\nbpy.ops.render.render()\n")[:3],
                         (False, True, False))
        # The OpenGL operator draws on the GPU whatever the scene's engine.
        self.assertEqual(source_facts("scene.render.engine = 'CYCLES'\nbpy.ops.render.opengl()\n")[:3],
                         (False, True, True))
        # Drawing through Blender's gpu modules needs a context too, with no render at all.
        for source in ("import gpu\n", "from gpu.types import GPUOffScreen\n", "from gpu_extras.batch import x\n",
                       "def f():\n    import gpu\n    gpu.state.blend_set('ALPHA')\n",
                       "offscreen = something.GPUOffScreen(64, 64)\n"):
            self.assertEqual(source_facts(source)[:3], (False, False, True), source)
        self.assertEqual(source_facts('"""Draws with gpu."""\nimport bpy\n')[:3], (False, False, False))
        # Code a suite runs from a string (a confined script) counts as code; prose in a string does not.
        confined = 'run("scene.render.engine = \'HYDRA_STORM\'\\n" "result = str(bpy.ops.render.render())")\n'
        self.assertEqual(source_facts(confined)[:3], (True, True, False))
        self.assertEqual(source_facts('run("import gpu\\nx = 1")\n')[:3], (False, False, True))
        self.assertEqual(source_facts('check("renders with HYDRA_STORM and the gpu", ok)\n')[:3], (False, False, False))
        # A quoted diagnostic is no code; a comment inside a script never supplies an engine.
        self.assertEqual(source_facts('fail("bpy.ops.render.opengl() must be refused")\n')[:3], (False, False, False))
        script = 'run("# scene.render.engine = \'BLENDER_EEVEE\'\\nbpy.ops.render.render()")\n'
        self.assertEqual(source_facts(script)[:3], (False, True, False))
        # An engine that draws with the GPU context is gated on a GPU whatever its name (native_access_engines).
        engine = "class E(bpy.types.RenderEngine):\n    bl_use_gpu_context = True\n\n\nbpy.ops.render.render()\n"
        self.assertEqual(source_facts(engine)[:3], (True, True, False))
        self.assertEqual(source_facts(engine.replace("True", "False"))[:3], (False, True, False))
        made = 'E = type("E", (bpy.types.RenderEngine,), {"bl_use_gpu_context": True})\nbpy.ops.render.render()\n'
        self.assertEqual(source_facts(made)[:3], (True, True, False))
        data = 'settings = {"bl_use_gpu_context": True}\nbpy.ops.render.render()\n'   # Data, not an engine class.
        self.assertEqual(source_facts(data)[:3], (False, True, False))
        # A one-line script handed to a runner is code; the same text as a check's label is not.
        self.assertEqual(source_facts('run("bpy.ops.render.opengl()", "draw")\n')[:3], (False, True, True))
        self.assertEqual(source_facts('check("bpy.ops.render.opengl()", ok)\n')[:3], (False, False, False))
        self.assertTrue(source_facts((HERE / "native_access_engines.py").read_text(encoding="utf-8"))[0])
        self.assertTrue(renders_on_gpu("test_blender_confinement_usd_unconfined.py"))   # build5, R3 (2.3.0).
        self.assertTrue(renders_on_gpu("test_blender_native_access.py"))                # its Storm case, likewise.


if __name__ == "__main__":
    unittest.main()
