# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 UE5 Groom v1.5 Alembic (.abc) extractor, attribute writer & export operator."""

import os

import bpy
import numpy as np

from .groom_abc_ogawa import COORD_PRESETS, inspect_ogawa_groom, write_ue5_groom_abc
from .refusal_codes import RefusalError
from .ui_text import n_, rpt_
from .v300_path_guard import require_write_path


def write_ue5_curves_attributes(curves_data, *, region_ids=None, guide_flags=None,
                                root_uvs=None, radii=None, strand_colors=None):
    """Populate UE5 Groom v1.5 attributes onto a Blender 5.3 ``bpy.data.hair_curves`` datablock.

    Preserves ``growth_zone_id`` (scalp 0..4) untouched and writes ``hair_region_id`` + ``groom_group_id``
    (semantic UE5 groups 0=head_hair, 1=mustache, 2=beard, 3=stubble, 4=eyebrows), ``groom_guide``,
    ``groom_root_uv``, ``groom_width`` (point diameter), and ``groom_color`` (point RGB).
    """
    n_curves = len(curves_data.curves)
    n_pts = len(curves_data.points)
    if n_curves == 0 or n_pts == 0:
        return

    def _get_or_new(name, data_type, domain):
        attr = curves_data.attributes.get(name)
        if attr is not None and (attr.data_type != data_type or attr.domain != domain):
            curves_data.attributes.remove(attr)
            attr = None
        return attr or curves_data.attributes.new(name, data_type, domain)

    reg = np.zeros(n_curves, dtype=np.int32) if region_ids is None else np.asarray(region_ids, dtype=np.int32).reshape(n_curves)
    _get_or_new("hair_region_id", "INT", "CURVE").data.foreach_set("value", reg)
    _get_or_new("groom_group_id", "INT", "CURVE").data.foreach_set("value", reg)

    gd = np.ones(n_curves, dtype=np.int32) if guide_flags is None else np.asarray(guide_flags, dtype=np.int32).reshape(n_curves)
    _get_or_new("groom_guide", "INT", "CURVE").data.foreach_set("value", gd)

    if root_uvs is not None and len(root_uvs) == n_curves:
        ruv = np.asarray(root_uvs, dtype=np.float32).reshape(n_curves, 2)
    else:
        ruv = np.full((n_curves, 2), 0.5, dtype=np.float32)
    _get_or_new("groom_root_uv", "FLOAT2", "CURVE").data.foreach_set("vector", ruv.ravel())

    if radii is not None and len(radii) == n_pts:
        diam = np.maximum(np.asarray(radii, dtype=np.float32) * 2.0, 1e-5)
    else:
        rad_attr = curves_data.attributes.get("radius")
        if rad_attr is not None and len(rad_attr.data) == n_pts:
            r_buf = np.empty(n_pts, dtype=np.float32)
            rad_attr.data.foreach_get("value", r_buf)
            diam = np.maximum(r_buf * 2.0, 1e-5)
        else:
            diam = np.full(n_pts, 0.002, dtype=np.float32)
    _get_or_new("groom_width", "FLOAT", "POINT").data.foreach_set("value", diam)

    # Expand curve-domain strand colors onto point domain as FLOAT_COLOR for viewport + ABC extraction.
    if strand_colors is not None:
        sc = np.clip(np.asarray(strand_colors, dtype=np.float32), 0.0, 1.0)
        if len(sc) == n_curves:
            counts = np.array([len(c.points) for c in curves_data.curves], dtype=np.int32)
            pt_rgb = np.repeat(sc[:, :3], counts, axis=0)
        elif len(sc) == n_pts:
            pt_rgb = sc[:, :3]
        else:
            pt_rgb = np.full((n_pts, 3), [0.18, 0.11, 0.07], dtype=np.float32)
        rgba = np.ones((n_pts, 4), dtype=np.float32)
        rgba[:, :3] = pt_rgb
        _get_or_new("groom_color", "FLOAT_COLOR", "POINT").data.foreach_set("color", rgba.ravel())


def _has_active_hair_dynamics(curves_obj):
    """Return True when ``curves_obj`` has an unmuted Hair Dynamics modifier in Physics mode."""
    for mod in getattr(curves_obj, "modifiers", ()):
        if getattr(mod, "type", "") != "NODES" or not getattr(mod, "show_viewport", True):
            continue
        ng = getattr(mod, "node_group", None)
        if ng is None:
            continue
        is_hair_dyn = (
            mod.name == "Angelo_HairDynamics"
            or ng.get("angelo_hair_dynamics_v1") == 1
            or ng.name == "Hair Dynamics"
            or ng.name.startswith("Hair Dynamics.")
        )
        if not is_hair_dyn:
            continue
        props = getattr(mod, "properties", None)
        inps = getattr(props, "inputs", None) if props is not None else None
        if inps is not None:
            for it in getattr(getattr(ng, "interface", None), "items_tree", ()):
                if getattr(it, "item_type", "") == "SOCKET" and getattr(it, "name", "") == "Mode":
                    holder = inps[it.identifier] if it.identifier in inps else getattr(inps, it.identifier, None)
                    val = holder.get("value", 0) if hasattr(holder, "get") else getattr(holder, "value", 0)
                    if val == 1 or str(val).startswith("Physics"):
                        return True
        elif curves_obj.get("angelo_hair_dynamics_v1"):
            return True
    return False


def extract_curves_for_ue5_abc(curves_obj, *, allow_rest_pose=False, depsgraph=None):
    """Extract world-space positions, counts, and UE5 Groom v1.5 attributes from a CURVES object."""
    if curves_obj is None or curves_obj.type != "CURVES" or curves_obj.data is None:
        raise RefusalError("export_groom_abc: expected a Blender CURVES object", code="VALIDATION")
    if not allow_rest_pose and _has_active_hair_dynamics(curves_obj):
        raise RefusalError(
            f"export_groom_abc: '{curves_obj.name}' has active Hair Dynamics simulation; UE5 Groom v1.5 .abc "
            "only writes static single-sample rest curves. Use the EXPORT_ALEMBIC job for animated simulated hair, "
            "or remove/mute Hair Dynamics first.",
            code="UNSUPPORTED",
        )
    ev_obj = curves_obj.evaluated_get(depsgraph) if (depsgraph is not None and hasattr(curves_obj, "evaluated_get")) else curves_obj
    cd = getattr(ev_obj, "data", None) or curves_obj.data
    n_curves = len(cd.curves)
    n_pts = len(cd.points)
    if n_curves == 0 or n_pts == 0:
        raise RefusalError(f"export_groom_abc: curves object {curves_obj.name!r} is empty", code="VALIDATION")

    counts = np.array([len(c.points) for c in cd.curves], dtype=np.int32)
    pos_local = np.empty(n_pts * 3, dtype=np.float32)
    cd.attributes["position"].data.foreach_get("vector", pos_local)
    pos_local = pos_local.reshape(n_pts, 3).astype(np.float64)

    mw = np.array(ev_obj.matrix_world, dtype=np.float64)
    pos_world = pos_local @ mw[:3, :3].T + mw[:3, 3][None, :]
    scale_est = float(np.cbrt(max(abs(np.linalg.det(mw[:3, :3])), 1e-12)))

    def _read_int(attr_name, default_val):
        a = cd.attributes.get(attr_name)
        if a is not None and a.domain == "CURVE" and len(a.data) == n_curves:
            buf = np.empty(n_curves, dtype=np.int32)
            a.data.foreach_get("value", buf)
            return buf
        return np.full(n_curves, default_val, dtype=np.int32)

    group_ids = _read_int("groom_group_id", 0)
    if cd.attributes.get("groom_group_id") is None and cd.attributes.get("hair_region_id") is not None:
        group_ids = _read_int("hair_region_id", 0)
    guides = _read_int("groom_guide", 1)

    ruv_attr = cd.attributes.get("groom_root_uv") or cd.attributes.get("surface_uv_coordinate")
    if ruv_attr is not None and ruv_attr.domain == "CURVE" and len(ruv_attr.data) == n_curves:
        ruv_buf = np.empty(n_curves * 2, dtype=np.float32)
        ruv_attr.data.foreach_get("vector", ruv_buf)
        root_uvs = ruv_buf.reshape(n_curves, 2)
    else:
        root_uvs = np.full((n_curves, 2), 0.5, dtype=np.float32)

    gw_attr = cd.attributes.get("groom_width")
    rad_attr = cd.attributes.get("radius")
    if gw_attr is not None and gw_attr.domain == "POINT" and len(gw_attr.data) == n_pts:
        w_buf = np.empty(n_pts, dtype=np.float32)
        gw_attr.data.foreach_get("value", w_buf)
        widths = w_buf.astype(np.float64) * scale_est
    elif rad_attr is not None and rad_attr.domain == "POINT" and len(rad_attr.data) == n_pts:
        r_buf = np.empty(n_pts, dtype=np.float32)
        rad_attr.data.foreach_get("value", r_buf)
        widths = r_buf.astype(np.float64) * 2.0 * scale_est
    else:
        widths = np.full(n_pts, 0.002 * scale_est, dtype=np.float64)

    gc_attr = cd.attributes.get("groom_color")
    sc_attr = cd.attributes.get("strand_color")
    if gc_attr is not None and gc_attr.domain == "POINT" and len(gc_attr.data) == n_pts:
        c_buf = np.empty(n_pts * 4, dtype=np.float32)
        gc_attr.data.foreach_get("color", c_buf)
        colors = c_buf.reshape(n_pts, 4)[:, :3]
    elif sc_attr is not None and sc_attr.domain == "CURVE" and len(sc_attr.data) == n_curves:
        c_buf = np.empty(n_curves * 4, dtype=np.float32)
        sc_attr.data.foreach_get("color", c_buf)
        colors = np.repeat(c_buf.reshape(n_curves, 4)[:, :3], counts, axis=0)
    else:
        colors = np.full((n_pts, 3), [0.18, 0.11, 0.07], dtype=np.float32)

    return {
        "points": pos_world,
        "counts": counts,
        "groom_group_id": group_ids,
        "groom_guide": guides,
        "groom_root_uv": root_uvs,
        "groom_width": widths,
        "groom_color": colors,
    }


def export_groom_abc(curves_obj, filepath, *, coord_preset="ALEMBIC_YUP_CM",
                     ue5_scale=1.0, ue5_offset_cm=(0.0, 0.0, 0.0),
                     export_groups=None, cubic_bezier=False, verify=True, enforce_path_guard=True):
    """Export a Blender CURVES object to a verified UE5 Groom v1.5 Ogawa ``.abc`` file."""
    if enforce_path_guard:
        path = str(require_write_path(filepath, forbid_symlinks=True))
    else:
        path = os.path.abspath(os.path.expanduser(str(filepath or "").strip()))
    if not path or not path.lower().endswith(".abc"):
        raise RefusalError("export_groom_abc: filepath must end with '.abc'", code="VALIDATION")
    if str(coord_preset or "").upper() not in COORD_PRESETS:
        raise RefusalError(f"export_groom_abc: invalid coord_preset {coord_preset!r}", code="VALIDATION")

    ext = extract_curves_for_ue5_abc(curves_obj)
    try:
        summary = write_ue5_groom_abc(
            path,
            ext["points"],
            ext["counts"],
            groom_name=curves_obj.name,
            groom_group_id=ext["groom_group_id"],
            groom_guide=ext["groom_guide"],
            groom_root_uv=ext["groom_root_uv"],
            groom_width=ext["groom_width"],
            groom_color=ext["groom_color"],
            coord_preset=coord_preset,
            ue5_scale=float(ue5_scale),
            ue5_offset_cm=tuple(float(x) for x in ue5_offset_cm),
            export_groups=export_groups,
            cubic_bezier=bool(cubic_bezier),
            verify=bool(verify),
        )
    except (ValueError, OSError) as exc:
        raise RefusalError(f"export_groom_abc: {exc}", code="IO_ERROR") from exc

    return summary


class ANGELO_OT_export_groom_abc(bpy.types.Operator):
    """Export active Hair Curves as a UE5 Groom v1.5 Alembic (.abc) file"""

    bl_idname = "angelo.export_groom_abc"
    bl_label = "Export UE5 Groom Alembic (.abc)"
    bl_description = "Export active Hair Curves with UE5 Groom v1.5 attributes (group ID, guide, root UV, width, color)"
    bl_options = {"REGISTER"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", default="//Angelo_Groom.abc")
    coord_preset: bpy.props.EnumProperty(
        name="Coordinates",
        items=[
            ("ALEMBIC_YUP_CM", "Alembic Y-Up (cm, UE5 Default)", "Standard Alembic Y-up in centimeters"),
            ("UE5_ZUP_CM", "UE5 Direct Z-Up (cm)", "Unreal Z-up centimeters (zero rotation)"),
            ("BLENDER_ZUP_M", "Blender Meters", "Alembic Y-up in meters for 1:1 Blender round-trip"),
        ],
        default="ALEMBIC_YUP_CM",
    )
    ue5_scale: bpy.props.FloatProperty(name="Scale", default=1.0, min=0.01, max=100.0)

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "CURVES":
            self.report({"WARNING"}, "Select a Hair Curves object first.")
            return {"CANCELLED"}
        path = bpy.path.abspath(self.filepath)
        if not path.lower().endswith(".abc"):
            path = f"{path}.abc"
        try:
            res = export_groom_abc(obj, path, coord_preset=self.coord_preset, ue5_scale=self.ue5_scale)
        except RefusalError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_(
                n_("Exported UE5 Groom v1.5 ({curves} curves, {size} B) -> {filepath}"),
                curves=res["curves"],
                size=res["bytes"],
                filepath=res["filepath"],
            ),
        )
        return {"FINISHED"}


CLASSES = (ANGELO_OT_export_groom_abc,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    from .studios.anyhair import operators as ah_ops
    ah_ops.register()


def unregister():
    from .studios.anyhair import operators as ah_ops
    ah_ops.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
