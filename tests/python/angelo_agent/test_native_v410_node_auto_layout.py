# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.1.0 Default Left-to-Right Node Editor Auto-Layout (no bpy)."""

from pathlib import Path
import time
from types import SimpleNamespace
import unittest

from angelo_agent import (
    action_catalog,
    action_signature_card,
    agent_discovery_guides,
    feature_guide,
    headless_fast_path,
    headless_mcp_contract,
    node_graph_auto_layout as auto_layout,
    node_graph_bounds as bounds,
    node_graph_coauthor as coauthor,
    node_graph_layout as layout,
    node_layout_setting as setting,
)

_NEXT_AID = 1000


def _next_aid():
    global _NEXT_AID
    _NEXT_AID += 1
    return _NEXT_AID


class _MockSocket:
    def __init__(self, name, sock_type="FLOAT", *, linked=False, enabled=True, hide=False,
                 hide_value=False, is_multi_input=False):
        self.name = name
        self.identifier = name
        self.type = sock_type
        self.is_linked = linked
        self.enabled = enabled
        self.hide = hide
        self.hide_value = hide_value
        self.is_multi_input = is_multi_input


class _MockPanel:
    def __init__(self, is_collapsed=True):
        self.is_collapsed = is_collapsed


class _MockNode:
    """Blender-faithful node mock where ``location`` is parent-relative and ``location_absolute`` is world-space."""

    def __init__(self, name, bl_idname, *, location=(0.0, 0.0), width=140.0, height=100.0,
                 dimensions=(0.0, 0.0), inputs=(), outputs=(), panels=(), hide=False,
                 select=False, parent=None, paired_output=None, label="", label_size=20,
                 shrink=True, show_preview=False):
        self.name = name
        self.bl_idname = bl_idname
        self.angelo_identifier = _next_aid()
        self.width = width
        self.height = height
        self.dimensions = list(dimensions)
        self.inputs = list(inputs)
        self.outputs = list(outputs)
        self.panel_states = list(panels)
        self.hide = hide
        self.select = select
        self.parent = parent
        self.paired_output = paired_output
        self.label = label
        self.label_size = label_size
        self.shrink = shrink
        self.show_preview = show_preview
        self.use_custom_color = False
        self.color = (0.2, 0.2, 0.2)
        self._props = {}
        self._loc = [float(location[0]), float(location[1])]

    def keys(self):
        return self._props.keys()

    def get(self, key, default=None):
        return self._props.get(key, default)

    def __getitem__(self, key):
        return self._props[key]

    def __setitem__(self, key, val):
        self._props[key] = val

    def _parent_abs(self):
        if self.parent is None:
            return (0.0, 0.0)
        return self.parent.location_absolute

    @property
    def location(self):
        return tuple(self._loc)

    @location.setter
    def location(self, val):
        self._loc = [float(val[0]), float(val[1])]

    @property
    def location_absolute(self):
        px, py = self._parent_abs()
        return (self._loc[0] + px, self._loc[1] + py)

    @location_absolute.setter
    def location_absolute(self, val):
        px, py = self._parent_abs()
        self._loc = [float(val[0]) - px, float(val[1]) - py]


class _MockLink:
    def __init__(self, from_node, from_socket, to_node, to_socket, *, is_muted=False):
        self.from_node = from_node
        self.from_socket = from_socket
        self.to_node = to_node
        self.to_socket = to_socket
        self.is_muted = is_muted
        self.is_valid = True


class _MockNodeCollection(list):
    def new(self, bl_idname):
        base = bl_idname
        idx = 1
        existing = {n.name for n in self}
        name = base
        while name in existing:
            name = f"{base}.{idx:03d}"
            idx += 1
        ins = [_MockSocket("Input")] if bl_idname == "NodeReroute" else []
        outs = [_MockSocket("Output")] if bl_idname == "NodeReroute" else []
        n = _MockNode(name, bl_idname, inputs=ins, outputs=outs)
        self.append(n)
        return n


class _MockLinkCollection(list):
    def new(self, from_sock, to_sock, from_node=None, to_node=None, *, is_muted=False):
        if from_node is None or to_node is None:
            # Resolve owning nodes via parent tree attached on links
            for n in self._tree.nodes:
                if from_node is None and from_sock in n.outputs:
                    from_node = n
                if to_node is None and to_sock in n.inputs:
                    to_node = n
        lk = _MockLink(from_node, from_sock, to_node, to_sock, is_muted=is_muted)
        from_sock.is_linked = True
        to_sock.is_linked = True
        self.append(lk)
        return lk


class _MockTree:
    def __init__(self, name="Shader Nodetree", bl_idname="ShaderNodeTree", *, library=None,
                 override_library=None, is_editable=True, session_uid=1):
        self.name = name
        self.bl_idname = bl_idname
        self.library = library
        self.override_library = override_library
        self.is_editable = is_editable
        self.session_uid = session_uid
        self.nodes = _MockNodeCollection()
        self.links = _MockLinkCollection()
        self.links._tree = self

    def add(self, node):
        self.nodes.append(node)
        return node

    def link(self, src, out_idx, dst, in_idx, *, is_muted=False):
        so, si = src.outputs[out_idx], dst.inputs[in_idx]
        return self.links.new(so, si, src, dst, is_muted=is_muted)


def _principled(name="BSDF", *, location=(0.0, 0.0)):
    return _MockNode(
        name, "ShaderNodeBsdfPrincipled", location=location, width=240.0,
        inputs=[_MockSocket("Base Color", "RGBA"), _MockSocket("Metallic"), _MockSocket("Roughness"),
                _MockSocket("IOR"), _MockSocket("Alpha"), _MockSocket("Normal", "VECTOR")],
        outputs=[_MockSocket("BSDF", "SHADER")],
        panels=[_MockPanel(True) for _ in range(7)],
    )


def _tex_image(name, *, location=(0.0, 0.0)):
    return _MockNode(
        name, "ShaderNodeTexImage", location=location, width=240.0,
        inputs=[_MockSocket("Vector", "VECTOR")],
        outputs=[_MockSocket("Color", "RGBA"), _MockSocket("Alpha")],
    )


class TestNodeGraphLayoutEngine(unittest.TestCase):
    def test_pbr_tree_zero_overlap_socket_order_and_zero_droop(self):
        tree = _MockTree("PBRMat")
        tc = tree.add(_MockNode("TexCoord", "ShaderNodeTexCoord", outputs=[_MockSocket("UV", "VECTOR")]))
        mp = tree.add(_MockNode("Mapping", "ShaderNodeMapping",
                                inputs=[_MockSocket("Vector", "VECTOR"), _MockSocket("Location", "VECTOR"),
                                        _MockSocket("Rotation", "VECTOR"), _MockSocket("Scale", "VECTOR")],
                                outputs=[_MockSocket("Vector", "VECTOR")]))
        t_bc = tree.add(_tex_image("Tex_BaseColor"))
        t_mt = tree.add(_tex_image("Tex_Metallic"))
        t_rg = tree.add(_tex_image("Tex_Roughness"))
        t_nm = tree.add(_tex_image("Tex_Normal"))
        nrm = tree.add(_MockNode("NormalMap", "ShaderNodeNormalMap",
                                 inputs=[_MockSocket("Strength"), _MockSocket("Color", "RGBA")],
                                 outputs=[_MockSocket("Normal", "VECTOR")]))
        bsdf = tree.add(_principled("Principled BSDF"))
        out = tree.add(_MockNode("Material Output", "ShaderNodeOutputMaterial",
                                 inputs=[_MockSocket("Surface", "SHADER")]))

        tree.link(tc, 0, mp, 0)
        for tx in (t_bc, t_mt, t_rg, t_nm):
            tree.link(mp, 0, tx, 0)
        tree.link(t_bc, 0, bsdf, 0)
        tree.link(t_mt, 0, bsdf, 1)
        tree.link(t_rg, 0, bsdf, 2)
        tree.link(t_nm, 0, nrm, 1)
        tree.link(nrm, 0, bsdf, 5)
        tree.link(bsdf, 0, out, 0)

        rep = layout.arrange_node_tree(tree)
        self.assertEqual(rep["overlaps_after"], 0)
        self.assertEqual(rep["backward_links"], 0)
        self.assertEqual(layout.find_overlaps(tree), [])
        for lk in tree.links:
            self.assertLess(lk.from_node.location_absolute[0], lk.to_node.location_absolute[0])
        self.assertGreater(t_bc.location_absolute[1], t_mt.location_absolute[1])
        self.assertGreater(t_mt.location_absolute[1], t_rg.location_absolute[1])
        self.assertGreater(t_rg.location_absolute[1], t_nm.location_absolute[1])
        # PAV centered vertical packing: BSDF must sit near the vertical center of its texture column (no ~460 px droop!)
        tex_ys = [0.5 * (layout.node_rect(t)[1] + layout.node_rect(t)[3]) for t in (t_bc, t_mt, t_rg, t_nm)]
        bsdf_cy = 0.5 * (layout.node_rect(bsdf)[1] + layout.node_rect(bsdf)[3])
        self.assertLess(abs(bsdf_cy - sum(tex_ys) / len(tex_ys)), 160.0)

    def test_alap_pins_primary_sources_and_pulls_short_internal_branches(self):
        tree = _MockTree("GNTree", bl_idname="GeometryNodeTree")
        gin = tree.add(_MockNode("Group Input", "NodeGroupInput", outputs=[_MockSocket("Geo")]))
        pos = tree.add(_MockNode("Position", "GeometryNodeInputPosition", outputs=[_MockSocket("Pos")]))
        nz = tree.add(_MockNode("Noise", "ShaderNodeTexNoise", inputs=[_MockSocket("V")], outputs=[_MockSocket("F")]))
        vm = tree.add(_MockNode("VectorMath", "ShaderNodeVectorMath", inputs=[_MockSocket("A")], outputs=[_MockSocket("V")]))
        val = tree.add(_MockNode("ScaleVal", "ShaderNodeValue", outputs=[_MockSocket("V")]))
        sp = tree.add(_MockNode("Set Position", "GeometryNodeSetPosition",
                                inputs=[_MockSocket("Geo"), _MockSocket("Offset"), _MockSocket("Sel")],
                                outputs=[_MockSocket("Geo")]))
        gout = tree.add(_MockNode("Group Output", "NodeGroupOutput", inputs=[_MockSocket("Geo")]))

        tree.link(gin, 0, sp, 0)
        tree.link(pos, 0, nz, 0)
        tree.link(nz, 0, vm, 0)
        tree.link(vm, 0, sp, 1)
        tree.link(val, 0, sp, 2)
        tree.link(sp, 0, gout, 0)

        rep = layout.arrange_node_tree(tree)
        # Group Input stays pinned at layer 0 (far left), while ordinary Value pulls beside Set Position!
        self.assertEqual(rep["layers_map"]["Group Input"], 0)
        self.assertEqual(rep["layers_map"]["ScaleVal"], rep["layers_map"]["Set Position"] - 1)
        self.assertEqual(rep["layers_map"]["Group Output"], max(rep["layers_map"].values()))
        self.assertEqual(rep["overlaps_after"], 0)

    def test_selected_only_avoids_unselected_obstacles_and_reports_honestly(self):
        tree = _MockTree("SelectedObstacle")
        a = tree.add(_MockNode("A", "ShaderNodeValue", location=(-500.0, 0.0), select=True, outputs=[_MockSocket("V")]))
        b = tree.add(_MockNode("B", "ShaderNodeMath", location=(500.0, 0.0), select=True, inputs=[_MockSocket("V")]))
        fixed = tree.add(_MockNode("Fixed", "ShaderNodeValue", location=(115.0, 0.0), select=False))
        tree.link(a, 0, b, 0)

        rep = layout.arrange_node_tree(tree, selected_only=True)
        self.assertEqual(fixed.location_absolute, (115.0, 0.0))
        self.assertEqual(rep["overlaps_after"], 0)
        self.assertEqual(layout.find_overlaps(tree), [])
        self.assertLess(a.location_absolute[0], b.location_absolute[0])

    def test_place_new_nodes_locally_keeps_multi_node_chain_strictly_left_to_right(self):
        tree = _MockTree("LocalChain")
        bsdf = tree.add(_principled("BSDF", location=(10.0, 0.0)))
        out = tree.add(_MockNode("Out", "ShaderNodeOutputMaterial", location=(350.0, 0.0), inputs=[_MockSocket("S")]))
        tree.link(bsdf, 0, out, 0)

        tc = tree.add(_MockNode("TC", "ShaderNodeTexCoord", outputs=[_MockSocket("UV")]))
        nz = tree.add(_MockNode("Noise", "ShaderNodeTexNoise", inputs=[_MockSocket("V")], outputs=[_MockSocket("F")]))
        rmp = tree.add(_MockNode("Ramp", "ShaderNodeValToRGB", width=240.0, inputs=[_MockSocket("F")], outputs=[_MockSocket("C")]))
        tree.link(tc, 0, nz, 0)
        tree.link(nz, 0, rmp, 0)
        tree.link(rmp, 0, bsdf, 0)

        placed = layout.place_new_nodes_locally(tree, ["TC", "Noise", "Ramp"])
        self.assertEqual(placed, 3)
        self.assertEqual(bsdf.location_absolute, (10.0, 0.0))
        self.assertEqual(out.location_absolute, (350.0, 0.0))
        self.assertLess(tc.location_absolute[0], nz.location_absolute[0])
        self.assertLess(nz.location_absolute[0], rmp.location_absolute[0])
        self.assertLess(rmp.location_absolute[0], bsdf.location_absolute[0])
        self.assertEqual(layout.find_overlaps(tree), [])

    def test_anchor_aware_bounds_collapsed_reroute_preview_and_shrink_false_frames(self):
        tree = _MockTree("NativeBounds")
        # 16-socket collapsed node, reroute, show_preview node, shrink=False frame with label_size=64, empty frame
        col_n = tree.add(_MockNode("Collapsed16", "ShaderNodeBsdfPrincipled", hide=True,
                                   inputs=[_MockSocket(f"I{i}") for i in range(16)], outputs=[_MockSocket("O")]))
        rr = tree.add(_MockNode("Reroute", "NodeReroute", inputs=[_MockSocket("I")], outputs=[_MockSocket("O")]))
        prv = tree.add(_MockNode("PreviewTex", "ShaderNodeTexNoise", show_preview=True,
                                 inputs=[_MockSocket("V")], outputs=[_MockSocket("C")]))
        fr = tree.add(_MockNode("ManualFrame", "NodeFrame", location=(-900.0, 900.0), width=400.0, height=300.0,
                                label="Big Artist Header", label_size=64, shrink=False))
        empty_fr = tree.add(_MockNode("EmptyFrame", "NodeFrame", location=(0.0, 0.0), width=180.0, height=120.0, label="Notes"))
        in_fr = tree.add(_MockNode("InFrame", "ShaderNodeValue", parent=fr, outputs=[_MockSocket("V")]))
        tree.link(in_fr, 0, rr, 0)
        tree.link(rr, 0, col_n, 0)
        tree.link(col_n, 0, prv, 0)

        rep = layout.arrange_node_tree(tree, preserve_frames=True)
        self.assertEqual(rep["overlaps_after"], 0)
        self.assertEqual(layout.find_overlaps(tree, include_frames=True), [])
        # shrink=False frame must have been updated near its child (NOT left stranded at (-900, 900))
        self.assertLess(abs(fr.location_absolute[0] - in_fr.location_absolute[0]), 60.0)
        self.assertGreaterEqual(fr.location_absolute[1] - in_fr.location_absolute[1], 100.0)
        # Empty frame must not collide with any node or ManualFrame
        self.assertEqual(bounds.find_overlaps(tree, include_frames=True), [])
        self.assertNotEqual(empty_fr.location_absolute, col_n.location_absolute)

    def test_allowlist_rejects_generation_flow_custom_trees_and_readonly_overrides(self):
        flow_real = _MockTree("Flow", bl_idname="ANGELO_GenerationFlowTree")
        flow_real.add(_MockNode("A", "FlowNodeA"))
        flow_real.add(_MockNode("B", "FlowNodeB"))
        self.assertFalse(layout.is_layoutable_tree(flow_real))
        self.assertEqual(layout.arrange_node_tree(flow_real)["nodes_laid_out"], 0)

        custom = _MockTree("Custom3P", bl_idname="CustomVendorNodeTree")
        self.assertFalse(layout.is_layoutable_tree(custom))

        linked = _MockTree("Linked", bl_idname="ShaderNodeTree", library=SimpleNamespace(name="lib.blend"))
        self.assertFalse(layout.is_layoutable_tree(linked))

        ro_override = _MockTree("Override", bl_idname="ShaderNodeTree", override_library=object(), is_editable=False)
        self.assertFalse(layout.is_layoutable_tree(ro_override))

    def test_geometry_zone_interior_grouped_and_ordered_left_to_right(self):
        tree = _MockTree("GNZone", bl_idname="GeometryNodeTree")
        gin = tree.add(_MockNode("Group Input", "NodeGroupInput", outputs=[_MockSocket("G")]))
        z_out = tree.add(_MockNode("Repeat Output", "GeometryNodeRepeatOutput",
                                   inputs=[_MockSocket("G")], outputs=[_MockSocket("G")]))
        z_in = tree.add(_MockNode("Repeat Input", "GeometryNodeRepeatInput",
                                  inputs=[_MockSocket("G")], outputs=[_MockSocket("G")], paired_output=z_out))
        z_mid = tree.add(_MockNode("SetPos", "GeometryNodeSetPosition",
                                   inputs=[_MockSocket("G")], outputs=[_MockSocket("G")]))
        gout = tree.add(_MockNode("Group Output", "NodeGroupOutput", inputs=[_MockSocket("G")]))
        tree.link(gin, 0, z_in, 0)
        tree.link(z_in, 0, z_mid, 0)
        tree.link(z_mid, 0, z_out, 0)
        tree.link(z_out, 0, gout, 0)

        rep = layout.arrange_node_tree(tree)
        self.assertEqual(rep["overlaps_after"], 0)
        self.assertLess(gin.location_absolute[0], z_in.location_absolute[0])
        self.assertLess(z_in.location_absolute[0], z_mid.location_absolute[0])
        self.assertLess(z_mid.location_absolute[0], z_out.location_absolute[0])
        self.assertLess(z_out.location_absolute[0], gout.location_absolute[0])

    def test_tidy_preserves_muted_links_multi_input_custom_frames_and_zero_frame_overlaps(self):
        tree = _MockTree("TidySafe", bl_idname="GeometryNodeTree")
        # Artist-customized AngeloFrame_ must NOT be deleted
        custom_fr = tree.add(_MockNode("AngeloFrame_CUSTOM", "NodeFrame", label="My Custom Look"))
        a = tree.add(_MockNode("A", "NodeGroupInput", outputs=[_MockSocket("G"), _MockSocket("F")]))
        b = tree.add(_MockNode("B", "GeometryNodeSubdivideMesh", inputs=[_MockSocket("G")], outputs=[_MockSocket("G")]))
        c = tree.add(_MockNode("C", "GeometryNodeSetPosition", inputs=[_MockSocket("G")], outputs=[_MockSocket("G")]))
        join = tree.add(_MockNode("Join", "GeometryNodeJoinGeometry",
                                  inputs=[_MockSocket("G", is_multi_input=True), _MockSocket("F")],
                                  outputs=[_MockSocket("G")]))
        out = tree.add(_MockNode("Out", "NodeGroupOutput", inputs=[_MockSocket("G")]))
        tree.link(a, 0, b, 0)
        tree.link(b, 0, c, 0)
        tree.link(c, 0, join, 0)
        # Long link into multi-input socket must NOT be rerouted; muted long link into normal socket keeps is_muted=True
        tree.link(a, 0, join, 0)
        tree.link(a, 1, join, 1, is_muted=True)
        tree.link(join, 0, out, 0)

        rep = coauthor.tidy_and_frame_node_tree(tree, add_frames=True, add_reroutes=True)
        self.assertIn(custom_fr, tree.nodes)
        # Multi-input direct link A -> Join stays direct (not replaced by reroute)
        self.assertTrue(any(lk.from_node == a and lk.to_node == join and lk.to_socket.is_multi_input for lk in tree.links))
        # Muted long link stays muted across all reroute segments
        muted_links = [lk for lk in tree.links if lk.is_muted]
        self.assertGreaterEqual(len(muted_links), 2)
        self.assertEqual(bounds.find_overlaps(tree, include_frames=True), [])
        self.assertGreater(rep["frames_added"], 0)


class TestAutoLayoutHooksScriptPassAndScale(unittest.TestCase):
    def tearDown(self):
        setting.set_enabled(True)

    def test_script_pass_detects_same_name_rebuild_and_never_starves_node_groups(self):
        # 300 materials + 1 Geometry Nodes group -> node_groups must be tracked (prioritized first!)
        mats = [SimpleNamespace(library=None, users=0, node_tree=_MockTree(f"M{i}", session_uid=10 + i)) for i in range(300)]
        gn = _MockTree("HeroGN", bl_idname="GeometryNodeTree", session_uid=5000)
        n1 = gn.add(_MockNode("A", "NodeGroupInput", location=(0.0, 0.0), outputs=[_MockSocket("G")]))
        n2 = gn.add(_MockNode("B", "NodeGroupOutput", location=(300.0, 0.0), inputs=[_MockSocket("G")]))
        gn.link(n1, 0, n2, 0)
        fake_bpy = SimpleNamespace(data=SimpleNamespace(
            materials=mats, worlds=[], lights=[], textures=[], linestyles=[], scenes=[], node_groups=[gn],
        ))
        sp = auto_layout.ScriptPass(fake_bpy)

        # Clear and rebuild GN with the EXACT same node names & link count, stacked at (0, 0)!
        gn.nodes.clear()
        gn.links.clear()
        rn1 = gn.add(_MockNode("A", "NodeGroupInput", location=(0.0, 0.0), outputs=[_MockSocket("G")]))
        rn2 = gn.add(_MockNode("B", "NodeGroupOutput", location=(0.0, 0.0), inputs=[_MockSocket("G")]))
        gn.link(rn1, 0, rn2, 0)

        res = sp.finish(fake_bpy, detailed=True)
        self.assertEqual(res["trees_arranged"], 1)
        self.assertIn("HeroGN", res["trees"])
        self.assertLess(rn1.location_absolute[0], rn2.location_absolute[0])

    def test_script_pass_skip_flag_and_preference_consistency(self):
        gn = _MockTree("LoadedBlendTree", bl_idname="GeometryNodeTree", session_uid=9000)
        a = gn.add(_MockNode("A", "NodeGroupInput", location=(0.0, 0.0), outputs=[_MockSocket("G")]))
        b = gn.add(_MockNode("B", "NodeGroupOutput", location=(0.0, 0.0), inputs=[_MockSocket("G")]))
        gn.link(a, 0, b, 0)
        empty_bpy = SimpleNamespace(data=SimpleNamespace(
            materials=[], worlds=[], lights=[], textures=[], linestyles=[], scenes=[], node_groups=[],
        ))
        loaded_bpy = SimpleNamespace(data=SimpleNamespace(
            materials=[], worlds=[], lights=[], textures=[], linestyles=[], scenes=[], node_groups=[gn],
        ))
        sp = auto_layout.ScriptPass(empty_bpy)
        self.assertEqual(sp.finish(loaded_bpy, skip=True), 0)
        self.assertEqual(a.location_absolute, (0.0, 0.0))

        setting.set_enabled(False)
        fin = auto_layout.finalize_generated_tree(gn)
        self.assertFalse(fin["laid_out"])
        self.assertEqual(fin["mode"], "disabled")

    def test_sweep_line_overlap_and_lazy_script_pass_performance(self):
        tree = _MockTree("Stacked1000", session_uid=7777)
        for i in range(1000):
            tree.add(_MockNode(f"N{i}", "ShaderNodeValue", location=(0.0, 0.0)))
        t0 = time.perf_counter()
        pairs = layout.find_overlaps(tree)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLessEqual(len(pairs), 512)
        self.assertLess(dt_ms, 250.0, f"sweep-line find_overlaps took {dt_ms:.1f} ms")

        clean = _MockTree("Clean2000", session_uid=7778)
        for i in range(2000):
            clean.add(_MockNode(f"C{i}", "ShaderNodeValue", location=(float(i * 250), 0.0)))
        fake_bpy = SimpleNamespace(data=SimpleNamespace(
            materials=[], worlds=[], lights=[], textures=[], linestyles=[], scenes=[], node_groups=[clean],
        ))
        t1 = time.perf_counter()
        sp = auto_layout.ScriptPass(fake_bpy)
        arranged = sp.finish(fake_bpy)
        noop_ms = (time.perf_counter() - t1) * 1000.0
        self.assertEqual(arranged, 0)
        self.assertLess(noop_ms, 250.0, f"no-op ScriptPass on 2000 nodes took {noop_ms:.1f} ms")

    def test_patch_layout_step_followed_by_add_still_arranges_new_nodes(self):
        tree = _MockTree("PatchFollowup")
        a = tree.add(_MockNode("A", "ShaderNodeValue", location=(0.0, 0.0), outputs=[_MockSocket("V")]))
        b = tree.add(_MockNode("B", "ShaderNodeMath", location=(300.0, 0.0), inputs=[_MockSocket("V")]))
        tree.link(a, 0, b, 0)
        snap = auto_layout.snapshot_tree(tree)
        exp_rep = auto_layout.apply_patch_layout_step(tree, {"op": "layout"})
        c = tree.add(_MockNode("C", "ShaderNodeValue", location=(0.0, 0.0), outputs=[_MockSocket("V")]))
        d = tree.add(_MockNode("D", "ShaderNodeMath", location=(0.0, 0.0), inputs=[_MockSocket("V")]))
        tree.link(c, 0, d, 0)
        lrep = auto_layout.finish_patch_layout(
            tree, snap, {"auto_layout": True}, set(), [], exp_rep, edits_since_layout=3,
        )
        self.assertTrue(lrep["laid_out"])
        self.assertEqual(layout.find_overlaps(tree), [])


class TestSchemaDiscoveryBudgetsAndLineCaps(unittest.TestCase):
    def test_discovery_search_manifest_sources_and_byte_budget(self):
        by_id = {g.id: g for g in feature_guide.GUIDES}
        self.assertIn("node_auto_layout", by_id)
        self.assertEqual(by_id["node_auto_layout"].paths, ())
        res = agent_discovery_guides.search_feature_catalog("nodes sit on top of each other", limit=5)
        self.assertIn("node_auto_layout", [r["id"] for r in res["matches"]])
        for src in ("action_signature_card.py", "v330_domain_nodes_scene_spec.py", "agent_discovery_guides_v410.py"):
            self.assertIn(src, headless_fast_path._MANIFEST_SOURCE_FILES)
        core_card = headless_mcp_contract.build_core_signature_card()
        self.assertLessEqual(len(core_card.encode("utf-8")), 4096)

    def test_module_line_caps_within_limits(self):
        root = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        caps = {
            "node_graph_layout_dag.py": 500,
            "node_graph_bounds.py": 500,
            "node_graph_layout.py": 500,
            "node_layout_setting.py": 500,
            "node_graph_auto_layout.py": 500,
            "node_editor_layout_ui.py": 500,
            "node_graph_coauthor.py": 500,
            "v330_domain_nodes_scene_spec.py": 450,
            "v330_domain_nodes_scene_ops.py": 450,
            "blender_tools.py": 500,
            "ui.py": 2250,
        }
        for name, cap in caps.items():
            lines = len((root / name).read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(lines, cap, f"{name} has {lines} lines (cap {cap})")


if __name__ == "__main__":
    unittest.main()
