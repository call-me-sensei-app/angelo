# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-engine runtime & baked Body Jiggle export (VRM 1.0, VRChat PhysBone v1.1, Godot 4.6+, Unreal 5)."""

from contextlib import contextmanager
import json
from pathlib import Path

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from ... import engine_vrchat_rules as vrules, vrchat_companion as vrc_comp, vrchat_companion_unity as vrc_cs
from ...refusal_codes import RefusalError
from .companion_godot import build_godot_jiggle_manifest, generate_godot_post_import_gd
from .companion_unreal import build_unreal_jiggle_manifest, generate_unreal_anim_dynamics_snippet
from .sample import read_jiggle_state, write_jiggle_state
from .solver import convert_to_runtime_params
from .spec import JIGGLE_LAYER_NAME, REGION_KEYS, resolve_region_params


@contextmanager
def runtime_export_guard(scene, arm_obj):
    """Mute ``Angelo_Jiggle`` layer & re-evaluate frame during RUNTIME export so jiggle is never double-applied."""
    saved = []
    ad = getattr(arm_obj, "animation_data", None) if arm_obj is not None else None
    act = getattr(ad, "action", None) if ad is not None else None
    if act is not None:
        for lay in getattr(act, "layers", ()):
            if lay.name == JIGGLE_LAYER_NAME:
                saved.append((lay, bool(lay.mute)))
                lay.mute = True
    try:
        if bpy is not None and scene is not None:
            scene.frame_set(scene.frame_current)
            bpy.context.view_layer.update()
        yield
    finally:
        for lay, was_muted in saved:
            try:
                lay.mute = was_muted
            except ReferenceError:
                pass
        if bpy is not None and scene is not None and saved:
            scene.frame_set(scene.frame_current)
            bpy.context.view_layer.update()


def build_jiggle_export_chains(arm_obj, state):
    """Build canonical per-region export chain payloads from persisted ``state`` + armature rest bones."""
    regions = state.get("regions") or {}
    bone_info = state.get("bone_info") or {}
    preset = state.get("preset", "NATURAL")
    support = state.get("support", "NONE")
    overrides = state.get("overrides") or {}
    arm_mw = arm_obj.matrix_world if arm_obj is not None else None

    chains = []
    for rkey in REGION_KEYS:
        reg = regions.get(rkey)
        binfo = bone_info.get(rkey)
        if not reg or not reg.get("enabled", False) or not binfo:
            continue
        bname = binfo["bone_name"]
        remapped_from = None
        # Rigify control bones (e.g. breast.L, use_deform=False) drive DEF-breast.L (use_deform=True).
        # Target the deforming bone in runtime game/VTuber exports so skinned meshes actually respond!
        if arm_obj is not None and bname in arm_obj.data.bones:
            b_chk = arm_obj.data.bones[bname]
            if not getattr(b_chk, "use_deform", True):
                for cand in (f"DEF-{bname}", f"DEF_{bname}"):
                    if cand in arm_obj.data.bones and getattr(arm_obj.data.bones[cand], "use_deform", True):
                        remapped_from = bname
                        bname = cand
                        break
        parent_b = binfo.get("anchor_bone") or reg.get("anchor_bone") or ""
        p = resolve_region_params(rkey, preset=preset, support=support, overrides=overrides)
        lever = max(0.02, float(reg.get("lever_length", 0.06)))
        radius = max(0.02, float(reg.get("radius_mean", 0.06)))
        max_lim = max(p["limit_out"], p["limit_down"], p["limit_lat"]) * radius
        import math
        max_ang_deg = max(8.0, min(42.0, math.degrees(math.atan2(max_lim, lever)) * 1.15))
        rt = convert_to_runtime_params(
            p["frequency_hz"], p["damping_ratio"], lever, max_angle_deg=max_ang_deg, region_key=rkey,
        )

        head_w = list(reg["base_world"])
        tail_w = list(reg["apex_world"])
        out_z_w = list(reg["axis_z_world"])
        if arm_obj is not None and bname in arm_obj.data.bones:
            b = arm_obj.data.bones[bname]
            hw = arm_mw @ b.head_local
            tw = arm_mw @ b.tail_local
            head_w = [float(hw.x), float(hw.y), float(hw.z)]
            tail_w = [float(tw.x), float(tw.y), float(tw.z)]
            if b.parent is not None:
                parent_b = b.parent.name

        chains.append({
            "name": f"Jiggle_{rkey}",
            "region": rkey,
            "bone_name": bname,
            "control_bone_remapped_from": remapped_from,
            "parent_bone": parent_b,
            "head": head_w,
            "tail": tail_w,
            "outward_z": out_z_w,
            "length": lever,
            "params": p,
            "vrm": rt["vrm"],
            "godot": rt["godot"],
            "vrchat": rt["vrchat"],
            "unreal": rt["unreal"],
            "pole_match": rt["pole_match"],
        })
    return chains


def _bone_hierarchy_entries(arm_obj):
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return []
    mw = arm_obj.matrix_world
    entries = []
    for b in arm_obj.data.bones:
        parts = [b.name]
        par = b.parent
        while par is not None:
            parts.append(par.name)
            par = par.parent
        path = "/".join([arm_obj.name] + list(reversed(parts)))
        hw = mw @ b.head_local
        tw = mw @ b.tail_local
        entries.append({
            "name": b.name,
            "path": path,
            "parent": b.parent.name if b.parent else None,
            "head": [float(hw.x), float(hw.y), float(hw.z)],
            "tail": [float(tw.x), float(tw.y), float(tw.z)],
        })
    return entries


def apply_vrm_jiggle_springs(arm_obj, chains):
    """Write/update ``arm_obj.data.angelo_vrm.springs`` entries for body jiggle bones without erasing hair springs.

    Re-fetches collection items by index on every iteration (never holds stale RNA pointers across ``springs.add()``).
    """
    if arm_obj is None or not hasattr(arm_obj.data, "angelo_vrm"):
        return 0
    cfg = arm_obj.data.angelo_vrm
    written = 0
    for ch in chains:
        bname = ch["bone_name"]
        vrm = ch["vrm"]
        idx = next((i for i, sp in enumerate(cfg.springs) if sp.root_bone == bname or sp.name == ch["name"]), None)
        if idx is None:
            item = cfg.springs.add()
        else:
            item = cfg.springs[idx]
        item.name = ch["name"]
        item.root_bone = bname
        item.stiffness = float(vrm["stiffness"])
        item.drag_force = float(vrm["drag_force"])
        item.gravity_power = float(vrm["gravity_power"])
        item.gravity_dir = tuple(float(x) for x in vrm["gravity_dir"][:3])
        item.hit_radius = float(vrm["hit_radius"])
        item.center_bone = ""  # Never center on Chest/Hips: that would cancel torso motion!
        item.collider_groups = ""
        written += 1
    return written


def remove_vrm_jiggle_springs(arm_obj, state=None):
    """Remove Angelo-created ``Jiggle_*`` spring entries from ``arm_obj.data.angelo_vrm.springs``."""
    if arm_obj is None or not hasattr(arm_obj.data, "angelo_vrm"):
        return 0
    cfg = arm_obj.data.angelo_vrm
    tracked = set((state or {}).get("vrm_springs_added") or ())
    removed = 0
    for idx in range(len(cfg.springs) - 1, -1, -1):
        sp = cfg.springs[idx]
        if sp.name in tracked or str(sp.name).startswith("Jiggle_"):
            cfg.springs.remove(idx)
            removed += 1
    return removed


def export_body_jiggle_physics(
    scene,
    arm_obj,
    *,
    export_target="VRM",
    export_mode="RUNTIME",
    output_dir=None,
    overwrite=False,
    disk_journal=None,
):
    """Export Body Jiggle physics metadata/scripts with strict BAKED vs RUNTIME mutual exclusion."""
    # Stop any live TEST_BOUNCE timer before reading/exporting rig state
    try:
        from . import ops as bj_ops
        bj_ops.stop_test_bounce_preview()
    except Exception:
        pass

    state = read_jiggle_state(arm_obj)
    if not state:
        raise RefusalError(
            f"Armature '{arm_obj.name}' has no Body Jiggle setup; run SETUP first.",
            code="CHECK_FAILED",
            details={"reason": "NOT_CONFIGURED"},
        )

    mode = str(state.get("mode", "MESH")).upper()
    emode = str(export_mode or "RUNTIME").upper()
    target = str(export_target or "VRM").upper()

    # Mesh mode uses Blender Geometry Nodes (no jiggle bones or skeletal curves to export to FBX/GLB/VRM).
    if mode != "BONE":
        raise RefusalError(
            f"{emode} physics export requires Bone mode (current mode is '{mode}'). "
            "Run UPDATE with mode='BONE' first (or export Mesh mode as Alembic/MDD vertex cache); "
            "Angelo never converts your rig silently.",
            code="CHECK_FAILED",
            details={"reason": "REQUIRES_BONES"},
        )

    chains = build_jiggle_export_chains(arm_obj, state)
    if emode == "RUNTIME" and not chains:
        raise RefusalError("No enabled bone jiggle regions found to export.", code="VALIDATION")

    # Mutually exclusive guard: BAKED exports only baked curves (no runtime physics); RUNTIME mutes baked layer.
    files_written = []
    out_dir_path = None
    if output_dir:
        from ...v300_path_guard import require_write_path, safe_filename
        try:
            out_dir_path = require_write_path(str(output_dir), forbid_symlinks=True)
        except Exception as exc:
            raise RefusalError(f"Refused output_dir '{output_dir}': {exc}", code="VALIDATION") from exc
        out_dir_path.mkdir(parents=True, exist_ok=True)
    else:
        require_write_path = None
        safe_filename = None

    def _write_text(rel_name, content):
        if out_dir_path is None:
            return None
        p_rel = Path(rel_name)
        clean_name = f"{safe_filename(p_rel.stem)}{p_rel.suffix}" if safe_filename is not None else p_rel.name
        fp = require_write_path(out_dir_path / clean_name, forbid_symlinks=True)
        if fp.exists() and not overwrite:
            raise RefusalError(f"Output file already exists (pass overwrite=True to replace): {fp}", code="VALIDATION")
        existed = fp.exists()
        fp.write_text(content, encoding="utf-8")
        if disk_journal is not None and not existed:
            disk_journal.append(str(fp))
        files_written.append(str(fp))
        return str(fp)

    targets = ("VRM", "VRCHAT", "GODOT", "UNREAL") if target == "ALL" else (target,)
    report = {
        "armature": arm_obj.name,
        "rig_mode": mode,
        "export_mode": emode,
        "export_target": target,
        "chains": len(chains),
        "double_apply_guarded": True,
        "files_written": files_written,
        "warnings": [],
    }

    if emode == "BAKED":
        # Remove any runtime VRM jiggle springs so BAKED exports never double-apply!
        removed_vrm = remove_vrm_jiggle_springs(arm_obj, state)
        if removed_vrm > 0 and state.get("vrm_springs_added"):
            state["vrm_springs_added"] = []
            write_jiggle_state(arm_obj, state)
        baked_manifest = {
            "schema_version": "1.0",
            "asset_name": arm_obj.name,
            "export_mode": "BAKED",
            "rig_mode": mode,
            "runtime_springs_enabled": False,
            "vrm_springs_removed": removed_vrm,
            "note": "Baked jiggle animation curves active on Angelo_Jiggle layer; do NOT add runtime SpringBone/PhysBone on these bones.",
            "regions": [
                {"region": rkey, "enabled": bool(reg.get("enabled", False))}
                for rkey, reg in (state.get("regions") or {}).items()
            ],
        }
        _write_text(f"{arm_obj.name}_body_jiggle_baked.json", json.dumps(baked_manifest, indent=2))
        report["manifest"] = baked_manifest
        report["scene_changed"] = bool(removed_vrm > 0)
        return report

    # RUNTIME export path: wrap any scene/VRM reads under runtime_export_guard so live baked pose is muted!
    scene_mutated = False
    remapped = [f"{ch['control_bone_remapped_from']} -> {ch['bone_name']}" for ch in chains if ch.get("control_bone_remapped_from")]
    if remapped:
        report["warnings"].append(
            f"Export targeted deforming bones instead of Rigify control bones: {', '.join(remapped)}."
        )
    with runtime_export_guard(scene, arm_obj):
        if "VRM" in targets:
            vrm_count = apply_vrm_jiggle_springs(arm_obj, chains)
            if vrm_count > 0:
                scene_mutated = True
                state["vrm_springs_added"] = [ch["name"] for ch in chains]
                write_jiggle_state(arm_obj, state)
            vrm_manifest = {
                "schema_version": "1.0",
                "export_mode": "RUNTIME",
                "target": "VRM_1_0",
                "springs_configured": vrm_count,
                "springs": [{"name": ch["name"], "root_bone": ch["bone_name"], **ch["vrm"]} for ch in chains],
            }
            _write_text(f"{arm_obj.name}_vrm_jiggle.json", json.dumps(vrm_manifest, indent=2))
            report["vrm"] = vrm_manifest

        if "VRCHAT" in targets:
            bone_entries = _bone_hierarchy_entries(arm_obj)
            vrc_manifest = vrc_comp.build_vrchat_jiggle_manifest(
                asset_name=arm_obj.name,
                fbx_filename=f"{arm_obj.name}.fbx",
                bone_entries=bone_entries,
                chains=chains,
                root_path=arm_obj.name,
                export_mode="RUNTIME",
            )
            cs_src = vrc_cs.generate_unity_companion_cs(vrc_manifest)
            _write_text(f"{arm_obj.name}_vrchat_jiggle_manifest.json", json.dumps(vrc_manifest, indent=2))
            # Ship one shared non-colliding C# installer filename across all characters in Unity Assets/Editor/
            _write_text("AngeloBodyJiggleVRChatSetup.cs", cs_src)
            report["vrchat"] = {
                "physbone_components_added": len(chains),
                "pc_good_budget": vrules.VRCHAT_BUDGETS["pc"]["physbone_components_good"],
                "quest_medium_budget": vrules.VRCHAT_BUDGETS["quest"]["physbone_components_medium"],
                "manifest": vrc_manifest,
            }
            if len(chains) >= vrules.VRCHAT_BUDGETS["quest"]["physbone_components_medium"]:
                report["warnings"].append(
                    f"VRChat Quest budget notice: {len(chains)} PhysBone components added "
                    f"(Quest Medium limit is {vrules.VRCHAT_BUDGETS['quest']['physbone_components_medium']})."
                )

        if "GODOT" in targets:
            gd_manifest = build_godot_jiggle_manifest(arm_obj.name, chains, export_mode="RUNTIME")
            gd_script = generate_godot_post_import_gd(gd_manifest)
            _write_text(f"{arm_obj.name}_godot_jiggle.json", json.dumps(gd_manifest, indent=2))
            _write_text(f"{arm_obj.name}_godot_jiggle_import.gd", gd_script)
            report["godot"] = gd_manifest

        if "UNREAL" in targets:
            ue_manifest = build_unreal_jiggle_manifest(arm_obj.name, chains, export_mode="RUNTIME")
            ue_snippet = generate_unreal_anim_dynamics_snippet(ue_manifest)
            _write_text(f"{arm_obj.name}_unreal_jiggle_experimental.json", json.dumps(ue_manifest, indent=2))
            _write_text(f"{arm_obj.name}_unreal_anim_dynamics_experimental.txt", ue_snippet)
            report["unreal"] = ue_manifest
            report["warnings"].append(
                "Unreal 5 AnimDynamics / KawaiiPhysics export is EXPERIMENTAL (paste snippet into AnimBP and verify in Unreal Editor)."
            )

    if any(t in targets for t in ("VRCHAT", "GODOT", "UNREAL")):
        report["warnings"].append(
            "Double-apply reminder: mute the 'Angelo_Jiggle' Action layer before exporting FBX/GLB to VRChat, Godot, or Unreal so baked curves do not stack on top of runtime physics."
        )
    if out_dir_path is None and any(t in targets for t in ("VRCHAT", "GODOT", "UNREAL")):
        report["note"] = "No output_dir provided; companion manifests returned in memory only (pass output_dir to write files to disk)."
    report["scene_changed"] = scene_mutated
    return report
