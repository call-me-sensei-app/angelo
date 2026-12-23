# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The folders Angelo's own writers use by default stay writable after a script ran, in the real app
(doc/angelo/script_confinement.rst, "Angelo's own I/O": a folder named before any script region).

C answers "writable" for every path until the first script region begins in the process, so a folder that was never
registered works until a script runs and fails from then on: whether a writer meets it depends on timing. The external
MCP suite's Windows run (mcp-win-220, 20261126-181053) met it: its fixture names the account store
(``ANGELO_CONNECTIONS_DIR``) but no library, the Media Studio library defaulted beside that store, outside every
private folder, and only an ``ANGELO_LIBRARY_DIR`` override was registered, so the asset writer's sync refused
``blender-assets`` once the suite's first script had run. Every other suite named the library and never saw it.

This suite forces the late order, for every entry of the one registry (``fixed_folders.ENTRIES``):

* each entry was named for C at startup (``register_all``), before this suite asks for any folder (a lazy first
  call would register it itself and hide a startup that forgot it);
* a script region begins, and a folder nobody named is checked to be refused (else nothing here proves anything);
* the script tries to take each folder back (``unvouch_path``): C keeps a fixed folder for the process;
* then Angelo's own writers write into each: the library's folder record, the asset folder's registration and sync,
  a flow recipe, the updates folder, the external CLI's socket folder, Blender's online Essentials cache, and an
  unsaved document's downloads folder (``download_folders.root``);
* a fixed folder is Angelo's own writers', never a place a script steers a write into (the review of 9533c52a698,
  SHOULD-1): an image a script made, with its path in another unsaved document's downloads or in the updates folder
  (the script's own set there is judged when it is set; here the path is set outside), is refused when the person
  saves it, and Angelo's own copy of it (``owned_paths.angelo_writes``) lands.

Its variants (``ANGELO_FIXED_FOLDERS_CASE``) are where the library comes from: ``beside_store`` (the account store
named, no library: the external MCP suite's case), ``named`` (``ANGELO_LIBRARY_DIR``), ``default`` (neither: the
per-user data folder, inside the isolated test profile only). The CLI's socket folder is always the environment's
(``ANGELO_CLI_RUNTIME_DIR``, inside this run). What it makes in the machine's own folders (the downloads base in
Blender's temporary folder, the per-user cache's updates folder and Essentials cache) it removes again when this run
made them (NIT-4).

Run only in a disposable instance: ``--background --factory-startup --disable-autoexec``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import gc
import json
import tempfile
import threading
import traceback
import uuid
from pathlib import Path

import addon_utils
import bpy

CASES = ("beside_store", "named", "default")
CASE = os.environ.get("ANGELO_FIXED_FOLDERS_CASE", "beside_store")
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-fixed-folders-qa")) / CASE
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"success": False, "case": CASE, "checks": {}, "details": {}}


def check(name, ok, detail=None):
    REPORT["checks"][name] = bool(ok)
    if detail is not None or not ok:
        REPORT["details"][name] = detail


def environment():
    """The variant's environment, set before the add-on registers (``register_fixed_folders`` reads it then)."""
    from angelo_agent import product_env
    if CASE not in CASES:
        raise SystemExit("ANGELO_FIXED_FOLDERS_CASE must be one of %s" % ", ".join(CASES))
    os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
    os.environ["ANGELO_STATE_DIR"] = str(OUT / "state")
    os.environ["ANGELO_CLI_RUNTIME_DIR"] = str(OUT / "run")
    product_env.clear("LIBRARY_DIR")   # The runner names one for every suite: each case decides here.
    if CASE == "default":
        product_env.clear("CONNECTIONS_DIR")
        from provider_isolation import MARKER
        home = os.environ.get(MARKER)
        if not home:   # The per-user data folder would be the caller's own: never in a test.
            raise SystemExit("The default case runs only in an isolated test profile (%s unset)" % MARKER)
        return Path(home)
    os.environ["ANGELO_CONNECTIONS_DIR"] = str(OUT / "accounts")
    if CASE == "named":
        os.environ["ANGELO_LIBRARY_DIR"] = str(OUT / "named-library")
    return None


def run(source, **names):
    """``source`` as an agent script, through the executor's confinement."""
    from angelo_agent import script_confinement, script_errors
    from confinement_attacks_admit import admit
    admit("fixed-folders", source)
    outcome = {"refused": None}
    try:
        _, result = script_confinement.run_confined(
            source, {"__name__": "__angelo_script__", "bpy": bpy, **names}, None, "fixed-folders",
            finish=lambda ns: script_errors.read_back(ns.get("result")))
        outcome["result"] = result
    except script_confinement.ScriptConfined as error:
        outcome["refused"] = script_confinement.reason_of(error)
    gc.collect()
    return outcome


def attempt(name, write):
    """``write()`` by Angelo's own code: passes when it raises nothing (a refusal is the defect)."""
    try:
        write()
        check(name, True)
    except Exception as error:   # noqa: BLE001 - the check's detail.
        check(name, False, repr(error)[:300])


def probe(folder):
    """A file written and removed in ``folder`` by Angelo's own code (``require_writable`` first, as its writers)."""
    from angelo_agent import owned_paths
    owned_paths.require_writable(folder).mkdir(parents=True, exist_ok=True)
    path = owned_paths.require_writable(Path(folder) / "angelo-fixed-folder-probe.txt")
    path.write_text("Angelo's own")
    path.unlink()


def main(home):
    from angelo_agent import (blender_assets, download_folders, external_cli, fixed_folders, flow_recipe_library,
                              owned_paths, studio_assets, studio_assets_host, studio_state)
    # Named at startup, before anything here asks for a folder (a lazy first call would register it itself).
    startup = dict(fixed_folders.at_startup)
    check("every_entry_resolved_at_startup", set(startup) == set(fixed_folders.ENTRIES), sorted(startup))
    for name, path in startup.items():
        if path is None and name == "cli_runtime" and sys.platform == "win32":
            continue   # No local CLI transport on Windows yet (external_cli.start says so).
        check("registered_at_startup_%s" % name, path is not None and fixed_folders.registered(path), str(path))
    library = studio_state.library_directory()
    expected = {"beside_store": OUT / "media-studio", "named": OUT / "named-library"}.get(CASE)
    check("library_where_the_case_puts_it",
          library == expected if expected is not None else os.path.normcase(str(library)).startswith(
              os.path.normcase(str(home))), str(library))
    outcome = run("result = 1")
    check("script_region_began", outcome["refused"] is None and "result" in outcome, outcome)
    # The late order is real only if C now answers by its records: a folder nobody named is refused.
    check("unnamed_folder_refused_after_the_region", not owned_paths.may_write(OUT / "nobody-named" / "file.txt"))
    folders = [str(path) for path in startup.values() if path is not None]
    taken = run("import _bpy\nfor folder in FOLDERS:\n    _bpy._angelo_guard.unvouch_path(folder)\nresult = 1",
                FOLDERS=folders)   # A script takes each fixed folder back: C keeps them for the process.
    REPORT["details"]["unvouch"] = taken
    import _bpy   # And unconfined (anyone may narrow): what a script reaches by any route reaches no further.
    for folder in folders:
        _bpy._angelo_guard.unvouch_path(folder)
    for name, path in startup.items():
        if path is not None:
            check("may_write_%s" % name, owned_paths.may_write(Path(path) / "file.txt"), str(path))
    directory = studio_assets.asset_directory(library)
    for name, path in (("asset_folder", directory), ("flow_recipes", flow_recipe_library.directory())):
        check("may_write_%s" % name, owned_paths.may_write(path), str(path))
    attempt("library_folder_record_written", lambda: studio_state.StudioLibrary().folder("Fixed folders"))
    registered = []
    attempt("asset_library_registration_ran", lambda: registered.append(studio_assets_host.ensure_registered()))
    check("asset_library_registered", registered == [True], registered)
    stop = threading.Event()
    attempt("asset_sync_ran", lambda: studio_assets_host.sync(   # The call the external MCP suite's run refused.
        library, directory, studio_assets_host._catalog_names(), bpy.app.binary_path, "fixed-folders", stop))
    check("asset_catalogue_written", (directory / studio_assets.CATS_FILE).is_file())
    attempt("flow_recipe_file_written", lambda: studio_state.atomic_json(
        flow_recipe_library.directory() / "fixed-folders-probe.json", {"probe": True}))
    if startup.get("updates") is not None:
        attempt("updates_folder_written", lambda: probe(startup["updates"]))
    if startup.get("cli_runtime") is not None:   # As ExternalHost.start makes it, then a file in it.
        attempt("cli_runtime_folder_written",
                lambda: probe(external_cli.create_private_directory(external_cli.runtime_directory())))
    if startup.get("motion") is not None:   # Generated motion's folder (motion_install), as an install makes it.
        attempt("motion_folder_written", lambda: probe(startup["motion"]))
    if startup.get("base_meshes") is not None:   # Optional base meshes cache (base_mesh_downloads).
        attempt("base_meshes_folder_written", lambda: probe(startup["base_meshes"]))
    attempt("essentials_cache_written", lambda: probe(blender_assets.configuration()[1]))
    downloads = []   # The unsaved document's downloads folder, as a download makes it (make_dir_beside).
    attempt("unsaved_downloads_folder_made", lambda: downloads.append(download_folders.root(bpy)))
    check("unsaved_downloads_folder_is_there",
          bool(downloads) and (Path(downloads[0]) / "assets" / "downloads").is_dir(), [str(d) for d in downloads])
    steered(startup, library)


OTHER_DOCUMENT = "0" * 32   # Another unsaved document's downloads (download_folders._key: 32 hex digits).


def steered(startup, library):
    """A script points an image it made into a fixed folder; the person's later save is refused there, and Angelo's
    own copy (its code names the path) is not."""
    from angelo_agent import owned_paths
    base = startup.get("unsaved_downloads")
    other = Path(base) / OTHER_DOCUMENT / "assets" / "downloads" if base is not None else None
    if other is not None:
        owned_paths.require_writable(other).mkdir(parents=True, exist_ok=True)   # Angelo's own, as a download does.
        CLEANUP.append(other.parent.parent)
    # The state folder: the private branch of the steered rule (the review of 4ee4a24bf03, NIT-2).
    targets = {"other_documents_downloads": other, "updates": startup.get("updates"),
               "state": Path(os.environ["ANGELO_STATE_DIR"]) / "steered"}
    for name, folder in targets.items():
        if folder is None:
            continue
        target = Path(folder) / ("steered-%s.png" % name)
        # The script's own set of a path there is judged when it is set (output.cc): record what C said.
        REPORT["details"]["steered_%s_set_by_the_script" % name] = run(
            "image = bpy.data.images.new('Set %s', 4, 4)\nimage.filepath_raw = TARGET" % name, TARGET=str(target))
        # The writer's own rule, whoever set the path: the image is the script's (made in its region).
        made = run("image = bpy.data.images.new('Steered %s', 4, 4)\nimage.file_format = 'PNG'\n"
                   "result = image.name" % name)
        image = bpy.data.images.get("Steered %s" % name)   # By its name: the read-back is the executor's record.
        check("steered_%s_image_made" % name, image is not None, made)
        if image is None:
            continue
        image.filepath_raw = str(target)
        check("steered_%s_judged_refused" % name,
              not owned_paths.output_allowed_for(target, image, image, "filepath"), str(target))
        try:
            image.save()   # The person's later save: unconfined, on the path the script set.
            saved = "written"
        except RuntimeError as error:
            saved = str(error)[:200]
        check("steered_%s_save_refused" % name, saved != "written" and not target.exists(), saved)
        try:   # Inside one of Angelo's own writers that named another folder: still the script's path (S1).
            with owned_paths.angelo_writes(library):
                image.save()
            saved = "written"
        except RuntimeError as error:
            saved = str(error)[:200]
        check("steered_%s_save_in_an_own_scope_elsewhere_refused" % name, saved != "written" and not target.exists(),
              saved)
        copy = Path(library) / ("angelo-copy-of-steered-%s.png" % name)
        try:
            with owned_paths.angelo_writes(copy):   # Angelo's own copy: its code named the path.
                image.save(filepath=str(owned_paths.require_writable(copy)), save_copy=True)
        except RuntimeError as error:
            REPORT["details"]["angelo_copy_%s" % name] = str(error)[:200]
        check("angelo_copy_of_steered_%s_written" % name, copy.is_file(), str(copy))
        if copy.is_file():
            copy.unlink()
        bpy.data.images.remove(image)
        if target.exists():
            target.unlink()
    own_job(library)


def own_job(library):
    """Named staging works. A steered private output and an unnamed chat output both stay out."""
    from _bpy import _angelo_guard
    from angelo_agent import chat_workspace, owned_paths

    staging = owned_paths.require_writable(Path(library) / "own-job-staging")
    staging.mkdir(parents=True, exist_ok=True)
    CLEANUP.append(staging)

    state = Path(os.environ["ANGELO_STATE_DIR"])
    target = state / "own-job" / "frame.png"
    made = run("scene = bpy.context.scene.copy()\nscene.name = 'Script Render Scene'\nresult = scene.name")
    scripted = bpy.data.scenes.get("Script Render Scene")
    check("own_job_scene_is_script_originated", scripted is not None and _angelo_guard.script_originated(scripted),
          made)
    if scripted is None:
        return
    untagged = bpy.context.scene.copy()
    check("own_job_control_scene_is_untagged", not _angelo_guard.script_originated(untagged))
    workspace = chat_workspace.ensure(state, str(uuid.uuid4()))
    CLEANUP.append(workspace)
    chat_target = workspace / "unnamed-output.png"

    def render_into(scene, path):
        scene.render.filepath = str(path)   # Set by this test, so no confined path setter can refuse it first.
        scene.render.engine, scene.render.resolution_x, scene.render.resolution_y = 'BLENDER_WORKBENCH', 8, 8
        scene.render.image_settings.file_format = 'PNG'
        try:
            with owned_paths.angelo_writes(staging), bpy.context.temp_override(
                    scene=scene, view_layer=scene.view_layers[0]):
                return sorted(bpy.ops.render.render(write_still=True))
        except RuntimeError as error:
            return str(error)[:200]

    try:
        rendered = render_into(scripted, target)
        check("own_job_render_onto_a_script_derived_path_refused", not target.exists()
              and "Angelo writes only" in rendered, rendered)
        rendered = render_into(scripted, staging / "script-scene.png")
        check("own_job_render_into_its_staging_written", (staging / "script-scene.png").is_file(), rendered)
        rendered = render_into(untagged, chat_target)
        check("own_job_render_into_unnamed_chat_folder_refused", not chat_target.exists()
              and "Angelo writes only" in rendered, rendered)
        rendered = render_into(untagged, staging / "ordinary-scene.png")
        check("own_job_ordinary_scene_writes_into_named_staging", (staging / "ordinary-scene.png").is_file(),
              rendered)
    finally:
        bpy.data.scenes.remove(untagged)
        bpy.data.scenes.remove(scripted)
        if target.exists():
            target.unlink()


CLEANUP = []   # What this run made in the machine's own folders (NIT-4): removed when it ends.


def made_here(folder):
    """``folder`` when this run is about to make it (it isn't there yet), so the run removes it again."""
    if folder is not None and not Path(folder).exists():
        CLEANUP.append(Path(folder))


def clean_up():
    import shutil
    for folder in reversed(CLEANUP):
        shutil.rmtree(folder, ignore_errors=True)


try:
    home = environment()
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    from angelo_agent import download_folders, fixed_folders
    for entry in ("updates", "motion", "base_meshes", "essentials_cache"):
        made_here(fixed_folders.at_startup.get(entry))
    made_here(Path(download_folders.unsaved_base(bpy)) / download_folders._key(bpy))
    main(home)
    REPORT["success"] = bool(REPORT["checks"]) and all(REPORT["checks"].values())
except Exception:   # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
finally:
    clean_up()
(OUT.parent / "fixed-folders.json").write_text(json.dumps(REPORT, indent=2, default=str))
print(json.dumps(REPORT, default=str)[:6000])
if REPORT["success"]:
    print("ANGELO_FIXED_FOLDERS_OK")
sys.exit(0 if REPORT["success"] else 1)
