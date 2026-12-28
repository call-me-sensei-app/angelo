# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``decal_place`` operation, declared for Angelo's shared typed-operation pattern (``wrapped_ops``), and
the checks a placement is judged by. Plain data and pure functions: no Blender.

``angelo.decal_place`` runs them itself as well (``EXEC_DEFAULT``): it measures each decal (``decal_verify``), runs
``placement_checks`` and stores the result on the decal (``angelo_decal.facts``), so a script that places decals
reads what was checked. Snapshot shape: ``{"host": host facts, "decals": [decal facts, ...]}`` (decal_verify).
"""

from . import decal_sources, decal_spec

LIFT_LOW, LIFT_HIGH = 0.25, 2.5     # Lift relative to the decal's own: under the low one it may vanish into the
#                                     host at a distance, over the high one it visibly floats.
NORMAL_TOLERANCE_DEG = 2.0          # Shading normals that differ by more show a seam of light at the decal's edge.
FULL_COVERAGE = 0.9                 # Under this share of its footprint on the surface, a decal hangs off an edge.
PLANAR_STRETCH_WARN = 1.20          # Advisory threshold: hint CONFORM wrap in receipt/UI when PLANAR exceeds this.
PLANAR_STRETCH_LIMIT = 1.50         # Hard low_stretch check limit for PLANAR projection (>48 deg curvature).
CONFORM_STRETCH_LIMIT = 1.55        # P95 stretch check limit for CONFORM on doubly-curved spheres/saddles.

_VECTOR2 = {"type": "array", "minItems": 2, "maxItems": 2}
_VECTOR3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
# A plain dict on purpose: it is the wrapped-op declaration (a JSON schema); the registry keeps a deep read-only
# copy of it as it registers (wrapped_ops), like every other typed op's (shape_cut_ops.PARAMETERS).
PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "decal": {"type": "string", "default": "warning_sign",
                  "description": "A library id or a few words naming one: 'panel line', 'warning sticker', 'rust'"},
        "towards": dict(_VECTOR3, default=[0.0, 0.0, 1.0],
                        description="Place on the surface seen looking at the host from this direction"),
        "use_at": {"type": "boolean", "default": False, "description": "Use at instead of towards"},
        "at": dict(_VECTOR3, default=[0.0, 0.0, 0.0], description="World point: the nearest surface point"),
        "offset": dict(_VECTOR2, items={"type": "number", "minimum": -1000.0, "maximum": 1000.0}, default=[0.0, 0.0],
                       description="Metres in the surface: u level (horizontal), v up the surface"),
        "rotation": {"type": "number", "default": 0.0, "description": "Radians about the surface normal"},
        "size": dict(_VECTOR2, items={"type": "number", "minimum": 0.0, "maximum": 1000.0}, default=[0.0, 0.0],
                     description="Width and height in metres; 0 uses the item's shape at a tenth of the host"),
        "depth": {"type": "number", "minimum": 0.0, "maximum": 1000.0, "default": 0.0,
                  "description": "How far through curvature the decal reaches, metres; 0: half its larger side"},
        "opacity": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 1.0},
        "finish": {"enum": ["AUTO", "HOST", "OWN"], "default": "AUTO",
                   "description": "Image decals: HOST paints onto the surface's finish, OWN is a sticker"},
        "material": {"type": "string", "default": "",
                     "description": "Material decals: a material in the file instead of the item's preset"},
        "columns": {"type": "integer", "minimum": 1, "maximum": decal_spec.MAX_COPIES, "default": 1},
        "rows": {"type": "integer", "minimum": 1, "maximum": decal_spec.MAX_COPIES, "default": 1},
        "spacing": dict(_VECTOR2, items={"type": "number", "minimum": 0.0, "maximum": 1000.0}, default=[0.0, 0.0],
                        description="Centre to centre between copies, metres; 0: the size plus a tenth (a set: "
                                    "a tenth of the tallest picture between neighbours)"),
        "images": {"type": "array", "items": {"type": "string"}, "maxItems": decal_spec.MAX_IMAGES, "default": [],
                   "description": "Names of pictures in the file (bpy.data.images; add files with "
                                  "angelo.decal_add_images) used instead of decal: one picture is copied by "
                                  "columns and rows; several are placed once each as a set in reading order, "
                                  "split into rows"},
        "use": {"enum": ["AUTO"] + list(decal_sources.USES), "default": "AUTO",
                "description": "Pictures: COLOR (a sign), RELIEF (brightness is height), NORMAL_MAP, MASK (material "
                               "through its shape); AUTO: NORMAL_MAP for a picture that reads as one, else COLOR"},
        "mask": {"enum": list(decal_sources.MASKS), "default": "AUTO",
                 "description": "Pictures: where it shows: ALPHA, LUMINANCE (light parts), DARK (dark parts, ink on "
                                "paper), NONE (whole picture); AUTO decides from the picture"},
        "density": {"type": "number", "minimum": 0.0, "maximum": 1e7, "default": 0.0,
                    "description": "Pictures: pixels a metre, one for the whole set; 0: a 1024-pixel side is a "
                                   "tenth of the host's diagonal"},
        "projection": {"enum": list(decal_spec.PROJECTIONS), "default": "PLANAR",
                       "description": "PLANAR box projection (<=89.9 deg) or CONFORM isometric surface unfold "
                                      "(wraps pipes, bottles, corrugated walls & limbs up to 180 deg)"},
        "angle": {"type": "number", "minimum": 0.0, "maximum": 180.0, "default": 0.0,
                  "description": "Wrap angle limit in degrees (0 = auto: 80 deg in PLANAR, 175 deg in CONFORM; max 89.9 PLANAR, 180 CONFORM)"},
        "crease": {"type": "number", "minimum": 0.0, "maximum": 180.0, "default": 75.0,
                   "description": "CONFORM only: stop wrapping across edges sharper than this angle (degrees)"},
        "fade": {"type": "number", "minimum": 0.0, "maximum": 180.0, "default": 0.0,
                 "description": "Facing-angle fade band in degrees (0 = crisp edge; must be <= active angle limit)"},
        "roughness": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": decal_spec.DEFAULT_ROUGHNESS,
                      "description": "Image decals with finish='OWN' only: surface roughness override (0..1)"},
        "normal_strength": {"type": "number", "minimum": 0.0, "maximum": 10.0,
                            "default": decal_spec.DEFAULT_NORMAL_STRENGTH,
                            "description": "Relief/normal decals only: normal-map intensity (0..10)"},
    },
}


def to_spec(parameters):
    """The operator's properties as ``decal_spec`` reads them (zero sizes and AUTO mean the defaults)."""
    p = dict(PARAMETERS_DEFAULTS, **parameters)
    projection = str(p.get("projection", "PLANAR")).upper()
    raw_angle = p.get("angle")
    if raw_angle is None or raw_angle == 0.0:
        angle = 175.0 if projection == "CONFORM" else 80.0
    else:
        angle = raw_angle
    # Forward roughness/normal_strength only when non-default (None resolves to the same default for applicable
    # kinds in decal_spec.validate, while explicit non-default values on wrong kinds raise self-healing Refused).
    rough_in = parameters.get("roughness")
    nstr_in = parameters.get("normal_strength")
    rough_val = None if (rough_in is not None and abs(float(rough_in) - decal_spec.DEFAULT_ROUGHNESS) <= 1e-4) else rough_in
    nstr_val = None if (nstr_in is not None and abs(float(nstr_in) - decal_spec.DEFAULT_NORMAL_STRENGTH) <= 1e-4) else nstr_in
    return {"decal": p["decal"], "towards": list(p["towards"]), "at": list(p["at"]) if p["use_at"] else None,
            "offset": list(p["offset"]), "rotation": p["rotation"],
            "size": list(p["size"]) if min(p["size"]) > 0 else None, "depth": p["depth"] or None,
            "opacity": p["opacity"], "finish": None if p["finish"] == "AUTO" else p["finish"],
            "material": p["material"], "columns": p["columns"], "rows": p["rows"], "spacing": list(p["spacing"]),
            "images": list(p["images"]), "use": p["use"], "mask": p["mask"], "density": p["density"],
            "projection": projection, "angle": angle, "crease": p.get("crease", 75.0),
            "fade": p.get("fade", 0.0), "roughness": rough_val, "normal_strength": nstr_val}


PARAMETERS_DEFAULTS = {name: schema["default"] for name, schema in PARAMETERS["properties"].items()}


def decal_checks(facts):
    """One decal's checks, each ``{"name", "passed", "detail"}``."""
    checks = [{"name": "decal_made", "passed": facts["faces"] > 0,
               "detail": "%d face(s) conform to %s" % (facts["faces"], facts["host"] or "no host")}]
    if facts["faces"] == 0:
        return checks
    checks.append({"name": "sits_on_surface",
                   "passed": facts["lift_min"] >= LIFT_LOW and facts["lift_max"] <= LIFT_HIGH,
                   "detail": "lift %.3g-%.3g of its %.3g m (inside the host under %g, floating over %g)"
                             % (facts["lift_min"], facts["lift_max"], facts["lift_m"], LIFT_LOW, LIFT_HIGH)})
    checks.append({"name": "shading_matches", "passed": facts["normal_error_deg"] <= NORMAL_TOLERANCE_DEG,
                   "detail": "shading normals within %.3g degrees of the host's" % facts["normal_error_deg"]})
    checks.append({"name": "fully_on_surface", "passed": facts["coverage"] >= FULL_COVERAGE,
                   "detail": "%d%% of the footprint has surface under it" % round(facts["coverage"] * 100)})
    checks.append({"name": "no_decal_fighting", "passed": not facts["same_layer_overlaps"],
                   "detail": ("overlaps %s on the same layer" % ", ".join(facts["same_layer_overlaps"]))
                   if facts["same_layer_overlaps"] else "no overlapping decal shares its layer"})
    if "stretch" in facts and facts["stretch"] is not None:
        proj = str(facts.get("projection", "PLANAR")).upper()
        stretch = float(facts["stretch"])
        stretch_p95 = float(facts.get("stretch_p95", stretch))
        if proj == "CONFORM":
            passed = stretch_p95 <= CONFORM_STRETCH_LIMIT
            detail = "conform stretch p95 %.2fx (max %.2fx)" % (stretch_p95, stretch)
        else:
            passed = stretch_p95 <= PLANAR_STRETCH_LIMIT
            detail = ("stretch %.2fx (p95 %.2fx) under PLANAR; projection='CONFORM' unfolds curved surfaces "
                      "without distortion" % (stretch, stretch_p95)) if not passed else (
                "stretch %.2fx (p95 %.2fx)" % (stretch, stretch_p95))
        checks.append({"name": "low_stretch", "passed": passed, "detail": detail})
    return checks


def placement_checks(parameters, before, after):
    """What the turn's verifier states after ``decal_place``: the host untouched, then every decal's checks."""
    old, new = before["host"], after["host"]
    images = parameters.get("images") or ()
    asked = len(images) if len(images) > 1 else parameters.get("columns", 1) * parameters.get("rows", 1)
    checks = [{"name": "host_unchanged", "passed": old == new,
               "detail": "the host's mesh, UV maps, materials and modifiers are as they were"},
              {"name": "decals_added", "passed": len(after["decals"]) == asked,
               "detail": "%d of %d decal(s) placed" % (len(after["decals"]), asked)}]
    for facts in after["decals"]:
        for check in decal_checks(facts):
            checks.append(dict(check, name="%s: %s" % (facts["name"], check["name"])))
    return checks


def placement_receipt(after):
    out = []
    for facts in after["decals"]:
        entry = {key: facts[key] for key in ("name", "item", "layer", "faces", "coverage")}
        for key in ("projection", "angle", "crease", "fade", "stretch", "stretch_p95",
                    "roughness", "normal_strength", "unfold_report"):
            if key in facts and facts[key] is not None:
                entry[key] = facts[key]
        if str(facts.get("projection", "PLANAR")).upper() == "PLANAR" \
                and float(facts.get("stretch") or 1.0) > PLANAR_STRETCH_WARN:
            entry["hint"] = ("Surface stretches %.2fx under PLANAR projection; consider projection='CONFORM' "
                             "to unfold without distortion" % float(facts["stretch"]))
        out.append(entry)
    return {"decals": out}


# The input bound (break-it S6). A call's time is a cost per copy (its mesh, material and checks) plus one that grows
# with copies x the host's triangles (each copy clips the host's surface). Both measures are bounded, each at the
# largest size measured on every platform whose p95 fits the 10 s turn budget with the other at its own limit:
# 120 copies on a 32,768-triangle host (p95 6.5 s on the Windows VM; 240 copies were 14.2 s there and 6.9 s on Linux).
# On a 328,050-triangle host 20 copies (6.6 M copy triangles) fit everywhere measured, so the copy-triangle limit is
# conservative there; nothing is extrapolated. Timings (BOUND_TIMINGS, p95 of 20 trials after a warm-up, cold surface
# cache each, the same script, decals-220 bound/decal_bound_timing.py): the Linux lane VM (angelo-pool210-d, Release,
# 2026-11-27) and the Windows VM (n1-standard-16 + T4, the bench VMs' shape, MSI 7892dc03d30 with
# this add-on, 2026-11-27); Mac 1 is owed and can only lower it (wrapped_op_budget.bound_from_timings takes the
# smallest). decal_tool.run refuses a call over either before placing anything (LIMIT_EXCEEDED, levers columns and
# rows).
BOUND = {"copies": 120, "copy_triangles": 120 * 32768}
BOUND_TIMINGS = {   # platform: ((host triangles, copies, p95 seconds), ...); a platform's sizes stop after its first over
    "linux": ((32768, 1, 0.052), (32768, 8, 0.187), (32768, 20, 0.392), (32768, 60, 1.312), (32768, 120, 2.958),
              (32768, 240, 6.946), (32768, 400, 13.565),
              (328050, 1, 0.462), (328050, 8, 1.141), (328050, 20, 2.575), (328050, 60, 6.755), (328050, 120, 13.155)),
    "windows": ((32768, 1, 0.205), (32768, 8, 0.297), (32768, 20, 0.88), (32768, 60, 3.039), (32768, 120, 6.485),
                (32768, 240, 14.232),
                (328050, 1, 1.032), (328050, 8, 2.033), (328050, 20, 4.057)),
}


def measured(copies, host_triangles):
    """The inputs ``BOUND`` limits, for a call of ``copies`` decals on a host of ``host_triangles``."""
    return {"copies": copies, "copy_triangles": copies * host_triangles}


WRAPPED_OPS = (
    dict(kind="decal_place", operator="angelo.decal_place", source="angelo", target="MESH", mode="OBJECT",
         parameters=PARAMETERS, map={name: name for name in PARAMETERS["properties"]},
         reads_only=False,
         creates={"children"},        # Decal objects parented to the host; the host itself is never changed.
         new_ids=("MESH", "MATERIAL", "IMAGE"),   # Each decal's mesh; shared materials, library images and a
         #                                          picture's relief or normal-map copy, if missing.
         mutates=(),                  # The host is only read: no modifier, UV, material or mesh change.
         input_bound=BOUND,           # Provisional (above); doc/angelo/decals.rst, "Speed".
         job_kind=None,
         levers=("columns", "rows", "images"),
         checks=placement_checks, receipt=placement_receipt, guide="decals"),
)
