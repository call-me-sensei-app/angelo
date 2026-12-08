# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Regression tests for W2-D Core I/O, Startup/RNA, Undo/Delete/Copy-Paste, Animrig, and GeoNodes fixes."""

import math
import os
import pathlib
import struct
import sys
import tempfile
import typing
import unittest
from unittest import mock

import bpy


class StartupAndRnaFixTest(unittest.TestCase):
    def test_addon_servers_path_absent_fail_closed_on_enotdir(self):
        import importlib.util

        startup_file = (
            pathlib.Path(bpy.utils.resource_path('LOCAL'))
            / "scripts"
            / "startup"
            / "angelo_addon_servers.py"
        )
        if not startup_file.exists():
            # Fallback to source tree relative to this test file.
            startup_file = (
                pathlib.Path(__file__).resolve().parents[2]
                / "scripts"
                / "startup"
                / "angelo_addon_servers.py"
            )
        spec = importlib.util.spec_from_file_location("test_angelo_addon_servers", startup_file)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            missing_leaf = pathlib.Path(tmp) / "does_not_exist"
            self.assertTrue(mod._path_definitely_absent(missing_leaf))

            # Regular file at parent path -> ENOTDIR on child lookup MUST return False (fail closed).
            regular_file = pathlib.Path(tmp) / "not_a_dir"
            regular_file.write_text("blocker")
            blocked_child = regular_file / "policy.json"
            self.assertFalse(mod._path_definitely_absent(blocked_child))

    def test_bpy_rna_annotated_and_no_type_check_fallback(self):
        class AnnotatedProps(bpy.types.PropertyGroup):
            plain_val: bpy.props.FloatProperty(name="Plain", default=2.5)
            ann_val: typing.Annotated[bpy.props.FloatProperty(name="Ann", default=7.25), "meta"]

        @typing.no_type_check
        class NoTypeCheckProps(bpy.types.PropertyGroup):
            ntc_val: bpy.props.IntProperty(name="NTC", default=42)

        class EmptyProps(bpy.types.PropertyGroup):
            pass

        bpy.utils.register_class(AnnotatedProps)
        bpy.utils.register_class(NoTypeCheckProps)
        bpy.utils.register_class(EmptyProps)
        try:
            self.assertIn("plain_val", AnnotatedProps.bl_rna.properties)
            self.assertIn("ann_val", AnnotatedProps.bl_rna.properties)
            self.assertAlmostEqual(AnnotatedProps.bl_rna.properties["ann_val"].default, 7.25, places=5)
            # @typing.no_type_check causes typing.get_type_hints() to return {}, so fallback MUST
            # skip ntc_val rather than registering it via the fast path.
            self.assertNotIn("ntc_val", NoTypeCheckProps.bl_rna.properties)
        finally:
            bpy.utils.unregister_class(EmptyProps)
            bpy.utils.unregister_class(NoTypeCheckProps)
            bpy.utils.unregister_class(AnnotatedProps)


class DeleteCopyPasteUndoWriteOrderTest(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=False)

    def test_multi_collection_and_cross_selected_delete(self):
        scene = bpy.context.scene
        col_extra = bpy.data.collections.new("ExtraCol")
        scene.collection.children.link(col_extra)

        created = []
        for i in range(60):
            ob = bpy.data.objects.new(f"DelObj_{i}", None)
            scene.collection.objects.link(ob)
            if i % 2 == 0:
                col_extra.objects.link(ob)
            if i > 0 and i % 3 == 0:
                ob.parent = created[i - 1]
            created.append(ob)

        bpy.ops.object.select_all(action='DESELECT')
        for ob in created:
            ob.select_set(True)
        bpy.context.view_layer.objects.active = created[0]

        res = bpy.ops.object.delete(use_global=False)
        self.assertEqual(res, {'FINISHED'})
        for i in range(60):
            self.assertNotIn(f"DelObj_{i}", bpy.data.objects)

    def test_circular_copy_paste_preserves_local_scene_user(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_path = pathlib.Path(tmp) / "target.blend"
            lib_path = pathlib.Path(tmp) / "lib.blend"

            # 1. Create target.blend with local Scene "TargetScene" (virtual user only, us == 1).
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.context.scene.name = "TargetScene"
            bpy.ops.wm.save_as_mainfile(filepath=str(target_path))

            # 2. Create lib.blend linking TargetScene from target.blend, referenced by LibHolder.
            bpy.ops.wm.read_factory_settings(use_empty=True)
            with bpy.data.libraries.load(str(target_path), link=True) as (data_from, data_to):
                data_to.scenes = ["TargetScene"]
            linked_scene = bpy.data.scenes["TargetScene"]
            lib_ob = bpy.data.objects.new("LibHolder", None)
            lib_ob["circular_scene_ref"] = linked_scene
            bpy.context.scene.collection.objects.link(lib_ob)
            bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))

            # 3. Open fresh scene, link LibHolder from lib.blend, copy a local CopyCarrier
            # referencing LibHolder into the copybuffer.
            bpy.ops.wm.read_factory_settings(use_empty=True)
            with bpy.data.libraries.load(str(lib_path), link=True) as (data_from, data_to):
                data_to.objects = ["LibHolder"]
            linked_holder = bpy.data.objects["LibHolder"]
            carrier = bpy.data.objects.new("CopyCarrier", None)
            carrier["holder"] = linked_holder
            bpy.context.scene.collection.objects.link(carrier)
            bpy.ops.object.select_all(action='DESELECT')
            carrier.select_set(True)
            bpy.context.view_layer.objects.active = carrier
            self.assertEqual(bpy.ops.view3d.copybuffer(), {'FINISHED'})

            # 4. Reopen target.blend (where TargetScene has ONLY its virtual user), paste, save,
            # and reopen — TargetScene MUST retain its mandatory virtual user and survive save!
            bpy.ops.wm.open_mainfile(filepath=str(target_path))
            target_scene = bpy.data.scenes["TargetScene"]
            self.assertGreaterEqual(target_scene.users, 1)
            self.assertEqual(bpy.ops.view3d.pastebuffer(), {'FINISHED'})
            self.assertGreaterEqual(target_scene.users, 1)
            bpy.ops.wm.save_mainfile()

            bpy.ops.wm.open_mainfile(filepath=str(target_path))
            self.assertIn("TargetScene", bpy.data.scenes)
            self.assertIn("CopyCarrier", bpy.data.objects)

    def test_node_editor_circular_clipboard_paste_preserves_local_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_path = pathlib.Path(tmp) / "node_target.blend"

            # 1. Create target.blend with local object LocalNodeTarget and a GeometryNodeTree.
            bpy.ops.wm.read_factory_settings(use_empty=False)
            target_ob = bpy.data.objects.new("LocalNodeTarget", None)
            bpy.context.scene.collection.objects.link(target_ob)
            target_nt = bpy.data.node_groups.new("TargetGN", 'GeometryNodeTree')
            target_nt.use_fake_user = True
            bpy.ops.wm.save_as_mainfile(filepath=str(target_path))

            # 2. In a separate session, link LocalNodeTarget from target.blend, build a Geometry
            # Node Object Info node pointing to that linked object, and copy it to the node clipboard.
            bpy.ops.wm.read_factory_settings(use_empty=False)
            with bpy.data.libraries.load(str(target_path), link=True) as (data_from, data_to):
                data_to.objects = ["LocalNodeTarget"]
            linked_target = bpy.data.objects["LocalNodeTarget"]
            src_nt = bpy.data.node_groups.new("SrcGN", 'GeometryNodeTree')
            obj_info = src_nt.nodes.new('GeometryNodeObjectInfo')
            obj_info.inputs['Object'].default_value = linked_target
            obj_info.select = True
            src_nt.nodes.active = obj_info

            area = bpy.context.screen.areas[0]
            area.type = 'NODE_EDITOR'
            area.spaces.active.tree_type = 'GeometryNodeTree'
            area.spaces.active.node_tree = src_nt
            with bpy.context.temp_override(area=area, space_data=area.spaces.active):
                self.assertEqual(bpy.ops.node.clipboard_copy(), {'FINISHED'})

            # 3. Reopen target.blend and paste into TargetGN — the circular reference back to
            # target.blend MUST survive BKE_copybuffer_read and bind to local LocalNodeTarget!
            bpy.ops.wm.open_mainfile(filepath=str(target_path))
            dst_nt = bpy.data.node_groups["TargetGN"]
            local_target = bpy.data.objects["LocalNodeTarget"]
            area = bpy.context.screen.areas[0]
            area.type = 'NODE_EDITOR'
            area.spaces.active.tree_type = 'GeometryNodeTree'
            area.spaces.active.node_tree = dst_nt
            with bpy.context.temp_override(area=area, space_data=area.spaces.active):
                self.assertEqual(bpy.ops.node.clipboard_paste(), {'FINISHED'})

            pasted_nodes = [n for n in dst_nt.nodes if n.bl_idname == 'GeometryNodeObjectInfo']
            self.assertEqual(len(pasted_nodes), 1)
            self.assertEqual(pasted_nodes[0].inputs['Object'].default_value, local_target)

    def test_undo_object_actcol_change_and_id_add_remove(self):
        bpy.ops.mesh.primitive_cube_add()
        ob = bpy.context.active_object
        m1 = bpy.data.materials.new("M1")
        m2 = bpy.data.materials.new("M2")
        m1.diffuse_color = (0.1, 0.2, 0.3, 1.0)
        m2.diffuse_color = (0.9, 0.2, 0.3, 1.0)
        ob.data.materials.append(m1)
        ob.data.materials.append(m2)
        ob.active_material_index = 0

        driven = bpy.data.objects.new("DrivenEmpty", None)
        bpy.context.scene.collection.objects.link(driven)
        fcu = driven.driver_add("location", 2)
        var = fcu.driver.variables.new()
        var.name = "red"
        var.type = 'SINGLE_PROP'
        var.targets[0].id = ob
        var.targets[0].data_path = "active_material.diffuse_color[0]"
        fcu.driver.expression = "red"

        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        self.assertAlmostEqual(driven.evaluated_get(dg).location.z, 0.1, places=4)
        bpy.ops.ed.undo_push(message="Slot 0 (M1)")

        ob_name = ob.name
        ob.active_material_index = 1
        # Tag object & rebuild relations so the driver edge points to M2 before undo step 2.
        ob.update_tag()
        fcu.driver.expression = "red + 0.0"
        driven.update_tag()
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        self.assertAlmostEqual(driven.evaluated_get(dg).location.z, 0.9, places=4)
        bpy.ops.ed.undo_push(message="Slot 1 (M2)")

        # Undo back to Slot 0 (M1), then mutate M1 AFTER undo without touching relations —
        # depsgraph MUST have rebuilt the driver edge to M1 instead of retaining the stale edge to M2!
        self.assertEqual(bpy.ops.ed.undo(), {'FINISHED'})
        ob_after = bpy.data.objects[ob_name]
        driven_after = bpy.data.objects["DrivenEmpty"]
        m1_after = bpy.data.materials["M1"]
        self.assertEqual(ob_after.active_material_index, 0)
        m1_after.diffuse_color[0] = 0.77
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        self.assertAlmostEqual(driven_after.evaluated_get(dg).location.z, 0.77, places=4)

        # Adding & removing an ID between steps must not leave stale relations flag.
        extra = bpy.data.meshes.new("TempMesh")
        bpy.data.meshes.remove(extra)
        bpy.ops.ed.undo_push(message="After id remove")
        self.assertEqual(bpy.ops.ed.undo(), {'FINISHED'})

    def test_writefile_canonical_id_block_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            blend_path = pathlib.Path(tmp) / "order_check.blend"
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path), compress=False)
            raw = blend_path.read_bytes()
            # Uncompressed .blend starts with BLENDER header; verify ID block codes appear with
            # WM/SC before OB/ME/MA (reverse lbarray iteration order matching upstream).
            sc_pos = raw.find(b"SC\x00\x00")
            ob_pos = raw.find(b"OB\x00\x00")
            me_pos = raw.find(b"ME\x00\x00")
            self.assertNotEqual(sc_pos, -1)
            self.assertNotEqual(ob_pos, -1)
            self.assertNotEqual(me_pos, -1)
            self.assertLess(sc_pos, ob_pos)
            self.assertLess(ob_pos, me_pos)


class AnimrigAndGeoNodesFixTest(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def test_long_channel_group_names_unique(self):
        act = bpy.data.actions.new("LongGroupAct")
        slot = act.slots.new('OBJECT', "Obj")
        layer = act.layers.new("Layer")
        strip = layer.strips.new(type='KEYFRAME')
        bag = strip.channelbag(slot, ensure=True)

        prefix = "G" * 63
        g1 = bag.groups.new(prefix + "_first")
        g2 = bag.groups.new(prefix + "_second")
        self.assertNotEqual(g1.name, g2.name)
        self.assertLessEqual(len(g1.name.encode('utf-8')), 63)
        self.assertLessEqual(len(g2.name.encode('utf-8')), 63)

    def test_nla_quaternion_force_all_single_and_multi_path(self):
        """Verify NLA COMBINE quaternion force_all updates all 4 components under INSERTKEY_REPLACE
        when at least one component has a key at the current frame, in both single-path and
        multi-path (LocRot) keyframing."""
        for mode in ("single", "multi"):
            bpy.ops.wm.read_factory_settings(use_empty=False)
            ob = bpy.data.objects.new("QuatObj", None)
            ob.rotation_mode = 'QUATERNION'
            bpy.context.scene.collection.objects.link(ob)

            # Base NLA strip with non-identity quaternion so NLA COMBINE remapping sets force_all.
            base_act = bpy.data.actions.new("BaseAct")
            ob.animation_data_create()
            ob.animation_data.action = base_act
            ob.rotation_quaternion = (0.7071, 0.7071, 0.0, 0.0)
            ob.keyframe_insert("rotation_quaternion", frame=1)
            track = ob.animation_data.nla_tracks.new()
            strip = track.strips.new("BaseStrip", 1, base_act)
            strip.blend_type = 'COMBINE'

            # Active tweak action combining on top of the NLA stack (action_blend_type = 'COMBINE'),
            # with ONLY component 0 keyed at frame 1 (partial quaternion keys).
            tweak_act = bpy.data.actions.new("TweakAct")
            ob.animation_data.action = tweak_act
            ob.animation_data.action_blend_type = 'COMBINE'
            ob.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            ob.keyframe_insert("rotation_quaternion", index=0, frame=1)
            if mode == "multi":
                ob.keyframe_insert("location", index=0, frame=1)

            # Change quaternion and insert with INSERTKEY_REPLACE (+ location in multi-path via KeyingSet).
            ob.rotation_quaternion = (0.5, 0.5, 0.5, 0.5)
            ob.location = (3.0, 4.0, 5.0)
            bpy.context.scene.frame_set(1)
            if mode == "single":
                ob.keyframe_insert("rotation_quaternion", frame=1, options={'INSERTKEY_REPLACE'})
            else:
                ks = bpy.context.scene.keying_sets.new(idname="LocRotTest", name="LocRotTest")
                ks.paths.add(ob, "location")
                ks.paths.add(ob, "rotation_quaternion")
                bpy.ops.object.select_all(action='DESELECT')
                ob.select_set(True)
                bpy.context.view_layer.objects.active = ob
                # Exercise multi-path insert_keyframes with INSERTKEY_AVAILABLE via preferences.
                prev_avail = bpy.context.preferences.edit.use_keyframe_insert_available
                bpy.context.preferences.edit.use_keyframe_insert_available = True
                try:
                    view3d_area = next(
                        a for a in bpy.context.screen.areas if a.type == 'VIEW_3D'
                    )
                    with bpy.context.temp_override(area=view3d_area):
                        bpy.ops.anim.keyframe_insert_by_name(type='LocRotTest')
                finally:
                    bpy.context.preferences.edit.use_keyframe_insert_available = prev_avail

            slot = ob.animation_data.action_slot
            bag = tweak_act.layers[0].strips[0].channelbag(slot)
            quat_fcurves = [fc for fc in bag.fcurves if fc.data_path == "rotation_quaternion"]
            self.assertEqual(
                len(quat_fcurves),
                4,
                f"Expected all 4 quaternion F-Curves keyed under force_all in {mode} mode",
            )
            for fc in quat_fcurves:
                self.assertGreaterEqual(len(fc.keyframe_points), 1)

    def test_geonodes_field_edge_cases(self):
        # Build a mesh with 20,000 vertices (>16,384 parallel grouped Min/Max threshold).
        mesh = bpy.data.meshes.new("FieldMesh")
        n = 20000
        mesh.vertices.add(n)
        obj = bpy.data.objects.new("FieldObj", mesh)
        bpy.context.scene.collection.objects.link(obj)

        # Attributes for tests:
        # 1. signed_zero: group 0 starts with -0.0 then +0.0; group 1 starts with +0.0 then -0.0.
        # 2. inf_only: group 0 has all +inf; group 1 has all -inf.
        # 3. overflow_vals: group 0 has FLT_MAX; group 1 has alternating -1e20, +1e20.
        # 4. nan_median: group 0 has NaN + 1.0 + 2.0; group 1 has 1.0, 3.0, 5.0.
        # 5. int_wrap: [INT_MAX, 1, 1, ...]
        grp = mesh.attributes.new("grp", 'INT', 'POINT')
        grp.data.foreach_set("value", [i & 1 for i in range(n)])

        sz = mesh.attributes.new("signed_zero", 'FLOAT', 'POINT')
        sz_vals = [0.0] * n
        for i in range(n):
            if (i & 1) == 0:
                sz_vals[i] = -0.0 if i == 0 else 0.0
            else:
                sz_vals[i] = 0.0 if i == 1 else -0.0
        sz.data.foreach_set("value", sz_vals)

        inf_a = mesh.attributes.new("inf_vals", 'FLOAT', 'POINT')
        inf_a.data.foreach_set("value", [float('inf') if (i & 1) == 0 else float('-inf') for i in range(n)])

        flt_max = struct.unpack('<f', struct.pack('<I', 0x7F7FFFFF))[0]
        ov_a = mesh.attributes.new("overflow_vals", 'FLOAT', 'POINT')
        ov_vals = [flt_max if (i & 1) == 0 else (-1e20 if ((i >> 1) & 1) == 0 else 1e20) for i in range(n)]
        ov_a.data.foreach_set("value", ov_vals)

        nan_a = mesh.attributes.new("nan_vals", 'FLOAT', 'POINT')
        nan_vals = [float('nan') if i == 0 else float((i % 5) + 1) for i in range(n)]
        nan_a.data.foreach_set("value", nan_vals)

        iw_a = mesh.attributes.new("int_wrap", 'INT', 'POINT')
        iw_vals = [2147483647 if i == 0 else 1 for i in range(n)]
        iw_a.data.foreach_set("value", iw_vals)

        mod = obj.modifiers.new("GN", 'NODES')
        nt = bpy.data.node_groups.new("FieldTestTree", 'GeometryNodeTree')
        mod.node_group = nt
        nt.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
        nt.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')

        n_in = nt.nodes.new('NodeGroupInput')
        n_out = nt.nodes.new('NodeGroupOutput')

        def add_named_attr(name, dtype):
            node = nt.nodes.new('GeometryNodeInputNamedAttribute')
            node.data_type = dtype
            node.inputs['Name'].default_value = name
            return node.outputs['Attribute']

        grp_sock = add_named_attr("grp", 'INT')

        def store_attr(geo_sock, name, dtype, val_sock):
            st = nt.nodes.new('GeometryNodeStoreNamedAttribute')
            st.data_type = dtype
            st.domain = 'POINT'
            st.inputs['Name'].default_value = name
            nt.links.new(geo_sock, st.inputs['Geometry'])
            nt.links.new(val_sock, st.inputs['Value'])
            return st.outputs['Geometry']

        geo = n_in.outputs['Geometry']

        # Signed-zero grouped Min
        mm_sz = nt.nodes.new('GeometryNodeFieldMinAndMax')
        mm_sz.data_type = 'FLOAT'
        nt.links.new(add_named_attr("signed_zero", 'FLOAT'), mm_sz.inputs['Value'])
        nt.links.new(grp_sock, mm_sz.inputs['Group Index'])
        geo = store_attr(geo, "out_sz_min", 'FLOAT', mm_sz.outputs['Min'])

        # Inf grouped Min & Max
        mm_inf = nt.nodes.new('GeometryNodeFieldMinAndMax')
        mm_inf.data_type = 'FLOAT'
        nt.links.new(add_named_attr("inf_vals", 'FLOAT'), mm_inf.inputs['Value'])
        nt.links.new(grp_sock, mm_inf.inputs['Group Index'])
        geo = store_attr(geo, "out_inf_min", 'FLOAT', mm_inf.outputs['Min'])
        geo = store_attr(geo, "out_inf_max", 'FLOAT', mm_inf.outputs['Max'])

        # Mean overflow & Variance/StdDev overflow
        avg_ov = nt.nodes.new('GeometryNodeFieldAverage')
        avg_ov.data_type = 'FLOAT'
        nt.links.new(add_named_attr("overflow_vals", 'FLOAT'), avg_ov.inputs['Value'])
        nt.links.new(grp_sock, avg_ov.inputs['Group Index'])
        geo = store_attr(geo, "out_ov_mean", 'FLOAT', avg_ov.outputs['Mean'])

        var_ov = nt.nodes.new('GeometryNodeFieldVariance')
        var_ov.data_type = 'FLOAT'
        nt.links.new(add_named_attr("overflow_vals", 'FLOAT'), var_ov.inputs['Value'])
        nt.links.new(grp_sock, var_ov.inputs['Group Index'])
        geo = store_attr(geo, "out_ov_var", 'FLOAT', var_ov.outputs['Variance'])
        geo = store_attr(geo, "out_ov_std", 'FLOAT', var_ov.outputs['Standard Deviation'])

        # Median with NaN
        avg_nan = nt.nodes.new('GeometryNodeFieldAverage')
        avg_nan.data_type = 'FLOAT'
        nt.links.new(add_named_attr("nan_vals", 'FLOAT'), avg_nan.inputs['Value'])
        nt.links.new(grp_sock, avg_nan.inputs['Group Index'])
        geo = store_attr(geo, "out_nan_med", 'FLOAT', avg_nan.outputs['Median'])

        # Integer Accumulate wraparound (single group)
        acc_i = nt.nodes.new('GeometryNodeAccumulateField')
        acc_i.data_type = 'INT'
        nt.links.new(add_named_attr("int_wrap", 'INT'), acc_i.inputs['Value'])
        geo = store_attr(geo, "out_int_lead", 'INT', acc_i.outputs['Leading'])

        nt.links.new(geo, n_out.inputs['Geometry'])

        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(depsgraph)
        eval_mesh = eval_obj.to_mesh()
        try:
            # Verify signed zero bit pattern: group 0 (idx 0) -> -0.0, group 1 (idx 1) -> +0.0
            sz_out = [eval_mesh.attributes["out_sz_min"].data[0].value,
                      eval_mesh.attributes["out_sz_min"].data[1].value]
            self.assertTrue(math.copysign(1.0, sz_out[0]) < 0.0, f"Expected -0.0, got {sz_out[0]!r}")
            self.assertTrue(math.copysign(1.0, sz_out[1]) > 0.0, f"Expected +0.0, got {sz_out[1]!r}")

            # Verify +inf / -inf Min & Max
            self.assertTrue(math.isinf(eval_mesh.attributes["out_inf_min"].data[0].value))
            self.assertGreater(eval_mesh.attributes["out_inf_min"].data[0].value, 0.0)
            self.assertTrue(math.isinf(eval_mesh.attributes["out_inf_max"].data[1].value))
            self.assertLess(eval_mesh.attributes["out_inf_max"].data[1].value, 0.0)

            # Verify FLT_MAX mean/variance and 1e20 stddev do not overflow
            self.assertAlmostEqual(eval_mesh.attributes["out_ov_mean"].data[0].value, flt_max, delta=flt_max * 1e-6)
            self.assertEqual(eval_mesh.attributes["out_ov_var"].data[0].value, 0.0)
            self.assertAlmostEqual(eval_mesh.attributes["out_ov_std"].data[1].value, 1e20, delta=1e15)

            # Verify NaN median propagation vs valid group 1
            self.assertTrue(math.isnan(eval_mesh.attributes["out_nan_med"].data[0].value))
            self.assertFalse(math.isnan(eval_mesh.attributes["out_nan_med"].data[1].value))

            # Verify deterministic 32-bit wraparound: INT_MAX + 1 == INT_MIN (-2147483648)
            self.assertEqual(eval_mesh.attributes["out_int_lead"].data[0].value, 2147483647)
            self.assertEqual(eval_mesh.attributes["out_int_lead"].data[1].value, -2147483648)
        finally:
            eval_obj.to_mesh_clear()


def main():
    argv = [sys.argv[0]]
    if '--' in sys.argv:
        argv += sys.argv[sys.argv.index('--') + 1:]
    unittest.main(argv=argv)


if __name__ == "__main__":
    main()
