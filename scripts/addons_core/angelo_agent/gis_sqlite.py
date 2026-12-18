# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hardened read-only SQLite GeoPackage (.gpkg) reader (split from ``gis_geopackage``)."""

import math
import sqlite3
import time
from pathlib import Path

from .gis_crs import (
    GISError,
    MAX_FEATURES_SITE,
    MAX_LAYERS,
    MAX_TOTAL_ATTR_BYTES,
    SQLITE_DEADLINE_S,
    SQLITE_MAGIC,
    SQLITE_STEP_LIMIT,
    UnsupportedGeometryError,
    _allocate_layer_budgets,
    _boxes_intersect,
    _crs_metadata,
    _geom_in_bbox,
    _json_safe,
    _normalize_bbox,
    _record_skip,
)
from .gis_wkb import parse_gpkg_geometry_with_srid


def _quote_ident(name):
    return '"' + str(name).replace('"', '""') + '"'


def _gpkg_uses_wal(data):
    return bool(data and len(data) >= 20 and (data[18] == 2 or data[19] == 2))


def _open_readonly_gpkg(data, *, fallback_path=None):
    if not data or not data.startswith(SQLITE_MAGIC):
        raise GISError("File is not a valid SQLite GeoPackage (.gpkg)")
    conn = sqlite3.connect(":memory:")
    conn.text_factory = lambda b: b.decode("utf-8", errors="replace")
    if hasattr(conn, "deserialize"):
        try:
            conn.deserialize(data)
        except sqlite3.Error as err:
            conn.close()
            raise GISError(f"Malformed GeoPackage database: {err}") from err
    elif fallback_path is not None:
        conn.close()
        uri = Path(fallback_path).resolve().as_uri() + "?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True)
        conn.text_factory = lambda b: b.decode("utf-8", errors="replace")
    else:
        conn.close()
        raise GISError("In-memory GeoPackage deserialization is unavailable on this Python runtime")

    conn.execute("PRAGMA trusted_schema = OFF")
    conn.execute("PRAGMA query_only = ON")
    deadline = time.monotonic() + SQLITE_DEADLINE_S
    steps = [0]

    def _progress():
        steps[0] += 1000
        return 1 if (steps[0] > SQLITE_STEP_LIMIT or time.monotonic() > deadline) else 0

    def _authorizer(action, arg1, arg2, db_name, trigger_name):
        if trigger_name:
            return sqlite3.SQLITE_DENY
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and str(arg2 or "").lower() in (
            "count", "typeof", "length", "substr", "coalesce", "lower",
        ):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_progress_handler(_progress, 1000)
    conn.set_authorizer(_authorizer)
    return conn


def _read_gpkg(data, *, layer=None, max_features=MAX_FEATURES_SITE, offset=0, bbox=None, fallback_path=None):
    bbox = _normalize_bbox(bbox)
    offset = max(0, int(offset or 0))
    max_features = max(1, int(max_features))
    wal_detected = _gpkg_uses_wal(data)
    conn = _open_readonly_gpkg(data, fallback_path=fallback_path)
    try:
        base_tables = {}
        for name, sql in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall():
            if not name or (sql and "VIRTUAL TABLE" in str(sql).upper()):
                continue
            base_tables[str(name)] = str(sql or "")

        srs_map = {}
        if "gpkg_spatial_ref_sys" in base_tables:
            try:
                rows = conn.execute(
                    "SELECT srs_id, srs_name, organization, organization_coordsys_id, definition "
                    "FROM gpkg_spatial_ref_sys"
                ).fetchall()
                for srs_id, srs_name, org, org_id, defn in rows:
                    srs_map[int(srs_id)] = _crs_metadata(srs_id, org, org_id, srs_name, defn)
            except sqlite3.Error:
                pass

        geom_cols = {}
        if "gpkg_geometry_columns" in base_tables:
            try:
                rows = conn.execute(
                    "SELECT table_name, column_name, geometry_type_name, srs_id FROM gpkg_geometry_columns"
                ).fetchall()
                for tbl, col, gtype, srs_id in rows:
                    geom_cols[str(tbl)] = (str(col), str(gtype or "GEOMETRY"), srs_id)
            except sqlite3.Error:
                pass

        contents = []
        if "gpkg_contents" in base_tables:
            try:
                rows = conn.execute(
                    "SELECT table_name, data_type, identifier, description, min_x, min_y, max_x, max_y, srs_id "
                    "FROM gpkg_contents"
                ).fetchall()
                for row in rows[:MAX_LAYERS]:
                    tname = str(row[0])
                    if tname not in base_tables:
                        continue
                    if str(row[1] or "features").lower() not in ("features", "attributes"):
                        continue
                    contents.append(row)
            except sqlite3.Error:
                pass

        if not contents:
            for tname in sorted(geom_cols)[:MAX_LAYERS]:
                if tname in base_tables:
                    contents.append((tname, "features", tname, "", None, None, None, None, geom_cols[tname][2]))
        if not contents:
            raise GISError("GeoPackage contains no readable feature or attribute layers")

        layers_info, layer_plans = [], []
        selected = str(layer).strip() if layer else None
        matched_layer = False

        for row in contents:
            tname, dtype, ident, desc, minx, miny, maxx, maxy, srs_id = row
            tname = str(tname)
            ginfo = geom_cols.get(tname)
            gcol = ginfo[0] if ginfo else None
            gtype = ginfo[1] if ginfo else ("NONE" if dtype == "attributes" else "GEOMETRY")
            eff_srs = srs_id if srs_id is not None else (ginfo[2] if ginfo else None)
            crs = srs_map.get(int(eff_srs)) if eff_srs is not None and int(eff_srs) in srs_map else _crs_metadata(
                eff_srs, None, None, None, None
            )

            q_tbl = _quote_ident(tname)
            cur = conn.execute(f"SELECT * FROM {q_tbl} LIMIT 0")
            all_cols = [d[0] for d in (cur.description or ())]
            attr_cols = [c for c in all_cols if c != gcol]
            total_rows = int(conn.execute(f"SELECT COUNT(*) FROM {q_tbl}").fetchone()[0])

            bounds = None
            if all(v is not None and math.isfinite(float(v)) for v in (minx, miny, maxx, maxy)):
                bounds = [float(minx), float(miny), float(maxx), float(maxy)]
            layers_info.append({
                "name": tname, "identifier": str(ident or tname), "description": str(desc or "")[:200],
                "data_type": dtype, "geometry_column": gcol, "geometry_type": gtype,
                "srid": crs["srid"], "crs": crs["crs"], "is_geographic": crs["is_geographic"],
                "is_web_mercator": crs["is_web_mercator"], "unit_scale_m": crs["unit_scale_m"],
                "unit_name": crs["unit_name"], "feature_count": total_rows, "bounds": bounds,
                "columns": attr_cols[:64],
            })
            if selected is not None and tname != selected and str(ident or "") != selected:
                continue
            matched_layer = True
            layer_plans.append((tname, gcol, crs, all_cols, attr_cols, total_rows, bounds))

        if selected is not None and not matched_layer:
            avail = ", ".join(item["name"] for item in layers_info[:12])
            raise GISError(f"Layer '{selected}' not found in GeoPackage (available: {avail})")

        total_matching = sum(p[5] for p in layer_plans)
        use_fair_share = selected is None and offset == 0 and bbox is None and len(layer_plans) > 1 and total_matching > max_features
        fair_budgets = _allocate_layer_budgets([p[5] for p in layer_plans], max_features) if use_fair_share else None

        features_out, skipped_by_type = [], {}
        total_vertices, attr_budget = [0], [0]
        attr_capped = vertex_capped = has_more = False
        rows_seen_matching, seq_skip = 0, offset

        for plan_idx, (tname, gcol, crs, all_cols, attr_cols, total_rows, bounds) in enumerate(layer_plans):
            if bbox is not None and bounds is not None and not _boxes_intersect(bounds, bbox):
                continue
            if not use_fair_share and bbox is None and seq_skip >= total_rows:
                seq_skip -= total_rows
                continue
            layer_limit = fair_budgets[plan_idx] if use_fair_share else max(0, max_features - len(features_out))
            if layer_limit <= 0:
                if total_rows > 0:
                    has_more = True
                continue
            sel_cols = ([gcol] if gcol and gcol in all_cols else []) + attr_cols[:48]
            if not sel_cols:
                continue
            q_tbl = _quote_ident(tname)
            col_sql = ", ".join(_quote_ident(c) for c in sel_cols)
            if bbox is None:
                layer_offset = 0 if use_fair_share else seq_skip
                seq_skip = 0
                rows_cur = conn.execute(f"SELECT {col_sql} FROM {q_tbl} LIMIT ? OFFSET ?", (layer_limit + 1, layer_offset))
            else:
                rows_cur = conn.execute(f"SELECT {col_sql} FROM {q_tbl}")

            layer_emitted = row_idx = 0
            stop_all = False
            while True:
                batch = rows_cur.fetchmany(64)
                if not batch:
                    break
                for r in batch:
                    row_idx += 1
                    geom, feat_crs, start_i = None, crs, 0
                    if gcol and gcol in all_cols:
                        start_i = 1
                        try:
                            geom, blob_srid, pre_env = parse_gpkg_geometry_with_srid(r[0], total_budget=total_vertices)
                        except UnsupportedGeometryError as uerr:
                            _record_skip(skipped_by_type, uerr.geom_type_name)
                            continue
                        except GISError as gerr:
                            if "Cumulative GIS vertex count" in str(gerr):
                                vertex_capped = has_more = stop_all = True
                                break
                            _record_skip(skipped_by_type, "Invalid")
                            continue
                        if geom is None:
                            _record_skip(skipped_by_type, "Empty")
                            if bbox is not None:
                                continue
                        else:
                            if blob_srid is not None and feat_crs.get("crs_unknown"):
                                feat_crs = srs_map.get(int(blob_srid)) or _crs_metadata(blob_srid, "EPSG", blob_srid, None, None)
                            if bbox is not None and not _geom_in_bbox(geom, bbox, pre_env=pre_env):
                                continue
                    elif bbox is not None:
                        continue

                    if bbox is not None:
                        rows_seen_matching += 1
                        if rows_seen_matching <= offset:
                            continue

                    if layer_emitted >= layer_limit or len(features_out) >= max_features:
                        has_more = True
                        break

                    if attr_budget[0] >= MAX_TOTAL_ATTR_BYTES:
                        attr_capped, props = True, {}
                    else:
                        props = {
                            sel_cols[i]: _json_safe(r[i], attr_budget)
                            for i in range(start_i, len(sel_cols)) if r[i] is not None
                        }
                    features_out.append({
                        "layer": tname, "id": props.get("fid", props.get("id", row_idx)),
                        "geometry": geom, "properties": props, "crs": feat_crs,
                    })
                    layer_emitted += 1
                if stop_all or (layer_emitted >= layer_limit and has_more):
                    break
            if stop_all:
                break

        effective_total = rows_seen_matching if bbox is not None else total_matching
        truncated = has_more or (offset + len(features_out) < effective_total)
        next_offset = (offset + len(features_out)) if (truncated and not use_fair_share) else None
        out = {
            "format": "geopackage", "layers": layers_info, "features": features_out,
            "total_features": effective_total, "returned_features": len(features_out),
            "offset": offset, "truncated": truncated, "next_offset": next_offset,
            "skipped_by_type": skipped_by_type, "wal_mode_detected": wal_detected,
        }
        if wal_detected:
            out["wal_notice"] = (
                "This GeoPackage is in SQLite WAL journal mode; uncommitted edits in an external .gpkg-wal "
                "sidecar are not included in the read-only snapshot."
            )
        if use_fair_share and truncated:
            out["pagination_hint"] = "Multiple layers were sampled fairly; pass layer='<name>' with offset to paginate a specific layer."
        if attr_capped:
            out["attributes_capped"] = True
        if vertex_capped:
            out["vertices_capped"] = True
        return out
    except sqlite3.Error as err:
        raise GISError(f"Failed to read GeoPackage: {err}") from err
    finally:
        conn.close()
