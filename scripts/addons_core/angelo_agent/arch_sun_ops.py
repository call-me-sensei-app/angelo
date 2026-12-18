# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Architect Sun & Daylight Studies: Exact NOAA Solar Position, Nishita Physical Sky/Sun & Raytraced Lux Heatmap."""

from datetime import date
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .refusal_codes import RefusalError


def noaa_solar_position(lat_deg, lon_deg, year, month, day, hour_local, utc_offset_h):
    """Exact NOAA Solar Position Algorithm -> (altitude_deg, azimuth_deg_clockwise_from_north)."""
    try:
        doy = (date(int(year), int(month), int(day)) - date(int(year), 1, 1)).days + 1
    except ValueError as err:
        raise RefusalError(f"Invalid calendar date ({year}-{month}-{day}): {err}", code="VALIDATION") from err
    gamma = (2.0 * math.pi / 365.0) * (doy - 1.0 + (hour_local - 12.0) / 24.0)
    eqtime = 229.18 * (
        0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2.0 * gamma) - 0.040849 * math.sin(2.0 * gamma)
    )
    decl = (
        0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2.0 * gamma) + 0.000907 * math.sin(2.0 * gamma)
        - 0.002697 * math.cos(3.0 * gamma) + 0.00148 * math.sin(3.0 * gamma)
    )
    time_offset = eqtime + 4.0 * lon_deg - 60.0 * utc_offset_h
    tst = (hour_local * 60.0 + time_offset) % 1440.0
    ha_rad = math.radians((tst / 4.0) - 180.0)
    lat_r = math.radians(lat_deg)

    cos_z = max(-1.0, min(1.0, math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha_rad)))
    zenith = math.acos(cos_z)
    alt_deg = 90.0 - math.degrees(zenith)
    sin_z = max(1e-6, math.sin(zenith))
    denom = math.cos(lat_r) * sin_z
    if abs(denom) < 1e-6:
        az_deg = 180.0 if lat_deg >= 0.0 else 0.0
    else:
        cos_az = max(-1.0, min(1.0, (math.sin(lat_r) * cos_z - math.sin(decl)) / denom))
        az_deg = math.degrees(math.acos(cos_az))
        az_deg = (az_deg + 180.0) % 360.0 if ha_rad > 0.0 else (540.0 - az_deg) % 360.0
    return alt_deg, az_deg


def _sun_dir_world(alt_deg, az_deg, north_angle_deg=0.0):
    """Return unit vector pointing TOWARD the sun in Blender Z-up (+Y = North when north_angle_deg=0)."""
    alt_r = math.radians(alt_deg)
    az_r = math.radians(az_deg + north_angle_deg)
    ca = math.cos(alt_r)
    return Vector((ca * math.sin(az_r), ca * math.cos(az_r), math.sin(alt_r))).normalized()


def _scene_occluder_bvh(scene, exclude_obj=None):
    bm = bmesh.new()
    for o in scene.objects:
        if o.type != "MESH" or o == exclude_obj or o.hide_viewport or o.data is None:
            continue
        tbm = bmesh.new()
        tbm.from_mesh(o.data)
        bmesh.ops.transform(tbm, matrix=o.matrix_world, verts=tbm.verts)
        for f in tbm.faces:
            verts = [bm.verts.new(v.co) for v in f.verts]
            try:
                bm.faces.new(verts)
            except ValueError:
                pass
        tbm.free()
    bvh = BVHTree.FromBMesh(bm) if len(bm.faces) > 0 else None
    bm.free()
    return bvh


def execute_arch_sun_study(scene, p, probe_obj=None, undo_journal=None):
    """Apply NOAA Nishita Physical Sun+Sky, Raytraced Direct-Sun-Hours/Lux Heatmap, or Solstice Audit."""
    op = p["operation"]
    lat, lon, tz = float(p["latitude_deg"]), float(p["longitude_deg"]), float(p["utc_offset_h"])
    north = float(p["north_angle_deg"])
    alt, az = noaa_solar_position(lat, lon, int(p["year"]), int(p["month"]), int(p["day"]), float(p["hour_local"]), tz)

    if op == "ANNUAL_SOLSTICE_AUDIT":
        jun = noaa_solar_position(lat, lon, int(p["year"]), 6, 21, 12.0, tz)
        dec = noaa_solar_position(lat, lon, int(p["year"]), 12, 21, 12.0, tz)
        equ = noaa_solar_position(lat, lon, int(p["year"]), 3, 20, 12.0, tz)
        return {
            "operation": op, "latitude_deg": lat, "longitude_deg": lon,
            "summer_solstice_noon": {"altitude_deg": round(jun[0], 2), "azimuth_deg": round(jun[1], 2)},
            "winter_solstice_noon": {"altitude_deg": round(dec[0], 2), "azimuth_deg": round(dec[1], 2)},
            "vernal_equinox_noon": {"altitude_deg": round(equ[0], 2), "azimuth_deg": round(equ[1], 2)},
        }

    if op == "SET_SOLAR_SKY":
        sdir = _sun_dir_world(alt, az, north)
        sun_o = scene.objects.get("Angelo_Heliodon_Sun")
        created_sun = sun_o is None or sun_o.type != "LIGHT"
        prev_sun = None
        if created_sun:
            ld = bpy.data.lights.new("Angelo_Heliodon_SunData", type="SUN")
            sun_o = bpy.data.objects.new("Angelo_Heliodon_Sun", ld)
            scene.collection.objects.link(sun_o)
        else:
            prev_sun = (sun_o.name, float(sun_o.data.energy), float(sun_o.data.angle), tuple(sun_o.rotation_euler))
        sun_o.data.energy = max(0.0, 5.0 * max(0.0, math.sin(math.radians(alt))))
        sun_o.data.angle = math.radians(0.545)
        sun_o.rotation_euler = (-sdir).to_track_quat("-Z", "Y").to_euler()
        prev_world_name = scene.world.name if scene.world is not None else None
        created_world = scene.world is None
        if created_world:
            scene.world = bpy.data.worlds.new("Angelo_SolarWorld")
        new_world_name = scene.world.name
        scene.world.use_nodes = True
        nt = scene.world.node_tree
        out_w = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None) or nt.nodes.new("ShaderNodeOutputWorld")
        bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None) or nt.nodes.new("ShaderNodeBackground")
        sky_existed = next((n for n in nt.nodes if n.type == "TEX_SKY"), None)
        sky = sky_existed or nt.nodes.new("ShaderNodeTexSky")
        prev_elev = float(getattr(sky, "sun_elevation", 0.0)) if sky_existed else None
        prev_rot = float(getattr(sky, "sun_rotation", 0.0)) if sky_existed else None
        if hasattr(sky, "sky_type"):
            avail = {it.identifier for it in sky.bl_rna.properties["sky_type"].enum_items}
            for cand in ("MULTIPLE_SCATTERING", "SINGLE_SCATTERING", "NISHITA"):
                if cand in avail:
                    sky.sky_type = cand
                    break
        if hasattr(sky, "sun_elevation"):
            sky.sun_elevation = math.radians(max(0.0, alt))
        if hasattr(sky, "sun_rotation"):
            sky.sun_rotation = math.radians(az + north)
        nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
        nt.links.new(bg.outputs["Background"], out_w.inputs["Surface"])
        if undo_journal is not None:
            sun_nm, sc_nm, sky_nm = sun_o.name, scene.name, sky.name
            def _rb_sun(sn=sun_nm, cs=created_sun, ps=prev_sun, scn=sc_nm, cw=created_world, pwn=prev_world_name, nwn=new_world_name, skn=sky_nm, had_sk=sky_existed is not None, pe=prev_elev, pr=prev_rot):
                o = bpy.data.objects.get(sn)
                if o is not None:
                    if cs:
                        ld_old = o.data
                        bpy.data.objects.remove(o, do_unlink=True)
                        if ld_old is not None and ld_old.users == 0 and ld_old.name in bpy.data.lights:
                            bpy.data.lights.remove(ld_old)
                    elif ps is not None:
                        o.data.energy, o.data.angle, o.rotation_euler = ps[1], ps[2], ps[3]
                sc = bpy.data.scenes.get(scn)
                if sc is not None:
                    if cw:
                        sc.world = bpy.data.worlds.get(pwn) if pwn else None
                        w = bpy.data.worlds.get(nwn)
                        if w is not None and w.users == 0:
                            bpy.data.worlds.remove(w)
                    elif sc.world is not None and sc.world.node_tree is not None:
                        sn_node = sc.world.node_tree.nodes.get(skn)
                        if sn_node is not None:
                            if not had_sk:
                                sc.world.node_tree.nodes.remove(sn_node)
                            else:
                                if pe is not None and hasattr(sn_node, "sun_elevation"):
                                    sn_node.sun_elevation = pe
                                if pr is not None and hasattr(sn_node, "sun_rotation"):
                                    sn_node.sun_rotation = pr
            undo_journal.append(_rb_sun)
        return {
            "operation": op, "sun_object": sun_o.name, "altitude_deg": round(alt, 2),
            "azimuth_deg": round(az, 2), "sun_direction": [round(float(x), 4) for x in sdir],
        }

    if probe_obj is None:
        probe_obj = next((o for o in scene.objects if o.type == "MESH"), None)
    if probe_obj is None:
        raise RefusalError("DAYLIGHT_HEATMAP requires a mesh probe_object in scene", code="VALIDATION")
    bvh = _scene_occluder_bvh(scene, exclude_obj=probe_obj)
    h0, h1 = float(p["study_start_h"]), float(p["study_end_h"])
    span_h = max(0.05, h1 - h0)
    steps = max(2, int(p["sample_steps"]))
    dt_h = span_h / float(steps)
    sun_samples = []
    for k in range(steps):
        hr = h0 + (k + 0.5) * dt_h
        a_deg, z_deg = noaa_solar_position(lat, lon, int(p["year"]), int(p["month"]), int(p["day"]), hr, tz)
        if a_deg > 1.0:
            lux = 105000.0 * (math.sin(math.radians(a_deg)) ** 0.65)
            sun_samples.append((_sun_dir_world(a_deg, z_deg, north), lux))

    me = probe_obj.data
    mw = probe_obj.matrix_world
    nrm_mat = mw.to_3x3().inverted_safe().transposed()
    nv = len(me.vertices)
    sun_hours = np.zeros(nv, dtype=np.float32)
    mean_lux = np.zeros(nv, dtype=np.float32)
    for vi, v in enumerate(me.vertices):
        wp = mw @ v.co
        wn = (nrm_mat @ v.normal).normalized()
        sh, lx = 0.0, 0.0
        for sd, dni in sun_samples:
            ndotl = wn.dot(sd)
            if ndotl <= 0.0:
                continue
            hit = bvh.ray_cast(wp + wn * 0.02, sd, 500.0) if bvh else (None,)
            if hit[0] is None:
                sh += dt_h
                lx += dni * ndotl
        sun_hours[vi] = sh
        mean_lux[vi] = lx / float(max(1, len(sun_samples)))

    had_ca = me.color_attributes.get("Angelo_DaylightLux") is not None
    prev_cols = None
    if had_ca:
        prev_cols = np.empty(nv * 4, dtype=np.float32)
        me.color_attributes["Angelo_DaylightLux"].data.foreach_get("color", prev_cols)
    ca = me.color_attributes.get("Angelo_DaylightLux") or me.color_attributes.new(
        name="Angelo_DaylightLux", type="FLOAT_COLOR", domain="POINT",
    )
    cols = np.ones((nv, 4), dtype=np.float32)
    t_norm = np.clip(sun_hours / max(0.5, span_h), 0.0, 1.0)
    cols[:, 0] = np.clip(t_norm * 2.0 - 0.5, 0.0, 1.0)
    cols[:, 1] = np.clip(1.0 - np.abs(t_norm - 0.5) * 2.0, 0.0, 1.0)
    cols[:, 2] = np.clip(1.0 - t_norm * 1.8, 0.0, 1.0)
    ca.data.foreach_set("color", cols.ravel())
    if undo_journal is not None:
        onm = probe_obj.name
        def _rb_hm(nm=onm, had=had_ca, old=prev_cols):
            o = bpy.data.objects.get(nm)
            if o is None or o.data is None:
                return
            attr = o.data.color_attributes.get("Angelo_DaylightLux")
            if attr is not None:
                if not had:
                    o.data.color_attributes.remove(attr)
                elif old is not None and len(o.data.vertices) * 4 == len(old):
                    attr.data.foreach_set("color", old)
        undo_journal.append(_rb_hm)
    return {
        "operation": op, "probe_object": probe_obj.name, "color_attribute": "Angelo_DaylightLux",
        "mean_direct_sun_hours": round(float(sun_hours.mean()), 3),
        "max_direct_sun_hours": round(float(sun_hours.max()), 3),
        "mean_illuminance_lux": round(float(mean_lux.mean()), 1),
    }


def apply_arch_sun_study(context, operation):
    p = operation["parameters"]
    staged = hasattr(context, "track_id") and hasattr(context, "extras")
    if p["operation"] == "ANNUAL_SOLSTICE_AUDIT":
        res = execute_arch_sun_study(context.scene, p)
        _update_stage(context)
        return res
    if staged:
        context.extras.setdefault("v300_arch_sun", []).append({"params": dict(p), "probe_ref": p.get("probe_object")})
        _update_stage(context)
        return {"planned": True, "operation": p["operation"]}
    probe = context.scene.objects.get(p.get("probe_object") or "")
    res = execute_arch_sun_study(context.scene, p, probe_obj=probe)
    _update_stage(context)
    return res
