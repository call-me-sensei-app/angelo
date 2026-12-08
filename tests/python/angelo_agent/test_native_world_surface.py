# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a World shows a camera, read as the renderer reads it (world_surface), on stand-in node graphs.

The same rules as the benchmark grader's world_background: the active output by engine, links the renderer
follows, a muted node's pass-through, the Sky type and sun elevation when a Sky reaches the Surface, else a flat
colour and its family. ``test_blender_script_api_notes.py`` runs the module on real Blender 5.2 worlds.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import world_surface  # noqa: E402
from angelo_agent.script_after import notes, world_before  # noqa: E402
from angelo_agent.script_store import script_id  # noqa: E402


class Socket(SimpleNamespace):
    def __init__(self, identifier, value=None, **kwargs):
        super().__init__(identifier=identifier, default_value=value, is_unavailable=False, **kwargs)


class Sockets(list):
    def __getitem__(self, key):
        if isinstance(key, str):
            return next(socket for socket in self if socket.identifier == key)
        return list.__getitem__(self, key)


class Node(SimpleNamespace):
    def __init__(self, name, type, inputs=(), outputs=(), **kwargs):
        defaults = dict(mute=False, label="", bl_idname="ShaderNode" + type.title(), internal_links=[])
        defaults.update(kwargs)
        super().__init__(name=name, type=type, inputs=Sockets(Socket(*row) for row in inputs),
                         outputs=Sockets(Socket(*row) for row in outputs), **defaults)


class Prop(SimpleNamespace):
    def __init__(self, identifier, is_runtime=False):
        super().__init__(identifier=identifier, is_runtime=is_runtime)


class Collection(list):
    """A bpy_prop_collection's duck type: iterable, with foreach_get."""

    def foreach_get(self, *_args):
        raise NotImplementedError


class Link(SimpleNamespace):
    def __init__(self, from_node, from_socket, to_node, to_socket, **kwargs):
        super().__init__(from_node=from_node, from_socket=from_node.outputs[from_socket], to_node=to_node,
                         to_socket=to_node.inputs[to_socket], **{"is_muted": False, "is_valid": True, **kwargs})


def output(name="World Output", target="ALL", active=True):
    return Node(name, "OUTPUT_WORLD", [("Surface",), ("Volume",)], target=target, is_active_output=active)


def background(name="Background", colour=(0.05, 0.05, 0.05, 1.0), strength=1.0):
    return Node(name, "BACKGROUND", [("Color", colour), ("Strength", strength), ("Weight", 0.0)], [("Background",)])


def sky(sky_type="MULTIPLE_SCATTERING", elevation_deg=5.0, rotation_deg=0.0, **settings):
    values = dict(sun_rotation=math.radians(rotation_deg), sun_size=math.radians(0.545), sun_intensity=1.0,
                  sun_disc=True, altitude=100.0, air_density=1.0, aerosol_density=1.0, ozone_density=1.0)
    values.update(settings)
    return Node("Sky Texture", "TEX_SKY", [("Vector",)], [("Color",)], sky_type=sky_type,
                sun_elevation=math.radians(elevation_deg), **values)


def world(nodes, links, colour=(0.05, 0.05, 0.05)):
    return SimpleNamespace(name="World", color=colour, node_tree=SimpleNamespace(nodes=nodes, links=links))


def scene(value, engine="BLENDER_EEVEE"):
    return SimpleNamespace(world=value, render=SimpleNamespace(engine=engine))


def default_world(colour=(0.05, 0.05, 0.05, 1.0)):
    out, bg = output(), background(colour=colour)
    return world([out, bg], [Link(bg, "Background", out, "Surface")]), out, bg


class Shows(unittest.TestCase):
    def test_the_default_world_shows_its_flat_grey(self):
        shown = world_surface.shows(default_world()[0], "BLENDER_EEVEE")
        self.assertEqual(shown, {"world": "World", "strength": 1.0, "shows": "COLOR", "color": [0.05, 0.05, 0.05],
                                 "family": "grey"})

    def test_a_linked_sky_shows_its_type_and_sun_elevation(self):
        value, out, bg = default_world()
        node = sky("MULTIPLE_SCATTERING", 5.0)
        value.node_tree.nodes.append(node)
        value.node_tree.links.append(Link(node, "Color", bg, "Color"))
        shown = world_surface.shows(value, "CYCLES")
        self.assertEqual((shown["shows"], shown["sky"]), ("SKY", {
            "type": "MULTIPLE_SCATTERING", "sun_bearing_deg": 0.0, "sun_elevation_deg": 5.0, "sun_size_deg": 0.545,
            "sun_disc": True, "sun_intensity": 1.0, "altitude": 100.0, "air_density": 1.0, "aerosol_density": 1.0,
            "ozone_density": 1.0}))

    def two_skies(self, names):
        """A World whose Background takes a Color Mix of a disc-less sky at 12 degrees and one at 30, named ``names``."""
        value, out, bg = default_world()
        first, second = sky(elevation_deg=12.0, sun_disc=False), sky(elevation_deg=30.0)
        first.name, second.name = names
        mix = Node("Mix", "MIX", [("Factor_Float", 0.5), ("A_Color",), ("B_Color",)], [("Result_Color",)])
        value.node_tree.nodes.extend([first, second, mix])
        value.node_tree.links.extend([Link(first, "Color", mix, "A_Color"), Link(second, "Color", mix, "B_Color"),
                                      Link(mix, "Result_Color", bg, "Color")])
        return value

    def test_several_skies_the_named_sky_and_sun_one_else_the_first_reached(self):
        # Reviews of 9caa0ca7d14, 48dc622a515, e00d22477a4 and 52aec06d66b (SHOULD): a stored disc flag says nothing of
        # what is seen, and a name counts only on Sky and Sun's own World: one its owner scene's sky is, or the observed
        # scene's own (a linked copy's shared sky World after the source moved on). Any other World, a copy keeping the
        # mark included, reports the first Sky Texture reached that it shows.
        SKY_NODE = world_surface.SKY_AND_SUN_SKY
        scene_of = lambda world: SimpleNamespace(get={world_surface.SKY_AND_SUN_WORLD: world}.get)   # noqa: E731
        elsewhere = SimpleNamespace(get={world_surface.SKY_AND_SUN_WORLD: object()}.get)
        cases = ((("Sky Texture", "Sky Texture.001"), "owner", None, 12.0),
                 ((SKY_NODE + " Without Disc", SKY_NODE), "owner", None, 30.0),
                 ((SKY_NODE + " Without Disc", SKY_NODE), None, None, 12.0),
                 (("Sky Texture", SKY_NODE), None, None, 12.0),
                 ((SKY_NODE + " Without Disc", SKY_NODE), "copy", None, 12.0),
                 ((SKY_NODE + " Without Disc", SKY_NODE), "copy", "observer", 30.0))
        for names, mark, observer, want in cases:
            value = self.two_skies(names)
            owner = {"owner": scene_of(value), "copy": elsewhere, None: None}[mark]
            if owner is not None:
                value.get = {world_surface.SKY_AND_SUN_OWNER: owner}.get
            # The scene observed: a linked copy whose own sky World this is (its WORLD_REF), or none given.
            observed = SimpleNamespace(get={world_surface.SKY_AND_SUN_WORLD: value}.get) if observer else None
            picked = world_surface._shows(value, "CYCLES", observed)[1]
            self.assertAlmostEqual(math.degrees(picked.sun_elevation), want, places=6, msg=(names, mark, observer))

    def test_a_linked_copy_keeps_its_sky_after_the_source_is_gone(self):
        # Review of bba18c60e97 (SHOULD): the source scene deleted (the World's owner mark empty), the observed scene's
        # own WORLD_REF still names its sky.
        SKY_NODE = world_surface.SKY_AND_SUN_SKY
        value = self.two_skies((SKY_NODE + " Without Disc", SKY_NODE))
        value.get = {world_surface.SKY_AND_SUN_OWNER: None}.get
        observed = SimpleNamespace(get={world_surface.SKY_AND_SUN_WORLD: value}.get)
        picked = world_surface._shows(value, "CYCLES", observed)[1]
        self.assertAlmostEqual(math.degrees(picked.sun_elevation), 30.0, places=6)

    def test_the_rendered_layers_world_override_is_what_renders(self):
        # Reviews of af06ce9a7d6 and 4959a5bafcb (SHOULD): a single rendered layer with a World Override renders that
        # World; layers that agree share it; layers whose Worlds differ each draw their own, so the rendered look's
        # lighting names them and claims no one World's sky (held out: an override equal to the scene's World).
        value, _out, _bg = default_world((0.5, 0.5, 0.5, 1.0))
        other, _o, _b = default_world((0.1, 0.2, 0.8, 1.0))
        other.name = "Blue"
        sky_world = object()
        layer = SimpleNamespace(world_override=value, use=True)
        single = SimpleNamespace(world=sky_world, render=SimpleNamespace(use_single_layer=True), view_layers=[layer])
        self.assertEqual(world_surface._rendered_worlds(single, layer), [value])
        agree = SimpleNamespace(world=value, render=SimpleNamespace(use_single_layer=False), view_layers=[
            SimpleNamespace(world_override=None, use=True), SimpleNamespace(world_override=value, use=True)])
        self.assertEqual(world_surface._rendered_worlds(agree, None), [value])
        differ = SimpleNamespace(world=sky_world, render=SimpleNamespace(use_single_layer=False, engine="CYCLES"),
                                 view_layers=[SimpleNamespace(world_override=value, use=True),
                                              SimpleNamespace(world_override=other, use=True)])
        self.assertEqual(world_surface._rendered_worlds(differ, None), [value, other])
        lit = world_surface.lighting(differ)
        self.assertEqual((lit["shows"], lit["worlds"]), ("PER_LAYER", ["World", "Blue"]))

    def test_layers_with_different_worlds_keep_the_scene_lights(self):
        # Review of 2d605587be1 (SHOULD): the scene's Sun and other lights light every rendered layer, so they stay;
        # only the World's facts (what it shows, its sky's sun, a Sun's angle from it) go. Review NIT: a layer on a
        # missing scene World is JSON null, apart from an override that happens to be named "None".
        value, _out, _bg = default_world()
        named_none, _o, _b = default_world()
        named_none.name = "None"
        identity = ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0))
        light = lambda name, kind: SimpleNamespace(   # noqa: E731
            name=name, type="LIGHT", hide_render=False, matrix_world=identity, data=SimpleNamespace(type=kind, energy=3.0))
        for scene_world, overrides, names in ((None, (None, named_none), [None, "None"]),
                                              (value, (None, named_none), ["World", "None"])):
            differ = SimpleNamespace(world=scene_world, render=SimpleNamespace(use_single_layer=False, engine="CYCLES"),
                                     view_layers=[SimpleNamespace(world_override=world, use=True) for world in overrides],
                                     objects=[light("Sun", "SUN"), light("Fill", "AREA"), light("Lamp", "POINT")])
            lit = world_surface.lighting(differ)
            self.assertEqual((lit["shows"], lit["worlds"]), ("PER_LAYER", names))
            self.assertEqual(lit["sun_lights"], [{"name": "Sun", "strength": 3.0, "bearing_deg": 0.0,
                                                  "elevation_deg": 90.0}])
            self.assertEqual(lit["other_lights"], {"AREA": 1, "POINT": 1})
            self.assertFalse({"sky_sun", "strength", "color"} & set(lit))

    def test_a_sky_that_reaches_nothing_shows_nothing_of_it(self):
        # A script that made the node but never linked it, or linked it through a muted link, still shows the colour.
        value, out, bg = default_world((0.5, 0.5, 0.5, 1.0))
        node = sky()
        value.node_tree.nodes.append(node)
        self.assertEqual(world_surface.shows(value)["shows"], "COLOR")
        value.node_tree.links.append(Link(node, "Color", bg, "Color", is_muted=True))
        shown = world_surface.shows(value)
        self.assertEqual((shown["shows"], shown["family"]), ("COLOR", "grey"))

    def test_the_output_targeting_the_engine_wins(self):
        out_all, out_cycles = output("All"), output("Cycles", target="CYCLES", active=False)
        warm, blue = background("Warm", (0.8, 0.3, 0.05, 1)), background("Blue", (0.05, 0.2, 0.8, 1))
        value = world([out_all, out_cycles, warm, blue], [Link(warm, "Background", out_all, "Surface"),
                                                          Link(blue, "Background", out_cycles, "Surface")])
        self.assertEqual(world_surface.shows(value, "CYCLES")["family"], "blue")
        self.assertEqual(world_surface.shows(value, "BLENDER_EEVEE")["family"], "warm")

    def test_nothing_linked_shows_nothing(self):
        out, bg = output(), background()
        self.assertEqual(world_surface.shows(world([out, bg], []))["shows"], "NOTHING")
        self.assertEqual(world_surface.shows(None), {"world": None, "shows": "NOTHING"})
        self.assertEqual(world_surface.shows(world([background()], []))["shows"], "NOTHING")  # No output at all.

    def test_an_rgb_node_is_flat_and_other_nodes_are_named(self):
        value, out, bg = default_world()
        rgb = Node("RGB", "RGB", outputs=[("Color", (0.9, 0.5, 0.1, 1))])
        value.node_tree.nodes.append(rgb)
        value.node_tree.links.append(Link(rgb, "Color", bg, "Color"))
        self.assertEqual(world_surface.shows(value)["family"], "warm")
        ramp = Node("Ramp", "VALTORGB", [("Fac", 0.5)], [("Color",)], label="Sky ramp")
        value.node_tree.nodes.append(ramp)
        value.node_tree.links[-1] = Link(ramp, "Color", bg, "Color")
        self.assertEqual(world_surface.shows(value)["color_from"], ["Background", "Sky ramp"])

    def test_a_muted_node_passes_only_its_internal_link(self):
        value, out, bg = default_world()
        node = sky()
        mix = Node("Mix", "MIX_SHADER", [("Fac", 0.5), ("A",), ("B",)], [("Shader",)], mute=True)
        mix.internal_links = [SimpleNamespace(from_socket=mix.inputs["A"])]
        value.node_tree.nodes += [node, mix]
        value.node_tree.links = [Link(mix, "Shader", out, "Surface"), Link(bg, "Background", mix, "A"),
                                 Link(node, "Color", mix, "B")]
        shown = world_surface.shows(value)
        self.assertEqual(shown["shows"], "COLOR")  # The sky feeds the muted node's other input: not rendered.

    def test_a_world_without_a_node_tree_shows_its_colour(self):
        value = SimpleNamespace(name="Old", color=(0.1, 0.3, 0.9), node_tree=None)
        self.assertEqual(world_surface.shows(value)["family"], "blue")

    def test_colour_families_are_the_graders_bands(self):
        for rgb, family in (((0.5, 0.5, 0.5), "grey"), ((0, 0, 0), "grey"), ((1, 0.55, 0.2), "warm"),
                            ((1, 0.1, 0.4), "warm"), ((0.2, 0.8, 0.2), "green"), ((0.1, 0.4, 1), "blue"),
                            ((0.6, 0.1, 0.9), "other"), ((0.5, 0.5, 0.55), "grey")):
            self.assertEqual(world_surface.colour_family(rgb), family, rgb)


class ScriptResults(unittest.TestCase):
    """A script's result says what the World shows only when the script changed it."""

    def test_a_changed_world_is_reported_and_an_unchanged_one_is_not(self):
        value, out, bg = default_world((0.5, 0.5, 0.5, 1.0))
        window = SimpleNamespace(scene=scene(value))
        before = world_before(window)
        self.assertNotIn("world", notes(window, {}, "pass", before))
        bg.inputs["Color"].default_value = (0.8, 0.4, 0.1, 1.0)
        reported = notes(window, {}, "pass", before)["world"]
        self.assertEqual((reported["shows"], reported["family"]), ("COLOR", "warm"))

    def test_a_silent_sky_fallback_reads_as_the_grey_it_left_with_a_note(self):
        # Regression: try: sky.sky_type = 'NISHITA' / except: a grey background; the reply claimed a physical sky.
        value, out, bg = default_world()
        window = SimpleNamespace(scene=scene(value))
        before = world_before(window)
        value.node_tree.nodes.append(sky())  # Made, then the enum raised before it was linked.
        bg.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
        code = "try:\n    sky.sky_type = 'NISHITA'\nexcept Exception:\n    bg.inputs[0].default_value = (.5, .5, .5, 1)\n"
        result = notes(window, {"success": True}, code, before)
        self.assertEqual((result["world"]["shows"], result["world"]["family"]), ("COLOR", "grey"))
        self.assertIn("NISHITA", result["api_notes"][0])

    @staticmethod
    def vector_mix():
        """A uniform Vector Mix whose Factor (Factor_Float) is the sky; Factor_Vector unavailable, as Blender has it."""
        value, out, bg = default_world((0.5, 0.5, 0.5, 1.0))
        node = sky()
        mix = Node("Mix", "MIX", [("Factor_Float",), ("Factor_Vector",), ("A_Vector",), ("B_Vector",)],
                   [("Result_Vector",)])
        mix.inputs["Factor_Vector"].is_unavailable = True
        value.node_tree.nodes.extend([node, mix])
        value.node_tree.links.extend([Link(node, "Color", mix, "Factor_Float"), Link(mix, "Result_Vector", bg, "Color")])
        return value, mix

    def test_a_link_the_renderer_stops_following_is_reported(self):
        # Review of 2d605587be1 (MUST): factor_mode NON_UNIFORM leaves the link in the graph and makes its socket
        # unavailable, so the sky no longer reaches the Surface; the digest holds the same eligibility traversal
        # reads, for any node type. Held out: a link that turns invalid, and one muted.
        for edit in ("unavailable", "invalid", "muted"):
            value, mix = self.vector_mix()
            window = SimpleNamespace(scene=scene(value))
            self.assertEqual(world_surface.shows(value)["shows"], "SKY")
            before = world_before(window)
            link = value.node_tree.links[-2]
            if edit == "unavailable":
                mix.inputs["Factor_Float"].is_unavailable, mix.inputs["Factor_Vector"].is_unavailable = True, False
            elif edit == "invalid":
                link.is_valid = False
            else:
                link.is_muted = True
            self.assertEqual(notes(window, {}, "pass", before)["world"]["shows"], "NODES", edit)

    def test_a_setting_that_changes_the_output_is_reported(self):
        # Review of 2d605587be1 (MUST): Clamp Result on a Color Mix in Add mode changes the rendered colour with no
        # socket touched; every setting the node's type adds (read from its RNA, no list of node types) counts.
        # Held out: legacy MixRGB use_clamp, an enum, a nested struct (a ramp element's position), an image.
        base = SimpleNamespace(properties=[Prop("name"), Prop("location"), Prop("rna_type")], base=None)
        ramp = SimpleNamespace(bl_rna=SimpleNamespace(properties=[Prop("elements")]),
                               elements=Collection([SimpleNamespace(bl_rna=SimpleNamespace(properties=[Prop("position")]),
                                                                    position=0.25)]))
        image = SimpleNamespace(bl_rna=base, name_full="Clouds.png")
        cases = (("ShaderNodeMix", "clamp_result", False, True), ("ShaderNodeMixRGB", "use_clamp", False, True),
                 ("ShaderNodeMix", "blend_type", "ADD", "MULTIPLY"),
                 ("ShaderNodeValToRGB", "color_ramp", ramp, None),
                 ("ShaderNodeTexEnvironment", "image", image, SimpleNamespace(bl_rna=base, name_full="Sunset.png")))
        own = {}   # Each type's own settings, as its RNA lists them (read once per type).
        for idname, name, _first, _second in cases:
            own.setdefault(idname, []).append(name)
        for idname, name, first, second in cases:
            value, out, bg = default_world((0.8, 0.0, 0.0, 1.0))
            settings = dict.fromkeys(own[idname], False)
            settings[name] = first
            node = Node("Node", "MIX", [("A_Color", (0.8, 0.0, 0.0, 1.0))], [("Result_Color",)], bl_idname=idname,
                        bl_rna=SimpleNamespace(properties=[*base.properties, *map(Prop, own[idname])], base=base),
                        **settings)
            value.node_tree.nodes.append(node)
            value.node_tree.links.append(Link(node, "Result_Color", bg, "Color"))
            window = SimpleNamespace(scene=scene(value))
            before = world_before(window)
            self.assertNotIn("world", notes(window, {}, "pass", before), name)
            node.location = (100.0, 0.0)   # Layout alone (Node's own property): nothing rendered changed.
            self.assertNotIn("world", notes(window, {}, "pass", before), name)
            if second is None:
                ramp.elements[0].position = 0.75
            else:
                setattr(node, name, second)
            self.assertIn("world", notes(window, {}, "pass", before), name)

    def test_every_node_and_exact_values_count(self):
        # Review of 4959a5bafcb (MUST, the node-257 case): a change past the 256th node, or below the 4th decimal.
        value, out, bg = default_world()
        value.node_tree.nodes.extend(Node("Value %d" % index, "VALUE", [("Value", 1.0)]) for index in range(300))
        before = world_surface.fingerprint(scene(value))
        value.node_tree.nodes[-1].inputs["Value"].default_value = 0.99997
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)
        rgb = Node("RGB", "RGB", outputs=[("Color", (0.9, 0.5, 0.1, 1.0))])   # Its colour is its output's value.
        value.node_tree.nodes.append(rgb)
        before = world_surface.fingerprint(scene(value))
        rgb.outputs["Color"].default_value = (0.1, 0.5, 0.9, 1.0)
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)
        group_tree = SimpleNamespace(bl_rna=SimpleNamespace(properties=[]), name_full="Glow", nodes=[], links=[])
        group = Node("Group", "GROUP", bl_idname="ShaderNodeGroup", node_tree=group_tree,
                     bl_rna=SimpleNamespace(properties=[Prop("node_tree")], base=None))
        group_tree.nodes.append(Node("Inner", "VALUE", [("Value", 1.0)]))
        group_tree.nodes.append(group)   # A group inside itself: digested once.
        value.node_tree.nodes.append(group)
        before = world_surface.fingerprint(scene(value))
        group_tree.nodes[0].inputs["Value"].default_value = 2.0
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)

    def test_stored_values_identity_and_whole_collections_count(self):
        # Review of 9b9d7290aa0 (MUST): a threshold turns the smallest change into a visible one, so values are kept as
        # stored; a curve's 257th point counts; a local group sharing a linked group's full name is its own graph.
        value, out, bg = default_world()
        node = Node("Value", "VALUE", [("Value", 0.0)])
        value.node_tree.nodes.append(node)
        before = world_surface.fingerprint(scene(value))
        node.inputs["Value"].default_value = 2.0 ** -22
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)
        point = lambda x: SimpleNamespace(bl_rna=SimpleNamespace(properties=[Prop("location")]),   # noqa: E731
                                          location=(x, x))
        mapping = SimpleNamespace(bl_rna=SimpleNamespace(properties=[Prop("points")]),
                                  points=Collection(point(index / 300.0) for index in range(300)))
        curves = Node("Curves", "CURVE_RGB", bl_idname="ShaderNodeRGBCurve", mapping=mapping,
                      bl_rna=SimpleNamespace(properties=[Prop("mapping")], base=None))
        value.node_tree.nodes.append(curves)
        before = world_surface.fingerprint(scene(value))
        mapping.points[-1].location = (1.0, 0.5)
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)
        groups = []
        for uid in (1, 2):   # A linked "Glow" from library "LookDev" and a local "Glow [LookDev]": one full name.
            tree = SimpleNamespace(bl_rna=SimpleNamespace(properties=[]), name_full="Glow [LookDev]", session_uid=uid,
                                   nodes=[Node("Inner", "VALUE", [("Value", 1.0)])], links=[])
            groups.append(Node("Group %d" % uid, "GROUP", bl_idname="ShaderNodeGroup", node_tree=tree,
                               bl_rna=SimpleNamespace(properties=[Prop("node_tree")], base=None)))
        value.node_tree.nodes.extend(groups)
        before = world_surface.fingerprint(scene(value))
        groups[1].node_tree.nodes[0].inputs["Value"].default_value = 2.0
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)

    def test_add_on_settings_are_never_read(self):
        # Review of 9b9d7290aa0 (MUST): a setting an add-on defines in Python (RNA is_runtime) has a Python getter; the
        # digest runs outside the script's Undo step, so it never calls one. Blender's own settings are still read.
        calls = []

        class AddOnNode(Node):
            @property
            def strength_from_python(self):
                calls.append(1)
                return 1.0

            @property
            def target(self):   # Review of b503eeca255 (MUST): a name the digest reads for World Outputs.
                calls.append(2)
                return "ALL"

        value, out, bg = default_world()
        node = AddOnNode("Custom", "GROUP", bl_idname="ShaderNodeCustomTest", clamp=False,
                         bl_rna=SimpleNamespace(properties=[Prop("strength_from_python", is_runtime=True),
                                                            Prop("target", is_runtime=True), Prop("clamp")], base=None))
        value.node_tree.nodes.append(node)
        before = world_surface.fingerprint(scene(value))
        node.clamp = True
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)
        self.assertEqual(calls, [])

    def test_a_custom_groups_inherited_graph_and_colliding_numbers_count(self):
        # Review of b503eeca255 (MUST): a registered custom shader group inherits its node_tree, which Cycles evaluates,
        # so its inner edit counts; and the digest is of the exact text, as Python's numeric hash equates 2**-61 and 1.0.
        value, out, bg = default_world()
        inner = SimpleNamespace(bl_rna=SimpleNamespace(properties=[]), name_full="Glow", session_uid=7,
                                nodes=[Node("Inner", "VALUE", [("Value", 1.0)])], links=[])
        base = SimpleNamespace(properties=[Prop("node_tree")], base=None)
        custom = Node("Custom", "GROUP", bl_idname="AngeloCustomGroupTest", node_tree=inner,
                      bl_rna=SimpleNamespace(properties=[Prop("node_tree")], base=base))
        value.node_tree.nodes.append(custom)
        before = world_surface.fingerprint(scene(value))
        inner.nodes[0].inputs["Value"].default_value = 2.0
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)
        self.assertEqual(hash(2.0 ** -61), hash(1.0))   # The collision the digest must not inherit.
        node = Node("Value", "VALUE", [("Value", 2.0 ** -61)])
        value.node_tree.nodes.append(node)
        before = world_surface.fingerprint(scene(value))
        node.inputs["Value"].default_value = 1.0
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)

    def test_an_add_on_override_or_socket_is_never_read_and_re_registration_counts(self):
        # Review of 0fad974637f (MUST): a name an add-on re-registers over Blender's (node_tree here) is the add-on's in
        # the read, and a socket's default_value may be add-on Python: neither getter runs. A type re-registered under
        # the same bl_idname is a new definition, decided anew.
        calls = []

        class Overriding(Node):
            @property
            def node_tree(self):
                calls.append("node_tree")
                return None

        class AddOnSocket(SimpleNamespace):
            @property
            def default_value(self):
                calls.append("default_value")
                return 1.0

        value, out, bg = default_world()
        node = Overriding("Custom", "GROUP", bl_idname="AngeloOverrideTest",
                          bl_rna=SimpleNamespace(properties=[Prop("node_tree"), Prop("node_tree", is_runtime=True)],
                                                 base=SimpleNamespace(properties=[Prop("node_tree")], base=None)))
        node.inputs = Sockets([AddOnSocket(identifier="Level", is_unavailable=False, bl_idname="AngeloSocketTest",
                                           bl_rna=SimpleNamespace(properties=[Prop("default_value", is_runtime=True)]))])
        value.node_tree.nodes.append(node)
        world_surface.fingerprint(scene(value))
        self.assertEqual(calls, [])
        first = Node("Again", "MIX", bl_idname="AngeloReRegistered", clamp=False,
                     bl_rna=SimpleNamespace(properties=[Prop("clamp", is_runtime=True)], base=None))
        value.node_tree.nodes.append(first)
        self.assertNotIn("clamp", world_surface._rna_facts(first)[0])
        second = Node("Again", "MIX", bl_idname="AngeloReRegistered", clamp=False,
                      bl_rna=SimpleNamespace(properties=[Prop("clamp")], base=None))   # Re-registered natively.
        self.assertIn("clamp", world_surface._rna_facts(second)[0])

    def test_an_add_on_property_on_a_base_leaves_blenders_own_definitions_read(self):
        # Review of 2fbff9226b8 (MUST): an add-on adding default_value to NodeSocket itself (a runtime definition on the
        # base) must not hide a colour socket's own definition, which Blender reads first; the digest and shows() keep
        # its value. The same rule for a node setting (held out: clamp), and a name only the add-on defines stays unread.
        value, out, bg = default_world()
        base = SimpleNamespace(properties=[Prop("default_value", is_runtime=True)], base=None)
        rna = SimpleNamespace(properties=[Prop("default_value", is_runtime=True), Prop("default_value")], base=base)
        for socket in bg.inputs:
            socket.bl_rna = rna
        before = world_surface.fingerprint(scene(value))
        bg.inputs["Color"].default_value = (0.9, 0.2, 0.1, 1.0)
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)
        self.assertEqual(world_surface.shows(value, "BLENDER_EEVEE")["color"], [0.9, 0.2, 0.1])
        node_base = SimpleNamespace(properties=[Prop("clamp", is_runtime=True)], base=None)
        node = Node("Mix", "MIX", bl_idname="ShaderNodeMix", clamp=False, bl_rna=SimpleNamespace(
            properties=[Prop("clamp", is_runtime=True), Prop("clamp")], base=node_base))
        self.assertIn("clamp", world_surface._rna_facts(node)[0])
        value.node_tree.nodes.append(node)   # Review of 23aee763087 (MUST): its own setting, so its edit counts.
        before = world_surface.fingerprint(scene(value))
        node.clamp = True
        self.assertNotEqual(world_surface.fingerprint(scene(value)), before)
        shared = Node("Math", "MATH", bl_idname="ShaderNodeMath", mute=False, bl_rna=SimpleNamespace(
            properties=[Prop("mute"), Prop("operation")], base=SimpleNamespace(properties=[Prop("mute")], base=None)))
        self.assertEqual(world_surface._rna_facts(shared)[1], ("operation",))   # A base's native setting is shared.
        only = SimpleNamespace(bl_rna=SimpleNamespace(properties=[Prop("default_value", is_runtime=True)], base=None))
        self.assertNotIn("default_value", world_surface._rna_facts(only)[0])

    def test_nan_payloads_and_signed_zeros_are_told_apart(self):
        # Review of 0fad974637f (SHOULD): every stored float, by its bits where == cannot tell them apart.
        import struct
        quiet, other_payload = (struct.unpack("<d", struct.pack("<Q", bits))[0]
                             for bits in (0x7FF8000000000000, 0x7FF8000000000001))
        for a, b in ((0.0, -0.0), (quiet, other_payload), (quiet, -quiet)):
            self.assertNotEqual(world_surface._number(a), world_surface._number(b), (a, b))
        self.assertEqual(world_surface._number(quiet), world_surface._number(quiet))

    def test_a_sky_type_edit_is_reported_without_rna(self):
        # Review of 9b9d7290aa0 (SHOULD): an object with Blender's node attributes and no RNA still has its Sky's type
        # read (the module's duck-typed contract), as its sun and aerosols are.
        value, out, bg = default_world()
        node = sky("PREETHAM", sun_direction=(0.0, 0.0, 1.0))   # The older types' sun is a direction.
        value.node_tree.nodes.append(node)
        value.node_tree.links.append(Link(node, "Color", bg, "Color"))
        window = SimpleNamespace(scene=scene(value))
        before = world_before(window)
        node.sky_type = "HOSEK_WILKIE"
        self.assertEqual(notes(window, {}, "pass", before)["world"]["sky"]["type"], "HOSEK_WILKIE")

    def test_an_unreadable_world_leaves_the_result_as_it_was(self):
        window = SimpleNamespace(scene=SimpleNamespace(world=SimpleNamespace(name="W"), render=None))
        self.assertIsNone(world_before(window))
        # Only the script's own id (script_store), which needs no World.
        self.assertEqual(notes(window, {"success": True}, "pass", None), {"success": True, "script": script_id("pass")})


if __name__ == "__main__":
    unittest.main()
