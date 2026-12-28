# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python math, binary discovery, and CLI argument builders for the Unreal 5.9 render engine.

Standard library only; no ``bpy``. Contract: doc/angelo/unreal_render.rst.

Coordinate convention (calibrated against UE Interchange .glb imports in doc/angelo/unreal_link.rst):
* Blender is right-handed, Z-up, metres; cameras and directional/spot/area lights aim along local ``-Z`` with ``+Y`` up.
* Unreal Engine is left-handed, Z-up, centimetres; cameras and lights aim along local ``+X`` with ``+Z`` up and
  ``+Y`` right.
* Mirroring Y and scaling by 100 maps ``(bx, by, bz) m`` to ``(bx * 100, -by * 100, bz * 100) cm``, matching UE
  Interchange's ``GLTFCore::ConvertVec3`` output bit-for-bit.
"""

import glob
import math
import os
import sys
from pathlib import Path

METRES_TO_CM = 100.0
RPC_PREFIX = "AGENT_RPC:"
MAX_DDC_PATH_CHARS = 119   # Unreal rejects derived-data cache paths longer than 119 characters on macOS.
DEFAULT_PRESETS = ("import", "python")
QUALITY_MODES = ("LUMEN_REALTIME", "LUMEN_HIGH", "PATH_TRACER")
VIEW_MODES = ("LIT", "DETAIL_LIGHTING", "LIGHTING_ONLY", "UNLIT", "WIREFRAME")
RHI_MODES = ("AUTO", "METAL", "D3D12", "VULKAN")
FORK_URL = "https://github.com/call-me-sensei-app/unreal-engine"

_LUMENS_PER_WATT = 1.5   # Calibrated at EV100=0 between Blender radiant Watts and UE Point/Spot/Rect Lumens.
_SUN_LUX_PER_W_M2 = 1.0   # Calibrated at EV100=0 mapping Blender Sun W/m^2 to UE DirectionalLight Lux.

_SRGB_LUT = tuple(
    c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    for c in (i / 255.0 for i in range(256))
)


def platform_key(platform=None):
    """Normalised platform identifier: ``darwin``, ``win32``, or ``linux``."""
    raw = (platform or sys.platform).lower()
    if raw.startswith("darwin"):
        return "darwin"
    if raw.startswith("win"):
        return "win32"
    return "linux"


def _normalize(vec, fallback=(1.0, 0.0, 0.0)):
    x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-12 or not math.isfinite(length):
        return fallback
    return (x / length, y / length, z / length)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def blender_point_to_ue(x, y, z):
    """Convert a Blender world position in metres to Unreal Engine centimetres."""
    return [float(x) * METRES_TO_CM, -float(y) * METRES_TO_CM, float(z) * METRES_TO_CM]


def blender_dir_to_ue(x, y, z, fallback=(1.0, 0.0, 0.0)):
    """Convert a Blender direction vector to a unit Unreal Engine direction vector."""
    return _normalize((x, -y, z), fallback=fallback)


def ue_basis_to_rotator(forward, right, up=None):
    """Convert orthonormal Unreal world axes ``(X=forward, Y=right, Z=up)`` to ``[pitch, yaw, roll]`` degrees.

    Matches Unreal's ``FRotationMatrix(FRotator(Pitch, Yaw, Roll))`` where:
      XAxis = (CP*CY, CP*SY, SP)
      YAxis = (SR*SP*CY - CR*SY, SR*SP*SY + CR*CY, -SR*CP)
    """
    f = _normalize(forward, (1.0, 0.0, 0.0))
    r = _normalize(right, (0.0, 1.0, 0.0))
    xy = math.hypot(f[0], f[1])
    pitch = math.atan2(f[2], xy)
    cp, sp = math.cos(pitch), math.sin(pitch)
    if abs(cp) > 1e-6:
        yaw = math.atan2(f[1], f[0])
        cy, sy = math.cos(yaw), math.sin(yaw)
        unrolled_right = (-sy, cy, 0.0)
        unrolled_up = (-sp * cy, -sp * sy, cp)
        roll = math.atan2(-_dot(r, unrolled_up), _dot(r, unrolled_right))
    else:
        # Gimbal pole (looking straight up or straight down): lock Yaw to 0 and resolve Roll from YAxis.
        yaw = 0.0
        roll = math.atan2(sp * r[0], r[1])
    return [math.degrees(pitch), math.degrees(yaw), math.degrees(roll)]


def ue_rotator_to_basis(pitch_deg, yaw_deg, roll_deg):
    """Inverse of ``ue_basis_to_rotator``: returns ``(forward, right, up)`` unit vectors in Unreal space."""
    p, y, r = math.radians(pitch_deg), math.radians(yaw_deg), math.radians(roll_deg)
    cp, sp = math.cos(p), math.sin(p)
    cy, sy = math.cos(y), math.sin(y)
    cr, sr = math.cos(r), math.sin(r)
    forward = (cp * cy, cp * sy, sp)
    right = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    up = (-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
    return forward, right, up


def blender_matrix_to_aim_pose(matrix_4x4):
    """Convert a Blender camera or light 4x4 world matrix (aiming along local ``-Z``) to UE ``location`` & ``rotation``."""
    loc = blender_point_to_ue(matrix_4x4[0][3], matrix_4x4[1][3], matrix_4x4[2][3])
    right_b = (matrix_4x4[0][0], matrix_4x4[1][0], matrix_4x4[2][0])
    up_b = (matrix_4x4[0][1], matrix_4x4[1][1], matrix_4x4[2][1])
    forward_b = (-matrix_4x4[0][2], -matrix_4x4[1][2], -matrix_4x4[2][2])
    rot = ue_basis_to_rotator(
        blender_dir_to_ue(*forward_b),
        blender_dir_to_ue(*right_b, fallback=(0.0, 1.0, 0.0)),
        blender_dir_to_ue(*up_b, fallback=(0.0, 0.0, 1.0)),
    )
    return {"location": loc, "rotation": rot}


def blender_matrix_to_actor_transform(matrix_4x4):
    """Convert a Blender mesh/object 4x4 world matrix to UE ``location``, ``rotation``, and ``scale``.

    Applies the similarity transform ``S * R * S`` with ``S = diag(1, -1, 1)`` so rotations match glTF/Interchange.
    """
    loc = blender_point_to_ue(matrix_4x4[0][3], matrix_4x4[1][3], matrix_4x4[2][3])
    col_x = (float(matrix_4x4[0][0]), float(matrix_4x4[1][0]), float(matrix_4x4[2][0]))
    col_y = (float(matrix_4x4[0][1]), float(matrix_4x4[1][1]), float(matrix_4x4[2][1]))
    col_z = (float(matrix_4x4[0][2]), float(matrix_4x4[1][2]), float(matrix_4x4[2][2]))
    sx = math.sqrt(_dot(col_x, col_x)) or 1.0
    sy = math.sqrt(_dot(col_y, col_y)) or 1.0
    sz = math.sqrt(_dot(col_z, col_z)) or 1.0
    # S * R * S negates row 1 and column 1 of R, keeping determinant +1 for proper rotations.
    ue_x = _normalize((col_x[0] / sx, -col_x[1] / sx, col_x[2] / sx), (1.0, 0.0, 0.0))
    ue_y = _normalize((-col_y[0] / sy, col_y[1] / sy, -col_y[2] / sy), (0.0, 1.0, 0.0))
    ue_z = _normalize((col_z[0] / sz, -col_z[1] / sz, col_z[2] / sz), (0.0, 0.0, 1.0))
    det = (ue_x[0] * (ue_y[1] * ue_z[2] - ue_y[2] * ue_z[1])
           - ue_x[1] * (ue_y[0] * ue_z[2] - ue_y[2] * ue_z[0])
           + ue_x[2] * (ue_y[0] * ue_z[1] - ue_y[1] * ue_z[0]))
    if det < 0.0:
        sz = -sz
        ue_z = (-ue_z[0], -ue_z[1], -ue_z[2])
    return {"location": loc, "rotation": ue_basis_to_rotator(ue_x, ue_y, ue_z), "scale": [sx, sy, sz]}


def projection_fov_x_degrees(proj_4x4, default_fov=60.0):
    """Extract horizontal FOV in degrees from a 4x4 perspective projection matrix (clamped to 5..170 deg)."""
    try:
        m00 = abs(float(proj_4x4[0][0]))
        m32 = abs(float(proj_4x4[3][2]))
    except (IndexError, TypeError, ValueError):
        return float(default_fov)
    if m32 < 1e-6 or m00 < 1e-6 or not math.isfinite(m00):
        return float(default_fov)
    fov = math.degrees(2.0 * math.atan(1.0 / m00))
    return max(5.0, min(170.0, fov))


def camera_fov_x_degrees(angle_x_rad, angle_y_rad, sensor_fit, width, height, default_fov=60.0):
    """Compute Unreal horizontal FOV in degrees from Blender camera angles and sensor fit."""
    aspect = float(width) / max(1.0, float(height))
    use_vertical = sensor_fit == "VERTICAL" or (sensor_fit == "AUTO" and height > width)
    try:
        if use_vertical and angle_y_rad and angle_y_rad > 1e-5:
            rad = 2.0 * math.atan(math.tan(float(angle_y_rad) * 0.5) * aspect)
        elif angle_x_rad and angle_x_rad > 1e-5:
            rad = float(angle_x_rad)
        else:
            return float(default_fov)
    except (TypeError, ValueError):
        return float(default_fov)
    return max(5.0, min(170.0, math.degrees(rad)))


def blender_light_to_ue(name, light_type, matrix_4x4, energy, color_rgb, *, radius=0.1, angle_rad=0.00918,
                        spot_size_rad=0.785398, spot_blend=0.15, size_x=1.0, size_y=1.0, use_shadow=True):
    """Convert one Blender light into a JSON-serializable UE 5.9 light description."""
    pose = blender_matrix_to_aim_pose(matrix_4x4)
    kind = str(light_type or "POINT").upper()
    color = [max(0.0, min(1.0, float(c))) for c in color_rgb[:3]]
    energy_val = max(0.0, float(energy))
    spec = {
        "name": str(name),
        "type": kind,
        "location": pose["location"],
        "rotation": pose["rotation"],
        "color": color,
        "cast_shadows": bool(use_shadow),
    }
    if kind == "SUN":
        spec["intensity"] = energy_val * _SUN_LUX_PER_W_M2
        spec["source_angle"] = max(0.05, min(90.0, math.degrees(float(angle_rad))))
    elif kind == "SPOT":
        outer = max(1.0, min(80.0, math.degrees(float(spot_size_rad)) * 0.5))
        blend = max(0.0, min(1.0, float(spot_blend)))
        spec["intensity"] = energy_val * _LUMENS_PER_WATT
        spec["units"] = "LUMENS"
        spec["source_radius"] = max(0.0, float(radius) * METRES_TO_CM)
        spec["outer_cone_angle"] = outer
        spec["inner_cone_angle"] = outer * (1.0 - blend)
    elif kind == "AREA":
        spec["intensity"] = energy_val * _LUMENS_PER_WATT
        spec["units"] = "LUMENS"
        spec["source_width"] = max(1.0, float(size_x) * METRES_TO_CM)
        spec["source_height"] = max(1.0, float(size_y) * METRES_TO_CM)
    else:
        spec["type"] = "POINT"
        spec["intensity"] = energy_val * _LUMENS_PER_WATT
        spec["units"] = "LUMENS"
        spec["source_radius"] = max(0.0, float(radius) * METRES_TO_CM)
    return spec


def _binary_candidates_under_root(root, plat):
    """Executable candidates under a UE 5.9 source/install root, preferring trimmed ``AgentEditor``."""
    base = Path(root)
    if plat == "darwin":
        bins = base / "Engine/Binaries/Mac"
        return (
            bins / "AgentEditor",
            bins / "AgentEditor.app/Contents/MacOS/AgentEditor",
            bins / "UnrealEditor",
            bins / "UnrealEditor.app/Contents/MacOS/UnrealEditor",
        )
    if plat == "win32":
        bins = base / "Engine/Binaries/Win64"
        return (
            bins / "AgentEditor.exe",
            bins / "UnrealEditor.exe",
            bins / "UnrealEditor-Cmd.exe",
        )
    bins = base / "Engine/Binaries/Linux"
    return (
        bins / "AgentEditor",
        bins / "UnrealEditor",
    )


def _expand_pattern(pattern, plat, home, environ):
    expanded = pattern
    if plat == "win32":
        for key, value in environ.items():
            if value:
                expanded = expanded.replace(f"%{key}%", value)
        if "%" in expanded:
            return []
    if expanded.startswith("~"):
        expanded = os.path.join(home, expanded[2:] if expanded.startswith(("~/", "~\\")) else expanded[1:])
    return sorted(glob.glob(expanded), reverse=True)


_DEFAULT_ROOT_GLOBS = {
    "darwin": (
        "~/CascadeProjects/unreal-engine",
        "~/unreal-engine",
        "~/UnrealEngine*",
        "/Users/Shared/Epic Games/UE_5.9*",
        "/Users/Shared/Epic Games/UE_5.*",
        "/Applications/Unreal*",
    ),
    "win32": (
        "%USERPROFILE%/CascadeProjects/unreal-engine",
        "%USERPROFILE%/unreal-engine",
        "%ProgramFiles%/Epic Games/UE_5.9*",
        "%ProgramFiles%/Epic Games/UE_5.*",
        "%LOCALAPPDATA%/UnrealEngine*",
        "C:/UnrealEngine*",
    ),
    "linux": (
        "~/CascadeProjects/unreal-engine",
        "~/unreal-engine",
        "~/UnrealEngine*",
        "~/Linux_Unreal_Engine_*",
        "/opt/UnrealEngine*",
        "/opt/unreal-engine*",
    ),
}


def _resolve_candidate(path_str, plat):
    """Resolve an executable file or UE root directory to an existing binary path, or None."""
    if not path_str or not isinstance(path_str, str):
        return None
    path = Path(os.path.expanduser(path_str.strip()))
    try:
        if path.is_file():
            return str(path.resolve())
        if path.is_dir():
            if plat == "darwin" and path.suffix == ".app":
                for name in ("AgentEditor", "UnrealEditor"):
                    candidate = path / "Contents/MacOS" / name
                    if candidate.is_file():
                        return str(candidate.resolve())
            for candidate in _binary_candidates_under_root(path, plat):
                if candidate.is_file():
                    return str(candidate.resolve())
    except OSError:
        return None
    return None


def detect_installs(platform=None, environ=None, home=None, extra_paths=()):
    """Ordered list of existing Unreal 5.9 ``AgentEditor`` / ``UnrealEditor`` binaries on this machine."""
    plat = platform_key(platform)
    env = os.environ if environ is None else environ
    user_home = home or os.path.expanduser("~")
    found, seen = [], set()

    def _add(raw_path):
        resolved = _resolve_candidate(raw_path, plat)
        if resolved and resolved not in seen:
            seen.add(resolved)
            found.append(resolved)

    for raw in extra_paths:
        _add(raw)
    for var in ("ANGELO_UNREAL_EDITOR", "ANGELO_UNREAL_RENDER_BIN", "ANGELO_UNREAL_ROOT"):
        val = env.get(var, "")
        if val:
            _add(val)
    for pattern in _DEFAULT_ROOT_GLOBS.get(plat, ()):
        for match in _expand_pattern(pattern, plat, user_home, env):
            _add(match)
    return found


def resolve_executable(override="", platform=None, environ=None, home=None):
    """Return ``(executable_path_or_None, source_tag, error_message)``."""
    plat = platform_key(platform)
    env = os.environ if environ is None else environ
    if override and override.strip():
        resolved = _resolve_candidate(override, plat)
        if resolved:
            return resolved, "preference", ""
        return None, "preference", f"Configured Unreal 5.9 path was not found: {override.strip()}"
    for var in ("ANGELO_UNREAL_EDITOR", "ANGELO_UNREAL_RENDER_BIN", "ANGELO_UNREAL_ROOT"):
        val = env.get(var, "").strip()
        if val:
            resolved = _resolve_candidate(val, plat)
            if resolved:
                return resolved, var, ""
            return None, var, f"{var} does not point to an Unreal 5.9 binary or engine root: {val}"
    installs = detect_installs(platform=plat, environ=env, home=home)
    if installs:
        return installs[0], "auto", ""
    return None, "missing", (
        "No Unreal Engine 5.9 (AgentEditor or UnrealEditor) binary was found. "
        f"Build or install {FORK_URL}, set ANGELO_UNREAL_EDITOR, or configure it in Preferences > Add-ons > Angelo."
    )


def resolve_project_path(override="", environ=None):
    """Return trusted ``.uproject`` override from Preferences or ``ANGELO_UNREAL_PROJECT``, else empty string."""
    if isinstance(override, str) and override.strip():
        return override.strip()
    env = os.environ if environ is None else environ
    return str(env.get("ANGELO_UNREAL_PROJECT", "") or "").strip()


def rhi_flags(rhi_mode="AUTO", platform=None):
    """Command-line graphics RHI flags for the target platform."""
    plat = platform_key(platform)
    mode = str(rhi_mode or "AUTO").upper()
    if mode == "AUTO":
        if plat == "win32":
            return ["-d3d12"]
        if plat == "linux":
            return ["-Vulkan"]
        return []   # macOS defaults to Metal.
    if mode == "METAL":
        return ["-metal"] if plat == "darwin" else []
    if mode == "D3D12":
        return ["-d3d12"] if plat == "win32" else []
    if mode == "VULKAN":
        return ["-Vulkan"]
    return []


def build_launch_args(executable, project_path, *, width=960, height=540, presets=DEFAULT_PRESETS,
                      low_memory=True, texture_pool_mb=1024, idle_hz=15, rhi="AUTO",
                      ddc_path="", log_path="", platform=None, extra_plugins=()):
    """Build exact ``subprocess.Popen`` argv for UE 5.9 ``-AgentEditor -RenderOffScreen -AgentEditorCLI``."""
    res_x = max(64, min(8192, int(width)))
    res_y = max(64, min(8192, int(height)))
    pool = max(256, min(16384, int(texture_pool_mb)))
    hz = max(0, min(120, int(idle_hz)))
    argv = [
        str(executable),
        str(project_path),
        "-AgentEditor",
        "-RenderOffScreen",
        "-NoSound",
        "-AgentEditorCLI",
        f"-AgentEditorResponsePrefix={RPC_PREFIX}",
        "-AgentEditorQuitOnEof",
        f"-ResX={res_x}",
        f"-ResY={res_y}",
        f"-AgentEditorIdleHz={hz}",
        "-unattended",
        "-nop4",
        "-nosplash",
    ]
    preset_list = [str(p).strip() for p in presets if str(p).strip()]
    if preset_list:
        argv.append("-AgentEditorPreset=" + ",".join(preset_list))
    plugin_list = [str(p).strip() for p in extra_plugins if str(p).strip()]
    if plugin_list:
        argv.append("-AgentEditorPlugins=" + ",".join(plugin_list))
    if low_memory:
        argv.append("-AgentEditorLowMem")
        argv.append(f"-AgentEditorTexturePoolMB={pool}")
    argv.extend(rhi_flags(rhi, platform=platform))
    if ddc_path and len(str(ddc_path)) <= MAX_DDC_PATH_CHARS:
        argv.append(f"-LocalDataCachePath={ddc_path}")
    if log_path:
        argv.append(f"-ABSLog={log_path}")
    return argv


def quality_cvars(quality_mode, *, use_hardware_ray_tracing=False, screen_percentage=100, path_tracer_samples=32):
    """Console commands configuring UE 5.9 Lumen / MegaLights / Path Tracer for the selected quality preset."""
    mode = str(quality_mode or "LUMEN_REALTIME").upper()
    sp = max(25, min(200, int(screen_percentage)))
    hwrt = 1 if use_hardware_ray_tracing else 0
    if mode == "PATH_TRACER":
        samples = max(1, min(4096, int(path_tracer_samples)))
        return [
            "DisableAllScreenMessages",
            "r.PathTracing.Enable 1",
            f"r.PathTracing.SamplesPerPixel {samples}",
            f"r.ScreenPercentage {sp}",
            "viewmode pathtracing",
        ]
    if mode == "LUMEN_HIGH":
        return [
            "DisableAllScreenMessages",
            "viewmode lit",
            "r.DynamicGlobalIlluminationMethod 1",
            "r.ReflectionMethod 1",
            "r.Lumen.Reflections.Allow 1",
            f"r.Lumen.HardwareRayTracing {hwrt}",
            "r.Lumen.DiffuseIndirect.Allow 1",
            "r.Shadow.Virtual.Enable 1",
            "sg.GlobalIlluminationQuality 3",
            "sg.ReflectionQuality 3",
            "sg.ShadowQuality 3",
            f"r.ScreenPercentage {sp}",
        ]
    return [
        "DisableAllScreenMessages",
        "viewmode lit",
        "r.DynamicGlobalIlluminationMethod 1",
        "r.ReflectionMethod 1",
        "r.Lumen.Reflections.Allow 1",
        f"r.Lumen.HardwareRayTracing {hwrt}",
        "sg.GlobalIlluminationQuality 2",
        "sg.ReflectionQuality 2",
        "sg.ShadowQuality 2",
        f"r.ScreenPercentage {sp}",
    ]


def srgb_rgba_bytes_to_linear_floats(rgba_bytes):
    """Convert tightly packed uint8 sRGB RGBA bytes to linear scene-referred float tuples ``[(r, g, b, a), ...]``."""
    lut = _SRGB_LUT
    out = []
    mv = memoryview(rgba_bytes)
    n = len(mv)
    for i in range(0, n - 3, 4):
        out.append((lut[mv[i]], lut[mv[i + 1]], lut[mv[i + 2]], mv[i + 3] / 255.0))
    return out
