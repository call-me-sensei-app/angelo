# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native unit tests for Angelo v3.0.0 Roadmap #19 (CAD: 3DM, Trimmed STEP, DWG) & Roadmap #20 (BIM/IFC) upgrades."""

import suite_isolation  # noqa: F401

import math
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import cad_import_ops, cad_nurbs_binary  # noqa: E402
from angelo_agent.arch_ifc_ops import parse_ifc_step  # noqa: E402
from angelo_agent.cad_import_ops import _detect_and_parse_cad, _parse_step_brep  # noqa: E402
from angelo_agent.cad_nurbs_binary import (  # noqa: E402
    TCODE_OBJECT_RECORD,
    TCODE_OBJECT_TABLE,
    inspect_3dm_header,
    inspect_dwg_header,
    parse_3dm_binary,
    write_3dm_binary,
)
from angelo_agent.refusal_codes import CODES, RefusalError  # noqa: E402


def _signed_mesh_volume(verts, tris):
    """Exact signed volume of a closed triangle mesh (positive when normals face outward)."""
    vol6 = 0.0
    for a, b, c in tris:
        x0, y0, z0 = verts[a]
        x1, y1, z1 = verts[b]
        x2, y2, z2 = verts[c]
        vol6 += (
            x0 * (y1 * z2 - z1 * y2)
            - y0 * (x1 * z2 - z1 * x2)
            + z0 * (x1 * y2 - y1 * x2)
        )
    return vol6 / 6.0


def _bbox(verts):
    return (
        tuple(min(p[i] for p in verts) for i in range(3)),
        tuple(max(p[i] for p in verts) for i in range(3)),
    )


class OpenNurbs3dmBinaryTests(unittest.TestCase):
    """Roadmap #19A: Real binary Rhino .3dm v2-v8 parser, writer & synthetic backward compatibility."""

    def test_v5_and_v7_binary_mesh_and_nurbs_curve_roundtrip(self):
        box_verts = [
            (0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (100.0, 50.0, 0.0), (0.0, 50.0, 0.0),
            (0.0, 0.0, 25.0), (100.0, 0.0, 25.0), (100.0, 50.0, 25.0), (0.0, 50.0, 25.0),
        ]
        box_faces = [
            [0, 3, 2, 1], [4, 5, 6, 7],
            [0, 1, 5, 4], [1, 2, 6, 5],
            [2, 3, 7, 6], [3, 0, 4, 7],
        ]
        curve = {
            "ctrl_pts": [(0.0, 0.0, 0.0), (50.0, 100.0, 0.0), (150.0, 100.0, 20.0), (200.0, 0.0, 40.0)],
            "degree": 3,
        }
        for ver in (4, 50, 70, 80):
            for compress in (False, True):
                with self.subTest(version=ver, compress=compress):
                    blob = write_3dm_binary(
                        meshes=[(box_verts, box_faces)],
                        curves=[curve],
                        version=ver,
                        compress=compress,
                    )
                    hdr = inspect_3dm_header(blob)
                    self.assertIsNotNone(hdr)
                    self.assertEqual(hdr["version"], ver)
                    self.assertEqual(hdr["is_64bit"], ver >= 5)

                    verts, faces, edges = parse_3dm_binary(blob, scale=0.001)
                    self.assertEqual(len(faces), 6)
                    self.assertGreater(len(edges), 10)
                    # First 8 vertices are the box mesh scaled from mm -> m
                    self.assertAlmostEqual(verts[0][0], 0.0, places=5)
                    self.assertAlmostEqual(verts[6][0], 0.1, places=5)
                    self.assertAlmostEqual(verts[6][1], 0.05, places=5)
                    self.assertAlmostEqual(verts[6][2], 0.025, places=5)
                    # Last curve vertex interpolates end control point (0.2, 0.0, 0.04)
                    self.assertAlmostEqual(verts[-1][0], 0.2, places=5)
                    self.assertAlmostEqual(verts[-1][1], 0.0, places=5)
                    self.assertAlmostEqual(verts[-1][2], 0.04, places=5)

    def test_pointcloud_brep_and_alternate_table_tcodes(self):
        tri_v = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (5.0, 10.0, 0.0)]
        tri_f = [[0, 1, 2]]
        pc = [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)]
        blob = write_3dm_binary(
            point_clouds=[pc],
            breps=[{"meshes": [(tri_v, tri_f)], "vertices": [(7.0, 8.0, 9.0)]}],
            version=70,
            compress=True,
            table_tcode=0x20000010,
            record_tcode=0x20000011,
        )
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "model.3dm"
            fp.write_bytes(blob)
            fmt, verts, faces, _edges = _detect_and_parse_cad(str(fp), None, "AUTO", 0.01)
        self.assertEqual(fmt, "3DM")
        self.assertEqual(len(faces), 1)
        self.assertEqual(len(verts), 6)  # 2 point cloud + 3 brep mesh + 1 brep vertex
        self.assertAlmostEqual(verts[0][2], 0.03, places=5)
        self.assertAlmostEqual(verts[-1][2], 0.09, places=5)

    def test_backward_compat_synthetic_on_mesh_ascii_and_onms_zlib(self):
        # 1. Synthetic ON_MESH_ASCII fixture
        ascii_3dm = (
            b"3D Geometry File Format       50"
            b"ON_MESH_ASCII:\n"
            b"v 0 0 0\nv 100 0 0\nv 100 100 0\nv 0 100 0\n"
            b"f 0 1 2 3\n"
        )
        v1, f1, e1 = parse_3dm_binary(ascii_3dm, scale=0.001)
        self.assertEqual(len(v1), 4)
        self.assertEqual(f1, [[0, 1, 2, 3]])
        self.assertEqual(e1, [])
        self.assertAlmostEqual(v1[2][0], 0.1, places=6)

        # 2. Synthetic zlib-compressed ONMS fixture
        payload = (
            b"ONMS"
            + struct.pack("<II", 3, 1)
            + struct.pack("<fff", 0.0, 0.0, 0.0)
            + struct.pack("<fff", 200.0, 0.0, 0.0)
            + struct.pack("<fff", 0.0, 200.0, 0.0)
            + struct.pack("<iiii", 0, 1, 2, 2)
        )
        z_3dm = b"3D Geometry File Format       60" + zlib.compress(payload)
        v2, f2, _e2 = parse_3dm_binary(z_3dm, scale=0.001)
        self.assertEqual(len(v2), 3)
        self.assertEqual(f2, [[0, 1, 2]])
        self.assertAlmostEqual(v2[1][0], 0.2, places=6)

    def test_rational_3dm_nurbs_arc_and_corrupt_zip_safety(self):
        # Exact rational quadratic NURBS quarter-circle of radius 100mm
        w_mid = math.sqrt(0.5)
        arc_curve = {
            "ctrl_pts": [(100.0, 0.0, 0.0), (100.0, 100.0, 0.0), (0.0, 100.0, 0.0)],
            "weights": [1.0, w_mid, 1.0],
            "knots": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
            "degree": 2,
        }
        blob = write_3dm_binary(curves=[arc_curve], version=70, compress=True)
        verts, faces, edges = parse_3dm_binary(blob, scale=0.001)
        self.assertEqual(faces, [])
        self.assertGreaterEqual(len(verts), 16)
        self.assertEqual(len(edges), len(verts) - 1)
        for x, y, z in verts:
            self.assertAlmostEqual(math.hypot(x, y), 0.1, places=5)
            self.assertAlmostEqual(z, 0.0, places=6)

        # Truncated / empty binary 3DM fails cleanly without crashing
        bad = b"3D Geometry File Format       70\x01\x00\x00\x00\xff\xff\xff\x7f"
        v_bad, f_bad, e_bad = parse_3dm_binary(bad, scale=1.0)
        self.assertEqual((v_bad, f_bad, e_bad), ([], [], []))


class StepTrimmedCurvedSurfaceTests(unittest.TestCase):
    """Roadmap #19B: STEP ADVANCED_FACE trim loop projection & bounded curved surface tessellation."""

    def test_trimmed_cylindrical_surface_strictly_within_angle_and_height_bounds(self):
        # Quarter-cylinder patch: R = 50mm, u in [0 deg, 90 deg], z in [10mm, 60mm]
        step = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('Trimmed Quarter Cylinder'),'2;1');
ENDSEC;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=DIRECTION('',(0.,0.,1.));
#3=DIRECTION('',(1.,0.,0.));
#4=AXIS2_PLACEMENT_3D('',#1,#2,#3);
#5=CYLINDRICAL_SURFACE('',#4,50.);

#10=CARTESIAN_POINT('',(50.,0.,10.));
#11=CARTESIAN_POINT('',(0.,50.,10.));
#12=CARTESIAN_POINT('',(0.,50.,60.));
#13=CARTESIAN_POINT('',(50.,0.,60.));
#14=VERTEX_POINT('',#10);
#15=VERTEX_POINT('',#11);
#16=VERTEX_POINT('',#12);
#17=VERTEX_POINT('',#13);

#20=CARTESIAN_POINT('',(0.,0.,10.));
#21=AXIS2_PLACEMENT_3D('',#20,#2,#3);
#22=CIRCLE('',#21,50.);
#23=CARTESIAN_POINT('',(0.,0.,60.));
#24=AXIS2_PLACEMENT_3D('',#23,#2,#3);
#25=CIRCLE('',#24,50.);
#26=VECTOR('',#2,1.);
#27=LINE('',#11,#26);
#28=LINE('',#10,#26);

#30=EDGE_CURVE('',#14,#15,#22,.T.);
#31=EDGE_CURVE('',#15,#16,#27,.T.);
#32=EDGE_CURVE('',#16,#17,#25,.F.);
#33=EDGE_CURVE('',#17,#14,#28,.F.);

#40=ORIENTED_EDGE('',*,*,#30,.T.);
#41=ORIENTED_EDGE('',*,*,#31,.T.);
#42=ORIENTED_EDGE('',*,*,#32,.T.);
#43=ORIENTED_EDGE('',*,*,#33,.T.);
#50=EDGE_LOOP('',(#40,#41,#42,#43));
#60=FACE_OUTER_BOUND('',#50,.T.);
#70=ADVANCED_FACE('',(#60),#5,.T.);
ENDSEC;
END-ISO-10303-21;
"""
        verts, faces, _edges = _parse_step_brep(step, scale=0.001)
        self.assertGreaterEqual(len(faces), 16)
        angles = []
        zs = []
        for x, y, z in verts:
            r = math.hypot(x, y)
            ang = math.atan2(y, x)
            self.assertAlmostEqual(r, 0.05, places=5)
            self.assertGreaterEqual(ang, -1e-5)
            self.assertLessEqual(ang, 0.5 * math.pi + 1e-5)
            self.assertGreaterEqual(z, 0.01 - 1e-5)
            self.assertLessEqual(z, 0.06 + 1e-5)
            angles.append(ang)
            zs.append(z)
        self.assertAlmostEqual(min(angles), 0.0, places=4)
        self.assertAlmostEqual(max(angles), 0.5 * math.pi, places=4)
        self.assertAlmostEqual(min(zs), 0.01, places=5)
        self.assertAlmostEqual(max(zs), 0.06, places=5)

    def test_trimmed_cylindrical_surface_crossing_pi_branch_cut(self):
        # Cylinder patch spanning [135 deg, 225 deg] across +/-180 deg branch cut, z in [0, 40mm]
        r = 100.0
        a0, a1 = math.radians(135.0), math.radians(225.0)
        x0, y0 = r * math.cos(a0), r * math.sin(a0)
        x1, y1 = r * math.cos(a1), r * math.sin(a1)
        step = f"""ISO-10303-21;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=DIRECTION('',(0.,0.,1.));
#3=DIRECTION('',(1.,0.,0.));
#4=AXIS2_PLACEMENT_3D('',#1,#2,#3);
#5=CYLINDRICAL_SURFACE('',#4,{r});
#10=CARTESIAN_POINT('',({x0:.6f},{y0:.6f},0.));
#11=CARTESIAN_POINT('',({x1:.6f},{y1:.6f},0.));
#12=CARTESIAN_POINT('',({x1:.6f},{y1:.6f},40.));
#13=CARTESIAN_POINT('',({x0:.6f},{y0:.6f},40.));
#14=VERTEX_POINT('',#10);
#15=VERTEX_POINT('',#11);
#16=VERTEX_POINT('',#12);
#17=VERTEX_POINT('',#13);
#20=CIRCLE('',#4,{r});
#21=CARTESIAN_POINT('',(0.,0.,40.));
#22=AXIS2_PLACEMENT_3D('',#21,#2,#3);
#23=CIRCLE('',#22,{r});
#30=EDGE_CURVE('',#14,#15,#20,.T.);
#31=EDGE_CURVE('',#15,#16,#99,.T.);
#32=EDGE_CURVE('',#16,#17,#23,.F.);
#33=EDGE_CURVE('',#17,#14,#99,.F.);
#40=ORIENTED_EDGE('',*,*,#30,.T.);
#41=ORIENTED_EDGE('',*,*,#31,.T.);
#42=ORIENTED_EDGE('',*,*,#32,.T.);
#43=ORIENTED_EDGE('',*,*,#33,.T.);
#50=EDGE_LOOP('',(#40,#41,#42,#43));
#60=FACE_OUTER_BOUND('',#50,.T.);
#70=ADVANCED_FACE('',(#60),#5,.T.);
ENDSEC;
"""
        verts, faces, _edges = _parse_step_brep(step, scale=0.001)
        self.assertGreater(len(faces), 8)
        for x, y, z in verts:
            ang = math.atan2(y, x)
            if ang < 0.0:
                ang += 2.0 * math.pi
            self.assertGreaterEqual(ang, a0 - 1e-4)
            self.assertLessEqual(ang, a1 + 1e-4)
            self.assertGreaterEqual(z, -1e-5)
            self.assertLessEqual(z, 0.04 + 1e-5)

    def test_trimmed_conical_surface_strictly_within_angle_height_and_cone_radius(self):
        # Conical frustum sector: r0 = 40mm at z=0, semi_angle = atan(0.5), u in [30 deg, 150 deg], z in [20mm, 100mm]
        r0 = 40.0
        semi_ang = math.atan(0.5)
        z_lo, z_hi = 20.0, 100.0
        r_lo = r0 + z_lo * math.tan(semi_ang)  # 50mm
        r_hi = r0 + z_hi * math.tan(semi_ang)  # 90mm
        u0, u1 = math.radians(30.0), math.radians(150.0)
        p00 = (r_lo * math.cos(u0), r_lo * math.sin(u0), z_lo)
        p10 = (r_lo * math.cos(u1), r_lo * math.sin(u1), z_lo)
        p11 = (r_hi * math.cos(u1), r_hi * math.sin(u1), z_hi)
        p01 = (r_hi * math.cos(u0), r_hi * math.sin(u0), z_hi)
        step = f"""ISO-10303-21;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=DIRECTION('',(0.,0.,1.));
#3=DIRECTION('',(1.,0.,0.));
#4=AXIS2_PLACEMENT_3D('',#1,#2,#3);
#5=CONICAL_SURFACE('',#4,{r0:.6f},{semi_ang:.8f});
#10=CARTESIAN_POINT('',({p00[0]:.6f},{p00[1]:.6f},{p00[2]:.6f}));
#11=CARTESIAN_POINT('',({p10[0]:.6f},{p10[1]:.6f},{p10[2]:.6f}));
#12=CARTESIAN_POINT('',({p11[0]:.6f},{p11[1]:.6f},{p11[2]:.6f}));
#13=CARTESIAN_POINT('',({p01[0]:.6f},{p01[1]:.6f},{p01[2]:.6f}));
#14=VERTEX_POINT('',#10);
#15=VERTEX_POINT('',#11);
#16=VERTEX_POINT('',#12);
#17=VERTEX_POINT('',#13);
#20=CARTESIAN_POINT('',(0.,0.,{z_lo:.6f}));
#21=AXIS2_PLACEMENT_3D('',#20,#2,#3);
#22=CIRCLE('',#21,{r_lo:.6f});
#23=CARTESIAN_POINT('',(0.,0.,{z_hi:.6f}));
#24=AXIS2_PLACEMENT_3D('',#23,#2,#3);
#25=CIRCLE('',#24,{r_hi:.6f});
#30=EDGE_CURVE('',#14,#15,#22,.T.);
#31=EDGE_CURVE('',#15,#16,#99,.T.);
#32=EDGE_CURVE('',#16,#17,#25,.F.);
#33=EDGE_CURVE('',#17,#14,#99,.F.);
#40=ORIENTED_EDGE('',*,*,#30,.T.);
#41=ORIENTED_EDGE('',*,*,#31,.T.);
#42=ORIENTED_EDGE('',*,*,#32,.T.);
#43=ORIENTED_EDGE('',*,*,#33,.T.);
#50=EDGE_LOOP('',(#40,#41,#42,#43));
#60=FACE_OUTER_BOUND('',#50,.T.);
#70=ADVANCED_FACE('',(#60),#5,.T.);
ENDSEC;
"""
        verts, faces, _edges = _parse_step_brep(step, scale=0.001)
        self.assertGreaterEqual(len(faces), 16)
        for x, y, z in verts:
            ang = math.atan2(y, x)
            expected_r = 0.04 + z * 0.5
            self.assertAlmostEqual(math.hypot(x, y), expected_r, places=5)
            self.assertGreaterEqual(ang, u0 - 1e-4)
            self.assertLessEqual(ang, u1 + 1e-4)
            self.assertGreaterEqual(z, 0.02 - 1e-5)
            self.assertLessEqual(z, 0.10 + 1e-5)

    def test_trimmed_cylinder_with_inner_hole_bound(self):
        # Full-revolution cylindrical band z in [0, 100mm] with inner rectangular hole u in [30 deg, 60 deg], z in [30mm, 70mm]
        r = 100.0
        a0, a1 = math.radians(30.0), math.radians(60.0)
        step = f"""ISO-10303-21;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=DIRECTION('',(0.,0.,1.));
#3=DIRECTION('',(1.,0.,0.));
#4=AXIS2_PLACEMENT_3D('',#1,#2,#3);
#5=CYLINDRICAL_SURFACE('',#4,{r});
#10=CARTESIAN_POINT('',({r},0.,0.));
#11=VERTEX_POINT('',#10);
#12=CIRCLE('',#4,{r});
#13=EDGE_CURVE('',#11,#11,#12,.T.);
#14=ORIENTED_EDGE('',*,*,#13,.T.);
#15=EDGE_LOOP('',(#14));
#16=FACE_OUTER_BOUND('',#15,.T.);

#20=CARTESIAN_POINT('',(0.,0.,100.));
#21=AXIS2_PLACEMENT_3D('',#20,#2,#3);
#22=CARTESIAN_POINT('',({r},0.,100.));
#23=VERTEX_POINT('',#22);
#24=CIRCLE('',#21,{r});
#25=EDGE_CURVE('',#23,#23,#24,.T.);
#26=ORIENTED_EDGE('',*,*,#25,.T.);
#27=EDGE_LOOP('',(#26));
#28=FACE_BOUND('',#27,.T.);

#30=CARTESIAN_POINT('',({r*math.cos(a0):.6f},{r*math.sin(a0):.6f},30.));
#31=CARTESIAN_POINT('',({r*math.cos(a1):.6f},{r*math.sin(a1):.6f},30.));
#32=CARTESIAN_POINT('',({r*math.cos(a1):.6f},{r*math.sin(a1):.6f},70.));
#33=CARTESIAN_POINT('',({r*math.cos(a0):.6f},{r*math.sin(a0):.6f},70.));
#34=VERTEX_POINT('',#30);
#35=VERTEX_POINT('',#31);
#36=VERTEX_POINT('',#32);
#37=VERTEX_POINT('',#33);
#40=EDGE_CURVE('',#34,#35,#99,.T.);
#41=EDGE_CURVE('',#35,#36,#99,.T.);
#42=EDGE_CURVE('',#36,#37,#99,.T.);
#43=EDGE_CURVE('',#37,#34,#99,.T.);
#44=ORIENTED_EDGE('',*,*,#40,.T.);
#45=ORIENTED_EDGE('',*,*,#41,.T.);
#46=ORIENTED_EDGE('',*,*,#42,.T.);
#47=ORIENTED_EDGE('',*,*,#43,.T.);
#48=EDGE_LOOP('',(#44,#45,#46,#47));
#49=FACE_BOUND('',#48,.T.);

#50=ADVANCED_FACE('',(#16,#28,#49),#5,.T.);
ENDSEC;
"""
        verts, faces, _edges = _parse_step_brep(step, scale=0.001)
        self.assertGreater(len(faces), 20)
        # Verify no face centroid sits inside the excised hole window u in (33..57 deg), z in (0.035..0.065)
        for f in faces:
            cx = sum(verts[i][0] for i in f) / len(f)
            cy = sum(verts[i][1] for i in f) / len(f)
            cz = sum(verts[i][2] for i in f) / len(f)
            self.assertGreaterEqual(cz, -1e-5)
            self.assertLessEqual(cz, 0.1 + 1e-5)
            ang = math.degrees(math.atan2(cy, cx))
            in_hole = (34.0 < ang < 56.0) and (0.035 < cz < 0.065)
            self.assertFalse(in_hole, f"Face centroid fell inside FACE_BOUND cutout: ang={ang:.1f}, z={cz:.4f}")

    def test_trimmed_spherical_octant_with_pole_and_toroidal_and_bspline_patches(self):
        # 1. Spherical octant: R=100mm, u in [0, 90 deg], elevation v in [0, 90 deg] (includes North Pole!)
        step_sph = """ISO-10303-21;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=DIRECTION('',(0.,0.,1.));
#3=DIRECTION('',(1.,0.,0.));
#4=DIRECTION('',(0.,1.,0.));
#5=AXIS2_PLACEMENT_3D('',#1,#2,#3);
#6=SPHERICAL_SURFACE('',#5,100.);
#10=CARTESIAN_POINT('',(100.,0.,0.));
#11=CARTESIAN_POINT('',(0.,100.,0.));
#12=CARTESIAN_POINT('',(0.,0.,100.));
#13=VERTEX_POINT('',#10);
#14=VERTEX_POINT('',#11);
#15=VERTEX_POINT('',#12);
/* Equator arc in XY plane, meridian in YZ plane (normal +X), meridian in XZ plane (normal +Y) */
#20=CIRCLE('',#5,100.);
#21=DIRECTION('',(1.,0.,0.));
#22=AXIS2_PLACEMENT_3D('',#1,#21,#4);
#23=CIRCLE('',#22,100.);
#24=AXIS2_PLACEMENT_3D('',#1,#4,#3);
#25=CIRCLE('',#24,100.);
#30=EDGE_CURVE('',#13,#14,#20,.T.);
#31=EDGE_CURVE('',#14,#15,#23,.T.);
#32=EDGE_CURVE('',#15,#13,#25,.T.);
#40=ORIENTED_EDGE('',*,*,#30,.T.);
#41=ORIENTED_EDGE('',*,*,#31,.T.);
#42=ORIENTED_EDGE('',*,*,#32,.T.);
#50=EDGE_LOOP('',(#40,#41,#42));
#60=FACE_OUTER_BOUND('',#50,.T.);
#70=ADVANCED_FACE('',(#60),#6,.T.);
ENDSEC;
"""
        vs, fs, _es = _parse_step_brep(step_sph, scale=0.001)
        self.assertGreaterEqual(len(fs), 12)
        for x, y, z in vs:
            self.assertAlmostEqual(math.sqrt(x * x + y * y + z * z), 0.1, places=5)
            self.assertGreaterEqual(x, -1e-5)
            self.assertGreaterEqual(y, -1e-5)
            self.assertGreaterEqual(z, -1e-5)

        # 2. Toroidal patch: R_maj=100mm, R_min=30mm, u in [0, 90 deg], v in [-45 deg, 45 deg]
        rmaj, rmin = 100.0, 30.0
        v0, v1 = math.radians(-45.0), math.radians(45.0)
        r_v = rmaj + rmin * math.cos(v0)
        zv0, zv1 = rmin * math.sin(v0), rmin * math.sin(v1)
        step_tor = f"""ISO-10303-21;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=DIRECTION('',(0.,0.,1.));
#3=DIRECTION('',(1.,0.,0.));
#4=DIRECTION('',(0.,1.,0.));
#5=AXIS2_PLACEMENT_3D('',#1,#2,#3);
#6=TOROIDAL_SURFACE('',#5,{rmaj},{rmin});
#10=CARTESIAN_POINT('',({r_v:.6f},0.,{zv0:.6f}));
#11=CARTESIAN_POINT('',(0.,{r_v:.6f},{zv0:.6f}));
#12=CARTESIAN_POINT('',(0.,{r_v:.6f},{zv1:.6f}));
#13=CARTESIAN_POINT('',({r_v:.6f},0.,{zv1:.6f}));
#14=VERTEX_POINT('',#10);
#15=VERTEX_POINT('',#11);
#16=VERTEX_POINT('',#12);
#17=VERTEX_POINT('',#13);
#20=CARTESIAN_POINT('',(0.,0.,{zv0:.6f}));
#21=AXIS2_PLACEMENT_3D('',#20,#2,#3);
#22=CIRCLE('',#21,{r_v:.6f});
#23=CARTESIAN_POINT('',(0.,0.,{zv1:.6f}));
#24=AXIS2_PLACEMENT_3D('',#23,#2,#3);
#25=CIRCLE('',#24,{r_v:.6f});
#26=CARTESIAN_POINT('',(0.,{rmaj},0.));
#27=DIRECTION('',(1.,0.,0.));
#28=AXIS2_PLACEMENT_3D('',#26,#27,#4);
#29=CIRCLE('',#28,{rmin});
#30=CARTESIAN_POINT('',({rmaj},0.,0.));
#31=AXIS2_PLACEMENT_3D('',#30,#4,#3);
#32=CIRCLE('',#31,{rmin});
#40=EDGE_CURVE('',#14,#15,#22,.T.);
#41=EDGE_CURVE('',#15,#16,#29,.T.);
#42=EDGE_CURVE('',#16,#17,#25,.F.);
#43=EDGE_CURVE('',#17,#14,#32,.T.);
#50=ORIENTED_EDGE('',*,*,#40,.T.);
#51=ORIENTED_EDGE('',*,*,#41,.T.);
#52=ORIENTED_EDGE('',*,*,#42,.T.);
#53=ORIENTED_EDGE('',*,*,#43,.T.);
#60=EDGE_LOOP('',(#50,#51,#52,#53));
#61=FACE_OUTER_BOUND('',#60,.T.);
#62=ADVANCED_FACE('',(#61),#6,.T.);
ENDSEC;
"""
        vt, ft, _et = _parse_step_brep(step_tor, scale=0.001)
        self.assertGreaterEqual(len(ft), 12)
        for x, y, z in vt:
            rho = math.hypot(x, y)
            self.assertAlmostEqual(math.hypot(rho - 0.1, z), 0.03, places=5)
            self.assertGreaterEqual(x, -1e-5)
            self.assertGreaterEqual(y, -1e-5)
            self.assertGreaterEqual(z, (zv0 * 0.001) - 1e-4)
            self.assertLessEqual(z, (zv1 * 0.001) + 1e-4)

        # 3. Trimmed B_SPLINE_SURFACE_WITH_KNOTS over [0,100]x[0,100] trimmed to [20,80]x[30,70]
        step_bs = """ISO-10303-21;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=CARTESIAN_POINT('',(0.,100.,0.));
#3=CARTESIAN_POINT('',(100.,0.,0.));
#4=CARTESIAN_POINT('',(100.,100.,10.));
#5=B_SPLINE_SURFACE_WITH_KNOTS('',1,1,((#1,#2),(#3,#4)),.UNSPECIFIED.,.F.,.F.,.F.,(2,2),(2,2),(0.,1.),(0.,1.),.UNSPECIFIED.);
#10=CARTESIAN_POINT('',(20.,30.,0.6));
#11=CARTESIAN_POINT('',(80.,30.,2.4));
#12=CARTESIAN_POINT('',(80.,70.,5.6));
#13=CARTESIAN_POINT('',(20.,70.,1.4));
#14=VERTEX_POINT('',#10);
#15=VERTEX_POINT('',#11);
#16=VERTEX_POINT('',#12);
#17=VERTEX_POINT('',#13);
#20=EDGE_CURVE('',#14,#15,#99,.T.);
#21=EDGE_CURVE('',#15,#16,#99,.T.);
#22=EDGE_CURVE('',#16,#17,#99,.T.);
#23=EDGE_CURVE('',#17,#14,#99,.T.);
#30=ORIENTED_EDGE('',*,*,#20,.T.);
#31=ORIENTED_EDGE('',*,*,#21,.T.);
#32=ORIENTED_EDGE('',*,*,#22,.T.);
#33=ORIENTED_EDGE('',*,*,#23,.T.);
#40=EDGE_LOOP('',(#30,#31,#32,#33));
#41=FACE_OUTER_BOUND('',#40,.T.);
#42=ADVANCED_FACE('',(#41),#5,.T.);
ENDSEC;
"""
        vb, fb, _eb = _parse_step_brep(step_bs, scale=0.001)
        self.assertGreaterEqual(len(fb), 25)
        for x, y, _z in vb:
            self.assertGreaterEqual(x, 0.02 - 1e-4)
            self.assertLessEqual(x, 0.08 + 1e-4)
            self.assertGreaterEqual(y, 0.03 - 1e-4)
            self.assertLessEqual(y, 0.07 + 1e-4)

    def test_planar_step_backward_compat(self):
        step = """ISO-10303-21;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=CARTESIAN_POINT('',(200.,0.,0.));
#3=CARTESIAN_POINT('',(200.,100.,0.));
#4=CARTESIAN_POINT('',(0.,100.,0.));
#10=VERTEX_POINT('',#1);
#11=VERTEX_POINT('',#2);
#12=VERTEX_POINT('',#3);
#13=VERTEX_POINT('',#4);
#20=EDGE_CURVE('',#10,#11,#99,.T.);
#21=EDGE_CURVE('',#11,#12,#99,.T.);
#22=EDGE_CURVE('',#12,#13,#99,.T.);
#23=EDGE_CURVE('',#13,#10,#99,.T.);
#30=ORIENTED_EDGE('',*,*,#20,.T.);
#31=ORIENTED_EDGE('',*,*,#21,.T.);
#32=ORIENTED_EDGE('',*,*,#22,.T.);
#33=ORIENTED_EDGE('',*,*,#23,.T.);
#40=EDGE_LOOP('',(#30,#31,#32,#33));
ENDSEC;
"""
        verts, faces, _edges = _parse_step_brep(step, scale=0.001)
        self.assertEqual(len(verts), 4)
        self.assertEqual(len(faces), 1)


class DwgHandlingTests(unittest.TestCase):
    """Roadmap #19C: DWG version decoding, converter detection, ASCII fallback & explicit refusal."""

    def test_dwg_header_version_decoding_ac1012_to_ac1032(self):
        for code, expected_sub in (
            ("AC1012", "R13"),
            ("AC1014", "R14"),
            ("AC1015", "2000"),
            ("AC1018", "2004"),
            ("AC1021", "2007"),
            ("AC1024", "2010"),
            ("AC1027", "2013"),
            ("AC1032", "2018"),
        ):
            info = inspect_dwg_header(code.encode("ascii") + b"\x00" * 32)
            self.assertIsNotNone(info)
            self.assertEqual(info["version_code"], code)
            self.assertIn(expected_sub, info["version_label"])

    def test_binary_dwg_explicit_actionable_refusal_when_converter_absent(self):
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "plan_r2018.dwg"
            fp.write_bytes(b"AC1032\x00\x00\x01\x02\x03\x04COMPRESSED_BINARY_DWG")
            with mock.patch.object(cad_import_ops, "detect_dwg_converters", return_value=[]), \
                 mock.patch.object(cad_import_ops, "convert_binary_dwg_to_dxf_text", return_value=None):
                with self.assertRaises(RefusalError) as ctx:
                    _detect_and_parse_cad(str(fp), None, "AUTO", 0.001)
            err = ctx.exception
            self.assertIn(err.code, CODES)
            self.assertEqual(err.code, "UNSUPPORTED")
            msg = str(err)
            self.assertIn("AC1032", msg)
            self.assertIn("AutoCAD 2018", msg)
            self.assertIn("dwg2dxf", msg)
            self.assertEqual(err.details["dwg_version_code"], "AC1032")

    def test_binary_dwg_uses_external_converter_when_available(self):
        sample_dxf = "0\nSECTION\n2\nENTITIES\n0\nLINE\n10\n0\n20\n0\n30\n0\n11\n1000\n21\n500\n31\n0\n0\nENDSEC\n0\nEOF\n"
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "floor.dwg"
            fp.write_bytes(b"AC1027\x00\x00BINARY_PAYLOAD")
            with mock.patch.object(cad_import_ops, "convert_binary_dwg_to_dxf_text", return_value=sample_dxf):
                fmt, verts, _faces, edges = _detect_and_parse_cad(str(fp), None, "AUTO", 0.001)
        self.assertEqual(fmt, "DWG")
        self.assertEqual(len(verts), 2)
        self.assertEqual(len(edges), 1)
        self.assertAlmostEqual(verts[1][0], 1.0, places=5)
        self.assertAlmostEqual(verts[1][1], 0.5, places=5)

    def test_dwg_ascii_dxf_wrapped_fallback(self):
        wrapped = (
            b"AC1015\x00\x00\n"
            b"0\nSECTION\n2\nENTITIES\n0\n3DFACE\n"
            b"10\n0\n20\n0\n30\n0\n11\n100\n21\n0\n31\n0\n"
            b"12\n100\n22\n100\n32\n0\n13\n0\n23\n100\n33\n0\n"
            b"0\nENDSEC\n0\nEOF\n"
        )
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "wrapped.dwg"
            fp.write_bytes(wrapped)
            fmt, verts, faces, _edges = _detect_and_parse_cad(str(fp), None, "DWG", 0.01)
        self.assertEqual(fmt, "DWG")
        self.assertEqual(len(verts), 4)
        self.assertEqual(len(faces), 1)
        self.assertAlmostEqual(verts[2][0], 1.0, places=5)

    def test_dwg_r15_section_table_and_converter_detection(self):
        # Build synthetic R2000 (AC1015) header with 2 valid section locator records at offset 0x15
        hdr = bytearray(b"AC1015" + b"\x00" * 15)
        hdr.extend(struct.pack("<I", 2))  # 2 section records
        hdr.extend(struct.pack("<BII", 0, 64, 32))
        hdr.extend(struct.pack("<BII", 1, 96, 16))
        hdr.extend(b"\x00" * (128 - len(hdr)))
        info = inspect_dwg_header(bytes(hdr))
        self.assertIsNotNone(info)
        self.assertEqual(info["version_code"], "AC1015")
        self.assertEqual(len(info["sections"]), 2)
        self.assertEqual(info["sections"][0]["offset"], 64)

        def _fake_which(name):
            return f"/usr/local/bin/{name}" if name in ("dwg2dxf", "dwgread") else None

        with mock.patch.object(cad_nurbs_binary.shutil, "which", side_effect=_fake_which), \
             mock.patch.object(cad_nurbs_binary.owned_paths, "require_runnable", side_effect=lambda p: p):
            found = cad_nurbs_binary.detect_dwg_converters()
        names = [n for n, _ in found]
        self.assertIn("dwg2dxf", names)
        self.assertIn("dwgread", names)


class BimIfcEngineUpgradeTests(unittest.TestCase):
    """Roadmap #20: Multi-storey IFC with MILLI units, nested IFCLOCALPLACEMENT, solids, B-rep, mapped items & openings."""

    def test_multistorey_milli_ifc_nested_placements_and_all_solid_geometries(self):
        # Coordinate hierarchy (MILLI units -> 1000 mm = 1.0 m):
        #   Site:     loc = (10000, 20000, 5000) mm -> world (10, 20, 5) m, identity rot
        #   Building: rel to Site, loc = (1000, 0, 0) mm -> world (11, 20, 5) m,
        #             rotated +90 deg CCW around Z (RefDirection = (0, 1, 0)):
        #               bldg +X = world +Y, bldg +Y = world -X, bldg +Z = world +Z
        #   Level_01: rel to Building, loc = (0, 0, 0) mm -> world (11, 20, 5) m
        #   Level_02: rel to Building, loc = (0, 0, 3500) mm -> world (11, 20, 8.5) m
        ifc_text = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView_V2.0]'),'2;1');
FILE_NAME('multistorey_revit.ifc','2026-12-14T12:00:00',('Architect'),('Studio'),'Revit','IFC4','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.);
#2=IFCSIUNIT(*,.PLANEANGLEUNIT.,$,.RADIAN.);
#3=IFCUNITASSIGNMENT((#1,#2));
#4=IFCCARTESIANPOINT((0.,0.,0.));
#5=IFCDIRECTION((0.,0.,1.));
#6=IFCDIRECTION((1.,0.,0.));
#7=IFCDIRECTION((0.,1.,0.));
#8=IFCAXIS2PLACEMENT3D(#4,#5,#6);
#9=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#8,$);
#10=IFCPROJECT('0ProjGuid0000000000001',$,'MultiStorey_Tower',$,$,$,$,(#9),#3);

/* Spatial placement hierarchy: Site -> Building (90 deg Z) -> Level_01 & Level_02 */
#11=IFCCARTESIANPOINT((10000.,20000.,5000.));
#12=IFCAXIS2PLACEMENT3D(#11,#5,#6);
#13=IFCLOCALPLACEMENT($,#12);
#14=IFCSITE('0SiteGuid0000000000001',$,'MainSite',$,$,#13,$,$,.ELEMENT.,$,$,5000.,$,$);

#15=IFCCARTESIANPOINT((1000.,0.,0.));
#16=IFCAXIS2PLACEMENT3D(#15,#5,#7);
#17=IFCLOCALPLACEMENT(#13,#16);
#18=IFCBUILDING('0BldgGuid0000000000001',$,'TowerA',$,$,#17,$,$,.ELEMENT.,$,$,$);

#19=IFCLOCALPLACEMENT(#17,#8);
#20=IFCBUILDINGSTOREY('0St01Guid0000000000001',$,'Level_01',$,$,#19,$,$,.ELEMENT.,0.);

#21=IFCCARTESIANPOINT((0.,0.,3500.));
#22=IFCAXIS2PLACEMENT3D(#21,#5,#6);
#23=IFCLOCALPLACEMENT(#17,#22);
#24=IFCBUILDINGSTOREY('0St02Guid0000000000002',$,'Level_02',$,$,#23,$,$,.ELEMENT.,3500.);

/* 1. IFCWALL on Level_01: IFCEXTRUDEDAREASOLID with IFCRECTANGLEPROFILEDEF (4000x200x3000 mm)
      Wall placement rel to Level_01 at (2000, 1000, 0) mm ->
      Building local X in [0, 4000] (centered at 2000), Y in [900, 1100], Z in [0, 3000]
      World (after +90 deg Z at (11, 20, 5)):
        world_x = 11 - bldg_y in [9.9, 10.1]
        world_y = 20 + bldg_x in [20.0, 24.0]
        world_z = 5 + bldg_z in [5.0, 8.0] */
#30=IFCCARTESIANPOINT((2000.,1000.,0.));
#31=IFCAXIS2PLACEMENT3D(#30,#5,#6);
#32=IFCLOCALPLACEMENT(#19,#31);
#33=IFCRECTANGLEPROFILEDEF(.AREA.,'WallRect',$,4000.,200.);
#34=IFCEXTRUDEDAREASOLID(#33,#8,#5,3000.);
#35=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#34));
#36=IFCPRODUCTDEFINITIONSHAPE($,$,(#35));
#37=IFCWALLSTANDARDCASE('0WallGuid0000000000001',$,'CoreWall_L1',$,$,#32,#36,$);

/* Opening void in CoreWall_L1 + Door filling it */
#38=IFCCARTESIANPOINT((0.,0.,0.));
#39=IFCAXIS2PLACEMENT3D(#38,#5,#6);
#40=IFCLOCALPLACEMENT(#32,#39);
#41=IFCRECTANGLEPROFILEDEF(.AREA.,'DoorVoid',$,1000.,300.);
#42=IFCEXTRUDEDAREASOLID(#41,#8,#5,2100.);
#43=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#42));
#44=IFCPRODUCTDEFINITIONSHAPE($,$,(#43));
#45=IFCOPENINGELEMENT('0OpenGuid0000000000001',$,'WallOpening_01',$,$,#40,#44,$);
#46=IFCRELVOIDSELEMENT('0VoidGuid0000000000001',$,$,$,#37,#45);

/* 2. IFCCOLUMN on Level_02: IFCEXTRUDEDAREASOLID with IFCCIRCLEPROFILEDEF (R=300mm, H=3200mm)
      Column rel to Level_02 at (0, 2000, 0) mm ->
      World center = (11 - 2, 20 + 0, 8.5) = (9.0, 20.0, 8.5), Z in [8.5, 11.7] */
#50=IFCCARTESIANPOINT((0.,2000.,0.));
#51=IFCAXIS2PLACEMENT3D(#50,#5,#6);
#52=IFCLOCALPLACEMENT(#23,#51);
#53=IFCCIRCLEPROFILEDEF(.AREA.,'ColCircle',$,300.);
#54=IFCEXTRUDEDAREASOLID(#53,#8,#5,3200.);
#55=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#54));
#56=IFCPRODUCTDEFINITIONSHAPE($,$,(#55));
#57=IFCCOLUMN('0ColmGuid0000000000001',$,'RoundCol_L2',$,$,#52,#56,$);

/* 3. IFCSLAB on Level_02: IFCEXTRUDEDAREASOLID with IFCARBITRARYPROFILEDEFWITHVOIDS + IFCINDEXEDPOLYCURVE
      Outer L-shape (0,0)-(4000,0)-(4000,2000)-(2000,2000)-(2000,4000)-(0,4000) -> area = 12 m2
      Inner shaft void (500,500)-(1500,500)-(1500,1500)-(500,1500) -> area = 1 m2
      Net area = 11 m2, depth = 300 mm -> volume = 3.3 m3 */
#60=IFCCARTESIANPOINTLIST2D(((0.,0.),(4000.,0.),(4000.,2000.),(2000.,2000.),(2000.,4000.),(0.,4000.)));
#61=IFCINDEXEDPOLYCURVE(#60,(IFCLINEINDEX((1,2,3,4,5,6,1))),.F.);
#62=IFCCARTESIANPOINT((500.,500.));
#63=IFCCARTESIANPOINT((1500.,500.));
#64=IFCCARTESIANPOINT((1500.,1500.));
#65=IFCCARTESIANPOINT((500.,1500.));
#66=IFCPOLYLINE((#62,#63,#64,#65,#62));
#67=IFCARBITRARYPROFILEDEFWITHVOIDS(.AREA.,'LSlabWithShaft',#61,(#66));
#68=IFCEXTRUDEDAREASOLID(#67,#8,#5,300.);
#69=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#68));
#70=IFCPRODUCTDEFINITIONSHAPE($,$,(#69));
#71=IFCSLAB('0SlabGuid0000000000001',$,'LSlab_L2',$,$,#23,#70,$);

/* 4. IFCROOF on Level_01: IFCFACETEDBREP (unit 1000x1000x1000 mm cube = 1.0 m3) */
#80=IFCCARTESIANPOINT((0.,0.,0.));
#81=IFCCARTESIANPOINT((1000.,0.,0.));
#82=IFCCARTESIANPOINT((1000.,1000.,0.));
#83=IFCCARTESIANPOINT((0.,1000.,0.));
#84=IFCCARTESIANPOINT((0.,0.,1000.));
#85=IFCCARTESIANPOINT((1000.,0.,1000.));
#86=IFCCARTESIANPOINT((1000.,1000.,1000.));
#87=IFCCARTESIANPOINT((0.,1000.,1000.));
#88=IFCPOLYLOOP((#80,#83,#82,#81));
#89=IFCPOLYLOOP((#84,#85,#86,#87));
#90=IFCPOLYLOOP((#80,#81,#85,#84));
#91=IFCPOLYLOOP((#81,#82,#86,#85));
#92=IFCPOLYLOOP((#82,#83,#87,#86));
#93=IFCPOLYLOOP((#83,#80,#84,#87));
#94=IFCFACEOUTERBOUND(#88,.T.);
#95=IFCFACEOUTERBOUND(#89,.T.);
#96=IFCFACEOUTERBOUND(#90,.T.);
#97=IFCFACEOUTERBOUND(#91,.T.);
#98=IFCFACEOUTERBOUND(#92,.T.);
#99=IFCFACEOUTERBOUND(#93,.T.);
#100=IFCFACE((#94));
#101=IFCFACE((#95));
#102=IFCFACE((#96));
#103=IFCFACE((#97));
#104=IFCFACE((#98));
#105=IFCFACE((#99));
#106=IFCCLOSEDSHELL((#100,#101,#102,#103,#104,#105));
#107=IFCFACETEDBREP(#106);
#108=IFCSHAPEREPRESENTATION(#9,'Body','Brep',(#107));
#109=IFCPRODUCTDEFINITIONSHAPE($,$,(#108));
#110=IFCROOF('0RoofGuid0000000000001',$,'BrepCube_L1',$,$,#19,#109,$);

/* 5. IFCDOOR on Level_01 using IFCMAPPEDITEM / IFCREPRESENTATIONMAP + MappingTarget transform (filling opening #45)
      Door type solid: 900x100x2100 mm centered on X/Y, extruded +Z from 0..2100
      MappingTarget shifts local origin by (0, 0, 100) mm with scale 1.0 */
#120=IFCRECTANGLEPROFILEDEF(.AREA.,'DoorLeaf',$,900.,100.);
#121=IFCEXTRUDEDAREASOLID(#120,#8,#5,2100.);
#122=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#121));
#123=IFCREPRESENTATIONMAP(#8,#122);
#124=IFCCARTESIANPOINT((0.,0.,100.));
#125=IFCCARTESIANTRANSFORMATIONOPERATOR3D(#6,#7,#124,1.,#5);
#126=IFCMAPPEDITEM(#123,#125);
#127=IFCSHAPEREPRESENTATION(#9,'Body','MappedRepresentation',(#126));
#128=IFCPRODUCTDEFINITIONSHAPE($,$,(#127));
#129=IFCDOOR('0DoorGuid0000000000001',$,'MappedDoor_L1',$,$,#40,#128,$,2100.,900.,$,$,$);
#130=IFCRELFILLSELEMENT('0FillGuid0000000000001',$,$,$,#45,#129);

/* 6. IFCFURNISHINGELEMENT on Level_02 using IFCTRIANGULATEDFACESET (tetrahedron in mm, scaled & placed at Level_02) */
#140=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(1000.,0.,0.),(0.,1000.,0.),(0.,0.,1000.)));
#141=IFCTRIANGULATEDFACESET(#140,$,.T.,((1,3,2),(1,2,4),(2,3,4),(3,1,4)),$);
#142=IFCSHAPEREPRESENTATION(#9,'Body','Tessellation',(#141));
#143=IFCPRODUCTDEFINITIONSHAPE($,$,(#142));
#144=IFCFURNISHINGELEMENT('0FurnGuid0000000000001',$,'TriSculpture_L2',$,$,#23,#143,$);

/* 7. Clipped wall (IFCBOOLEANCLIPPINGRESULT): 2000x200x4000mm wall clipped by horizontal plane at z=2500mm (keep z<=2500) */
#150=IFCRECTANGLEPROFILEDEF(.AREA.,'ClippedWallRect',$,2000.,200.);
#151=IFCEXTRUDEDAREASOLID(#150,#8,#5,4000.);
#152=IFCCARTESIANPOINT((0.,0.,2500.));
#153=IFCAXIS2PLACEMENT3D(#152,#5,#6);
#154=IFCPLANE(#153);
#155=IFCHALFSPACESOLID(#154,.F.);
#156=IFCBOOLEANCLIPPINGRESULT(.DIFFERENCE.,#151,#155);
#157=IFCSHAPEREPRESENTATION(#9,'Body','Clipping',(#156));
#158=IFCPRODUCTDEFINITIONSHAPE($,$,(#157));
#159=IFCWALL('0ClipGuid0000000000001',$,'ClippedWall_L1',$,$,#19,#158,$);

/* 8. SweptDiskSolid pipe rail + RevolvedAreaSolid arch */
#160=IFCCARTESIANPOINT((0.,0.,1000.));
#161=IFCCARTESIANPOINT((2000.,0.,1000.));
#162=IFCPOLYLINE((#160,#161));
#163=IFCSWEPTDISKSOLID(#162,50.,$,$,$);
#164=IFCSHAPEREPRESENTATION(#9,'Body','AdvancedSweptSolid',(#163));
#165=IFCPRODUCTDEFINITIONSHAPE($,$,(#164));
#166=IFCRAILING('0RailGuid0000000000001',$,'PipeRail_L1',$,$,#19,#165,$);

#170=IFCCARTESIANPOINT((0.,0.,0.));
#171=IFCAXIS1PLACEMENT(#170,#7);
#172=IFCCARTESIANPOINT((1000.,0.));
#173=IFCAXIS2PLACEMENT2D(#172,$);
#174=IFCRECTANGLEPROFILEDEF(.AREA.,'ArchSec',#173,200.,200.);
#175=IFCREVOLVEDAREASOLID(#174,#8,#171,1.57079632679);
#176=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#175));
#177=IFCPRODUCTDEFINITIONSHAPE($,$,(#176));
#178=IFCBEAM('0ArchGuid0000000000001',$,'RevolvedArch_L1',$,$,#19,#177,$);

/* Spatial containment */
#190=IFCRELCONTAINEDINSPATIALSTRUCTURE('0ContGuid0000000000001',$,$,$,(#37,#110,#129,#159,#166,#178),#20);
#191=IFCRELCONTAINEDINSPATIALSTRUCTURE('0ContGuid0000000000002',$,$,$,(#57,#71,#144),#24);
ENDSEC;
END-ISO-10303-21;
"""
        parsed = parse_ifc_step(ifc_text)
        self.assertAlmostEqual(parsed["length_scale_m"], 0.001, places=9)
        self.assertEqual(len(parsed["storeys"]), 2)
        by_name = {el["name"]: el for el in parsed["elements"]}

        # 1. CoreWall_L1 (Rectangle extrusion + nested Site -> Building(90 deg) -> Level_01 -> Wall placement)
        wall = by_name["CoreWall_L1"]
        self.assertEqual(wall["storey"], "Level_01")
        wv, wt = wall["geom"]
        self.assertEqual(len(wt), 12)
        wmin, wmax = _bbox(wv)
        self.assertAlmostEqual(wmin[0], 9.9, places=4)
        self.assertAlmostEqual(wmax[0], 10.1, places=4)
        self.assertAlmostEqual(wmin[1], 20.0, places=4)
        self.assertAlmostEqual(wmax[1], 24.0, places=4)
        self.assertAlmostEqual(wmin[2], 5.0, places=4)
        self.assertAlmostEqual(wmax[2], 8.0, places=4)
        self.assertAlmostEqual(_signed_mesh_volume(wv, wt), 4.0 * 0.2 * 3.0, places=4)
        # Opening metadata from IFCRELVOIDSELEMENT + IFCRELFILLSELEMENT
        self.assertEqual(len(wall["openings"]), 1)
        self.assertEqual(wall["openings"][0]["name"], "WallOpening_01")
        self.assertEqual(wall["openings"][0]["filled_by"], [129])
        self.assertIsNotNone(wall["openings"][0]["bbox"])

        # 2. RoundCol_L2 (Circle extrusion on Level_02 at z=8.5..11.7m, center (9.0, 20.0))
        col = by_name["RoundCol_L2"]
        self.assertEqual(col["storey"], "Level_02")
        cv, ct = col["geom"]
        self.assertEqual(len(ct), 24 * 2 + 22 * 2)  # 48 side + 44 cap tris = 92
        cmin, cmax = _bbox(cv)
        self.assertAlmostEqual(cmin[0], 8.7, places=4)
        self.assertAlmostEqual(cmax[0], 9.3, places=4)
        self.assertAlmostEqual(cmin[1], 19.7, places=4)
        self.assertAlmostEqual(cmax[1], 20.3, places=4)
        self.assertAlmostEqual(cmin[2], 8.5, places=4)
        self.assertAlmostEqual(cmax[2], 11.7, places=4)
        poly_area = 24 * 0.5 * (0.3 ** 2) * math.sin(2.0 * math.pi / 24.0)
        self.assertAlmostEqual(_signed_mesh_volume(cv, ct), poly_area * 3.2, places=4)

        # 3. LSlab_L2 (Non-convex L-shape IFCINDEXEDPOLYCURVE + inner void -> exact net volume 3.3 m3)
        slab = by_name["LSlab_L2"]
        self.assertEqual(slab["storey"], "Level_02")
        sv, st = slab["geom"]
        smin, smax = _bbox(sv)
        self.assertAlmostEqual(smin[2], 8.5, places=4)
        self.assertAlmostEqual(smax[2], 8.8, places=4)
        self.assertAlmostEqual(_signed_mesh_volume(sv, st), 3.3, places=4)

        # 4. BrepCube_L1 (IFCFACETEDBREP -> 12 tris, exact world coords & 1.0 m3 volume)
        roof = by_name["BrepCube_L1"]
        rv, rt = roof["geom"]
        self.assertEqual(len(rt), 12)
        rmin, rmax = _bbox(rv)
        self.assertAlmostEqual(rmin[0], 10.0, places=4)
        self.assertAlmostEqual(rmax[0], 11.0, places=4)
        self.assertAlmostEqual(rmin[1], 20.0, places=4)
        self.assertAlmostEqual(rmax[1], 21.0, places=4)
        self.assertAlmostEqual(rmin[2], 5.0, places=4)
        self.assertAlmostEqual(rmax[2], 6.0, places=4)
        self.assertAlmostEqual(_signed_mesh_volume(rv, rt), 1.0, places=4)

        # 5. MappedDoor_L1 (IFCMAPPEDITEM + MappingTarget +0.1m Z shift inside Wall placement)
        door = by_name["MappedDoor_L1"]
        dv, dt = door["geom"]
        self.assertEqual(len(dt), 12)
        dmin, dmax = _bbox(dv)
        self.assertAlmostEqual(dmin[2], 5.1, places=4)
        self.assertAlmostEqual(dmax[2], 7.2, places=4)
        self.assertAlmostEqual(_signed_mesh_volume(dv, dt), 0.9 * 0.1 * 2.1, places=4)

        # 6. TriSculpture_L2 (IFCTRIANGULATEDFACESET scaled from mm -> m + placed at Level_02)
        furn = by_name["TriSculpture_L2"]
        self.assertEqual(furn["storey"], "Level_02")
        fv, ft = furn["geom"]
        self.assertEqual(len(ft), 4)
        fmin, fmax = _bbox(fv)
        self.assertAlmostEqual(fmin[0], 10.0, places=4)
        self.assertAlmostEqual(fmax[0], 11.0, places=4)
        self.assertAlmostEqual(fmin[1], 20.0, places=4)
        self.assertAlmostEqual(fmax[1], 21.0, places=4)
        self.assertAlmostEqual(fmin[2], 8.5, places=4)
        self.assertAlmostEqual(fmax[2], 9.5, places=4)
        self.assertAlmostEqual(_signed_mesh_volume(fv, ft), 1.0 / 6.0, places=4)

        # 7. ClippedWall_L1 (IFCBOOLEANCLIPPINGRESULT half-space cut at local z=2.5m -> world z <= 7.5m, vol = 1.0 m3)
        cwall = by_name["ClippedWall_L1"]
        cwv, cwt = cwall["geom"]
        cwmin, cwmax = _bbox(cwv)
        self.assertAlmostEqual(cwmin[2], 5.0, places=4)
        self.assertAlmostEqual(cwmax[2], 7.5, places=4)
        self.assertAlmostEqual(_signed_mesh_volume(cwv, cwt), 2.0 * 0.2 * 2.5, places=3)

        # 8. PipeRail_L1 (IFCSWEPTDISKSOLID) & RevolvedArch_L1 (IFCREVOLVEDAREASOLID)
        rail = by_name["PipeRail_L1"]
        self.assertIsNotNone(rail["geom"])
        self.assertGreaterEqual(len(rail["geom"][1]), 48)
        arch = by_name["RevolvedArch_L1"]
        self.assertIsNotNone(arch["geom"])
        self.assertGreaterEqual(len(arch["geom"][1]), 40)

    def test_mirrored_mapped_item_preserves_outward_winding(self):
        ifc_text = """ISO-10303-21;
DATA;
#1=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);
#2=IFCUNITASSIGNMENT((#1));
#3=IFCCARTESIANPOINT((0.,0.,0.));
#4=IFCDIRECTION((0.,0.,1.));
#5=IFCDIRECTION((1.,0.,0.));
#6=IFCDIRECTION((-1.,0.,0.));
#7=IFCDIRECTION((0.,1.,0.));
#8=IFCAXIS2PLACEMENT3D(#3,#4,#5);
#9=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#8,$);
#10=IFCPROJECT('0ProjMirr0000000000001',$,'MirrorTest',$,$,$,$,(#9),#2);
#11=IFCLOCALPLACEMENT($,#8);
#12=IFCRECTANGLEPROFILEDEF(.AREA.,'Box',$,1.,2.);
#13=IFCEXTRUDEDAREASOLID(#12,#8,#4,3.);
#14=IFCSHAPEREPRESENTATION(#9,'Body','SweptSolid',(#13));
#15=IFCREPRESENTATIONMAP(#8,#14);
/* Negative X axis with +Y, +Z -> reflection (det = -1) */
#16=IFCCARTESIANTRANSFORMATIONOPERATOR3D(#6,#7,#3,1.,#4);
#17=IFCMAPPEDITEM(#15,#16);
#18=IFCSHAPEREPRESENTATION(#9,'Body','MappedRepresentation',(#17));
#19=IFCPRODUCTDEFINITIONSHAPE($,$,(#18));
#20=IFCDOOR('0DoorMirr0000000000001',$,'MirroredDoor',$,$,#11,#19,$,3.,1.,$,$,$);
ENDSEC;
"""
        parsed = parse_ifc_step(ifc_text)
        door = parsed["elements"][0]
        dv, dt = door["geom"]
        self.assertEqual(len(dt), 12)
        # Positive volume proves winding was flipped to stay outward under mirror transform!
        self.assertAlmostEqual(_signed_mesh_volume(dv, dt), 6.0, places=4)

    def test_ifc_imperial_units_ngon_brep_arc_polycurve_pnindex_and_rep_priority(self):
        # Imperial FOOT unit (1 ft = 0.3048 m), tilted Gram-Schmidt placement, pentagonal B-rep face,
        # IFCINDEXEDPOLYCURVE with IFCARCINDEX, PnIndex indirection, and 'Axis' vs 'Body' priority!
        ifc_text = """ISO-10303-21;
DATA;
#1=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);
#2=IFCMEASUREWITHUNIT(IFCLENGTHMEASURE(0.3048),#1);
#3=IFCDIMENSIONALEXPONENTS(1,0,0,0,0,0,0);
#4=IFCCONVERSIONBASEDUNIT(#3,.LENGTHUNIT.,'FOOT',#2);
#5=IFCUNITASSIGNMENT((#4));
#6=IFCCARTESIANPOINT((0.,0.,0.));
#7=IFCDIRECTION((0.,0.,1.));
#8=IFCDIRECTION((1.,0.,0.));
#9=IFCAXIS2PLACEMENT3D(#6,#7,#8);
#10=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#9,$);
#11=IFCPROJECT('0ProjImp00000000000001',$,'ImperialTest',$,$,$,$,(#10),#5);
#12=IFCLOCALPLACEMENT($,#9);

/* 1. Wall with BOTH 'Axis' (2D polyline) AND 'Body' (10 ft x 1 ft x 10 ft rectangle extrusion) -> must pick Body! */
#20=IFCCARTESIANPOINT((0.,0.));
#21=IFCCARTESIANPOINT((10.,0.));
#22=IFCPOLYLINE((#20,#21));
#23=IFCSHAPEREPRESENTATION(#10,'Axis','Curve2D',(#22));
#24=IFCRECTANGLEPROFILEDEF(.AREA.,'ImpWall',$,10.,1.);
#25=IFCEXTRUDEDAREASOLID(#24,#9,#7,10.);
#26=IFCSHAPEREPRESENTATION(#10,'Body','SweptSolid',(#25));
#27=IFCPRODUCTDEFINITIONSHAPE($,$,(#23,#26));
#28=IFCWALL('0ImpWall00000000000001',$,'ImperialWall',$,$,#12,#27,$);

/* 2. IFCINDEXEDPOLYCURVE with IFCARCINDEX (semicircle + straight edge: R=2 ft -> area = 0.5*pi*R^2, depth=1 ft) */
#30=IFCCARTESIANPOINTLIST2D(((-2.,0.),(2.,0.),(0.,2.)));
#31=IFCINDEXEDPOLYCURVE(#30,(IFCLINEINDEX((1,2)),IFCARCINDEX((2,3,1))),.F.);
#32=IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,'ArchSlab',#31);
#33=IFCEXTRUDEDAREASOLID(#32,#9,#7,1.);
#34=IFCSHAPEREPRESENTATION(#10,'Body','SweptSolid',(#33));
#35=IFCPRODUCTDEFINITIONSHAPE($,$,(#34));
#36=IFCSLAB('0ArcSlab00000000000001',$,'SemicircleSlab',$,$,#12,#35,$);

/* 3. IFCTRIANGULATEDFACESET with PnIndex indirection (10 ft edge tetrahedron using reversed point list!) */
#40=IFCCARTESIANPOINTLIST3D(((99.,99.,99.),(0.,0.,10.),(0.,10.,0.),(10.,0.,0.),(0.,0.,0.)));
#41=IFCTRIANGULATEDFACESET(#40,$,.T.,((1,3,2),(1,2,4),(2,3,4),(3,1,4)),(5,4,3,2));
#42=IFCSHAPEREPRESENTATION(#10,'Body','Tessellation',(#41));
#43=IFCPRODUCTDEFINITIONSHAPE($,$,(#42));
#44=IFCFURNISHINGELEMENT('0PnFurn000000000000001',$,'PnIndexedTetra',$,$,#12,#43,$);

/* 4. Pentagonal gable prism via IFCFACETEDBREP (5-vertex n-gon gable faces, 2x2 ft base + 1 ft gable peak, 1 ft deep)
      Gable area = 2*2 + 0.5*2*1 = 5 ft^2, depth = 1 ft -> 5 ft^3 */
#50=IFCCARTESIANPOINT((0.,0.,0.));
#51=IFCCARTESIANPOINT((2.,0.,0.));
#52=IFCCARTESIANPOINT((2.,0.,2.));
#53=IFCCARTESIANPOINT((1.,0.,3.));
#54=IFCCARTESIANPOINT((0.,0.,2.));
#55=IFCCARTESIANPOINT((0.,1.,0.));
#56=IFCCARTESIANPOINT((2.,1.,0.));
#57=IFCCARTESIANPOINT((2.,1.,2.));
#58=IFCCARTESIANPOINT((1.,1.,3.));
#59=IFCCARTESIANPOINT((0.,1.,2.));
#60=IFCPOLYLOOP((#50,#51,#52,#53,#54));
#61=IFCPOLYLOOP((#55,#59,#58,#57,#56));
#62=IFCPOLYLOOP((#50,#55,#56,#51));
#63=IFCPOLYLOOP((#51,#56,#57,#52));
#64=IFCPOLYLOOP((#52,#57,#58,#53));
#65=IFCPOLYLOOP((#53,#58,#59,#54));
#66=IFCPOLYLOOP((#54,#59,#55,#50));
#70=IFCFACE((#80)); #80=IFCFACEOUTERBOUND(#60,.T.);
#71=IFCFACE((#81)); #81=IFCFACEOUTERBOUND(#61,.T.);
#72=IFCFACE((#82)); #82=IFCFACEOUTERBOUND(#62,.T.);
#73=IFCFACE((#83)); #83=IFCFACEOUTERBOUND(#63,.T.);
#74=IFCFACE((#84)); #84=IFCFACEOUTERBOUND(#64,.T.);
#75=IFCFACE((#85)); #85=IFCFACEOUTERBOUND(#65,.T.);
#76=IFCFACE((#86)); #86=IFCFACEOUTERBOUND(#66,.T.);
#87=IFCCLOSEDSHELL((#70,#71,#72,#73,#74,#75,#76));
#88=IFCFACETEDBREP(#87);
#89=IFCSHAPEREPRESENTATION(#10,'Body','Brep',(#88));
#90=IFCPRODUCTDEFINITIONSHAPE($,$,(#89));
#91=IFCROOF('0Gable0000000000000001',$,'PentagonalGable',$,$,#12,#90,$);
ENDSEC;
"""
        parsed = parse_ifc_step(ifc_text)
        ft = 0.3048
        self.assertAlmostEqual(parsed["length_scale_m"], ft, places=6)
        by_name = {el["name"]: el for el in parsed["elements"]}

        # 1. Imperial wall volume = 10*1*10 ft^3
        wv, wt = by_name["ImperialWall"]["geom"]
        self.assertEqual(len(wt), 12)
        self.assertAlmostEqual(_signed_mesh_volume(wv, wt), 100.0 * (ft ** 3), places=5)

        # 2. Semicircle IFCARCINDEX slab volume ≈ 0.5*pi*(2^2)*1 ft^3
        sv, st = by_name["SemicircleSlab"]["geom"]
        expected_semi_vol = 0.5 * math.pi * 4.0 * (ft ** 3)
        self.assertAlmostEqual(_signed_mesh_volume(sv, st), expected_semi_vol, delta=expected_semi_vol * 0.02)

        # 3. PnIndexed tetrahedron (10 ft legs -> vol = 1000/6 ft^3)
        pv, pt = by_name["PnIndexedTetra"]["geom"]
        self.assertEqual(len(pt), 4)
        self.assertAlmostEqual(_signed_mesh_volume(pv, pt), (1000.0 / 6.0) * (ft ** 3), places=4)

        # 4. Pentagonal gable B-rep (5 ft^3 -> 2*3 + 5*2 = 16 tris)
        gv, gt = by_name["PentagonalGable"]["geom"]
        self.assertEqual(len(gt), 16)
        self.assertAlmostEqual(_signed_mesh_volume(gv, gt), 5.0 * (ft ** 3), places=5)

    def test_build_ifc43_text_multistorey_placement_roundtrip(self):
        """Verify build_ifc43_text writes storey + element IFCLOCALPLACEMENTs that round-trip to exact world coords."""
        from types import SimpleNamespace
        from angelo_agent import arch_ifc_ops

        class _FakeVec:
            def __init__(self, x, y, z):
                self.x, self.y, self.z = float(x), float(y), float(z)

        class _FakeVert:
            def __init__(self, idx, co):
                self.index = idx
                self.co = _FakeVec(*co)

        class _FakeFace:
            def __init__(self, verts):
                self.verts = verts

        class _FakeBMesh:
            def __init__(self):
                self.verts = []
                self.faces = []

            def from_mesh(self, mesh):
                self.verts = [_FakeVert(i, p) for i, p in enumerate(mesh.vertices)]
                self.faces = [_FakeFace([self.verts[j] for j in tri]) for tri in mesh.polygons]

            def free(self):
                pass

        class _FakeVertList(list):
            def index_update(self):
                for i, v in enumerate(self):
                    v.index = i

        class _FakeBMeshFull(_FakeBMesh):
            def from_mesh(self, mesh):
                self.verts = _FakeVertList(_FakeVert(i, p) for i, p in enumerate(mesh.vertices))
                self.faces = [_FakeFace([self.verts[j] for j in tri]) for tri in mesh.polygons]

        class _FakeBMOps:
            @staticmethod
            def transform(bm, matrix=None, verts=()):
                tx, ty, tz = matrix.translation.x, matrix.translation.y, matrix.translation.z
                for v in verts:
                    v.co = _FakeVec(v.co.x + tx, v.co.y + ty, v.co.z + tz)

            @staticmethod
            def triangulate(bm, faces=()):
                pass

        fake_bmesh = SimpleNamespace(new=_FakeBMeshFull, ops=_FakeBMOps)

        def _make_obj(name, loc, storey, ifc_cls):
            # Unit tetrahedron in local coords, translated to `loc`
            me = SimpleNamespace(
                vertices=[(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.0, 2.0, 0.0), (0.0, 0.0, 2.0)],
                polygons=[(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)],
            )
            props = {"angelo_ifc_class": ifc_cls, "angelo_bim_storey": storey, "angelo_bim_u_value": 0.25, "angelo_bim_fire_rating": "REI_90"}

            class _Obj:
                type = "MESH"
                data = me
                dimensions = _FakeVec(2.0, 2.0, 2.0)
                matrix_world = SimpleNamespace(translation=_FakeVec(*loc))

                def __init__(self, nm):
                    self.name = nm

                def __contains__(self, k):
                    return k in props

                def __getitem__(self, k):
                    return props[k]

                def get(self, k, default=None):
                    return props.get(k, default)

            return _Obj(name)

        o1 = _make_obj("Wall_L1", (1.5, 2.5, 0.0), "Level_01", "IFCWALL")
        o2 = _make_obj("Slab_L2", (3.0, -1.0, 3.6), "Level_02", "IFCSLAB")
        with mock.patch.object(arch_ifc_ops, "bmesh", fake_bmesh):
            ifc_text, meta = arch_ifc_ops.build_ifc43_text(None, [o1, o2], project_name="RoundTripTest")
        self.assertEqual(meta["exported_elements"], 2)
        self.assertEqual(set(meta["storeys"]), {"Level_01", "Level_02"})
        self.assertIn("IFC4X3_ADD2", ifc_text)

        parsed = parse_ifc_step(ifc_text)
        by_name = {el["name"]: el for el in parsed["elements"]}
        self.assertEqual(by_name["Wall_L1"]["storey"], "Level_01")
        self.assertEqual(by_name["Slab_L2"]["storey"], "Level_02")
        self.assertAlmostEqual(by_name["Wall_L1"]["props"]["ThermalTransmittance"], 0.25, places=3)
        self.assertEqual(by_name["Slab_L2"]["props"]["FireRating"], "REI_90")

        v1, t1 = by_name["Wall_L1"]["geom"]
        v2, t2 = by_name["Slab_L2"]["geom"]
        self.assertEqual(_bbox(v1), ((1.5, 2.5, 0.0), (3.5, 4.5, 2.0)))
        self.assertEqual(_bbox(v2), ((3.0, -1.0, 3.6), (5.0, 1.0, 5.6)))
        self.assertAlmostEqual(_signed_mesh_volume(v1, t1), 8.0 / 6.0, places=4)
        self.assertAlmostEqual(_signed_mesh_volume(v2, t2), 8.0 / 6.0, places=4)


if __name__ == "__main__":
    unittest.main()
