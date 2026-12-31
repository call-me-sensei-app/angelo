# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-commit transfer hooks for v2.5.0 staged scene/object extras with undo_journal rollback safety."""


def _stage_live_objects(stage, handles=None):
    """Resolve ONLY live objects owned or created by ``stage`` (never scan unrelated scene meshes)."""
    originals = getattr(stage, "originals", None) or {}
    aliases = getattr(getattr(stage, "context", None), "aliases", None) or {}
    if handles is not None:
        resolved, seen = [], set()
        for h in handles:
            if not h:
                continue
            obj = originals.get(h) or aliases.get(h) or aliases.get(str(h).lstrip("$"))
            if obj is not None and id(obj) not in seen:
                seen.add(id(obj))
                resolved.append(obj)
        return resolved
    all_objs, seen = [], set()
    for obj in (*originals.values(), *aliases.values()):
        if obj is not None and id(obj) not in seen:
            seen.add(id(obj))
            all_objs.append(obj)
    return all_objs


def _has_pending_mesh_prop(objects, prop_name):
    return any(
        getattr(obj, "type", None) == "MESH"
        and getattr(obj, "data", None) is not None
        and hasattr(obj.data, "keys")
        and prop_name in obj.data
        for obj in objects
    )


def apply(stage, live_scene, source_map, undo_journal):
    """Commit pre-name/pre-link staged v2.5.0 object extras onto the live scene/objects with rollback."""
    if stage.extras.get("cloth_refit_toggles"):
        from .cloth_refit_export import commit_staged_toggles
        commit_staged_toggles(stage, source_map, undo_journal)
    if stage.extras.get("v250_space_switch_constraints"):
        from .action_animator_pack_ops import commit_staged_space_switch_constraints
        commit_staged_space_switch_constraints(stage, undo_journal, live_scene=live_scene)
    if stage.extras.get("v250_ref_board_overlay"):
        from .ref_board_overlay import install_pending_ref_board_overlay
        install_pending_ref_board_overlay(stage, live_scene, undo_journal)
    if stage.extras.get("v250_rig_transfer_restore_vgs"):
        from .action_rig_transfer_ops import commit_staged_rig_transfer_restore
        commit_staged_rig_transfer_restore(stage, live_scene, undo_journal)
    if stage.extras.get("v250_rbf_runtime_handler"):
        from .pose_space_rbf import ensure_rbf_runtime_handler, unregister_rbf_runtime_handler, _on_rbf_runtime_update
        import bpy
        was_installed = _on_rbf_runtime_update in bpy.app.handlers.depsgraph_update_post
        ensure_rbf_runtime_handler()
        if undo_journal is not None and not was_installed:
            undo_journal.append(unregister_rbf_runtime_handler)


def apply_post_link(stage, live_scene, undo_journal):
    """Replay scene-wide operations & install deferred live modifiers AFTER apply_names & link_new_objects."""
    # Takes, Light Mixer, and Wrinkle modifiers resolve scene objects by final name, so they run post-link.
    if stage.extras.get("v250_takes_commit"):
        from .action_takes_ops import commit_staged_takes
        commit_staged_takes(stage, live_scene, undo_journal)
    if stage.extras.get("v250_light_mixer_commit"):
        from .action_light_mixer_ops import commit_staged_light_mixer
        commit_staged_light_mixer(stage, live_scene, undo_journal)
    if stage.extras.get("v250_wrinkle_tension_modifiers"):
        from .action_garment_studio_ops import commit_staged_wrinkle_modifiers
        commit_staged_wrinkle_modifiers(stage, live_scene, undo_journal)

    stage_objs = _stage_live_objects(stage)
    if _has_pending_mesh_prop(stage_objs, "_angelo_pending_tear_mod"):
        from .deformable_solver_ops import install_pending_deformable_modifiers
        install_pending_deformable_modifiers(live_scene, undo_journal)
    if _has_pending_mesh_prop(stage_objs, "_angelo_pending_hide_body_mod"):
        from .garment_procedural_ops import install_pending_procedural_modifiers
        install_pending_procedural_modifiers(live_scene, undo_journal)
    if stage.extras.get("v410_trim_removals"):
        from .studios.parametric_character.costume_trims import commit_staged_trim_removals
        commit_staged_trim_removals(stage, live_scene, undo_journal)
    if _has_pending_mesh_prop(stage_objs, "_angelo_pending_yarn_weave"):
        from .studios.yarn_tailoring.yarn_weave_blender import install_pending_yarn_weave_modifiers
        install_pending_yarn_weave_modifiers(live_scene, undo_journal, target_objects=stage_objs)
    if _has_pending_mesh_prop(stage_objs, "_angelo_pending_finished_view"):
        from .studios.tailor.finished_view import install_pending_finished_view_modifiers
        install_pending_finished_view_modifiers(live_scene, undo_journal, target_objects=stage_objs)
    if (
        stage.extras.get("v300_flow_view_overlay")
        or stage.extras.get("v300_published_airflow_rewrites")
        or stage.extras.get("v300_flow_view_replacements")
    ):
        from .v300_airflow_commit_hooks import apply_post_link as _apply_fv_post_link
        _apply_fv_post_link(stage, live_scene, undo_journal)
    if stage.extras.get("v250_pending_cloth_sweeps"):
        from .studios.yarn_tailoring.cloth_sweep import commit_staged_cloth_sweeps
        commit_staged_cloth_sweeps(stage, live_scene, undo_journal)
    sdf_handles = stage.extras.get("v250_pending_sdf_mods")
    if sdf_handles or _has_pending_mesh_prop(stage_objs, "_angelo_pending_sdf_mod"):
        from .volume_sdf_engine import install_pending_volume_sdf_modifiers
        sdf_targets = _stage_live_objects(stage, sdf_handles) if sdf_handles else stage_objs
        install_pending_volume_sdf_modifiers(live_scene, undo_journal, target_objects=sdf_targets)
    arr_handles = stage.extras.get("v250_pending_array_mods")
    if arr_handles or _has_pending_mesh_prop(stage_objs, "_angelo_pending_array_mod"):
        from .parametric_array_geonodes import install_pending_array_modifiers
        arr_targets = _stage_live_objects(stage, arr_handles) if arr_handles else stage_objs
        install_pending_array_modifiers(live_scene, undo_journal, target_objects=arr_targets)
