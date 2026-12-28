# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Dynamic Ground-Contact Foot Deformation (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import ast
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

try:
    import numpy as np  # noqa: E402
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_v300_registry as v300,
    action_v400_registry as v400,
    char_sculpt_math as csculpt,
    char_studio_card as cs_card,
)
from angelo_agent.studios.foot_contact import (  # noqa: E402
    detect as fc_detect,
    engines as fc_engines,
    math as fc_math,
    spec as fc_spec,
)

SCENE = "scn:" + "a" * 32 + ":0"
OBJ_HANDLE = "scn:" + "a" * 32 + ":7"


class _FakeHost:
    def __init__(self):
        self.redraws = 0

    def redraw(self):
        self.redraws += 1

    def close(self, _reason):
        pass


class _FakeSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return cs_card.Snapshot(object_name="HeroBody", armature_name="HeroRig", tri_count=12502)

    def apply(self, action, _host, params=None):
        self.calls.append((action, dict(params or {})))
        return (True, "info", f"OK {action}", "")


def _make_foot_mesh(facing="-Y", side_sign=1.0, nx=21, ny=31):
    """Build a realistic 3D synthetic foot mesh (length 24 cm, width 9.5 cm, height 9 cm) with an arched sole."""
    xs = np.linspace(-0.0475, 0.0475, nx)
    ys = np.linspace(-0.12, 0.12, ny)  # -0.12 = toes, +0.12 = heel for -Y facing
    zs = np.linspace(0.0, 0.09, 9)
    verts = []
    for x in xs:
        for y in ys:
            t = (0.12 - y) / 0.24  # 0 heel -> 1 toe
            u = (x * side_sign) / 0.0475  # -1 medial -> +1 lateral
            # Natural hallux asymmetry: medial edge extends ~1 cm further distally than lateral edge.
            toe_cutoff = -0.125 if u < -0.2 else (-0.105 if u > 0.35 else -0.118)
            if y < toe_cutoff:
                continue
            arch_z = 0.014 * math.exp(-0.5 * ((t - 0.44) / 0.14) ** 2) * max(0.0, min(1.0, (0.2 - u) / 0.9))
            max_z = 0.09 * (1.0 - 0.68 * (t ** 1.25))
            for z in zs:
                if arch_z <= z <= max_z + 0.005:
                    verts.append((x, y, z))
    v = np.asarray(verts, dtype=np.float64)
    if facing == "+Y":
        v = np.column_stack([-v[:, 0], -v[:, 1], v[:, 2]])
    elif facing == "+X":
        v = np.column_stack([-v[:, 1], v[:, 0], v[:, 2]])
    elif facing == "-X":
        v = np.column_stack([v[:, 1], -v[:, 0], v[:, 2]])
    edges = np.array([[i, i + 1] for i in range(len(v) - 1)], dtype=np.int32)
    return v, edges


def _make_bilateral_humanoid(nx_l=17, ny_l=25, nx_r=17, ny_r=25, *, yaw_deg=0.0, raised_arm=False):
    """Build a synthetic bilateral upright humanoid with disconnected L/R foot components + legs/torso/arms."""
    base_l, _ = _make_foot_mesh(facing="-Y", side_sign=1.0, nx=nx_l, ny=ny_l)
    left_f = base_l.copy()
    left_f[:, 0] += 0.11
    left_f[:, 1] -= 0.05  # soles project forward (-Y) from ankles

    base_r, _ = _make_foot_mesh(facing="-Y", side_sign=-1.0, nx=nx_r, ny=ny_r)
    right_f = base_r.copy()
    right_f[:, 0] -= 0.11
    right_f[:, 1] -= 0.05

    n_l = len(left_f)
    n_r = len(right_f)
    e_l = np.array([[i, i + 1] for i in range(n_l - 1)], dtype=np.int32)
    e_r = np.array([[n_l + i, n_l + i + 1] for i in range(n_r - 1)], dtype=np.int32)

    # Legs, torso, head, and wide outstretched T-pose arms (optionally asymmetric raised arm on +X).
    xs_arm = np.linspace(-0.70, 0.70, 29)
    arms = [[x, 0.0, 1.38] for x in xs_arm]
    if raised_arm:
        # One huge arm reaching far out on +X (+1.10 m) to stress-test arm-bbox bias (M11).
        for x in np.linspace(0.72, 1.15, 25):
            arms.append([x, 0.0, 1.55])
    legs_torso = []
    for z in np.linspace(0.14, 1.65, 24):
        for sx in (-0.11, 0.11):
            legs_torso.append([sx, 0.0, z])
            legs_torso.append([sx, 0.05, z])
    upper = np.vstack([np.asarray(legs_torso, dtype=np.float64), np.asarray(arms, dtype=np.float64)])
    n_u = len(upper)
    e_u = np.array([[n_l + n_r + i, n_l + n_r + i + 1] for i in range(n_u - 1)], dtype=np.int32)

    body = np.vstack([left_f, right_f, upper])
    edges = np.vstack([e_l, e_r, e_u])
    if abs(yaw_deg) > 1e-6:
        rad = math.radians(yaw_deg)
        c, s = math.cos(rad), math.sin(rad)
        rx = body[:, 0] * c - body[:, 1] * s
        ry = body[:, 0] * s + body[:, 1] * c
        body = np.column_stack([rx, ry, body[:, 2]])
    return body, edges


class TestFootContactContractsAndHygiene(unittest.TestCase):
    def test_no_numpy_and_no_blender_at_import(self):
        mods = (
            "angelo_agent.studios.foot_contact",
            "angelo_agent.studios.foot_contact.spec",
            "angelo_agent.studios.foot_contact.detect",
            "angelo_agent.studios.foot_contact.math",
            "angelo_agent.studios.foot_contact.engines",
            "angelo_agent.studios.foot_contact.engine_unity",
            "angelo_agent.studios.foot_contact.engine_godot",
            "angelo_agent.studios.foot_contact.engine_unreal",
            "angelo_agent.studios.foot_contact.engine_threejs",
            "angelo_agent.char_studio_card",
        )
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            + "".join(f"import {m}\n" for m in mods)
            + "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_spdx_headers_and_no_star_imports(self):
        fc_dir = ADDON_PARENT / "angelo_agent" / "studios" / "foot_contact"
        for path in sorted(fc_dir.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
            for node in ast.walk(ast.parse(text, filename=str(path))):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"star import in {path.name}")

    def test_schema_registration_rules_and_aliases(self):
        self.assertIn("char_foot_contact", action_catalog.ACTION_SCHEMAS)
        self.assertIn("char_foot_contact", v400.V400_SCHEMAS)
        self.assertIn("char_foot_contact", v300.V300_SCHEMAS)

        op = action_catalog.validate_operation({
            "kind": "char_foot_contact",
            "target": SCENE,
            "parameters": {
                "operation": "SETUP_SHAPES", "target_object": OBJ_HANDLE,
                "mode": "SPLIT_4", "toe_splay": 0.9, "arch_flatten": 0.8,
            },
        })
        self.assertEqual(op["parameters"]["mode"], "SPLIT_4")
        # Nullable timing/margin fields default to None so INSTALL_DRIVERS / BAKE_ANIMATION inherit recipe tuning (M5)!
        self.assertIsNone(op["parameters"]["contact_margin_mm"])
        self.assertIsNone(op["parameters"]["press_depth_mm"])

        # H3: Mutating operations and EXPORT_ENGINE_RUNTIME MUST refuse missing target_object!
        for req_op in ("SETUP_SHAPES", "INSTALL_DRIVERS", "BAKE_ANIMATION", "REMOVE", "EXPORT_ENGINE_RUNTIME"):
            with self.assertRaises(ValueError, msg=f"{req_op} must require target_object"):
                action_catalog.validate_operation({
                    "kind": "char_foot_contact", "target": SCENE,
                    "parameters": {"operation": req_op, "output_dir": "/tmp/out"},
                })

        # EXPORT_ENGINE_RUNTIME requires output_dir
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "char_foot_contact", "target": SCENE,
                "parameters": {"operation": "EXPORT_ENGINE_RUNTIME", "target_object": OBJ_HANDLE},
            })
        # frame_end < frame_start refused
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "char_foot_contact", "target": SCENE,
                "parameters": {"operation": "BAKE_ANIMATION", "target_object": OBJ_HANDLE, "frame_start": 30, "frame_end": 10},
            })
        # Read-only allowlist contains INSPECT and written_references is empty for INSPECT!
        from angelo_agent.agent_catalog_examples import READ_ONLY_OP_VALUES
        self.assertIn("INSPECT", READ_ONLY_OP_VALUES["char_foot_contact"][1])
        self.assertEqual(
            action_catalog.written_references({
                "kind": "char_foot_contact", "target": SCENE,
                "parameters": {"operation": "INSPECT", "target_object": OBJ_HANDLE},
            }),
            (),
        )
        # Reference extraction tracks target_object, armature, floor_object
        refs = v400.v400_references({
            "kind": "char_foot_contact",
            "parameters": {"operation": "SETUP_SHAPES", "target_object": "Body", "armature": "Rig", "floor_object": "Floor"},
        })
        self.assertEqual(set(refs), {"Body", "Rig", "Floor"})

        # M4: _raise_if_failed maps non-closed domain codes cleanly and reads receipt 'message'!
        from angelo_agent.refusal_codes import RefusalError
        with self.assertRaises(RefusalError) as ctx:
            v400._raise_if_failed(
                "char_foot_contact", {"parameters": {}},
                {"ok": False, "code": "NOT_CONFIGURED", "message": "Run SETUP_SHAPES first"},
            )
        self.assertEqual(ctx.exception.code, "VALIDATION")
        self.assertIn("SETUP_SHAPES", str(ctx.exception))

    def test_engine_runtime_scripts_manifest_and_threejs_live_execution(self):
        # Test calibrated manifest embedding across 5 cm, 9 cm, and 13 cm ankle heights (C1, C2, C3, H9, H10, M14-M18)!
        for ankle_m, ball_m in ((0.05, 0.018), (0.09, 0.032), (0.13, 0.045)):
            recipe = {
                "mode": "SPLIT_4",
                "facing_axis": "-Y",
                "forward_xy": [0.0, -1.0],
                "ground_z": 0.0,
                "contact_margin_mm": 18.0,
                "press_depth_mm": 5.0,
                "single_support_boost": 1.30,
                "attack_ms": 25.0,
                "release_ms": 110.0,
                "foot_zones": {
                    "L": {
                        "side": "LEFT", "length_m": 0.24, "width_m": 0.095,
                        "foot_bone": "DEF-foot.L", "toe_bone": "DEF-toe.L",
                        "rest_foot_bone_offset_z": ankle_m, "rest_toe_bone_offset_z": ball_m,
                        "shape_keys": {k: f"{p}_L" for k, p in fc_spec.SPLIT_4_ZONE_KEYS},
                        "anchors_local": {"heel": [0.09, 0.09, 0.0], "ball": [0.09, -0.05, 0.0], "toes": [0.09, -0.10, 0.0]},
                    },
                    "R": {
                        "side": "RIGHT", "length_m": 0.24, "width_m": 0.095,
                        "foot_bone": "DEF-foot.R", "toe_bone": "DEF-toe.R",
                        "rest_foot_bone_offset_z": ankle_m, "rest_toe_bone_offset_z": ball_m,
                        "shape_keys": {k: f"{p}_R" for k, p in fc_spec.SPLIT_4_ZONE_KEYS},
                        "anchors_local": {"heel": [-0.09, 0.09, 0.0], "ball": [-0.09, -0.05, 0.0], "toes": [-0.09, -0.10, 0.0]},
                    },
                },
            }
            manifest = fc_engines.build_foot_contact_manifest("Hero", recipe)
            self.assertEqual(manifest["feet"]["L"]["anchor_space"], "MESH_LOCAL")
            self.assertAlmostEqual(manifest["runtime_defaults"]["left_heel_offset_m"], ankle_m, places=5)
            self.assertAlmostEqual(manifest["runtime_defaults"]["left_ball_offset_m"], ball_m, places=5)
            self.assertAlmostEqual(manifest["runtime_defaults"]["contact_margin_m"], 0.018, places=5)

            unity_cs = fc_engines.generate_unity_foot_contact_cs(manifest)
            godot_gd = fc_engines.generate_godot_foot_contact_gd(manifest)
            ue_h = fc_engines.generate_unreal_foot_contact_h(manifest)
            ue_cpp = fc_engines.generate_unreal_foot_contact_cpp(manifest)
            three_js = fc_engines.generate_threejs_foot_contact_js(manifest)

            # Verify measured offsets, tuned params, normalized bone matching (B5), and character-scoped self-exclusion (B6)!
            self.assertIn(f"{ankle_m:.5f}f", unity_cs)
            self.assertIn("LoadManifest", unity_cs)
            self.assertIn("NormBoneName", unity_cs)
            self.assertIn("Physics.RaycastNonAlloc", unity_cs)
            self.assertIn("bool animIsSelfOrAncestor =", unity_cs)
            self.assertIn("ignoreSelfRoot = animIsSelfOrAncestor ? humanoidAnimator.transform : transform;", unity_cs)
            self.assertNotIn("transform.root", unity_cs)
            self.assertIn("GetBlendShapeFrameWeight", unity_cs)
            self.assertNotIn("[ExecuteAlways]", unity_cs)

            self.assertIn(f"{ankle_m:.5f}", godot_gd)
            self.assertIn("apply_manifest", godot_gd)
            self.assertIn("func _norm_bone(", godot_gd)
            self.assertIn("func _resolve_character_root(", godot_gd)
            self.assertIn("q.exclude = _self_rids", godot_gd)
            self.assertIn("func _physics_process(", godot_gd)
            self.assertIn("skeleton.global_transform.basis.z", godot_gd)
            self.assertNotIn("@tool", godot_gd)
            self.assertIn("func _set_bs(shape_name: String", godot_gd)

            self.assertIn("TWeakObjectPtr<USkeletalMeshComponent>", ue_h)
            self.assertIn(f"{ankle_m * 100.0:.3f}f", ue_h)
            self.assertIn("LoadManifestJson", ue_h)
            self.assertIn('#include "GameFramework/Actor.h"', ue_cpp)
            self.assertIn("MatchBoneNormalized", ue_cpp)
            self.assertIn("DoesSocketExist", ue_cpp)
            self.assertIn("GetComponents<USkeletalMeshComponent>", ue_cpp)
            self.assertIn("ParseFlatJsonString", ue_cpp)
            self.assertIn("return 0.f; // Missed ground trace means airborne", ue_cpp)
            # N4 / N6 / Low: Compile & execute the REAL generated UE5 C++ code with clang++/g++!
            cxx = shutil.which("clang++") or shutil.which("g++")
            if cxx and abs(ankle_m - 0.09) < 1e-6:
                self._compile_and_run_unreal_cpp(cxx, ue_h, ue_cpp)

            self.assertIn(f"{ankle_m:.5f}", three_js)
            self.assertIn("applyManifest", three_js)
            self.assertIn("getWorldPosition", three_js)
            self.assertIn("static _normBone(", three_js)

            # Execute generated Three.js ES module LIVE in Node.js:
            # B5: DO NOT pass opts.bones manually — let _autoBindBones match GLTFLoader-sanitized names
            # ('DEF-footL' -> 'DEF-foot.L', 'mixamorigLeftFoot' -> 'mixamorig:LeftFoot')!
            if shutil.which("node"):
                with tempfile.TemporaryDirectory(prefix="angelo_fc_js_") as td:
                    mod_path = Path(td) / "angelo_foot_contact_threejs.mjs"
                    mod_path.write_text(three_js, encoding="utf-8")
                    driver = f"""
import {{ AngeloFootContactDeformer }} from {str(mod_path)!r};
class Vec3 {{
  constructor(x, y, z) {{ this.x = x; this.y = y; this.z = z; }}
  clone() {{ return new Vec3(this.x, this.y, this.z); }}
  copy(o) {{ this.x = o.x; this.y = o.y; this.z = o.z; return this; }}
}}
function makeBone(name, localY, worldY, worldZ = 0) {{
  return {{
    name, isBone: true,
    position: new Vec3(0, localY, 0),
    getWorldPosition(out) {{ out.x = 0; out.y = worldY; out.z = worldZ; return out; }},
  }};
}}
function makeMesh(skelBones) {{
  const keys = ["Angelo_FootHeelSquash_L", "Angelo_FootBallSquash_L", "Angelo_FootArchFlatten_L", "Angelo_FootToeSplay_L",
                "Angelo_FootHeelSquash_R", "Angelo_FootBallSquash_R", "Angelo_FootArchFlatten_R", "Angelo_FootToeSplay_R"];
  const dict = Object.fromEntries(keys.map((k, i) => [k, i]));
  return {{ morphTargetDictionary: dict, morphTargetInfluences: new Array(keys.length).fill(0), skeleton: {{ bones: skelBones }} }};
}}
// GLTFLoader strips dots from Blender bone names: DEF-foot.L -> DEF-footL, DEF-toe.L -> DEF-toeL!
const skelBones = [
  makeBone("DEF-footL", 0.45, {ankle_m}, 0.0),
  makeBone("DEF-toeL", 0.12, {ball_m}, -0.10),
  makeBone("DEF-footR", 0.45, {ankle_m} + 0.15, 0.0),
  makeBone("DEF-toeR", 0.12, {ball_m} + 0.15, -0.10),
];
const bodyMesh = makeMesh(skelBones);
const sockMesh = makeMesh(skelBones);
const root = {{
  updateMatrixWorld() {{}},
  traverse(fn) {{ fn(root); fn(bodyMesh); fn(sockMesh); }},
}};
// Auto-bind with ZERO manual opts.bones!
const def = new AngeloFootContactDeformer(root, {{ manifest: {json.dumps(manifest)}, attackS: 0, releaseS: 0 }});
def.update(1 / 60);
const lHeelBody = bodyMesh.morphTargetInfluences[0];
const lHeelSock = sockMesh.morphTargetInfluences[0];
const rHeelBody = bodyMesh.morphTargetInfluences[4];
if (!(lHeelBody > 0.75 && Math.abs(lHeelBody - lHeelSock) < 1e-6 && rHeelBody < 0.01)) {{
  console.error("AUTOBIND_PLANTED_FAIL", {{ lHeelBody, lHeelSock, rHeelBody }});
  process.exit(2);
}}
// Namespace-stripped Mixamo bone auto-bind: manifest 'mixamorig:LeftFoot' vs imported 'LeftFoot'!
const mixBones = [makeBone("LeftFoot", 0.45, {ankle_m}, 0.0), makeBone("LeftToeBase", 0.12, {ball_m}, -0.10)];
const mixMesh = makeMesh(mixBones);
const mixManifest = {{ runtime_defaults: {{ left_foot_bone: "mixamorig:LeftFoot", left_toe_bone: "mixamorig:LeftToeBase", left_heel_offset_m: {ankle_m}, left_ball_offset_m: {ball_m} }} }};
const mixDef = new AngeloFootContactDeformer(mixMesh, {{ manifest: mixManifest, attackS: 0, releaseS: 0 }});
mixDef.update(1 / 60);
if (!(mixMesh.morphTargetInfluences[0] > 0.75)) {{
  console.error("NAMESPACE_AUTOBIND_FAIL", mixMesh.morphTargetInfluences[0]);
  process.exit(4);
}}
// C2: Character jumping at Y = -50 with missed ray (sampleFloorY => null) MUST stay 0.0!
const bonesAir = {{
  footL: makeBone("DEF-footL", 0.45, -50.0, 0.0),
  toeL: makeBone("DEF-toeL", 0.12, -50.0, -0.10),
}};
const defAir = new AngeloFootContactDeformer(bodyMesh, {{ bones: bonesAir, sampleFloorY: () => null, attackS: 0, releaseS: 0 }});
defAir.update(1 / 60);
if (bodyMesh.morphTargetInfluences[0] !== 0) {{
  console.error("RAY_MISS_BELOW_ZERO_FAIL", bodyMesh.morphTargetInfluences[0]);
  process.exit(3);
}}
console.log("THREEJS_EXEC_OK");
"""
                    proc = subprocess.run(["node", "--input-type=module", "-e", driver], capture_output=True, text=True, check=False)
                    self.assertEqual(proc.returncode, 0, f"Three.js runtime check failed: {proc.stderr}\n{proc.stdout}")
                    self.assertIn("THREEJS_EXEC_OK", proc.stdout)

    def _compile_and_run_unreal_cpp(self, cxx, ue_h, ue_cpp):
        """Compile and execute verbatim generated UE5 C++ across multiple frames (N4, N6, Low manifest/namespace)."""
        core_h = r'''#pragma once
#include <algorithm>
#include <cassert>
#include <cctype>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

using int32 = int;
using TCHAR = char;
#define TEXT(x) x
#define UCLASS(...)
#define GENERATED_BODY()
#define UPROPERTY(...)
#define UFUNCTION(...)
#define SCENE_QUERY_STAT(x) #x
#define INDEX_NONE (-1)
#define TG_PostPhysics 0
#define ECC_Visibility 0
#define UE_LOG(Cat, Verb, Fmt, ...) do { ++gUeWarnCount; } while (0)
extern int gUeWarnCount;

namespace ESearchCase { enum Type { CaseSensitive, IgnoreCase }; }
namespace ESearchDir { enum Type { FromStart, FromEnd }; }
enum ELevelTick { LEVELTICK_All = 0 };
struct FActorComponentTickFunction {};

struct FChar {
    static bool IsAlnum(TCHAR c) { return std::isalnum(static_cast<unsigned char>(c)) != 0; }
    static bool IsDigit(TCHAR c) { return std::isdigit(static_cast<unsigned char>(c)) != 0; }
    static TCHAR ToLower(TCHAR c) { return static_cast<TCHAR>(std::tolower(static_cast<unsigned char>(c))); }
};
struct FCString { static float Atof(const TCHAR* s) { return std::strtof(s, nullptr); } };
struct FMath {
    static float Clamp(float v, float lo, float hi) { return std::max(lo, std::min(hi, v)); }
    static float Max(float a, float b) { return std::max(a, b); }
    static float Exp(float x) { return std::exp(x); }
    static float Sqrt(float x) { return std::sqrt(x); }
};
struct FVector {
    float X = 0.f, Y = 0.f, Z = 0.f;
    static const FVector ZeroVector;
    FVector() = default;
    FVector(float x, float y, float z) : X(x), Y(y), Z(z) {}
    FVector operator+(const FVector& o) const { return {X + o.X, Y + o.Y, Z + o.Z}; }
    FVector operator-(const FVector& o) const { return {X - o.X, Y - o.Y, Z - o.Z}; }
    FVector operator*(float s) const { return {X * s, Y * s, Z * s}; }
    bool Normalize() {
        float l = std::sqrt(X * X + Y * Y + Z * Z);
        if (l < 1e-6f) return false;
        X /= l; Y /= l; Z /= l; return true;
    }
};
inline const FVector FVector::ZeroVector{0.f, 0.f, 0.f};

struct FString {
    std::string S;
    FString() = default;
    FString(const TCHAR* s) : S(s ? s : "") {}
    FString(std::string s) : S(std::move(s)) {}
    void Reserve(int32 n) { S.reserve(static_cast<size_t>(std::max(0, n))); }
    int32 Len() const { return static_cast<int32>(S.size()); }
    bool IsEmpty() const { return S.empty(); }
    void AppendChar(TCHAR c) { S.push_back(c); }
    TCHAR operator[](int32 i) const { return S[static_cast<size_t>(i)]; }
    const TCHAR* operator*() const { return S.c_str(); }
    auto begin() const { return S.begin(); }
    auto end() const { return S.end(); }
    bool operator==(const FString& o) const { return S == o.S; }
    bool FindLastChar(TCHAR ch, int32& idx) const {
        auto p = S.rfind(ch);
        if (p == std::string::npos) { idx = INDEX_NONE; return false; }
        idx = static_cast<int32>(p); return true;
    }
    int32 Find(const FString& sub, ESearchCase::Type = ESearchCase::CaseSensitive,
               ESearchDir::Type = ESearchDir::FromStart, int32 start = 0) const {
        auto p = S.find(sub.S, static_cast<size_t>(std::max(0, start)));
        return p == std::string::npos ? INDEX_NONE : static_cast<int32>(p);
    }
    FString Mid(int32 pos) const { return FString(pos < Len() ? S.substr(static_cast<size_t>(pos)) : ""); }
    FString Left(int32 count) const { return FString(S.substr(0, static_cast<size_t>(std::max(0, count)))); }
    FString TrimStart() const {
        size_t i = 0;
        while (i < S.size() && std::isspace(static_cast<unsigned char>(S[i]))) ++i;
        return FString(S.substr(i));
    }
    static FString Printf(const TCHAR* fmt, ...) {
        char buf[512];
        va_list ap; va_start(ap, fmt); std::vsnprintf(buf, sizeof(buf), fmt, ap); va_end(ap);
        return FString(buf);
    }
};
struct FName {
    std::string S;
    FName() = default;
    FName(const TCHAR* s) : S(s ? s : "") {}
    bool IsNone() const { return S.empty(); }
    FString ToString() const { return FString(S); }
    bool operator==(const FName& o) const { return S == o.S; }
    bool operator<(const FName& o) const { return S < o.S; }
};
inline const FName NAME_None{};

template <typename T>
struct TArray {
    std::vector<T> V;
    int32 Num() const { return static_cast<int32>(V.size()); }
    T& operator[](int32 i) { return V[static_cast<size_t>(i)]; }
    const T& operator[](int32 i) const { return V[static_cast<size_t>(i)]; }
    void Add(const T& x) { V.push_back(x); }
    void AddUnique(const T& x) { if (!Contains(x)) V.push_back(x); }
    bool Contains(const T& x) const { return std::find(V.begin(), V.end(), x) != V.end(); }
    auto begin() { return V.begin(); }
    auto end() { return V.end(); }
    auto begin() const { return V.begin(); }
    auto end() const { return V.end(); }
};
template <typename T>
struct TWeakObjectPtr {
    T* Ptr = nullptr;
    TWeakObjectPtr& operator=(T* p) { Ptr = p; return *this; }
    void Reset() { Ptr = nullptr; }
    bool IsValid() const { return Ptr != nullptr; }
    T* Get() const { return Ptr; }
};
'''
        actor_comp_h = r'''#pragma once
#include "CoreMinimal.h"
class AActor;
class UWorld;
struct FPrimaryComponentTick { bool bCanEverTick = false; int TickGroup = 0; };
class UActorComponent {
public:
    using Super = UActorComponent;
    FPrimaryComponentTick PrimaryComponentTick;
    AActor* OwnerPtr = nullptr;
    UWorld* WorldPtr = nullptr;
    AActor* GetOwner() const { return OwnerPtr; }
    UWorld* GetWorld() const { return WorldPtr; }
    virtual ~UActorComponent() = default;
    virtual void TickComponent(float, ELevelTick, FActorComponentTickFunction*) {}
};
'''
        skel_h = r'''#pragma once
#include "CoreMinimal.h"
class USkeletalMeshComponent {
public:
    std::map<std::string, FVector> Bones;
    std::map<std::string, float> Morphs;
    bool DoesSocketExist(FName n) const { return Bones.count(n.S) > 0; }
    int32 GetNumBones() const { return static_cast<int32>(Bones.size()); }
    FName GetBoneName(int32 idx) const {
        auto it = Bones.begin(); std::advance(it, idx); return FName(it->first.c_str());
    }
    FVector GetSocketLocation(FName n) const { return Bones.at(n.S); }
    void SetMorphTarget(FName n, float v) { Morphs[n.S] = v; }
};
'''
        world_h = r'''#pragma once
#include "CoreMinimal.h"
class AActor;
struct FHitResult { FVector ImpactPoint; };
struct FCollisionQueryParams {
    FCollisionQueryParams(const char*, bool, const AActor*) {}
};
class UWorld {
public:
    bool bHasFloor = true;
    float FloorZ = 0.f;
    bool LineTraceSingleByChannel(FHitResult& hit, const FVector& start, const FVector& end, int, const FCollisionQueryParams&) const {
        if (!bHasFloor) return false;
        if (FloorZ <= start.Z && FloorZ >= end.Z) {
            hit.ImpactPoint = FVector(start.X, start.Y, FloorZ);
            return true;
        }
        return false;
    }
};
'''
        actor_h = r'''#pragma once
#include "CoreMinimal.h"
#include "Components/SkeletalMeshComponent.h"
class AActor {
public:
    FString Name = TEXT("HeroActor");
    FVector Forward{1.f, 0.f, 0.f};
    std::vector<USkeletalMeshComponent*> SkelComps;
    FString GetName() const { return Name; }
    FVector GetActorForwardVector() const { return Forward; }
    template <typename T>
    void GetComponents(TArray<T*>& out) const {
        for (auto* c : SkelComps) out.Add(c);
    }
};
'''
        harness_cpp = r'''
#include "AngeloFootContactDeformer.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include <iostream>

int gUeWarnCount = 0;

int main() {
    UWorld world;
    world.FloorZ = 0.f;

    // N4 + N6 + Low: Meshes[0] is hair (0 foot bones), Meshes[1] is body with namespace-stripped UE bones & NO toe bone!
    AActor actor;
    USkeletalMeshComponent hair, body;
    body.Bones["DEF-foot_L"] = FVector(0.f, 10.f, 9.0f);
    body.Bones["DEF-foot_R"] = FVector(0.f, -10.f, 25.0f);
    actor.SkelComps = { &hair, &body };

    UAngeloFootContactDeformer comp;
    comp.OwnerPtr = &actor;
    comp.WorldPtr = &world;
    // Low: LoadManifestJson parses scientific notation (5e-05) AND namespaced bone names ('Hero:DEF-foot.L')!
    comp.LoadManifestJson(
        "{\"runtime_defaults\":{\"contact_margin_m\":0.018,\"press_depth_m\":0.005,"
        "\"attack_s\":5e-05,\"release_s\":5e-05,\"left_heel_offset_m\":0.09,"
        "\"left_foot_bone\":\"Hero:DEF-foot.L\",\"right_foot_bone\":\"Hero:DEF-foot.R\"}}"
    );
    assert(std::fabs(comp.AttackSeconds - 5e-05f) < 1e-7f);
    assert(comp.LeftFootBone == FName("Hero:DEF-foot.L"));

    // Frame 1: Left foot planted at Z=9cm (heel offset 9cm => 0cm clearance), Right foot lifted at Z=25cm.
    comp.TickComponent(1.f / 60.f, LEVELTICK_All, nullptr);
    assert(body.Morphs["Angelo_FootHeelSquash_L"] > 0.7f);
    assert(hair.Morphs["Angelo_FootHeelSquash_L"] > 0.7f); // Drives all skeletal meshes!
    assert(body.Morphs["Angelo_FootBallSquash_L"] > 0.7f); // N6: works even without toe bone!
    assert(body.Morphs["Angelo_FootToeSplay_L"] > 0.7f);
    assert(body.Morphs["Angelo_FootHeelSquash_R"] < 0.01f);

    // Frame 2: Lift Left foot to Z=40cm -> MUST drop to ~0 (N4: never freeze on Meshes[0] after Frame 1!).
    body.Bones["DEF-foot_L"] = FVector(0.f, 10.f, 40.0f);
    comp.TickComponent(1.f / 60.f, LEVELTICK_All, nullptr);
    assert(body.Morphs["Angelo_FootHeelSquash_L"] < 0.01f);
    assert(body.Morphs["Angelo_FootBallSquash_L"] < 0.01f);

    // Frame 3: Land Left foot again at Z=8.5cm -> rises back to 1.0!
    body.Bones["DEF-foot_L"] = FVector(0.f, 10.f, 8.5f);
    comp.TickComponent(1.f / 60.f, LEVELTICK_All, nullptr);
    assert(body.Morphs["Angelo_FootHeelSquash_L"] > 0.95f);

    // N4 deferred load retry: mesh initially has 0 bones on Frame 1, then loads bones on Frame 2.
    AActor streamingActor;
    USkeletalMeshComponent lateMesh;
    streamingActor.SkelComps = { &lateMesh };
    UAngeloFootContactDeformer lateComp;
    lateComp.OwnerPtr = &streamingActor;
    lateComp.WorldPtr = &world;
    lateComp.AttackSeconds = 0.f; lateComp.ReleaseSeconds = 0.f;
    int warnsBefore = gUeWarnCount;
    lateComp.TickComponent(1.f / 60.f, LEVELTICK_All, nullptr);
    assert(gUeWarnCount == warnsBefore + 1);
    lateMesh.Bones["foot_l"] = FVector(0.f, 10.f, 9.0f);
    lateComp.TickComponent(1.f / 60.f, LEVELTICK_All, nullptr);
    assert(lateMesh.Morphs["Angelo_FootHeelSquash_L"] > 0.7f);

    std::cout << "UE5_CPP_EXEC_OK\n";
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix="angelo_fc_ue_") as td:
            root = Path(td)
            inc = root / "include"
            (inc / "Components").mkdir(parents=True)
            (inc / "Engine").mkdir(parents=True)
            (inc / "GameFramework").mkdir(parents=True)
            (inc / "CoreMinimal.h").write_text(core_h, encoding="utf-8")
            (inc / "AngeloFootContactDeformer.generated.h").write_text("#pragma once\n", encoding="utf-8")
            (inc / "Components/ActorComponent.h").write_text(actor_comp_h, encoding="utf-8")
            (inc / "Components/SkeletalMeshComponent.h").write_text(skel_h, encoding="utf-8")
            (inc / "Engine/World.h").write_text(world_h, encoding="utf-8")
            (inc / "GameFramework/Actor.h").write_text(actor_h, encoding="utf-8")
            (root / "AngeloFootContactDeformer.h").write_text(ue_h, encoding="utf-8")
            (root / "AngeloFootContactDeformer.cpp").write_text(ue_cpp, encoding="utf-8")
            (root / "harness.cpp").write_text(harness_cpp, encoding="utf-8")
            exe = root / "ue_test"
            comp = subprocess.run(
                [cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{inc}", f"-I{root}",
                 str(root / "AngeloFootContactDeformer.cpp"), str(root / "harness.cpp"), "-o", str(exe)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(comp.returncode, 0, f"UE5 C++ compile failed:\n{comp.stderr}\n{comp.stdout}")
            run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, f"UE5 C++ runtime check failed:\n{run.stderr}\n{run.stdout}")
            self.assertIn("UE5_CPP_EXEC_OK", run.stdout)

    def test_foot_contact_i18n_scanner_and_recursive_pot_discovery(self):
        """N5: foot_contact UI modules pass the i18n scanner cleanly and are discovered by extract_pot."""
        i18n_root = ROOT / "scripts/angelo"
        if str(i18n_root) not in sys.path:
            sys.path.insert(0, str(i18n_root))
        from i18n import scan as i18n_scan  # noqa: E402
        fc_dir = ROOT / "scripts/addons_core/angelo_agent/studios/foot_contact"
        for fname in ("ui.py", "card_bridge.py"):
            src_txt = (fc_dir / fname).read_text(encoding="utf-8")
            findings, marked = i18n_scan.scan(src_txt, f"studios/foot_contact/{fname}", net=True)
            self.assertEqual(findings, [], f"Untranslatable UI strings in {fname}: {findings}")
            self.assertTrue(len(marked) > 0, f"Expected marked messages in {fname}")
        ep_txt = (i18n_root / "i18n/extract_pot.py").read_text(encoding="utf-8")
        self.assertIn('.rglob("*.py")', ep_txt)
        # R1: All three F3 operator classes define explicit bl_description so extract_pot extracts their tooltips!
        ui_txt = (fc_dir / "ui.py").read_text(encoding="utf-8")
        self.assertEqual(ui_txt.count("bl_description = "), 3)

    def test_char_studio_card_defaults_backward_compatible_and_exposes_foot_contact(self):
        src = _FakeSource()
        card = cs_card.CharStudioCard(src)
        host = _FakeHost()
        # M15: toe_splay defaults to 0.0 so Apply Extremity Detail stays 100% backward compatible!
        self.assertEqual(card.toe_splay, 0.0)
        card.act("toggle_ext", None, host)
        self.assertTrue(card.ext_open)
        card.act("apply_extremity", None, host)
        self.assertEqual(src.calls[-1][0], "apply_extremity")
        self.assertEqual(src.calls[-1][1]["toe_splay"], 0.0)
        card.act("setup_foot_contact", None, host)
        self.assertEqual(src.calls[-1][0], "setup_foot_contact")
        self.assertFalse(src.calls[-1][1]["toe_splay_edited"])
        card.act("bake_foot_contact", None, host)
        self.assertEqual(src.calls[-1][0], "bake_foot_contact")
        card.act("export_foot_contact", None, host)
        self.assertEqual(src.calls[-1][0], "export_foot_contact")


@unittest.skipUnless(HAS_NUMPY, "requires numpy")
class TestFootContactBiomechanics(unittest.TestCase):
    def test_split_4_zone_deformations_and_floor_proof_above_and_at_sole(self):
        verts, edges = _make_foot_mesh(facing="-Y", side_sign=1.0)
        # Test BOTH ground_z = 0.0 AND ground_z raised 5 mm and 15 mm ABOVE sole (H4: zero inversion & zero dip)!
        for gz in (0.0, 0.005, 0.015):
            res = fc_math.build_foot_contact_shapes(verts, edges, {
                "mode": "SPLIT_4",
                "side": "LEFT",
                "facing_axis": "-Y",
                "ground_z": gz,
                "plantar_load": 1.0,
                "arch_flatten": 1.0,
                "toe_splay": 1.0,
                "grip": 0.30,
            })
            shapes = res["shapes"]
            deltas = {k: sv - verts for k, sv in shapes.items()}
            # Every single zone MUST compress strictly downward or zero (dz <= 0: zero upward triple-lift inversion)!
            for name, d in deltas.items():
                self.assertTrue(np.all(np.isfinite(d)), f"{name} has non-finite deltas")
                self.assertLessEqual(float(np.max(d[:, 2])), 1e-9, f"{name} lifted vertices upward at gz={gz}")

            # Exhaustively check every weight combination in {0.0, 0.5, 1.0}^4: zero floor dip for verts starting >= gz!
            above = verts[:, 2] >= gz - 1e-9
            d_list = list(deltas.values())
            for w0 in (0.0, 0.5, 1.0):
                for w1 in (0.0, 0.5, 1.0):
                    for w2 in (0.0, 0.5, 1.0):
                        for w3 in (0.0, 0.5, 1.0):
                            z_eval = verts[:, 2] + w0 * d_list[0][:, 2] + w1 * d_list[1][:, 2] + w2 * d_list[2][:, 2] + w3 * d_list[3][:, 2]
                            self.assertGreaterEqual(float(np.min(z_eval[above])), gz - 1e-6)
                            self.assertLessEqual(float(np.max(z_eval - verts[:, 2])), 1e-9)

        # Biomechanical assertions on resting ground_z = 0.0
        res = fc_math.build_foot_contact_shapes(verts, edges, {
            "mode": "SPLIT_4", "side": "LEFT", "facing_axis": "-Y", "ground_z": 0.0,
            "plantar_load": 1.0, "arch_flatten": 1.0, "toe_splay": 1.0, "grip": 0.30,
        })
        shapes = res["shapes"]
        heel_v = shapes["Angelo_FootHeelSquash_L"]
        heel_zone = verts[:, 1] > 0.05
        toe_zone = verts[:, 1] < -0.08
        self.assertGreater(float(np.max(np.linalg.norm(heel_v[heel_zone] - verts[heel_zone], axis=1))), 0.002)
        self.assertLess(float(np.max(np.linalg.norm(heel_v[toe_zone] - verts[toe_zone], axis=1))), 0.0005)

        ball_v = shapes["Angelo_FootBallSquash_L"]
        ball_zone = (verts[:, 1] < -0.02) & (verts[:, 1] > -0.08)
        self.assertGreater(float(np.max(np.linalg.norm(ball_v[ball_zone] - verts[ball_zone], axis=1))), 0.002)

        arch_v = shapes["Angelo_FootArchFlatten_L"]
        medial_arch = (verts[:, 1] > -0.02) & (verts[:, 1] < 0.05) & (verts[:, 0] < -0.01) & (verts[:, 2] < 0.04)
        self.assertLess(float(np.mean(arch_v[medial_arch, 2] - verts[medial_arch, 2])), -0.002)
        self.assertLess(float(np.mean(arch_v[toe_zone, 1] - verts[toe_zone, 1])), -0.001)

        splay_v = shapes["Angelo_FootToeSplay_L"]
        hallux = toe_zone & (verts[:, 0] < -0.025)
        pinky = toe_zone & (verts[:, 0] > 0.025)
        self.assertLess(float(np.mean(splay_v[hallux, 0] - verts[hallux, 0])), -0.001)
        self.assertGreater(float(np.mean(splay_v[pinky, 0] - verts[pinky, 0])), 0.002)
        toe_w_delta = float(np.ptp(splay_v[toe_zone, 0]) - np.ptp(verts[toe_zone, 0]))
        mid_zone = (verts[:, 1] > -0.01) & (verts[:, 1] < 0.05)
        mid_delta = float(np.ptp(splay_v[mid_zone, 0]) - np.ptp(verts[mid_zone, 0]))
        self.assertGreater(toe_w_delta, 0.003)
        self.assertGreater(toe_w_delta, mid_delta * 3.0)

    def test_facing_axes_side_inference_and_extremity_detail_compat(self):
        for axis in ("-Y", "+Y", "+X", "-X", "AUTO"):
            v, e = _make_foot_mesh(facing=axis, side_sign=1.0)
            res = fc_math.build_foot_contact_shapes(v, e, {"mode": "COMBINED", "side": "LEFT", "facing_axis": axis})
            self.assertIn("Angelo_FootContact_L", res["shapes"])
            self.assertGreater(res["max_displacement_mm"], 2.0)

        # M10: Standalone RIGHT foot with side='BOTH' auto-infers RIGHT from hallux asymmetry!
        vr, er = _make_foot_mesh(facing="-Y", side_sign=-1.0)
        res_r = fc_math.build_foot_contact_shapes(vr, er, {"mode": "COMBINED", "side": "BOTH", "facing_axis": "AUTO"})
        self.assertEqual(list(res_r["foot_zones"].keys()), ["R"])

        # M10: Pair of disconnected standalone feet in one mesh splits into BOTH L and R cleanly!
        vl, _ = _make_foot_mesh(facing="-Y", side_sign=1.0)
        vl[:, 0] += 0.12
        vr2 = vr.copy(); vr2[:, 0] -= 0.12
        pair_v = np.vstack([vl, vr2])
        el = np.array([[i, i + 1] for i in range(len(vl) - 1)], dtype=np.int32)
        er2 = np.array([[len(vl) + i, len(vl) + i + 1] for i in range(len(vr2) - 1)], dtype=np.int32)
        res_pair = fc_math.build_foot_contact_shapes(pair_v, np.vstack([el, er2]), {"mode": "SPLIT_4", "side": "BOTH"})
        self.assertEqual(set(res_pair["foot_zones"].keys()), {"L", "R"})

        # char_extremity_detail default (toe_splay=0) unchanged; toe_splay=0.9 widens toes measurably.
        v, e = _make_foot_mesh(facing="-Y", side_sign=1.0)
        base_out, _ = csculpt.deform_extremity_detail(v, e, {"region": "FEET", "side": "LEFT", "plantar_load": 0.5})
        splay_out, _ = csculpt.deform_extremity_detail(
            v, e, {"region": "FEET", "side": "LEFT", "plantar_load": 0.5, "toe_splay": 0.9, "coupled_arch_flatten": 0.6},
        )
        toe_zone = v[:, 1] < -0.08
        self.assertGreater(float(np.ptp(splay_out[toe_zone, 0])), float(np.ptp(base_out[toe_zone, 0])) + 0.0025)

    def test_auto_facing_unequal_density_oblique_yaw_and_raised_arm(self):
        # H7 & M11: Unequal L/R vertex counts (R has 3x verts of L) + huge asymmetric raised arm on +X!
        body_asym, edges_asym = _make_bilateral_humanoid(nx_l=11, ny_l=15, nx_r=23, ny_r=31, yaw_deg=0.0, raised_arm=True)
        res_asym = fc_math.build_foot_contact_shapes(body_asym, edges_asym, {"mode": "SPLIT_4", "side": "BOTH", "facing_axis": "AUTO"})
        self.assertEqual(res_asym["facing_axis"], "-Y")
        self.assertEqual(set(res_asym["foot_zones"].keys()), {"L", "R"})
        self.assertGreater(res_asym["foot_zones"]["L"]["anchors"]["heel"][0], 0.04)
        self.assertLess(res_asym["foot_zones"]["R"]["anchors"]["heel"][0], -0.04)

        # H7: Oblique 30° and 45° character yaw resolves exact continuous forward_xy!
        for yaw in (30.0, 45.0):
            body_yaw, edges_yaw = _make_bilateral_humanoid(yaw_deg=yaw)
            res_y = fc_math.build_foot_contact_shapes(body_yaw, edges_yaw, {"mode": "SPLIT_4", "side": "BOTH", "facing_axis": "AUTO"})
            self.assertEqual(res_y["facing_axis"], "CUSTOM")
            # Rotating (0, -1) by +yaw CCW gives (sin(yaw), -cos(yaw)).
            exp_fwd = np.array([math.sin(math.radians(yaw)), -math.cos(math.radians(yaw))], dtype=np.float64)
            got_fwd = np.asarray(res_y["forward_xy"], dtype=np.float64)
            self.assertGreater(float(np.dot(exp_fwd, got_fwd)), 0.96, f"yaw={yaw} got={got_fwd} exp={exp_fwd}")
            l_probes = {i for lst in res_y["foot_zones"]["L"]["probe_verts"].values() for i in lst}
            r_probes = {i for lst in res_y["foot_zones"]["R"]["probe_verts"].values() for i in lst}
            self.assertTrue(l_probes.isdisjoint(r_probes))

    def test_contact_curve_solver_gait_velocity_gating_and_missed_ray(self):
        n = 40
        l_heel = np.zeros((n, 3)); l_ball = np.zeros((n, 3)); l_toes = np.zeros((n, 3))
        r_heel = np.zeros((n, 3)); r_ball = np.zeros((n, 3)); r_toes = np.zeros((n, 3))
        for f in range(n):
            if 10 <= f <= 19:
                r_heel[f, 2] = r_ball[f, 2] = r_toes[f, 2] = 0.10
            elif 20 <= f <= 29:
                r_heel[f, 2] = 0.0; r_ball[f, 2] = 0.04; r_toes[f, 2] = 0.055
                l_heel[f, 2] = 0.05; l_ball[f, 2] = 0.0; l_toes[f, 2] = 0.0
            elif f >= 30:
                l_heel[f, 2] = l_ball[f, 2] = l_toes[f, 2] = 0.10

        curves = fc_math.solve_foot_contact_curves(
            {"L": {"heel": l_heel, "ball": l_ball, "toes": l_toes},
             "R": {"heel": r_heel, "ball": r_ball, "toes": r_toes}},
            floor_z_track=0.0, fps=30.0, contact_margin_m=0.014, press_depth_m=0.004,
            single_support_boost=1.25, attack_s=0.030, release_s=0.100, mode="SPLIT_4",
        )
        self.assertEqual(len(curves), 8)
        self.assertGreater(float(curves["Angelo_FootBallSquash_L"][17]), float(curves["Angelo_FootBallSquash_L"][8]) + 0.05)
        self.assertLess(float(curves["Angelo_FootBallSquash_R"][19]), 0.08)
        self.assertGreater(float(curves["Angelo_FootHeelSquash_R"][25]), float(curves["Angelo_FootBallSquash_R"][25]) + 0.3)
        self.assertGreater(float(curves["Angelo_FootToeSplay_L"][26]), float(curves["Angelo_FootHeelSquash_L"][26]) + 0.3)

        # M12: Sliding foot (treadmill/in-place walk) loses load with velocity_gating=True, stays full with False or matching floor_xy!
        slide = np.zeros((10, 3))
        slide[:, 1] = np.linspace(0.0, 0.8, 10)  # 2.4 m/s slide at 30 fps
        c_gated = fc_math.solve_foot_contact_curves({"L": {"heel": slide, "ball": slide, "toes": slide}}, 0.0, fps=30.0, velocity_gating=True)
        c_ungated = fc_math.solve_foot_contact_curves({"L": {"heel": slide, "ball": slide, "toes": slide}}, 0.0, fps=30.0, velocity_gating=False)
        c_platform = fc_math.solve_foot_contact_curves(
            {"L": {"heel": slide, "ball": slide, "toes": slide}}, 0.0, fps=30.0, velocity_gating=True, floor_xy_track=slide[:, :2],
        )
        self.assertLess(float(c_gated["Angelo_FootHeelSquash_L"][-1]), float(c_ungated["Angelo_FootHeelSquash_L"][-1]) - 0.2)
        self.assertAlmostEqual(float(c_platform["Angelo_FootHeelSquash_L"][-1]), float(c_ungated["Angelo_FootHeelSquash_L"][-1]), places=5)

        # Per-pad NaN floor (missed ray below zero) -> 0.0 contact!
        below_zero = np.full((6, 3), -50.0)
        nan_fl = {"L": {"heel": np.full(6, np.nan), "ball": np.full(6, np.nan), "toes": np.full(6, np.nan)}}
        c_miss = fc_math.solve_foot_contact_curves({"L": {"heel": below_zero, "ball": below_zero, "toes": below_zero}}, nan_fl, fps=30.0)
        self.assertAlmostEqual(float(np.max(c_miss["Angelo_FootHeelSquash_L"])), 0.0, places=6)

    def test_bilateral_humanoid_cardinal_auto_facing_and_disjoint_probes(self):
        body_neg_y, edges = _make_bilateral_humanoid()
        rotations = {
            "-Y": lambda v: v.copy(),
            "+Y": lambda v: np.column_stack([-v[:, 0], -v[:, 1], v[:, 2]]),
            "+X": lambda v: np.column_stack([-v[:, 1], v[:, 0], v[:, 2]]),
            "-X": lambda v: np.column_stack([v[:, 1], -v[:, 0], v[:, 2]]),
        }
        for expected_axis, rot in rotations.items():
            vb = rot(body_neg_y)
            res = fc_math.build_foot_contact_shapes(vb, edges, {"mode": "SPLIT_4", "side": "BOTH", "facing_axis": "AUTO"})
            self.assertEqual(res["facing_axis"], expected_axis)
            self.assertEqual(set(res["foot_zones"].keys()), {"L", "R"})
            l_probes = {i for lst in res["foot_zones"]["L"]["probe_verts"].values() for i in lst}
            r_probes = {i for lst in res["foot_zones"]["R"]["probe_verts"].values() for i in lst}
            self.assertTrue(l_probes and r_probes and l_probes.isdisjoint(r_probes))

    def test_multi_island_toenails_and_stacked_shoe_upper_plus_sole(self):
        # B4a: Standalone shoe made of stacked upper + separate rubber sole islands MUST stay ONE foot (not L/R pair)!
        foot_v, foot_e = _make_foot_mesh(facing="-Y", side_sign=1.0, nx=15, ny=21)
        upper = foot_v[foot_v[:, 2] >= 0.018].copy()
        sole = foot_v[foot_v[:, 2] <= 0.014].copy()
        e_up = np.array([[i, i + 1] for i in range(len(upper) - 1)], dtype=np.int32)
        e_so = np.array([[len(upper) + i, len(upper) + i + 1] for i in range(len(sole) - 1)], dtype=np.int32)
        shoe_v = np.vstack([upper, sole])
        shoe_e = np.vstack([e_up, e_so])
        res_shoe = fc_math.build_foot_contact_shapes(shoe_v, shoe_e, {"mode": "SPLIT_4", "side": "BOTH", "facing_axis": "AUTO"})
        self.assertEqual(len(res_shoe["foot_zones"]), 1, "Stacked shoe upper + sole must NOT split into L/R pair")
        # Both upper and sole vertices deform!
        splay_shoe = res_shoe["shapes"][next(k for k in res_shoe["shapes"] if "ToeSplay" in k)]
        self.assertGreater(float(np.max(np.linalg.norm(splay_shoe[:len(upper)] - upper, axis=1))), 0.001)
        self.assertGreater(float(np.max(np.linalg.norm(splay_shoe[len(upper):] - sole, axis=1))), 0.001)

        # B4b: Unrigged bilateral humanoid with separate detached toenail islands on L and R feet!
        body_v, body_e = _make_bilateral_humanoid(nx_l=13, ny_l=19, nx_r=13, ny_r=19)
        n0 = len(body_v)
        # Add 2 detached toenail islands on Left foot (+X) and 2 on Right foot (-X) at distal toe tips.
        nails = []
        nail_edges = []
        cur = n0
        for cx in (0.075, 0.145, -0.075, -0.145):
            pts = np.array([
                [cx - 0.004, -0.155, 0.014], [cx + 0.004, -0.155, 0.014],
                [cx - 0.004, -0.165, 0.014], [cx + 0.004, -0.165, 0.014],
                [cx, -0.160, 0.016], [cx, -0.152, 0.016],
            ], dtype=np.float64)
            nails.append(pts)
            for k in range(len(pts) - 1):
                nail_edges.append([cur + k, cur + k + 1])
            cur += len(pts)
        full_v = np.vstack([body_v] + nails)
        full_e = np.vstack([body_e, np.asarray(nail_edges, dtype=np.int32)])
        res_nails = fc_math.build_foot_contact_shapes(full_v, full_e, {"mode": "SPLIT_4", "side": "BOTH", "facing_axis": "AUTO"})
        self.assertEqual(set(res_nails["foot_zones"].keys()), {"L", "R"})
        # Detached L toenails (indices n0..n0+12) move in Angelo_FootToeSplay_L, R toenails (n0+12..n0+24) move in _R!
        l_nail_disp = float(np.max(np.linalg.norm(res_nails["shapes"]["Angelo_FootToeSplay_L"][n0:n0 + 12] - full_v[n0:n0 + 12], axis=1)))
        r_nail_disp = float(np.max(np.linalg.norm(res_nails["shapes"]["Angelo_FootToeSplay_R"][n0 + 12:] - full_v[n0 + 12:], axis=1)))
        self.assertGreater(l_nail_disp, 0.001, "Detached L toenails were left behind during toe splay")
        self.assertGreater(r_nail_disp, 0.001, "Detached R toenails were left behind during toe splay")

        # N1: Rigged close-stance character (ankles 11 cm apart) with MORE vertices on Right foot AND Right first
        # in vertex order MUST NEVER swap LEFT and RIGHT masks!
        rf_v, rf_e = _make_foot_mesh(facing="-Y", side_sign=-1.0, nx=17, ny=25)  # 425 verts (larger, first!)
        rf_v[:, 0] -= 0.055  # centered at x = -0.055 (11 cm ankle spacing!)
        lf_v, lf_e = _make_foot_mesh(facing="-Y", side_sign=1.0, nx=11, ny=15)   # 165 verts (smaller, second!)
        lf_v[:, 0] += 0.055  # centered at x = +0.055
        torso_v = np.array([
            [-0.10, 0.0, 0.70], [0.10, 0.0, 0.70], [-0.10, 0.05, 1.35], [0.10, 0.05, 1.35],
            [-0.08, 0.02, 0.90], [0.08, 0.02, 0.90], [0.0, 0.0, 1.45],
        ], dtype=np.float64)
        n_rf = len(rf_v)
        n_lf = len(lf_v)
        close_v = np.vstack([rf_v, lf_v, torso_v])
        close_e = np.vstack([
            rf_e,
            lf_e + n_rf,
            np.array([[n_rf + n_lf + i, n_rf + n_lf + i + 1] for i in range(len(torso_v) - 1)], dtype=np.int32),
        ])
        close_anchors = {
            "foot_l": [0.055, 0.04, 0.08], "foot_r": [-0.055, 0.04, 0.08],
            "toe_l": [0.055, -0.09, 0.015], "toe_r": [-0.055, -0.09, 0.015],
        }
        masks_close, _z0, is_sa = fc_detect.detect_foot_masks(close_v, close_e, side="BOTH", bone_anchors=close_anchors)
        self.assertFalse(is_sa)
        by_side = {s: m for s, _sgn, m in masks_close}
        self.assertEqual(set(by_side.keys()), {"LEFT", "RIGHT"})
        self.assertGreater(float(np.median(close_v[by_side["LEFT"], 0])), 0.03, "N1: LEFT mask swapped to RIGHT foot!")
        self.assertLess(float(np.median(close_v[by_side["RIGHT"], 0])), -0.03, "N1: RIGHT mask swapped to LEFT foot!")

        # R4 (unequal-density multi-part shoe pair): Left shoe's upper AND sole are BOTH strictly larger than Right shoe's upper,
        # spaced 24 cm apart (would turn facing sideways & collapse to 1 foot if only comps[0]/comps[1] were checked!).
        ls_dense, _ = _make_foot_mesh(facing="-Y", side_sign=1.0, nx=23, ny=31)
        ls_up = ls_dense[ls_dense[:, 2] >= 0.018].copy(); ls_up[:, 0] += 0.12
        ls_so = ls_dense[ls_dense[:, 2] <= 0.014].copy(); ls_so[:, 0] += 0.12
        rs_base, _ = _make_foot_mesh(facing="-Y", side_sign=-1.0, nx=9, ny=13)
        rs_up = rs_base[rs_base[:, 2] >= 0.018].copy(); rs_up[:, 0] -= 0.12
        rs_so = rs_base[rs_base[:, 2] <= 0.014].copy(); rs_so[:, 0] -= 0.12
        self.assertGreater(len(ls_so), len(rs_up), "Test precondition: both largest islands must belong to Left shoe")
        parts = [ls_up, ls_so, rs_up, rs_so]
        pair_v = np.vstack(parts)
        off = 0
        pair_edges = []
        for pt in parts:
            for k in range(len(pt) - 1):
                pair_edges.append([off + k, off + k + 1])
            off += len(pt)
        pair_masks, _, pair_sa = fc_detect.detect_foot_masks(pair_v, np.asarray(pair_edges, dtype=np.int32), side="BOTH")
        self.assertTrue(pair_sa)
        self.assertEqual({s for s, _, _ in pair_masks}, {"LEFT", "RIGHT"}, "Unequal multi-part shoe pair collapsed to 1 foot!")


if __name__ == "__main__":
    unittest.main()
