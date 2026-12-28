# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Physical camera exposure math (EV100, Kelvin white balance, 2-point tilt-shift) — pure math + Blender apply."""

from __future__ import annotations

import math

EV_REF_PROP = "angelo_phys_cam_ev_ref"
PHYS_CAM_PROP = "angelo_phys_cam_v1"

BOKEH_PROFILES = {
    "NEUTRAL": {"blades": 0, "ratio": 1.0, "rotation_rad": 0.0},
    "ANAMORPHIC_2X": {"blades": 0, "ratio": 2.0, "rotation_rad": 0.0},
    "SWIRLY_VINTAGE": {"blades": 9, "ratio": 1.28, "rotation_rad": 0.25},
    "CLEAN_CIRCULAR": {"blades": 11, "ratio": 1.0, "rotation_rad": 0.0},
    "HEX_6_BLADE": {"blades": 6, "ratio": 1.0, "rotation_rad": 0.0},
}


def compute_ev100(fstop, shutter_s, iso):
    """Compute ISO-100 Exposure Value: ``EV100 = log2((N^2 / t) * (100 / ISO))``."""
    n = max(0.1, float(fstop))
    t = max(1e-6, float(shutter_s))
    s = max(1.0, float(iso))
    return math.log2((n * n / t) * (100.0 / s))


def kelvin_to_linear_rgb(kelvin):
    """Tanner Helland / Planckian approximation mapped to normalized linear RGB for fallback & previews."""
    temp = max(1500.0, min(15000.0, float(kelvin))) / 100.0
    if temp <= 66.0:
        r = 1.0
        g = max(0.0, min(1.0, (99.4708025861 * math.log(temp) - 161.1195681661) / 255.0))
        b = 0.0 if temp <= 19.0 else max(0.0, min(1.0, (138.5177312231 * math.log(temp - 10.0) - 305.0447927307) / 255.0))
    else:
        r = max(0.0, min(1.0, (329.698727446 * ((temp - 60.0) ** -0.1332047592)) / 255.0))
        g = max(0.0, min(1.0, (288.1221695283 * ((temp - 60.0) ** -0.0755148492)) / 255.0))
        b = 1.0
    # sRGB -> linear
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    m = max(1e-5, max(lin))
    return [round(c / m, 5) for c in lin]


def compute_level_verticals(euler_xyz_rad, lens_mm, sensor_width_mm, *, max_pitch_deg=55.0):
    """Compute exact horizontal 2-point tilt-shift ``shift_y`` and leveled Euler angles from current camera pitch."""
    rx, _ry, rz = float(euler_xyz_rad[0]), float(euler_xyz_rad[1]), float(euler_xyz_rad[2])
    # In Blender Z-up, level camera has rx = pi/2 (looking horizontally), ry = 0 (zero roll).
    pitch_delta = rx - (0.5 * math.pi)
    pitch_deg = math.degrees(pitch_delta)
    if abs(pitch_deg) > float(max_pitch_deg):
        raise ValueError(
            f"Camera pitch ({pitch_deg:+.1f} deg) exceeds max_pitch_deg={max_pitch_deg:.1f}; "
            "tilt-shift leveling is physically distorted at extreme pitch angles"
        )
    shift_y = (float(lens_mm) / max(1e-3, float(sensor_width_mm))) * math.tan(pitch_delta)
    return {
        "leveled_euler_rad": [round(0.5 * math.pi, 6), 0.0, round(rz, 6)],
        "pitch_removed_deg": round(pitch_deg, 3),
        "shift_y": round(float(shift_y), 5),
        "sensor_fit": "HORIZONTAL",
    }


def apply_physical_exposure(scene, cam_obj, params):
    """Apply EV100/ISO/Shutter/f-Stop, native Blender 5.3 Kelvin WB, DOF bokeh & motion blur to ``cam_obj``."""
    import json

    cam = cam_obj.data
    fstop = float(params.get("fstop", 2.8))
    shutter_s = float(params.get("shutter_s", 1.0 / 125.0))
    iso = float(params.get("iso", 100.0))
    comp = float(params.get("exposure_comp_ev", 0.0))
    kelvin = float(params.get("kelvin", 5600.0))
    wb_tint = float(params.get("white_balance_tint", 0.0))
    preserve = bool(params.get("preserve_scene_brightness", True))
    enable_dof = bool(params.get("enable_dof", True))
    bokeh_key = str(params.get("bokeh_preset") or "NEUTRAL").upper()
    bokeh = BOKEH_PROFILES.get(bokeh_key, BOKEH_PROFILES["NEUTRAL"])

    ev100 = compute_ev100(fstop, shutter_s, iso)
    vs = scene.view_settings
    cur_exp = float(getattr(vs, "exposure", 0.0))
    if EV_REF_PROP in scene:
        ev_ref = float(scene[EV_REF_PROP])
    elif preserve:
        # Calibrate ev_ref so enabling physical exposure preserves current viewport look!
        ev_ref = ev100 + cur_exp
        scene[EV_REF_PROP] = float(ev_ref)
    else:
        ev_ref = 9.0
        scene[EV_REF_PROP] = float(ev_ref)

    new_exposure = ev_ref - ev100 + comp
    vs.exposure = float(new_exposure)

    # Native Blender 5.3 white balance on view_settings
    wb_native = False
    if hasattr(vs, "use_white_balance"):
        vs.use_white_balance = True
        if hasattr(vs, "white_balance_temperature"):
            vs.white_balance_temperature = float(kelvin)
        if hasattr(vs, "white_balance_tint"):
            vs.white_balance_tint = float(wb_tint)
        wb_native = True

    # Motion blur shutter fraction = shutter_s * fps
    fps = float(getattr(scene.render, "fps", 24.0)) / max(1e-6, float(getattr(scene.render, "fps_base", 1.0)))
    mb_shutter = max(0.01, min(10.0, shutter_s * fps))
    if hasattr(scene.render, "motion_blur_shutter"):
        scene.render.motion_blur_shutter = float(mb_shutter)
    if params.get("shutter_s") is not None and hasattr(scene.render, "use_motion_blur"):
        scene.render.use_motion_blur = True

    # Camera DOF scaled by unit_settings.scale_length for non-metric scenes
    unit_scale = float(getattr(getattr(scene, "unit_settings", None), "scale_length", 1.0) or 1.0)
    eff_fstop = max(0.1, fstop * unit_scale)
    cam.dof.use_dof = enable_dof
    cam.dof.aperture_fstop = eff_fstop
    cam.dof.aperture_blades = int(bokeh["blades"])
    cam.dof.aperture_ratio = float(bokeh["ratio"])
    cam.dof.aperture_rotation = float(bokeh["rotation_rad"])
    if params.get("focus_distance_m") is not None:
        cam.dof.focus_distance = float(params["focus_distance_m"]) / max(1e-6, unit_scale)

    # Optional Compositor Vignette node pass (only wired when vignette_strength > 0)
    vig = max(0.0, min(1.0, float(params.get("vignette_strength", 0.0))))
    vig_wired = False
    if vig > 1e-4 and getattr(scene, "node_tree", None) is not None:
        nt = scene.node_tree
        try:
            comp = next((n for n in nt.nodes if n.type == "COMPOSITE"), None)
            if comp is not None and comp.inputs[0].is_linked:
                src_sock = comp.inputs[0].links[0].from_socket
                em = nt.nodes.get("Angelo_CamVignette_Mask") or nt.nodes.new("CompositorNodeEllipseMask")
                em.name = "Angelo_CamVignette_Mask"
                em.width, em.height = 0.85, 0.85
                blur = nt.nodes.get("Angelo_CamVignette_Blur") or nt.nodes.new("CompositorNodeBlur")
                blur.name = "Angelo_CamVignette_Blur"
                if hasattr(blur, "use_relative"):
                    blur.use_relative = True
                if hasattr(blur, "factor_x"):
                    blur.factor_x, blur.factor_y = 25.0, 25.0
                mix = nt.nodes.get("Angelo_CamVignette_Mix") or nt.nodes.new("CompositorNodeMixRGB")
                mix.name = "Angelo_CamVignette_Mix"
                mix.blend_type = "MULTIPLY"
                mix.inputs[0].default_value = vig
                nt.links.new(em.outputs[0], blur.inputs[0])
                if src_sock.node != mix:
                    nt.links.new(src_sock, mix.inputs[1])
                nt.links.new(blur.outputs[0], mix.inputs[2])
                nt.links.new(mix.outputs[0], comp.inputs[0])
                vig_wired = True
        except Exception:
            vig_wired = False

    meta = {
        "camera": cam_obj.name,
        "ev100": round(ev100, 4),
        "ev_ref": round(ev_ref, 4),
        "scene_exposure": round(new_exposure, 4),
        "fstop": round(fstop, 3),
        "effective_fstop": round(eff_fstop, 3),
        "shutter_s": round(shutter_s, 6),
        "motion_blur_shutter": round(mb_shutter, 4),
        "iso": round(iso, 1),
        "kelvin": round(kelvin, 1),
        "white_balance_tint": round(wb_tint, 2),
        "white_balance_native": wb_native,
        "kelvin_rgb": kelvin_to_linear_rgb(kelvin),
        "bokeh_preset": bokeh_key,
        "vignette_strength": round(vig, 3),
        "vignette_wired": vig_wired,
    }
    cam[PHYS_CAM_PROP] = json.dumps(meta)
    return meta
