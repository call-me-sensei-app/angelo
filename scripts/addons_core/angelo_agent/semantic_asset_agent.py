# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Agent tool adapter & Blender scene importer for Semantic Local & Studio Asset Search (v3.2.0)."""

from pathlib import Path

from . import gltf_morph, semantic_asset_index as sidx
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path

try:
    import bpy
    from bpy.props import BoolProperty, EnumProperty, StringProperty
except ImportError:
    bpy = None


def pull_asset_into_scene(record, *, scene=None, location=None):
    """Import/append a semantically matched local or studio 3D asset directly into Blender."""
    if bpy is None:
        raise RuntimeError("pull_asset_into_scene requires Blender runtime.")
    fp = require_read_path(record["path"])
    if not fp.is_file():
        raise RefusalError(f"Indexed asset file no longer exists: {fp.name}", code="VALIDATION")
    ext = fp.suffix.lower()
    sc = scene or bpy.context.scene
    before = set(bpy.data.objects)
    created_mats = []

    if ext == ".blend":
        with bpy.data.libraries.load(str(fp), link=False) as (data_from, data_to):
            if record.get("kind") == "material" and data_from.materials:
                data_to.materials = list(data_from.materials[:8])
            elif data_from.objects:
                data_to.objects = list(data_from.objects[:64])
            elif data_from.materials:
                data_to.materials = list(data_from.materials[:8])
        for o in (data_to.objects or ()):
            if o is not None and o.name not in sc.collection.objects:
                sc.collection.objects.link(o)
        created_mats = [m.name for m in (data_to.materials or ()) if m is not None]
    elif ext in {".glb", ".gltf"}:
        bpy.ops.import_scene.gltf(filepath=str(fp), **gltf_morph.import_options(fp))
    elif ext in {".usd", ".usda", ".usdc", ".usdz"}:
        bpy.ops.wm.usd_import(filepath=str(fp))
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=str(fp))
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(fp))
    elif ext == ".vrm":
        from . import vrm_sandbox
        vrm_sandbox.import_vrm_file(str(fp))
    elif ext in {".step", ".stp", ".iges", ".igs", ".3dm"}:
        from . import cad_import_ops
        fmt, verts, faces, edges = cad_import_ops._detect_and_parse_cad(str(fp), None, "AUTO", 0.001)
        cad_import_ops.materialize_cad_object(sc, fp.stem[:48], verts, faces, edges, {"format": fmt}, create_dims=False)
    elif ext == ".mtlx":
        from . import materialx_io
        parsed = materialx_io.parse_mtlx_xml(fp.read_text(encoding="utf-8", errors="ignore"))
        mat = bpy.data.materials.new(parsed.get("material_name") or fp.stem)
        materialx_io.sync_openpbr_to_principled(mat, parsed.get("params") or {}, parsed.get("nodegraph"))
        created_mats.append(mat.name)
    elif ext == ".spz":
        from . import gsplat_edit_ops as gops
        arrs = gops.read_spz_v2(str(fp))
        gops._write_pointcloud_splat(fp.stem, arrs["positions"], arrs["radiance_base"], arrs["scales"], arrs["rotations"], scene=sc)
    elif ext == ".ply":
        bpy.ops.wm.ply_import(filepath=str(fp))
    else:
        raise RefusalError(f"Unsupported semantic asset extension: {ext}", code="UNSUPPORTED")

    created_objs = [o for o in bpy.data.objects if o not in before]
    if location is not None and len(location) == 3:
        dx, dy, dz = float(location[0]), float(location[1]), float(location[2])
        for o in created_objs:
            if o.parent is None:
                o.location = (o.location[0] + dx, o.location[1] + dy, o.location[2] + dz)
    return {
        "imported": True,
        "asset_id": record.get("id", ""),
        "name": record.get("name", fp.stem),
        "kind": record.get("kind", "model"),
        "objects": [o.name for o in created_objs],
        "materials": created_mats,
        "scene_changed": bool(created_objs or created_mats),
    }


def _lookup_record(raw_id, db_path=None):
    aid = str(raw_id).split("semantic:", 1)[-1]
    idx = sidx.SemanticAssetIndex(db_path=db_path)
    try:
        return idx.get_record(aid)
    finally:
        idx.close()


def search(_agent, args, *, db_path=None):
    """Agent tool handler for ``angelo_library_search(source='semantic', ...)``."""
    idx = sidx.SemanticAssetIndex(db_path=db_path)
    try:
        if idx.count() == 0:
            sidx.index_default_libraries(idx)
        limit = int(args.get("limit", 8))
        offset = max(0, int(args.get("offset", 0)))
        query = str(args.get("query", "") or "")
        if query.startswith("similar:"):
            aid = query.split("similar:", 1)[1].strip().removeprefix("semantic:")
            hits = idx.find_similar(aid, limit=limit + offset)
            total = len(hits)
            hits = hits[offset:offset + limit]
        else:
            hits, total = idx.search(query, kind=args.get("kind"), limit=limit, offset=offset, return_total=True)
    finally:
        idx.close()
    items = [
        {
            "id": f"semantic:{h['id']}",
            "title": h["name"],
            "kind": h["kind"],
            "source": h["source"],
            "tags": h.get("tags", ""),
            "score": h["score"],
        }
        for h in hits
    ]
    out = {"query": args.get("query", ""), "source": "semantic", "total": total, "items": items, "scene_changed": False}
    if offset + len(items) < total:
        out["next_offset"] = offset + len(items)
    return out


def precondition(_agent, args, *, db_path=None):
    rec = _lookup_record(args["item_id"], db_path=db_path)
    if rec is None:
        raise RefusalError("No local/studio semantic asset matches this id; run angelo_library_search(source='semantic').", code="VALIDATION")
    fp = require_read_path(rec["path"])
    if not fp.is_file():
        raise RefusalError(f"Asset file missing on disk: {fp.name}", code="VALIDATION")
    return (rec["id"], rec["name"], rec["kind"], tuple(args.get("location") or ()))


def import_item(agent, args, *, db_path=None):
    rec = _lookup_record(args["item_id"], db_path=db_path)
    if rec is None:
        raise RefusalError("No local/studio semantic asset matches this id.", code="VALIDATION")
    sc = getattr(getattr(agent, "window", None), "scene", None) if agent is not None else None
    return pull_asset_into_scene(rec, scene=sc, location=args.get("location"))


if bpy is not None:
    class ANGELO_OT_semantic_asset_search(bpy.types.Operator):
        bl_idname = "angelo.semantic_asset_search"
        bl_label = "Semantic Local & Studio Asset Search"
        bl_description = "Search local and studio .blend, USD, material, rig, CAD & 3DGS libraries by description and pull into scene"
        bl_options = {"REGISTER", "UNDO"}

        query: StringProperty(name="Description", default="")
        kind: EnumProperty(
            name="Kind",
            items=(
                ("ALL", "All", ""), ("model", "Models", ""), ("material", "Materials", ""),
                ("rig", "Rigs / VRM", ""), ("cad", "CAD", ""), ("splat", "3DGS Splats", ""), ("usd", "USD", ""),
            ),
            default="ALL",
        )
        pull_top_match: BoolProperty(name="Pull Top Match Into Scene", default=True)

        def invoke(self, context, _event):
            return context.window_manager.invoke_props_dialog(self, width=360)

        def execute(self, context):
            idx = sidx.SemanticAssetIndex()
            try:
                if idx.count() == 0:
                    sidx.index_default_libraries(idx)
                hits = idx.search(self.query, kind=None if self.kind == "ALL" else self.kind, limit=6)
            finally:
                idx.close()
            from .ui_text import rpt_
            if not hits:
                self.report({"WARNING"}, rpt_("No local/studio assets matched '{query}'.", query=self.query))
                return {"CANCELLED"}
            top = hits[0]
            if self.pull_top_match:
                try:
                    res = pull_asset_into_scene(top, scene=context.scene)
                    self.report({"INFO"}, rpt_("Pulled '{name}' (score {score}): {objects} obj, {materials} mat.", name=top["name"], score=top["score"], objects=len(res["objects"]), materials=len(res["materials"])))
                except Exception as exc:
                    self.report({"ERROR"}, rpt_("Could not pull '{name}': {error}", name=top["name"], error=exc))
                    return {"CANCELLED"}
            else:
                names = ", ".join(h["name"] for h in hits[:4])
                self.report({"INFO"}, rpt_("Top matches: {names}", names=names))
            return {"FINISHED"}

    SEMANTIC_AGENT_CLASSES = (ANGELO_OT_semantic_asset_search,)
else:
    SEMANTIC_AGENT_CLASSES = ()
