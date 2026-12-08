# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host coverage for lighting and node map selection, admission and approval on stand-in Blender data."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from suite_isolation import next_session_uid  # Stub session ids: never reused (suite_isolation).

import sys
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import card_gallery
from package_isolation import stubbed_modules
from angelo_agent import bake_maps_card_light as light, bake_maps_extra as extra, bake_maps_facts as facts
from angelo_agent import bake_maps_nodes as nodes, bake_maps_text as text, card_kit as kit, ui_text
from angelo_agent.job_spec import JobRequestError, validate_job
from test_native_scatter_card import VIEW


def socket(name, identifier, enabled=True, kind="VALUE"):
    return SimpleNamespace(name=name, identifier=identifier, enabled=enabled, type=kind)


class NodeCollection(dict):
    def __init__(self, active):
        super().__init__({active.name: active})
        self.active = active


def material(name, node, outputs, editable=True):
    active = SimpleNamespace(name=node, outputs=outputs)
    active.as_pointer = lambda: id(active)
    made = SimpleNamespace(name=name, name_full=name, library=None, is_editable=editable,
                           node_tree=SimpleNamespace(nodes=NodeCollection(active)))
    made.session_uid = next_session_uid()
    return made


class Materials(dict):
    """Main material collection. Its name lookup can hide another material of the same name."""

    def __iter__(self):
        return iter(self.values())


def mesh(active_material, name="Linked"):
    made = SimpleNamespace(name=name, type='MESH', active_material=active_material,
                           data=SimpleNamespace(uv_layers=["UVMap"]), matrix_world=card_gallery._IDENTITY)
    made.evaluated_get = lambda _depsgraph: made
    made.session_uid = next_session_uid()
    return made


HOST = SimpleNamespace(redraw=lambda: None)


class CardTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.card = card_gallery.FACTORIES[("bake_maps_card", "BakeMapsCard")](stack)
        self.objects = sys.modules["bpy"].data.objects
        self.paint = material("Paint", "Noise Texture", [socket("Factor", "Fac"), socket("Color", "Color", kind="RGBA")])
        self.objects["Body_low"].active_material = self.paint   # The held object itself (card_identity).

    def click(self, action, value=None):
        if action in {"light_node", "light_output_open"}:
            value = next(data for name, data in self.compose().focus if name == action)
        if action == "light_output":
            (popover, _hits), = self.compose().kit_overlays()
            value = next(choice for choice, _label in popover[-1]["options"] if choice.identifier == value)
        self.card.act(action, value, HOST)

    def compose(self):
        return self.card._compose(VIEW, 1.0, 1000, kit.UiState())

    def test_folding_keeps_the_checked_maps_and_shows_the_count(self):
        self.click("light_toggle")
        self.click("light", "SHADOW")
        self.click("light_samples", "64")
        self.click("light_node")
        self.click("light_output_open")
        self.click("light_output", "Color")
        expected = self.card.request()
        self.assertEqual(expected["light_maps"], [{"map": "SHADOW"}])
        self.assertEqual(expected["samples"], 64)
        self.assertEqual(expected["node_maps"], [{"material": "Paint", "node": "Noise Texture", "output": "Color"}])
        self.click("light_toggle")
        self.assertEqual(self.card.request(), expected)
        disclosure = next(item for item in self.compose().items if item[0] == "disclosure" and item[7] == "light_toggle")
        self.assertEqual(disclosure[5], "Lighting and Node Maps (2)")

    def test_the_three_lists_take_turns_and_escape_closes_component_zero(self):
        self.click("pack_toggle")
        self.click("light_toggle")
        self.click("light_node")
        for action, value, expected in [
            ("packing_open", None, (True, None, False)),
            ("pack_open", "0", (False, 0, False)),
            ("light_output_open", None, (False, None, True)),
            ("packing_open", None, (True, None, False)),
            ("packing_open", None, (False, None, False)),
            ("light_output_open", None, (False, None, True)),
            ("pack_open", "0", (False, 0, False)),
        ]:
            with self.subTest(action=action, expected=expected):
                self.click(action, value)
                self.assertEqual((self.card.select_open, self.card.pack.open, self.card.light.open), expected)
        self.assertTrue(self.card.key_event(SimpleNamespace(type='ESC'), HOST))
        self.assertIsNone(self.card.pack.open)

    def test_repeated_output_labels_show_their_identifiers(self):
        self.paint.node_tree.nodes.active.outputs = [socket("Mask", "Socket_1"), socket("Mask", "Socket_2")]
        self.click("light_toggle")
        self.click("light_node")
        self.click("light_output_open")
        (popover, _hits), = self.compose().kit_overlays()
        self.assertEqual([(choice.identifier, label) for choice, label in popover[-1]["options"]],
                         [("Socket_1", "Mask (Socket_1)"), ("Socket_2", "Mask (Socket_2)")])

    def test_high_to_low_uses_an_eligible_source_active_material(self):
        source = material("High Paint", "Edge Wear", [socket("Mask", "Color")])
        self.objects["Body"].active_material = source
        self.card.auto = False
        self.card.maps.clear()
        self.click("light_toggle")
        self.click("light_node")
        self.click("light_output_open")
        self.click("light_output", "Color")
        self.click("light_toggle")
        self.click("mode", "high")
        self.assertNotIn("node_maps", self.card.request())
        self.assertNotIn(("bake", None), self.compose().focus)
        self.click("light_toggle")
        self.click("light_node")
        expected = [{"material": "High Paint", "node": "Edge Wear", "output": "Color"}]
        self.assertEqual(self.card.request()["node_maps"], expected)

        self.card.pairs = [("Body_low", ["Missing", "Linked", "Body"])]
        self.objects["Linked"] = mesh(material("Linked", "Ramp", [socket("Factor", "Fac")], editable=False))
        self.assertEqual(self.card.request()["node_maps"], expected)

        self.card.pairs = None
        self.objects["Body"].active_material = None
        self.assertNotIn("node_maps", self.card.request())
        builder = self.compose()
        self.assertNotIn(("bake", None), builder.focus)
        self.assertIn(light.SOURCE_NODE_NONE, " ".join(item[1].strip() for item in builder.items if item[0] == "text"))

    def test_active_material_or_node_changes_clear_a_checked_choice_with_the_same_names(self):
        self.click("light_toggle")
        self.click("light_node")
        old_toggle = next(data for name, data in self.compose().focus if name == "light_node")
        other = material(self.paint.name, "Noise Texture", [socket("Factor", "Fac")])
        self.paint.node_tree.nodes.active = other.node_tree.nodes.active
        self.card.act("light_node", old_toggle, HOST)   # A hit from the layout before the active node changed.
        self.assertIsNone(self.card.light.node)
        self.assertNotIn("node_maps", self.card.request())
        self.click("light_node")
        self.objects["Body_low"].active_material = other   # Same socket and node, different material identity.
        # The redraw check (version) as the card host calls it; where the objects are on screen needs a window.
        with patch.object(sys.modules["angelo_agent.bake_maps_card"].keep, "view_screen", lambda objects: None):
            self.card.version()
        self.assertIsNone(self.card.light.node)

    def test_reordering_keeps_the_socket_but_a_missing_socket_disarms_the_drawn_bake(self):
        self.click("light_toggle")
        self.click("light_node")
        self.click("light_output_open")
        self.click("light_output", "Color")
        node = self.paint.node_tree.nodes.active
        node.outputs.reverse()
        self.assertEqual(self.card.request()["node_maps"][0]["output"], "Color")
        drawn = next(data for action, data in self.compose().focus if action == "bake")
        node.outputs[0].enabled = False
        # Exercise the Bake hit drawn with the checkbox on, before any fresh layout or request.
        self.card.act("bake", drawn, HOST)
        self.assertIsNone(self.card.job)
        self.assertIsNone(self.card.light.node)
        self.assertNotIn("node_maps", self.card.request())
        self.click("light_node")
        self.assertEqual(self.card.request()["node_maps"][0]["output"], "Fac")

    def test_replacing_the_group_disarms_a_bake_drawn_for_the_same_color_socket(self):
        node = self.paint.node_tree.nodes.active
        node.node_tree = SimpleNamespace(name="Local Pattern", session_uid=61)
        self.click("light_toggle")
        self.click("light_node")
        self.click("light_output_open")
        self.click("light_output", "Color")
        drawn = next(data for action, data in self.compose().focus if action == "bake")
        self.assertEqual((drawn.identifier, drawn.socket_type, drawn.group_uid), ("Color", "RGBA", 61))

        node.node_tree = SimpleNamespace(name="Imported Pattern", session_uid=82)
        node.outputs = [socket(output.name, output.identifier, kind=output.type) for output in node.outputs]
        self.card.act("bake", drawn, HOST)
        self.assertIsNone(self.card.job)
        self.assertIsNone(self.card.light.node)
        self.assertFalse(self.card.light.open)
        self.assertNotIn("node_maps", self.card.request())
        toggle = next(data for action, data in self.compose().focus if action == "light_node")
        self.assertEqual(toggle.group_uid, 82)

    def test_a_component_lighting_map_without_passes_disables_bake_even_folded(self):
        self.click("light_toggle")
        self.click("light", "GLOSSY")
        for name in extra.LIGHTING:
            self.click("light_pass", name)
        self.click("light_toggle")
        self.assertEqual(self.card.request()["light_maps"], [{"map": "GLOSSY", "passes": []}])
        builder = self.compose()
        self.assertNotIn(("bake", None), builder.focus)
        self.assertIn(text.NEED_LIGHT_PASS, [item[-1]["title"] for item in builder.items if item[:2] == ("kit", "notice")])
        self.click("light_pass", "INDIRECT")
        self.assertIn(("bake", None), self.compose().focus)


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.paint = material("Paint", "Mask Ramp", [])
        self.node = self.paint.node_tree.nodes.active
        self.item = {"material": self.paint.name, "node": self.node.name}
        self.materials = Materials({self.paint.name: self.paint})
        self.bpy = SimpleNamespace(data=SimpleNamespace(materials=self.materials))
        self.enterContext(stubbed_modules({"bpy": self.bpy}))

    def test_identifier_precedes_display_name_and_duplicate_enabled_names_are_refused(self):
        first = socket("Socket_2", "Socket_1")
        second = socket("Mask", "Socket_2")
        third = socket("Mask", "Socket_3")
        self.node.outputs = [first, second, third, socket("Mask", "Socket_4", enabled=False)]
        self.assertIs(nodes.resolve(dict(self.item, output="Socket_2"))[2], second)
        with self.assertRaisesRegex(JobRequestError, "use one of these identifiers: Socket_2, Socket_3$") as caught:
            nodes.resolve(dict(self.item, output="Mask"))
        with patch.dict(ui_text._pgettext, {"iface": lambda msg, context=None:
                        "{output} sur {node}. Identifiants possibles {identifiers}." if msg.startswith(
                            "{node} has multiple outputs") else msg}):
            self.assertEqual(text.admission_refusal(caught.exception),
                             "Mask sur Mask Ramp. Identifiants possibles Socket_2, Socket_3.")
        third.enabled = False
        self.assertIs(nodes.resolve(dict(self.item, output="Mask"))[2], second)

    def test_defaults_are_shared_by_the_card_and_agent(self):
        self.node.outputs = [socket("Blend Factor", "Socket_1")]
        editor = light.LightEditor()
        found = (self.paint, self.node, self.node.outputs)
        editor.act("light_node", nodes.output_choice(self.paint, self.node, self.node.outputs[0]), lambda: found)
        card = editor.fields(found)
        agent = {"node_maps": [self.item]}
        def planned(request):
            return nodes.planned(nodes.check_bindings(request, None), [self.paint])
        self.assertEqual(planned(agent), planned(card))
        self.assertEqual(planned(agent)[0][0], "NODE:VALUE:MaskRampBlendFactor")

    def test_approval_facts_change_for_a_different_socket_with_the_same_display_name(self):
        self.node.outputs = [socket("Factor", "Socket_1"), socket("Factor", "Socket_2")]
        request = {"node_maps": [self.item], "material": True, "packing": "SEPARATE", "resolution": [1024, 1024]}

        def describe():
            bindings = nodes.check_bindings(request, None)
            emits = dict(nodes.planned(bindings, [self.paint]))
            plan = SimpleNamespace(target=SimpleNamespace(name="Body"), stem="Body", channels=list(emits),
                                   steps=[None], tiles=[], facts={}, sources=[])
            return facts.describe(SimpleNamespace(plans=[plan], request=request, atlas=None, material_ids={},
                                                  node_bindings=bindings,
                                                  output_files=facts.check_files([plan], None, request, None)))

        before = describe()
        self.node.outputs.reverse()
        after = describe()
        self.assertEqual(before["channels"], after["channels"])
        self.assertEqual(before["node_maps"], [{"name": "MaskRampFactor", "material": "Paint", "node": "Mask Ramp",
                                               "output_identifier": "Socket_1", "output": "Factor",
                                               "other_outputs": ["Factor"]}])
        self.assertEqual(after["node_maps"][0]["output_identifier"], "Socket_2")
        self.assertNotEqual(before, after)
        self.assertNotIn("material", after)
        self.assertIn("Node output Mask Ramp > Factor (Socket_1) in Paint", text.approval_lines(before, request))
        self.assertIn("Node output Mask Ramp > Factor (Socket_2) in Paint", text.approval_lines(after, request))
        self.assertEqual(text.receipt_lines({"maps": 1, "materials": [{"error": text.NO_MATERIAL_CHANNELS}]}),
                         ["Maps written: 1", "No material channels were baked."])

    def test_ambiguous_material_refusal_names_the_current_file_and_linked_libraries(self):
        self.node.outputs = [socket("Factor", "Fac")]
        for name in ("Metal Library.blend", "Finish Library.blend"):
            linked = material(self.paint.name, self.node.name, self.node.outputs)
            linked.library = SimpleNamespace(name=name, filepath="//libraries/" + name)
            self.materials[linked.name, name] = linked
        self.assertIs(self.materials.get(self.paint.name), self.paint)
        with self.assertRaises(JobRequestError) as caught:
            nodes.check_bindings({"node_maps": [self.item]}, None)
        error = caught.exception
        self.assertEqual(error.code, "VALIDATION")
        self.assertIn("Paint is in the current file", str(error))
        self.assertIn("Finish Library.blend, Metal Library.blend", str(error))
        self.assertNotIn("//libraries/", str(error))
        with patch.dict(ui_text._pgettext, {"iface": lambda msg, context=None:
                        "{material} existe aussi dans {libraries}." if msg == error.template else msg}):
            self.assertEqual(text.admission_refusal(error), "Paint existe aussi dans Finish Library.blend, "
                             "Metal Library.blend.")
        with (patch.object(ui_text, "language", return_value="ja"), self.assertRaises(JobRequestError) as japanese):
            nodes.check_bindings({"node_maps": [self.item]}, None)
        self.assertIn("Finish Library.blend、Metal Library.blend", text.admission_refusal(japanese.exception))
        self.assertEqual(str(japanese.exception), str(error))
        del self.materials[self.paint.name]
        with self.assertRaisesRegex(JobRequestError, r"multiple libraries \(Finish Library.blend, Metal Library.blend\)"):
            nodes.check_bindings({"node_maps": [self.item]}, None)

    def test_a_renamed_group_material_is_planned_emitted_and_reported_by_uid(self):
        from angelo_agent import bake_maps_emit as emit

        self.node.node_tree = SimpleNamespace(session_uid=123)
        self.node.angelo_identifier = 7
        output = socket("Flow Direction", "Socket_5", kind="VECTOR")
        self.node.outputs = [output]
        request = {"node_maps": [dict(self.item, name="Flow")]}
        bindings = nodes.check_bindings(request, None)
        old = self.paint.name
        self.paint.name = "Weathered Canvas"
        self.materials[self.paint.name] = self.paint
        impostor = material(old, self.node.name, [socket(output.name, output.identifier, kind=output.type)])
        impostor.node_tree.nodes.active.angelo_identifier = self.node.angelo_identifier
        impostor.node_tree.nodes.active.node_tree = self.node.node_tree
        self.materials[old] = impostor
        self.assertIs(self.materials.get(old), impostor)

        with patch.object(nodes, "_material_matches", side_effect=AssertionError("a second name admission")):
            self.assertEqual(nodes.check_bindings(request, bindings), bindings)
            nodes.check_read(bindings, [SimpleNamespace(graph_materials=[self.paint, impostor])])
            (channel, emits), = nodes.planned(bindings, [self.paint, impostor])
            self.assertEqual(channel, "NODE:VECTOR:Flow")
            self.assertEqual(nodes.planned(bindings, [impostor]), [])
            self.assertIs(emit._value(SimpleNamespace(material=self.paint), self.paint.node_tree, emits, None), output)
            self.assertEqual(
                emit._value(SimpleNamespace(material=impostor), impostor.node_tree, emits, None).rgb, emit.BLACK)
            self.assertEqual(nodes.describe(bindings)[0]["material"], self.paint.name)
            receipt = nodes.describe(bindings, receipt=True)[0]
        self.assertEqual((receipt["material"], receipt["material_uid"]), (self.paint.name, self.paint.session_uid))

    def test_a_material_on_a_hidden_object_cannot_be_replaced_by_a_read_namesake(self):
        from angelo_agent import bake_maps_plan

        self.node.outputs = [socket("Factor", "Fac")]
        hidden = SimpleNamespace(hide_render=True, material_slots=[SimpleNamespace(material=self.paint)])
        request = {"node_maps": [self.item], "maps": [], "packing": "SEPARATE"}
        bindings = nodes.check_bindings(request, None)
        admitted = hidden.material_slots[0].material
        admitted.name = "Paint on Hidden Panel"
        self.materials[admitted.name] = admitted
        used = material(self.item["material"], self.node.name, self.node.outputs)
        self.materials[used.name] = used
        visible = SimpleNamespace(session_uid=54, material_slots=[SimpleNamespace(material=used)])
        with (patch.object(bake_maps_plan, "_check_materials"),
              patch.object(bake_maps_plan, "_rendered_materials", return_value=([used], [])),
              patch.object(bake_maps_plan, "uv_tiles", return_value=[]),
              patch.object(bake_maps_plan.graph, "analyse", return_value={"values": {}, "approximated": (),
                                                                        "displacement": None}),
              self.assertRaisesRegex(JobRequestError, "None of the objects to bake reads the material Paint")):
            bake_maps_plan.plan_all([(visible, [], None)], request, view_layer=SimpleNamespace(material_override=None),
                                   node_bindings=bindings)

    def test_material_id_colors_are_bound_to_the_material_even_after_rename(self):
        from angelo_agent import bake_maps_emit as emit, bake_maps_names

        other = material(self.paint.name, "Speckle", [])
        other.name_full = self.paint.name + " [Asset Library]"
        plan = SimpleNamespace(graph_materials=[self.paint, other], channels=["MATERIAL_ID"], mesh={})
        palette = bake_maps_names.material_ids([plan])
        at_start = {row["material_uid"]: row for row in palette}
        self.assertEqual({row["material"] for row in palette}, {self.paint.name_full, other.name_full})
        old_id = plan.mesh["ids"][self.paint.session_uid]
        self.assertNotEqual(old_id, plan.mesh["ids"][other.session_uid])
        old_name = self.paint.name
        self.paint.name = self.paint.name_full = "Weathered Paint"
        self.materials[self.paint.name] = self.paint
        self.materials[old_name] = other
        self.assertEqual(emit._value(SimpleNamespace(material=self.paint), self.paint.node_tree, "MATERIAL_ID",
                                     None, plan.mesh).rgb, old_id)
        found = {row["material_uid"]: row for row in bake_maps_names.palette_labels(palette)}
        self.assertEqual(found[self.paint.session_uid], dict(at_start[self.paint.session_uid],
                                                            current_material="Weathered Paint"))

    def test_approval_only_shows_an_identifier_when_the_display_labels_collide(self):
        item = {"material": "Paint", "node": "Mask Ramp", "output": "Factor", "output_identifier": "FactorSocket",
                "other_outputs": ["Weight"]}
        detail = {"node_maps": [item]}
        self.assertIn("Node output Mask Ramp > Factor in Paint", text.approval_lines(detail, {}))
        with patch.dict(ui_text._pgettext, {"iface": lambda msg, context=None:
                        "Faktor" if msg in {"Factor", "Weight"} else msg}):
            self.assertIn("Node output Mask Ramp > Faktor (FactorSocket) in Paint", text.approval_lines(detail, {}))

    def test_wrapped_lighting_refusals_are_translated_at_display(self):
        message = "GLOSSY needs one of DIRECT, INDIRECT or COLOR"
        request = {"kind": "BAKE_MAPS", "target": "scn:" + "a" * 32 + ":1", "output": "maps",
                   "light_maps": [{"map": "GLOSSY", "passes": []}]}
        with self.assertRaises(JobRequestError) as caught:
            validate_job("angelo_job_start", request)
        error = caught.exception
        with patch.dict(ui_text._pgettext, {"iface": lambda msg, context=None:
                        "Choisissez au moins une passe." if msg == text.NEED_LIGHT_PASS else msg}):
            self.assertEqual(text.admission_refusal(error), "Choisissez au moins une passe.")
        self.assertEqual(str(error), message)

    def test_lighting_labels_use_the_active_languages_list_separator(self):
        channel = extra.light_channel("DIFFUSE", ("DIRECT", "COLOR"))
        with patch.object(ui_text, "language", return_value="ja"):
            self.assertEqual(text.channel_label(channel), "Diffuse Pass (Direct Light、Surface Color)")


if __name__ == "__main__":
    unittest.main()
