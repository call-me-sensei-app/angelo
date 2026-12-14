# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender Undoable operators and staged transactional kernels for 2D Pattern I/O,
Tailoring Edits, Cylindrical Arrangement, Ease Measurement, Cloth Diagnosis, Live Drape,
and 2D-Authoritative Flat Cloth Retopology.
"""

import json
import re

import bmesh
import bpy
from bpy_extras.io_utils import ImportHelper

from . import card_scene, garment_live_drape as live_drape, garment_pattern_draft_ops as draft_ops, policy_deny_read
from . import garment_pattern_io as pat_io, garment_pattern_tools as pat_tools
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .garment_pattern_spec import (
    GUIDE_REGIONS, MIRROR_PLANES, PATTERN_EDIT_OPS, PATTERN_UNITS,
    PIECE_STATES, PRIMITIVE_SHAPES, SEAM_PAIRS_PROP, SIZE_CHART_PRESETS, SPREAD_MODES,
)
from .garment_studio_spec import PATTERN_META_PROP
from .refusal_codes import RefusalError
from .ui_text import plural_, rpt_, n_
from .display_text import Text, error_message

_EDIT_ENUM_OPS = tuple(o for o in PATTERN_EDIT_OPS if o not in ("AUTO_ARRANGE", "MEASURE_EASE", "DIAGNOSE_CLOTH"))

_LAST_PATTERN_RECEIPT = {}


def last_pattern_receipt():
    return dict(_LAST_PATTERN_RECEIPT)


def _check_not_linked(obj, label):
    if obj is None:
        return
    sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def _resolve_target_and_body(context, target_name="", body_name=""):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    obj = scene.objects.get(target_name) if target_name else scope.active()
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("Select a garment or pattern mesh first")))
    body = scene.objects.get(body_name) if body_name else None
    if body is None:
        body = next((o for o in scope.selected() if o.type == "MESH" and o != obj), None)
    taken = [obj] + ([body] if body is not None and body != obj else [])
    scope.take(taken)
    return scope, scene, layer, obj, body


def _resolve_scene_only(context):
    scope = card_scene.resolve(context)
    return scope, scope.scene, scope.view_layer()


def _cleanup_temp_obj(tmp):
    if tmp is None:
        return
    m = tmp.data
    try:
        bpy.data.objects.remove(tmp, do_unlink=True)
    except ReferenceError:
        pass
    if m is not None and m.users == 0:
        try:
            bpy.data.meshes.remove(m)
        except ReferenceError:
            pass
def _merge_mesh_into(dst_obj, src_obj, *, replace=False):
    bm = bmesh.new()
    if not replace:
        bm.from_mesh(dst_obj.data)
    bm_src = bmesh.new()
    bm_src.from_mesh(src_obj.data)
    from . import mesh_transform
    mesh_transform.bake(bm_src, dst_obj.matrix_world.inverted() @ src_obj.matrix_world)
    tmp_m = bpy.data.meshes.new("_angelo_pat_merge")
    try:
        bm_src.to_mesh(tmp_m)
        bm.from_mesh(tmp_m)
    finally:
        bm_src.free()
        bpy.data.meshes.remove(tmp_m)
    bm.normal_update()
    bm.to_mesh(dst_obj.data)
    bm.free()
    if replace and PATTERN_META_PROP in src_obj.data:
        dst_obj.data[PATTERN_META_PROP] = src_obj.data[PATTERN_META_PROP]
    dst_obj.data.update()


_STAGING_COPY_RE = re.compile(r"^__angelo_copy_[0-9a-fA-F]+_")
def _public_name(obj, live_name=None):
    return live_name or _STAGING_COPY_RE.sub("", str(obj.name if obj is not None else ""))


def _staged_live_name(context, handle):
    if not handle:
        return None
    renames = context.extras.get("renames", {})
    if handle in renames:
        return str(renames[handle])
    live_names = context.extras.get("live_names", {})
    return str(live_names[handle]) if handle in live_names else None


def _rewrite_partner_prop(dst_obj, prop_name, old_partner, new_partner, vert_offset=0):
    if prop_name not in dst_obj.data:
        return
    try:
        entries = json.loads(str(dst_obj.data[prop_name]))
    except (ValueError, TypeError):
        return
    changed = False
    for entry in entries:
        if isinstance(entry, dict) and entry.get("partner") == old_partner:
            entry["partner"] = new_partner
            if vert_offset:
                if isinstance(entry.get("vb_idx"), int):
                    entry["vb_idx"] += int(vert_offset)
                elif isinstance(entry.get("b"), int):
                    entry["b"] += int(vert_offset)
            changed = True
    if changed:
        dst_obj.data[prop_name] = json.dumps(entries)


def _dispatch_pattern_op(obj, body, op, params, *, scene=None, staged=False, live_name=None, body_live_name=None):
    if op == "AUTO_ARRANGE":
        return pat_tools.arrange_pattern_on_guide(
            obj, body, guide_region=params["guide_region"], around_deg=params["around_deg"],
            height_frac=params["height_frac"], wrap_ratio=params["wrap_ratio"],
            ends_mode=params.get("ends_mode", "OPEN"), clearance_mm=params["clearance_mm"],
        )
    if op == "MEASURE_EASE":
        return pat_tools.measure_body_and_garment_ease(body, obj, size_chart=params.get("size_chart", "NONE"))
    if op == "MEASURE_TAPE":
        return draft_ops.measure_manual_tape(obj, mode=params.get("tape_mode", "STRAIGHT"))
    if op == "DIAGNOSE_CLOTH":
        return pat_tools.diagnose_garment_cloth(obj, body, install_overlay=False)
    if op == "CREATE_PRIMITIVE":
        if scene is None:
            raise ValueError("CREATE_PRIMITIVE requires an active scene")
        res = draft_ops.create_primitive_pattern(
            scene, shape=params.get("primitive_shape", "RECTANGLE"),
            width_mm=params.get("width_mm", 320.0), height_mm=params.get("height_mm", 440.0),
            fabric_preset=params.get("fabric_preset", "COTTON_POPLIN"),
        )
        if staged and obj is not None:
            tmp = res.pop("object", None)
            try:
                _merge_mesh_into(obj, tmp, replace=True)
            finally:
                _cleanup_temp_obj(tmp)
        return res
    if op == "CLONE_PATTERN":
        if scene is None:
            raise ValueError("CLONE_PATTERN requires an active scene")
        orig_nv = len(obj.data.vertices)
        res = draft_ops.clone_as_pattern(obj, scene, sew_to_source=bool(params.get("sew_to_source", False)))
        if staged:
            tmp = res.pop("clone_object", None)
            tmp_name = tmp.name if tmp is not None else res.get("clone_name", "")
            pub_name = _public_name(obj, live_name)
            try:
                _merge_mesh_into(obj, tmp, replace=False)
                _rewrite_partner_prop(obj, SEAM_PAIRS_PROP, tmp_name, pub_name, vert_offset=orig_nv)
            finally:
                _cleanup_temp_obj(tmp)
            res["clone_name"] = pub_name
            res["merged_into_target"] = True
        return res
    if op == "MIRROR_COPY":
        if scene is None:
            raise ValueError("MIRROR_COPY requires an active scene")
        res = draft_ops.mirror_copy_pattern(obj, scene, plane=params.get("mirror_plane", "LR"))
        if staged:
            tmp = res.pop("mirror_object", None)
            try:
                _merge_mesh_into(obj, tmp, replace=False)
            finally:
                _cleanup_temp_obj(tmp)
            res["mirror_name"] = _public_name(obj, live_name)
            res["merged_into_target"] = True
        return res
    if op == "MOVE_DART":
        ang = params.get("around_deg")
        return draft_ops.move_dart_around_apex(obj, angle_deg=(18.0 if ang is None else float(ang)))
    if op == "TRUE_MOUTH":
        return draft_ops.true_dart_mouth(obj)
    if op == "PARALLEL_LINE":
        return draft_ops.add_parallel_line(obj, offset_mm=params["offset_mm"])
    if op == "ADD_NOTCH":
        return draft_ops.add_alignment_notch(obj, position_frac=params["height_frac"])
    if op == "CONVERT_TO_HOLE":
        return draft_ops.convert_selection_to_hole(obj)
    if op == "SYMMETRIZE_PATTERN":
        return draft_ops.symmetrize_pattern(obj, keep_side=params.get("keep_side", "LEFT"))
    if op == "ADD_SEAM_MN":
        res = draft_ops.add_seam_mn(obj, body)
        if staged and body is not None:
            _rewrite_partner_prop(obj, SEAM_PAIRS_PROP, body.name, _public_name(body, body_live_name))
        return res
    if op == "MATCH_SEAM_LENGTHS":
        return draft_ops.match_seam_lengths(obj, body)
    if op == "SET_FOLD_LINE":
        return draft_ops.set_fold_line_properties(obj, fold_angle_deg=params.get("fold_angle_deg", 90.0), direction=params.get("fold_direction", "MOUNTAIN"))
    if op == "SET_INTERLINING":
        return draft_ops.set_piece_interlining(obj, interlining_preset=params.get("interlining_preset", "MEDIUM_WOVEN"))
    if op == "ADD_BUTTON_ROW":
        res = draft_ops.add_button_fastener_row(obj, body)
        if staged:
            partner = body if (body is not None and body.type == "MESH") else obj
            pub_p = _public_name(partner, body_live_name if partner is body else live_name)
            _rewrite_partner_prop(obj, draft_ops.BUTTONS_PROP, partner.name, pub_p)
            res["partner"] = pub_p
        return res
    if op in ("PART_TO_SEAM", "MOVE_OUTSIDE", "SETTLE_NO_PENETRATION", "BACK_TO_FLAT", "BACK_TO_PLACED"):
        return draft_ops.pre_sim_shape_prep(obj, action=op, ref_obj=body, clearance_mm=params["clearance_mm"])
    return pat_tools.apply_pattern_edit(
        obj, op, dart_width_mm=params["dart_width_mm"], dart_depth_mm=params["dart_depth_mm"],
        spread_mode=params["spread_mode"], spread_mm=params["spread_mm"], offset_mm=params["offset_mm"],
        cut_axis=params["cut_axis"], elastic_shrink=params["elastic_shrink"],
        strengthen_factor=params["strengthen_factor"], piece_state=params["piece_state"],
    )


def apply_garment_pattern_tools(context, obj, operation):
    """Staged transactional kernel for ``garment_pattern_tools``."""
    params = operation["parameters"]
    op = params["operation"]
    _mesh(context, obj, readonly=(op in ("MEASURE_EASE", "MEASURE_TAPE", "DIAGNOSE_CLOTH")))
    _check_not_linked(obj, "garment_pattern_tools target")  # i18n: model-facing staged action refusal label
    body = None
    if params.get("body_object") is not None:
        body = context.resolve(params["body_object"])
        _mesh(context, body, readonly=True)

    live_name = _staged_live_name(context, operation["target"])
    body_live_name = _staged_live_name(context, params.get("body_object"))
    try:
        res = _dispatch_pattern_op(
            obj, body, op, params, scene=context.scene, staged=True,
            live_name=live_name, body_live_name=body_live_name,
        )
    except policy_deny_read.Denied as err:
        raise RefusalError(str(err), code="DECLINED", details={"policy": "deny_read"}) from err
    except ValueError as err:
        raise RefusalError("garment_pattern_tools: %s" % err, code="VALIDATION") from err

    _update_stage(context)
    out = {k: v for k, v in res.items() if not isinstance(v, bpy.types.Object)}
    out.pop("operation", None)
    return _readback(obj, operation, pattern_operation=op, **out)


class ANGELO_OT_garment_import_pattern(bpy.types.Operator, ImportHelper):
    """Import 2D sewing patterns from DXF-AAMA (.dxf) or SVG (.svg) files into flat pattern meshes"""

    bl_idname = "angelo.garment_import_pattern"
    bl_label = "Import 2D Garment Pattern (DXF / SVG)"
    bl_description = "Import 2D sewing patterns from DXF-AAMA or SVG files as subdivided metric meshes"
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: bpy.props.StringProperty(default="*.dxf;*.svg", options={"HIDDEN"})
    unit: bpy.props.EnumProperty(name="Units", items=[(u, u, "") for u in PATTERN_UNITS], default="mm")
    fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="COTTON_POPLIN")

    def execute(self, context):
        try:
            _scope, scene, layer = _resolve_scene_only(context)
            res = pat_io.import_pattern_file(bpy.path.abspath(self.filepath), scene, unit=self.unit, fabric_preset=self.fabric_preset or "COTTON_POPLIN")
            if layer is not None:
                layer.update()
        except (policy_deny_read.Denied, ValueError, OSError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_PATTERN_RECEIPT.clear()
        _LAST_PATTERN_RECEIPT.update({k: v for k, v in res.items() if k != "objects"})
        self.report({"INFO"}, plural_(res["piece_count"], "Imported {count} 2D pattern piece", "Imported {count} 2D pattern pieces"))
        return {"FINISHED"}


class ANGELO_OT_garment_extract_patterns(bpy.types.Operator):
    """Extract flat metric 2D sewing patterns and seam pairs from a UV-seamed 3D garment mesh"""

    bl_idname = "angelo.garment_extract_patterns"
    bl_label = "Extract 2D Patterns from Mesh"
    bl_description = "Extract flat metric 2D sewing pattern islands and seam pairs from a UV-seamed garment mesh"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Body", default="")

    def execute(self, context):
        try:
            _scope, scene, layer, obj, body = _resolve_target_and_body(context, self.garment_name, self.body_name)
            check_readable_meshes([obj] + ([body] if body is not None else []))
            res = pat_io.extract_patterns_from_mesh(obj, scene, body_obj=body)
            if layer is not None:
                layer.update()
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_PATTERN_RECEIPT.clear()
        _LAST_PATTERN_RECEIPT.update({k: v for k, v in res.items() if k != "pattern_object"})
        self.report({"INFO"}, rpt_("Extracted {islands} and {seams}", islands=plural_(res["island_count"], "{count} 2D pattern island", "{count} 2D pattern islands"), seams=plural_(res["seam_edge_count"], "{count} seam edge", "{count} seam edges")))
        return {"FINISHED"}


class ANGELO_OT_garment_pattern_edit(bpy.types.Operator):
    """Apply a tailoring pattern edit (Darts, Slash & Spread, Cut, Extend, Primitives, Clone, Mirror, Piece Physics)"""

    bl_idname = "angelo.garment_pattern_edit"
    bl_label = "Edit Garment Pattern"
    bl_description = "Apply 2D tailoring pattern edits, create primitives, clone or mirror pattern pieces, or set piece physics"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Pattern", default="")
    operation: bpy.props.EnumProperty(name="Edit", items=[(o, o.replace("_", " ").title(), "") for o in _EDIT_ENUM_OPS], default="ADD_DART")
    dart_width_mm: bpy.props.FloatProperty(name="Dart Width (mm)", default=24.0, min=4.0, max=120.0)
    dart_depth_mm: bpy.props.FloatProperty(name="Dart Depth (mm)", default=80.0, min=10.0, max=250.0)
    spread_mode: bpy.props.EnumProperty(name="Spread Mode", items=[(m, m.title(), "") for m in SPREAD_MODES], default="FLARE")
    spread_mm: bpy.props.FloatProperty(name="Spread (mm)", default=45.0, min=5.0, max=250.0)
    offset_mm: bpy.props.FloatProperty(name="Extend (mm)", default=18.0, min=2.0, max=120.0)
    cut_axis: bpy.props.EnumProperty(name="Cut Axis", items=[("X", "X", ""), ("Y", "Y", ""), ("Z", "Z", "")], default="X")
    elastic_shrink: bpy.props.FloatProperty(name="Elastic Shrink", default=1.0, min=0.5, max=1.25)
    strengthen_factor: bpy.props.FloatProperty(name="Strengthen", default=1.0, min=1.0, max=20.0)
    piece_state: bpy.props.EnumProperty(name="State", items=[(s, s.title(), "") for s in PIECE_STATES], default="ACTIVE")
    primitive_shape: bpy.props.EnumProperty(name="Shape", items=[(s, s.title(), "") for s in PRIMITIVE_SHAPES], default="RECTANGLE")
    width_mm: bpy.props.FloatProperty(name="Width (mm)", default=320.0, min=30.0, max=2000.0)
    height_mm: bpy.props.FloatProperty(name="Height (mm)", default=440.0, min=30.0, max=2000.0)
    mirror_plane: bpy.props.EnumProperty(name="Mirror Plane", items=[(p, p, "") for p in MIRROR_PLANES], default="LR")
    sew_to_source: bpy.props.BoolProperty(name="Sew To Source", default=False)

    def execute(self, context):
        try:
            if self.operation == "CREATE_PRIMITIVE" and not self.garment_name:
                _scope, scene, layer = _resolve_scene_only(context)
                obj, body = None, None
            else:
                _scope, scene, layer, obj, body = _resolve_target_and_body(context, self.garment_name)
                if self.operation not in ("CREATE_PRIMITIVE", "CLONE_PATTERN", "MIRROR_COPY"):
                    check_writable_targets([obj])
                else:
                    check_readable_meshes([obj])
            params = {
                "dart_width_mm": self.dart_width_mm, "dart_depth_mm": self.dart_depth_mm,
                "spread_mode": self.spread_mode, "spread_mm": self.spread_mm, "offset_mm": self.offset_mm,
                "cut_axis": self.cut_axis, "elastic_shrink": self.elastic_shrink,
                "strengthen_factor": self.strengthen_factor, "piece_state": self.piece_state,
                "primitive_shape": self.primitive_shape, "width_mm": self.width_mm, "height_mm": self.height_mm,
                "mirror_plane": self.mirror_plane, "sew_to_source": self.sew_to_source,
                "height_frac": 0.5, "around_deg": 18.0, "clearance_mm": 6.0, "guide_region": "AUTO", "wrap_ratio": 0.48,
            }
            res = _dispatch_pattern_op(obj, body, self.operation, params, scene=scene, staged=False)
            if layer is not None:
                layer.update()
        except (policy_deny_read.Denied, ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        clean = {k: v for k, v in res.items() if not isinstance(v, bpy.types.Object)}
        _LAST_PATTERN_RECEIPT.clear()
        _LAST_PATTERN_RECEIPT.update(clean)
        tname = obj.name if obj is not None else clean.get("name", "Pattern")
        self.report({"INFO"}, rpt_("Applied pattern edit '{op}' on '{name}'", op=self.operation, name=tname))
        return {"FINISHED"}


class ANGELO_OT_garment_auto_arrange(bpy.types.Operator):
    """Wrap a flat 2D pattern piece cylindrically onto an auto-detected avatar arrangement guide"""

    bl_idname = "angelo.garment_auto_arrange"
    bl_label = "Auto-Arrange Pattern on Avatar"
    bl_description = "Wrap a flat 2D pattern piece cylindrically around an auto-detected avatar body guide"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Pattern", default="")
    body_name: bpy.props.StringProperty(name="Body", default="")
    guide_region: bpy.props.EnumProperty(name="Guide Region", items=[(g, g.replace("_", " ").title(), "") for g in GUIDE_REGIONS], default="AUTO")
    around_deg: bpy.props.FloatProperty(name="Around (deg)", default=0.0, min=-360.0, max=360.0)
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=6.0, min=0.5, max=40.0)

    def execute(self, context):
        try:
            _scope, _scene, layer, obj, body = _resolve_target_and_body(context, self.garment_name, self.body_name)
            if body is None:
                raise ValueError(Text(n_("Select an avatar body mesh alongside the pattern")))
            check_writable_targets([obj])
            check_readable_meshes([body])
            res = pat_tools.arrange_pattern_on_guide(obj, body, guide_region=self.guide_region, around_deg=self.around_deg, clearance_mm=self.clearance_mm)
            if layer is not None:
                layer.update()
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_PATTERN_RECEIPT.clear()
        _LAST_PATTERN_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Arranged '{name}' onto {region} guide", name=obj.name, region=res["guide_region"]))
        return {"FINISHED"}


class ANGELO_OT_garment_measure_ease(bpy.types.Operator):
    """Measure avatar body and dressed garment circumferences to compute tailoring ease (mm)"""

    bl_idname = "angelo.garment_measure_ease"
    bl_label = "Measure Body & Garment Ease"
    bl_description = "Measure avatar body and garment circumferences against standard size charts to compute tailoring ease"
    bl_options = {"REGISTER"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Body", default="")
    size_chart: bpy.props.EnumProperty(
        name="Size Chart",
        items=[(s, s.replace("_", " ").title(), "") for s in SIZE_CHART_PRESETS],
        default="NONE",
    )

    def execute(self, context):
        try:
            _scope, _scene, _layer, obj, body = _resolve_target_and_body(context, self.garment_name, self.body_name)
            if body is None:
                body, obj = obj, None
            check_readable_meshes([body] + ([obj] if obj is not None else []))
            res = pat_tools.measure_body_and_garment_ease(body, obj, size_chart=self.size_chart)
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_PATTERN_RECEIPT.clear()
        _LAST_PATTERN_RECEIPT.update(res)
        lvls = res["levels"]
        chest = lvls["chest_bust"]["ease_mm"]
        waist = lvls["waist"]["ease_mm"]
        self.report({"INFO"}, rpt_("Height {h} mm | Chest ease {c} mm | Waist ease {w} mm", h=res["body_height_mm"], c=chest if chest is not None else 0.0, w=waist if waist is not None else 0.0))
        return {"FINISHED"}


class ANGELO_OT_garment_diagnose(bpy.types.Operator):
    """Run non-destructive 3D stretch heatmap, penetration marker, and face-side diagnosis"""

    bl_idname = "angelo.garment_diagnose"
    bl_label = "Diagnose Cloth Stretch & Contact"
    bl_description = "Run non-destructive 3D cloth stretch heatmap, body penetration, and face-orientation diagnosis"
    bl_options = {"REGISTER"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Body", default="")
    install_overlay: bpy.props.BoolProperty(name="Show 3D Overlay", default=True)
    clear_overlay: bpy.props.BoolProperty(name="Clear Overlay", default=False)

    def execute(self, context):
        if self.clear_overlay:
            pat_tools.clear_diagnosis_overlay()
            self.report({"INFO"}, rpt_("Cleared cloth diagnosis overlay"))
            return {"FINISHED"}
        try:
            _scope, _scene, _layer, obj, body = _resolve_target_and_body(context, self.garment_name, self.body_name)
            check_readable_meshes([obj] + ([body] if body is not None else []))
            res = pat_tools.diagnose_garment_cloth(obj, body, install_overlay=self.install_overlay)
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_PATTERN_RECEIPT.clear()
        _LAST_PATTERN_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Cloth Diagnosis: max stretch {s}x, {pen} penetrating verts", s=res["max_stretch_ratio"], pen=res["penetrating_verts"]))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_garment_import_pattern,
    ANGELO_OT_garment_extract_patterns,
    ANGELO_OT_garment_pattern_edit,
    ANGELO_OT_garment_auto_arrange,
    ANGELO_OT_garment_measure_ease,
    ANGELO_OT_garment_diagnose,
    live_drape.ANGELO_OT_garment_live_drape,
)


def register():
    pat_tools.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    pat_tools.unregister()
