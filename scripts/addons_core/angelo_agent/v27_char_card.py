# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Neural Deformer, Hair/Feather Groom, Creature Auto-Rig, Flesh Inertia & Clip Time Editor card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .studios.anyhair import card_section as ah_sec
from .studios.hair_dynamics import card_section as hd_sec
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "v27_char"
WIDTH = 436

TITLE = n_("Creature Rig, Groom, Flesh & Time")
SUBTITLE = n_("Neural pose deformers, hair/feather grooming, creature locomotion, soft-tissue & clip Time Editor.")
CHIP_NONE = n_("Select a mesh")
CHIP_SEL = n_("Target: {name}")
CHIP_ARM = n_("Rig: {name}")
TAB_CHAR = n_("Rig, Groom & Flesh")
TAB_TIME = n_("Time Editor")
CREATURE_LABEL = n_("Creature Body Plan")
GROOM_TYPE_LABEL = n_("Groom Style")
TISSUE_LABEL = n_("Flesh Tissue Preset")
OUT_LABEL = n_("Neural Export Folder")
OUT_PH = n_("Project Exports/Neural folder")
TIME_OP_LABEL = n_("Time Editor Operation")
CLIP_A_LABEL = n_("Body / Clip A Action")
CLIP_A_PH = n_("Primary Action name")
CLIP_B_LABEL = n_("Clip B Action (Stitch / Crossfade)")
CLIP_B_PH = n_("Second Action to align or crossfade")
FACE_ACT_LABEL = n_("Face / Lip Action (Layer Clips)")
FACE_ACT_PH = n_("Shape-key facial or VMD lip-sync Action")
CAM_ACT_LABEL = n_("Camera Action (Optional)")
CAM_ACT_PH = n_("VMD or scene Camera Action")
FACE_MESH_LABEL = n_("Face Mesh Target")
FACE_MESH_AUTO = n_("Auto (Bound Shape-Key Mesh)")
CAM_OBJ_LABEL = n_("Camera Target")
CAM_OBJ_AUTO = n_("Auto (Active Scene Camera)")
PICK_NONE = n_("None")
SYNC_SPEED_LABEL = n_("Sync Face & Camera Speed")
ROOT_BONE_LABEL = n_("Root Motion Bone")
ROOT_BONE_PH = n_("Root")
OUT_ACT_LABEL = n_("Output Action Name")
OUT_ACT_PH = n_("Angelo_StitchedAction")
NEURAL_BTN = n_("Train Neural Deformer")
GROOM_BTN = n_("Build Hair Groom")
MESH_HAIR_BTN = n_("Mesh to Hair")
CREATURE_BTN = n_("Auto-Rig Creature")
FLESH_BTN = n_("Flesh Inertia Sim")
TIME_BTN = n_("Apply Time Editor")
DONE = n_("Done")

TABS = (("CHAR", TAB_CHAR), ("HAIR_DYNAMICS", hd_sec.TAB_HAIR_DYN), ("TIME_EDITOR", TAB_TIME))
CREATURE_CHOICES = (
    ("QUADRUPED", n_("Quadruped (4 Legs)")), ("ARACHNID", n_("Arachnid (8 Legs)")),
    ("HEXAPOD", n_("Hexapod (6 Legs)")), ("WINGED_CREATURE", n_("Winged Creature")),
    ("SERPENTINE", n_("Serpentine Spine")),
)
GROOM_CHOICES = (("REALISTIC_HAIR", n_("Hair")), ("FUR_COAT", n_("Fur Coat")), ("PROCEDURAL_FEATHERS", n_("Feathers")))
TISSUE_CHOICES = (
    ("MUSCLE_FIRM", n_("Firm Muscle")), ("ADIPOSE_SOFT", n_("Soft Tissue")),
    ("CHEEK_JIGGLE", n_("Cheek Jiggle")), ("CUSTOM", n_("Custom")),
)
TIME_OP_CHOICES = (
    ("STITCH_ROOT_MOTION", n_("Stitch Root Motion")), ("CROSSFADE", n_("Crossfade Clips")),
    ("LAYER_CLIPS", n_("Layer Body + Face + Camera")), ("TIME_WARP", n_("Time Warp")),
    ("BAKE_TIMELINE", n_("Bake Timeline")),
)
SLIDER_SPECS = {
    "strand_count": ("strand_count", 16, 512, 16), "child_mult": ("child_mult", 1, 32, 2),
    "hair_length": ("hair_length", 0.05, 1.5, 0.05), "inertia_scale": ("inertia_scale", 0.1, 3.0, 0.1),
    "blend_frames": ("blend_frames", 0, 30, 1), "face_offset": ("face_offset", -120, 120, 1),
    "camera_offset": ("camera_offset", -120, 120, 1), "speed_scale": ("speed_scale", 0.25, 3.0, 0.05),
    **hd_sec.HAIR_DYN_SLIDERS,
}
CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    mesh_name: str = ""
    keep_clear: tuple = keep.NOTHING
    armature_name: str = ""
    default_output_dir: str = ""
    default_clip_a: str = ""
    default_clip_b: str = ""
    body_actions: tuple = ()
    face_actions: tuple = ()
    camera_actions: tuple = ()
    face_meshes: tuple = ()
    cameras: tuple = ()
    default_face_action: str = ""
    default_camera_action: str = ""
    default_face_mesh: str = ""
    default_camera_obj: str = ""
    groom_name: str = ""
    groom_guides: int = 0
    hair_dyn_configured: bool = False
    hair_dyn_surface: str = ""
    hair_dyn_colliders: int = 0
    hair_dyn_substeps: int = 0
    hair_dyn_baked_frames: int = 0
    hair_dyn_stale: bool = False
    hair_dyn_has_extra_sel: bool = False
    hair_cosserat_device: str = ""


class V27CharCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "creature_rig", "groom_hair", "mesh_to_hair", "export_groom_abc", "neural_train", "flesh_sim", "time_editor",
    }) | hd_sec.HAIR_DYN_ACTIONS | ah_sec.ANYHAIR_CARD_ACTIONS

    def __init__(self, source):
        self.source = source
        self.tab = "CHAR"
        self.creature_type = "QUADRUPED"
        self.groom_type = "REALISTIC_HAIR"
        self.tissue_preset = "MUSCLE_FIRM"
        self.time_op = "STITCH_ROOT_MOTION"
        self.strand_count = 96
        self.child_mult = 8
        self.hair_length = 0.25
        self.inertia_scale = 1.0
        self.blend_frames = 6
        self.face_offset = 0
        self.camera_offset = 0
        self.speed_scale = 1.0
        self.sync_layer_speeds = True
        self.face_mesh = ""
        self.camera_obj = ""
        self.export_onnx = True
        self.hair_cards_mode = False
        self.facial_hair_mode = False
        self.rig_flesh_open = False
        hd_sec.init_hair_dyn_state(self)
        ah_sec.init_anyhair_state(self)
        self.output_field = FieldState()
        self.clip_a_field = FieldState()
        self.clip_b_field = FieldState()
        self.face_action_field = FieldState()
        self.camera_action_field = FieldState()
        self.root_bone_field = FieldState(text="Root")
        self.out_action_field = FieldState(text="Angelo_StitchedAction")
        self._fields = {
            "output": self.output_field,
            "clip_a": self.clip_a_field,
            "clip_b": self.clip_b_field,
            "face_action": self.face_action_field,
            "camera_action": self.camera_action_field,
            "root_bone": self.root_bone_field,
            "out_action": self.out_action_field,
        }
        self._seeded = False
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def editor_fields(self):
        return tuple(self._fields.values())

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def _sync_defaults(self, snap):
        if not self._seeded:
            if not self.output_field.text and snap.default_output_dir:
                self.output_field.text = snap.default_output_dir
            if not self.clip_a_field.text and snap.default_clip_a:
                self.clip_a_field.text = snap.default_clip_a
            if not self.clip_b_field.text and snap.default_clip_b:
                self.clip_b_field.text = snap.default_clip_b
            if not self.face_action_field.text and snap.default_face_action:
                self.face_action_field.text = snap.default_face_action
            if not self.camera_action_field.text and snap.default_camera_action:
                self.camera_action_field.text = snap.default_camera_action
            if not self.face_mesh and snap.default_face_mesh:
                self.face_mesh = snap.default_face_mesh
            if not self.camera_obj and snap.default_camera_obj:
                self.camera_obj = snap.default_camera_obj
            self._seeded = True

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._sync_defaults(snap)
        return (
            snap.mesh_name, snap.armature_name, snap.keep_clear,
            snap.body_actions, snap.face_actions, snap.camera_actions, snap.face_meshes, snap.cameras,
            self.tab, self.creature_type, self.groom_type, self.tissue_preset, self.time_op,
            self.strand_count, self.child_mult, self.hair_length, self.inertia_scale,
            self.blend_frames, self.face_offset, self.camera_offset, self.speed_scale,
            self.sync_layer_speeds, self.face_mesh, self.camera_obj, self.hair_cards_mode, self.facial_hair_mode, self.export_onnx, self.rig_flesh_open,
            tuple((fs.text, fs.editing) for fs in self._fields.values()),
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
            hd_sec.hair_dyn_version_key(self, snap), ah_sec.anyhair_version_key(self),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        self._sync_defaults(snap)
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        b.heading(join([iface_(TITLE), snap.mesh_name or iface_(CHIP_NONE)], card_fold.SEPARATOR),
                  15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("v27_char", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        has_mesh = bool(snap.mesh_name)
        target_label = snap.groom_name if (self.tab == "HAIR_DYNAMICS" and snap.groom_name) else (snap.mesh_name or snap.groom_name)
        has_any = bool(target_label)
        chips = [(CHIP_DONE if has_any else CHIP_WARN,
                  iface_(CHIP_SEL, name=target_label) if has_any else iface_(CHIP_NONE))]
        if snap.armature_name:
            chips.append((CHIP_DONE, iface_(CHIP_ARM, name=snap.armature_name)))
        b.chips(chips)
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)
        b.segmented("tab", [(k, iface_(l)) for k, l in TABS], self.tab, width=b.inner)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)
        if self.tab == "CHAR":
            self._build_char(b, has_mesh)
        elif self.tab == "HAIR_DYNAMICS":
            hd_sec.build_hair_dynamics_section(self, b, snap)
        else:
            self._build_time_editor(b, snap)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _build_char(self, b, has_mesh):
        b.paragraph(iface_(GROOM_TYPE_LABEL), 11.0, kit.MUTED, leading=1.15)
        b.gap(1)
        b.choice("groom_type", [(k, iface_(l)) for k, l in GROOM_CHOICES], self.groom_type, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "CHAR" and self.open_choice == "groom_type", close_action="choice_close")
        b.gap(2)
        b.slider("slider", "strand_count", iface_("Guide Strands"), self.strand_count, 16, 512, unit="")
        b.gap(1)
        b.slider("slider", "child_mult", iface_("GPU Child Multiplier"), self.child_mult, 1, 32, unit="x")
        b.gap(1)
        b.slider("slider", "hair_length", iface_("Hair / Fur Length"), self.hair_length, 0.05, 1.5, unit="m")
        if self.vol_groom_mode != "FACIAL_HAIR":
            b.gap(2)
            b.toggle("toggle_hair_cards", None, iface_("Mesh-to-Hair as Game Cards"), self.hair_cards_mode)
            b.gap(1)
            b.toggle("toggle_facial_hair", None, iface_("Facial Hair + Watertight Dermis"), self.facial_hair_mode)
        b.gap(2)
        ah_sec.build_anyhair_disclosure(self, b, has_mesh)
        b.gap(2)
        b.disclosure("toggle_rig_flesh", iface_("Creature Rig, Flesh & Neural Options"), self.rig_flesh_open)
        if self.rig_flesh_open:
            b.gap(2)
            b.paragraph(iface_(CREATURE_LABEL), 11.0, kit.MUTED, leading=1.15)
            b.choice("creature_type", [(k, iface_(l)) for k, l in CREATURE_CHOICES], self.creature_type, "choice_open",
                     open=lambda: not self.fold.folded and self.tab == "CHAR" and self.open_choice == "creature_type", close_action="choice_close")
            b.gap(2)
            b.paragraph(iface_(TISSUE_LABEL), 11.0, kit.MUTED, leading=1.15)
            b.choice("tissue_preset", [(k, iface_(l)) for k, l in TISSUE_CHOICES], self.tissue_preset, "choice_open",
                     open=lambda: not self.fold.folded and self.tab == "CHAR" and self.open_choice == "tissue_preset", close_action="choice_close")
            b.gap(2)
            b.slider("slider", "inertia_scale", iface_("Flesh Inertia Scale"), self.inertia_scale, 0.1, 3.0, unit="x")
            b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
            b.toggle("toggle_onnx", None, iface_("Export ONNX & Live Hook"), self.export_onnx)
        b.gap(3)
        b.buttons([("mesh_to_hair", None, iface_(MESH_HAIR_BTN), "primary", has_mesh), ("export_groom_abc", None, iface_("Export UE5 .abc"), "secondary", True)], align="left", height=26)
        b.gap(2)
        b.buttons([("groom_hair", None, iface_(GROOM_BTN), "secondary", has_mesh), ("creature_rig", None, iface_(CREATURE_BTN), "secondary", True)], align="left", height=26)
        b.gap(2)
        b.buttons([("neural_train", None, iface_(NEURAL_BTN), "secondary", has_mesh), ("flesh_sim", None, iface_(FLESH_BTN), "secondary", has_mesh)], align="left", height=26)

    def _can_run_time_editor(self, snap):
        if not (snap.armature_name or snap.mesh_name):
            return False
        if not self.clip_a_field.text.strip():
            return False
        if self.time_op == "LAYER_CLIPS":
            return bool(self.face_action_field.text.strip() or self.camera_action_field.text.strip())
        if self.time_op in ("STITCH_ROOT_MOTION", "CROSSFADE"):
            return bool(self.clip_b_field.text.strip())
        return True

    def _build_time_editor(self, b, snap):
        b.paragraph(iface_(TIME_OP_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("time_op", [(k, iface_(l)) for k, l in TIME_OP_CHOICES], self.time_op, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "TIME_EDITOR" and self.open_choice == "time_op", close_action="choice_close")
        b.gap(3)
        if snap.body_actions:
            body_opts = [("", iface_(PICK_NONE))] + [(a, a) for a in snap.body_actions]
            cur_a = self.clip_a_field.text.strip() if self.clip_a_field.text.strip() in snap.body_actions else ""
            b.paragraph(iface_(CLIP_A_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice("pick_clip_a", body_opts, cur_a, "choice_open",
                     open=lambda: not self.fold.folded and self.tab == "TIME_EDITOR" and self.open_choice == "pick_clip_a", close_action="choice_close")
            b.gap(2)
        else:
            b.text_field("field", "clip_a", self.clip_a_field, placeholder=iface_(CLIP_A_PH), label=iface_(CLIP_A_LABEL))
            b.gap(3)

        def _choice(key, label, items, cur, empty_label):
            b.paragraph(iface_(label), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice(key, [("", iface_(empty_label))] + [(x, x) for x in items], cur if cur in items else "", "choice_open",
                     open=lambda k=key: not self.fold.folded and self.tab == "TIME_EDITOR" and self.open_choice == k,
                     close_action="choice_close")
            b.gap(2)

        if self.time_op == "LAYER_CLIPS":
            if snap.face_actions:
                _choice("pick_face_action", FACE_ACT_LABEL, snap.face_actions, self.face_action_field.text.strip(), PICK_NONE)
            else:
                b.text_field("field", "face_action", self.face_action_field, placeholder=iface_(FACE_ACT_PH), label=iface_(FACE_ACT_LABEL))
                b.gap(2)
            if snap.face_meshes:
                _choice("face_mesh", FACE_MESH_LABEL, snap.face_meshes, self.face_mesh, FACE_MESH_AUTO)
            if snap.camera_actions:
                _choice("pick_camera_action", CAM_ACT_LABEL, snap.camera_actions, self.camera_action_field.text.strip(), PICK_NONE)
            else:
                b.text_field("field", "camera_action", self.camera_action_field, placeholder=iface_(CAM_ACT_PH), label=iface_(CAM_ACT_LABEL))
                b.gap(2)
            if snap.cameras:
                _choice("camera_obj", CAM_OBJ_LABEL, snap.cameras, self.camera_obj, CAM_OBJ_AUTO)
            b.slider("slider", "face_offset", iface_("Face Clip Frame Offset"), self.face_offset, -120, 120, unit=" f")
            b.gap(2)
            b.slider("slider", "camera_offset", iface_("Camera Clip Frame Offset"), self.camera_offset, -120, 120, unit=" f")
            b.gap(2)
            b.toggle("toggle_sync_speeds", None, iface_(SYNC_SPEED_LABEL), self.sync_layer_speeds)
            b.gap(2)
        else:
            if snap.body_actions:
                _choice("pick_clip_b", CLIP_B_LABEL, snap.body_actions, self.clip_b_field.text.strip(), PICK_NONE)
            else:
                b.text_field("field", "clip_b", self.clip_b_field, placeholder=iface_(CLIP_B_PH), label=iface_(CLIP_B_LABEL))
                b.gap(3)
            b.text_field("field", "root_bone", self.root_bone_field, placeholder=iface_(ROOT_BONE_PH), label=iface_(ROOT_BONE_LABEL))
            b.gap(3)
            b.slider("slider", "blend_frames", iface_("Crossfade Blend Frames"), self.blend_frames, 0, 30, unit=" f")
            b.gap(2)
        b.text_field("field", "out_action", self.out_action_field, placeholder=iface_(OUT_ACT_PH), label=iface_(OUT_ACT_LABEL))
        b.gap(3)
        b.slider("slider", "speed_scale", iface_("Time-Warp Speed Scale"), self.speed_scale, 0.25, 3.0, unit="x")
        b.gap(5)
        b.buttons([
            ("time_editor", None, iface_(TIME_BTN), "primary", self._can_run_time_editor(snap)),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=30)

    def key_event(self, event, host):
        if pal.card_field_key(self._fields, event):
            self._version += 1
            host.redraw()
            return True
        return False

    def act(self, action, value, host):
        if pal.card_field_act(self._fields, action, value):
            self.open_choice = None
            self._version += 1
            host.redraw()
            return
        pal.card_field_blur(self._fields)
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "tab":
            self.tab, self.open_choice = value, None
        elif action == "creature_type":
            self.creature_type, self.open_choice = value, None
        elif action == "groom_type":
            self.groom_type, self.open_choice = value, None
        elif action == "tissue_preset":
            self.tissue_preset, self.open_choice = value, None
        elif action == "time_op":
            self.time_op, self.open_choice = value, None
            if value == "LAYER_CLIPS" and self.out_action_field.text.strip() in ("", "Angelo_StitchedAction"):
                self.out_action_field.text = "Angelo_LayeredAction"
        elif action == "pick_clip_a":
            self.clip_a_field.text, self.open_choice = str(value or ""), None
        elif action == "pick_clip_b":
            self.clip_b_field.text, self.open_choice = str(value or ""), None
        elif action == "pick_face_action":
            self.face_action_field.text, self.open_choice = str(value or ""), None
        elif action == "pick_camera_action":
            self.camera_action_field.text, self.open_choice = str(value or ""), None
        elif action == "face_mesh":
            self.face_mesh, self.open_choice = str(value or ""), None
        elif action == "camera_obj":
            self.camera_obj, self.open_choice = str(value or ""), None
        elif action == "toggle_sync_speeds":
            self.sync_layer_speeds = not self.sync_layer_speeds
        elif action == "toggle_onnx":
            self.export_onnx = not self.export_onnx
        elif action == "toggle_hair_cards":
            self.hair_cards_mode = not self.hair_cards_mode
        elif action == "toggle_facial_hair":
            self.facial_hair_mode = not self.facial_hair_mode
        elif action == "toggle_rig_flesh":
            self.rig_flesh_open = not self.rig_flesh_open
        elif hd_sec.handle_hair_dyn_ui_action(self, action, value):
            pass
        elif ah_sec.handle_anyhair_ui_action(self, action, value):
            pass
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            spd = float(self.speed_scale)
            params = {
                "strand_count": int(self.strand_count), "child_mult": int(self.child_mult),
                "hair_length": float(self.hair_length), "groom_type": self.groom_type,
                "tissue_preset": self.tissue_preset, "inertia_scale": float(self.inertia_scale),
                "export_onnx": self.export_onnx, "hair_cards_mode": self.hair_cards_mode,
                "facial_hair_mode": self.facial_hair_mode, "output_dir": self.output_field.text.strip(),
                "time_op": self.time_op, "clip_a": self.clip_a_field.text.strip(),
                "clip_b": self.clip_b_field.text.strip(), "face_action": self.face_action_field.text.strip(),
                "face_mesh": self.face_mesh.strip(), "face_offset": int(self.face_offset),
                "face_speed_scale": spd if self.sync_layer_speeds else 1.0,
                "camera_action": self.camera_action_field.text.strip(), "camera_object": self.camera_obj.strip(),
                "camera_offset": int(self.camera_offset),
                "camera_speed_scale": spd if self.sync_layer_speeds else 1.0,
                "root_bone": self.root_bone_field.text.strip() or "Root",
                "output_action": self.out_action_field.text.strip() or "Angelo_StitchedAction",
                "blend_frames": int(self.blend_frames), "speed_scale": spd,
                **hd_sec.hair_dyn_params(self),
                **ah_sec.anyhair_params(self),
            }
            ok, kind, title, body = self.source.apply(action, self.creature_type, host, params=params)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
