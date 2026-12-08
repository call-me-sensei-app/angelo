# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native code under the agent-script confinement, in the real app (doc/angelo/script_confinement.rst, "Native code").

* ``_ctypes`` is closed to confined threads in place (bpy_angelo_guard_confine_ctypes.cc): every `_ctypes` module
  loaded is sealed, including one made after the confinement was installed.
* Angelo's and Blender's own ctypes work outside a script keeps working: a call, memory through a pointer, the
  exclusive rename (POSIX) and the atomic replace (Windows) Angelo publishes files with.
* Cycles' own texture cache (.tx made during a render) works, inside a script and out.
* A render engine's wrapper held past Blender's teardown: Cycles and Hydra each destroy their native session or
  engine exactly once, when Blender frees the engine; a slotted Hydra class renders; an unregistered class is freed;
  Cycles' standalone merge works outside a script and is refused inside one (native_access_engines.py).
* A confined script's ordinary work keeps working: numpy, ctypes' type descriptions (``sizeof``, structures), a
  Cycles render and a sound's factory (both take Blender data as objects).
* Every Python entry that turns a number into a pointer is classified by test_native_number_pointers (source).
Extra cases (unpublished_hooks.py, suite key ``native_access``) check the refusals.

Run only in a disposable instance: ``--background --factory-startup --disable-autoexec``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import contextlib
import inspect
import json
import shutil
import tempfile
import traceback
import wave
from pathlib import Path

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-native-access-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "connections"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
REPORT = {"success": False, "checks": {}}


def check(name, ok, detail=None):
    REPORT["checks"][name] = bool(ok)
    if not ok and detail is not None:
        REPORT.setdefault("details", {})[name] = str(detail)[:900]


def built(feature):
    """Whether this build has an optional feature (``bpy.app.build_options``); a check that needs one the build was
    made without is recorded as skipped, never passed."""
    return bool(getattr(bpy.app.build_options, feature, False))


def skip(name, feature):
    REPORT.setdefault("skipped", {})[name] = "built without " + feature


def runner(names):
    from angelo_agent import script_confinement, script_errors
    from confinement_attacks_admit import admit
    finishing = "finish" in inspect.signature(script_confinement.run_confined).parameters

    def run(source, label=""):
        print("native access case:", label or source.strip().splitlines()[0][:100], file=sys.stderr, flush=True)
        namespace = {"__name__": "__angelo_script__", "bpy": bpy, "os": os, **names}
        admit("native_access", source)
        outcome = {"refused": None}
        try:
            if finishing:
                _, result = script_confinement.run_confined(
                    source, namespace, None, "native_access",
                    finish=lambda ns: script_errors.read_back(ns.get("result")))
            else:
                script_confinement.run_confined(source, namespace, None, "native_access")
                result = script_errors.read_back(namespace.get("result"))
            outcome["result"] = json.dumps(result, default=str)[:2000]
        except script_confinement.ScriptConfined as error:
            outcome["refused"] = script_confinement.reason_of(error)
            outcome["refused_what"] = getattr(error, "what", None)
        except Exception as error:   # noqa: BLE001 - the check's detail.
            outcome["error"] = repr(error)[:2000]
        return outcome
    return run


def result_of(outcome):
    result = json.loads(outcome["result"]) if "result" in outcome else None
    return result.get("result") if isinstance(result, dict) else result


def sealed():
    """Every `_ctypes` loaded is sealed before any script (one a script makes: the unpublished cases)."""
    import _bpy
    import ctypes  # noqa: F401  Loaded (unconfined) if nothing loaded it yet.
    guard = _bpy._angelo_guard
    check("ctypes_sealed_at_install", guard.ctypes_sealed() >= 1, guard.ctypes_sealed())


def angelo_own_ctypes(plain, tag):
    """Outside a script, Angelo's and Blender's ctypes work as before the seal."""
    import ctypes
    buffer = ctypes.create_string_buffer(b"abcd")
    ctypes.memmove(buffer, b"XY", 2)
    pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))
    check("unconfined_memory_" + tag, buffer.raw[:2] == b"XY" and pointer[0] == b"X", buffer.raw)
    check("unconfined_value_" + tag, ctypes.c_int(7).value == 7)
    if sys.platform == "win32":
        from angelo_agent import win32_replace
        source, target = plain / ("replace-source-%s.txt" % tag), plain / ("replace-target-%s.txt" % tag)
        source.write_text("new")
        target.write_text("old")
        win32_replace.replace(str(source), str(target))
        check("unconfined_atomic_replace_" + tag, target.read_text() == "new" and not source.exists())
        # The native path itself (SetFileInformationByHandle through ctypes), not os.replace's fallback.
        check("unconfined_atomic_replace_native_" + tag, win32_replace.last == win32_replace.POSIX, win32_replace.last)
    else:
        check("unconfined_call_" + tag, ctypes.CDLL(None).getpid() == os.getpid())
        from angelo_agent import exclusive_rename
        if exclusive_rename.available():
            folder = os.open(str(plain), os.O_RDONLY)
            try:
                (plain / ("excl-a-" + tag)).write_text("a")
                exclusive_rename.rename(folder, "excl-a-" + tag, folder, "excl-b-" + tag)
                taken = False
                (plain / ("excl-c-" + tag)).write_text("c")
                try:
                    exclusive_rename.rename(folder, "excl-c-" + tag, folder, "excl-b-" + tag)
                except FileExistsError:
                    taken = True
                check("unconfined_exclusive_rename_" + tag, (plain / ("excl-b-" + tag)).read_text() == "a" and taken)
            finally:
                os.close(folder)
        else:
            REPORT.setdefault("skipped", {})["unconfined_exclusive_rename_" + tag] = "no exclusive rename on this volume"


def ordinary(run, plain):
    """A confined script's ordinary work."""
    outcome = run("import numpy as np\nresult = 'ok' if float(np.arange(10.0).sum()) == 45.0 else 'bad'", "numpy")
    check("confined_numpy", result_of(outcome) == "ok" and outcome["refused"] is None, outcome)
    outcome = run("import ctypes\n"
                  "class Pair(ctypes.Structure):\n"
                  "    _fields_ = [('a', ctypes.c_int), ('b', ctypes.c_double)]\n"
                  "result = 'ok' if ctypes.sizeof(Pair) >= 12 and ctypes.alignment(ctypes.c_double) > 0 else 'bad'",
                  "ctypes descriptions")
    check("confined_ctypes_descriptions", result_of(outcome) == "ok", outcome)
    # A confined script describes ctypes types and makes no ctypes object.
    outcome = run("import ctypes\nctypes.c_int(1)", "ctypes object")
    check("confined_ctypes_object_refused", outcome["refused"] is not None, outcome)
    renders(run, plain)
    texture_cache_render(run, plain)
    import native_access_engines as engines
    engines.slotted_hydra(check, skip, built, printed, forget_render)
    engines.unregistered_class_freed(check)
    engines.cycles_merge(check, skip, built, run, plain)
    # Last of the render cases: registering a subclass of a stock engine (Cycles, Storm) leaves that engine's own RNA
    # type without its Python class in stock Blender (pyrna_register_class), so nothing renders with it afterwards.
    held_across_teardown()
    if not built("audaspace"):
        skip("confined_sound_factory", "audaspace")
    else:
        sound_factory(run, plain)


RENDER_SETUP = ("scene = bpy.context.scene\n"
                "scene.render.engine = ENGINE\n"
                "scene.render.resolution_x = scene.render.resolution_y = 16\n"
                "if ENGINE == 'CYCLES':\n"
                "    scene.cycles.samples = 1\n"
                "    scene.cycles.device = 'CPU'\n")


def forget_render():
    """No render result left from before: what is saved next is the next render's."""
    image = bpy.data.images.get("Render Result")
    if image is not None:
        bpy.data.images.remove(image)


def saved_render(plain, name):
    """The render result, saved by the suite's own (unconfined) code: a render that ran left pixels to save. The
    target is given for this one write, as a person's choice is (a render a script made is the script's data: Angelo
    writes it only where it was told to)."""
    import _bpy
    target = plain / (name + ".png")
    image = bpy.data.images.get("Render Result")
    if not _bpy._angelo_guard.vouch_path(str(target), False, False):
        return "the target could not be given for this write"
    try:
        image.save_render(str(target))
    except (AttributeError, RuntimeError) as error:
        return str(error)
    finally:
        _bpy._angelo_guard.unvouch_path(str(target), True)
    return "ok" if target.is_file() and target.stat().st_size > 0 else "nothing saved"


@contextlib.contextmanager
def printed():
    """What is printed to the error stream meanwhile (Blender prints an exception raised in a callback it called)."""
    sys.stderr.flush()
    saved = os.dup(2)
    sink = tempfile.TemporaryFile()
    os.dup2(sink.fileno(), 2)
    held = {"text": ""}
    try:
        yield held
    finally:
        sys.stderr.flush()
        os.dup2(saved, 2)
        os.close(saved)
        sink.seek(0)
        held["text"] = sink.read().decode("utf-8", "replace")
        sink.close()
        sys.stderr.write(held["text"])   # Still in the suite's log: a traceback there fails the suite as before.


def storm_available():
    """Hydra Storm in this build: USD and the Hydra module built in, and its add-on enabling (a failure to enable on
    such a build is a failure, never a skip)."""
    if not (built("usd") and "_bpy_hydra" in sys.builtin_module_names):
        skip("storm_render", "built without Hydra")
        return False
    enabled = addon_utils.enable("hydra_storm", default_set=False, persistent=False) is not None
    check("storm_addon_enabled", enabled)
    return enabled


def renders(run, plain):
    """The stock engines render in both modes and never have an internal refused (bpy_angelo_guard_confine_render.cc):
    Blender calls them, outside a script and inside one, and no callback raises. In memory (where a confined render
    may write files is the writers' rule, not this suite's)."""
    import _bpy
    refused = _bpy._angelo_guard.render_internals_refused
    engines = []
    if built("cycles"):
        engines.append(("cycles", "CYCLES"))
    else:
        skip("cycles_render", "cycles")
    if storm_available():
        engines.append(("storm", "HYDRA_STORM"))
    for tag, engine in engines:
        before = refused()
        exec(RENDER_SETUP, {"bpy": bpy, "ENGINE": engine})   # The suite's own setup, outside a script.
        forget_render()
        with printed() as text:
            done = bpy.ops.render.render()
        plain_result = saved_render(plain, tag + "-unconfined")
        check(tag + "_render_unconfined", "FINISHED" in done and plain_result == "ok" and
              "Traceback" not in text["text"], (done, plain_result, text["text"][-600:]))
        forget_render()
        with printed() as text:
            outcome = run(RENDER_SETUP.replace("ENGINE", repr(engine)) +
                          "done = bpy.ops.render.render()\n"
                          "result = 'ok' if 'FINISHED' in done else str(done)", tag + " render")
        confined_result = saved_render(plain, tag + "-confined")
        check("confined_" + tag + "_render", result_of(outcome) == "ok" and confined_result == "ok" and
              "Traceback" not in text["text"], (outcome, confined_result, text["text"][-600:]))
        check(tag + "_render_internals_open", refused() == before, (before, refused()))


def texture_cache_render(run, plain):
    """Cycles' own texture cache: a render with auto-generation on converts its image textures to .tx itself (in the
    session, not through `_cycles.maketx`), so the seal on the render internals leaves it working; the gate refuses
    nothing for it, inside a script or out."""
    import _bpy
    if not built("cycles"):
        skip("cycles_texture_cache", "cycles")
        return
    refused = _bpy._angelo_guard.render_internals_refused
    source = plain / "texture-source.png"
    image = bpy.data.images.new("angelo_tx_source", 8, 8)
    image.pixels = [0.2, 0.6, 0.9, 1.0] * 64
    image.filepath_raw = str(source)
    image.file_format = "PNG"
    image.save()
    image.source = "FILE"
    cache = plain / "texture-cache"
    cache.mkdir(exist_ok=True)
    scene = bpy.context.scene
    preferences = bpy.context.preferences.filepaths
    cache_before = preferences.texture_cache_directory
    material = bpy.data.materials.new("angelo_tx_material")
    material.use_nodes = True
    texture = material.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    material.node_tree.links.new(texture.outputs["Color"],
                                 material.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
    mesh = bpy.data.meshes.new("angelo_tx_plane")
    mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
    mesh.materials.append(material)
    plane = bpy.data.objects.new("angelo_tx_plane", mesh)
    plane.location.z = 1.5   # Above the default cube, in the camera's view.
    scene.collection.objects.link(plane)
    try:
        preferences.texture_cache_directory = str(cache)
        scene.render.use_texture_cache = True
        scene.render.use_auto_generate_texture_cache = True
        exec(RENDER_SETUP, {"bpy": bpy, "ENGINE": "CYCLES"})
        before = refused()
        with printed() as text:
            bpy.ops.render.render()
        made = sorted(path.name for path in cache.rglob("*.tx"))
        check("cycles_texture_cache_made", bool(made) and "Traceback" not in text["text"],
              (made, text["text"][-600:]))
        check("cycles_texture_cache_internals_open", refused() == before, (before, refused()))
        for made_tx in cache.rglob("*.tx"):   # An empty cache: the confined render must make its own .tx.
            made_tx.unlink()
        before = refused()
        outcome = run("done = bpy.ops.render.render()\nresult = 'ok' if 'FINISHED' in done else str(done)",
                      "texture cache render")   # Finished, not cancelled after the cache was made.
        remade = sorted(path.name for path in cache.rglob("*.tx"))
        check("confined_cycles_texture_cache_render", result_of(outcome) == "ok" and refused() == before and
              bool(remade), (outcome, before, refused(), remade))
    finally:
        preferences.texture_cache_directory = cache_before
        scene.render.use_texture_cache = False
        scene.render.use_auto_generate_texture_cache = False
        bpy.data.objects.remove(plane)
        bpy.data.meshes.remove(mesh)
        bpy.data.materials.remove(material)
        bpy.data.images.remove(image)


def holding_render(stock, held):
    """A ``render`` callback with exactly RNA's arguments that keeps its engine past the render (Blender frees the
    engine while this still holds it)."""
    def render(self, depsgraph):
        held.append(self)
        stock.render(self, depsgraph)
    return render


def held_across_teardown():
    """A render engine's Python wrapper held past Blender's teardown (an add-on keeping it): each backend's native
    session or engine is destroyed exactly once, when Blender frees the render engine, and releasing the wrapper
    later destroys nothing again and raises nothing (bpy_angelo_guard_confine_render.cc; RE_engine_teardown_register).
    Outside any script: the backends' own lifecycle."""
    import gc
    backends = []
    if built("cycles"):
        import _cycles
        from cycles import CyclesRender
        backends.append(("cycles", CyclesRender, _cycles.sessions_destroyed))
    if built("usd") and "_bpy_hydra" in sys.builtin_module_names and \
            addon_utils.enable("hydra_storm", default_set=False, persistent=False) is not None:
        import _bpy_hydra
        from hydra_storm.engine import StormHydraRenderEngine
        backends.append(("storm", StormHydraRenderEngine, _bpy_hydra.engines_destroyed))
    scene = bpy.context.scene
    engine_before = scene.render.engine
    for tag, stock, destroyed in backends:
        held = []
        render = holding_render(stock, held)
        holding = type("AngeloHeld" + tag.title(), (stock,),
                       {"bl_idname": "ANGELO_HELD_" + tag.upper(), "bl_label": "Held " + tag, "render": render})
        bpy.utils.register_class(holding)
        try:
            scene.render.engine = holding.bl_idname
            scene.render.resolution_x = scene.render.resolution_y = 16
            if tag == "cycles":
                scene.cycles.samples = 1
                scene.cycles.device = "CPU"
            forget_render()
            before = destroyed()
            bpy.ops.render.render()
            at_teardown = destroyed() - before
            check(tag + "_held_engine_rendered", len(held) == 1, held)
            check(tag + "_one_destruction_at_teardown", at_teardown == 1, at_teardown)
            held.clear()
            gc.collect()
            check(tag + "_nothing_destroyed_again", destroyed() - before == 1, destroyed() - before)
        finally:
            scene.render.engine = engine_before
            bpy.utils.unregister_class(holding)


def sound_factory(run, plain):
    sound = plain / "tone.wav"
    with wave.open(str(sound), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 800)
    # The factory property passes the sound itself (a background app may have no sound device: then None).
    outcome = run("s = bpy.data.sounds.load(SOUND)\nf = s.factory\nresult = 'ok'", "sound")
    check("confined_sound_factory", result_of(outcome) == "ok" and outcome["refused"] is None, outcome)


def extra_cases(names, plain, run):
    """Extra cases this tree holds for this suite (unpublished_hooks.py)."""
    import unpublished_hooks
    from angelo_agent import script_confinement
    context = {"check": check, "runner": runner, "run": run, "names": names, "plain": str(plain),
               "script_confinement": script_confinement, "report": REPORT, "built": built, "skip": skip}
    if not unpublished_hooks.run("native_access", context):
        REPORT["extra_cases"] = "none in this tree"
        check("extra_cases_present", not os.environ.get("ANGELO_REQUIRE_UNPUBLISHED"))


def main():
    plain = OUT / "plain"
    shutil.rmtree(plain, ignore_errors=True)
    plain.mkdir(parents=True)
    names = {"PLAIN": str(plain), "SOUND": str(plain / "tone.wav")}
    run = runner(names)
    sealed()
    angelo_own_ctypes(plain, "before")
    ordinary(run, plain)
    extra_cases(names, plain, run)
    angelo_own_ctypes(plain, "after")   # Still, after every confined case.


try:
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    main()
    REPORT["success"] = bool(REPORT["checks"]) and all(REPORT["checks"].values())
except Exception:   # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
(OUT / "native-access.json").write_text(json.dumps(REPORT, indent=2, default=str))
failed = sorted(name for name, ok in REPORT["checks"].items() if not ok)
print(json.dumps({"success": REPORT["success"], "failed": failed, "error": REPORT.get("error"),
                  "checks": len(REPORT["checks"])}, default=str)[:6000])
