# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender Undoable operators and staged transactional kernel for 2D Flat Cloth Retopology & DXF Pattern Export."""

import json

import bmesh
import bpy
from bpy_extras.io_utils import ExportHelper

from . import (
    card_scene,
    garment_flat_retopo as flat_retopo,
    garment_flat_retopo_maps as retopo_maps,
    garment_flat_retopo_tools as retopo_tools,
    garment_pattern_io as pat_io,
)
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .cloth_refit_ops import check_readable_meshes
from .garment_pattern_spec import (
    FLAT_GUIDE_PROP,
    FLAT_RETOPO_OPS,
    FLAT_RETOPO_PROP,
    FLAT_SK_NAME,
    PATTERN_UNITS,
)
from .refusal_codes import RefusalError
from .ui_text import rpt_, n_
from .display_text import Text, error_message

_LAST_RETOPO_RECEIPT = {}


def last_retopo_receipt():
    return dict(_LAST_RETOPO_RECEIPT)


def _check_not_linked(obj, label):
    if obj is None:
        return
    sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def _resolve_retopo_target(context, target_name=""):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    obj = scene.objects.get(target_name) if target_name else scope.active()
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("Select a garment or 2D retopo mesh first")))
    scope.take([obj])
    return scope, scene, layer, obj


def _is_flat_guide(obj):
    return (
        obj is not None and obj.type == "MESH" and obj.data is not None
        and FLAT_GUIDE_PROP in obj.data and obj.data.shape_keys is not None
        and FLAT_SK_NAME in obj.data.shape_keys.key_blocks
    )


def _is_retopo_2d(obj):
    return obj is not None and obj.type == "MESH" and obj.data is not None and FLAT_RETOPO_PROP in obj.data


def _base_garment_name(name):
    out = str(name or "")
    for suffix in ("_3DMirror", "_Final", "_Retopo2D", "_FlatGuide"):
        if out.endswith(suffix):
            out = out[:-len(suffix)]
    return out


def _resolve_guide_and_retopo(scene, obj, guide_name=""):
    """Resolve ``(guide_obj, retopo_obj)`` cleanly whether the user selected Retopo2D, FlatGuide, or the 3D garment."""
    guide = scene.objects.get(guide_name) if guide_name else None
    if guide is not None and not _is_flat_guide(guide):
        guide = None
    retopo = None
    if _is_retopo_2d(obj):
        retopo = obj
        if guide is None:
            try:
                gname = json.loads(str(obj.data.get(FLAT_RETOPO_PROP, "{}"))).get("guide_name", "")
                cand = scene.objects.get(gname) if gname else None
                if _is_flat_guide(cand):
                    guide = cand
            except (ValueError, TypeError):
                pass
    elif _is_flat_guide(obj):
        guide = guide or obj

    base = _base_garment_name(obj.name)
    if guide is None:
        cand = scene.objects.get(f"{base}_FlatGuide")
        guide = cand if _is_flat_guide(cand) else next(
            (c for c in scene.objects if _is_flat_guide(c) and f'"source_mesh": "{obj.name}"' in str(c.data.get(FLAT_GUIDE_PROP, ""))),
            None,
        )
    if retopo is None:
        g_base = _base_garment_name(guide.name) if guide is not None else base
        cand = scene.objects.get(f"{g_base}_Retopo2D") or scene.objects.get(f"{base}_Retopo2D")
        if cand is not None and cand.type == "MESH" and not _is_flat_guide(cand):
            retopo = cand
        elif guide is not None:
            retopo = next(
                (c for c in scene.objects if _is_retopo_2d(c) and f'"guide_name": "{guide.name}"' in str(c.data.get(FLAT_RETOPO_PROP, ""))),
                None,
            )
    return guide, retopo


_READONLY_RETOPO_OPS = frozenset({"ANALYZE_GUIDE", "VERIFY_SEAMS", "BAKE_GUIDE_MAPS"})


def _copy_mesh_into_target(dst_obj, src_obj, *, copy_world=True):
    bm_copy = bmesh.new()
    bm_copy.from_mesh(src_obj.data)
    if copy_world:
        from . import mesh_transform
        mesh_transform.bake(bm_copy, dst_obj.matrix_world.inverted() @ src_obj.matrix_world)
    bm_copy.to_mesh(dst_obj.data)
    bm_copy.free()
    dst_obj.data.update()


def apply_garment_flat_retopo(context, obj, operation):
    """Staged transactional kernel for ``garment_flat_retopo`` (dispatches every op explicitly; read-only ops never overwrite ``obj.data``)."""
    params = operation["parameters"]
    op = params["operation"]
    _mesh(context, obj, readonly=(op in _READONLY_RETOPO_OPS))
    _check_not_linked(obj, "garment_flat_retopo target")  # i18n: model-facing staged action refusal label
    guide_arg = context.resolve(params["guide_object"]) if params.get("guide_object") is not None else None
    if guide_arg is not None:
        _mesh(context, guide_arg, readonly=True)
    stage_scene = context.scene
    out_name = (params.get("output_name") or "").strip() or None
    temp_objs, temp_mats = [], []

    def _get_guide():
        if _is_flat_guide(guide_arg):
            return guide_arg, None
        if _is_flat_guide(obj):
            return obj, None
        g_res = flat_retopo.prepare_flat_retopo_guide(guide_arg or obj, stage_scene, crease_angle_deg=params["crease_angle_deg"])
        temp_objs.append(g_res["guide_object"])
        return g_res["guide_object"], g_res

    def _get_retopo(g_obj):
        if _is_retopo_2d(obj):
            return obj, None
        r_res = flat_retopo.build_matched_2d_retopo(g_obj, stage_scene, spacing_mm=params["spacing_mm"])
        temp_objs.append(r_res["retopo_object"])
        return r_res["retopo_object"], r_res

    try:
        if op == "ANALYZE_GUIDE":
            g_obj, g_res = _get_guide()
            res = retopo_tools.analyze_flat_guide(g_obj)
            if g_res is not None:
                res.update(guide_triangles=g_res["triangles"], crease_verts=g_res["crease_verts"])
        elif op == "VERIFY_SEAMS":
            g_obj, _ = _get_guide()
            retopo_tools.analyze_flat_guide(g_obj)
            r_obj, _ = _get_retopo(g_obj)
            res = retopo_tools.verify_seam_status(r_obj, g_obj)
            res.pop("seam_reports", None)
        elif op == "BAKE_GUIDE_MAPS":
            g_obj, _ = _get_guide()
            r_obj = obj if _is_retopo_2d(obj) else None
            before_imgs = set(bpy.data.images.keys())
            before_mats = set(bpy.data.materials.keys())
            res = retopo_maps.bake_retopo_guide_maps(g_obj, r_obj, stage_scene)
            preview = stage_scene.objects.get(retopo_maps.RETOPO_PREVIEW_PLANE)
            if preview is not None:
                temp_objs.append(preview)
            for nm in set(bpy.data.images.keys()) - before_imgs:
                context.track_id(bpy.data.images[nm])
            for nm in set(bpy.data.materials.keys()) - before_mats:
                temp_mats.append(bpy.data.materials[nm])
        elif op == "PREPARE_GUIDE":
            g_res = flat_retopo.prepare_flat_retopo_guide(guide_arg or obj, stage_scene, crease_angle_deg=params["crease_angle_deg"])
            g_obj = g_res.pop("guide_object")
            temp_objs.append(g_obj)
            _copy_mesh_into_target(obj, g_obj, copy_world=False)
            if FLAT_GUIDE_PROP in g_obj.data:
                obj.data[FLAT_GUIDE_PROP] = g_obj.data[FLAT_GUIDE_PROP]
            if obj.data.shape_keys is None:
                obj.shape_key_add(name="Basis", from_mix=False)
            sk = obj.data.shape_keys.key_blocks.get(FLAT_SK_NAME) or obj.shape_key_add(name=FLAT_SK_NAME, from_mix=False)
            src_sk = g_obj.data.shape_keys.key_blocks[FLAT_SK_NAME].data
            for i in range(min(len(sk.data), len(src_sk))):
                sk.data[i].co = src_sk[i].co.copy()
            sk.value = 1.0
            context.track_id(obj.data.shape_keys)
            res = g_res
        elif op in ("INSET_PIECES", "INSET_FOLD_LINES"):
            g_obj, _ = _get_guide()
            res = retopo_tools.inset_guide_pieces(g_obj) if op == "INSET_PIECES" else retopo_tools.inset_fold_lines(g_obj)
            if g_obj is not obj:
                _copy_mesh_into_target(obj, g_obj, copy_world=False)
        elif op == "BUILD_2D_RETOPO":
            g_obj, _ = _get_guide()
            r_res = flat_retopo.build_matched_2d_retopo(g_obj, stage_scene, spacing_mm=params["spacing_mm"])
            r_obj = r_res.pop("retopo_object")
            temp_objs.append(r_obj)
            _copy_mesh_into_target(obj, r_obj, copy_world=False)
            if FLAT_RETOPO_PROP in r_obj.data:
                obj.data[FLAT_RETOPO_PROP] = r_obj.data[FLAT_RETOPO_PROP]
            res = r_res
        elif op in ("MATCH_SEAMS", "SNAP_OUTLINE", "CONNECT_ROWS", "MIRROR_SYMMETRY", "SUBDIVIDE_2D", "FIX_QUADS", "COLLAPSE_KEEP_UV"):
            g_obj, _ = _get_guide()
            r_obj, _ = _get_retopo(g_obj)
            if op == "MATCH_SEAMS":
                retopo_tools.analyze_flat_guide(g_obj)
                res = retopo_tools.match_seam_vertex_counts(r_obj, g_obj)
            elif op == "SNAP_OUTLINE":
                res = retopo_tools.snap_retopo_to_outline(r_obj, g_obj)
            elif op == "CONNECT_ROWS":
                res = retopo_tools.connect_rows_2d(r_obj)
            elif op == "MIRROR_SYMMETRY":
                res = retopo_tools.mirror_retopo_symmetry(r_obj, g_obj)
            elif op == "SUBDIVIDE_2D":
                res = retopo_tools.subdivide_2d_retopo(r_obj, g_obj, stage_scene)
                mir = stage_scene.objects.get(f"{r_obj.name}_3DMirror")
                if mir is not None:
                    temp_objs.append(mir)
            elif op == "FIX_QUADS":
                res = retopo_tools.fix_nonconvex_quads(r_obj)
            else:
                res = retopo_tools.collapse_keep_uv(r_obj)
            if r_obj is not obj:
                _copy_mesh_into_target(obj, r_obj, copy_world=False)
        elif op == "MIRROR_UV":
            res = retopo_tools.mirror_uv_barycentric(obj)
        elif op == "SYNC_3D_MIRROR":
            g_obj, _ = _get_guide()
            r_obj, _ = _get_retopo(g_obj)
            res = flat_retopo.sync_2d_retopo_to_3d_mirror(r_obj, g_obj, stage_scene)
            m_obj = res.pop("mirror_object")
            temp_objs.append(m_obj)
            _copy_mesh_into_target(obj, m_obj, copy_world=True)
        elif op == "FINALIZE_3D":
            g_obj, _ = _get_guide()
            r_obj, _ = _get_retopo(g_obj)
            res = flat_retopo.finalize_2d_retopo(r_obj, g_obj, stage_scene, weld_mm=params["weld_mm"], output_name=out_name)
            f_obj = res.pop("final_object")
            mir = stage_scene.objects.get(f"{r_obj.name}_3DMirror")
            if mir is not None:
                temp_objs.append(mir)
            temp_objs.append(f_obj)
            _copy_mesh_into_target(obj, f_obj, copy_world=True)
        else:  # FULL_2D_RETOPO
            g_obj, g_res = _get_guide()
            a_res = retopo_tools.analyze_flat_guide(g_obj)
            r_obj, r_res = _get_retopo(g_obj)
            f_res = flat_retopo.finalize_2d_retopo(r_obj, g_obj, stage_scene, weld_mm=params["weld_mm"], output_name=out_name)
            f_obj = f_res.pop("final_object")
            mir = stage_scene.objects.get(f"{r_obj.name}_3DMirror")
            if mir is not None:
                temp_objs.append(mir)
            temp_objs.append(f_obj)
            _copy_mesh_into_target(obj, f_obj, copy_world=True)
            res = {
                "guide_triangles": g_res["triangles"] if g_res else len(g_obj.data.polygons),
                "crease_verts": g_res["crease_verts"] if g_res else 0,
                "sewn_seams_analyzed": a_res["sewn_seam_edges"],
                "islands": r_res["islands"] if r_res else a_res["islands"],
                **f_res,
            }
        if out_name:
            res["output_name"] = out_name
    except ValueError as err:
        raise RefusalError("garment_flat_retopo: %s" % err, code="VALIDATION") from err
    finally:
        for tmp in temp_objs:
            m = tmp.data if tmp is not None else None
            try:
                bpy.data.objects.remove(tmp, do_unlink=True)
            except ReferenceError:
                pass
            if m is not None and m.users == 0:
                try:
                    bpy.data.meshes.remove(m)
                except ReferenceError:
                    pass
        for mat in temp_mats:
            if mat is not None and mat.users == 0:
                try:
                    bpy.data.materials.remove(mat)
                except ReferenceError:
                    pass

    _update_stage(context)
    clean = {k: v for k, v in res.items() if not isinstance(v, bpy.types.Object)}
    return _readback(obj, operation, retopo_operation=op, **clean)


class ANGELO_OT_garment_flat_retopo(bpy.types.Operator):
    """Run 2D-authoritative flat cloth retopology steps (Prepare, Analyze, Inset, Build, Verify, Match, Bake Maps, Sync, Finalize)"""

    bl_idname = "angelo.garment_flat_retopo"
    bl_label = "2D Flat Cloth Retopology"
    bl_description = "Run 2D-authoritative flat cloth retopology, seam verification, diagnostic baking, and 3D mirror sync"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Target Mesh", default="")
    guide_name: bpy.props.StringProperty(name="Flat Guide", default="")
    operation: bpy.props.EnumProperty(name="Step", items=[(o, o.replace("_", " ").title(), "") for o in FLAT_RETOPO_OPS], default="PREPARE_GUIDE")
    spacing_mm: bpy.props.FloatProperty(name="Quad Spacing (mm)", default=28.0, min=5.0, max=120.0)
    crease_angle_deg: bpy.props.FloatProperty(name="Crease Angle", default=28.0, min=10.0, max=85.0)
    weld_mm: bpy.props.FloatProperty(name="Seam Weld (mm)", default=2.5, min=0.1, max=15.0)
    live_sync: bpy.props.BoolProperty(name="Live 3D Mirror Sync", default=True)

    def execute(self, context):
        try:
            _scope, scene, layer, obj = _resolve_retopo_target(context, self.garment_name)
            check_readable_meshes([obj])
            op = self.operation
            guide, retopo = _resolve_guide_and_retopo(scene, obj, self.guide_name)
            obj_is_source = False
            if guide is not None and not _is_flat_guide(obj) and not _is_retopo_2d(obj):
                try:
                    obj_is_source = json.loads(str(guide.data.get(FLAT_GUIDE_PROP, "{}"))).get("source_mesh") == obj.name
                except (ValueError, TypeError):
                    obj_is_source = False
            retopo_tgt = retopo or (obj if (not _is_flat_guide(obj) and not obj_is_source) else None)
            if op == "PREPARE_GUIDE":
                src = obj
                if _is_flat_guide(obj):
                    try:
                        sname = json.loads(str(obj.data.get(FLAT_GUIDE_PROP, "{}"))).get("source_mesh", "")
                        src = scene.objects.get(sname) or obj
                    except (ValueError, TypeError):
                        src = obj
                res = flat_retopo.prepare_flat_retopo_guide(src, scene, crease_angle_deg=self.crease_angle_deg)
            elif op == "ANALYZE_GUIDE":
                if guide is None:
                    guide = flat_retopo.prepare_flat_retopo_guide(obj, scene, crease_angle_deg=self.crease_angle_deg)["guide_object"]
                res = retopo_tools.analyze_flat_guide(guide)
            elif op == "INSET_PIECES":
                res = retopo_tools.inset_guide_pieces(guide or obj)
            elif op == "INSET_FOLD_LINES":
                res = retopo_tools.inset_fold_lines(guide or obj)
            elif op == "BUILD_2D_RETOPO":
                if guide is None:
                    guide = flat_retopo.prepare_flat_retopo_guide(obj, scene, crease_angle_deg=self.crease_angle_deg)["guide_object"]
                res = flat_retopo.build_matched_2d_retopo(guide, scene, spacing_mm=self.spacing_mm)
            elif op == "VERIFY_SEAMS":
                if retopo_tgt is None:
                    raise ValueError(Text(n_("Run Build 2D Retopo before verifying seams")))
                res = retopo_tools.verify_seam_status(retopo_tgt, guide)
            elif op == "MATCH_SEAMS":
                if retopo_tgt is None:
                    raise ValueError(Text(n_("Run Build 2D Retopo before matching seams")))
                res = retopo_tools.match_seam_vertex_counts(retopo_tgt, guide)
            elif op == "SNAP_OUTLINE":
                if guide is None or retopo_tgt is None:
                    raise ValueError(Text(n_("Run Prepare 2D Guide and Build 2D Retopo before snapping outline")))
                res = retopo_tools.snap_retopo_to_outline(retopo_tgt, guide)
            elif op == "CONNECT_ROWS":
                if retopo_tgt is None:
                    raise ValueError(Text(n_("Run Build 2D Retopo before connecting rows")))
                res = retopo_tools.connect_rows_2d(retopo_tgt)
            elif op == "MIRROR_SYMMETRY":
                if retopo_tgt is None:
                    raise ValueError(Text(n_("Run Build 2D Retopo before mirroring symmetry")))
                res = retopo_tools.mirror_retopo_symmetry(retopo_tgt, guide)
            elif op == "SUBDIVIDE_2D":
                if guide is None or retopo_tgt is None:
                    raise ValueError(Text(n_("Run Prepare 2D Guide and Build 2D Retopo before subdividing 2D Retopo")))
                res = retopo_tools.subdivide_2d_retopo(retopo_tgt, guide, scene)
            elif op == "FIX_QUADS":
                if retopo_tgt is None:
                    raise ValueError(Text(n_("Run Build 2D Retopo before fixing quads")))
                res = retopo_tools.fix_nonconvex_quads(retopo_tgt)
            elif op == "COLLAPSE_KEEP_UV":
                if retopo_tgt is None:
                    raise ValueError(Text(n_("Run Build 2D Retopo before collapsing short edges")))
                res = retopo_tools.collapse_keep_uv(retopo_tgt)
            elif op == "MIRROR_UV":
                res = retopo_tools.mirror_uv_barycentric(retopo_tgt or obj)
            elif op == "BAKE_GUIDE_MAPS":
                if guide is None:
                    guide = flat_retopo.prepare_flat_retopo_guide(obj, scene, crease_angle_deg=self.crease_angle_deg)["guide_object"]
                res = retopo_maps.bake_retopo_guide_maps(guide, retopo, scene)
            elif op == "SYNC_3D_MIRROR":
                if guide is None:
                    raise ValueError(Text(n_("Run Prepare 2D Guide before syncing 3D Mirror")))
                if retopo_tgt is None:
                    raise ValueError(Text(n_("Run Build 2D Retopo before syncing 3D Mirror")))
                res = flat_retopo.sync_2d_retopo_to_3d_mirror(retopo_tgt, guide, scene)
                res.update(retopo_maps.toggle_live_3d_mirror_sync(retopo_tgt, guide, enabled=self.live_sync))
            elif op == "FINALIZE_3D":
                if guide is None:
                    raise ValueError(Text(n_("Run Prepare 2D Guide before finalizing 2D Retopo")))
                if retopo_tgt is None:
                    raise ValueError(Text(n_("Run Build 2D Retopo before finalizing 2D Retopo")))
                res = flat_retopo.finalize_2d_retopo(retopo_tgt, guide, scene, weld_mm=self.weld_mm)
            else:
                g_res = flat_retopo.prepare_flat_retopo_guide(obj, scene, crease_angle_deg=self.crease_angle_deg)
                r_res = flat_retopo.build_matched_2d_retopo(g_res["guide_object"], scene, spacing_mm=self.spacing_mm)
                res = flat_retopo.finalize_2d_retopo(r_res["retopo_object"], g_res["guide_object"], scene, weld_mm=self.weld_mm)
            if layer is not None:
                layer.update()
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        clean = {k: v for k, v in res.items() if not isinstance(v, bpy.types.Object)}
        _LAST_RETOPO_RECEIPT.clear()
        _LAST_RETOPO_RECEIPT.update(clean)
        self.report({"INFO"}, rpt_("2D Flat Retopo '{op}' completed", op=self.operation))
        return {"FINISHED"}


class ANGELO_OT_garment_export_pattern(bpy.types.Operator, ExportHelper):
    """Export active 2D garment pattern outline, internal lines, and notches to DXF-AAMA (.dxf) or SVG (.svg)"""

    bl_idname = "angelo.garment_export_pattern"
    bl_label = "Export 2D Garment Pattern (DXF / SVG)"
    bl_description = "Export active 2D garment pattern outline, internal lines, and notches to DXF-AAMA or SVG"
    bl_options = {"REGISTER"}

    filename_ext = ".dxf"
    filter_glob: bpy.props.StringProperty(default="*.dxf;*.svg", options={"HIDDEN"})
    file_format: bpy.props.EnumProperty(
        name="Format",
        items=[("DXF", "DXF-AAMA (.dxf)", "Standard CAD sewing pattern DXF-AAMA"), ("SVG", "SVG (.svg)", "Scalable Vector Graphics 2D pattern")],
        default="DXF",
    )
    unit: bpy.props.EnumProperty(name="Units", items=[(u, u, "") for u in PATTERN_UNITS], default="mm")

    def check(self, _context):
        import os

        ext = ".svg" if str(self.file_format or "DXF").upper() == "SVG" else ".dxf"
        self.filename_ext = ext
        filepath = self.filepath
        if not filepath or not os.path.basename(filepath):
            return False
        base, cur_ext = os.path.splitext(filepath)
        if cur_ext.lower() == ext:
            return False
        new_path = (base + ext) if cur_ext.lower() in (".dxf", ".svg") else bpy.path.ensure_ext(filepath, ext)
        if new_path != filepath:
            self.filepath = new_path
            return True
        return False

    def execute(self, context):
        try:
            from pathlib import Path
            from . import owned_paths

            _scope, _scene, _layer, obj = _resolve_retopo_target(context)
            check_readable_meshes([obj])
            out_path = bpy.path.abspath(self.filepath)
            fmt = str(self.file_format or "DXF").upper()
            if out_path.lower().endswith(".svg"):
                fmt = "SVG"
            elif fmt == "SVG" and not out_path.lower().endswith(".svg"):
                out_path = str(Path(out_path).with_suffix(".svg"))
            owned_paths.require_writable(out_path)
            if fmt == "SVG":
                res = pat_io.export_mesh_to_svg(obj, out_path, unit=self.unit)
            else:
                res = pat_io.export_mesh_to_dxf(obj, out_path, unit=self.unit)
        except (ValueError, OSError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_RETOPO_RECEIPT.clear()
        _LAST_RETOPO_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Exported {fmt} pattern '{name}'", fmt=fmt, name=obj.name))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_garment_flat_retopo, ANGELO_OT_garment_export_pattern)


def register():
    retopo_maps.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    retopo_maps.unregister()
