# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for pure-Python GIS / GeoPackage (.gpkg, .geojson, .kml, .gpx) reading & site extraction."""

import suite_isolation  # noqa: F401
import angelo_guard_twin  # noqa: E402

import json
import os
import sqlite3
import struct
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_schema_types,
    arch_bim_spec,
    attachment_file,
    context_folder,
    gis_geopackage as gis,
    references,
)


def _wkb_point(x, y, z=None, *, endian="<", iso_z=True):
    bo = 1 if endian == "<" else 0
    if z is None:
        return struct.pack(endian + "BIdd", bo, 1, x, y)
    code = 1001 if iso_z else (1 | 0x80000000)
    return struct.pack(endian + "BIddd", bo, code, x, y, z)


def _wkb_linestring(pts, *, endian="<"):
    bo = 1 if endian == "<" else 0
    out = [struct.pack(endian + "BII", bo, 2, len(pts))]
    for x, y in pts:
        out.append(struct.pack(endian + "dd", x, y))
    return b"".join(out)


def _wkb_polygon(rings, *, endian="<", z=None, ewkb_srid=None):
    bo = 1 if endian == "<" else 0
    code = 3
    if z is not None:
        code = 1003 if ewkb_srid is None else (3 | 0x80000000)
    if ewkb_srid is not None:
        code |= 0x20000000
    parts = [struct.pack(endian + "BI", bo, code)]
    if ewkb_srid is not None:
        parts.append(struct.pack(endian + "I", ewkb_srid))
    parts.append(struct.pack(endian + "I", len(rings)))
    for ring in rings:
        parts.append(struct.pack(endian + "I", len(ring)))
        for pt in ring:
            if z is not None:
                parts.append(struct.pack(endian + "ddd", pt[0], pt[1], z))
            else:
                parts.append(struct.pack(endian + "dd", pt[0], pt[1]))
    return b"".join(parts)


def _wkb_multipolygon(polys, *, endian="<"):
    bo = 1 if endian == "<" else 0
    parts = [struct.pack(endian + "BII", bo, 6, len(polys))]
    for rings in polys:
        parts.append(_wkb_polygon(rings, endian=endian))
    return b"".join(parts)


def _gpb(wkb, srid=4326, *, envelope=None, endian="<", empty=False):
    flags = (1 if endian == "<" else 0)
    if envelope is not None:
        flags |= (1 << 1)
    if empty:
        flags |= (1 << 4)
    hdr = struct.pack(endian + "2sBBi", b"GP", 0, flags, srid)
    env = struct.pack(endian + "4d", *envelope) if envelope is not None else b""
    return hdr + env + (b"" if empty else wkb)


def _make_sample_gpkg(path, *, projected=False):
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE gpkg_spatial_ref_sys (
            srs_name TEXT NOT NULL,
            srs_id INTEGER NOT NULL PRIMARY KEY,
            organization TEXT NOT NULL,
            organization_coordsys_id INTEGER NOT NULL,
            definition TEXT NOT NULL,
            description TEXT
        );
        CREATE TABLE gpkg_contents (
            table_name TEXT NOT NULL PRIMARY KEY,
            data_type TEXT NOT NULL,
            identifier TEXT,
            description TEXT,
            last_change DATETIME,
            min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
            srs_id INTEGER
        );
        CREATE TABLE gpkg_geometry_columns (
            table_name TEXT NOT NULL,
            column_name TEXT NOT NULL,
            geometry_type_name TEXT NOT NULL,
            srs_id INTEGER NOT NULL,
            z TINYINT NOT NULL,
            m TINYINT NOT NULL
        );
    """)
    if projected:
        srid = 32631
        wkt = 'PROJCS["WGS 84 / UTM zone 31N",UNIT["metre",1.0]]'
        conn.execute(
            "INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)",
            ("UTM 31N", srid, "EPSG", srid, wkt, "Projected metric"),
        )
        # 20m x 10m building at 450000, 5400000
        ring1 = [(450000.0, 5400000.0), (450020.0, 5400000.0), (450020.0, 5400010.0),
                 (450000.0, 5400010.0), (450000.0, 5400000.0)]
        ring2 = [(450030.0, 5400000.0), (450045.0, 5400000.0), (450045.0, 5400015.0),
                 (450030.0, 5400015.0), (450030.0, 5400000.0)]
        road = [(450000.0, 5399990.0), (450050.0, 5399990.0)]
        landmark = (450025.0, 5400005.0)
        bounds = (450000.0, 5399990.0, 450050.0, 5400015.0)
    else:
        srid = 4326
        wkt = 'GEOGCS["WGS 84",UNIT["degree",0.0174532925199433]]'
        conn.execute(
            "INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)",
            ("WGS 84", srid, "EPSG", srid, wkt, "Geographic"),
        )
        ring1 = [(2.3500, 48.8500), (2.3503, 48.8500), (2.3503, 48.8502),
                 (2.3500, 48.8502), (2.3500, 48.8500)]
        ring2 = [(2.3505, 48.8500), (2.3507, 48.8500), (2.3507, 48.8502),
                 (2.3505, 48.8502), (2.3505, 48.8500)]
        road = [(2.3498, 48.8499), (2.3510, 48.8499)]
        landmark = (2.3504, 48.8501)
        bounds = (2.3498, 48.8499, 2.3510, 48.8502)

    conn.execute("CREATE TABLE buildings (fid INTEGER PRIMARY KEY, geom BLOB, name TEXT, height REAL, levels INTEGER)")
    conn.execute("CREATE TABLE roads (fid INTEGER PRIMARY KEY, geom BLOB, name TEXT, width REAL)")
    conn.execute("CREATE TABLE landmarks (fid INTEGER PRIMARY KEY, geom BLOB, name TEXT, era TEXT)")
    conn.execute("CREATE TABLE census_1850 (id INTEGER PRIMARY KEY, district TEXT, households INTEGER)")
    conn.execute("CREATE VIEW secret_view AS SELECT name FROM buildings")

    conn.execute(
        "INSERT INTO gpkg_contents VALUES ('buildings','features','Historical Buildings','1850 footprints',NULL,?,?,?,?,?)",
        (*bounds, srid),
    )
    conn.execute(
        "INSERT INTO gpkg_contents VALUES ('roads','features','Streets','Cobblestone streets',NULL,?,?,?,?,?)",
        (*bounds, srid),
    )
    conn.execute(
        "INSERT INTO gpkg_contents VALUES ('landmarks','features','Landmarks','Monuments',NULL,?,?,?,?,?)",
        (*bounds, srid),
    )
    conn.execute(
        "INSERT INTO gpkg_contents VALUES ('census_1850','attributes','1850 Census','Attribute table',NULL,NULL,NULL,NULL,NULL,NULL)"
    )

    conn.execute("INSERT INTO gpkg_geometry_columns VALUES ('buildings','geom','MULTIPOLYGON',?,1,0)", (srid,))
    conn.execute("INSERT INTO gpkg_geometry_columns VALUES ('roads','geom','LINESTRING',?,0,0)", (srid,))
    conn.execute("INSERT INTO gpkg_geometry_columns VALUES ('landmarks','geom','POINT',?,1,0)", (srid,))

    # Building 1: ISO PolygonZ with GPB envelope (little-endian)
    b1 = _gpb(_wkb_polygon([ring1], z=2.5), srid=srid, envelope=(bounds[0], bounds[2], bounds[1], bounds[3]))
    # Building 2: MultiPolygon (big-endian WKB + big-endian GPB) using levels -> 4 * 3.2 = 12.8m
    b2 = _gpb(_wkb_multipolygon([[ring2]], endian=">"), srid=srid, endian=">")
    # Building 3: Empty geometry row (must be skipped safely)
    b3 = _gpb(b"", srid=srid, empty=True)
    # Building 4: PostGIS EWKB with SRID + Z
    b4 = _gpb(_wkb_polygon([ring1], z=1.0, ewkb_srid=srid), srid=srid)
    conn.execute("INSERT INTO buildings VALUES (1, ?, 'Town Hall', 18.5, NULL)", (b1,))
    conn.execute("INSERT INTO buildings VALUES (2, ?, 'Guild House', NULL, 4)", (b2,))
    conn.execute("INSERT INTO buildings VALUES (3, ?, 'Ruined Lot', 8.0, NULL)", (b3,))
    conn.execute("INSERT INTO buildings VALUES (4, ?, 'Chapel', 22.0, NULL)", (b4,))

    conn.execute("INSERT INTO roads VALUES (1, ?, 'Rue Royale', 8.5)", (_gpb(_wkb_linestring(road), srid=srid),))
    conn.execute("INSERT INTO landmarks VALUES (1, ?, 'Old Fountain', '1790')", (_gpb(_wkb_point(*landmark, z=3.0), srid=srid),))
    conn.execute("INSERT INTO census_1850 VALUES (1, 'Old Quarter', 412)")
    conn.commit()
    conn.close()


class GisGeoPackageTests(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.strict_for(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_geopackage_geographic_inspect_and_extract(self):
        gpkg = self.root / "paris_1850.gpkg"
        _make_sample_gpkg(gpkg, projected=False)

        summary = gis.inspect_gis_path(gpkg)
        self.assertEqual(summary["format"], "geopackage")
        layer_names = [l["name"] for l in summary["layers"]]
        self.assertEqual(layer_names, ["buildings", "roads", "landmarks", "census_1850"])
        self.assertNotIn("secret_view", layer_names)
        self.assertEqual(summary["layers"][0]["crs"], "EPSG:4326")
        self.assertTrue(summary["layers"][0]["is_geographic"])

        site = gis.extract_site_geometry(gpkg)
        self.assertEqual(site["format"], "geopackage")
        self.assertEqual(site["srid"], 4326)
        self.assertEqual(len(site["buildings"]), 3)  # empty geom skipped
        heights = {b["name"]: b["height_m"] for b in site["buildings"]}
        self.assertAlmostEqual(heights["Town Hall"], 18.5)
        self.assertAlmostEqual(heights["Guild House"], 12.8)
        self.assertAlmostEqual(heights["Chapel"], 22.0)
        self.assertEqual(len(site["roads"]), 1)
        self.assertAlmostEqual(site["roads"][0]["width_m"], 8.5)
        self.assertEqual(len(site["points"]), 1)
        self.assertAlmostEqual(site["points"][0]["pos"][2], 3.0)

        # Layer filter returns only the requested layer
        only_roads = gis.extract_site_geometry(gpkg, layer="roads")
        self.assertEqual(len(only_roads["buildings"]), 0)
        self.assertEqual(len(only_roads["roads"]), 1)

    def test_geopackage_projected_utm_preserves_exact_meters_and_local_origin(self):
        gpkg = self.root / "utm_city.gpkg"
        _make_sample_gpkg(gpkg, projected=True)

        site = gis.extract_site_geometry(gpkg, layer="buildings")
        self.assertFalse(site["is_geographic"])
        self.assertEqual(site["srid"], 32631)
        self.assertEqual(site["crs"], "EPSG:32631")
        # Local origin centered near 450022.5, 5400007.5 so Blender vertices stay near (0, 0)
        self.assertGreater(site["origin"][0], 449000.0)
        town_hall = next(b for b in site["buildings"] if b["name"] == "Town Hall")
        xs = [pt[0] for pt in town_hall["ring"]]
        ys = [pt[1] for pt in town_hall["ring"]]
        self.assertAlmostEqual(max(xs) - min(xs), 20.0, places=3)
        self.assertAlmostEqual(max(ys) - min(ys), 10.0, places=3)
        self.assertLess(abs(xs[0]), 100.0)
        self.assertAlmostEqual(town_hall["base_z_m"], 2.5, places=3)

    def test_security_refusals_symlink_sql_injection_corrupt_and_xxe(self):
        gpkg = self.root / "real.gpkg"
        _make_sample_gpkg(gpkg)

        # SQL injection attempt in layer name -> cleanly refused as unknown layer
        with self.assertRaisesRegex(gis.GISError, "not found"):
            gis.inspect_gis_path(gpkg, layer="buildings; DROP TABLE buildings; --")

        # Symlink refused
        link = self.root / "link.gpkg"
        os.symlink(gpkg, link)
        with self.assertRaisesRegex(gis.GISError, "symlink"):
            gis.inspect_gis_path(link)

        # Fake non-SQLite .gpkg refused
        fake = self.root / "fake.gpkg"
        fake.write_bytes(b"NOT A SQLITE DATABASE")
        with self.assertRaisesRegex(gis.GISError, "SQLite GeoPackage"):
            gis.inspect_gis_path(fake)

        # XXE DOCTYPE/ENTITY in KML refused
        evil_kml = self.root / "evil.kml"
        evil_kml.write_text('<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><kml/>', encoding="utf-8")
        with self.assertRaisesRegex(gis.GISError, "DOCTYPE"):
            gis.inspect_gis_path(evil_kml)

    def test_geojson_kml_and_gpx_readers(self):
        gj = self.root / "site.geojson"
        gj.write_text(json.dumps({
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"name": "Block A", "building:levels": 3},
                 "geometry": {"type": "MultiPolygon", "coordinates": [[[[0.0, 0.0], [0.0002, 0.0], [0.0002, 0.0002], [0.0, 0.0002], [0.0, 0.0]]]]}},
                {"type": "Feature", "properties": {"name": "Canal", "width": 10},
                 "geometry": {"type": "LineString", "coordinates": [[0.0, 0.0], [0.0005, 0.0]]}},
            ],
        }), encoding="utf-8")
        gj_site = gis.extract_site_geometry(gj)
        self.assertEqual(len(gj_site["buildings"]), 1)
        self.assertAlmostEqual(gj_site["buildings"][0]["height_m"], 9.6)
        self.assertEqual(len(gj_site["roads"]), 1)
        self.assertAlmostEqual(gj_site["roads"][0]["width_m"], 10.0)

        kml = self.root / "old_map.kml"
        kml.write_text("""<?xml version="1.0" encoding="UTF-8"?>
        <kml xmlns="http://www.opengis.net/kml/2.2"><Document>
          <Folder><name>Walls</name>
            <Placemark>
              <name>Keep</name>
              <ExtendedData><Data name="height"><value>24</value></Data></ExtendedData>
              <Polygon><outerBoundaryIs><LinearRing>
                <coordinates>10.0,50.0,0 10.0002,50.0,0 10.0002,50.0002,0 10.0,50.0002,0 10.0,50.0,0</coordinates>
              </LinearRing></outerBoundaryIs></Polygon>
            </Placemark>
          </Folder>
        </Document></kml>""", encoding="utf-8")
        kml_site = gis.extract_site_geometry(kml)
        self.assertEqual(kml_site["format"], "kml")
        self.assertEqual(len(kml_site["buildings"]), 1)
        self.assertEqual(kml_site["buildings"][0]["name"], "Keep")
        self.assertAlmostEqual(kml_site["buildings"][0]["height_m"], 24.0)

        gpx = self.root / "survey.gpx"
        gpx.write_text("""<?xml version="1.0" encoding="UTF-8"?>
        <gpx version="1.1"><wpt lat="48.85" lon="2.35"><ele>35</ele><name>Gate</name></wpt>
          <trk><name>WallTrace</name><trkseg>
            <trkpt lat="48.85" lon="2.35"/><trkpt lat="48.851" lon="2.351"/>
          </trkseg></trk>
        </gpx>""", encoding="utf-8")
        gpx_site = gis.extract_site_geometry(gpx)
        self.assertEqual(gpx_site["format"], "gpx")
        self.assertEqual(len(gpx_site["points"]), 1)
        self.assertEqual(len(gpx_site["roads"]), 1)

    def test_chat_reference_and_context_folder_read_geopackage(self):
        gpkg = self.root / "historic.gpkg"
        _make_sample_gpkg(gpkg, projected=True)

        # 1. Chat reference attachment (ReferenceStore)
        state = self.root / "state"
        state.mkdir()
        store = references.ReferenceStore(state, str(uuid.uuid4()))
        snaps = store.import_images([gpkg])
        self.assertEqual(snaps[0]["kind"], "gis")
        read_res = store.read(snaps[0], start=0, length=32000, block=True)
        parsed = json.loads(read_res["text"])
        self.assertEqual(parsed["format"], "geopackage")
        self.assertEqual(parsed["layer_count"], 4)
        self.assertIn(".gpkg", attachment_file.TEXT_SUFFIXES)

        # Invalid .gpkg rejected on attach
        bogus = self.root / "bogus.gpkg"
        bogus.write_bytes(b"hello")
        with self.assertRaisesRegex(ValueError, "GeoPackage"):
            store.import_images([bogus])

        # 2. Attached Context Folder READ on .gpkg (in-memory deserialize via ReadOnlyFolder)
        folder = self.root / "qgis_project"
        folder.mkdir()
        proj_gpkg = folder / "city.gpkg"
        _make_sample_gpkg(proj_gpkg, projected=False)
        ws = context_folder.ReadOnlyFolder(folder)
        out = context_folder.run(ws, {"action": "READ", "path": "city.gpkg", "start": 0, "length": 16384}, lambda *a: {})
        self.assertEqual(out["gis_format"], "geopackage")
        self.assertTrue(out["untrusted"])
        self.assertIn("Town Hall", out["text"])
        self.assertIn("EPSG:4326", out["text"])
        for suffix in (".geojson", ".kml", ".gpx"):
            self.assertIn(suffix, context_folder.TEXT_SUFFIXES)

    def test_arch_site_context_schema_accepts_gis_ops(self):
        self.assertIn("IMPORT_GIS_SITE", arch_bim_spec.SITE_OPS)
        self.assertIn("INSPECT_GIS_FILE", arch_bim_spec.SITE_OPS)
        self.assertIn("IMPORT_GEOJSON_SITE", arch_bim_spec.SITE_OPS)
        schema = arch_bim_spec.ARCH_SITE_CONTEXT_SCHEMA
        for op in (
            {"operation": "INSPECT_GIS_FILE", "gis_path": "maps/city.gpkg", "layer": "buildings"},
            {"operation": "IMPORT_GIS_SITE", "gis_path": "maps/city.gpkg", "height_field": "height", "include_roads": True,
             "offset": 2048, "max_features": 16384, "bbox": [2.34, 48.84, 2.36, 48.86], "origin": [2.35, 48.85]},
            {"operation": "IMPORT_GIS_SITE", "reference": str(uuid.uuid4()), "layer": "buildings"},
            {"operation": "IMPORT_GIS_SITE", "context_folder": "qgis", "context_path": "maps/city.gpkg"},
        ):
            checked = action_schema_types._validate(op, schema, "arch_site_context")
            self.assertEqual(checked["operation"], op["operation"])

    def test_gdal_wkt1_and_wkt2_projected_units_ignore_nested_geogcs_degree(self):
        # Verbatim GDAL/QGIS WKT1: nested GEOGCS carries UNIT["degree", 0.0174532925199433] BEFORE outer UNIT["metre",1].
        wkt1_utm = (
            'PROJCS["WGS 84 / UTM zone 31N",'
            'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
            'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]]],'
            'PROJECTION["Transverse_Mercator"],PARAMETER["latitude_of_origin",0],'
            'UNIT["metre",1,AUTHORITY["EPSG","9001"]],AUTHORITY["EPSG","32631"]]'
        )
        crs1 = gis._crs_metadata(32631, "EPSG", 32631, "WGS 84 / UTM zone 31N", wkt1_utm)
        self.assertFalse(crs1["is_geographic"])
        self.assertAlmostEqual(crs1["unit_scale_m"], 1.0, places=6)

        # WKT2 US survey foot inside AXIS/LENGTHUNIT with nested BASEGEOGCRS ANGLEUNIT["degree", ...]
        wkt2_ft = (
            'PROJCRS["NAD83 / New York Long Island (ftUS)",'
            'BASEGEOGCRS["NAD83",DATUM["North American Datum 1983",ELLIPSOID["GRS 1980",6378137,298.257222101]],'
            'CS[ellipsoidal,2],AXIS["lat",north],AXIS["lon",east],ANGLEUNIT["degree",0.0174532925199433]],'
            'CONVERSION["SPCS83"],CS[Cartesian,2],'
            'AXIS["easting (X)",east,ORDER[1],LENGTHUNIT["US survey foot",0.3048006096012192]],'
            'AXIS["northing (Y)",north,ORDER[2],LENGTHUNIT["US survey foot",0.3048006096012192]],'
            'ID["EPSG",2263]]'
        )
        crs2 = gis._crs_metadata(2263, "EPSG", 2263, "NAD83 / NY Long Island", wkt2_ft)
        self.assertFalse(crs2["is_geographic"])
        self.assertAlmostEqual(crs2["unit_scale_m"], 0.3048006096012192, places=6)

        # Verify actual GeoPackage built with real GDAL WKT1 produces 20m x 10m (NOT 0.35m x 0.17m!)
        gpkg = self.root / "real_gdal_wkt1.gpkg"
        _make_sample_gpkg(gpkg, projected=True)
        conn = sqlite3.connect(str(gpkg))
        conn.execute("UPDATE gpkg_spatial_ref_sys SET definition = ? WHERE srs_id = 32631", (wkt1_utm,))
        conn.commit()
        conn.close()
        site = gis.extract_site_geometry(gpkg, layer="buildings")
        town_hall = next(b for b in site["buildings"] if b["name"] == "Town Hall")
        xs = [pt[0] for pt in town_hall["ring"]]
        ys = [pt[1] for pt in town_hall["ring"]]
        self.assertAlmostEqual(max(xs) - min(xs), 20.0, places=3)
        self.assertAlmostEqual(max(ys) - min(ys), 10.0, places=3)

    def test_web_mercator_3857_applies_cos_lat_and_unknown_planar_avoids_deg_scaling(self):
        # Paris (~48.85°N): EPSG:3857 y ≈ 6,249,400 m; cos(48.85°) ≈ 0.658.
        # A 100 m Web Mercator span equals ~65.8 m on the ground, NOT 100 m!
        crs_3857 = gis._crs_metadata(3857, "EPSG", 3857, "WGS 84 / Pseudo-Mercator", 'PROJCS["WGS 84 / Pseudo-Mercator",UNIT["metre",1]]')
        self.assertTrue(crs_3857["is_web_mercator"])
        origin = (261600.0, 6249400.0)
        p0 = gis._project_pt((261600.0, 6249400.0, 12.0), origin, crs_3857)
        p1 = gis._project_pt((261700.0, 6249500.0, 12.0), origin, crs_3857)
        self.assertAlmostEqual(p1[0] - p0[0], 65.8, delta=0.5)
        self.assertAlmostEqual(p1[1] - p0[1], 65.8, delta=0.5)
        self.assertAlmostEqual(p1[2], 12.0, places=3)

        # 1. GPB header SRID fallback recovers EPSG:32631 even when gpkg_contents.srs_id = 0
        gpkg = self.root / "gpb_srid_fallback.gpkg"
        _make_sample_gpkg(gpkg, projected=True)
        conn = sqlite3.connect(str(gpkg))
        conn.execute("DELETE FROM gpkg_spatial_ref_sys")
        conn.execute("UPDATE gpkg_contents SET srs_id = 0")
        conn.execute("UPDATE gpkg_geometry_columns SET srs_id = 0")
        conn.commit()
        conn.close()
        site_fb = gis.extract_site_geometry(gpkg, layer="buildings")
        self.assertEqual(site_fb["srid"], 32631)
        self.assertIsNone(site_fb.get("crs_assumed"))

        # 2. Truly unknown CRS (srid=0 everywhere including GPB header) with planar coords > 180
        # must be assumed planar meters, not degrees * 111320.
        gpkg_unk = self.root / "unknown_planar.gpkg"
        _make_sample_gpkg(gpkg_unk, projected=True)
        ring = [(450000.0, 5400000.0), (450020.0, 5400000.0), (450020.0, 5400010.0),
                (450000.0, 5400010.0), (450000.0, 5400000.0)]
        conn = sqlite3.connect(str(gpkg_unk))
        conn.execute("DELETE FROM gpkg_spatial_ref_sys")
        conn.execute("UPDATE gpkg_contents SET srs_id = 0")
        conn.execute("UPDATE gpkg_geometry_columns SET srs_id = 0")
        conn.execute("DELETE FROM buildings")
        conn.execute("INSERT INTO buildings VALUES (1, ?, 'Town Hall', 18.5, NULL)", (_gpb(_wkb_polygon([ring]), srid=0),))
        conn.commit()
        conn.close()
        site = gis.extract_site_geometry(gpkg_unk, layer="buildings")
        self.assertEqual(site.get("crs_assumed"), "planar_meters")
        th = next(b for b in site["buildings"] if b["name"] == "Town Hall")
        xs = [pt[0] for pt in th["ring"]]
        self.assertAlmostEqual(max(xs) - min(xs), 20.0, places=3)

    def test_courtyard_holes_iso_curves_and_multi_crs_refusal(self):
        # 1. Polygon with courtyard hole preserved
        gj = self.root / "courtyard.geojson"
        gj.write_text(json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"name": "Palazzo", "height": 16},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [[0.0, 0.0], [0.0004, 0.0], [0.0004, 0.0004], [0.0, 0.0004], [0.0, 0.0]],
                        [[0.0001, 0.0001], [0.0003, 0.0001], [0.0003, 0.0003], [0.0001, 0.0003], [0.0001, 0.0001]],
                    ],
                },
            }],
        }), encoding="utf-8")
        site = gis.extract_site_geometry(gj)
        self.assertEqual(len(site["buildings"]), 1)
        self.assertEqual(len(site["buildings"][0]["holes"]), 1)
        self.assertEqual(site["holes_count"], 1)

        # 2. ISO CircularString (WKB code 8) reported in skipped_by_type
        gpkg = self.root / "curved_and_mixed.gpkg"
        _make_sample_gpkg(gpkg, projected=True)
        circ_wkb = struct.pack("<BII", 1, 8, 3) + struct.pack("<6d", 0, 0, 1, 1, 2, 0)
        conn = sqlite3.connect(str(gpkg))
        conn.execute("INSERT INTO buildings VALUES (99, ?, 'Curved Pavilion', 10.0, NULL)", (_gpb(circ_wkb, srid=32631),))
        conn.commit()
        conn.close()
        site_c = gis.extract_site_geometry(gpkg, layer="buildings")
        self.assertEqual(site_c["skipped_by_type"].get("CircularString"), 1)

        # 3. Mixed CRS layers refused unless layer is specified
        conn = sqlite3.connect(str(gpkg))
        conn.execute(
            "INSERT INTO gpkg_spatial_ref_sys VALUES ('WGS 84', 4326, 'EPSG', 4326, 'GEOGCS[\"WGS 84\"]', 'Geo')"
        )
        conn.execute("UPDATE gpkg_contents SET srs_id = 4326 WHERE table_name = 'roads'")
        conn.execute("UPDATE gpkg_geometry_columns SET srs_id = 4326 WHERE table_name = 'roads'")
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(gis.GISError, "incompatible coordinate systems"):
            gis.extract_site_geometry(gpkg)
        # Selecting a single layer succeeds
        only_b = gis.extract_site_geometry(gpkg, layer="buildings")
        self.assertEqual(len(only_b["buildings"]), 3)

    def test_xml_xxe_utf16_and_late_offset_doctype_refused(self):
        # UTF-16 encoded DOCTYPE
        utf16_kml = self.root / "utf16_xxe.kml"
        utf16_kml.write_bytes('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE foo [<!ENTITY x "y">]><kml/>'.encode("utf-16"))
        with self.assertRaisesRegex(gis.GISError, "DOCTYPE"):
            gis.inspect_gis_path(utf16_kml)

        # Late-offset (> 64 KiB comment before DOCTYPE)
        late_kml = self.root / "late_xxe.kml"
        padding = "<!-- " + ("A" * 70000) + " -->"
        late_kml.write_text(f'<?xml version="1.0" encoding="UTF-8"?>{padding}<!DOCTYPE foo [<!ENTITY x "y">]><kml/>', encoding="utf-8")
        with self.assertRaisesRegex(gis.GISError, "DOCTYPE"):
            gis.inspect_gis_path(late_kml)

    def test_pagination_bbox_fair_share_and_always_valid_bounded_json(self):
        gpkg = self.root / "paged.gpkg"
        _make_sample_gpkg(gpkg, projected=True)
        conn = sqlite3.connect(str(gpkg))
        for fid in range(10, 110):
            x0 = 450000.0 + (fid - 10) * 15.0
            ring = [(x0, 5400000.0), (x0 + 10.0, 5400000.0), (x0 + 10.0, 5400010.0), (x0, 5400010.0), (x0, 5400000.0)]
            conn.execute("INSERT INTO buildings VALUES (?, ?, ?, 15.0, NULL)", (fid, _gpb(_wkb_polygon([ring]), srid=32631), f"東京ビル_{fid}"))
        conn.commit()
        conn.close()

        # Fair-share multi-layer sampling: roads/landmarks NOT starved by 104 buildings when max_features=12
        fair = gis.inspect_gis_path(gpkg, max_features=12)
        layers_in_sample = {f["layer"] for f in fair["features"]}
        self.assertIn("buildings", layers_in_sample)
        self.assertIn("roads", layers_in_sample)
        self.assertTrue(fair["truncated"])

        # Lossless single-layer pagination
        p1 = gis.inspect_gis_path(gpkg, layer="buildings", max_features=40, offset=0)
        self.assertEqual(p1["returned_features"], 40)
        self.assertTrue(p1["truncated"])
        self.assertEqual(p1["next_offset"], 40)
        p2 = gis.inspect_gis_path(gpkg, layer="buildings", max_features=80, offset=40)
        self.assertEqual(p1["returned_features"] + p2["returned_features"], p1["total_features"])
        self.assertFalse(p2["truncated"])
        self.assertIsNone(p2["next_offset"])

        # BBox spatial filter
        bb = gis.extract_site_geometry(gpkg, layer="buildings", bbox=[450000.0, 5400000.0, 450060.0, 5400020.0])
        self.assertGreater(len(bb["buildings"]), 0)
        self.assertLess(len(bb["buildings"]), 20)

        # Always-valid JSON under tight max_chars cap (never truncated mid-token)
        bounded = gis.extract_reference_text(gpkg, max_features=100, max_chars=2400)
        self.assertLessEqual(len(bounded), 2400)
        parsed = json.loads(bounded)
        self.assertEqual(parsed["format"], "geopackage")
        self.assertTrue(parsed["truncated"])

    def test_text_gis_attached_as_gis_kind_and_utf8_safe_context_folder_paging(self):
        gj = self.root / "tokyo.geojson"
        gj.write_text(json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"name": "東京タワー・渋谷ビル"},
                "geometry": {"type": "Point", "coordinates": [139.7454, 35.6586]},
            }],
        }, ensure_ascii=False), encoding="utf-8")

        state = self.root / "state2"
        state.mkdir()
        store = references.ReferenceStore(state, str(uuid.uuid4()))
        snaps = store.import_images([gj])
        self.assertEqual(snaps[0]["kind"], "gis")

        # Context folder paged READ slices multi-byte UTF-8 cleanly without losing characters
        folder = self.root / "gis_ctx"
        folder.mkdir()
        (folder / "tokyo.geojson").write_text(gj.read_text(encoding="utf-8"), encoding="utf-8")
        ws = context_folder.ReadOnlyFolder(folder)
        pieces = []
        start = 0
        while True:
            page = context_folder.run(ws, {"action": "READ", "path": "tokyo.geojson", "start": start, "length": 31}, lambda *a: {})
            self.assertEqual(page["gis_format"], "geojson")
            pieces.append(page["text"])
            if "next_start" not in page:
                break
            start = page["next_start"]
        reassembled = json.loads("".join(pieces))
        self.assertEqual(reassembled["features"][0]["properties"]["name"], "東京タワー・渋谷ビル")

    def test_v300_path_guard_forbids_symlinks_before_resolve(self):
        from angelo_agent import v300_path_guard
        from angelo_agent.refusal_codes import RefusalError

        real_file = self.root / "site.geojson"
        real_file.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
        link_file = self.root / "link.geojson"
        os.symlink(real_file, link_file)
        with self.assertRaises(RefusalError):
            v300_path_guard.require_read_path(str(link_file), forbid_symlinks=True)

    def test_import_gis_site_refuses_missing_source_and_sha256_mismatch(self):
        import types
        from unittest import mock
        from angelo_agent.refusal_codes import RefusalError

        fake_bmesh = types.ModuleType("bmesh")
        fake_bpy = types.ModuleType("bpy")
        fake_mathutils = types.ModuleType("mathutils")
        fake_mathutils.Matrix = object
        fake_mathutils.Vector = tuple
        fake_np = types.ModuleType("numpy")

        with mock.patch.dict(sys.modules, {
            "bmesh": fake_bmesh, "bpy": fake_bpy, "mathutils": fake_mathutils, "numpy": fake_np,
        }):
            sys.modules.pop("angelo_agent.arch_drawing_site_ops", None)
            from angelo_agent import arch_drawing_site_ops as ops
            try:
                # Missing path MUST refuse cleanly instead of generating synthetic procedural blocks
                with self.assertRaises(RefusalError) as ctx:
                    ops.materialize_arch_site_context(None, {"operation": "IMPORT_GIS_SITE"})
                self.assertEqual(ctx.exception.code, "VALIDATION")

                # SHA-256 mismatch between stage and commit MUST refuse with STALE_CONTEXT
                gj = self.root / "stable.geojson"
                gj.write_text(json.dumps({
                    "type": "FeatureCollection",
                    "features": [{"type": "Feature", "properties": {"height": 10}, "geometry": {
                        "type": "Polygon", "coordinates": [[[0, 0], [0.0001, 0], [0.0001, 0.0001], [0, 0.0001], [0, 0]]]
                    }}],
                }), encoding="utf-8")
                with self.assertRaises(RefusalError) as ctx2:
                    ops._extract_gis_for_op({
                        "operation": "IMPORT_GIS_SITE",
                        "gis_path": str(gj),
                        "_source_sha256": "0" * 64,
                    })
                self.assertEqual(ctx2.exception.code, "STALE_CONTEXT")
            finally:
                sys.modules.pop("angelo_agent.arch_drawing_site_ops", None)


if __name__ == "__main__":
    unittest.main()
