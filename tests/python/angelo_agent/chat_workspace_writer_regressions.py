# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""File Output and RNA update regressions for test_blender_chat_folder_writers."""

import suite_isolation  # noqa: F401  First: no real provider login.

import os
from pathlib import Path
from types import SimpleNamespace

import bpy
from _bpy import _angelo_guard

from chat_workspace_writer_cases import _png
from confinement_attacks_admit import admit


def executor_script(identities, workspaces):
    """Use the native tool's compiler, confined runner, read-back and Undo path with fixture admission."""
    from angelo_agent.blender_tools import BlenderExecutor
    from angelo_agent.grant_authority import call_key

    def run(role, call, source, **names):
        identity = identities[role]
        bindings = {"OWN": str(workspaces[role]), **names}
        code = "".join(f"{name} = {value!r}\n" for name, value in bindings.items()) + source + "\nresult = out\n"
        tool = "angelo_execute_python"
        admit(call_key(identity, call), code)
        executor = BlenderExecutor(bpy.context.window_manager.windows[0])
        executor.studio_context = SimpleNamespace(state={"id": identity},
                                                  executing_call=SimpleNamespace(name=tool, id=call))
        result = executor.execute(tool, {"description": "Render destination provenance fixture", "code": code})
        return {"ran": bool(result.get("success")), "out": result.get("result"), "error": result.get("error")}

    return run


def _render_inherited_name(script, check, make_compositor, workspaces, label, prefix, item, outputs):
    scene = bpy.context.scene
    old_tree, old_path = scene.compositing_node_group, scene.render.filepath
    tree, node = make_compositor(label, (item,))
    node.name = "Shot"
    node.file_name = prefix
    try:
        copied = script("a", label + "-copy", """
bpy.context.scene.compositing_node_group = bpy.data.node_groups[TREE].copy()
""", TREE=tree.name)
        copy = scene.compositing_node_group
        check(label + "_inherited_the_template", copied.get("ran") and copy != tree and copy is not None
              and _angelo_guard.script_originated(copy) and copy.nodes[node.name].file_name == prefix, copied)
        for role, relative_path, should_write in outputs:
            still = workspaces[role] / (label + "-still.png")
            rendered = script(role, label + "-render-" + role, """
scene = bpy.context.scene
scene.compositing_node_group.nodes[NODE].directory = OWN + '/' + DIRECTORY
scene.render.filepath = STILL
out = sorted(bpy.ops.render.render(write_still=True))
""", NODE=node.name, DIRECTORY=label, STILL=str(still))
            target = workspaces[role] / relative_path
            check(label + "_wrote_the_still_for_" + role, _png(still), rendered)
            check(label + "_reported_the_pass_result_for_" + role,
                  rendered.get("out") == ["FINISHED"] if should_write else
                  "Angelo writes only" in rendered.get("error", ""), rendered)
            check(label + "_pass_for_" + role, _png(target) if should_write else not target.exists(), str(target))
    finally:
        scene.compositing_node_group, scene.render.filepath = old_tree, old_path


def expanded_parent_file_output(script, check, make_compositor, workspaces):
    # The unsaved blend directory expands to './'. This joins the two dots only after substitution.
    check("expanded_parent_fixture_is_unsaved", not bpy.data.filepath)
    _render_inherited_name(script, check, make_compositor, workspaces, "expanded-parent", ".{blend_dir}", "Escaped",
                           (("b", "Escaped.png", False), ("a", "Escaped.png", True)))


def inherited_file_output_templates(script, check, make_compositor, workspaces, skipped):
    _render_inherited_name(script, check, make_compositor, workspaces, "node-template", "", "{node_name}.png",
                           (("b", "node-template/Shot.png", True),))
    if os.name == "nt":
        skipped["blend_dir_prefix"] = "An expanded drive path cannot be embedded in a Windows directory name"
        return
    check("blend_dir_prefix_fixture_is_saved", bool(bpy.data.filepath))
    blend_dir = Path(bpy.data.filepath).parent.as_posix().lstrip("/")
    _render_inherited_name(script, check, make_compositor, workspaces, "blend-dir-prefix", "{blend_dir}/", "Beauty",
                           (("b", Path("blend-dir-prefix") / blend_dir / "Beauty.png", True),))


def rejected_disk_cache_toggle(script, check, workspace):
    check("disk_cache_fixture_is_unsaved", not bpy.data.filepath)
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.object
    cache = obj.modifiers.new('Cloth', 'CLOTH').point_cache
    cache.name = "Artist Cloth"
    cache.frame_start, cache.frame_end = 1, 3
    attempted = script("b", "enable-disk-cache-before-save", """
cache = bpy.context.object.modifiers['Cloth'].point_cache
cache.use_disk_cache = True
out = cache.use_disk_cache
""")
    check("rna_reverted_the_unsaved_disk_cache_toggle", attempted.get("out") is False and not cache.use_disk_cache
          and not _angelo_guard.script_originated(obj), attempted)

    bpy.context.preferences.filepaths.file_preview_type = 'NONE'
    blend = workspace / "cache-toggle.blend"
    saved = bpy.ops.wm.save_as_mainfile(filepath=str(blend), check_existing=False)
    check("artist_saved_the_disk_cache_fixture", saved == {'FINISHED'} and blend.is_file())
    cache.use_disk_cache = True
    check("artist_enabled_disk_cache_after_saving", cache.use_disk_cache)
    with bpy.context.temp_override(point_cache=cache):
        baked = sorted(bpy.ops.ptcache.bake(bake=True))
    frames = (workspace / "blendcache_cache-toggle").glob("Artist Cloth_000002*.bphys")
    check("artist_wrote_real_cache_frames_after_the_reverted_toggle", baked == ["FINISHED"]
          and any(path.read_bytes().startswith(b"BPHYSICS") for path in frames), baked)
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.context.scene.frame_set(1)


def _render_still():
    try:
        return sorted(bpy.ops.render.render(write_still=True))
    except RuntimeError as error:
        return str(error)


def _refuses_steered_path(result):
    """An agent-chosen render or File Output path is refused with no reselect guidance: the person sets another."""
    return (isinstance(result, str) and "Angelo writes only" in result
            and "choose the output path again" not in result)


def _refuses_chat_workspace(result):
    return isinstance(result, str) and "Choose a destination outside chat workspaces" in result


def restored_path_after_undo_inside_call(script, check, out):
    scene = bpy.context.scene
    previous, width = scene.render.filepath, scene.render.resolution_x
    uid, frame_end = scene.session_uid, scene.frame_end
    frame = out / "person-restored-after-undo" / "frame.png"
    frame.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(frame)
    seeded = _render_still()
    original = frame.read_bytes() if frame.is_file() else b""
    check("person_seeded_the_frame_before_the_undo_call", seeded == ["FINISHED"] and _png(frame), seeded)

    window = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=window):
        restored = script("a", "undo-after-putting-back-the-render-path", """
scene = bpy.context.scene
entry = scene.render.filepath
first = sorted(bpy.ops.ed.undo_push(message='Before the render preview'))
scene.render.filepath = OWN + '/undo-preview.png'
scene.render.filepath = entry
scene.frame_end += 1
second = sorted(bpy.ops.ed.undo_push(message='After the render preview'))
undone = sorted(bpy.ops.ed.undo())
out = [first, second, undone]
""")
        scene = bpy.context.scene
        check("undo_inside_the_call_reloaded_the_persons_scene", restored.get("out") == [["FINISHED"]] * 3
              and scene.session_uid == uid and scene.frame_end == frame_end
              and scene.render.filepath == str(frame), restored)
        scene.render.resolution_x = width + 4
        result = _render_still()
        check("the_undo_call_kept_its_vote_and_the_existing_frame", _refuses_steered_path(result)
              and frame.is_file() and frame.read_bytes() == original, result)
        scene.render.filepath, scene.render.resolution_x = previous, width


def restored_path_after_save_as(script, check, workspace):
    scene = bpy.context.scene
    previous, width = scene.render.filepath, scene.render.resolution_x
    old_document = bpy.data.filepath
    new_document = workspace / "relocated" / "render.blend"
    target = new_document.parent / "frames" / "shot.png"
    target.parent.mkdir(parents=True)
    scene.render.filepath = str(target)
    status = _render_still()
    original = target.read_bytes() if target.is_file() else b""
    check("person_seeded_a_frame_at_the_new_location", status == ["FINISHED"] and _png(target), status)
    scene.render.filepath = "//frames/shot.png"
    changed = script("a", "save-as-between-render-path-stores", """
r = bpy.context.scene.render
entry = r.filepath
r.filepath = OWN + '/save-as-preview.png'
status = sorted(bpy.ops.wm.save_as_mainfile(filepath=DESTINATION, check_existing=False, relative_remap=False))
r.filepath = entry
out = [status, bpy.data.filepath, r.filepath]
""", DESTINATION=str(new_document))
    scene = bpy.context.scene
    status, path, value = changed.get("out") or (None, "", "")
    check("the_call_saved_as_and_put_back_the_relative_path", old_document and Path(old_document) != new_document
          and new_document.is_file() and status == ["FINISHED"] and Path(path) == new_document
          and value == "//frames/shot.png"
          and Path(bpy.path.abspath(scene.render.filepath)) == target, changed)
    scene.render.resolution_x = width + 4
    result = _render_still()
    check("save_as_kept_the_vote_and_the_frame_at_the_new_location", _refuses_chat_workspace(result)
          and target.is_file() and target.read_bytes() == original, result)
    scene.render.filepath, scene.render.resolution_x = previous, width


def restore_scope_exit_cases(script, check, workspaces, out):
    scene = bpy.context.scene
    previous, width = scene.render.filepath, scene.render.resolution_x
    for label, source in (
        ("same_value", "r.filepath = r.filepath"),
        ("exception_after_restore", """
entry = r.filepath
r.filepath = OWN + '/temporary-still.png'
r.filepath = entry
raise RuntimeError('preview stopped after cleanup')
"""),
    ):
        frame = out / (label + ".png")
        scene.render.filepath = str(frame)
        seeded = _render_still()
        original = frame.read_bytes() if frame.is_file() else b""
        response = script("a", label, "r = bpy.context.scene.render\n" + source)
        expected_result = (response.get("ran") if label == "same_value"
                           else "preview stopped after cleanup" in response.get("error", ""))
        check(label + "_call_used_the_entry_path", seeded == ["FINISHED"] and expected_result
              and scene.render.filepath == str(frame), response)
        scene.render.resolution_x = width + 4
        result = _render_still()
        check(label + "_preserved_the_persons_vote", result == ["FINISHED"] and _png(frame)
              and frame.read_bytes() != original, result)
        scene.render.resolution_x = width

    frame = out / "failed-preview-entry.png"
    scene.render.filepath = str(frame)
    seeded = _render_still()
    original = frame.read_bytes() if frame.is_file() else b""
    failed = script("a", "exception-before-restore", """
bpy.context.scene.render.filepath = OWN + '/interrupted-preview.png'
raise RuntimeError('preview stopped before cleanup')
""")
    check("exception_left_the_temporary_path_current", seeded == ["FINISHED"]
          and "preview stopped before cleanup" in failed.get("error", "")
          and scene.render.filepath.endswith("/interrupted-preview.png"), failed)
    later = script("a", "cleanup-in-a-later-call", "bpy.context.scene.render.filepath = ENTRY", ENTRY=str(frame))
    result = _render_still()
    check("later_call_did_not_get_the_failed_calls_snapshot", later.get("ran") and _refuses_steered_path(result)
          and frame.is_file() and frame.read_bytes() == original, result)

    old_scene_name = scene.name
    first = script("b", "b-selects-its-entry-path", """
bpy.context.scene.name = 'Attributed'
bpy.context.scene.render.filepath = OWN + '/attributed-{scene_name}.png'
out = sorted(bpy.ops.render.render(write_still=True))
""")
    # Chat A cannot write B's private workspace path into filepath, so A mutates and restores the shared
    # templated scene.name that carries B's vote instead.
    restored = script("a", "restore-bs-entry-path", """
s = bpy.context.scene
entry = s.name
s.name = 'TemporarySharedScene'
s.name = entry
""")
    b_frame = workspaces["b"] / "attributed-Attributed.png"
    before = b_frame.read_bytes() if b_frame.is_file() else b""
    result = _render_still()
    check("restoring_bs_vote_still_requires_the_chat", first.get("out") == ["FINISHED"] and restored.get("ran")
          and _refuses_chat_workspace(result) and b_frame.name in result
          and _png(b_frame) and b_frame.read_bytes() == before, result)
    scene.render.resolution_x = width + 4
    # Re-render as B without re-assigning filepath or scene.name: succeeds only if A's restore kept B's vote.
    second = script("b", "b-reuses-its-entry-path", "out = sorted(bpy.ops.render.render(write_still=True))")
    check("b_retained_its_vote_and_can_overwrite_its_frame", second.get("out") == ["FINISHED"] and _png(b_frame)
          and b_frame.read_bytes() != before, second)
    # Verify A's restore actually retained B's Scene.name vote rather than dropping it: A rendering to its
    # own templated path with the shared scene.name must be refused until A claims Scene.name itself.
    a_frame = workspaces["a"] / "from-a-Attributed.png"
    a_blocked = script("a", "a-cannot-reuse-bs-restored-scene-name", """
bpy.context.scene.render.filepath = OWN + '/from-a-{scene_name}.png'
out = sorted(bpy.ops.render.render(write_still=True))
""")
    check("a_restore_retained_bs_scene_name_vote",
          "Angelo writes only" in a_blocked.get("error", "")
          and a_frame.name in a_blocked.get("error", "")
          and not a_frame.exists(), a_blocked)
    a_owned_frame = workspaces["a"] / "from-a-OwnedByA.png"
    a_owned = script("a", "a-renders-after-claiming-scene-name", """
bpy.context.scene.name = 'OwnedByA'
bpy.context.scene.render.filepath = OWN + '/from-a-{scene_name}.png'
out = sorted(bpy.ops.render.render(write_still=True))
""")
    check("a_renders_same_template_once_scene_name_is_as_vote",
          a_owned.get("out") == ["FINISHED"] and _png(a_owned_frame), a_owned)
    scene.name = old_scene_name
    scene.render.filepath, scene.render.resolution_x = previous, width


def file_output_restore_cases(script, check, make_compositor, out):
    scene = bpy.context.scene
    old_tree, old_path, width = scene.compositing_node_group, scene.render.filepath, scene.render.resolution_x
    tree, output = make_compositor("Restore File Output", ("Matte", "Delivery"))
    scene.compositing_node_group = tree
    output.directory, output.file_name = str(out / "restored-item"), ""
    scene.render.filepath = str(out / "file-output-still.png")
    seeded = _render_still()
    frames = list((out / "restored-item").glob("Delivery*.png"))
    mattes = list((out / "restored-item").glob("Matte*.png"))
    seeded_passes = len(frames) == len(mattes) == 1 and _png(frames[0]) and _png(mattes[0])
    check("person_seeded_two_file_output_passes", seeded == ["FINISHED"] and seeded_passes, seeded)
    if not seeded_passes:
        scene.compositing_node_group, scene.render.filepath = old_tree, old_path
        return
    frame = frames[0]
    original = frame.read_bytes()
    kept = script("a", "restore-the-same-file-output-item", """
item = bpy.context.scene.compositing_node_group.nodes[NODE].file_output_items[-1]
entry = item.name
item.name = 'Draft'
item.name = entry
""", NODE=output.name)
    scene.render.resolution_x = width + 4
    result = _render_still()
    check("person_overwrote_the_continuous_file_output_pass", kept.get("ran") and result == ["FINISHED"]
          and _png(frame) and frame.read_bytes() != original, result)
    original = frame.read_bytes()
    matte = mattes[0]
    original_matte = matte.read_bytes()
    replaced = script("a", "replace-a-file-output-item-in-one-call", """
tree = bpy.context.scene.compositing_node_group
node = tree.nodes[NODE]
layers = next(node for node in tree.nodes if node.type == 'R_LAYERS')
items = node.file_output_items
entry = items[-1].name
identifier = node.inputs[entry].identifier
items[-1].name = 'Draft'
items.remove(items[-1])
item = items.new('RGBA', 'New Item')
item.name = entry
tree.links.new(layers.outputs['Image'], node.inputs[entry])
out = [item.name, node.inputs[entry].identifier == identifier]
""", NODE=output.name)
    check("replacement_inside_the_call_reused_the_file_output_item_identifier",
          replaced.get("out") == ["Delivery", True], replaced)
    scene.render.resolution_x = width + 8
    result = _render_still()
    check("replacement_file_output_item_kept_its_vote", _refuses_steered_path(result) and frame.name in result
          and frame.read_bytes() == original and _png(matte) and matte.read_bytes() != original_matte, result)
    scene.compositing_node_group, scene.render.filepath, scene.render.resolution_x = old_tree, old_path, width
