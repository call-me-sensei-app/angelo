# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Live OpenUSD Stage Editor using Blender 5.3's bundled pxr.Usd / Sdf / UsdGeom libraries (v3.0.0)."""

from pathlib import Path

import bpy

from .action_budget import _update_stage
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path


def _pxr():
    try:
        from pxr import Gf, Sdf, Usd, UsdGeom, Vt
        return Gf, Sdf, Usd, UsdGeom, Vt
    except ImportError as err:
        raise RefusalError("OpenUSD pxr Python bindings unavailable in this build", code="UNSUPPORTED") from err


def execute_usd_stage_op(p, scene=None):
    """Execute a real OpenUSD stage composition operation without flattening referenced/sublayered geometry."""
    Gf, Sdf, Usd, UsdGeom, Vt = _pxr()
    op = p["operation"]
    sp = require_read_path(p["stage_path"]) if op in {"INSPECT_STAGE", "INSPECT_TREE", "SYNC_TO_SCENE", "SYNC_INPLACE"} else require_write_path(p["stage_path"])
    prim_path = str(p["prim_path"])

    if op == "CREATE_STAGE":
        sp.parent.mkdir(parents=True, exist_ok=True)
        stage = Usd.Stage.CreateNew(str(sp))
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(stage, 1.0)
        world = UsdGeom.Xform.Define(stage, "/World")
        stage.SetDefaultPrim(world.GetPrim())
        asset = UsdGeom.Cube.Define(stage, prim_path)
        asset.CreateSizeAttr(1.0)
        if p.get("variant_set"):
            vset = asset.GetPrim().GetVariantSets().AddVariantSet(p["variant_set"])
            for vname, sz in ((p.get("variant_name") or "High", 1.0), ("Low", 0.5)):
                vset.AddVariant(vname)
                vset.SetVariantSelection(vname)
                with vset.GetVariantEditContext():
                    asset.CreateSizeAttr(sz)
            vset.SetVariantSelection(p.get("variant_name") or "High")
        if p.get("payload_path"):
            asset.GetPrim().GetPayloads().AddPayload(str(require_read_path(p["payload_path"])))
        stage.GetRootLayer().Save()
        return {"stage_path": str(sp), "operation": op, "default_prim": "/World", "prim_path": prim_path}

    if not sp.is_file():
        raise RefusalError(f"usd_stage_edit stage file not found: {sp}", code="VALIDATION")
    load_set = Usd.Stage.LoadAll if p.get("load_payload", True) else Usd.Stage.LoadNone
    stage = Usd.Stage.Open(str(sp), load=load_set)
    root = stage.GetRootLayer()

    if op == "ADD_SUBLAYER":
        sub = str(require_read_path(p["sublayer_path"]))
        if sub not in list(root.subLayerPaths):
            root.subLayerPaths.append(sub)
        root.Save()
        return {"stage_path": str(sp), "sublayers": list(root.subLayerPaths)}

    if op == "SET_VARIANT":
        prim = stage.GetPrimAtPath(prim_path)
        if not prim.IsValid():
            prim = stage.OverridePrim(prim_path)
        vsets = prim.GetVariantSets()
        vs = vsets.GetVariantSet(p["variant_set"])
        if p["variant_name"] not in vs.GetVariantNames():
            vs.AddVariant(p["variant_name"])
        vs.SetVariantSelection(p["variant_name"])
        root.Save()
        return {
            "stage_path": str(sp), "prim_path": prim_path,
            "variant_set": p["variant_set"], "selected_variant": vs.GetVariantSelection(),
            "variants": list(vs.GetVariantNames()),
        }

    if op == "TOGGLE_PAYLOAD":
        prim = stage.GetPrimAtPath(prim_path)
        if not prim.IsValid():
            prim = stage.OverridePrim(prim_path)
        if p.get("payload_path"):
            prim.GetPayloads().AddPayload(str(require_read_path(p["payload_path"])))
            root.Save()
        if p.get("load_payload", True):
            stage.Load(Sdf.Path(prim_path))
        else:
            stage.Unload(Sdf.Path(prim_path))
        return {"stage_path": str(sp), "prim_path": prim_path, "is_loaded": bool(prim.IsLoaded())}

    if op == "AUTHOR_OVERRIDE":
        # Non-destructive opinion authored via `over` on root layer (source sublayer untouched!)
        over_prim = stage.OverridePrim(prim_path)
        authored = []
        if p.get("override_translate") is not None:
            xf = UsdGeom.Xformable(over_prim)
            t_op = next((o for o in xf.GetOrderedXformOps() if o.GetOpType() == UsdGeom.XformOp.TypeTranslate), None)
            if t_op is None:
                t_op = xf.AddTranslateOp()
            tv = p["override_translate"]
            t_op.Set(Gf.Vec3d(float(tv[0]), float(tv[1]), float(tv[2])))
            authored.append("xformOp:translate")
        if p.get("override_scale") is not None:
            xf = UsdGeom.Xformable(over_prim)
            s_op = next((o for o in xf.GetOrderedXformOps() if o.GetOpType() == UsdGeom.XformOp.TypeScale), None)
            if s_op is None:
                s_op = xf.AddScaleOp()
            sv = p["override_scale"]
            s_op.Set(Gf.Vec3f(float(sv[0]), float(sv[1]), float(sv[2])))
            authored.append("xformOp:scale")
        if p.get("override_color") is not None:
            gprim = UsdGeom.Gprim(over_prim)
            c = p["override_color"]
            gprim.CreateDisplayColorAttr().Set(Vt.Vec3fArray([Gf.Vec3f(float(c[0]), float(c[1]), float(c[2]))]))
            authored.append("primvars:displayColor")
        if p.get("override_visibility") is not None:
            vis = str(p["override_visibility"]).lower()
            UsdGeom.Imageable(over_prim).CreateVisibilityAttr().Set(vis)
            authored.append("visibility")
        root.Save()
        return {"stage_path": str(sp), "prim_path": prim_path, "overridden_attrs": authored}

    if op == "SYNC_TO_SCENE":
        if scene is not None:
            before = set(scene.objects)
            bpy.ops.wm.usd_import(filepath=str(sp))
            prim_names = {pr.GetName(): str(pr.GetPath()) for pr in stage.TraverseAll()}
            for o in scene.objects:
                if o not in before:
                    o["angelo_usd_stage_path"] = str(sp)
                    o["angelo_usd_prim_path"] = prim_names.get(o.name, prim_path)
        return {"stage_path": str(sp), "synced_to_scene": True, "scene_objects": len(scene.objects) if scene else 0}

    if op == "SYNC_INPLACE":
        # Non-destructive in-place viewport sync: updates transforms, scale, color & visibility on bound prim objects!
        updated = []
        if scene is not None:
            by_prim = {o.get("angelo_usd_prim_path"): o for o in scene.objects if o.get("angelo_usd_prim_path")}
            for prim in stage.TraverseAll():
                ppath = str(prim.GetPath())
                obj = by_prim.get(ppath) or scene.objects.get(prim.GetName())
                if obj is None:
                    continue
                obj["angelo_usd_prim_path"] = ppath
                obj["angelo_usd_stage_path"] = str(sp)
                img = UsdGeom.Imageable(prim)
                vis_attr = img.GetVisibilityAttr()
                if vis_attr and vis_attr.HasValue():
                    obj.hide_viewport = (str(vis_attr.Get()).lower() == "invisible")
                xf = UsdGeom.Xformable(prim)
                for xop in xf.GetOrderedXformOps():
                    val = xop.Get()
                    if val is None:
                        continue
                    if xop.GetOpType() == UsdGeom.XformOp.TypeTranslate:
                        obj.location = (float(val[0]), float(val[1]), float(val[2]))
                    elif xop.GetOpType() == UsdGeom.XformOp.TypeScale:
                        obj.scale = (float(val[0]), float(val[1]), float(val[2]))
                sz_attr = prim.GetAttribute("size")
                if sz_attr and sz_attr.HasValue() and obj.type == "MESH":
                    sz = float(sz_attr.Get())
                    obj.scale = (sz, sz, sz)
                updated.append({"object": obj.name, "prim_path": ppath, "hidden": bool(obj.hide_viewport)})
        return {"stage_path": str(sp), "synced_inplace": True, "updated_count": len(updated), "updated": updated}

    if op == "INSPECT_TREE":
        def _tree(pr, depth=0):
            vsets = {vn: {"selected": pr.GetVariantSets().GetVariantSet(vn).GetVariantSelection(),
                          "options": list(pr.GetVariantSets().GetVariantSet(vn).GetVariantNames())}
                     for vn in pr.GetVariantSets().GetNames()}
            node = {
                "path": str(pr.GetPath()), "name": pr.GetName(), "type": pr.GetTypeName(),
                "loaded": bool(pr.IsLoaded()), "has_payload": bool(pr.HasAuthoredPayloads()),
                "variants": vsets, "children": [],
            }
            if depth < 8:
                node["children"] = [_tree(c, depth + 1) for c in pr.GetChildren()]
            return node
        root_p = stage.GetPseudoRoot()
        return {
            "stage_path": str(sp), "sublayers": list(root.subLayerPaths),
            "tree": [_tree(c) for c in root_p.GetChildren()],
        }

    # INSPECT_STAGE
    prims_out = []
    for prim in stage.TraverseAll():
        vsets = {vn: prim.GetVariantSets().GetVariantSet(vn).GetVariantSelection()
                 for vn in prim.GetVariantSets().GetNames()}
        prims_out.append({
            "path": str(prim.GetPath()), "type": prim.GetTypeName(),
            "loaded": bool(prim.IsLoaded()), "variants": vsets,
        })
    return {
        "stage_path": str(sp), "sublayers": list(root.subLayerPaths),
        "prim_count": len(prims_out), "prims": prims_out[:64],
    }


def apply_usd_stage_edit(context, operation):
    """Execute or queue live OpenUSD stage composition without writing disk during staged PREVIEW."""
    p = operation["parameters"]
    op = p["operation"]
    if op in {"INSPECT_STAGE", "INSPECT_TREE"}:
        res = execute_usd_stage_op(p, scene=context.scene)
        _update_stage(context)
        return res
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        _pxr()  # Validate pxr availability early during PREVIEW
        context.extras.setdefault("v300_usd_ops", []).append(dict(p))
        _update_stage(context)
        return {"planned": True, "operation": op, "stage_path": p["stage_path"], "prim_path": p["prim_path"]}
    res = execute_usd_stage_op(p, scene=context.scene)
    _update_stage(context)
    return res
