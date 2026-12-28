# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 E2E verification for Angelo v4.0.0 CAD/BIM Remodeling+Sync, Low-LoD SubD Cages & Heavy-Scene Stability."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile

import bmesh
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import arch_ifc_ops, cad_import_ops, light_mixer_engine, mesh_profile_math  # noqa: E402
from angelo_agent.studios.cad_bim_remodel.ops import apply_cad_bim_remodel_ops  # noqa: E402
from angelo_agent.studios.subd_cage.ops import apply_subd_cage_ops  # noqa: E402
from angelo_agent.studios.vram_relink.ops import apply_vram_relink_ops  # noqa: E402


def _write_synthetic_ifc(path: Path, *, rev: int = 1) -> None:
    """Write a standards-compliant IFC4 file with wall + opening void, repeated Revit windows, column, and slab."""
    # Wall_A unchanged between Rev 1 & Rev 2
    # Win_1 moved by +1.5m along X in Rev 2 (same Revit ID 100201 -> MOVED_ONLY)
    # Wall_B geometry widened from 3.0m to 4.5m in Rev 2 (same Revit ID 100102 -> GEOMETRY_CHANGED)
    # Col_1 present only in Rev 1 (Revit ID 100301 -> DELETED in Rev 2)
    # Win_2 added in Rev 2 with identical window geometry & same family (Revit ID 100202 -> ADDED & auto-instanced)
    win1_x = 1.0 if rev == 1 else 2.5
    wall_b_len = 3.0 if rev == 1 else 4.5

    lines = [
        "ISO-10303-21;",
        "HEADER;",
        "FILE_DESCRIPTION(('ViewDefinition [CoordinationView_V2.0]'),'2;1');",
        f"FILE_NAME('rev{rev}.ifc','2026-12-25T00:00:00',('Architect'),('Studio'),'Revit 2026','Revit','');",
        "FILE_SCHEMA(('IFC4'));",
        "ENDSEC;",
        "DATA;",
        "#1=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);",
        "#2=IFCUNITASSIGNMENT((#1));",
        "#3=IFCPROJECT('0ProjGuid0000000000001',$,'Tower',$,$,$,$,$,#2);",
        "#4=IFCBUILDINGSTOREY('0StorGuid0000000000001',$,'Level 1',$,$,$,$,$,.ELEMENT.,0.0);",
        "#10=IFCDIRECTION((0.,0.,1.));",
        "#11=IFCDIRECTION((1.,0.,0.));",
        "#12=IFCCARTESIANPOINT((0.,0.,0.));",
        "#13=IFCAXIS2PLACEMENT3D(#12,#10,#11);",
        "#14=IFCLOCALPLACEMENT($,#13);",
        # Wall_A (4m x 0.25m x 3m at origin)
        "#20=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,4.0,0.25);",
        "#21=IFCEXTRUDEDAREASOLID(#20,#13,#10,3.0);",
        "#22=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#21));",
        "#23=IFCPRODUCTDEFINITIONSHAPE($,$,(#22));",
        "#24=IFCWALL('1WallAGuid000000000001',$,'Basic Wall:Exterior_250mm:100101',$,'Basic Wall:Exterior_250mm',#14,#23,'100101',.STANDARD.);",
        # Opening void in Wall_A
        "#25=IFCCARTESIANPOINT((0.0,0.0,1.0));",
        "#26=IFCAXIS2PLACEMENT3D(#25,#10,#11);",
        "#27=IFCLOCALPLACEMENT(#14,#26);",
        "#28=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,1.0,0.5);",
        "#29=IFCEXTRUDEDAREASOLID(#28,#13,#10,1.2);",
        "#30=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#29));",
        "#31=IFCPRODUCTDEFINITIONSHAPE($,$,(#30));",
        "#32=IFCOPENINGELEMENT('1OpenGuid0000000000001',$,'Opening_1',$,$,#27,#31,$,.OPENING.);",
        "#33=IFCRELVOIDSELEMENT('1RelVGuid0000000000001',$,$,$,#24,#32);",
        # Wall_B at y=4.0 (changes length in Rev 2)
        "#40=IFCCARTESIANPOINT((0.,4.,0.));",
        "#41=IFCAXIS2PLACEMENT3D(#40,#10,#11);",
        "#42=IFCLOCALPLACEMENT($,#41);",
        f"#43=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,{wall_b_len},0.25);",
        "#44=IFCEXTRUDEDAREASOLID(#43,#13,#10,3.0);",
        "#45=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#44));",
        "#46=IFCPRODUCTDEFINITIONSHAPE($,$,(#45));",
        "#47=IFCWALL('1WallBGuid000000000002',$,'Basic Wall:Interior_250mm:100102',$,'Basic Wall:Interior_250mm',#42,#46,'100102',.STANDARD.);",
        # Win_1 (moves in Rev 2)
        f"#50=IFCCARTESIANPOINT(({win1_x},0.0,1.0));",
        "#51=IFCAXIS2PLACEMENT3D(#50,#10,#11);",
        "#52=IFCLOCALPLACEMENT($,#51);",
        "#53=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,1.0,0.12);",
        "#54=IFCEXTRUDEDAREASOLID(#53,#13,#10,1.2);",
        "#55=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#54));",
        "#56=IFCPRODUCTDEFINITIONSHAPE($,$,(#55));",
        "#57=IFCWINDOW('1Win1Guid0000000000001',$,'M_Fixed:1000x1200mm:100201',$,'M_Fixed:1000x1200mm',#52,#56,'100201',1.2,1.0,.WINDOW.,.SINGLE_PANEL.,$);",
    ]
    contained = ["#24", "#47", "#57"]
    if rev == 1:
        lines.extend([
            "#60=IFCCARTESIANPOINT((-3.0,2.0,0.0));",
            "#61=IFCAXIS2PLACEMENT3D(#60,#10,#11);",
            "#62=IFCLOCALPLACEMENT($,#61);",
            "#63=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,0.4,0.4);",
            "#64=IFCEXTRUDEDAREASOLID(#63,#13,#10,3.0);",
            "#65=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#64));",
            "#66=IFCPRODUCTDEFINITIONSHAPE($,$,(#65));",
            "#67=IFCCOLUMN('1Col1Guid0000000000001',$,'Concrete_Col:400x400:100301',$,'Concrete_Col:400x400',#62,#66,'100301',.COLUMN.);",
        ])
        contained.append("#67")
    else:
        lines.extend([
            "#70=IFCCARTESIANPOINT((6.0,0.0,1.0));",
            "#71=IFCAXIS2PLACEMENT3D(#70,#10,#11);",
            "#72=IFCLOCALPLACEMENT($,#71);",
            "#73=IFCWINDOW('1Win2Guid0000000000002',$,'M_Fixed:1000x1200mm:100202',$,'M_Fixed:1000x1200mm',#72,#56,'100202',1.2,1.0,.WINDOW.,.SINGLE_PANEL.,$);",
        ])
        contained.append("#73")
    lines.append(f"#90=IFCRELCONTAINEDINSPATIALSTRUCTURE('1RelSGuid0000000000001',$,$,$,({','.join(contained)}),#4);")
    lines.extend(["ENDSEC;", "END-ISO-10303-21;"])
    path.write_text("\n".join(lines), encoding="utf-8")


def _test_track1_cad_bim_remodel_and_sync(tmp_dir: Path) -> dict:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Save dummy blend inside tmp_dir so workspace confinement resolves tmp_dir cleanly
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "bim_work.blend"))

    rev1 = tmp_dir / "rev1.ifc"
    rev2 = tmp_dir / "rev2.ifc"
    _write_synthetic_ifc(rev1, rev=1)
    _write_synthetic_ifc(rev2, rev=2)

    # 1. Import IFC Rev 1 -> verify local origins, Revit IDs, Family/Type, Storey collections
    imp = arch_ifc_ops.apply_arch_ifc_io(bpy.context, {"parameters": {"operation": "IMPORT_IFC", "filepath": str(rev1), "collection": "Arch_Rev1"}})
    assert imp["imported_count"] >= 4, imp
    win1 = next(o for o in bpy.data.objects if o.get("angelo_revit_element_id") == "100201")
    wall_a = next(o for o in bpy.data.objects if o.get("angelo_revit_element_id") == "100101")
    wall_b = next(o for o in bpy.data.objects if o.get("angelo_revit_element_id") == "100102")
    col1 = next(o for o in bpy.data.objects if o.get("angelo_revit_element_id") == "100301")
    assert abs(win1.location.x - 1.0) < 0.05, f"Expected preserved local origin near x=1.0, got {win1.location}"

    # 2. Register raw baseline BEFORE remodeling (+ verify overwrite protection without replace_baseline=True)
    reg = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "revision_id": "rev_1", "dry_run": False}})
    assert reg["ok"] and reg["measured"]["registered_count"] >= 4, reg
    reg_dup = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "revision_id": "rev_1", "dry_run": False}})
    assert not reg_dup["ok"] and reg_dup.get("code") == "CONFLICT", reg_dup

    # Missing collection must refuse with NOT_FOUND (never silently operate on whole scene!)
    bad_col = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "DIAGNOSE", "collection": "NoSuchCollection_XYZ"}})
    assert not bad_col["ok"] and bad_col.get("code") == "NOT_FOUND", bad_col

    # 3. Diagnose, Clean Planar, Resolve Z-Fighting, Metric UV, Rebuild Architectural (remodel Win_1)
    diag = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "DIAGNOSE"}})
    assert diag["ok"] and not diag["scene_changed"], diag

    cln = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "CLEAN_PLANAR", "target_objects": [wall_a.name, wall_b.name], "dry_run": False}})
    assert cln["ok"] and cln["scene_changed"], cln

    # Add a coplanar overlapping slab to prove RESOLVE_ZFIGHTING fixes inter-object z-fighting & re-run detects 0!
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    m_ov = bpy.data.meshes.new("ZFightSlab")
    bm.to_mesh(m_ov); bm.free()
    slab1 = bpy.data.objects.new("Slab_A", m_ov.copy())
    slab2 = bpy.data.objects.new("Slab_B", m_ov.copy())
    slab1.location = (10.0, 0.0, 0.0)
    slab2.location = (10.0, 0.0, 0.0)
    bpy.context.scene.collection.objects.link(slab1)
    bpy.context.scene.collection.objects.link(slab2)
    zf = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "RESOLVE_ZFIGHTING", "target_objects": ["Slab_A", "Slab_B"], "dry_run": False}})
    assert zf["ok"] and zf["measured"]["zfighting_pairs_detected"] >= 1, zf
    zf2 = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "RESOLVE_ZFIGHTING", "target_objects": ["Slab_A", "Slab_B"], "dry_run": True}})
    assert zf2["ok"] and zf2["measured"]["zfighting_pairs_detected"] == 0, f"Re-run still detected z-fighting: {zf2}"
    bpy.data.objects.remove(slab1, do_unlink=True)
    bpy.data.objects.remove(slab2, do_unlink=True)

    # Test PCA transform-invariant AUTO_INSTANCE on two identical rotated/moved boxes
    m_a = bpy.data.meshes.new("InstA")
    m_b = bpy.data.meshes.new("InstB")
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0); bmesh.ops.scale(bm, vec=(1.0, 0.5, 2.0), verts=bm.verts)
    bm.to_mesh(m_a); bm.to_mesh(m_b); bm.free()
    ia = bpy.data.objects.new("DupWin_A", m_a); ia.location = (20.0, 0.0, 0.0)
    ib = bpy.data.objects.new("DupWin_B", m_b); ib.location = (25.0, 3.0, 0.0); ib.rotation_euler = (0.0, 0.0, math.pi * 0.5)
    bpy.context.scene.collection.objects.link(ia); bpy.context.scene.collection.objects.link(ib)
    ai = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "AUTO_INSTANCE", "target_objects": ["DupWin_A", "DupWin_B"], "dry_run": False}})
    assert ai["ok"] and ai["measured"]["instances_linked"] >= 1 and ia.data == ib.data, ai
    bpy.data.objects.remove(ia, do_unlink=True); bpy.data.objects.remove(ib, do_unlink=True)

    uv_res = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "METRIC_UV", "target_objects": [wall_a.name], "dry_run": False}})
    assert uv_res["ok"] and wall_a.data.uv_layers.get("UVMap") is not None, uv_res

    # Verify REBUILD_ARCHITECTURAL on a wall with an opening REFUSES to fill the hole!
    reb_wall = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REBUILD_ARCHITECTURAL", "target_objects": [wall_a.name], "role": "WALL", "dry_run": True}})
    assert reb_wall["ok"] and reb_wall["measured"]["rebuilt_count"] == 0 and len(reb_wall["measured"]["skipped"]) == 1, reb_wall

    # Remodel Win_1 into rich architectural framed window (ensure 2 material slots: frame + glazing even if raw had 1 mat)
    raw_mat = bpy.data.materials.new("RawWinMat")
    win1.data.materials.append(raw_mat)
    reb = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REBUILD_ARCHITECTURAL", "target_objects": [win1.name], "role": "WINDOW", "dry_run": False}})
    assert reb["ok"] and reb["measured"]["rebuilt_count"] == 1, reb
    assert len(win1.data.materials) >= 2, f"Expected both frame and glazing material slots, got {len(win1.data.materials)}"
    remodeled_win_verts = len(win1.data.vertices)
    assert remodeled_win_verts > 8, f"Expected rebuilt window with frame/mullions, got {remodeled_win_verts} verts"
    wall_a["angelo_artist_marker"] = "KEEP_ME"

    # 4. Inspect Rev 2 diff (strictly read-only when show_overlay=False)
    diff = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "INSPECT_REVISION_DIFF", "source_path": str(rev2), "show_overlay": False}})
    assert diff["ok"] and not diff["scene_changed"], diff
    counts = diff["measured"]["counts"]
    assert counts["UNCHANGED"] >= 1 and counts["MOVED_ONLY"] >= 1 and counts["GEOMETRY_CHANGED"] >= 1 and counts["ADDED"] >= 1 and counts["DELETED"] >= 1, counts

    # 5. Apply 3-way override-preserving revision sync!
    syn = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(rev2), "revision_id": "rev_2", "dry_run": False}})
    assert syn["ok"] and syn["scene_changed"], syn
    # Verify UNCHANGED Wall_A preserved artist marker
    assert wall_a.get("angelo_artist_marker") == "KEEP_ME"
    # Verify MOVED_ONLY Win_1 moved to ~x=2.5 AND kept 100% of its remodeled window geometry!
    assert abs(win1.location.x - 2.5) < 0.15, f"Expected Win_1 moved to x=2.5, got {win1.location}"
    assert len(win1.data.vertices) == remodeled_win_verts, "Moved window lost remodeled geometry!"
    # Verify GEOMETRY_CHANGED Wall_B was flagged NEEDS_REMODEL and backed up in _BIM_Sync_Previous with sync UIDs stripped!
    assert wall_b.get("angelo_remodel_state") == "NEEDS_REMODEL", wall_b.get("angelo_remodel_state")
    prev_col = bpy.data.collections.get("_BIM_Sync_Previous")
    assert prev_col is not None and len(prev_col.objects) >= 1
    for bk_o in prev_col.objects:
        assert "angelo_sync_uid" not in bk_o and "angelo_ifc_guid" not in bk_o, "Backup object leaked sync identifiers!"
    # Verify DELETED Col_1 was quarantined safely (not silently deleted)
    qcol = bpy.data.collections.get("_BIM_Sync_Quarantine")
    assert qcol is not None and col1.name in qcol.objects
    # Verify ADDED Win_2 was linked, auto-instanced onto remodeled Win_1 mesh, placed at EXACT Z height (~1.6m, NOT 1.0m!), and cloned modifiers!
    win2 = next(o for o in bpy.data.objects if o.get("angelo_revit_element_id") == "100202")
    assert win2.data == win1.data, "Expected ADDED Win_2 to auto-instance matching remodeled Win_1 family!"
    assert abs(win2.matrix_world.translation.x - 6.0) < 0.1, f"Win_2 X mismatch: {win2.matrix_world.translation}"
    assert abs(win2.matrix_world.translation.z - 1.6) < 0.1, f"Win_2 Z mismatch (origin shift bug): {win2.matrix_world.translation}"
    assert any(m.type == "BEVEL" for m in win2.modifiers), "Win_2 did not clone BEVEL modifier from remodeled master!"

    # Verify symmetric pure-translation baked-origin column gets 0.0 deg rotation (no 90/180 PCA flip!)
    from angelo_agent.studios.cad_bim_remodel import sync as _sync_mod
    bm_c = bmesh.new(); bmesh.ops.create_cube(bm_c, size=1.0); bmesh.ops.scale(bm_c, vec=(0.4, 0.4, 3.0), verts=bm_c.verts)
    bmesh.ops.translate(bm_c, vec=(1.0, 2.0, 1.5), verts=bm_c.verts)
    mc1 = bpy.data.meshes.new("SymCol1"); bm_c.to_mesh(mc1)
    bmesh.ops.translate(bm_c, vec=(3.0, 0.0, 0.0), verts=bm_c.verts)
    mc2 = bpy.data.meshes.new("SymCol2"); bm_c.to_mesh(mc2); bm_c.free()
    oc1 = bpy.data.objects.new("SymCol1", mc1); oc2 = bpy.data.objects.new("SymCol2", mc2)
    bpy.context.scene.collection.objects.link(oc1); bpy.context.scene.collection.objects.link(oc2)
    s1, s2 = _sync_mod._element_signature(oc1), _sync_mod._element_signature(oc2)
    st_sym, _d_sym, td_sym, ra_sym = _sync_mod._classify_pair(s1, s2, 0.002)
    assert st_sym == "MOVED_ONLY" and abs(td_sym - 3.0) < 0.01 and math.degrees(ra_sym) < 0.5, (st_sym, td_sym, math.degrees(ra_sym))
    bpy.data.objects.remove(oc1, do_unlink=True); bpy.data.objects.remove(oc2, do_unlink=True)

    # Verify slid opening inside identical outer wall AABB is caught as GEOMETRY_CHANGED (3D Hausdorff check!)
    def _make_wall_with_notch(name: str, hole_x: float):
        bm_w = bmesh.new()
        bmesh.ops.create_cube(bm_w, size=1.0)
        bmesh.ops.scale(bm_w, vec=(4.0, 0.25, 3.0), verts=bm_w.verts)
        # Add an internal opening quad feature at hole_x (same outer AABB, same area, shifted internal geometry!)
        v0 = bm_w.verts.new((hole_x - 0.3, 0.125, -0.3))
        v1 = bm_w.verts.new((hole_x + 0.3, 0.125, -0.3))
        v2 = bm_w.verts.new((hole_x + 0.3, 0.125, 0.3))
        v3 = bm_w.verts.new((hole_x - 0.3, 0.125, 0.3))
        bm_w.faces.new((v0, v1, v2, v3))
        mw = bpy.data.meshes.new(name); bm_w.to_mesh(mw); bm_w.free()
        ow = bpy.data.objects.new(name, mw)
        bpy.context.scene.collection.objects.link(ow)
        return ow

    ow1 = _make_wall_with_notch("NotchWall1", -0.9)
    ow2 = _make_wall_with_notch("NotchWall2", +0.9)
    ow3 = _make_wall_with_notch("NotchWall3", -0.2)
    sn1, sn2, sn3 = _sync_mod._element_signature(ow1), _sync_mod._element_signature(ow2), _sync_mod._element_signature(ow3)
    st_notch_flip, _, _, _ = _sync_mod._classify_pair(sn1, sn2, 0.002)
    st_notch_slide, _, _, _ = _sync_mod._classify_pair(sn1, sn3, 0.002)
    assert st_notch_flip == "GEOMETRY_CHANGED", f"Mirrored opening misclassified via upside-down flip! Got {st_notch_flip}"
    assert st_notch_slide == "GEOMETRY_CHANGED", f"Slid internal opening missed! Got {st_notch_slide}"
    bpy.data.objects.remove(ow1, do_unlink=True); bpy.data.objects.remove(ow2, do_unlink=True); bpy.data.objects.remove(ow3, do_unlink=True)

    # Verify B2: scaled unit-box wall resize (same raw_local_hash, scale 4m->8m) is GEOMETRY_CHANGED (never UNCHANGED!)
    bm_sc = bmesh.new(); bmesh.ops.create_cube(bm_sc, size=1.0)
    m_unit = bpy.data.meshes.new("UnitWallBox"); bm_sc.to_mesh(m_unit); bm_sc.free()
    os1 = bpy.data.objects.new("ScaledWall1", m_unit); os1.scale = (4.0, 0.25, 3.0)
    os2 = bpy.data.objects.new("ScaledWall2", m_unit); os2.scale = (8.0, 0.25, 3.0)
    bpy.context.scene.collection.objects.link(os1); bpy.context.scene.collection.objects.link(os2)
    bpy.context.view_layer.update()
    st_scale, _, _, _ = _sync_mod._classify_pair(_sync_mod._element_signature(os1), _sync_mod._element_signature(os2), 0.002)
    assert st_scale == "GEOMETRY_CHANGED", f"Scaled unit-box resize missed! Got {st_scale}"
    bpy.data.objects.remove(os1, do_unlink=True); bpy.data.objects.remove(os2, do_unlink=True)

    # Verify B4: hand-edited geometry in NEEDS_REMODEL state is backed up into _BIM_Sync_Previous!
    prev_before_b4 = len(bpy.data.collections.get("_BIM_Sync_Previous").objects)
    wall_b["angelo_remodel_state"] = "NEEDS_REMODEL"
    # Hand-edit Wall_B vertices while in NEEDS_REMODEL
    bm_he = bmesh.new(); bm_he.from_mesh(wall_b.data)
    bmesh.ops.subdivide_edges(bm_he, edges=list(bm_he.edges), cuts=2, use_grid_fill=True)
    bm_he.verts.ensure_lookup_table()
    bm_he.verts[0].co.z += 0.35
    bm_he.to_mesh(wall_b.data); bm_he.free(); wall_b.data.update()
    syn_b4 = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(rev1), "revision_id": "rev_2b_handedit", "dry_run": False}})
    assert syn_b4["ok"], syn_b4
    assert len(bpy.data.collections.get("_BIM_Sync_Previous").objects) > prev_before_b4, "Hand-edited NEEDS_REMODEL mesh was destroyed without backup!"

    # Verify LOCKED element is protected during APPLY_REVISION_SYNC (never overwritten or quarantined)
    wall_b["angelo_remodel_state"] = "LOCKED"
    wall_b["angelo_sync_baseline_json"] = json.dumps(_sync_mod._element_signature(wall_b))
    wall_b_locked_verts = len(wall_b.data.vertices)
    syn_lock = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(rev2), "revision_id": "rev_3_lock", "dry_run": False}})
    assert syn_lock["ok"], syn_lock
    assert wall_b.get("angelo_remodel_state") == "LOCKED" and len(wall_b.data.vertices) == wall_b_locked_verts, "LOCKED object was modified!"
    assert wall_b.name in syn_lock["measured"]["locked_skipped"], syn_lock

    # 6. DXF preserve_assembly=True with BLOCK/INSERT instancing + B1 re-sync keeps exact world positions!
    dxf_path = tmp_dir / "plan.dxf"
    dxf_path.write_text("\n".join([
        "0", "SECTION", "2", "BLOCKS",
        "0", "BLOCK", "2", "CHAIR", "8", "FURN",
        "0", "3DFACE", "8", "FURN",
        "10", "0", "20", "0", "30", "0", "11", "500", "21", "0", "31", "0",
        "12", "500", "22", "500", "32", "0", "13", "0", "23", "500", "33", "0",
        "0", "ENDBLK", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES",
        "0", "INSERT", "2", "CHAIR", "8", "FURN", "10", "1000", "20", "0", "30", "0",
        "0", "INSERT", "2", "CHAIR", "8", "FURN", "10", "4000", "20", "0", "30", "0",
        "0", "ENDSEC", "0", "EOF",
    ]), encoding="utf-8")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "dxf_sync.blend"))
    dxf_res = cad_import_ops.apply_cad_import_ops(bpy.context, {
        "parameters": {"filepath": str(dxf_path), "format": "DXF", "unit_scale_m": 0.001, "preserve_assembly": True, "object_name": "DXF_Asm"},
    })
    assert dxf_res["part_count"] == 2, dxf_res
    dxf_objs = sorted([o for o in bpy.data.objects if o.get("angelo_bim_family_type") == "CHAIR"], key=lambda o: o.location.x)
    assert len(dxf_objs) == 2 and dxf_objs[0].data == dxf_objs[1].data
    assert abs(dxf_objs[0].matrix_world.translation.x - 1.0) < 0.01 and abs(dxf_objs[1].matrix_world.translation.x - 4.0) < 0.01
    # B1 regression: re-syncing identical DXF assembly must classify UNCHANGED and keep exact X=1.0 & X=4.0 (never teleport to 0!)
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "revision_id": "dxf_1", "dry_run": False}})["ok"]
    dxf_sync = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(dxf_path), "revision_id": "dxf_2", "dry_run": False}})
    assert dxf_sync["ok"] and dxf_sync["measured"]["counts"]["UNCHANGED"] == 2, dxf_sync
    assert abs(dxf_objs[0].matrix_world.translation.x - 1.0) < 0.01 and abs(dxf_objs[1].matrix_world.translation.x - 4.0) < 0.01, "B1 regression: DXF blocks moved to origin on re-sync!"

    # 7. P1 #8 & B3 regressions: parented MOVED_ONLY + UNCHANGED children & parented ADDED object via staging collection
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "hier_sync.blend"))
    def _mk_box(name, size_xyz, loc, uid, parent=None, coll=None, family="BoxFam"):
        bm_h = bmesh.new(); bmesh.ops.create_cube(bm_h, size=1.0)
        bmesh.ops.scale(bm_h, vec=size_xyz, verts=bm_h.verts)
        mh = bpy.data.meshes.new(name + "_M"); bm_h.to_mesh(mh); bm_h.free()
        oh = bpy.data.objects.new(name, mh)
        oh["angelo_revit_element_id"] = uid
        oh["angelo_bim_family_type"] = family
        (coll or bpy.context.scene.collection).objects.link(oh)
        if parent is not None:
            oh.parent = parent
            oh.location = (loc[0] - parent.matrix_world.translation.x, loc[1] - parent.matrix_world.translation.y, loc[2] - parent.matrix_world.translation.z)
        else:
            oh.location = loc
        bpy.context.view_layer.update()
        return oh

    p_obj = _mk_box("HierParent", (2.0, 0.3, 3.0), (0.0, 0.0, 0.0), "H100", family="WallFam")
    c_mov = _mk_box("HierChildMoved", (0.5, 0.5, 0.5), (1.0, 0.0, 0.0), "H101", parent=p_obj, family="FixtureFam")
    c_stay = _mk_box("HierChildStay", (0.4, 0.4, 0.4), (3.0, 0.0, 0.0), "H102", parent=p_obj, family="FixtureFam")
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "revision_id": "h1", "dry_run": False}})["ok"]
    # Staging Rev 2: Parent moves +1.0 X; ChildMoved moves +1.5 X (to world 2.5); ChildStay stays at world 3.0; AddedChild under moved parent at world 8.0!
    stg_col = bpy.data.collections.new("_StageRev2")
    bpy.context.scene.collection.children.link(stg_col)
    st_p = _mk_box("StgParent", (2.0, 0.3, 3.0), (1.0, 0.0, 0.0), "H100", coll=stg_col, family="WallFam")
    _mk_box("StgChildMoved", (0.5, 0.5, 0.5), (2.5, 0.0, 0.0), "H101", parent=st_p, coll=stg_col, family="FixtureFam")
    _mk_box("StgChildStay", (0.4, 0.4, 0.4), (3.0, 0.0, 0.0), "H102", parent=st_p, coll=stg_col, family="FixtureFam")
    _mk_box("StgChildAdded", (0.6, 0.6, 0.6), (8.0, 0.0, 0.0), "H103", parent=st_p, coll=stg_col, family="NewFam")
    hs = apply_cad_bim_remodel_ops(bpy.context, {
        "parameters": {"operation": "APPLY_REVISION_SYNC", "staging_collection": stg_col.name, "revision_id": "h2", "dry_run": False},
    })
    assert hs["ok"], hs
    bpy.context.view_layer.update()
    assert abs(p_obj.matrix_world.translation.x - 1.0) < 0.02, f"Parent world X wrong: {p_obj.matrix_world.translation}"
    assert abs(c_mov.matrix_world.translation.x - 2.5) < 0.02, f"P1 #8 regression: moved child double-translated to {c_mov.matrix_world.translation}"
    assert abs(c_stay.matrix_world.translation.x - 3.0) < 0.02, f"P1 #8 regression: UNCHANGED child dragged by parent to {c_stay.matrix_world.translation}"
    added_h = next(o for o in bpy.data.objects if o.get("angelo_revit_element_id") == "H103" and o.name not in stg_col.objects)
    assert added_h.parent is None and abs(added_h.matrix_world.translation.x - 8.0) < 0.02, f"B3 regression: parented ADDED object lost world transform ({added_h.matrix_world.translation})"

    # 8. Round 3 regressions: Blockers 3, 6, 7, 8, 9, 10, 11, 12, 14 + P2 #21
    # Blocker 10: 12x3m wall with small 1x1m through-hole window (fill ~0.972, genus 1) MUST be refused solid fill!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r3_track1.blend"))
    bpy.ops.mesh.primitive_cube_add(size=1.0, scale=(12.0, 0.25, 3.0))
    wall_12 = bpy.context.active_object; wall_12.name = "LongWall12m"
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bpy.ops.mesh.primitive_cube_add(size=1.0, scale=(1.0, 0.6, 1.0), location=(0.0, 0.0, 0.2))
    cut_win = bpy.context.active_object
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bmod = wall_12.modifiers.new("CutWin", "BOOLEAN"); bmod.operation = "DIFFERENCE"; bmod.object = cut_win
    bpy.context.view_layer.objects.active = wall_12
    bpy.ops.object.modifier_apply(modifier="CutWin")
    bpy.data.objects.remove(cut_win, do_unlink=True)
    reb_long = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REBUILD_ARCHITECTURAL", "target_objects": ["LongWall12m"], "role": "WALL", "dry_run": False}})
    assert reb_long["ok"] and reb_long["measured"]["rebuilt_count"] == 0 and len(reb_long["measured"]["skipped"]) == 1, f"B10 regression: 12m wall window filled! {reb_long}"
    bpy.data.objects.remove(wall_12, do_unlink=True)

    # Blocker 8 & 9 + NEON P1-1: 45 deg rotated square column (both instanced AND baked-origin!) is MOVED_ONLY (45 deg)
    bm_sq = bmesh.new(); bmesh.ops.create_cube(bm_sq, size=1.0); bmesh.ops.scale(bm_sq, vec=(0.4, 0.4, 3.0), verts=bm_sq.verts)
    msq = bpy.data.meshes.new("SqColM"); bm_sq.to_mesh(msq)
    sq1 = bpy.data.objects.new("SqCol1", msq); sq2 = bpy.data.objects.new("SqCol2", msq)
    sq2.rotation_euler = (0.0, 0.0, math.radians(45.0))
    bpy.context.scene.collection.objects.link(sq1); bpy.context.scene.collection.objects.link(sq2)
    bpy.context.view_layer.update()
    st_sq, _, _, ang_sq = _sync_mod._classify_pair(_sync_mod._element_signature(sq1), _sync_mod._element_signature(sq2), 0.002)
    assert st_sq == "MOVED_ONLY" and abs(math.degrees(ang_sq) - 45.0) < 1.0, f"B8/B9 regression: 45 deg square column misclassified: {st_sq}, {math.degrees(ang_sq)}"
    # Baked-origin variant (rotation baked into mesh verts, identity world matrix!)
    from mathutils import Matrix as _Mat
    bmesh.ops.rotate(bm_sq, cent=(0, 0, 0), matrix=_Mat.Rotation(math.radians(45.0), 3, "Z"), verts=bm_sq.verts)
    msq_b = bpy.data.meshes.new("SqColBakedM"); bm_sq.to_mesh(msq_b); bm_sq.free()
    sq_baked = bpy.data.objects.new("SqColBaked45", msq_b)
    bpy.context.scene.collection.objects.link(sq_baked)
    bpy.context.view_layer.update()
    st_sqb, _, _, ang_sqb = _sync_mod._classify_pair(_sync_mod._element_signature(sq1), _sync_mod._element_signature(sq_baked), 0.002)
    assert st_sqb == "MOVED_ONLY" and abs(math.degrees(ang_sqb) - 45.0) < 1.0, f"NEON P1-1 regression: baked-origin 45 deg square column misclassified: {st_sqb}, {math.degrees(ang_sqb)}"
    bpy.data.objects.remove(sq1, do_unlink=True); bpy.data.objects.remove(sq2, do_unlink=True); bpy.data.objects.remove(sq_baked, do_unlink=True)

    # Opus P2: Unwelded solid wall (split per-face vertices, no holes) MUST still rebuild cleanly!
    bm_uw = bmesh.new(); bmesh.ops.create_cube(bm_uw, size=1.0); bmesh.ops.scale(bm_uw, vec=(4.0, 0.25, 3.0), verts=bm_uw.verts)
    bmesh.ops.split_edges(bm_uw, edges=list(bm_uw.edges))
    m_uw = bpy.data.meshes.new("UnweldedSolidWall"); bm_uw.to_mesh(m_uw); bm_uw.free()
    o_uw = bpy.data.objects.new("UnweldedSolidWall", m_uw); bpy.context.scene.collection.objects.link(o_uw)
    reb_uw = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REBUILD_ARCHITECTURAL", "target_objects": ["UnweldedSolidWall"], "role": "WALL", "dry_run": False}})
    assert reb_uw["ok"] and reb_uw["measured"]["rebuilt_count"] == 1, f"Unwelded solid wall refused rebuild: {reb_uw}"
    bpy.data.objects.remove(o_uw, do_unlink=True)

    # Blocker 3 + Opus P0 #2: BOTH pre-baseline artist work (UVs/vgroup/color attr) AND post-baseline work (shape keys/seams/sharp/custom attr) backed up!
    raw_rev1 = tmp_dir / "raw_surf_r1.ifc"; raw_rev2 = tmp_dir / "raw_surf_r2.ifc"
    _write_synthetic_ifc(raw_rev1, rev=1); _write_synthetic_ifc(raw_rev2, rev=2)
    arch_ifc_ops.apply_arch_ifc_io(bpy.context, {"parameters": {"operation": "IMPORT_IFC", "filepath": str(raw_rev1), "collection": "Surf_Rev1"}})
    wb_raw = next(o for o in bpy.data.objects if o.get("angelo_revit_element_id") == "100102")
    # Add UVs & vertex group BEFORE registering baseline (Opus P0 #2 pre-baseline case!)
    uv_l = wb_raw.data.uv_layers.new(name="PreBaseUV")
    for lp in uv_l.data:
        lp.uv = (0.25, 0.75)
    vg = wb_raw.vertex_groups.new(name="PreBaseMask"); vg.add([0], 1.0, "REPLACE")
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "revision_id": "s1", "dry_run": False}})["ok"]
    assert wb_raw.get("angelo_remodel_state") == "RAW"
    syn_surf = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(raw_rev2), "revision_id": "s2", "dry_run": False}})
    assert syn_surf["ok"], syn_surf
    prev_surf = bpy.data.collections.get("_BIM_Sync_Previous")
    assert prev_surf is not None and any(o.data.uv_layers.get("PreBaseUV") is not None for o in prev_surf.objects), "Opus P0 #2 regression: pre-baseline UV/vgroup surface work lost without backup!"
    # Now add post-baseline shape key + seam + sharp edge + custom attr and sync back to Rev 1 -> MUST also back up!
    prev_cnt_before_sk = len(prev_surf.objects)
    wb_raw["angelo_remodel_state"] = "RAW"
    wb_raw.shape_key_add(name="Basis"); wb_raw.shape_key_add(name="CustomMorph")
    wb_raw.data.edges[0].use_seam = True
    wb_raw.data.attributes.new(name="artist_mask", type="FLOAT", domain="POINT")
    syn_sk = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(raw_rev1), "revision_id": "s3", "dry_run": False}})
    assert syn_sk["ok"] and len(prev_surf.objects) > prev_cnt_before_sk, "Opus P0 #2 regression: shape key/seam/custom attr lost without backup!"

    # P2 #21: Staged dry_run=True for cad_bim_remodel_ops sync inspects live_scene ledger cleanly!
    from angelo_agent.action_context import StagedActionContext
    from angelo_agent import action_v400_registry as v400_reg
    stg_s1 = bpy.data.scenes.new("__SyncDryScene"); stg_c1 = bpy.data.collections.new("__SyncDryCol")
    stg_s1.collection.children.link(stg_c1)
    wb_clone = wb_raw.copy(); wb_clone.data = wb_raw.data.copy(); stg_c1.objects.link(wb_clone)
    sc_ctx = StagedActionContext(stg_s1, stg_c1, objects={"obj_wb": wb_clone})
    sc_ctx.originals = {"obj_wb": wb_raw}
    sc_ctx.live_scene = bpy.context.scene
    sd_res = v400_reg.v400_apply_scene_or_create_kernel(sc_ctx, {
        "kind": "cad_bim_remodel_ops", "target": "scn",
        "parameters": {"operation": "INSPECT_REVISION_DIFF", "source_path": str(raw_rev2), "target_objects": ["obj_wb"], "show_overlay": False},
    })
    assert sd_res["ok"] and sd_res["measured"]["counts"]["UNCHANGED"] >= 1, f"P2 #21 regression: staged sync dry run failed: {sd_res}"
    bpy.data.scenes.remove(stg_s1)

    # Blockers 6, 7, 11, 12, 14: DXF meters ($INSUNITS=6), OCS arc extrusion, mixed 3DFACE+ARC, handles + handleless sync, live dimensions, baseline ignores default Cube!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "dxf_r3_meters.blend"))
    bpy.ops.mesh.primitive_cube_add(size=2.0)  # Unrelated artist Cube in scene
    dxf_m = tmp_dir / "plan_m.dxf"
    dxf_m.write_text("\n".join([
        "0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "6", "0", "ENDSEC",
        "0", "SECTION", "2", "BLOCKS",
        "0", "BLOCK", "2", "DOOR", "8", "A-DOOR", "10", "0", "20", "0", "30", "0",
        "0", "3DFACE", "8", "A-DOOR", "10", "0", "20", "0", "30", "0", "11", "1", "21", "0", "31", "0", "12", "1", "22", "0.1", "32", "0", "13", "0", "23", "0.1", "33", "0",
        "0", "ARC", "8", "A-DOOR", "10", "0", "20", "0", "30", "0", "40", "1.0", "50", "0", "51", "90", "210", "0", "220", "0", "230", "-1",
        "0", "ENDBLK", "0", "ENDSEC",
        "0", "SECTION", "2", "ENTITIES",
        "0", "INSERT", "5", "AA1", "2", "DOOR", "8", "A-DOOR", "10", "2", "20", "0", "30", "0",
        "0", "INSERT", "5", "AA2", "2", "DOOR", "8", "A-DOOR", "10", "6", "20", "0", "30", "0",
        "0", "ENDSEC", "0", "EOF",
    ]), encoding="utf-8")
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(dxf_m), "format": "AUTO", "unit_scale_m": 0.001, "auto_detect_units": True,
        "object_name": "PlanM", "preserve_assembly": True, "create_live_dimensions": True,
    }})
    dm1 = next(o for o in bpy.data.objects if o.get("angelo_dxf_handle") == "AA1")
    dm2 = next(o for o in bpy.data.objects if o.get("angelo_dxf_handle") == "AA2")
    assert abs(dm1.matrix_world.translation.x - 2.0) < 0.01, f"B14 regression: $INSUNITS=6 meters ignored ({dm1.matrix_world.translation})"
    assert len(dm1.data.edges) > 4, "B12 regression: ARC edge dropped when sharing block with 3DFACE!"
    assert min(v.co.x for v in dm1.data.vertices) < -0.5, "B11 regression: mirrored ARC OCS extrusion (0,0,-1) ignored!"
    assert bpy.data.objects.get("PlanM_Dimensions") is not None, "B12 regression: live dimension curve not created for DXF assembly!"
    rb_m = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "dry_run": False}})
    assert rb_m["ok"] and rb_m["measured"]["registered_count"] == 2, f"B6 regression: default Cube swept into untargeted baseline! {rb_m}"
    dxf_m2 = tmp_dir / "plan_m_r2.dxf"
    dxf_m2.write_text(dxf_m.read_text(encoding="utf-8").replace("0\nINSERT\n5\nAA1\n2\nDOOR\n8\nA-DOOR\n10\n2\n20\n0\n30\n0\n", ""), encoding="utf-8")
    rs_m = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(dxf_m2), "dry_run": False}})
    assert rs_m["ok"] and rs_m["measured"]["counts"] == {"UNCHANGED": 1, "MOVED_ONLY": 0, "GEOMETRY_CHANGED": 0, "ADDED": 0, "DELETED": 1}, rs_m
    assert abs(dm2.matrix_world.translation.x - 6.0) < 0.01, f"B7 regression: AA2 shifted to {dm2.matrix_world.translation}"
    # Also handleless DXF anonymous inserts: deleting first door leaves second door UNCHANGED in place!
    dxf_nh1 = tmp_dir / "nh1.dxf"; dxf_nh2 = tmp_dir / "nh2.dxf"
    dxf_nh1.write_text(dxf_m.read_text(encoding="utf-8").replace("5\nAA1\n", "").replace("5\nAA2\n", ""), encoding="utf-8")
    dxf_nh2.write_text(dxf_m2.read_text(encoding="utf-8").replace("5\nAA2\n", ""), encoding="utf-8")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "dxf_r3_nh.blend"))
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(dxf_nh1), "format": "AUTO", "unit_scale_m": 0.001, "auto_detect_units": True,
        "object_name": "PlanNH", "preserve_assembly": True,
    }})
    nh2 = next(o for o in bpy.data.objects if o.type == "MESH" and abs(o.matrix_world.translation.x - 6.0) < 0.1)
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "dry_run": False}})["ok"]
    rs_nh = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(dxf_nh2), "dry_run": False}})
    assert rs_nh["ok"] and rs_nh["measured"]["counts"] == {"UNCHANGED": 1, "MOVED_ONLY": 0, "GEOMETRY_CHANGED": 0, "ADDED": 0, "DELETED": 1}, rs_nh
    assert abs(nh2.matrix_world.translation.x - 6.0) < 0.01 and not nh2.hide_viewport, "B7 handleless regression: Door 2 disturbed!"

    # Round 4 regressions: Opus P1 #3 (STEP AUTO + auto_detect_units=True import & sync), Opus P1 #4 (DXF mm w/ inches header sync),
    # and Opus P1 #9 + P2 blank file field (card baseline selects whole imported collection, blank sync refuses)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r4_step_dxf.blend"))
    step_p = tmp_dir / "box.step"
    step_p.write_text("\n".join([
        "ISO-10303-21;", "HEADER;", "FILE_SCHEMA(('AP214'));", "ENDSEC;", "DATA;",
        "#1=CARTESIAN_POINT('',(0.,0.,0.));", "#2=CARTESIAN_POINT('',(1000.,0.,0.));",
        "#3=CARTESIAN_POINT('',(1000.,1000.,0.));", "#4=CARTESIAN_POINT('',(0.,1000.,0.));",
        "#10=VERTEX_POINT('',#1);", "#11=VERTEX_POINT('',#2);", "#12=VERTEX_POINT('',#3);", "#13=VERTEX_POINT('',#4);",
        "#20=EDGE_CURVE('',#10,#11,$,.T.);", "#21=EDGE_CURVE('',#11,#12,$,.T.);",
        "#22=EDGE_CURVE('',#12,#13,$,.T.);", "#23=EDGE_CURVE('',#13,#10,$,.T.);",
        "#30=ORIENTED_EDGE('',*,*,#20,.T.);", "#31=ORIENTED_EDGE('',*,*,#21,.T.);",
        "#32=ORIENTED_EDGE('',*,*,#22,.T.);", "#33=ORIENTED_EDGE('',*,*,#23,.T.);",
        "#40=EDGE_LOOP('',(#30,#31,#32,#33));", "#41=FACE_OUTER_BOUND('',#40,.T.);",
        "#42=ADVANCED_FACE('',(#41),$,.T.);", "ENDSEC;", "END-ISO-10303-21;",
    ]), encoding="utf-8")
    step_imp = cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(step_p), "format": "AUTO", "unit_scale_m": 0.001, "auto_detect_units": True,
        "preserve_assembly": True, "object_name": "StepBox", "create_live_dimensions": True,
    }})
    assert step_imp["imported"] and step_imp["format"] == "STEP", step_imp
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "dry_run": False}})["ok"]
    step_sync = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(step_p), "dry_run": False}})
    assert step_sync["ok"] and step_sync["measured"]["counts"]["UNCHANGED"] == 1, f"P0-1/Opus #3 STEP sync regression: {step_sync}"

    # Opus P1 #4: DXF with bogus $INSUNITS=1 (inches) imported at explicit 0.001 mm must NOT grow 25.4x on sync!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r4_dxf_scale.blend"))
    dxf_in = tmp_dir / "mm_with_inch_hdr.dxf"
    dxf_in.write_text(dxf_m.read_text(encoding="utf-8").replace("$INSUNITS\n70\n6", "$INSUNITS\n70\n1"), encoding="utf-8")
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(dxf_in), "format": "AUTO", "unit_scale_m": 0.001, "auto_detect_units": False,
        "object_name": "MmPlan", "preserve_assembly": True,
    }})
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "dry_run": False}})["ok"]
    in_sync = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(dxf_in), "dry_run": False}})
    assert in_sync["ok"] and in_sync["measured"]["counts"]["UNCHANGED"] == 2, f"Opus #4 DXF scale sync regression: {in_sync}"

    # Opus P1 #9 + P2 blank file field via ArchCadCard backend: selecting 1 imported part still registers full assembly!
    from angelo_agent import arch_cad_ui
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r4_card_sel.blend"))
    src_card = arch_cad_ui._ArchCadSource(None)
    ok_ic, _, msg_ic, _ = src_card.apply("import_cad", {"filepath": str(dxf_m), "cad_format": "AUTO", "live_dims": False})
    assert ok_ic, msg_ic
    bpy.ops.object.select_all(action="DESELECT")
    one_door = next(o for o in bpy.data.objects if o.get("angelo_dxf_handle") == "AA1")
    one_door.select_set(True)
    bpy.context.view_layer.objects.active = one_door
    ok_rb, _, msg_rb, _ = src_card.apply("bim_reg_baseline", {})
    assert ok_rb and "2" in msg_rb, f"Opus #9 regression: card baseline only registered 1 selected part ({msg_rb})!"
    ok_bl, _, msg_bl, _ = src_card.apply("bim_apply_sync", {"filepath": ""})
    assert not ok_bl, f"Opus P2 regression: blank file field fell back to Rev 1 instead of refusing ({msg_bl})!"

    # Round 5 regressions: Opus R4 P0 (pre-baseline hand-modeled geometry backed up), P1 #2 (mixed STEP+DXF & mm->m unit change),
    # and P1 #5 (LevelA + LevelB import: selecting LevelA registers LevelA, NOT LevelB!)
    # 1. Pre-baseline hand-modeled geometry backup (Opus R4 P0):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r5_prebase_geom.blend"))
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(dxf_m), "format": "AUTO", "unit_scale_m": 0.001, "auto_detect_units": True,
        "object_name": "PlanPre", "preserve_assembly": True,
    }})
    d_ed = next(o for o in bpy.data.objects if o.get("angelo_dxf_handle") == "AA1")
    d_ed.data = d_ed.data.copy()
    bm_ed = bmesh.new(); bm_ed.from_mesh(d_ed.data)
    bmesh.ops.subdivide_edges(bm_ed, edges=list(bm_ed.edges), cuts=4, use_grid_fill=True)
    bmesh.ops.translate(bm_ed, vec=(0.0, 0.0, 0.4), verts=list(bm_ed.verts)[:3])
    bm_ed.to_mesh(d_ed.data); bm_ed.free(); d_ed.data.update()
    edited_v_cnt = len(d_ed.data.vertices)
    assert edited_v_cnt > 20
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "dry_run": False}})["ok"]
    syn_pre = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(dxf_m), "dry_run": False}})
    assert syn_pre["ok"], syn_pre
    prev_pre = bpy.data.collections.get("_BIM_Sync_Previous")
    assert prev_pre is not None and any(len(o.data.vertices) == edited_v_cnt for o in prev_pre.objects), "Opus R4 P0 regression: pre-baseline hand-modeled geometry wiped without backup!"

    # 2. Mixed STEP + metre DXF + mm-to-m unit change sync (Opus R4 P1 #2):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r5_mixed_scale.blend"))
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(step_p), "format": "AUTO", "unit_scale_m": 0.001, "auto_detect_units": True, "object_name": "ChairStep",
    }})
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(dxf_m), "format": "AUTO", "unit_scale_m": 0.001, "auto_detect_units": True,
        "object_name": "PlanMetre", "preserve_assembly": True,
    }})
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "dry_run": False}})["ok"]
    syn_mix = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(dxf_m), "dry_run": False}})
    assert syn_mix["ok"] and syn_mix["measured"]["counts"]["UNCHANGED"] == 2, f"Opus R4 P1 #2 mixed STEP+DXF rescaled! {syn_mix}"
    # Rev 2 of same geometry exported in mm ($INSUNITS=4, coordinates x1000) -> MUST stay UNCHANGED!
    dxf_mm_r2 = tmp_dir / "plan_mm_r2.dxf"
    dxf_mm_r2.write_text("\n".join([
        "0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
        "0", "SECTION", "2", "BLOCKS",
        "0", "BLOCK", "2", "DOOR", "8", "A-DOOR", "10", "0", "20", "0", "30", "0",
        "0", "3DFACE", "8", "A-DOOR", "10", "0", "20", "0", "30", "0", "11", "1000", "21", "0", "31", "0", "12", "1000", "22", "100", "32", "0", "13", "0", "23", "100", "33", "0",
        "0", "ARC", "8", "A-DOOR", "10", "0", "20", "0", "30", "0", "40", "1000.0", "50", "0", "51", "90", "210", "0", "220", "0", "230", "-1",
        "0", "ENDBLK", "0", "ENDSEC",
        "0", "SECTION", "2", "ENTITIES",
        "0", "INSERT", "5", "AA1", "2", "DOOR", "8", "A-DOOR", "10", "2000", "20", "0", "30", "0",
        "0", "INSERT", "5", "AA2", "2", "DOOR", "8", "A-DOOR", "10", "6000", "20", "0", "30", "0",
        "0", "ENDSEC", "0", "EOF",
    ]), encoding="utf-8")
    syn_mm = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(dxf_mm_r2), "dry_run": False}})
    assert syn_mm["ok"] and syn_mm["measured"]["counts"]["UNCHANGED"] == 2, f"Opus R4 P1 #2 m->mm unit change rescaled! {syn_mm}"

    # 3. LevelA + LevelB card selection (Opus R4 P1 #5): selecting LevelA registers LevelA, NOT LevelB!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r5_levels.blend"))
    lvl_a = tmp_dir / "LevelA.dxf"; lvl_b = tmp_dir / "LevelB.dxf"
    lvl_a.write_text(dxf_m.read_text(encoding="utf-8"), encoding="utf-8")
    lvl_b.write_text(dxf_m.read_text(encoding="utf-8").replace("AA1", "BB1").replace("AA2", "BB2"), encoding="utf-8")
    assert src_card.apply("import_cad", {"filepath": str(lvl_a), "cad_format": "AUTO", "live_dims": False})[0]
    assert src_card.apply("import_cad", {"filepath": str(lvl_b), "cad_format": "AUTO", "live_dims": False})[0]
    bpy.ops.object.select_all(action="DESELECT")
    for o in bpy.data.collections["LevelA"].all_objects:
        o.select_set(True)
    ok_rla, _, msg_rla, _ = src_card.apply("bim_reg_baseline", {"filepath": str(lvl_a)})
    assert ok_rla, msg_rla
    ok_sla, _, msg_sla, _ = src_card.apply("bim_apply_sync", {"filepath": str(lvl_a)})
    assert ok_sla and "2 unchanged" in msg_sla and "0 added" in msg_sla, f"Opus R4 P1 #5 regression: LevelA selection tracked LevelB! ({msg_sla})"
    assert not any(o.hide_viewport for o in bpy.data.collections["LevelB"].all_objects), "LevelB was wrongly hidden!"

    # Round 6 regressions: Opus R5 P1 #1 (IFC multi-collection batch ID + DXF in 2 collections) & P1 #2 (STEP 0.0254 + 2-DXF mixed scales)
    # 1a. DXF part linked to a 2nd collection still expands to full import batch!
    extra_c = bpy.data.collections.new("ExtraCol"); bpy.context.scene.collection.children.link(extra_c)
    a1_o = next(o for o in bpy.data.collections["LevelA"].all_objects if o.get("angelo_dxf_handle") == "AA1")
    extra_c.objects.link(a1_o)
    bpy.context.scene.pop("angelo_bim_sync_v1", None)
    bpy.ops.object.select_all(action="DESELECT"); a1_o.select_set(True)
    ok_2c, _, msg_2c, _ = src_card.apply("bim_reg_baseline", {})
    assert ok_2c and "2" in msg_2c, f"Opus R5 P1 #1 (2-collection DXF) regression: {msg_2c}"
    # 1b. Multi-collection IFC import: clicking 1 wall registers ALL 4 IFC parts across Walls/Windows/Columns collections!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r6_ifc_card.blend"))
    r6_ifc = tmp_dir / "r6_bldg.ifc"; _write_synthetic_ifc(r6_ifc, rev=1)
    assert src_card.apply("import_ifc", {"filepath": str(r6_ifc)})[0]
    bpy.ops.object.select_all(action="DESELECT")
    one_wall = next(o for o in bpy.data.objects if o.get("angelo_revit_element_id") == "100101")
    one_wall.select_set(True); bpy.context.view_layer.objects.active = one_wall
    ok_rifc, _, msg_rifc, _ = src_card.apply("bim_reg_baseline", {})
    assert ok_rifc and "4" in msg_rifc, f"Opus R5 P1 #1 (multi-collection IFC) regression: {msg_rifc}"
    ok_sifc, _, msg_sifc, _ = src_card.apply("bim_apply_sync", {"filepath": str(r6_ifc)})
    assert ok_sifc and "4 unchanged" in msg_sifc and "0 added" in msg_sifc, f"Opus R5 P1 #1 IFC sync duplicated parts! {msg_sifc}"
    # 2a. Inch STEP with unit_scale_m=0.0254 + auto_detect_units=True syncs UNCHANGED (never shrinks 25.4x!)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r6_scales.blend"))
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(step_p), "format": "AUTO", "unit_scale_m": 0.0254, "auto_detect_units": True, "object_name": "InchStep",
    }})
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "dry_run": False}})["ok"]
    syn_ist = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(step_p), "dry_run": False}})
    assert syn_ist["ok"] and syn_ist["measured"]["counts"]["UNCHANGED"] == 1, f"Opus R5 P1 #2 (inch STEP) regression: {syn_ist}"
    # 2b. Two DXFs in same baseline (metre auto + forced 0.0254) -> syncing metre DXF stays UNCHANGED (never shrinks 39x!)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_dir / "r6_two_dxf.blend"))
    old_in = tmp_dir / "old_drawing.dxf"
    old_in.write_text(dxf_m.read_text(encoding="utf-8").replace("AA1", "OLD1").replace("AA2", "OLD2"), encoding="utf-8")
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(dxf_m), "format": "AUTO", "unit_scale_m": 0.001, "auto_detect_units": True, "object_name": "MetrePlan", "preserve_assembly": True,
    }})
    cad_import_ops.apply_cad_import_ops(bpy.context, {"parameters": {
        "filepath": str(old_in), "format": "AUTO", "unit_scale_m": 0.0254, "auto_detect_units": False, "object_name": "OldInch", "preserve_assembly": True,
    }})
    assert apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "REGISTER_BASELINE", "dry_run": False}})["ok"]
    syn_2d = apply_cad_bim_remodel_ops(bpy.context, {"parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": str(dxf_m), "allow_mass_delete": True, "dry_run": False}})
    assert syn_2d["ok"] and syn_2d["measured"]["counts"]["UNCHANGED"] == 2, f"Opus R5 P1 #2 (two-DXF mixed scales) regression: {syn_2d}"

    return {"sync_counts": counts, "remodeled_win_verts": remodeled_win_verts, "dxf_parts": dxf_res["part_count"]}


def _test_track2_subd_lowlod_and_modeling() -> dict:
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # 1. Path A: Baked Catmull-Clark SubD cube (levels=2 -> 384 faces) -> RECONSTRUCT_CAGE reverse-SubD
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    baked = bpy.context.active_object
    baked.name = "BakedSubD"
    sub = baked.modifiers.new("Sub", "SUBSURF"); sub.levels = 3; sub.render_levels = 3
    bpy.ops.object.modifier_apply(modifier=sub.name)
    assert len(baked.data.polygons) == 384

    aud0 = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "AUDIT", "target_object": "BakedSubD"}})
    assert aud0["ok"] and not aud0["scene_changed"] and aud0["measured"]["subd_score"] >= 80, aud0

    rec_a = apply_subd_cage_ops(bpy.context, {
        "parameters": {"operation": "RECONSTRUCT_CAGE", "target_object": "BakedSubD", "target_faces": 24, "edge_support": "CREASE", "viewport_levels": 0, "render_levels": 2, "dry_run": False},
    })
    assert rec_a["ok"] and rec_a["measured"]["faces_after_cage"] == 24 and str(rec_a["measured"].get("method", "")).startswith("REVERSE_SUBD"), rec_a
    assert baked.modifiers[-1].type == "SUBSURF", "SUBSURF must be last in modifier stack for GPU SubD!"
    assert baked.modifiers[-1].levels == 0 and baked.modifiers[-1].render_levels == 2

    # 2. Path B: Sloppy triangulated bought asset -> RECONSTRUCT_CAGE (preserves materials, non-SubD mods & sibling instances!)
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4, radius=1.0, location=(4.0, 0.0, 0.0))
    sloppy = bpy.context.active_object
    sloppy.name = "SloppyAsset"
    sloppy_mat = bpy.data.materials.new("SloppyHeroMat")
    sloppy.data.materials.append(sloppy_mat)
    sloppy.modifiers.new("KeepMirror", "MIRROR")
    sibling = bpy.data.objects.new("SloppySibling", sloppy.data)
    sibling.location = (4.0, 4.0, 0.0)
    bpy.context.scene.collection.objects.link(sibling)
    orig_sibling_polys = len(sibling.data.polygons)
    assert orig_sibling_polys > 600
    rec_b = apply_subd_cage_ops(bpy.context, {
        "parameters": {"operation": "RECONSTRUCT_CAGE", "target_object": "SloppyAsset", "target_faces": 120, "edge_support": "BEVEL_WEIGHT", "try_reverse_subd": False, "strip_baked_bevels": False, "viewport_levels": 0, "render_levels": 2, "dry_run": False},
    })
    assert rec_b["ok"] and rec_b["measured"]["faces_after_cage"] <= 400, rec_b
    assert sloppy.modifiers[-1].type == "SUBSURF"
    assert any(m.type == "MIRROR" for m in sloppy.modifiers), "RECONSTRUCT_CAGE wiped non-SubD MIRROR modifier!"
    assert len(sloppy.data.materials) == 1 and sloppy.data.materials[0] == sloppy_mat, "RECONSTRUCT_CAGE lost material slot!"
    assert len(sibling.data.polygons) == orig_sibling_polys, "RECONSTRUCT_CAGE mutated shared sibling instance!"
    aud_b = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "AUDIT", "target_object": "SloppyAsset"}})
    assert aud_b["ok"] and aud_b["measured"]["quad_ratio"] >= 0.85, aud_b

    # Misspelled target_object must return NOT_FOUND (never fall back to arbitrary object!)
    bad_t = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "AUDIT", "target_object": "DoesNotExist_XYZ"}})
    assert not bad_t["ok"] and bad_t.get("code") == "NOT_FOUND", bad_t

    # Sharp 90 deg cylinder planar cap must NOT be falsely flagged as a curved N-gon!
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=1.0, depth=2.0, location=(16.0, 0.0, 0.0))
    cyl = bpy.context.active_object; cyl.name = "SharpCyl"
    aud_cyl = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "AUDIT", "target_object": "SharpCyl"}})
    assert aud_cyl["ok"] and aud_cyl["measured"]["curved_ngons"] == 0 and aud_cyl["measured"]["planar_ngons"] == 2, aud_cyl

    # 3. Clean SubD authoring verbs: ADD_HOLDING_LOOPS, SET_CREASE, SET_BEVEL_WEIGHT, FLOW_CONNECT, CONVERT_BAKED_BEVEL
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(8.0, 0.0, 0.0))
    box = bpy.context.active_object; box.name = "HardBox"
    hl = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "ADD_HOLDING_LOOPS", "target_object": "HardBox", "holding_offset_m": 0.08, "dry_run": False}})
    assert hl["ok"] and len(box.data.polygons) > 6, hl

    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(12.0, 0.0, 0.0))
    box2 = bpy.context.active_object; box2.name = "CreaseBox"
    cr = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "SET_CREASE", "target_object": "CreaseBox", "crease_weight": 0.9, "dry_run": False}})
    assert cr["ok"] and box2.data.attributes.get("crease_edge") is not None, cr
    bw = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "SET_BEVEL_WEIGHT", "target_object": "CreaseBox", "bevel_weight": 0.8, "dry_run": False}})
    assert bw["ok"] and box2.data.attributes.get("bevel_weight_edge") is not None and box2.modifiers[-1].type == "SUBSURF", bw
    fl = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "FLOW_CONNECT", "target_object": "HardBox", "dry_run": False}})
    assert fl["ok"], fl

    # P1 #12 regression: CONVERT_BAKED_BEVEL on scaled object (scale=0.01) must NOT double-scale bevel width!
    bpy.ops.mesh.primitive_cube_add(size=200.0, location=(20.0, 0.0, 0.0))
    sc_box = bpy.context.active_object; sc_box.name = "ScaledBakedBevel"
    sc_box.scale = (0.01, 0.01, 0.01)
    bpy.context.view_layer.update()
    bm_bv = sc_box.modifiers.new("BakeB", "BEVEL"); bm_bv.width = 5.0; bm_bv.segments = 1
    bpy.ops.object.modifier_apply(modifier=bm_bv.name)
    cb = apply_subd_cage_ops(bpy.context, {
        "parameters": {"operation": "CONVERT_BAKED_BEVEL", "target_object": "ScaledBakedBevel", "bevel_width_m": 0.05, "dry_run": False},
    })
    assert cb["ok"], cb
    live_bmod = next((m for m in sc_box.modifiers if m.type == "BEVEL"), None)
    assert live_bmod is not None, "CONVERT_BAKED_BEVEL did not attach live BEVEL modifier!"
    world_bw = live_bmod.width * 0.01
    assert 0.02 <= world_bw <= 0.09, f"P1 #12 regression: CONVERT_BAKED_BEVEL double-scaled width! local={live_bmod.width}, world={world_bw}"

    # P1 #21 regression: staged dry_run=True targeted ops see staged clones in context.scene (not live_scene!)
    from angelo_agent.action_context import StagedActionContext
    from angelo_agent import action_v400_registry as v400_reg
    stg_scene = bpy.data.scenes.new("__StageTestScene")
    stg_col = bpy.data.collections.new("__StageTestCol")
    stg_scene.collection.children.link(stg_col)
    stg_clone = box2.copy(); stg_clone.data = box2.data.copy()
    stg_clone.name = "StagedCreaseBox"
    stg_col.objects.link(stg_clone)
    stg_ctx = StagedActionContext(stg_scene, stg_col, objects={"obj_box2": stg_clone})
    stg_ctx.live_scene = bpy.context.scene
    stg_aud = v400_reg.v400_apply_scene_or_create_kernel(stg_ctx, {
        "kind": "subd_cage_ops", "target": "scn", "parameters": {"operation": "AUDIT", "target_object": "obj_box2"},
    })
    assert stg_aud["ok"] and stg_aud["measured"]["object"] == "StagedCreaseBox" and not stg_aud.get("queued"), stg_aud
    stg_rec_dry = v400_reg.v400_apply_scene_or_create_kernel(stg_ctx, {
        "kind": "subd_cage_ops", "target": "scn",
        "parameters": {"operation": "RECONSTRUCT_CAGE", "target_object": "obj_box2", "dry_run": True},
    })
    assert stg_rec_dry["ok"] and stg_rec_dry["measured"]["dry_run"] is True and not stg_rec_dry.get("queued"), stg_rec_dry
    bpy.data.scenes.remove(stg_scene)

    # 4. mesh_profile subd_caps=True quad cylinder in live Blender
    vs, fs, _ = mesh_profile_math.build_profile_mesh({"op": "EXTRUDE", "profile": {"kind": "CIRCLE", "radius": 1.0, "segments": 12}, "depth": 1.5, "subd_caps": True})
    pm = bpy.data.meshes.new("SubDCapCyl"); pm.from_pydata(vs, [], fs); pm.update()
    po = bpy.data.objects.new("SubDCapCyl", pm); bpy.context.scene.collection.objects.link(po)
    aud_p = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "AUDIT", "target_object": "SubDCapCyl"}})
    assert aud_p["ok"] and aud_p["measured"]["quad_ratio"] == 1.0, aud_p

    # 5. Round 3 & 4 regressions: Blockers 13, 15, 16 + Opus P1 #5 (Mirror/Solidify), #6 (refusal rollback), #7 (2nd FaceRig)
    # Opus P1 #5: Object with MIRROR + SOLIDIFY modifiers must SUCCEED RECONSTRUCT_CAGE and preserve modifiers!
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=10, location=(24.0, 0.0, 0.0))
    mir_o = bpy.context.active_object; mir_o.name = "MirroredHalf"
    bm_m = bmesh.new(); bm_m.from_mesh(mir_o.data)
    bmesh.ops.delete(bm_m, geom=[v for v in bm_m.verts if v.co.x < -0.05], context="VERTS")
    bm_m.to_mesh(mir_o.data); bm_m.free(); mir_o.data.update()
    mir_o.modifiers.new("HalfMirror", "MIRROR")
    sol_m = mir_o.modifiers.new("ThickSol", "SOLIDIFY"); sol_m.thickness = 0.2
    r_mir = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "RECONSTRUCT_CAGE", "target_object": "MirroredHalf", "target_faces": 80, "max_deviation_pct": 8.0, "try_reverse_subd": False, "strip_baked_bevels": False, "dry_run": False}})
    assert r_mir["ok"] and "HalfMirror" in mir_o.modifiers and "ThickSol" in mir_o.modifiers, f"Opus #5 regression: mirrored/solidified object refused: {r_mir}"

    # Blocker 15 + Opus P1 #6: Refused RECONSTRUCT_CAGE preserves mesh, linked duplicate sharing, AND existing Bevel/Subsurf settings!
    bm_pin = bmesh.new()
    bmesh.ops.create_cube(bm_pin, size=2.0)
    for ix in range(5):
        for iy in range(5):
            ret = bmesh.ops.create_cube(bm_pin, size=0.06)
            bmesh.ops.translate(bm_pin, vec=(-0.8 + ix * 0.4, -0.8 + iy * 0.4, 1.3), verts=ret["verts"])
    mpin = bpy.data.meshes.new("PinPlate"); bm_pin.to_mesh(mpin); bm_pin.free()
    opin = bpy.data.objects.new("PinPlate", mpin); bpy.context.scene.collection.objects.link(opin)
    pin_sib = bpy.data.objects.new("PinSibling", mpin); pin_sib.location = (0.0, 6.0, 0.0); bpy.context.scene.collection.objects.link(pin_sib)
    pb_mod = opin.modifiers.new("ArtistBevel", "BEVEL"); pb_mod.width = 0.2; pb_mod.segments = 5
    ps_mod = opin.modifiers.new("ArtistSub", "SUBSURF"); ps_mod.levels = 3; ps_mod.render_levels = 4
    pin_polys = len(opin.data.polygons)
    r15 = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "RECONSTRUCT_CAGE", "target_object": "PinPlate", "target_faces": 40, "max_deviation_pct": 2.5, "dry_run": False}})
    assert not r15["ok"] and len(opin.data.polygons) == pin_polys, f"B15 regression: RECONSTRUCT_CAGE dropped detail pins without refusal! {r15}"
    assert opin.data == pin_sib.data, "Opus #6 regression: refused rebuild broke linked duplicate sharing!"
    assert abs(opin.modifiers["ArtistBevel"].width - 0.2) < 1e-5 and opin.modifiers["ArtistBevel"].segments == 5, "Opus #6 regression: refused rebuild altered Bevel modifier!"
    assert opin.modifiers["ArtistSub"].levels == 3 and opin.modifiers["ArtistSub"].render_levels == 4, "Opus #6 regression: refused rebuild altered Subsurf modifier!"

    # Opus R4 P1 #4: Refused keep_original=True must return clean ok=False refusal (NEVER ReferenceError StructRNA removed!)
    r15_ko = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "RECONSTRUCT_CAGE", "target_object": "PinPlate", "target_faces": 40, "max_deviation_pct": 2.5, "keep_original": True, "dry_run": False}})
    assert not r15_ko["ok"] and "ReferenceError" not in str(r15_ko.get("message", "")) and "PinPlate_SubDCage" not in bpy.data.objects, f"Opus R4 P1 #4 regression: {r15_ko}"

    # NEON R4 P1 + P2: Pre-existing BEVEL modifier must NOT be muted during Hausdorff check, and 0-user orig mesh cleaned up!
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(36.0, 0.0, 0.0))
    hb_pre = bpy.context.active_object; hb_pre.name = "HardBoxPreBevel"
    bm_hb = bmesh.new(); bm_hb.from_mesh(hb_pre.data)
    bmesh.ops.subdivide_edges(bm_hb, edges=list(bm_hb.edges), cuts=3, use_grid_fill=True)
    bm_hb.to_mesh(hb_pre.data); bm_hb.free(); hb_pre.data.update()
    pre_b = hb_pre.modifiers.new("ArtistBevel", "BEVEL"); pre_b.width = 0.01; pre_b.segments = 2
    orig_hb_me_name = hb_pre.data.name
    r_hb = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "RECONSTRUCT_CAGE", "target_object": "HardBoxPreBevel", "target_faces": 24, "edge_support": "BEVEL_WEIGHT", "max_deviation_pct": 2.5, "try_reverse_subd": False, "strip_baked_bevels": False, "dry_run": False}})
    assert r_hb["ok"], f"NEON R4 P1 regression: pre-existing BEVEL caused false fidelity refusal: {r_hb}"
    assert bpy.data.meshes.get(orig_hb_me_name) is None or bpy.data.meshes[orig_hb_me_name].users > 0, "NEON/Opus P2 regression: 0-user orphan mesh leaked after successful rebuild!"

    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(28.0, 0.0, 0.0))
    cb_e = bpy.context.active_object; cb_e.name = "EditBevelBox"
    bmv_e = cb_e.modifiers.new("Bk", "BEVEL"); bmv_e.width = 0.1; bmv_e.segments = 1
    bpy.ops.object.modifier_apply(modifier="Bk")
    bpy.ops.object.mode_set(mode="EDIT")
    r16a = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "CONVERT_BAKED_BEVEL", "target_object": "EditBevelBox", "dry_run": False}})
    assert r16a["ok"] and cb_e.mode == "EDIT" and abs(cb_e.modifiers["Angelo_SubDBevel"].width - 0.1) < 0.02, f"B16 Edit Mode regression: {r16a}"
    bpy.ops.object.mode_set(mode="OBJECT")
    r16b = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "CONVERT_BAKED_BEVEL", "target_object": "EditBevelBox", "dry_run": False}})
    assert not r16b["ok"] and abs(cb_e.modifiers["Angelo_SubDBevel"].width - 0.1) < 0.02, f"B16 2nd-press regression: {r16b}"
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(32.0, 0.0, 0.0))
    sk_e = bpy.context.active_object; sk_e.name = "SKBevelBox"
    bmv_s = sk_e.modifiers.new("Bk", "BEVEL"); bmv_s.width = 0.1; bmv_s.segments = 1
    bpy.ops.object.modifier_apply(modifier="Bk")
    sk_e.shape_key_add(name="Basis"); sk_e.shape_key_add(name="Key1")
    r16c = apply_subd_cage_ops(bpy.context, {"parameters": {"operation": "CONVERT_BAKED_BEVEL", "target_object": "SKBevelBox", "dry_run": False}})
    assert not r16c["ok"] and not any(m.type == "BEVEL" for m in sk_e.modifiers), f"B16 shape keys regression: {r16c}"

    # Blocker 13: duplicated rig + mesh drives copy from its own Armature modifier (never original rig!)
    from angelo_agent import pose_space_rbf as _rbf
    def _mk_rig(nm: str):
        ad = bpy.data.armatures.new(nm); ao = bpy.data.objects.new(nm, ad); bpy.context.scene.collection.objects.link(ao)
        bpy.context.view_layer.objects.active = ao; bpy.ops.object.mode_set(mode="EDIT")
        eb = ad.edit_bones.new("UpperArm"); eb.head = (0, 0, 0); eb.tail = (0, 0, 1)
        bpy.ops.object.mode_set(mode="OBJECT"); return ao
    rig_a = _mk_rig("RbfRigA"); rig_b = _mk_rig("RbfRigB")
    bpy.ops.mesh.primitive_cube_add(); ch_a = bpy.context.active_object; ch_a.name = "RbfCharA"
    ch_a.shape_key_add(name="Basis"); ch_a.shape_key_add(name="FlexX").value = 0.0; ch_a.shape_key_add(name="FlexY").value = 0.0
    ch_a.modifiers.new("Arm", "ARMATURE").object = rig_a
    ch_a.data[_rbf.RBF_POSES_PROP] = json.dumps([
        {"bone": "UpperArm", "armature": "RbfRigA", "shape_key": "FlexX", "quat": [0.7071, 0.7071, 0, 0], "kernel": "GAUSSIAN", "radius_rad": 0.7854, "runtime_rbf": True},
        {"bone": "UpperArm", "armature": "RbfRigA", "shape_key": "FlexY", "quat": [0.7071, 0, 0.7071, 0], "kernel": "GAUSSIAN", "radius_rad": 0.7854, "runtime_rbf": True},
    ])
    ch_b = ch_a.copy(); ch_b.data = ch_a.data.copy(); ch_b.name = "RbfCharB"; bpy.context.scene.collection.objects.link(ch_b)
    ch_b.modifiers["Arm"].object = rig_b
    rig_b.pose.bones["UpperArm"].rotation_mode = "QUATERNION"
    rig_b.pose.bones["UpperArm"].rotation_quaternion = (0.7071, 0.7071, 0, 0)
    bpy.context.view_layer.update()
    _rbf.apply_mesh_rbf_runtime(ch_b, bpy.context.scene)
    assert ch_b.data.shape_keys.key_blocks["FlexX"].value > 0.8, "B13 regression: duplicated RigB did not drive CharB!"
    rig_b.pose.bones["UpperArm"].rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    rig_a.pose.bones["UpperArm"].rotation_mode = "QUATERNION"
    rig_a.pose.bones["UpperArm"].rotation_quaternion = (0.7071, 0.7071, 0, 0)
    bpy.context.view_layer.update()
    _rbf.apply_mesh_rbf_runtime(ch_b, bpy.context.scene)
    assert ch_b.data.shape_keys.key_blocks["FlexX"].value < 0.2, "B13 regression: original RigA wrongly drove duplicated CharB!"

    # Opus P1 #7: Second armature (FaceRig) on multi-rig character MUST still drive its captured jaw corrective!
    face_rig = _mk_rig("RbfFaceRig")
    bpy.context.view_layer.objects.active = face_rig; bpy.ops.object.mode_set(mode="EDIT")
    jb = face_rig.data.edit_bones.new("Jaw"); jb.head = (0, 0, 1); jb.tail = (0, 0, 1.5)
    bpy.ops.object.mode_set(mode="OBJECT")
    ch_a.shape_key_add(name="JawOpen").value = 0.0
    ch_a.shape_key_add(name="JawSide").value = 0.0
    ch_a.modifiers.new("FaceArm", "ARMATURE").object = face_rig
    ch_a.data[_rbf.RBF_POSES_PROP] = json.dumps([
        {"bone": "Jaw", "armature": "RbfFaceRig", "shape_key": "JawOpen", "quat": [0.7071, 0.7071, 0, 0], "kernel": "GAUSSIAN", "radius_rad": 0.7854, "runtime_rbf": True},
        {"bone": "Jaw", "armature": "RbfFaceRig", "shape_key": "JawSide", "quat": [0.7071, 0, 0.7071, 0], "kernel": "GAUSSIAN", "radius_rad": 0.7854, "runtime_rbf": True},
    ])
    face_rig.pose.bones["Jaw"].rotation_mode = "QUATERNION"
    face_rig.pose.bones["Jaw"].rotation_quaternion = (0.7071, 0.7071, 0, 0)
    bpy.context.view_layer.update()
    _rbf.apply_mesh_rbf_runtime(ch_a, bpy.context.scene)
    assert ch_a.data.shape_keys.key_blocks["JawOpen"].value > 0.8, f"Opus #7 regression: 2nd armature FaceRig stopped driving Jaw corrective! val={ch_a.data.shape_keys.key_blocks['JawOpen'].value}"

    # Opus R4 P1 #1 + NEON R4 P1: Unbound 2nd facial control rig (NO Armature modifier on mesh!) MUST still drive blendshape corrective!
    ctrl_rig = _mk_rig("FaceCtrlRig")
    bpy.context.view_layer.objects.active = ctrl_rig; bpy.ops.object.mode_set(mode="EDIT")
    cbone = ctrl_rig.data.edit_bones.new("JawCtrl"); cbone.head = (0, 0, 1); cbone.tail = (0, 0, 1.5)
    bpy.ops.object.mode_set(mode="OBJECT")
    ch_b.shape_key_add(name="JawCtrlOpen").value = 0.0
    ch_b.shape_key_add(name="JawCtrlSide").value = 0.0
    ch_b.data[_rbf.RBF_POSES_PROP] = json.dumps([
        {"bone": "JawCtrl", "armature": "FaceCtrlRig", "shape_key": "JawCtrlOpen", "quat": [0.7071, 0.7071, 0, 0], "kernel": "GAUSSIAN", "radius_rad": 0.7854, "runtime_rbf": True},
        {"bone": "JawCtrl", "armature": "FaceCtrlRig", "shape_key": "JawCtrlSide", "quat": [0.7071, 0, 0.7071, 0], "kernel": "GAUSSIAN", "radius_rad": 0.7854, "runtime_rbf": True},
    ])
    ctrl_rig.pose.bones["JawCtrl"].rotation_mode = "QUATERNION"
    ctrl_rig.pose.bones["JawCtrl"].rotation_quaternion = (0.7071, 0.7071, 0, 0)
    bpy.context.view_layer.update()
    _rbf.apply_mesh_rbf_runtime(ch_b, bpy.context.scene)
    assert ch_b.data.shape_keys.key_blocks["JawCtrlOpen"].value > 0.8, f"Opus R4 P1 #1 / NEON R4 P1 regression: unbound 2nd FaceCtrlRig stuck! val={ch_b.data.shape_keys.key_blocks['JawCtrlOpen'].value}"

    return {"reverse_subd_faces": rec_a["measured"]["faces_after_cage"], "retopo_quad_ratio": aud_b["measured"]["quad_ratio"], "subd_cap_score": aud_p["measured"]["subd_score"]}


def _test_track3_heavy_scene_stability_and_cpp_guards(tmp_dir: Path) -> dict:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # 1. Duplicate meshes + duplicate images + 80 shadow-casting point lights + high Subsurf
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16)
    base_o = bpy.context.active_object; base_o.name = "Heavy_0"
    sm = base_o.modifiers.new("Subsurf", "SUBSURF"); sm.levels = 3; sm.render_levels = 3
    for i in range(1, 5):
        ob = bpy.data.objects.new(f"Heavy_{i}", base_o.data.copy())
        ob.location = (i * 2.5, 0.0, 0.0)
        scene.collection.objects.link(ob)

    # Duplicate packed images
    im1 = bpy.data.images.new("Tex_A", width=64, height=64, alpha=True)
    im2 = bpy.data.images.new("Tex_B", width=64, height=64, alpha=True)
    px = [0.25, 0.5, 0.75, 1.0] * (64 * 64)
    im1.pixels.foreach_set(px); im2.pixels.foreach_set(px)
    im1.pack(); im2.pack()
    mat = bpy.data.materials.new("Mat_Dup")
    if mat.node_tree is None:
        mat.use_nodes = True
    n1 = mat.node_tree.nodes.new("ShaderNodeTexImage"); n1.image = im1
    n2 = mat.node_tree.nodes.new("ShaderNodeTexImage"); n2.image = im2
    base_o.data.materials.append(mat)

    # 80 shadow-casting lights (exceeds max_shadow_lights=16)
    for i in range(80):
        ld = bpy.data.lights.new(f"Pt_{i}", type="POINT")
        ld.energy = 100.0 if i < 10 else 15.0
        ld.use_shadow = True
        lo = bpy.data.objects.new(f"Pt_{i}", ld)
        lo.location = (i * 1.5, 0.0, 3.0)
        scene.collection.objects.link(lo)

    # Add a scene camera so distance-weighted light ranking exercises near-vs-far shared light detach!
    cam_d = bpy.data.cameras.new("MainCam")
    cam_o = bpy.data.objects.new("MainCam", cam_d)
    cam_o.location = (0.0, -5.0, 2.0)
    scene.collection.objects.link(cam_o)
    scene.camera = cam_o

    # Add a low-wattage SUN + shared light datablock to verify SUN hero ranking & shared light shadow detach!
    sun_ld = bpy.data.lights.new("KeySun", type="SUN"); sun_ld.energy = 2.0; sun_ld.use_shadow = True
    sun_o = bpy.data.objects.new("KeySun", sun_ld); scene.collection.objects.link(sun_o)
    shared_ld = bpy.data.lights.new("SharedLamp", type="POINT"); shared_ld.energy = 500.0; shared_ld.use_shadow = True
    sh_near = bpy.data.objects.new("SharedLamp_Near", shared_ld); sh_near.location = (0.0, 0.0, 2.0)
    sh_far = bpy.data.objects.new("SharedLamp_Far", shared_ld); sh_far.location = (250.0, 250.0, 2.0)
    scene.collection.objects.link(sh_near); scene.collection.objects.link(sh_far)
    # Unsaved dirty painted image must NEVER be overwritten or scaled by STABILIZE_SCENE / DOWNSCALE_TO_BUDGET
    dirty_im = bpy.data.images.new("UnsavedPaint", width=64, height=64, alpha=True)
    dirty_im.pixels.foreach_set([0.9, 0.1, 0.2, 1.0] * (64 * 64))
    assert dirty_im.is_dirty
    if scene.world is None:
        scene.world = bpy.data.worlds.new("TestWorld")

    # Read-only LIGHT_AUDIT
    la = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "LIGHT_AUDIT"}})
    assert la["ok"] and not la["scene_changed"] and la["measured"]["shadow_casting_lights"] == 83, la

    # Light Mixer safe group cap <= 16 (including LG_World!) + SUN preserved as hero!
    lm = light_mixer_engine.setup_light_groups(scene)
    assert lm["bucketed"] and 1 <= lm["group_count"] <= light_mixer_engine.MAX_SAFE_LIGHT_GROUPS, lm
    assert sun_o.lightgroup != "LG_Fill_Other" and sun_o.lightgroup != "LG_World", sun_o.lightgroup

    # One-click STABILIZE_SCENE -> verify mesh dedupe, image dedupe, shadow cap, shared light detach, dirty image skip, viewport subsurf cap
    stab = apply_vram_relink_ops(bpy.context, {
        "parameters": {"operation": "STABILIZE_SCENE", "budget_mb": 4096.0, "max_shadow_lights": 16, "max_subsurf_level": 1, "dry_run": False},
    })
    assert stab["ok"] and stab["scene_changed"], stab
    shadow_after = sum(1 for o in scene.objects if o.type == "LIGHT" and getattr(o.data, "use_shadow", False))
    assert shadow_after <= 16, f"Expected <= 16 shadow lights after STABILIZE_SCENE, got {shadow_after}"
    assert sh_near.data.use_shadow is True, "Near shared lamp lost shadow when far shared lamp was muted!"
    assert sh_far.data.use_shadow is False and sh_far.data != sh_near.data, "Far shared lamp was not cleanly detached!"
    assert dirty_im.size[0] == 64 and dirty_im.is_dirty, "Dirty unsaved image was clobbered!"
    assert sm.levels <= 1, f"Expected viewport subsurf capped <= 1, got {sm.levels}"
    assert n1.image == n2.image, "Expected duplicate images deduplicated onto one image!"

    # Restore undoes shadow/subsurf changes cleanly, restores shared light datablock, and clears backup properties
    rest = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "RESTORE", "dry_run": False}})
    assert rest["ok"] and "angelo_vram_backup_v1" not in scene, rest
    assert sh_far.data == sh_near.data and sh_far.data.use_shadow is True, "Shared light datablock not restored cleanly!"

    # P1 #14, #15, #16 regressions: content-hashed cache filenames, dirty-image skip on RESTORE, & packed header profiling after File > Open!
    p14_blend = tmp_dir / "tex_cache_test.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(p14_blend))
    dir_a = tmp_dir / "tex_a"; dir_b = tmp_dir / "tex_b"
    dir_a.mkdir(exist_ok=True); dir_b.mkdir(exist_ok=True)
    im_a = bpy.data.images.new("SameA", width=256, height=256, alpha=True)
    im_a.pixels.foreach_set([1.0, 0.1, 0.1, 1.0] * (256 * 256))
    im_a.filepath_raw = str(dir_a / "albedo.png"); im_a.file_format = "PNG"; im_a.save()
    im_b = bpy.data.images.new("SameB", width=256, height=256, alpha=True)
    im_b.pixels.foreach_set([0.1, 0.1, 1.0, 1.0] * (256 * 256))
    im_b.filepath_raw = str(dir_b / "albedo.png"); im_b.file_format = "PNG"; im_b.save()
    im_a.reload(); im_b.reload()
    mat_t = bpy.data.materials.new("MatSameNames")
    if mat_t.node_tree is None:
        mat_t.use_nodes = True
    nt_a = mat_t.node_tree.nodes.new("ShaderNodeTexImage"); nt_a.image = im_a
    nt_b = mat_t.node_tree.nodes.new("ShaderNodeTexImage"); nt_b.image = im_b
    base_o.data.materials.append(mat_t)
    fit_r = apply_vram_relink_ops(bpy.context, {
        "parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 128, "camera_adaptive": False, "dry_run": False},
    })
    assert fit_r["ok"], fit_r
    assert im_a.filepath != im_b.filepath, f"P1 #14 regression: same-basename textures collided in cache ({im_a.filepath})!"
    # P1 #15: Dirty im_a in memory, then RESTORE must skip im_a with VRAM_RESTORE_SKIP_DIRTY warning!
    im_a.pixels.foreach_set([0.2, 0.9, 0.3, 1.0] * (im_a.size[0] * im_a.size[1]))
    assert im_a.is_dirty
    rest_dirty = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "RESTORE", "dry_run": False}})
    assert rest_dirty["ok"], rest_dirty
    assert im_a.name in (rest_dirty["measured"].get("skipped_dirty") or []), f"P1 #15 regression: dirty image not skipped: {rest_dirty}"
    assert any(w.get("code") == "VRAM_RESTORE_SKIP_DIRTY" for w in (rest_dirty.get("warnings") or [])), rest_dirty
    assert im_a.is_dirty, "P1 #15 regression: dirty image lost unsaved edits!"
    # P1 #16: Save blend with packed 256x128 PNG, reopen via open_mainfile so not img.has_data, then INSPECT!
    pk_blend = tmp_dir / "packed_hdr_test.blend"
    bpy.ops.wm.read_factory_settings(use_empty=True)
    im_pk = bpy.data.images.new("PackedHdr", width=256, height=128, alpha=True)
    im_pk.pixels.foreach_set([0.4, 0.5, 0.6, 1.0] * (256 * 128))
    pk_png = tmp_dir / "packed_src.png"
    im_pk.filepath_raw = str(pk_png); im_pk.file_format = "PNG"; im_pk.save()
    im_pk.reload(); im_pk.pack()
    bpy.ops.mesh.primitive_cube_add()
    m_pk = bpy.data.materials.new("MatPk")
    if m_pk.node_tree is None:
        m_pk.use_nodes = True
    m_pk.node_tree.nodes.new("ShaderNodeTexImage").image = im_pk
    bpy.context.active_object.data.materials.append(m_pk)
    bpy.ops.wm.save_as_mainfile(filepath=str(pk_blend))
    bpy.ops.wm.open_mainfile(filepath=str(pk_blend))
    im_pk_re = bpy.data.images.get("PackedHdr")
    assert im_pk_re is not None and im_pk_re.packed_file is not None
    insp_pk = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "INSPECT"}})
    assert insp_pk["ok"] and insp_pk["measured"]["by_category"]["images_mb"] > 0.0, f"P1 #16 regression: packed image reported 0 MB VRAM: {insp_pk}"
    assert not im_pk_re.has_data, "P1 #16 regression: INSPECT decoded packed pixels instead of reading header bytes!"

    # Round 3 VRAM regressions: Blockers 1, 2, 4, 5
    # Blocker 1: unsaved .blend must NOT strip/downscale packed textures into ephemeral temp!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    im_un = bpy.data.images.new("UnsavedPk", width=256, height=256, alpha=True)
    im_un.pixels.foreach_set([0.8, 0.2, 0.2, 1.0] * (256 * 256))
    im_un.pack()
    bpy.ops.mesh.primitive_cube_add()
    mu = bpy.data.materials.new("MatUn"); mu.use_nodes = True
    mu.node_tree.nodes.new("ShaderNodeTexImage").image = im_un
    bpy.context.active_object.data.materials.append(mu)
    fit_un = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 64, "camera_adaptive": False, "dry_run": False}})
    assert fit_un["ok"] and im_un.packed_file is not None and im_un.size[0] == 256, f"B1 regression: unsaved packed image stripped! {fit_un}"
    assert any(w.get("code") == "VR_PACKED_UNSAVED_SCENE" for w in (fit_un.get("warnings") or [])), fit_un

    # Blockers 1 & 4: packed image FIT_BUDGET -> Pack Resources -> rename project dir -> RESTORE recovers full-res; missing backup fails cleanly!
    proj_v1 = tmp_dir / "proj_v1"; proj_v2 = tmp_dir / "proj_v2"
    proj_v1.mkdir(exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(proj_v1 / "scene.blend"))
    fit_p1 = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 128, "camera_adaptive": False, "dry_run": False}})
    assert fit_p1["ok"] and im_un.size[0] == 128 and im_un.filepath.startswith("//"), f"B1/B4 regression: expected portable // path at 128px, got {im_un.filepath} ({im_un.size[0]})"
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(proj_v1 / "scene.blend"))
    shutil.move(str(proj_v1), str(proj_v2))
    bpy.ops.wm.open_mainfile(filepath=str(proj_v2 / "scene.blend"))
    rest_mv = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "RESTORE", "dry_run": False}})
    im_mv = bpy.data.images.get("UnsavedPk")
    assert rest_mv["ok"] and im_mv.size[0] == 256 and im_mv.packed_file is not None, f"B1/B4 regression: RESTORE failed after Pack Resources + dir rename! {rest_mv}"

    # Opus P0 #1: Stabilize -> Pack Resources -> paint -> Save/Pack (is_dirty=False) -> RESTORE MUST skip packed paint!
    fit_pkp = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 128, "camera_adaptive": False, "dry_run": False}})
    assert fit_pkp["ok"] and im_mv.size[0] == 128
    bpy.ops.file.pack_all()
    im_mv.pixels.foreach_set([0.1, 0.95, 0.1, 1.0] * (im_mv.size[0] * im_mv.size[1]))
    im_mv.pack()
    assert not im_mv.is_dirty and im_mv.packed_file is not None
    rest_pkp = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "RESTORE", "dry_run": False}})
    assert im_mv.name in (rest_pkp["measured"].get("skipped_dirty") or []), f"Opus P0 #1 regression: packed paint destroyed on RESTORE! {rest_pkp}"
    assert im_mv.size[0] == 128 and im_mv.packed_file is not None

    # Opus P1 #8 + NEON P0-2: Multi-tile UDIM atomic non-clobbering (painting tile 1002 must NEVER drop tile 1001 or overwrite _gen!)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ud_dir = tmp_dir / "udim_proj"; ud_dir.mkdir(exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(ud_dir / "u1.blend"))
    for tnum, col_rgba in ((1001, [0.9, 0.2, 0.2, 1.0]), (1002, [0.2, 0.2, 0.9, 1.0])):
        ti = bpy.data.images.new(f"TmpTile{tnum}", width=256, height=256, alpha=True)
        ti.pixels.foreach_set(col_rgba * (256 * 256))
        ti.filepath_raw = str(ud_dir / f"hero.{tnum}.png"); ti.file_format = "PNG"; ti.save()
        bpy.data.images.remove(ti)
    ud_img = bpy.data.images.load(str(ud_dir / "hero.1001.png"))
    ud_img.source = "TILED"
    ud_img.tiles.new(1002)
    ud_img.filepath = str(ud_dir / "hero.<UDIM>.png")
    ud_img.reload()
    bpy.ops.mesh.primitive_cube_add()
    m_ud = bpy.data.materials.new("MatUD"); m_ud.use_nodes = True
    m_ud.node_tree.nodes.new("ShaderNodeTexImage").image = ud_img
    bpy.context.active_object.data.materials.append(m_ud)
    fit_u1 = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 128, "camera_adaptive": False, "dry_run": False}})
    assert fit_u1["ok"], fit_u1
    u1_dir = Path(bpy.path.abspath(ud_img.filepath)).parent
    u1_t2 = next(u1_dir.glob("*.1002.png"))
    u1_t2.write_bytes(u1_t2.read_bytes() + b"PAINT1")
    paint1_bytes = u1_t2.read_bytes()
    # 2nd .blend stabilizes same UDIM -> MUST allocate _gen with BOTH 1001 and 1002 present!
    bpy.ops.wm.save_as_mainfile(filepath=str(ud_dir / "u2.blend"))
    ud_img.filepath = str(ud_dir / "hero.<UDIM>.png"); ud_img.reload()
    del bpy.context.scene["angelo_vram_backup_v1"]
    fit_u2 = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 128, "camera_adaptive": False, "dry_run": False}})
    assert fit_u2["ok"], fit_u2
    u2_dir = Path(bpy.path.abspath(ud_img.filepath)).parent
    assert u2_dir != u1_dir and u1_t2.read_bytes() == paint1_bytes
    assert len(list(u2_dir.glob("*.1001.png"))) == 1 and len(list(u2_dir.glob("*.1002.png"))) == 1, f"P0-2/Opus #8 regression: tile 1001 dropped from {u2_dir}!"
    # Paint tile 1002 in _gen too -> 3rd .blend MUST allocate _gen2 without overwriting _gen!
    u2_t2 = next(u2_dir.glob("*.1002.png"))
    u2_t2.write_bytes(u2_t2.read_bytes() + b"PAINT2")
    paint2_bytes = u2_t2.read_bytes()
    bpy.ops.wm.save_as_mainfile(filepath=str(ud_dir / "u3.blend"))
    ud_img.filepath = str(ud_dir / "hero.<UDIM>.png"); ud_img.reload()
    del bpy.context.scene["angelo_vram_backup_v1"]
    fit_u3 = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 128, "camera_adaptive": False, "dry_run": False}})
    assert fit_u3["ok"], fit_u3
    u3_dir = Path(bpy.path.abspath(ud_img.filepath)).parent
    assert u3_dir != u2_dir and u2_t2.read_bytes() == paint2_bytes
    assert len(list(u3_dir.glob("*.1001.png"))) == 1 and len(list(u3_dir.glob("*.1002.png"))) == 1, f"P0-2/Opus #8 regression: tile dropped from _gen2 {u3_dir}!"

    # NEON R4 P0 + Opus R4 P1 #3: Packed UDIM -> RESTORE must NOT crash with AttributeError('ImagePackedFile' has no attribute 'data')!
    bpy.ops.file.pack_all()
    rest_ud_pk = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "RESTORE", "dry_run": False}})
    assert rest_ud_pk["ok"] and ud_img.name in (rest_ud_pk["measured"].get("restored") or []), f"NEON R4 P0 / Opus #3 regression: packed UDIM RESTORE failed: {rest_ud_pk}"

    # Blocker 2 & 5: saved on-disk paint edits protected across RESTORE & 2nd .blend FIT_BUDGET!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    p2_dir = tmp_dir / "paint_proj"; p2_dir.mkdir(exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(p2_dir / "a.blend"))
    im_pt = bpy.data.images.new("PaintSrc", width=256, height=256, alpha=True)
    im_pt.pixels.foreach_set([0.2, 0.2, 0.8, 1.0] * (256 * 256))
    im_pt.filepath_raw = str(p2_dir / "paint_src.png"); im_pt.file_format = "PNG"; im_pt.save(); im_pt.reload()
    bpy.ops.mesh.primitive_cube_add()
    mp2 = bpy.data.materials.new("MatPt"); mp2.use_nodes = True
    mp2.node_tree.nodes.new("ShaderNodeTexImage").image = im_pt
    bpy.context.active_object.data.materials.append(mp2)
    fit_p2 = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 128, "camera_adaptive": False, "dry_run": False}})
    assert fit_p2["ok"] and im_pt.size[0] == 128
    derived_disk = Path(bpy.path.abspath(im_pt.filepath))
    # Artist paints & saves derived image cleanly on disk (is_dirty == False!)
    im_pt.pixels.foreach_set([0.95, 0.9, 0.1, 1.0] * (im_pt.size[0] * im_pt.size[1]))
    im_pt.save()
    painted_bytes = derived_disk.read_bytes()
    assert not im_pt.is_dirty
    rest_pt = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "RESTORE", "dry_run": False}})
    assert im_pt.name in (rest_pt["measured"].get("skipped_dirty") or []), f"B2 regression: saved paint edit lost on RESTORE! {rest_pt}"
    # 2nd .blend running FIT_BUDGET on same source must NOT clobber painted_bytes!
    bpy.ops.wm.save_as_mainfile(filepath=str(p2_dir / "b.blend"))
    im_pt.filepath = str(p2_dir / "paint_src.png"); im_pt.reload()
    del bpy.context.scene["angelo_vram_backup_v1"]
    fit_b = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "FIT_BUDGET", "budget_mb": 0.001, "max_texture_px": 128, "camera_adaptive": False, "dry_run": False}})
    assert fit_b["ok"] and derived_disk.read_bytes() == painted_bytes, "B5 regression: 2nd .blend clobbered saved paint file in cache!"
    # Deleting original source must cause RESTORE to fail with NOT_FOUND (never silently claim restored_images=1!)
    (p2_dir / "paint_src.png").unlink()
    rest_miss = apply_vram_relink_ops(bpy.context, {"parameters": {"operation": "RESTORE", "dry_run": False}})
    assert not rest_miss["ok"] and rest_miss.get("code") == "NOT_FOUND" and "PaintSrc" in str(rest_miss.get("message", "")), f"B4 regression: missing backup did not fail! {rest_miss}"

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # 2. C++ Modifier & Geometry Nodes Explosion Guards (test with tight env limit ANGELO_MODIFIER_GUARD_MAX_VERTS=50000)
    cpp_guard_results = {}
    if os.environ.get("ANGELO_MODIFIER_GUARD_MAX_VERTS"):
        deps = bpy.context.evaluated_depsgraph_get()
        # SUBSURF guard + Apply refusal safety (modifier MUST stay intact when Apply hits guard!)
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=64, y_subdivisions=64)
        g_sub = bpy.context.active_object; g_sub.name = "GuardSubsurf"
        ms = g_sub.modifiers.new("BigSub", "SUBSURF"); ms.levels = 4; ms.render_levels = 4
        deps.update()
        ev_s = g_sub.evaluated_get(deps).to_mesh()
        cpp_guard_results["subsurf_verts"] = len(ev_s.vertices)
        g_sub.evaluated_get(deps).to_mesh_clear()
        assert cpp_guard_results["subsurf_verts"] <= 60000, f"SUBSURF guard failed: {cpp_guard_results['subsurf_verts']}"
        try:
            bpy.ops.object.modifier_apply(modifier=ms.name)
        except RuntimeError:
            pass
        assert "BigSub" in g_sub.modifiers, "MOD_APPLY_TO_ORIGINAL deleted guarded SUBSURF modifier instead of refusing!"

        # BEVEL WEIGHT on dense mesh with 0 weighted edges must NOT false-positive!
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=120, y_subdivisions=120)
        g_bev = bpy.context.active_object; g_bev.name = "GuardBevelWeight"
        mbv = g_bev.modifiers.new("WtBevel", "BEVEL"); mbv.limit_method = "WEIGHT"; mbv.segments = 4; mbv.width = 0.01
        deps.update()
        ev_bv = g_bev.evaluated_get(deps).to_mesh()
        cpp_guard_results["bevel_weight_verts"] = len(ev_bv.vertices)
        g_bev.evaluated_get(deps).to_mesh_clear()
        assert mbv.is_active, "BEVEL WEIGHT modifier unexpectedly errored on 0 weighted edges"

        # ARRAY guard: 4096-vert grid * count 50 -> 204K > 50K limit!
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=64, y_subdivisions=64)
        g_arr = bpy.context.active_object; g_arr.name = "GuardArray"
        ma = g_arr.modifiers.new("BigArr", "ARRAY"); ma.count = 50
        deps.update()
        ev_a = g_arr.evaluated_get(deps).to_mesh()
        cpp_guard_results["array_verts"] = len(ev_a.vertices)
        g_arr.evaluated_get(deps).to_mesh_clear()
        assert cpp_guard_results["array_verts"] <= 60000, f"ARRAY guard failed: {cpp_guard_results['array_verts']}"

        # GN Subdivide Mesh guard
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=64, y_subdivisions=64)
        g_gn = bpy.context.active_object; g_gn.name = "GuardGNSubdiv"
        mgn = g_gn.modifiers.new("BigGN", "NODES")
        nt = bpy.data.node_groups.new("GuardSubdivNT", "GeometryNodeTree")
        nt.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        nt.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        nin = nt.nodes.new("NodeGroupInput"); nout = nt.nodes.new("NodeGroupOutput")
        nsub = nt.nodes.new("GeometryNodeSubdivideMesh"); nsub.inputs["Level"].default_value = 4
        nt.links.new(nin.outputs[0], nsub.inputs["Mesh"]); nt.links.new(nsub.outputs["Mesh"], nout.inputs[0])
        mgn.node_group = nt
        deps.update()
        ev_g = g_gn.evaluated_get(deps).to_mesh()
        cpp_guard_results["gn_subdiv_verts"] = len(ev_g.vertices)
        g_gn.evaluated_get(deps).to_mesh_clear()
        assert cpp_guard_results["gn_subdiv_verts"] <= 60000, f"GN Subdivide guard failed: {cpp_guard_results['gn_subdiv_verts']}"

        # GN Subdivision Surface guard (TBB parallel multi-object stress!)
        nt_s = bpy.data.node_groups.new("GuardSubsurfNT", "GeometryNodeTree")
        nt_s.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        nt_s.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        ns_in = nt_s.nodes.new("NodeGroupInput"); ns_out = nt_s.nodes.new("NodeGroupOutput")
        ns_sub = nt_s.nodes.new("GeometryNodeSubdivisionSurface"); ns_sub.inputs["Level"].default_value = 4
        nt_s.links.new(ns_in.outputs[0], ns_sub.inputs["Mesh"]); nt_s.links.new(ns_sub.outputs["Mesh"], ns_out.inputs[0])
        par_objs = []
        for k in range(6):
            bpy.ops.mesh.primitive_grid_add(x_subdivisions=48, y_subdivisions=48, location=(k * 3.0, 10.0, 0.0))
            po = bpy.context.active_object; po.name = f"GuardGNSubsurf_{k}"
            pm = po.modifiers.new("BigGNSub", "NODES"); pm.node_group = nt_s
            par_objs.append(po)
        deps.update()
        max_par_v = 0
        for po in par_objs:
            evm = po.evaluated_get(deps).to_mesh()
            max_par_v = max(max_par_v, len(evm.vertices))
            po.evaluated_get(deps).to_mesh_clear()
        cpp_guard_results["gn_subsurf_parallel_max_verts"] = max_par_v
        assert max_par_v <= 60000, f"Parallel GN Subsurf guard failed: {max_par_v}"

        # P1 #1: GN Realize Instances default (MAX_DEPTH = -1) must enforce 50K guard!
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=32, y_subdivisions=32)
        inst_src = bpy.context.active_object; inst_src.name = "InstSrcGrid"
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=10, y_subdivisions=10, location=(0.0, 20.0, 0.0))
        g_real = bpy.context.active_object; g_real.name = "GuardGNRealize"
        mr = g_real.modifiers.new("BigRealize", "NODES")
        nt_r = bpy.data.node_groups.new("GuardRealizeNT", "GeometryNodeTree")
        nt_r.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        nt_r.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        nr_in = nt_r.nodes.new("NodeGroupInput"); nr_out = nt_r.nodes.new("NodeGroupOutput")
        nr_oi = nt_r.nodes.new("GeometryNodeObjectInfo"); nr_oi.inputs["Object"].default_value = inst_src
        nr_iop = nt_r.nodes.new("GeometryNodeInstanceOnPoints")
        nr_real = nt_r.nodes.new("GeometryNodeRealizeInstances")
        nt_r.links.new(nr_in.outputs[0], nr_iop.inputs["Points"])
        nt_r.links.new(nr_oi.outputs["Geometry"], nr_iop.inputs["Instance"])
        nt_r.links.new(nr_iop.outputs["Instances"], nr_real.inputs["Geometry"])
        nt_r.links.new(nr_real.outputs["Geometry"], nr_out.inputs[0])
        mr.node_group = nt_r
        deps.update()
        ev_r = g_real.evaluated_get(deps).to_mesh()
        cpp_guard_results["gn_realize_default_verts"] = len(ev_r.vertices)
        g_real.evaluated_get(deps).to_mesh_clear()
        assert cpp_guard_results["gn_realize_default_verts"] <= 60000, f"GN Realize Instances default guard failed: {cpp_guard_results['gn_realize_default_verts']}"

        # B5: Multi-branch threaded GN modifier_apply must REFUSE and keep the GN modifier intact!
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=48, y_subdivisions=48, location=(10.0, 20.0, 0.0))
        g_mgn = bpy.context.active_object; g_mgn.name = "GuardThreadedGNApply"
        mm = g_mgn.modifiers.new("ThreadedGN", "NODES")
        nt_m = bpy.data.node_groups.new("ThreadedGNApplyNT", "GeometryNodeTree")
        nt_m.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        nt_m.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        nm_in = nt_m.nodes.new("NodeGroupInput"); nm_out = nt_m.nodes.new("NodeGroupOutput")
        nm_join = nt_m.nodes.new("GeometryNodeJoinGeometry")
        for bi in range(8):
            nb = nt_m.nodes.new("GeometryNodeSubdivideMesh")
            nb.inputs["Level"].default_value = 4 if bi == 5 else 1
            nt_m.links.new(nm_in.outputs[0], nb.inputs["Mesh"])
            nt_m.links.new(nb.outputs["Mesh"], nm_join.inputs["Geometry"])
        nt_m.links.new(nm_join.outputs["Geometry"], nm_out.inputs[0])
        mm.node_group = nt_m
        deps.update()
        bpy.context.view_layer.objects.active = g_mgn
        for _attempt in range(5):
            try:
                bpy.ops.object.modifier_apply(modifier=mm.name)
            except RuntimeError:
                pass
            assert "ThreadedGN" in g_mgn.modifiers, "B5 regression: threaded GN Apply dropped refused modifier!"
        cpp_guard_results["gn_threaded_apply_refused"] = True

        # P1 #4: Object -> Convert to Mesh must REFUSE when a modifier hits memory guard (no silent base-mesh bake!)
        bpy.ops.object.select_all(action="DESELECT")
        g_sub.select_set(True)
        bpy.context.view_layer.objects.active = g_sub
        conv_refused = False
        try:
            res_conv = bpy.ops.object.convert(target="MESH")
            conv_refused = "CANCELLED" in res_conv
        except RuntimeError:
            conv_refused = True
        assert conv_refused and "BigSub" in g_sub.modifiers, "P1 #4 regression: Convert to Mesh stripped guarded modifier!"
        cpp_guard_results["convert_to_mesh_refused"] = True

        # P1 #2: Final render with guarded Subsurf must report/abort (NOT silently succeed with un-subdivided mesh!)
        cam_r_d = bpy.data.cameras.new("GuardRenderCam")
        cam_r_o = bpy.data.objects.new("GuardRenderCam", cam_r_d)
        cam_r_o.location = (0.0, -4.0, 2.0)
        bpy.context.scene.collection.objects.link(cam_r_o)
        bpy.context.scene.camera = cam_r_o
        bpy.context.scene.render.engine = "BLENDER_EEVEE"
        bpy.context.scene.render.resolution_x = 32
        bpy.context.scene.render.resolution_y = 32
        render_aborted = False
        try:
            r_res = bpy.ops.render.render(write_still=False)
            render_aborted = "CANCELLED" in r_res
        except RuntimeError:
            render_aborted = True
        assert render_aborted, "P1 #2 regression: final render silently succeeded after modifier memory guard skipped geometry!"
        cpp_guard_results["render_guard_aborted"] = True
        # Verify clean recovery after clearing guarded modifiers (also resets Blender's G.is_break for clean exit 0)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add()
        cam_ok_d = bpy.data.cameras.new("OkCam")
        cam_ok_o = bpy.data.objects.new("OkCam", cam_ok_d); cam_ok_o.location = (0.0, -4.0, 2.0)
        bpy.context.scene.collection.objects.link(cam_ok_o); bpy.context.scene.camera = cam_ok_o
        bpy.context.scene.render.engine = "BLENDER_EEVEE"
        bpy.context.scene.render.resolution_x = 16; bpy.context.scene.render.resolution_y = 16
        ok_r = bpy.ops.render.render(write_still=False)
        assert "FINISHED" in ok_r, f"Clean recovery render failed after guard abort: {ok_r}"
        cpp_guard_results["render_recovery_ok"] = True

    return {"shadow_after": shadow_after, "light_mixer_groups": lm["group_count"], "light_mixer_bucketed": lm["bucketed"], "cpp_guards": cpp_guard_results}


def run_e2e():
    with tempfile.TemporaryDirectory(prefix="angelo-cad-subd-stab-") as td:
        tmp_dir = Path(td)
        rep = {
            "success": True,
            "track1": _test_track1_cad_bim_remodel_and_sync(tmp_dir),
            "track2": _test_track2_subd_lowlod_and_modeling(),
            "track3": _test_track3_heavy_scene_stability_and_cpp_guards(tmp_dir),
        }
        qa_dir = os.environ.get("ANGELO_QA_DIR")
        if qa_dir:
            Path(qa_dir).mkdir(parents=True, exist_ok=True)
            (Path(qa_dir) / "cad-subd-stability-e2e.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print("CAD_SUBD_STABILITY_E2E_REPORT:" + json.dumps(rep))
        print("ANGELO_CAD_SUBD_STABILITY_E2E_OK")


if __name__ == "__main__":
    run_e2e()
