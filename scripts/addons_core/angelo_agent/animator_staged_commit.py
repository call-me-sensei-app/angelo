# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live commit-time application and rollback journals for staged Animator Pack entries."""

from . import animator_space_switch as _sw, animator_trails_ghost as _tg


def _commit_ghost_overlay(item, undo_journal, tg):
    prev_active = tg.overlay_active()
    prev_snap = {
        k: list(tg._OVERLAY[k])
        for k in (
            "ghost_lines_past", "ghost_lines_future",
            "ghost_colored_lines", "ghost_line_colors",
            "ghost_tris", "ghost_tri_colors",
            "ghost_points", "ghost_point_colors",
            "ghost_labels",
        )
    }
    prev_cfg = dict(tg._OVERLAY["ghost_cfg"]) if isinstance(tg._OVERLAY.get("ghost_cfg"), dict) else None

    def _rollback_overlay(was_active=prev_active, snap=prev_snap, old_cfg=prev_cfg):
        if was_active:
            tg._OVERLAY["ghost_cfg"] = old_cfg
            tg.install_ghost_overlay(
                past_lines=snap["ghost_lines_past"],
                future_lines=snap["ghost_lines_future"],
                ghost_colored_lines=snap["ghost_colored_lines"],
                ghost_line_colors=snap["ghost_line_colors"],
                ghost_tris=snap["ghost_tris"],
                ghost_tri_colors=snap["ghost_tri_colors"],
                ghost_points=snap["ghost_points"],
                ghost_point_colors=snap["ghost_point_colors"],
                ghost_labels=snap["ghost_labels"],
            )
        else:
            tg.clear_ghost_overlay()

    undo_journal.append(_rollback_overlay)
    tg.install_ghost_overlay(
        past_lines=item["past_lines"],
        future_lines=item["future_lines"],
        ghost_colored_lines=item.get("ghost_colored_lines"),
        ghost_line_colors=item.get("ghost_line_colors"),
        ghost_tris=item.get("ghost_tris"),
        ghost_tri_colors=item.get("ghost_tri_colors"),
        ghost_points=item.get("ghost_points"),
        ghost_point_colors=item.get("ghost_point_colors"),
        ghost_labels=item.get("ghost_labels", item.get("speed_labels")),
        ghost_cfg=item.get("ghost_cfg"),
    )


def _commit_face_travel_backup(item, originals, aliases, undo_journal):
    from .animator_path_timing_math import FACE_TRAVEL_BACKUP_PROP, LEGACY_FACE_TRAVEL_BACKUP_PROP

    live_tgt = originals.get(item["target_handle"]) or aliases.get(item["target_handle"])
    if live_tgt is None:
        return
    had_prop = FACE_TRAVEL_BACKUP_PROP in live_tgt
    prev_val = live_tgt.get(FACE_TRAVEL_BACKUP_PROP) if had_prop else None
    had_leg = LEGACY_FACE_TRAVEL_BACKUP_PROP in live_tgt
    prev_leg = live_tgt.get(LEGACY_FACE_TRAVEL_BACKUP_PROP) if had_leg else None

    def _rollback_ft_backup(
        obj_ref=live_tgt, had=had_prop, old_val=prev_val,
        had_l=had_leg, old_l=prev_leg,
        prop=FACE_TRAVEL_BACKUP_PROP, leg=LEGACY_FACE_TRAVEL_BACKUP_PROP,
    ):
        if had:
            obj_ref[prop] = old_val
        elif prop in obj_ref:
            del obj_ref[prop]
        if had_l:
            obj_ref[leg] = old_l
        elif leg in obj_ref:
            del obj_ref[leg]

    undo_journal.append(_rollback_ft_backup)
    if LEGACY_FACE_TRAVEL_BACKUP_PROP in live_tgt:
        del live_tgt[LEGACY_FACE_TRAVEL_BACKUP_PROP]
    new_val = item.get("value")
    if new_val is not None:
        live_tgt[FACE_TRAVEL_BACKUP_PROP] = new_val
    elif FACE_TRAVEL_BACKUP_PROP in live_tgt:
        del live_tgt[FACE_TRAVEL_BACKUP_PROP]


def _commit_face_travel_static_rotation(item, originals, aliases, undo_journal):
    live_tgt = originals.get(item["target_handle"]) or aliases.get(item["target_handle"])
    if live_tgt is None:
        return
    srot = item.get("static_rot") or {}
    bnm = str(srot.get("bone_name") or "")
    ent = live_tgt.pose.bones.get(bnm) if (bnm and live_tgt.type == "ARMATURE") else live_tgt
    if ent is None:
        return
    prev_rot = (
        str(ent.rotation_mode),
        tuple(float(v) for v in ent.rotation_euler),
        tuple(float(v) for v in ent.rotation_quaternion),
        tuple(float(v) for v in ent.rotation_axis_angle),
    )

    def _rollback_static_rot(ent_ref=ent, old=prev_rot):
        ent_ref.rotation_mode = old[0]
        ent_ref.rotation_euler = old[1]
        ent_ref.rotation_quaternion = old[2]
        ent_ref.rotation_axis_angle = old[3]

    undo_journal.append(_rollback_static_rot)
    ent.rotation_mode = str(srot.get("rotation_mode", ent.rotation_mode))
    ent.rotation_euler = tuple(float(v) for v in srot.get("euler", ent.rotation_euler))
    ent.rotation_quaternion = tuple(float(v) for v in srot.get("quat", ent.rotation_quaternion))
    ent.rotation_axis_angle = tuple(float(v) for v in srot.get("axis_angle", ent.rotation_axis_angle))


def _commit_space_constraint(item, stage, originals, aliases, undo_journal, live_scene, sw):
    live_arm = originals.get(item["arm_handle"]) or aliases.get(item["arm_handle"])
    if live_arm is None or live_arm.type != "ARMATURE":
        return
    pbone = live_arm.pose.bones.get(item["bone_name"])
    if pbone is None:
        return

    prev_all = [
        (c.name, c.target, c.subtarget, float(c.influence), c.inverse_matrix.copy())
        for c in pbone.constraints if sw._is_space_constraint(c)
    ]

    def _rollback(pb=pbone, snapshot=prev_all):
        for c in list(pb.constraints):
            if sw._is_space_constraint(c):
                pb.constraints.remove(c)
        for cname, tgt, subtgt, infl, inv_m in snapshot:
            cur = pb.constraints.new("CHILD_OF")
            cur.name = cname
            cur.target, cur.subtarget, cur.influence, cur.inverse_matrix = tgt, subtgt, infl, inv_m

    undo_journal.append(_rollback)
    tgt_handle = item.get("target_handle")
    live_tgt = (originals.get(tgt_handle) or aliases.get(tgt_handle)) if tgt_handle else None
    if item["space_type"] == "CAMERA" and live_tgt is None:
        cam_scene = live_scene if live_scene is not None else getattr(stage.context, "scene", None)
        live_tgt = getattr(cam_scene, "camera", None)
    cname = item.get("constraint_name") or None
    if item["space_type"] == "WORLD":
        sw._prune_inactive_space_constraints(live_arm, pbone)
    else:
        sw._configure_space_constraint(
            live_arm, pbone, item["space_type"],
            parent_bone=item.get("parent_bone"), target_obj=live_tgt,
            constraint_name=cname,
        )


def commit_staged_space_switch_constraints(stage, undo_journal, live_scene=None, *, tg=None, sw=None):
    """Apply staged space-switch constraints, ghost overlays, and Face Travel backups with undo rollback."""
    entries = stage.extras.get("v250_space_switch_constraints") or ()
    if not entries:
        return
    tg_mod = _tg if tg is None else tg
    sw_mod = _sw if sw is None else sw
    originals = getattr(stage, "originals", {})
    aliases = getattr(stage.context, "aliases", {})
    for item in entries:
        kind = item.get("kind")
        if kind == "ghost_overlay":
            _commit_ghost_overlay(item, undo_journal, tg_mod)
        elif kind == "face_travel_backup":
            _commit_face_travel_backup(item, originals, aliases, undo_journal)
        elif kind == "face_travel_static_rotation":
            _commit_face_travel_static_rotation(item, originals, aliases, undo_journal)
        else:
            _commit_space_constraint(item, stage, originals, aliases, undo_journal, live_scene, sw_mod)
