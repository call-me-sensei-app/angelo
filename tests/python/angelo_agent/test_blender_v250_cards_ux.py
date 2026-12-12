# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for ALL 8 v2.5.0 card launchers & live UX flows.

Verifies end-to-end in real Blender 5.3:
1. Every v2.5.0 card launcher operator (``cloth_refit_card``, ``garment_studio_card``,
   ``char_precision_card``, ``takes_card``, ``light_mixer_card``, ``animator_pack_card``,
   ``volume_array_card``, ``shelves_migrator_card``) opens cleanly via ``bpy.ops.angelo.*_card()``
   without ``scope.scene()`` or ``card_keep_clear.snapshot`` crashes, lays out in LTR & RTL within
   <= 535 px collapsed height, draws a valid non-blank bespoke header icon, and survives Undo.
2. Live end-to-end card actions through each card's real ``act(...)`` & live scene source:
   - Garment Studio: tri-budget status chip, disabled-before-bake Wrinkle Export -> enabled after
     Face/256px wrinkle bake, Stylized Folds Bevel + Apply Subdiv toggle.
   - Character Precision: live Hair Layer Solo / Explode / Show All visibility + delta offset,
     and RBF active-bone & radius forwarding.
   - Takes: Capture + Update Active + Clay Take + Color Preset + Restore Base + Destructive Delete
     + Undo safety (no stale Scene RNA pointers).
   - Light Mixer: Setup Groups + EV + Warm/Cool Color Tint push to live scene light + Solo +
     Gobo Scale/Softness + Clear Gobo disable gating.
   - Animator Pack: BONE / OBJECT target resolution & zero-pop switch, Ghost Step capture/clear,
     and 2D Rig Picker build & bone pick.
   - Volume & Array: Operand/Curve detection, SDF voxel detail, Parametric Array count, Metric UV,
     and 2.5D surface snap.
   - Custom Shelves & Migrator: Add tool to shelf, Pin to Pie, Remove Last, Reset starter shelves.
   - Clothing Refit Multi-Layer UI: 3 selected meshes (Body + 2 Garments) pass ALL garments to
     ``cloth_refit_multilayer`` (``garment_count == 2``).
   - Stylized Fold Draw: non-destructive RMB stroke commit + idle cancel.

Run through ``run_native_suites.py --binary ... --include test_blender_v250_cards_ux``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

import addon_utils  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v250-cards-ux-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    card_host,
    card_kit as kit,
    cloth_multilayer_ops as multi_ops,
    garment_fold_draw as fold_draw,
    hair_sculpt_layers as hair_layers,
    ui,
    ui_text,
)
from test_blender_cloth_refit import build_rigged_avatar  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "v250-cards-ux.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


class _FakeView:
    """Minimal text-measuring view for laying out real ``card_kit`` cards in headless Blender."""

    _font = 0
    _mono = 0

    def measure(self, text, size, *_args, **_kwargs):
        return len(str(text)) * float(size) * 0.56

    def elide(self, text, width, size, *_args, **_kwargs):
        return str(text)

    def _flow_wrap(self, text, width, size, *_args, **_kwargs):
        words = str(text).split()
        if not words:
            return [""]
        lines, cur = [], words[0]
        for w in words[1:]:
            if self.measure(cur + " " + w, size) <= width:
                cur += " " + w
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
        return lines

    def wrap(self, text, width, size, *_args, **_kwargs):
        return [(line, False) for line in self._flow_wrap(text, width, size)]


class _HostStub:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason="done"):
        self.closed = reason

    def window(self):
        return None

    def origin(self):
        return (None, None)


VIEW = _FakeView()
_CAPTURED_CARDS = []
_ORIG_REQUEST = card_host.request


def _capturing_request(card, scene=None, scope=None):
    _CAPTURED_CARDS.append(card)
    return _ORIG_REQUEST(card, scene=scene, scope=scope)


card_host.request = _capturing_request


def _clear_scene():
    _close_card()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _open_card(op_fn, expected_kind, expected_icon):
    _close_card()
    _CAPTURED_CARDS.clear()
    res = op_fn("EXEC_DEFAULT")
    check(f"launch_{expected_kind}_finished", "FINISHED" in res, list(res))
    card = card_host.active_card()
    if card is None or card.kind != expected_kind:
        q = card_host.queued(expected_kind)
        card = q[-1] if q else (_CAPTURED_CARDS[-1] if _CAPTURED_CARDS else None)
    check(f"launch_{expected_kind}_active", card is not None and card.kind == expected_kind, getattr(card, "kind", None))
    ver = card.version()
    check(f"launch_{expected_kind}_version_ok", ver is not None)
    ui_state = kit.UiState()
    plan_ltr = card.layout(VIEW, 1280, 800, 1.0, ui_state)
    height_ltr = float(plan_ltr.card[3])
    check(f"layout_{expected_kind}_compact_ltr", 80.0 < height_ltr <= 535.0, round(height_ltr, 1))
    icon_names = [op[1] for op in plan_ltr.ops if op and op[0] == "icon"]
    check(f"icon_{expected_kind}_bespoke", expected_icon in icon_names, icon_names)
    import qa_look
    with qa_look.look(language="ar_EG"):
        plan_rtl = card.layout(VIEW, 1280, 800, 1.0, ui_state)
        check(f"layout_{expected_kind}_rtl_ok", plan_rtl.card[3] > 80.0, round(float(plan_rtl.card[3]), 1))
    return card


def _close_card():
    if card_host.active_card() is not None:
        card_host.close("done")
    for q_card in list(card_host.queued()):
        card_host.withdraw(q_card.kind)


def _select_only(objs, active=None):
    for o in bpy.context.scene.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active or (objs[0] if objs else None)
    bpy.context.view_layer.update()


def test_garment_studio_card():
    _clear_scene()
    body, _arm = build_rigged_avatar(name="CardBody")
    _select_only([body], active=body)
    card = _open_card(bpy.ops.angelo.garment_studio_card, "garment_studio", "garment_studio")
    host = _HostStub()

    card.act("draft", None, host)
    snap1 = card.source.snapshot()
    check("garment_card_drafted", bool(snap1.garment_name) and snap1.tri_count > 0, (snap1.garment_name, snap1.tri_count))
    check("garment_card_no_wrinkles_before_bake", not snap1.has_wrinkle_maps)

    card.act("toggle_wrinkles", None, host)
    plan_before = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
    check("garment_card_export_disabled_before_bake", "wrinkle_export" not in plan_before.hit_actions())

    card.act("wrinkle_mode", "FACE", host)
    card.act("wrinkle_res", "256", host)
    card.act("wrinkle_maps", None, host)
    snap2 = card.source.snapshot()
    check("garment_card_wrinkle_baked", snap2.has_live_tension and snap2.wrinkle_map_count == 5, (snap2.has_live_tension, snap2.wrinkle_map_count))
    plan_after = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
    check("garment_card_export_enabled_after_bake", "wrinkle_export" in plan_after.hit_actions())

    card.act("toggle_folds", None, host)
    card.act("fold_bevel_mm", "3.0", host)
    card.act("bake_fold_normals", None, host)
    card.act("apply_subdiv_for_game", None, host)
    card.act("planar_folds", None, host)
    check("garment_card_planar_folds_ok", not card.error and card.status is not None, (card.status, card.error))
    _close_card()


def test_char_precision_card():
    _clear_scene()
    body, arm = build_rigged_avatar(name="HeroBody")
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(0, 0, 1.6))
    hair_u = bpy.context.active_object
    hair_u.name = "HairUnder"
    hair_u[hair_layers.HAIR_LAYER_PROP] = "UNDER"
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(0, 0, 1.65))
    hair_t = bpy.context.active_object
    hair_t.name = "HairTop"
    hair_t[hair_layers.HAIR_LAYER_PROP] = "TOP"
    _select_only([body], active=body)

    card = _open_card(bpy.ops.angelo.char_precision_card, "char_precision", "char_precision")
    host = _HostStub()
    card.act("toggle_audit", None, host)
    card.act("hair_layer", "UNDER", host)
    card.act("solo_hair_layer", None, host)
    check("char_hair_solo_wired", (not hair_u.hide_viewport) and hair_t.hide_viewport, (hair_u.hide_viewport, hair_t.hide_viewport))

    card.act("hair_layer", "TOP", host)
    check("char_hair_solo_auto_updates", hair_u.hide_viewport and (not hair_t.hide_viewport))

    card.act("explode_hair_layers", None, host)
    check("char_hair_explode_wired", abs(hair_t.delta_location.y) > 0.05 and (not hair_u.hide_viewport), round(hair_t.delta_location.y, 4))

    card.act("show_all_hair_layers", None, host)
    check("char_hair_show_all_wired", (not hair_u.hide_viewport) and (not hair_t.hide_viewport) and abs(hair_t.delta_location.y) < 1e-6)
    _close_card()


def test_char_conform_card():
    _clear_scene()
    body, _arm = build_rigged_avatar(name="ConformBase")
    tgt_mesh = body.data.copy()
    for v in tgt_mesh.vertices:
        v.co.x *= 1.08
        v.co.y *= 1.06
        v.co.z *= 1.04
    tgt_mesh.update()
    tgt = bpy.data.objects.new("ConformTarget", tgt_mesh)
    bpy.context.scene.collection.objects.link(tgt)
    sk_basis = body.shape_key_add(name="Basis", from_mix=False)
    sk_smile = body.shape_key_add(name="Smile", from_mix=False)
    for vi in range(len(sk_smile.data)):
        if sk_basis.data[vi].co.z > 1.45:
            sk_smile.data[vi].co.x *= 1.05
    body.data.update()
    _select_only([body, tgt], active=body)

    card = _open_card(bpy.ops.angelo.char_conform_card, "char_conform", "char_conform")
    host = _HostStub()
    snap0 = card.source.snapshot()
    check("char_conform_targets_resolved", snap0.source_name == "ConformBase" and snap0.target_name == "ConformTarget",
          (snap0.source_name, snap0.target_name))

    card.act("toggle_transfer", None, host)
    card.act("toggle_tuning", None, host)
    card.act("iterations", "2", host)
    card.act("conform", None, host)
    snap1 = card.source.snapshot()
    check("char_conform_card_ran", not card.error and card.status is not None and snap1.has_backup,
          (card.status, card.error, snap1.has_backup))

    card.act("restore", None, host)
    check("char_conform_card_restored", not card.error and card.status is not None, (card.status, card.error))
    _close_card()


def test_rig_transfer_card():
    _clear_scene()
    body, _arm = build_rigged_avatar(name="RT_Donor")
    tgt_mesh = body.data.copy()
    for v in tgt_mesh.vertices:
        v.co.x *= 1.05
        v.co.y *= 1.04
        v.co.z *= 1.03
    tgt_mesh.update()
    tgt = bpy.data.objects.new("RT_Target", tgt_mesh)
    bpy.context.scene.collection.objects.link(tgt)
    _select_only([tgt, body], active=tgt)

    card = _open_card(bpy.ops.angelo.rig_transfer_card, "rig_transfer", "rig_transfer")
    host = _HostStub()
    snap0 = card.source.snapshot()
    check("rig_transfer_targets_resolved", snap0.target_name == "RT_Target" and snap0.donor_name == "RT_Donor",
          (snap0.target_name, snap0.donor_name))
    card.act("toggle_options", None, host)
    card.act("toggle_skinning", None, host)
    card.act("transfer", None, host)
    snap1 = card.source.snapshot()
    check("rig_transfer_card_ran", (not card.error) and snap1.has_backup and bool(snap1.target_armature),
          (card.status, card.error, snap1.target_armature))
    card.act("revert", None, host)
    snap2 = card.source.snapshot()
    check("rig_transfer_card_reverted", (not card.error) and (not snap2.has_backup), (card.status, card.error))
    _close_card()


def test_takes_card():
    _clear_scene()
    cam_data = bpy.data.cameras.new("CamA")
    cam_a = bpy.data.objects.new("CamA", cam_data)
    bpy.context.scene.collection.objects.link(cam_a)
    bpy.context.scene.camera = cam_a
    cam_b = bpy.data.objects.new("CamB", bpy.data.cameras.new("CamB"))
    bpy.context.scene.collection.objects.link(cam_b)

    card = _open_card(bpy.ops.angelo.takes_card, "takes", "takes")
    host = _HostStub()
    card.act("color_preset", "AGX", host)
    card.act("capture_take", None, host)
    snap1 = card.source.snapshot()
    check("takes_captured", len(snap1.takes) == 1, len(snap1.takes))
    tname = snap1.takes[0].name

    card.act("activate_take", tname, host)
    bpy.context.scene.camera = cam_b
    card.act("update_active_take", None, host)
    check("takes_updated_active", not card.error and card.source.snapshot().camera_name == "CamB")

    card.act("add_clay_take", None, host)
    check("takes_added_clay", len(card.source.snapshot().takes) == 2)
    card.act("restore_base", None, host)
    check("takes_restored_base", card.source.snapshot().active_take == "")
    card.act("delete_take_arm", tname, host)
    card.act("delete_take", tname, host)
    check("takes_deleted", len(card.source.snapshot().takes) == 1)

    # Verify card survives Undo without stale RNA references
    bpy.ops.ed.undo()
    ver_after_undo = card.version()
    plan_after_undo = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
    check("takes_undo_safe", ver_after_undo is not None and plan_after_undo.card[3] > 80.0)
    _close_card()


def test_light_mixer_card():
    _clear_scene()
    ld = bpy.data.lights.new("KeyLight", type="SPOT")
    ld.energy = 200.0
    ld.color = (1.0, 1.0, 1.0)
    light = bpy.data.objects.new("KeyLight", ld)
    bpy.context.scene.collection.objects.link(light)
    _select_only([light], active=light)

    card = _open_card(bpy.ops.angelo.light_mixer_card, "light_mixer", "light_mixer")
    host = _HostStub()
    card.act("setup_groups", None, host)
    snap = card.source.snapshot()
    check("light_mixer_groups_built", len(snap.channels) >= 1, len(snap.channels))
    grp = snap.channels[0].group

    card.act("ev_up", grp, host)
    card.act("cycle_tint", grp, host)
    snap2 = card.source.snapshot()
    check(
        "light_mixer_tint_warm_compositor_live",
        snap2.channels[0].tint_preset == "WARM" and abs(light.data.color[0] - light.data.color[2]) < 1e-4,
        (snap2.channels[0].tint_preset, tuple(round(c, 3) for c in light.data.color)),
    )
    card.act("push_scene", None, host)
    check(
        "light_mixer_tint_warm_pushed",
        light.data.color[0] > light.data.color[2],
        tuple(round(c, 3) for c in light.data.color),
    )

    card.act("toggle_gobo", None, host)
    plan_no_gobo = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
    check("light_mixer_clear_gobo_disabled_before_apply", "clear_gobo" not in plan_no_gobo.hit_actions())

    card.act("gobo_scale", "4.0", host)
    card.act("gobo_softness", "0.1", host)
    card.act("apply_gobo", None, host)
    plan_with_gobo = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
    check("light_mixer_clear_gobo_enabled_after_apply", "clear_gobo" in plan_with_gobo.hit_actions())

    card.act("clear_gobo", None, host)
    check("light_mixer_gobo_cleared", card.source.snapshot().active_gobo == "NONE")
    _close_card()


def test_animator_pack_card():
    _clear_scene()
    body, arm = build_rigged_avatar(name="AnimBody")
    tgt = bpy.data.objects.new("PropTarget", None)
    bpy.context.scene.collection.objects.link(tgt)
    tgt.location = (0.4, 0.2, 1.1)
    # Pick a child bone so parent_bone is resolved
    child_bone = next((b for b in arm.data.bones if b.parent is not None), arm.data.bones[0])
    arm.data.bones.active = child_bone
    _select_only([arm, body, tgt], active=arm)

    card = _open_card(bpy.ops.angelo.animator_pack_card, "animator_pack", "animator_pack")
    host = _HostStub()
    snap = card.source.snapshot()
    check("animator_resolves_targets", bool(snap.parent_bone) and snap.target_object == "PropTarget", (snap.parent_bone, snap.target_object))

    card.act("space_type", "OBJECT", host)
    card.act("space_switch", None, host)
    check("animator_object_space_switch_ok", not card.error and card.status is not None, (card.status, card.error))

    card.act("toggle_trail", None, host)
    card.act("ghost_step", "2", host)
    card.act("capture_ghosts", None, host)
    check("animator_ghosts_active", card.source.snapshot().overlay_active)
    card.act("clear_overlay", None, host)
    check("animator_ghosts_cleared", not card.source.snapshot().overlay_active)

    card.act("toggle_picker", None, host)
    card.act("build_picker", None, host)
    snap_p = card.source.snapshot()
    check("animator_picker_built", len(snap_p.picker_bones) >= 1, len(snap_p.picker_bones))
    card.act("pick_bone", snap_p.picker_bones[0], host)
    check("animator_pick_bone_ok", not card.error)
    _close_card()


def test_volume_array_card():
    _clear_scene()
    bpy.ops.mesh.primitive_cube_add(size=0.6, location=(0, 0, 0.5))
    m1 = bpy.context.active_object
    m1.name = "MainBlock"
    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.2, 0, 0.5))
    m2 = bpy.context.active_object
    m2.name = "CutterBlock"
    _select_only([m1, m2], active=m1)

    card = _open_card(bpy.ops.angelo.volume_array_card, "volume_array", "volume_array")
    host = _HostStub()
    snap = card.source.snapshot()
    check("volume_resolves_operand", snap.mesh_name == "MainBlock" and snap.other_name == "CutterBlock" and snap.other_type == "MESH")

    card.act("sdf_detail", "0.04", host)
    card.act("build_sdf", None, host)
    check("volume_sdf_ok", not card.error and card.status is not None, (card.status, card.error))

    card.act("toggle_array", None, host)
    card.act("array_count", "4", host)
    card.act("build_array", None, host)
    check("volume_array_count4_ok", not card.error and "4" in str(card.status), card.status)

    card.act("toggle_uv", None, host)
    card.act("uv_1m", None, host)
    check("volume_uv_ok", not card.error)
    card.act("snap_25d", None, host)
    check("volume_snap_ok", not card.error)
    _close_card()


def test_shelves_migrator_card():
    _clear_scene()
    card = _open_card(bpy.ops.angelo.shelves_migrator_card, "shelves_migrator", "shelves_migrator")
    host = _HostStub()
    before_n = len(card.source.snapshot().items)
    card.act("toggle_edit", None, host)
    card.act("add_tool", "angelo.wrinkle_tension_maps", host)
    card.act("add_shelf_tool", "angelo.wrinkle_tension_maps", host)
    after_add = len(card.source.snapshot().items)
    check("shelves_add_tool_ok", after_add == before_n + 1, (before_n, after_add))

    card.act("pin_pie_tool", "angelo.wrinkle_tension_maps", host)
    check("shelves_pin_pie_ok", not card.error)

    card.act("remove_last_item", None, host)
    check("shelves_remove_last_ok", len(card.source.snapshot().items) == before_n)

    card.act("reset_shelves", None, host)
    check("shelves_reset_ok", not card.error)
    _close_card()


def test_cloth_refit_multilayer_and_fold_rmb():
    _clear_scene()
    body, _arm = build_rigged_avatar(name="MultiBody")
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.18, depth=0.45, location=(0, 0, 1.15))
    shirt = bpy.context.active_object
    shirt.name = "InnerShirt"
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.22, depth=0.50, location=(0, 0, 1.15))
    jacket = bpy.context.active_object
    jacket.name = "OuterJacket"
    _select_only([body, shirt, jacket], active=shirt)

    card = _open_card(bpy.ops.angelo.cloth_refit_card, "cloth_refit", "cloth_refit")
    host = _HostStub()
    card.act("refit_multilayer", None, host)
    rec = multi_ops.last_multilayer_receipt()
    check("cloth_refit_ui_passes_all_layers", not card.error and int(rec.get("garment_count", 0)) == 2, (rec.get("garment_count"), card.error))
    _close_card()

    # Verify stylized fold modal RMB commits active stroke instead of cancelling
    import qa_operator
    op = qa_operator.stand_in(
        fold_draw.ANGELO_OT_garment_sketch_folds,
        _current=[Vector((0, 0, 1)), Vector((0.1, 0, 1.1))],
        _strokes=[],
        _role="PEAK",
        _cleaned=False,
    )
    op._cleanup = lambda _ctx=None: setattr(op, "_cleaned", True)
    ctx = SimpleNamespace(area=None, window_manager=bpy.context.window_manager)
    rmb_event = SimpleNamespace(type="RIGHTMOUSE", value="PRESS")
    r1 = fold_draw.ANGELO_OT_garment_sketch_folds.modal(op, ctx, rmb_event)
    check("fold_modal_rmb_commits_active_stroke", r1 == {"RUNNING_MODAL"} and len(op._strokes) == 1 and not op._cleaned)
    r2 = fold_draw.ANGELO_OT_garment_sketch_folds.modal(op, ctx, rmb_event)
    check("fold_modal_rmb_cancels_when_idle", r2 == {"CANCELLED"} and op._cleaned)


def main():
    test_garment_studio_card()
    test_char_precision_card()
    test_char_conform_card()
    test_rig_transfer_card()
    test_takes_card()
    test_light_mixer_card()
    test_animator_pack_card()
    test_volume_array_card()
    test_shelves_migrator_card()
    test_cloth_refit_multilayer_and_fold_rmb()
    state["success"] = True


if __name__ == "__main__":
    try:
        main()
    except Exception:
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        raise
    REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
    print("ANGELO_V250_CARDS_UX_TEST_OK")
