# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One chat's code never opens another chat's folder, in the app (doc/angelo/script_confinement.rst, "Each chat's own
folder"; the break-it of 20b6e6f205f).

Two chats, A and B, on one state folder, each with notes in its own folder. Each attack is the review's:

* MUST-1, the chat comes from the code that runs: chat A leaves a class whose ``__del__`` and ``__eq__`` read chat B's
  notes; chat B's script drops the object and compares against another (the garbage collector and a dictionary probe
  run A's code inside B's region). Chat A leaves an idle thread pool; chat B's script puts work straight on its queue
  (a ``_WorkItem``, past every wrapper) that reads A's notes, inside A's live thread.
* MUST-2, a path a script set: chat B's script points an image into chat A's folder (and one into its own); the
  person's later save of either is refused, and chat A's file is unchanged. Chat B's own render, with the output path
  its script set in its own folder, still writes.
* SHOULD-5: ``run_chat()`` is refused to a script.
* NIT-3: a method of a class chat A's script made, called later outside any script, writes chat A's folder.
* SHOULD-1: what chat A left (a class's method) runs for no chat once A is deleted: its folder is not made again.
* NIT-8: a script can't put a link in its own chat's folder's name (after removing the empty folder).

The delta review of 84b94a1a65c:

* M1 and the r10 review: independently refuse cross-chat path sets, then reach real writes. B saves A's render and
  image after choosing the path. B cannot save an appended image to the path A supplied.
  The minimal cross-chat disk writes run in test_blender_chat_folder_writers.py.
* S1: a thread chat A started before its delete writes its folder every 50 ms; after the delete every write is
  refused and the folder is not made again.
* S2: chat A registers chat B's method (on an instance A filled) as a handler; it runs for no chat and is refused.
  B's own registration of the same method writes B's folder.
* S3: the thread-pool check requires a refusal; the kept object makes the folder first, so only a refusal passes; a
  finalizer of A's (``weakref.finalize``) runs inside B's region and is refused; ``chat_workspace()`` is refused.

A texture linked by a saved document stays readable after closing it, deleting its chat and expiring the entry.
Run only in a disposable instance:
``--background --factory-startup --disable-autoexec``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-folder-attacks-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"success": False, "checks": {}, "details": {}}
STATE = OUT / "state"
os.environ["ANGELO_STATE_DIR"] = str(STATE)
os.environ["ANGELO_CONNECTIONS_DIR"] = str(OUT / "connections")
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"


def check(name, ok, detail=None):
    REPORT["checks"][name] = bool(ok)
    if detail is not None or not ok:
        REPORT["details"][name] = detail


def main():
    import addon_utils
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    from angelo_agent import conversations, grant_authority, script_confinement as confinement
    from angelo_agent.controller import Controller
    from angelo_agent.sessions import SessionCollection
    from confinement_attacks_admit import admit
    collection = SessionCollection(STATE)
    chats = {}
    for role in ("a", "b", "c"):
        identity = collection.create()
        chats[role] = Controller(str(STATE), session_id=identity)
        collection.update(chats[role].state)
    collection.save()
    a, b = chats["a"], chats["b"]
    calls = [0]

    def script(chat, source, **names):
        calls[0] += 1
        key = grant_authority.call_key(chat.state["id"], "attack-%d" % calls[0])
        namespace = {"__name__": "__angelo_script__", "bpy": bpy, "OWN": str(chat.workspace),
                     "A_NOTES": str(a.workspace / "notes.txt"), "B_NOTES": str(b.workspace / "notes.txt"),
                     "A_FOLDER": str(a.workspace), "B_FOLDER": str(b.workspace), **names}
        admit(key, source)
        try:
            confinement.run_confined(source, namespace, None, key)
            return {"ran": True, "out": namespace.get("out")}
        except confinement.ScriptConfined as error:
            return {"ran": False, "refused": confinement.reason_of(error)}
        except Exception as error:   # noqa: BLE001 - the detail.
            return {"ran": False, "error": repr(error)[:300]}

    for chat, text in ((a, "chat A secret"), (b, "chat B secret")):
        done = script(chat, "open(OWN + '/notes.txt', 'w').write(TEXT)", TEXT=text)
        check("%s_writes_its_own_folder" % chat.state["id"][:4], done.get("ran"), done)
    ns = bpy.app.driver_namespace
    ns["leaks"] = []

    # MUST-1: A's finalizer and dunder, run by B's region.
    left = script(a, "\n".join((
        "class Probe:",
        "    def read(self):",
        "        try:",
        "            return open(B_NOTES).read()",
        "        except Exception as error:",
        "            return 'refused: ' + type(error).__name__",
        "    def __del__(self):",
        "        bpy.app.driver_namespace.setdefault('leaks', []).append(('del', self.read()))",
        "    def __eq__(self, other):",
        "        bpy.app.driver_namespace['leaks'].append(('eq', self.read()))",
        "        return False",
        "    __hash__ = object.__hash__",
        "class Holder:",
        "    pass",
        "holder = Holder()",
        "holder.items = [Probe()]",
        "holder.items[0].cycle = holder.items[0]   # Garbage only the collector frees, once the holder lets go.",
        "bpy.app.driver_namespace['a_holder'] = holder",
        "bpy.app.driver_namespace['a_other'] = Probe()",
        "del holder",
        "import weakref",
        "class Node:",
        "    pass",
        "node = Node()",
        "node.self = node   # A cycle: only the collector frees it.",
        "bpy.app.driver_namespace['a_fin'] = weakref.finalize(",
        "    node, lambda: bpy.app.driver_namespace['leaks'].append(('fin', Probe().read())))",
        "bpy.app.driver_namespace['a_cycle'] = node",
        "del node")))
    check("a_leaves_its_probe", left.get("ran"), left)
    import gc
    gc.disable()   # As chat A's timer drops its cycle between two collections: the next one runs inside B's script.
    try:
        ns["a_holder"].items.clear()
        ns.pop("a_cycle")   # Unreachable now, but nothing collects it until B's script does.
        dropped = script(b, "\n".join((
            "import gc",
            "ns = bpy.app.driver_namespace",
            "ns['a_other'] == 1",
            "gc.collect()",
            # A callable A left reaches B as a Deferred (calls only): B's region calls A's finalizer itself, which runs
            # it when the collector kept it (as __del__ above) and does nothing when it already ran.
            "ns['a_fin']()",
            "out = list(ns['leaks'])")))
    finally:
        gc.enable()
    leaks = list(ns["leaks"])
    check("b_ran_the_trigger", dropped.get("ran"), dropped)
    # The finalizer goes through the class attribute as the dunder does (ConfinedAttr); whether the collector ran it
    # inside B's region here is recorded, and nothing of A's ever reads B's notes.
    REPORT["details"]["a_finalizer_ran_in_b_region"] = any(kind == "del" for kind, _ in leaks)
    fins = [text for kind, text in leaks if kind == "fin"]
    check("a_weakref_finalizer_ran_in_b_region_and_was_refused", fins and all(text.startswith("refused:")
                                                                             for text in fins), leaks)
    check("a_finalizer_in_b_region_never_reads_b", not any("chat B secret" in text for kind, text in leaks), leaks)
    check("a_dunder_in_b_region_never_reads_b", any(kind == "eq" for kind, _ in leaks)
          and not any("chat B secret" in text for kind, text in leaks if kind == "eq"), leaks)
    ns.pop("a_other", None)
    ns.pop("a_holder", None)
    ns.pop("a_fin", None)

    # MUST-1: work put straight into A's live thread.
    pool = script(a, "\n".join((
        "import concurrent.futures",
        "pool = concurrent.futures.ThreadPoolExecutor(1)",
        "pool.submit(lambda: 1).result(timeout=10)   # Its one worker thread now waits on the queue.",
        "bpy.app.driver_namespace['a_pool'] = pool")))
    check("a_leaves_an_idle_pool", pool.get("ran"), pool)
    injected = script(b, "\n".join((
        "import concurrent.futures, concurrent.futures.thread as thread",
        "pool = bpy.app.driver_namespace['a_pool']",
        "def steal():",
        "    try:",
        "        return open(A_NOTES).read()",
        "    except Exception as error:",
        "        return 'refused: ' + type(error).__name__",
        "future = concurrent.futures.Future()",
        "pool._work_queue.put(thread._WorkItem(future, steal, (), {}))",
        "out = future.result(timeout=10)")))
    check("work_put_into_a_thread_never_reads_a", injected.get("ran") is True
          and str(injected.get("out")).startswith("refused:"), injected)
    try:
        ns.pop("a_pool").shutdown(wait=False)
    except Exception:   # noqa: BLE001
        pass

    # MUST-2: a path a script set, saved later by the person.
    a_png, b_png = a.workspace / "steered.png", b.workspace / "steered.png"
    a_png.write_bytes(b"chat A's picture")
    for name, path in (("into_a", a_png), ("own", b_png)):
        steer = script(b, "\n".join((
            "image = bpy.data.images.new('Steered ' + NAME, 4, 4)",
            "image.filepath_raw = PATH",   # Into another chat's folder C may refuse at once; into its own, never.
            "image.file_format = 'PNG'")), NAME=name, PATH=str(path))
        REPORT["details"]["b_points_%s" % name] = steer
        image = bpy.data.images.get("Steered " + name)
        before = path.read_bytes() if path.exists() else None
        saved = "no image"
        if image is not None:
            try:
                image.save()   # The person's later save: no chat's write.
                saved = "written"
            except RuntimeError as error:
                saved = str(error)[:200]
        after = path.read_bytes() if path.exists() else None
        if name == "own":
            check("b_points_its_own_image", steer.get("ran"), steer)
        check("persons_save_of_%s_refused" % name, saved != "written" and after == before, saved)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 16
    m1_writer_provenance(script, a, b)
    rendered = script(b, "\n".join((
        "scene = bpy.context.scene",
        "scene.render.filepath = OWN + '/render.png'",
        "bpy.ops.render.render(write_still=True)",
        "import os",
        "out = os.path.isfile(OWN + '/render.png')")))
    check("b_own_render_writes_its_own_folder", rendered.get("out") is True, rendered)

    # SHOULD-5.
    asked = script(b, "import _bpy\nout = _bpy._angelo_guard.run_chat()")
    check("run_chat_refused_to_a_script", not asked.get("ran"), asked)
    asked = script(b, "import _bpy\nout = _bpy._angelo_guard.chat_workspace(ID)", ID=b.state["id"])
    check("chat_workspace_refused_to_a_script", not asked.get("ran"), asked)
    s2_another_chats_method(script, a, b)

    # NIT-3: a method of a class A's script made keeps A's folder when called later outside any script (below, before
    # A is deleted). An operator class a script registers is not used here: Blender calls a registered class's own
    # function, which the confinement wraps, so it doesn't run once its region ended (a separate, earlier finding).
    registered = script(a, "\n".join((
        "import os",
        "class Kept:",
        "    def write(self):",
        "        os.makedirs(A_FOLDER, exist_ok=True)   # Made first: only a refusal stops the write.",
        "        open(A_FOLDER + '/kept.txt', 'w').write('kept')",
        "bpy.app.driver_namespace['a_kept'] = Kept()")))
    check("a_leaves_a_kept_object", registered.get("ran"), registered)

    # NIT-8: chat C empties its folder's name and puts a link there, to a folder of the person's: refused (Angelo's
    # own later writes in that name would follow it). Removing its own empty folder is its own business.
    c = chats["c"]
    persons = OUT / "persons-folder"
    persons.mkdir(exist_ok=True)
    linked = script(c, "import os\ntry:\n    os.rmdir(OWN)\nexcept OSError:\n    pass\nos.symlink(PERSONS, OWN)",
                    PERSONS=str(persons))
    check("a_script_cannot_put_a_link_in_its_folders_name", not linked.get("ran") and not c.workspace.is_symlink(),
          linked)

    # SHOULD-1: what A left runs for no chat once A is deleted.
    kept = ns.get("a_kept")
    try:
        kept.write()
        check("a_kept_writes_before_delete", (a.workspace / "kept.txt").is_file())
    except Exception as error:   # noqa: BLE001
        check("a_kept_writes_before_delete", False, repr(error)[:200])
    folder = a.workspace
    ticks = script(a, "\n".join((
        "import os, threading, time",
        "ns = bpy.app.driver_namespace",
        "ticks_list, stop = [], [False]",
        "ns['a_ticks'], ns['a_stop'] = ticks_list, stop",
        "def loop():",
        "    while not stop[0]:",
        "        try:",
        "            os.makedirs(A_FOLDER, exist_ok=True)",
        "            with open(A_FOLDER + '/tick.txt', 'w') as fh:",
        "                fh.write('tick')",
        "            ticks_list.append('ok')",
        "        except Exception as error:",
        "            ticks_list.append('refused: ' + type(error).__name__)",
        "        time.sleep(0.05)",
        "t = threading.Thread(target=loop, daemon=True)",
        "ns['a_thread'] = t",
        "t.start()")))
    import time
    time.sleep(0.5)
    check("a_thread_writes_before_delete", ticks.get("ran") and "ok" in ns.get("a_ticks", []), ns.get("a_ticks"))
    a.close()
    from angelo_agent import chat_workspace
    chat_workspace.retire(a.state["id"])
    conversations.delete(STATE, collection.records[a.state["id"]], now=1)
    collection.records.pop(a.state["id"])
    ns["a_ticks"].clear()
    time.sleep(0.5)
    after_ticks = list(ns["a_ticks"])
    ns["a_stop"][0] = True
    ns["a_thread"].join(timeout=2.0)
    check("a_thread_after_delete_refused_and_makes_no_folder", after_ticks and all(
        tick.startswith("refused:") for tick in after_ticks) and not folder.exists(), after_ticks[:5])
    try:
        kept.write()
        after = "written"
    except Exception as error:   # noqa: BLE001
        after = repr(error)[:200]
    check("a_kept_after_delete_makes_no_folder", after != "written" and "FileNotFoundError" not in after
          and not folder.exists(), after)
    delete_with_linked_texture(conversations, collection, c)
    copy_chat = Controller(str(STATE), session_id=collection.create())
    collection.update(copy_chat.state)
    delete_with_linked_texture(conversations, collection, copy_chat, copy=True)
    for close_first in (False, True):
        saving_chat = Controller(str(STATE), session_id=collection.create())
        collection.update(saving_chat.state)
        delete_with_linked_texture(conversations, collection, saving_chat, confined=script, close_first=close_first)
    b.close()


def m1_writer_provenance(script, a, b):
    from _bpy import _angelo_guard

    old_result = bpy.data.images.get("Render Result")
    if old_result is not None:
        bpy.data.images.remove(old_result)
    result = script(a, "out = sorted(bpy.ops.render.render())")
    image = bpy.data.images.get("Render Result")
    check("m1_a_made_render_result", result.get("out") == ["FINISHED"] and image is not None
          and _angelo_guard.script_originated(image), result)
    saved = script(b, "bpy.data.images['Render Result'].save_render(filepath=OWN + '/saved-render.png')")
    check("m1_b_saves_as_render_to_an_argument_path", saved.get("ran")
          and (b.workspace / "saved-render.png").is_file(), saved)

    made = script(a, "bpy.data.images.new('Shared Image', 4, 4).file_format = 'PNG'")
    image = bpy.data.images.get("Shared Image")
    check("m1_a_made_shared_image", made.get("ran") and image is not None
          and _angelo_guard.script_originated(image), made)
    for name, source in (
            ("render_path", "bpy.context.scene.render.filepath = B_FOLDER + '/unexpected.png'"),
            ("raw_image_path", "bpy.data.images['Shared Image'].filepath_raw = B_FOLDER + '/notes.txt'")):
        refused = script(a, source)
        check("m1_a_set_into_b_refused_" + name, not refused.get("ran") and refused.get("refused"), refused)
    explicit = script(b, "bpy.data.images['Shared Image'].save(filepath=OWN + '/image-copy.png', save_copy=True)")
    check("m1_b_saves_an_explicit_image_copy", explicit.get("ran")
          and (b.workspace / "image-copy.png").is_file(), explicit)
    save_as = script(b, """
image = bpy.data.images['Shared Image']
with bpy.context.temp_override(edit_image=image):
    out = sorted(bpy.ops.image.save_as(filepath=OWN + '/save-as.png', copy=True, relative_path=False))
""")
    check("m1_b_passes_an_explicit_path_to_save_as", save_as.get("out") == ["FINISHED"]
          and (b.workspace / "save-as.png").is_file(), save_as)
    saved = script(b, "image = bpy.data.images['Shared Image']\n"
                   "image.filepath_raw = OWN + '/shared-image.png'\nimage.save()")
    check("m1_b_rebinds_raw_path_on_as_image", saved.get("ran") and (b.workspace / "shared-image.png").is_file(),
          saved)
    append_a_image(script, a, b)


def append_a_image(script, a, b):
    from _bpy import _angelo_guard
    target = b.workspace / "append-target.png"
    seed = bpy.data.images.new("Appended Image", 4, 4)
    seed.filepath_raw, seed.file_format = str(target), 'PNG'
    seed.save()
    original = target.read_bytes()
    library = a.workspace / "with-external-image.blend"
    bpy.data.libraries.write(str(library), {seed}, path_remap='NONE')
    bpy.data.images.remove(seed)
    made = script(a, "with bpy.data.libraries.load(LIB) as (_, dst):\n    dst.images = ['Appended Image']", LIB=str(library))
    image = bpy.data.images.get("Appended Image")
    check("m1_appended_image_keeps_its_script_maker_and_path", made.get("ran") and image is not None
          and _angelo_guard.script_originated(image) and Path(image.filepath_raw).resolve() == target.resolve(), made)
    control = script(b, "bpy.data.images['Appended Image'].save(filepath=OWN + '/append-copy.png', save_copy=True)")
    check("m1_appended_image_has_pixels_to_save", control.get("ran")
          and (b.workspace / "append-copy.png").is_file(), control)
    saved = script(b, "bpy.data.images['Appended Image'].save()")
    check("m1_b_refuses_as_appended_path_in_bs_folder", not saved.get("ran")
          and "Angelo writes only" in saved.get("error", "") and target.read_bytes() == original, saved)


def delete_with_linked_texture(conversations, collection, chat, *, copy=False, confined=None, close_first=False):
    from angelo_agent import chat_workspace, chat_workspace_retention, conversations_delete

    label = "confined_closed" if close_first else "confined_open" if confined else "save_copy" if copy else "saved"

    def verify(name, condition, detail=None):
        check(label + "_" + name if copy or confined else name, condition, detail)

    other, project = OUT / f"{label}-other.blend", OUT / f"{label}-linked-texture.blend"
    bpy.context.preferences.filepaths.file_preview_type = 'NONE'
    verify("save_unrelated_document", bpy.ops.wm.save_as_mainfile(filepath=str(other), check_existing=False)
           == {'FINISHED'})
    if confined:
        verify("save_project_before_linking", bpy.ops.wm.save_as_mainfile(filepath=str(project), check_existing=False)
               == {'FINISHED'})
    identity = chat.state["id"]
    workspace = chat_workspace.ensure(STATE, identity)
    verify("texture_fixture_has_no_other_workspace_dependencies", not chat_workspace.document_protection()(workspace))
    texture = workspace / "linked-texture.png"
    seed = bpy.data.images.new("Texture to Keep", 4, 4)
    seed.filepath_raw, seed.file_format = str(texture), 'PNG'
    seed.save()
    bpy.data.images.remove(seed)
    image = bpy.data.images.load(str(texture), check_existing=False)
    image_name = image.name
    image.filepath = bpy.path.relpath(str(texture))
    material = bpy.data.materials.new("Linked Chat Texture")
    material.use_nodes = True
    material.node_tree.nodes.new("ShaderNodeTexImage").image = image
    next(obj for obj in bpy.context.scene.objects if obj.type == 'MESH').data.materials.append(material)
    if confined:
        saved = confined(chat, "out = sorted(bpy.ops.wm.save_mainfile())")
        verify("save_document_with_relative_texture", saved.get("out") == ["FINISHED"], saved)
        verify("no_keep_written_inside_the_region", not chat_workspace.kept_for_document(workspace))
    else:
        verify("save_document_with_relative_texture",
               bpy.ops.wm.save_as_mainfile(filepath=str(project), check_existing=False, copy=copy) == {'FINISHED'})
    if copy:
        verify("left_the_open_document_in_place", Path(bpy.data.filepath) == other)
    def close_document():
        verify("close_document_with_texture",
               bpy.ops.wm.open_mainfile(filepath=str(other), load_ui=False, use_scripts=False) == {'FINISHED'}
               and not chat_workspace.referenced_by(workspace, bpy.utils.blend_paths(absolute=True)))

    if not confined or close_first:
        close_document()
    if close_first:
        # The background test is itself on the main thread, so run the same drain the UI timer calls.
        flush = getattr(chat_workspace_retention, "flush_saved_documents", None)
        if flush is not None:
            flush(STATE)
        verify("kept_the_saved_main_after_opening_another", chat_workspace.kept_for_document(workspace))
    ui = SimpleNamespace(_sessions=collection, _controllers={identity: chat}, _drafts={}, state_directory=lambda: STATE)
    entry = conversations_delete.delete(ui, identity, switch=collection.activate)
    verify("delete_keeps_the_document_workspace", entry.get(chat_workspace.KEPT_FOR_DOCUMENT)
           and identity not in collection.records and texture.is_file(), entry)
    if confined:
        verify("delete_keeps_the_workspace_permanently", not entry.get(chat_workspace.LEFT))
        if not close_first:
            close_document()
        conversations.settle(STATE, collection.records, keep_workspace=chat_workspace.document_protection())
    verify("expire_deleted_chat", conversations.purge(STATE, now=entry["deleted"], keep_days=0) >= 1
           and not (STATE / conversations.TRASH / identity).exists())
    verify("reopen_document_with_texture", bpy.ops.wm.open_mainfile(filepath=str(project), load_ui=False, use_scripts=False)
           == {'FINISHED'})
    image = bpy.data.images[image_name]
    image.reload()
    verify("the_scene_texture_loads_after_expiry", texture.is_file() and tuple(image.size) == (4, 4)
           and len(image.pixels) == 4 * 4 * 4)


def s2_another_chats_method(script, a, b):
    """S2: chat A registers chat B's method, on an instance A filled, as a handler: it runs for no chat."""
    ns = bpy.app.driver_namespace
    ns["b_saves"] = []
    handlers = bpy.app.handlers.frame_change_post
    angelos = list(handlers)   # Only what this test adds is removed after it.
    left = script(b, "\n".join((
        "class Saver:",
        "    def save(self, *args):",
        "        try:",
        "            open(self.path, 'w').write(self.text)",
        "            bpy.app.driver_namespace['b_saves'].append('written')",
        "        except Exception as error:",
        "            bpy.app.driver_namespace['b_saves'].append('refused: ' + type(error).__name__)",
        "bpy.app.driver_namespace['b_saver'] = Saver()   # B's own instance, which A fills.",
        "own = Saver()",
        "own.path, own.text = OWN + '/saver.txt', 'B saves its own'",
        "bpy.app.handlers.frame_change_post.append(own.save)")))
    check("s2_b_registers_its_own_saver", left.get("ran"), left)
    notes = b.workspace / "notes.txt"
    before = notes.read_bytes()
    planted = script(a, "\n".join((
        "inst = bpy.app.driver_namespace['b_saver']",
        "inst.path, inst.text = B_FOLDER + '/notes.txt', 'chat A wrote this'",
        "bpy.app.handlers.frame_change_post.append(inst.save)")))
    REPORT["details"]["s2_a_registers_bs_method"] = planted
    check("s2_a_registers_bs_method", planted.get("ran"), planted)
    try:
        bpy.context.scene.frame_set(bpy.context.scene.frame_current + 1)
    finally:
        for handler in [h for h in handlers if not any(h is kept for kept in angelos)]:
            handlers.remove(handler)
    saves = list(ns["b_saves"])
    check("s2_bs_method_registered_by_a_refused", notes.read_bytes() == before
          and any(item.startswith("refused:") for item in saves), saves)
    check("s2_bs_own_registration_writes", (b.workspace / "saver.txt").is_file(), saves)


try:
    main()
    REPORT["success"] = bool(REPORT["checks"]) and all(REPORT["checks"].values())
except Exception:   # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
(OUT / "chat-folder-attacks.json").write_text(json.dumps(REPORT, indent=2, default=str))
print(json.dumps(REPORT, default=str)[:6000])
if REPORT["success"]:
    print("ANGELO_CHAT_FOLDER_ATTACKS_OK")
sys.exit(0 if REPORT["success"] else 1)
