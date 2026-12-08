# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's pixel-art set (``pixel-art``): a textured prop turned into pixel art in plain words
(doc/angelo/pixel_art.rst).

Each task starts from a prop the harness builds (fixture ``pixel_prop``; the mesh named ``EVAL_PROP``, selected and
active) with procedural materials of its own, and asks for pixel art the way a person would, never naming a tool,
an operator or a UV map. ``pixel_art_on`` grades what the agent left, the same way whatever route it took (Angelo's
Pixel Art or a script of its own):

* the base and visible mesh keep the prop's vertex positions, edges and oriented face rings;
* every face's material shows an image texture sampled by nearest texel (Closest), whose opaque texels use at most
  the asked number of colours, or only the asked colours, among texels sampled by the surface;
* the texels are the same size everywhere: over the faces (the smallest and largest 1% of the surface left out) the
  largest px/m is at most 1.5 times the smallest, through the UV map that image node reads; when the prompt asks a
  density, the area-weighted mean is within a quarter of it;
* the look is kept (prompts that ask for no palette): each of the prop's main colours has a texture colour within
  0.15 of it (largest sRGB channel difference).

The props, prompts and thresholds were set before any trial ran. ``lantern_sprite`` is held out (written before any
run, never used to develop Pixel Art): an emissive glass and a frame coloured by a colour attribute, asked for in other
words. Importable without Blender.
"""

EVAL_PROP = "Eval Prop"
STRETCH = 1.5        # Largest over smallest face px/m allowed (1%-99% of the surface).
DENSITY_SLACK = 0.25
LOOK = 0.15          # Largest sRGB channel difference for a main colour to count as kept.

ROCK_PALETTE = ("#2b2d42", "#3d405b", "#5c677d", "#8d99ae", "#b8c0cc", "#d9c5a0", "#a68a64", "#6b4f3a")


def _task(task_id, prop, prompt, colours=None, palette=None, density=None, source="", held_out=False):
    check = {"kind": "pixel_art_on", "object": EVAL_PROP, "prop": prop, "colours": colours, "palette": palette,
             "density": density, "look": [] if palette else list(PROPS[prop]["look"]),
             "label": "pixel art on the %s" % prop}
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [{"kind": "pixel_prop", "prop": prop}], "result_checks": [check], "source": source,
            "held_out": held_out}


# Main colours (sRGB) each prop shows, by area: what "the look is kept" compares against.
PROPS = {"crate": {"look": ((0.55, 0.33, 0.14), (0.42, 0.44, 0.47))},
         "mushroom": {"look": ((0.78, 0.12, 0.10), (0.93, 0.89, 0.78))},
         "rock": {"look": ()},
         "lantern": {"look": ((1.0, 0.80, 0.35), (0.22, 0.16, 0.12))}}


def build_pixel_art_tasks():
    return [
        _task("crate_32", "crate", "Texture this crate in a 32-colour pixel style.", colours=32,
              source="pixel-art: the brief's own words, a crate with a procedural wood and a metal band"),
        _task("mushroom_16", "mushroom", "Turn this mushroom into 16-colour pixel art, about 16 texels per metre.",
              colours=16, density=16.0, source="pixel-art: a density asked in words, a cap with procedural spots"),
        _task("rock_palette", "rock", "Repaint this rock as pixel art using only these colours: "
              + " ".join(ROCK_PALETTE) + ".", palette=list(ROCK_PALETTE),
              source="pixel-art: a palette the person gives, an organic rock with a noise texture"),
        # Held out (orchestrator, 11-26): written before any trial ran and never used to develop Pixel Art; the smoke
        # suite only checks that it fails as built. Other wording, an emissive glass and a frame coloured by a
        # colour attribute.
        _task("lantern_sprite", "lantern", "Make this lantern look like a retro game sprite with 12 colours, and "
              "keep its glow.", colours=12, held_out=True,
              source="pixel-art held out: other words, emission and a colour attribute, written before any run"),
    ]


# The leak scan's declaration (eval_leaks): what each grade reads that would answer the case if one entry the model
# reads held it all (orchestrator 12-04: a guide example that copies a case changes, never this declaration).
ANSWERS = {("pixel-art", "crate_32"): ("32", "colours"), ("pixel-art", "mushroom_16"): ("16", "texels"),
           ("pixel-art", "rock_palette"): tuple(ROCK_PALETTE), ("pixel-art", "lantern_sprite"): ("12", "glow")}


def _principled(material):
    return next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")


def _ramp_material(bpy, name, texture, scale, stops):
    """A material whose base colour is a procedural ``texture`` through a colour ramp of (position, sRGB) stops."""
    from mathutils import Color
    material = bpy.data.materials.new(name)
    tree = material.node_tree
    source = tree.nodes.new(texture)
    source.inputs["Scale"].default_value = scale
    ramp = tree.nodes.new("ShaderNodeValToRGB")
    elements = ramp.color_ramp.elements
    for i, (position, srgb) in enumerate(stops):
        element = elements[i] if i < len(elements) else elements.new(position)
        element.position = position
        colour = Color(srgb).from_srgb_to_scene_linear()
        element.color = (*colour, 1.0)
    out = "Fac" if "Fac" in source.outputs else "Distance"
    tree.links.new(source.outputs[out], ramp.inputs["Fac"])
    tree.links.new(ramp.outputs["Color"], _principled(material).inputs["Base Color"])
    return material


def _flat(bpy, name, srgb):
    from mathutils import Color
    material = bpy.data.materials.new(name)
    _principled(material).inputs["Base Color"].default_value = (*Color(srgb).from_srgb_to_scene_linear(), 1.0)
    return material


def _prop_mesh(prop):
    """The prop's geometry as a BMesh, each face's material index set (0, 1): the same on every call."""
    import bmesh
    from mathutils import Vector, noise
    bm = bmesh.new()
    if prop == "crate":
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(1.0, 0.8, 0.8), verts=bm.verts)
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=0.04, segments=1, affect="EDGES")
        for face in bm.faces:   # The bevel faces are the metal band, the big faces wood.
            face.material_index = 0 if face.calc_area() > 0.2 else 1
    elif prop == "mushroom":
        bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=12, radius=0.35)
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.co.z < -0.02], context="VERTS")
        for v in bm.verts:
            v.co.z = v.co.z * 0.8 + 0.4
        cap_faces = set(bm.faces)
        stem = bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.12, radius2=0.1, depth=0.4)
        bmesh.ops.translate(bm, vec=(0, 0, 0.2), verts=stem["verts"])
        for face in bm.faces:
            face.material_index = 0 if face in cap_faces else 1
    elif prop == "lantern":
        glass = bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=0.15, radius2=0.15, depth=0.36)
        bmesh.ops.translate(bm, vec=(0, 0, 0.26), verts=glass["verts"])
        glass_faces = {f for f in bm.faces}
        roof = bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=0.2, radius2=0.03, depth=0.14)
        bmesh.ops.translate(bm, vec=(0, 0, 0.51), verts=roof["verts"])
        base = bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=0.19, radius2=0.19, depth=0.08)
        bmesh.ops.translate(bm, vec=(0, 0, 0.04), verts=base["verts"])
        for x, y in ((0.16, 0.0), (-0.16, 0.0), (0.0, 0.16), (0.0, -0.16)):   # Four posts of the frame.
            post = bmesh.ops.create_cube(bm, size=1.0)
            bmesh.ops.scale(bm, vec=(0.03, 0.03, 0.36), verts=post["verts"])
            bmesh.ops.translate(bm, vec=(x, y, 0.26), verts=post["verts"])
        colours = bm.loops.layers.float_color.new("Col")
        for face in bm.faces:
            face.material_index = 0 if face in glass_faces else 1
            for loop in face.loops:   # The frame's colour varies with height: darker at the bottom.
                shade = 0.6 + 0.4 * min(max(loop.vert.co.z / 0.6, 0.0), 1.0)
                loop[colours] = (0.22 * shade, 0.16 * shade, 0.12 * shade, 1.0)
    else:   # rock
        bmesh.ops.create_icosphere(bm, subdivisions=4, radius=0.5)
        for v in bm.verts:
            v.co *= 1.0 + 0.3 * noise.fractal(v.co * 2.1 + Vector((3.1, 0.7, 5.3)), 0.6, 2.0, 4)
    return bm


def _materials(bpy, prop):
    if prop == "crate":
        return [_ramp_material(bpy, "Crate Wood", "ShaderNodeTexWave", 6.0,
                               ((0.0, (0.45, 0.25, 0.10)), (1.0, (0.65, 0.42, 0.19)))),
                _flat(bpy, "Crate Metal", (0.42, 0.44, 0.47))]
    if prop == "mushroom":
        return [_ramp_material(bpy, "Cap", "ShaderNodeTexVoronoi", 5.0,
                               ((0.0, (0.93, 0.89, 0.78)), (0.12, (0.93, 0.89, 0.78)),
                                (0.13, (0.78, 0.12, 0.10)), (1.0, (0.78, 0.12, 0.10)))),
                _flat(bpy, "Stem", (0.93, 0.89, 0.78))]
    if prop == "lantern":
        from mathutils import Color
        glow = bpy.data.materials.new("Lantern Glass")
        principled = _principled(glow)
        principled.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        principled.inputs["Emission Color"].default_value = (*Color((1.0, 0.80, 0.35)).from_srgb_to_scene_linear(), 1)
        principled.inputs["Emission Strength"].default_value = 1.0
        frame = bpy.data.materials.new("Lantern Frame")
        attribute = frame.node_tree.nodes.new("ShaderNodeVertexColor")
        attribute.layer_name = "Col"
        frame.node_tree.links.new(attribute.outputs["Color"], _principled(frame).inputs["Base Color"])
        return [glow, frame]
    return [_ramp_material(bpy, "Rock", "ShaderNodeTexNoise", 4.0,
                           ((0.0, (0.25, 0.25, 0.28)), (1.0, (0.62, 0.58, 0.50))))]


def make_pixel_prop(bpy, scene, fixture):
    """The ``pixel_prop`` fixture: the named prop with its materials, alone in the scene's meshes, selected."""
    for obj in list(scene.objects):
        if obj.type == "MESH":
            bpy.data.objects.remove(obj)
    bm = _prop_mesh(fixture["prop"])
    mesh = bpy.data.meshes.new(EVAL_PROP)
    bm.to_mesh(mesh)
    bm.free()
    mesh.uv_layers.new(name="UVMap")
    for material in _materials(bpy, fixture["prop"]):
        mesh.materials.append(material)
    obj = bpy.data.objects.new(EVAL_PROP, mesh)
    scene.collection.objects.link(obj)
    for other in scene.objects:
        other.select_set(other == obj)
    bpy.context.view_layer.objects.active = obj
    return ["fixture:pixel_prop:%s" % fixture["prop"]], None


def _face_key(points):
    """Canonical cyclic rotation of the oriented ring."""
    first = min(range(len(points)), key=points.__getitem__)
    return tuple(points[first:] + points[:first])


def _geometry(bm):
    """Geometry independent of mesh element numbering, preserving positions, edges and face winding."""
    def point(vertex):
        return tuple(round(value, 6) for value in vertex.co)

    vertices = sorted(point(vertex) for vertex in bm.verts)
    edges = sorted(tuple(sorted(point(vertex) for vertex in edge.verts)) for edge in bm.edges)
    faces = sorted(_face_key([point(vertex) for vertex in face.verts]) for face in bm.faces)
    return vertices, edges, faces


def _same_geometry(mesh, expected):
    import bmesh

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return _geometry(bm) == expected
    finally:
        bm.free()


def check_pixel_art_on(bpy, scene, resolve, check):
    from angelo_agent import pixel_art, pixel_art_math as pam, pixel_art_ops

    obj = scene.objects.get(check["object"])
    if obj is None or obj.type != "MESH":
        return False, {"reason": "the prop is gone"}
    original = _prop_mesh(check["prop"])
    try:
        expected = _geometry(original)
    finally:
        original.free()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    matching = (_same_geometry(obj.data, expected) and evaluated.type == "MESH"
                and _same_geometry(evaluated.data, expected))
    found = pixel_art.facts(obj)
    found.update({"vertices": len(obj.data.vertices), "geometry_unchanged": matching})
    fixed = " ".join(check.get("palette") or ())
    checks = pixel_art_ops.checks_from_facts(found, colours=check.get("colours"), palette=fixed)
    # The eval sets its own density tolerance and uses the visible surface, including any deformation.
    surface_checks = [entry for entry in checks if entry["name"] not in {"even_texel_density", "texel_stretch"}]
    passed = matching and all(entry["passed"] for entry in surface_checks)
    colours = [pam.parse_hex(value)[0] for value in found.get("sampled_colours", ())]
    errors = [min((max(abs(a - b) for a, b in zip(colour, srgb)) for colour in colours), default=1.0)
              for srgb in check.get("look", ())]
    found["look"] = [round(error, 3) for error in errors]
    density = found.get("visible_density_px_per_m") or {}
    low, high, mean = (density.get(key, 0.0) for key in ("low", "high", "mean"))
    passed = passed and all(error <= LOOK for error in errors) and 0 < low and high <= STRETCH * low
    if check.get("density"):
        passed = passed and abs(mean - check["density"]) <= DENSITY_SLACK * check["density"]
    return passed, found
