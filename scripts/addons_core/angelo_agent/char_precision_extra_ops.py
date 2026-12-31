# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Additional Character Precision operators: Ref Board Image Loader, Pre-Review Audit Sheet, and Hair Sculpt Polish."""

import json
import os
from pathlib import Path

import bpy

from . import (
    card_scene,
    hair_sculpt_layers as hair_layers,
    policy_deny_read,
    ref_board_overlay as ref_ov,
)
from .char_precision_spec import HAIR_LAYER_NAMES
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .cloth_refit_pipeline import _mesh_world_arrays
from .ui_text import iface_, n_, plural_, rpt_
from .display_text import Text, error_message

_LAST_EXTRA_RECEIPT = {}
_REF_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".exr"})
_REF_VIEW_NAMES = frozenset({"front", "back", "left", "right", "top"})
_AUDIT_PASS = n_("Pass")
_AUDIT_FAIL = n_("Needs Fix")


def _default_audit_sheet_path(obj_name):
    from . import owned_paths, private_roots

    safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in (obj_name or "mesh"))
    fname = f"{safe}_audit_sheet.json"
    blend_fp = getattr(bpy.data, "filepath", "") or ""
    if blend_fp:
        try:
            folder = owned_paths.make_dir_beside(os.path.dirname(blend_fp), ".angelo")
            return os.path.join(folder, fname)
        except (OSError, PermissionError):
            pass
    return str(private_roots.scratch_root() / fname)


def last_extra_receipt():
    return dict(_LAST_EXTRA_RECEIPT)


def _resolve_scope(context):
    return card_scene.resolve(context)


class ANGELO_OT_ref_board_load_images(bpy.types.Operator):
    bl_idname = "angelo.ref_board_load_images"
    bl_label = "Load 5-View Reference Images"
    bl_description = "Load orthographic FRONT/BACK/LEFT/RIGHT/TOP reference image planes into the scene"
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(name="Reference Image", subtype="FILE_PATH", default="")
    filter_glob: bpy.props.StringProperty(default="*.png;*.jpg;*.jpeg;*.webp;*.exr", options={"HIDDEN"})
    front_path: bpy.props.StringProperty(name="Front Image", default="")
    back_path: bpy.props.StringProperty(name="Back Image", default="")
    left_path: bpy.props.StringProperty(name="Left Image", default="")
    right_path: bpy.props.StringProperty(name="Right Image", default="")
    top_path: bpy.props.StringProperty(name="Top Image", default="")
    target_height_m: bpy.props.FloatProperty(name="Reference Height (m)", default=1.70, min=0.1, max=20.0)
    distance_m: bpy.props.FloatProperty(name="Plane Distance (m)", default=1.20, min=0.1, max=20.0)

    def _resolve_paths(self, scene):
        paths = {
            "FRONT": self.front_path.strip(),
            "BACK": self.back_path.strip(),
            "LEFT": self.left_path.strip(),
            "RIGHT": self.right_path.strip(),
            "TOP": self.top_path.strip(),
        }
        paths = {k: v for k, v in paths.items() if v}
        raw_fp = self.filepath.strip()
        if raw_fp:
            picked = Path(os.path.abspath(os.path.expanduser(bpy.path.abspath(raw_fp))))
            real_picked = Path(os.path.realpath(picked))
            if policy_deny_read.denies(picked) or policy_deny_read.denies(real_picked):
                raise policy_deny_read.Denied(policy_deny_read.TOOL_DENIED)
            if picked.is_dir():
                folder = picked
            else:
                picked_view = picked.stem.upper() if picked.stem.lower() in _REF_VIEW_NAMES else "FRONT"
                paths.setdefault(picked_view, str(picked))
                folder = picked.parent
            if not (policy_deny_read.denies(folder) or policy_deny_read.denies(Path(os.path.realpath(folder)))) and folder.is_dir():
                for sib in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
                    if sib.is_file() and sib.suffix.lower() in _REF_IMAGE_EXTS and sib.stem.lower() in _REF_VIEW_NAMES:
                        if not (policy_deny_read.denies(sib) or policy_deny_read.denies(Path(os.path.realpath(sib)))):
                            paths.setdefault(sib.stem.upper(), str(sib))
        if not paths and scene is not None and "angelo_ref_board_paths" in scene:
            try:
                raw = json.loads(str(scene["angelo_ref_board_paths"]))
                if isinstance(raw, dict):
                    paths = {str(k).upper(): str(v) for k, v in raw.items() if v}
            except ValueError:
                pass
        return paths

    def invoke(self, context, _event):
        try:
            scene = _resolve_scope(context).scene
        except card_scene.Refused:
            scene = getattr(context, "scene", None)
        try:
            has_paths = bool(self._resolve_paths(scene))
        except policy_deny_read.Denied as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        if has_paths:
            return self.execute(context)
        if bpy.app.background or getattr(context, "window_manager", None) is None or getattr(context, "window", None) is None:
            self.report({"ERROR"}, rpt_("Provide at least one reference image path (FRONT/BACK/LEFT/RIGHT/TOP)"))
            return {"CANCELLED"}
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            scene = scope.scene
            paths = self._resolve_paths(scene)
            if not paths:
                raise ValueError(Text(n_("Provide at least one reference image path (FRONT/BACK/LEFT/RIGHT/TOP)")))
            rec = ref_ov.load_reference_board_images(
                scene, paths, target_height_m=self.target_height_m, distance_m=self.distance_m,
            )
        except (policy_deny_read.Denied, ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_EXTRA_RECEIPT.clear()
        _LAST_EXTRA_RECEIPT.update(rec)
        self.report({"INFO"}, plural_(
            len(rec["loaded_views"]),
            "Loaded {count} reference view plane",
            "Loaded {count} reference view planes",
        ))
        return {"FINISHED"}


class ANGELO_OT_ref_board_audit_sheet(bpy.types.Operator):
    bl_idname = "angelo.ref_board_audit_sheet"
    bl_label = "Export Pre-Review Audit Sheet"
    bl_description = "Generate a structured 5-view silhouette, geometry, and triangle-budget audit sheet"
    bl_options = {"REGISTER"}

    object_name: bpy.props.StringProperty(name="Mesh", default="")
    reference_name: bpy.props.StringProperty(name="Reference Mesh", default="")
    out_path: bpy.props.StringProperty(name="Output JSON Path", default="")
    resolution: bpy.props.IntProperty(name="Resolution", default=128, min=64, max=512)
    tri_budget: bpy.props.IntProperty(name="Triangle Budget", default=25000, min=100, max=200000)

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            scene = scope.scene
            obj = scene.objects.get(self.object_name) if self.object_name else scope.active()
            if obj is None or obj.type != "MESH":
                raise ValueError(Text(n_("Select a mesh object first")))
            ref = scene.objects.get(self.reference_name) if self.reference_name else None
            scope.take([obj] + ([ref] if ref is not None and ref != obj else []))
            check_readable_meshes([obj] + ([ref] if ref is not None else []))
            tv, _te, tt = _mesh_world_arrays(obj)
            rv, rt = (None, None)
            if ref is not None:
                rv, _re, rt = _mesh_world_arrays(ref)
            report = ref_ov.audit_meshes_five_views(
                tv, tt, rv, rt, resolution=self.resolution, tri_budget=self.tri_budget, scene=scene,
            )
            raw_out = self.out_path.strip()
            out_fp = os.path.abspath(os.path.expanduser(bpy.path.abspath(raw_out))) if raw_out else _default_audit_sheet_path(obj.name)
            from . import owned_paths
            owned_paths.require_writable(out_fp)
            sheet = ref_ov.export_pre_review_audit_sheet(obj, report, out_path=out_fp)
        except (ValueError, OSError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_EXTRA_RECEIPT.clear()
        _LAST_EXTRA_RECEIPT.update(sheet)
        sil = sheet["silhouette"]
        mode_lbl = iface_(ref_ov.MODE_LABELS.get(sil.get("mode", "SELF_SYMMETRY"), ref_ov.MODE_LABELS["SELF_SYMMETRY"]))
        status_lbl = iface_(_AUDIT_PASS if sheet["passed"] else _AUDIT_FAIL)
        fname = os.path.basename(str(sheet.get("out_path") or "")) or "audit_sheet.json"
        self.report({"INFO"}, rpt_(
            "Audit sheet saved to {file} ({status}, min IoU {iou}, {mode})",
            file=fname, status=status_lbl, iou="%.3f" % sil["min_iou"], mode=mode_lbl,
        ))
        return {"FINISHED"}


class ANGELO_OT_hair_sculpt_polish(bpy.types.Operator):
    bl_idname = "angelo.hair_sculpt_polish"
    bl_label = "Polish Hair Sculpt Layers"
    bl_description = "Orient head colliders outward, resolve multi-layer hair clearance, and install clamped outlines"
    bl_options = {"REGISTER", "UNDO"}

    orient_colliders: bpy.props.BoolProperty(name="Orient Collider Normals", default=True)
    resolve_clearance: bpy.props.BoolProperty(name="Resolve Multi-Layer Clearance", default=True)
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=3.5, min=0.5, max=25.0)
    install_outline: bpy.props.BoolProperty(name="Install Clamped Outline", default=True)
    outline_thickness_mm: bpy.props.FloatProperty(name="Outline Thickness (mm)", default=1.2, min=0.2, max=5.0)
    tip_taper: bpy.props.FloatProperty(name="Tip Taper", default=0.25, min=0.0, max=1.0)

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            scene, layer = scope.scene, scope.view_layer()
            order = {name: i for i, name in enumerate(HAIR_LAYER_NAMES)}
            tagged = [o for o in scene.objects if o.type == "MESH" and o.library is None and hair_layers.HAIR_LAYER_PROP in o]
            if tagged:
                hair_objs = sorted(tagged, key=lambda o: order.get(str(o.get(hair_layers.HAIR_LAYER_PROP, "MID")).upper(), 2))
            else:
                active = scope.active()
                hair_objs = [active] if (active is not None and active.type == "MESH") else []
            if not hair_objs:
                raise ValueError(Text(n_("Select or tag at least one hair layer mesh first")))
            hair_set = set(hair_objs)
            colliders = [o for o in scope.selected() if o.type == "MESH" and o.library is None and o not in hair_set]
            if not colliders:
                colliders = [
                    o for o in scene.objects
                    if o.type == "MESH" and o.library is None and o not in hair_set
                    and any(tok in o.name.lower() for tok in ("head", "neck", "body", "collider", "skull"))
                ]
            scope.take(hair_objs + colliders)
            check_writable_targets(hair_objs + (colliders if self.orient_colliders else []))

            oriented = 0
            if self.orient_colliders:
                for col_obj in colliders:
                    if hair_layers.orient_collider_normals_outward(col_obj):
                        oriented += 1
            pushed_total = 0
            cumulative = list(colliders)
            if self.resolve_clearance:
                for h_obj in hair_objs:
                    if cumulative:
                        clr = hair_layers.resolve_multilayer_hair_clearance(
                            h_obj, cumulative, clearance_mm=self.clearance_mm,
                        )
                        pushed_total += int(clr.get("pushed_verts", 0))
                    cumulative.append(h_obj)
            outlines = []
            if self.install_outline:
                for h_obj in hair_objs:
                    outlines.append(hair_layers.install_clamped_hair_outline(
                        h_obj, thickness_mm=self.outline_thickness_mm, tip_taper=self.tip_taper,
                    ))
            if layer is not None:
                layer.update()
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}

        rec = {
            "hair_layers": len(hair_objs),
            "colliders_checked": len(colliders),
            "colliders_flipped": oriented,
            "pushed_verts": pushed_total,
            "outlines_installed": len(outlines),
        }
        _LAST_EXTRA_RECEIPT.clear()
        _LAST_EXTRA_RECEIPT.update(rec)
        self.report({"INFO"}, rpt_(
            "Polished {layers} ({pushed} cleared, {outlines})",
            layers=plural_(rec["hair_layers"], "{count} hair layer", "{count} hair layers"),
            pushed=plural_(pushed_total, "{count} vert", "{count} verts"),
            outlines=plural_(len(outlines), "{count} outline", "{count} outlines"),
        ))
        return {"FINISHED"}


class ANGELO_OT_visual_diagnostic_sheet(bpy.types.Operator):
    bl_idname = "angelo.visual_diagnostic_sheet"
    bl_label = "Capture Visual Diagnostic Sheet"
    bl_description = "Render a uniform-scale turnaround or B&W silhouette PNG contact sheet and show it in an open Image Editor if present"
    bl_options = {"REGISTER"}

    object_name: bpy.props.StringProperty(name="Mesh", default="")
    mode: bpy.props.EnumProperty(
        name="Mode",
        items=(
            ("TURNAROUND", "Turnaround (4-View MatCap)", "4-angle uniform-scale orthographic MatCap contact sheet"),
            ("SILHOUETTE", "Silhouette (4-View B&W)", "4-angle pure black-and-white geometric silhouette sheet"),
            ("TURNAROUND_8", "Turnaround (8-View 360°)", "8-angle eye-level 360-degree orthographic contact sheet"),
        ),
        default="TURNAROUND",
    )
    out_path: bpy.props.StringProperty(name="Output PNG Path", default="")
    open_editor: bpy.props.BoolProperty(name="Show in Image Editor", default=True)

    def execute(self, context):
        import shutil
        import tempfile
        import uuid
        from pathlib import Path
        from . import live_windows, owned_paths, references as ref_mod, scene_queries, view_capture

        opened_in_editor = False
        try:
            scope = _resolve_scope(context)
            window = getattr(context, "window", None) or live_windows.first(bpy.context.window_manager)
            scene = scope.scene
            obj = scene.objects.get(self.object_name) if self.object_name else scope.active()
            targets = [scene_queries.object_handle(obj)] if (obj is not None and obj.type == "MESH") else []
            if self.mode == "TURNAROUND_8":
                views = ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK_RIGHT", "BACK", "BACK_LEFT", "LEFT", "FRONT_LEFT"]
                shading, res = "MATCAP", 1024
            elif self.mode == "SILHOUETTE":
                views, shading, res = ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK"], "SILHOUETTE", 768
            else:
                views, shading, res = ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK"], "MATCAP", 768
            args = {"views": views, "shading": shading, "resolution": res, "sheet": True}
            if targets:
                args["targets"] = targets
                if shading != "SILHOUETTE":
                    args["isolate"] = True
            raw_out = self.out_path.strip()
            reserved_fd, reserved_path, write_ok = None, None, False
            if raw_out:
                out_fp = os.path.abspath(os.path.expanduser(bpy.path.abspath(raw_out)))
                owned_paths.require_writable(out_fp)
                Path(out_fp).parent.mkdir(parents=True, exist_ok=True)
            else:
                raw_stem = obj.name if obj is not None else (scene.name or "scene")
                stem = "".join(c if (c.isalnum() or c in "-_") else "_" for c in raw_stem).strip("_") or "scene"
                base_dir = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else tempfile.gettempdir()
                prefix = f"{stem}_{self.mode.lower()}_sheet"
                Path(base_dir).mkdir(parents=True, exist_ok=True)
                seq = 0
                while True:
                    cand = os.path.join(base_dir, f"{prefix}.png" if seq == 0 else f"{prefix}_{seq:03d}.png")
                    owned_paths.require_writable(cand)
                    try:
                        reserved_fd = os.open(cand, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                        out_fp = reserved_path = cand
                        break
                    except FileExistsError:
                        seq += 1
            try:
                with tempfile.TemporaryDirectory(prefix="angelo-diag-sheet-") as tmp_dir:
                    store = ref_mod.ReferenceStore(str(Path(tmp_dir)), str(uuid.uuid4()))
                    res_view = view_capture.execute(window, args, store)
                    first = (res_view.get("views") or [{}])[0]
                    src = first.get("path")
                    if not src or not os.path.isfile(src):
                        raise ValueError(Text(n_("Diagnostic sheet capture produced no PNG output")))
                    data = Path(src).read_bytes()
                    if reserved_fd is not None:
                        fd_local, reserved_fd = reserved_fd, None
                        with os.fdopen(fd_local, "wb") as out_fh:
                            out_fh.write(data)
                    else:
                        shutil.copy2(src, out_fp)
                    write_ok = True
            except Exception:
                if reserved_fd is not None:
                    try:
                        os.close(reserved_fd)
                    except OSError:
                        pass
                if reserved_path is not None and not write_ok:
                    try:
                        os.unlink(reserved_path)
                    except OSError:
                        pass
                raise
            if self.open_editor and not getattr(bpy.app, "background", False):
                editor_space = next(
                    (a.spaces.active for a in live_windows.areas(window)
                     if a.type == "IMAGE_EDITOR" and a.spaces.active),
                    None,
                )
                if editor_space is not None:
                    editor_space.image = bpy.data.images.load(out_fp, check_existing=False)
                    opened_in_editor = True
        except (ValueError, OSError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        rec = {
            "out_path": out_fp, "mode": self.mode, "views": views,
            "shading": shading, "opened_in_editor": opened_in_editor,
        }
        _LAST_EXTRA_RECEIPT.clear()
        _LAST_EXTRA_RECEIPT.update(rec)
        fname = os.path.basename(out_fp)
        if opened_in_editor:
            self.report({"INFO"}, rpt_("Diagnostic sheet saved to {file} and shown in Image Editor", file=fname))
        else:
            self.report({"INFO"}, rpt_("Diagnostic sheet saved to {file}", file=fname))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_ref_board_load_images,
    ANGELO_OT_ref_board_audit_sheet,
    ANGELO_OT_hair_sculpt_polish,
    ANGELO_OT_visual_diagnostic_sheet,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
