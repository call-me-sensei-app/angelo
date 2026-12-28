# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python ISO 10303-21 STEP-SPF OpenBIM IFC 2x3/4/4.3 Exporter, Importer & Inspector."""

try:
    import bmesh
    import bpy
    from mathutils import Vector
except ImportError:
    bmesh = None
    bpy = None
    Vector = None

try:
    from .action_budget import _update_stage
except ImportError:
    def _update_stage(_context):
        return None
from .arch_ifc_export import (
    _esc_ifc,
    _ifc_guid,
    _infer_ifc_class,
    build_ifc43_text as _build_ifc43_text,
)
from .arch_ifc_parse import (
    _BIM_ELEMENT_CLASSES,
    _IFC_STR_RE,
    _parse_enum,
    _parse_float,
    _parse_ifc_entities,
    _parse_ref,
    _parse_ref_list,
    _parse_str,
    _resolve_ifc_units,
    _split_ifc_args,
    _transform_mesh,
)
from .arch_ifc_solids import _IfcGeometryResolver
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path

MAX_IFC_BYTES = 512 * 1024 * 1024


def build_ifc43_text(scene, objs, project_name="Angelo_BIM_Project",
                     lat_deg=35.6762, lon_deg=139.6503, elev_m=40.0, crs_epsg="EPSG:4326"):
    """Serialize Blender meshes + BIM metadata into standards-compliant ISO 10303-21 IFC4X3_ADD2 STEP-SPF."""
    return _build_ifc43_text(
        scene, objs, project_name=project_name,
        lat_deg=lat_deg, lon_deg=lon_deg, elev_m=elev_m, crs_epsg=crs_epsg,
        bmesh_mod=bmesh,
    )


def parse_ifc_step(text):
    """Parse ISO 10303-21 STEP-SPF IFC2x3/IFC4/IFC4.3 with full IFCLOCALPLACEMENT, units, solids, mapped items & openings."""
    entities = _parse_ifc_entities(text)
    length_scale, angle_scale = _resolve_ifc_units(entities)
    resolver = _IfcGeometryResolver(entities, length_scale, angle_scale)

    # Parse PropertySets linked to elements
    props_by_eid = {}
    pset_vals = {}
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCPROPERTYSINGLEVALUE":
            args = _split_ifc_args(args_str)
            pname = _parse_str(args[0]) if len(args) >= 1 else None
            if pname:
                val_tok = args[2] if len(args) >= 3 else ""
                sval = _parse_str(val_tok)
                fval = _parse_float(val_tok)
                if sval is not None:
                    val = sval
                elif fval is not None:
                    val = fval
                else:
                    val = _parse_enum(val_tok, "")
                pset_vals[eid] = (pname, val)
    pset_dict = {}
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCPROPERTYSET":
            args = _split_ifc_args(args_str)
            d = {}
            prop_refs = _parse_ref_list(args[4]) if len(args) >= 5 else _parse_ref_list(args_str)
            for r in prop_refs:
                if r in pset_vals:
                    k, v = pset_vals[r]
                    d[k] = v
            pset_dict[eid] = d
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCRELDEFINESBYPROPERTIES":
            args = _split_ifc_args(args_str)
            if len(args) >= 6:
                el_refs = _parse_ref_list(args[4])
                ps_ref = _parse_ref(args[5])
                if ps_ref in pset_dict:
                    for el_r in el_refs:
                        props_by_eid.setdefault(el_r, {}).update(pset_dict[ps_ref])

    # Parse Spatial Storeys & Element-to-Storey Containment
    storey_names = {}
    storeys_info = []
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCBUILDINGSTOREY":
            args = _split_ifc_args(args_str)
            st_name = _parse_str(args[2]) if len(args) >= 3 else None
            st_name = st_name or f"Storey_{eid}"
            pl_id = _parse_ref(args[5]) if len(args) >= 6 else None
            elev_raw = _parse_float(args[9], None) if len(args) >= 10 else None
            pl_mat = resolver.resolve_local_placement(pl_id)
            elev_m = (elev_raw * length_scale) if elev_raw is not None else pl_mat[2][3]
            storey_names[eid] = st_name
            storeys_info.append({"id": eid, "name": st_name, "elevation_m": round(elev_m, 5)})

    elem_to_storey = {}
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCRELCONTAINEDINSPATIALSTRUCTURE":
            args = _split_ifc_args(args_str)
            if len(args) >= 6:
                rel_els = _parse_ref_list(args[4])
                spatial_id = _parse_ref(args[5])
                if spatial_id in storey_names:
                    for el_id in rel_els:
                        elem_to_storey[el_id] = storey_names[spatial_id]

    def _resolve_ifc_material_name(ent_id, depth=0):
        if ent_id is None or depth > 5:
            return None
        ment = entities.get(ent_id)
        if not ment:
            return None
        mtype, mraw = ment
        margs = _split_ifc_args(mraw)
        if mtype == "IFCMATERIAL":
            return _parse_str(margs[0]) if margs else None
        if mtype == "IFCMATERIALLAYER":
            return _resolve_ifc_material_name(_parse_ref(margs[0]) if margs else None, depth + 1)
        if mtype in {
            "IFCMATERIALLAYERSETUSAGE", "IFCMATERIALLAYERSET", "IFCMATERIALLIST",
            "IFCMATERIALCONSTITUENTSET", "IFCMATERIALCONSTITUENT",
            "IFCMATERIALPROFILESETUSAGE", "IFCMATERIALPROFILESET", "IFCMATERIALPROFILE",
        }:
            for sub_r in _parse_ref_list(mraw):
                found = _resolve_ifc_material_name(sub_r, depth + 1)
                if found:
                    return found
        return None

    # Parse IFCRELDEFINESBYTYPE (Revit Family & Type) and IFCRELASSOCIATESMATERIAL (Material names)
    elem_to_type = {}
    elem_to_material = {}
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCRELDEFINESBYTYPE":
            args = _split_ifc_args(args_str)
            if len(args) >= 6:
                rel_els = _parse_ref_list(args[4])
                type_id = _parse_ref(args[5])
                tent = entities.get(type_id)
                if tent:
                    targs = _split_ifc_args(tent[1])
                    tname = (_parse_str(targs[2]) if len(targs) >= 3 else None) or f"{tent[0]}_{type_id}"
                    for el_id in rel_els:
                        elem_to_type[el_id] = (type_id, tname)
        elif etype == "IFCRELASSOCIATESMATERIAL":
            args = _split_ifc_args(args_str)
            if len(args) >= 6:
                rel_els = _parse_ref_list(args[4])
                mname = _resolve_ifc_material_name(_parse_ref(args[5]))
                if mname:
                    for el_id in rel_els:
                        elem_to_material[el_id] = mname

    # Parse IFCRELVOIDSELEMENT & IFCRELFILLSELEMENT opening metadata + void geometry for boolean cuts
    opening_filled_by = {}
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCRELFILLSELEMENT":
            args = _split_ifc_args(args_str)
            if len(args) >= 6:
                op_id = _parse_ref(args[4])
                fill_id = _parse_ref(args[5])
                if op_id is not None and fill_id is not None:
                    opening_filled_by.setdefault(op_id, []).append(fill_id)

    host_openings = {}
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCRELVOIDSELEMENT":
            args = _split_ifc_args(args_str)
            if len(args) >= 6:
                host_id = _parse_ref(args[4])
                op_id = _parse_ref(args[5])
                if host_id is not None and op_id is not None:
                    op_ent = entities.get(op_id)
                    op_name = f"Opening_{op_id}"
                    op_bbox = None
                    op_world_geom = None
                    if op_ent:
                        oargs = _split_ifc_args(op_ent[1])
                        op_name = (_parse_str(oargs[2]) if len(oargs) >= 3 else None) or op_name
                        op_pl = _parse_ref(oargs[5]) if len(oargs) >= 6 else None
                        op_pds = _parse_ref(oargs[6]) if len(oargs) >= 7 else None
                        op_geom = resolver.eval_product_shape(op_pds)
                        if op_geom:
                            op_mat = resolver.resolve_local_placement(op_pl)
                            ov, ot = _transform_mesh(op_geom[0], op_geom[1], op_mat)
                            if ov and ot:
                                op_world_geom = (ov, ot)
                                op_bbox = {
                                    "min": [round(min(p[k] for p in ov), 5) for k in range(3)],
                                    "max": [round(max(p[k] for p in ov), 5) for k in range(3)],
                                }
                    host_openings.setdefault(host_id, []).append({
                        "id": op_id,
                        "name": op_name,
                        "filled_by": opening_filled_by.get(op_id, []),
                        "bbox": op_bbox,
                        "world_geom": op_world_geom,
                    })

    # Track reverse fill -> (host_id, opening_guid) for lossless IFC round-trip retention
    fill_to_host = {}
    for host_id, oplist in host_openings.items():
        for op_info in oplist:
            op_ent = entities.get(op_info["id"])
            op_guid = ""
            if op_ent:
                oargs = _split_ifc_args(op_ent[1])
                op_guid = (_parse_str(oargs[0]) if len(oargs) >= 1 else "") or ""
            op_info["global_id"] = op_guid
            for fid in op_info.get("filled_by", ()):
                fill_to_host[fid] = (host_id, op_guid)

    # Parse all BIM Product Elements with Full Placement Chains & Solid Representations
    eid_to_name = {}
    for eid, (etype, args_str) in entities.items():
        if etype in _BIM_ELEMENT_CLASSES:
            args = _split_ifc_args(args_str)
            eid_to_name[eid] = (_parse_str(args[2]) if len(args) >= 3 else None) or f"{etype}_{eid}"

    elements = []
    for eid, (etype, args_str) in entities.items():
        if etype not in _BIM_ELEMENT_CLASSES:
            continue
        args = _split_ifc_args(args_str)
        global_id = (_parse_str(args[0]) if len(args) >= 1 else None) or ""
        name = eid_to_name[eid]
        pl_id = _parse_ref(args[5]) if len(args) >= 6 else None
        pds_id = _parse_ref(args[6]) if len(args) >= 7 else None
        # Fallback search for IFCPRODUCTDEFINITIONSHAPE ref if non-standard attribute index
        if pds_id is None or (pds_id in entities and entities[pds_id][0] != "IFCPRODUCTDEFINITIONSHAPE"):
            pds_id = next((r for r in _parse_ref_list(args_str) if r in entities and entities[r][0] == "IFCPRODUCTDEFINITIONSHAPE"), None)
        if pl_id is None or (pl_id in entities and entities[pl_id][0] != "IFCLOCALPLACEMENT"):
            pl_id = next((r for r in _parse_ref_list(args_str) if r in entities and entities[r][0] == "IFCLOCALPLACEMENT"), None)

        world_mat = resolver.resolve_local_placement(pl_id)
        local_geom = resolver.eval_product_shape(pds_id)
        if local_geom and (not local_geom[0] or not local_geom[1]):
            local_geom = None
        geom = _transform_mesh(local_geom[0], local_geom[1], world_mat) if local_geom else None
        if geom and (not geom[0] or not geom[1]):
            geom = None

        # Extract Revit Tag / Element ID from attribute 7 (Tag) or bracketed suffix "[123456]"
        tag_str = (_parse_str(args[7]) if len(args) >= 8 else None) or ""
        revit_id = tag_str.strip()
        if not revit_id:
            import re as _re
            m_rid = _re.search(r"\[(\d+)\]", name)
            if m_rid:
                revit_id = m_rid.group(1)

        type_pair = elem_to_type.get(eid)
        object_type = (_parse_str(args[4]) if len(args) >= 5 else None) or ""
        family_type = (type_pair[1] if type_pair else "") or object_type.strip()
        host_pair = fill_to_host.get(eid)
        elements.append({
            "id": eid,
            "global_id": global_id,
            "revit_element_id": revit_id,
            "ifc_class": etype,
            "name": name,
            "family_type": family_type,
            "type_id": type_pair[0] if type_pair else None,
            "material_name": elem_to_material.get(eid, ""),
            "storey": elem_to_storey.get(eid),
            "local_geom": local_geom,
            "world_matrix": [[float(c) for c in row] for row in world_mat],
            "geom": geom,
            "props": props_by_eid.get(eid, {}),
            "openings": host_openings.get(eid, []),
            "host_wall_name": eid_to_name.get(host_pair[0]) if host_pair else None,
            "opening_global_id": host_pair[1] if host_pair else "",
            "world_origin_m": (round(world_mat[0][3], 6), round(world_mat[1][3], 6), round(world_mat[2][3], 6)),
        })

    crs = None
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCPROJECTEDCRS":
            strs = _IFC_STR_RE.findall(args_str)
            crs = strs[0] if strs else None

    return {
        "entity_count": len(entities),
        "length_scale_m": length_scale,
        "storeys": storeys_info,
        "elements": elements,
        "crs": crs,
    }


def materialize_ifc_import(scene, parsed, undo_journal=None, *, cut_openings=True, organize_collections=True, instance_types=True, source_path=""):
    """Create Blender mesh objects with local origins, Type instancing, opening cuts, materials & hierarchy."""
    from .arch_ifc_materialize import materialize_ifc_elements
    return materialize_ifc_elements(
        scene, parsed,
        cut_openings=cut_openings,
        organize_collections=organize_collections,
        instance_types=instance_types,
        source_path=source_path,
    )


def apply_arch_ifc_io(context, operation):
    """Execute OpenBIM IFC 4.3 Export, Import or Inspect with strict PREVIEW isolation."""
    p = operation["parameters"]
    op = p["operation"]
    scene = context.scene
    staged = hasattr(context, "track_id") and hasattr(context, "extras")

    if op == "EXPORT_IFC":
        fp = require_write_path(p["filepath"])
        objs = [
            o for h in p.get("target_objects", ())
            if (o := (getattr(context, "objects", {}).get(h) or scene.objects.get(h))) is not None
        ]
        if not objs:
            from .scene_checkpoint_ops import _merged_scene_objects
            objs = [o for o in _merged_scene_objects(scene).values() if o.type == "MESH"]
        ifc_text, meta = build_ifc43_text(
            scene, objs, project_name=p["project_name"],
            lat_deg=float(p["site_lat_deg"]), lon_deg=float(p["site_lon_deg"]),
            elev_m=float(p["site_elev_m"]), crs_epsg=p["crs_epsg"],
        )
        if staged:
            context.extras.setdefault("v300_file_writes", []).append((str(fp), ifc_text))
            _update_stage(context)
        else:
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(ifc_text, encoding="utf-8")
        return {"operation": op, "filepath": str(fp), "bytes": len(ifc_text), **meta}

    fp = require_read_path(p["filepath"])
    if not fp.is_file():
        raise RefusalError(f"IFC file not found: {fp}", code="VALIDATION")
    if fp.stat().st_size > MAX_IFC_BYTES:
        raise RefusalError(f"IFC file exceeds {MAX_IFC_BYTES // (1024 * 1024)} MB safety cap: {fp.name}", code="VALIDATION")
    parsed = parse_ifc_step(fp.read_text(encoding="utf-8", errors="replace"))
    if op == "INSPECT_IFC":
        if staged:
            _update_stage(context)
        return {
            "operation": op, "filepath": str(fp), "entity_count": parsed["entity_count"],
            "crs": parsed["crs"], "length_scale_m": parsed["length_scale_m"],
            "storeys": parsed["storeys"], "element_count": len(parsed["elements"]),
            "elements": [
                {
                    "name": e["name"], "ifc_class": e["ifc_class"],
                    "storey": e.get("storey"), "props": e["props"],
                    "openings": len(e.get("openings", ())),
                }
                for e in parsed["elements"][:64]
            ],
        }

    # IMPORT_IFC
    parsed["source_path"] = str(fp)
    batch_id = ""
    if staged:
        context.extras.setdefault("v300_ifc_imports", []).append(parsed)
        _update_stage(context)
    else:
        created_ifc = materialize_ifc_import(scene, parsed, source_path=str(fp))
        if created_ifc:
            batch_id = str(created_ifc[0].get("angelo_import_batch_id") or "")
    return {
        "operation": op, "filepath": str(fp), "imported_count": sum(1 for e in parsed["elements"] if e.get("geom")),
        "crs": parsed["crs"], "length_scale_m": parsed["length_scale_m"],
        "import_batch_id": batch_id,
    }
