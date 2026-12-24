# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-commit hooks for Angelo v2.6.0 staged operations (no staged external disk writes)."""


def apply(stage, live_scene, _source_map=None, undo_journal=None, *, deferred_renders=None):
    """Apply live post-commit effects recorded by v260 staged kernels."""
    if stage.extras.get("v260_blockout_render_jobs"):
        from .blockout_video_ops import commit_blockout_video_renders
        if deferred_renders is not None:
            scene_uid = int(getattr(live_scene, "session_uid", 0) or 0)
            for item in stage.extras.get("v260_blockout_render_jobs") or ():
                if not (item.get("params") or {}).get("dry_run"):
                    deferred_renders.append(("blockout_video_render", scene_uid, dict(item["params"])))
            commit_blockout_video_renders(stage, live_scene, undo_journal=undo_journal, skip_render=True)
        else:
            commit_blockout_video_renders(stage, live_scene, undo_journal=undo_journal)
    if stage.extras.get("v260_pbr_paint_targets"):
        from .pbr_paint_ops import commit_pbr_paint_stacks
        commit_pbr_paint_stacks(stage, undo_journal=undo_journal)
    if (stage.extras.get("v260_openpbr_materials") or stage.extras.get("v260_materialx_writes")
            or stage.extras.get("v260_openpbr_swatches") or stage.extras.get("v260_openpbr_node_previews")):
        from .openpbr_ops import commit_v260_openpbr_effects
        commit_v260_openpbr_effects(stage, undo_journal=undo_journal)
    if (stage.extras.get("v260_field_targets") or stage.extras.get("v260_field_handlers")
            or stage.extras.get("v260_tracer_builds") or stage.extras.get("v260_voronoi_shards")
            or stage.extras.get("v260_geonodes_ops")):
        from .mograph_fx_ops import commit_v260_mograph_effects
        commit_v260_mograph_effects(stage, live_scene, undo_journal=undo_journal)
    if (stage.extras.get("v260_group_ops") or stage.extras.get("v260_prim_targets")
            or stage.extras.get("v260_inst_mod_links") or stage.extras.get("v260_multi_prop_edits")):
        from .pro_scene_ops import commit_v260_pro_scene_effects
        commit_v260_pro_scene_effects(stage, live_scene, undo_journal=undo_journal)
    if (stage.extras.get("v260_skin_binds") or stage.extras.get("v260_skin_layer_targets")
            or stage.extras.get("v260_playback_cache_props") or stage.extras.get("v260_playback_cache_ops")):
        from .skin_voxel_ops import commit_v260_skin_voxel_effects
        commit_v260_skin_voxel_effects(stage, live_scene, undo_journal=undo_journal)
    from . import v300_commit_hooks
    v300_commit_hooks.apply(stage, live_scene, _source_map, undo_journal=undo_journal, deferred_renders=deferred_renders)
