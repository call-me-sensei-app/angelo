# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The settings-storage digest clears every evaluation write-back into an original ID.

The stage's owners are never evaluated by the active depsgraph, so a field Blender writes back into
an original (``object_orig->constinv = ...``) differs between the stage and the live owner without
any document change. ``bpy_angelo_settings_write_backs.hh`` clears the fields it lists on a digest
copy. This scan finds every assignment into an ``*orig*`` variable's field in the evaluation
sources, through nested pointers too (``object_orig->soft->last_frame``), so a new write-back fails
here until it is cleared in the header or exempted below with a reason. Each cleared field must be
assigned by the clearing code, not merely named there. The simulation caches an original shares
with its evaluated copy are written through that shared pointer, not an ``*orig*`` name, so every
``PointCache`` field is classified instead: the user's cache settings or the bookkeeping the header
clears. Source-level and dependency-free.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HEADER = ROOT / "source/blender/python/intern/bpy_angelo_settings_write_backs.hh"
SOURCES = ("source/blender/blenkernel/intern", "source/blender/depsgraph/intern", "source/blender/modifiers/intern")

# The original-side variable names the evaluation sources use, by the DNA struct they point to.
VARIABLES = {
    "object_orig": "Object", "psys_orig": "ParticleSystem", "pchan_orig": "bPoseChannel", "mesh_orig": "Mesh",
    "curve_orig": "Curve", "driver_orig": "ChannelDriver", "dvar_orig": "DriverVar", "dtar_orig": "DriverTarget",
    "dmd_orig": "DecimateModifierData", "smd_orig": "SubsurfModifierData|SurfaceDeformModifierData",
    "psmd_orig": "ParticleSystemModifierData", "csmd_orig": "CorrectiveSmoothModifierData",
    "md_orig": "ModifierData", "base_orig": "Base", "orig_data": "constraint data", "ptr_orig": "PointerRNA",
    "point_orig": "MaskSplinePoint", "fcu_orig": "FCurve", "orig": "MultiresReshapeContext.orig",
    "orig_grid": "MDisps", "orig_paint_mask_grid": "GridPaintMask", "nmd_orig": "NodesModifierData",
    "volume_orig": "Volume",
}
# The struct a pointer member leads to, for a write through it (``object_orig->soft->last_frame``).
NESTED = {("Object", "soft"): "SoftBody"}

# Write-backs the digest does not need to clear, each with its reason.
EXEMPT = {
    # Not stored in a .blend, or not a settings owner the digest admits.
    ("object_orig", "runtime"): "Object runtime matrices are not written to files",
    ("md_orig", "error"): "a runtime string the writer never serializes",
    ("base_orig", "flag"): "a view layer's Base, not an Object",
    ("ptr_orig", "data"): "a local PointerRNA",
    ("ptr_orig", "owner_id"): "a local PointerRNA",
    ("point_orig", "bezt"): "Mask is not a settings owner",
    ("fcu_orig", "runtime"): "FCurve runtime is not written to files",
    ("psys_orig", "edit"): "a runtime pointer the writer never serializes",
    ("psys_orig", "free_edit"): "a runtime pointer the writer never serializes",
    ("nmd_orig", "runtime"): "Nodes modifier runtime is not written to files",
    ("volume_orig", "runtime"): "Volume runtime is not written to files",
    ("psys_orig", "part"): "ParticleSettings is a separate ID the digest does not admit (supported_owner)",
    ("orig", "mdisps"): "a multires reshape context's own record of the original grids",
    ("orig", "grid_paint_masks"): "a multires reshape context's own record of the original grids",
    ("orig", "grid_size"): "a multires reshape context's own record of the original grids",
    ("orig_grid", "disps"): "a multires reshape's private copy",
    ("orig_paint_mask_grid", "data"): "a multires reshape's private copy",
    # One-shot results the user asks for (Set Inverse, Bind) or a constraint's first-evaluation rest
    # length. They change only on that request, never during an ordinary settings edit.
    ("orig_data", "invmat"): "Set Inverse result",
    ("orig_data", "flag"): "Set Inverse request flag",
    ("orig_data", "dist"): "Limit Distance's first-evaluation distance",
    ("orig_data", "orglength"): "Stretch To's first-evaluation rest length",
    ("smd_orig", "verts"): "Surface Deform bind",
    ("smd_orig", "verts_sharing_info"): "Surface Deform bind",
    ("smd_orig", "mesh_verts_num"): "Surface Deform bind",
    ("smd_orig", "target_verts_num"): "Surface Deform bind",
    ("smd_orig", "target_polys_num"): "Surface Deform bind",
    ("smd_orig", "bind_verts_num"): "Surface Deform bind",
    ("csmd_orig", "bind_coords_num"): "Corrective Smooth bind",
}

ASSIGNMENT = re.compile(
    r"\b(?P<var>[a-z_]*orig[a-z_]*)(?P<chain>(?:(?:->|\.)[a-z_]+(?:\[[^\]]*\])?)+)\s*(?:=(?!=)|\|=|&=)"
    r"|\bcopy_(?:m4_m4|m3_m3|v3_v3|v4_v4)\(\s*(?P<cvar>[a-z_]*orig[a-z_]*)(?:->|\.)(?P<cfield>[a-z_]+)")
HOP = re.compile(r"(->|\.)([a-z_]+)")


def written(var, chain):
    """(variable, its first member, nested hops) of a write: ``object_orig->soft->last_frame`` is
    (object_orig, soft, [("->", last_frame)]); a ``.member`` after a field stays inside that field."""
    hops = HOP.findall(chain)
    nested = []
    for arrow, member in hops[1:]:
        if arrow == "->":
            nested.append(member)
    return var, hops[0][1], nested


def write_backs():
    found = {}
    for folder in SOURCES:
        for path in sorted((ROOT / folder).glob("*.cc")):
            if path.name.endswith("_test.cc"):
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith(("//", "*", "/*")):
                    continue
                for match in ASSIGNMENT.finditer(line):
                    if match.group("var"):
                        var, field, nested = written(match.group("var"), match.group("chain"))
                    else:
                        var, field, nested = match.group("cvar"), match.group("cfield"), []
                    if re.search(r"\b(?:const\s+)?[A-Za-z_:<>]+\s*\*?\s*" + var + r"\s*=", line):
                        continue  # A declaration of the variable itself, not a write into it.
                    found.setdefault((var, field, tuple(nested)), "%s:%d" % (path.relative_to(ROOT), number))
    return found


def classify(var, field, nested):
    """(struct, field) a write lands in, or a reason it cannot be classified."""
    structs = VARIABLES.get(var)
    if structs is None:
        return None, "unknown original variable %s->%s" % (var, field)
    struct = structs.split("|")[0]
    for member in nested:
        target = NESTED.get((struct, field))
        if target is None:
            return None, "a write through %s.%s->%s: add the struct it points to (NESTED)" % (struct, field, member)
        struct, field = target, member
    return (structs if not nested else struct), field


def table(name):
    text = HEADER.read_text(encoding="utf-8")
    rows = text[text.index(name + "[] = {"):]
    return set(re.findall(r'"([A-Za-z_]+)\.([a-z_]+)"', rows[:rows.index("};")]))


def cleared():
    return table("write_back_fields")


def clearing_code():
    text = HEADER.read_text(encoding="utf-8")
    return text[text.index("static void clear_point_cache_bookkeeping"):]


def assigned(body, field):
    """Whether the clearing code writes ``field``: an assignment, a masking, or a zeroing helper."""
    member = r"(?:\.|->)%s\b(?:\[[^\]]*\])?" % field
    return bool(re.search(member + r"\s*(?:=(?!=)|&=|\|=)", body)
                or re.search(r"\b(?:zero_\w+|std::memset)\(\s*[\w.>-]*" + member, body))


# PointCache's DNA fields that are the user's cache settings (what a copy without caches keeps) or
# not serialized state; every other field must be cleared bookkeeping (point_cache_bookkeeping).
POINT_CACHE_SETTINGS = {"step", "startframe", "endframe", "index", "compression", "name", "path"}
POINT_CACHE_UNSERIALIZED = {"next", "prev", "cached_frames", "cached_frames_len", "mem_cache", "edit", "free_edit"}


def point_cache_fields():
    text = (ROOT / "source/blender/makesdna/DNA_pointcache_types.h").read_text(encoding="utf-8")
    body = text[text.index("struct PointCache {"):]
    body = re.sub(r"/\*.*?\*/", "", body[:body.index("\n};")], flags=re.S)
    fields = set()
    for line in body.splitlines()[1:]:
        line = line.split("//")[0].strip()
        if not line.endswith(";") or "(" in line and "(*" not in line:
            continue
        for name in re.findall(r"\(?\*?\s*([a-z_][a-z_0-9]*)\)?\s*(?:\[[^\]]*\])?\s*(?:\([^)]*\))?\s*(?:=[^,;]*)?[,;]",
                              line.split(" ", 1)[1] if " " in line else line):
            fields.add(name)
    return {field for field in fields if not field.startswith("_pad")}


class SettingsWriteBackTests(unittest.TestCase):
    def test_every_write_back_into_an_original_is_cleared_or_exempted(self):
        listed = cleared()
        unclassified = []
        for (var, field, nested), where in sorted(write_backs().items()):
            if (var, field) in EXEMPT:
                continue
            structs, field = classify(var, field, nested)
            if structs is None:
                unclassified.append("%s: %s" % (where, field))
                continue
            if not any((struct, field) in listed for struct in structs.split("|")):
                unclassified.append("%s: %s.%s is written back but not cleared" % (where, structs, field))
        self.assertEqual(unclassified, [], "Clear these in bpy_angelo_settings_write_backs.hh, or exempt them")

    def test_the_scan_sees_the_known_write_backs(self):
        # A guard against a scan that silently matches nothing, nested writes included.
        found = {(var, field, nested) for var, field, nested in write_backs()}
        for key in (("object_orig", "constinv", ()), ("pchan_orig", "pose_mat", ()), ("mesh_orig", "texspace_flag", ()),
                    ("driver_orig", "curval", ()), ("dmd_orig", "face_count", ()),
                    ("object_orig", "soft", ("last_frame",))):
            self.assertIn(key, found)
        self.assertEqual(classify("object_orig", "soft", ["last_frame"]), ("SoftBody", "last_frame"))
        self.assertIsNone(classify("object_orig", "pd", ["f_strength"])[0])  # An unknown hop fails closed.

    def test_every_cleared_field_is_assigned_by_the_clearing_code(self):
        text = HEADER.read_text(encoding="utf-8")
        body = text[text.index("static void clear_point_cache_bookkeeping"):]
        for _struct, field in cleared() | table("point_cache_bookkeeping"):
            if field == "texspace_flag":
                self.assertRegex(body, r"texspace_flag\s*&=\s*char\(~int\(\w+_TEXSPACE_FLAG_AUTO_EVALUATED\)\)")
                continue
            self.assertTrue(assigned(body, field), field)
        self.assertFalse(assigned("cache.flag == 0;", "flag"))  # A comparison is not a write.

    def test_every_point_cache_field_is_a_setting_or_cleared_bookkeeping(self):
        fields = point_cache_fields()
        bookkeeping = {field for struct, field in table("point_cache_bookkeeping") if struct == "PointCache"}
        self.assertIn("last_exact", fields)  # The parser reads the struct.
        self.assertEqual(fields - POINT_CACHE_SETTINGS - POINT_CACHE_UNSERIALIZED - bookkeeping, set())
        self.assertEqual(bookkeeping & POINT_CACHE_SETTINGS, set())
        code = clearing_code()
        self.assertIn("clear_point_caches(object);", code)  # Every Object's caches, at the one digest step.
        self.assertIn("BKE_ptcache_ids_from_object(&caches, &object, nullptr, 0);", code)

    def test_particle_settings_stay_outside_the_digest(self):
        storage = (ROOT / "source/blender/python/intern/bpy_angelo_settings_storage.hh").read_text(encoding="utf-8")
        owners = storage[storage.index("static bool supported_owner"):]
        self.assertNotIn("case ID_PA:", owners[:owners.index("default:")])  # The ("psys_orig", "part") exemption.


if __name__ == "__main__":
    unittest.main()
