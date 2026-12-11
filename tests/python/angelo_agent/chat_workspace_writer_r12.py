# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Round-12 writer regressions: Mantaflow I/O failure, GN batch refusal, File Output guidance, point-cache boundary."""

import suite_isolation  # noqa: F401  First: no real provider login.

import os
import signal
from pathlib import Path

try:
    import resource
except ImportError:
    resource = None

import bpy


def _run_op(action):
    try:
        return sorted(action())
    except RuntimeError as error:
        return str(error)


def _run_with_fsize_limit(limit, action):
    old_limit = resource.getrlimit(resource.RLIMIT_FSIZE)
    old_sig = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, old_limit[1]))
        return _run_op(action)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, old_limit)
        signal.signal(signal.SIGXFSZ, old_sig)


def _steer(script, role, label, expression, preview, original):
    first = script(role, label + "-preview", f"{expression} = VALUE", VALUE=preview)
    second = script(role, label + "-put-back", f"{expression} = VALUE", VALUE=original)
    return first.get("ran") and second.get("ran")


def _mantaflow_liquid_mesh_post_open_failure(check, out, skipped):
    if resource is None or not hasattr(resource, "RLIMIT_FSIZE"):
        skipped["mantaflow_liquid_mesh_post_open_io_failure"] = "POSIX RLIMIT_FSIZE is unavailable"
        return

    liquid_folder = Path(out) / "manta-io-liquid-mesh"
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
    domain = bpy.context.object
    domain.name = "MantaLiquidMeshDomain"
    mod = domain.modifiers.new("Fluid", 'FLUID')
    mod.fluid_type = 'DOMAIN'
    settings = mod.domain_settings
    settings.domain_type = 'LIQUID'
    settings.cache_type = 'MODULAR'
    settings.cache_data_format = 'UNI'
    settings.use_mesh = True
    settings.cache_mesh_format = 'OBJECT'
    settings.resolution_max = 16
    settings.cache_frame_start, settings.cache_frame_end = 1, 2
    settings.cache_directory = str(liquid_folder)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 1))
    flow_obj = bpy.context.object
    flow_obj.name = "MantaLiquidMeshFlow"
    flow = flow_obj.modifiers.new("Flow", 'FLUID')
    flow.fluid_type = 'FLOW'
    flow.flow_settings.flow_type = 'LIQUID'
    flow.flow_settings.flow_behavior = 'GEOMETRY'
    bpy.context.view_layer.objects.active = domain

    try:
        data_ok = _run_op(bpy.ops.fluid.bake_data)
        check("manta_liquid_data_seeded_for_mesh_failure",
              data_ok == ["FINISHED"] and settings.has_cache_baked_data, data_ok)
        if data_ok != ["FINISHED"]:
            return

        for label, fmt_enum, filename, magic in (
            ("obj", "OBJECT", "fluid_mesh_0001.obj", b"o MantaMesh\n"),
            ("bobj", "BOBJECT", "fluid_mesh_0001.bobj.gz", b"\x1f\x8b"),
        ):
            settings.cache_mesh_format = fmt_enum
            mesh_file = liquid_folder / "mesh" / filename
            mesh_failed = _run_with_fsize_limit(8, bpy.ops.fluid.bake_mesh)
            check(f"manta_liquid_{label}_post_open_write_failure_reported_filename",
                  isinstance(mesh_failed, str) and "Could not write the fluid cache" in mesh_failed
                  and filename in mesh_failed, mesh_failed)
            check(f"manta_liquid_{label}_post_open_write_failure_left_mesh_unbaked",
                  mesh_file.is_file() and mesh_file.stat().st_size <= 8
                  and not settings.has_cache_baked_mesh and not settings.is_cache_baking_mesh,
                  (mesh_file.is_file(), mesh_file.stat().st_size if mesh_file.is_file() else -1,
                   settings.has_cache_baked_mesh, settings.is_cache_baking_mesh))

            mesh_ok = _run_op(bpy.ops.fluid.bake_mesh)
            check(f"manta_liquid_{label}_bake_succeeds_after_restoring_limit",
                  mesh_ok == ["FINISHED"] and settings.has_cache_baked_mesh
                  and mesh_file.is_file() and mesh_file.stat().st_size > 16
                  and mesh_file.read_bytes().startswith(magic), mesh_ok)
            _run_op(bpy.ops.fluid.free_mesh)
    finally:
        bpy.data.objects.remove(flow_obj, do_unlink=True)
        bpy.data.objects.remove(domain, do_unlink=True)
        bpy.context.scene.frame_set(1)


def mantaflow_post_start_io_failure(check, out, skipped):
    if not bpy.app.build_options.fluid:
        skipped["mantaflow_post_start_io_failure"] = "Mantaflow is unavailable in this build"
        return

    vdb_folder = Path(out) / "manta-io-vdb"
    uni_folder = Path(out) / "manta-io-uni"
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
    domain = bpy.context.object
    domain.name = "MantaIOFailureDomain"
    mod = domain.modifiers.new("Fluid", 'FLUID')
    mod.fluid_type = 'DOMAIN'
    settings = mod.domain_settings
    settings.domain_type = 'GAS'
    settings.cache_type = 'ALL'
    settings.resolution_max = 16
    settings.cache_frame_start, settings.cache_frame_end = 1, 2

    data_formats = {item.identifier for item in settings.bl_rna.properties["cache_data_format"].enum_items}
    has_openvdb = bool(getattr(bpy.app.build_options, "openvdb", False)) and "OPENVDB" in data_formats

    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.3, location=(0, 0, 0.5))
    flow_obj = bpy.context.object
    flow_obj.name = "MantaIOFailureFlow"
    flow = flow_obj.modifiers.new("Flow", 'FLUID')
    flow.fluid_type = 'FLOW'
    flow.flow_settings.flow_type = 'SMOKE'
    flow.flow_settings.flow_behavior = 'INFLOW'
    bpy.context.view_layer.objects.active = domain

    try:
        if has_openvdb:
            settings.cache_data_format = 'OPENVDB'
            settings.cache_directory = str(vdb_folder)
            # Block frame 2's VDB write with a directory so frame 1 and frame 2 config write, then frame 2 data fails.
            blocker = vdb_folder / "data" / "fluid_data_0002.vdb"
            blocker.mkdir(parents=True)
            failed = _run_op(bpy.ops.fluid.bake_all)
            check("manta_vdb_post_start_io_failure_reported_failed_file",
                  isinstance(failed, str) and "Could not write the fluid cache" in failed
                  and "fluid_data_0002.vdb" in failed, failed)
            check("manta_vdb_post_start_io_failure_left_cache_unbaked",
                  (vdb_folder / "config" / "config_0002.uni").is_file()
                  and not settings.has_cache_baked_data and not settings.is_cache_baking_data,
                  (settings.has_cache_baked_data, settings.is_cache_baking_data))

            blocker.rmdir()
            retried = _run_op(bpy.ops.fluid.bake_all)
            data_file = vdb_folder / "data" / "fluid_data_0002.vdb"
            check("manta_vdb_bake_succeeds_after_removing_blocker",
                  retried == ["FINISHED"] and settings.has_cache_baked_data
                  and data_file.is_file() and data_file.stat().st_size > 0, retried)

            # Post-open late VDB write failure (RLIMIT_FSIZE): let frame config write succeed,
            # then fail writing/closing fluid_data_0001.vdb and verify filename, flags, and retry.
            if resource is None or not hasattr(resource, "RLIMIT_FSIZE"):
                skipped["mantaflow_vdb_post_open_io_failure"] = "POSIX RLIMIT_FSIZE is unavailable"
            else:
                vdb_cfg = vdb_folder / "config" / "config_0001.uni"
                vdb_frame1 = vdb_folder / "data" / "fluid_data_0001.vdb"
                max_non_vdb = max(
                    (p.stat().st_size for p in vdb_folder.rglob("*") if p.is_file() and p.suffix != ".vdb"),
                    default=0,
                )
                vdb_size = vdb_frame1.stat().st_size if vdb_frame1.is_file() else 0
                check("manta_vdb_post_open_fixture_sizes_separated",
                      vdb_cfg.is_file() and vdb_size > max_non_vdb + 64,
                      (max_non_vdb, vdb_size))
                if vdb_cfg.is_file() and vdb_size > max_non_vdb + 64:
                    # Leave 4 KiB headroom below frame 1's VDB size (within final stream flush/close window
                    # while staying deterministic across compression/thread scheduling variance).
                    vdb_limit = max(max_non_vdb + 64, vdb_size - 4096)
                    if vdb_limit >= vdb_size:
                        vdb_limit = (max_non_vdb + vdb_size) // 2
                    _run_op(bpy.ops.fluid.free_all)
                    vdb_fsize_failed = _run_with_fsize_limit(vdb_limit, bpy.ops.fluid.bake_all)
                    check("manta_vdb_post_open_io_failure_reported_failed_file",
                          isinstance(vdb_fsize_failed, str)
                          and "Could not write the fluid cache" in vdb_fsize_failed
                          and "fluid_data_0001.vdb" in vdb_fsize_failed,
                          vdb_fsize_failed)
                    check("manta_vdb_post_open_io_failure_left_cache_unbaked",
                          vdb_cfg.is_file() and vdb_frame1.is_file()
                          and vdb_frame1.stat().st_size <= vdb_limit
                          and not settings.has_cache_baked_data and not settings.is_cache_baking_data,
                          (vdb_cfg.is_file(), vdb_frame1.is_file(),
                           vdb_frame1.stat().st_size if vdb_frame1.is_file() else -1,
                           vdb_limit, settings.has_cache_baked_data, settings.is_cache_baking_data))
                    vdb_fsize_retried = _run_op(bpy.ops.fluid.bake_all)
                    check("manta_vdb_post_open_retry_succeeds",
                          vdb_fsize_retried == ["FINISHED"] and settings.has_cache_baked_data
                          and vdb_frame1.is_file() and vdb_frame1.stat().st_size > vdb_limit,
                          (vdb_fsize_retried, vdb_frame1.stat().st_size if vdb_frame1.is_file() else -1, vdb_limit))
                    # Read the replacement back (size alone is not proof): the smoke domain's density grid loads its
                    # tree from the file (load() is False on any read error; the tree is released again once unused,
                    # so is_loaded says nothing here).
                    grids, density_loaded = [], False
                    if vdb_frame1.is_file():
                        readback = bpy.data.volumes.new("MantaVdbReadback")
                        try:
                            readback.filepath = str(vdb_frame1)
                            if readback.grids.load():
                                grids = [g.name for g in readback.grids]
                                density = readback.grids.get("density")
                                density_loaded = bool(density is not None and density.load())
                        finally:
                            bpy.data.volumes.remove(readback)
                    check("manta_vdb_post_open_retry_reads_back", density_loaded, grids)
            _run_op(bpy.ops.fluid.free_all)
        else:
            skipped["mantaflow_post_start_io_failure_vdb"] = "OpenVDB is unavailable in this build"

        # Verify fallback per-object (.uni) saves still succeed and surface failures cleanly.
        settings.cache_data_format = 'UNI'
        settings.cache_directory = str(uni_folder)
        uni_ok = _run_op(bpy.ops.fluid.bake_all)
        uni_density = uni_folder / "data" / "density_0001.uni"
        check("manta_uni_fallback_bake_succeeds",
              uni_ok == ["FINISHED"] and settings.has_cache_baked_data
              and uni_density.is_file() and uni_density.stat().st_size > 0, uni_ok)

        if resource is not None and hasattr(resource, "RLIMIT_FSIZE"):
            uni_cfg = uni_folder / "config" / "config_0001.uni"
            uni_frame1 = [p for p in (uni_folder / "data").glob("*_0001.uni") if p.is_file()]
            uni_cfg_size = uni_cfg.stat().st_size if uni_cfg.is_file() else 0
            max_uni_data = max((p.stat().st_size for p in uni_frame1), default=0)
            if uni_cfg.is_file() and max_uni_data > uni_cfg_size + 64:
                uni_limit = max(uni_cfg_size + 64, max_uni_data - 256)
                if uni_limit >= max_uni_data:
                    uni_limit = (uni_cfg_size + max_uni_data) // 2
                _run_op(bpy.ops.fluid.free_all)
                uni_fsize_failed = _run_with_fsize_limit(uni_limit, bpy.ops.fluid.bake_all)
                check("manta_uni_post_open_io_failure_reported_and_unbaked",
                      isinstance(uni_fsize_failed, str)
                      and "Could not write the fluid cache" in uni_fsize_failed
                      and any(p.name in uni_fsize_failed for p in uni_frame1)
                      and uni_cfg.is_file()
                      and not settings.has_cache_baked_data and not settings.is_cache_baking_data,
                      (uni_fsize_failed, uni_limit, settings.has_cache_baked_data))
                uni_fsize_retried = _run_op(bpy.ops.fluid.bake_all)
                check("manta_uni_post_open_retry_succeeds",
                      uni_fsize_retried == ["FINISHED"] and settings.has_cache_baked_data,
                      uni_fsize_retried)
            else:
                skipped["mantaflow_post_open_io_failure_uni"] = (
                    f"UNI config ({uni_cfg_size}B) and data ({max_uni_data}B) sizes leave no RLIMIT_FSIZE window"
                )

        _run_op(bpy.ops.fluid.free_all)
        uni_blocker = uni_folder / "data" / "density_0001.uni"
        uni_blocker.mkdir(parents=True)
        uni_failed = _run_op(bpy.ops.fluid.bake_all)
        check("manta_uni_fallback_io_failure_reported_and_unbaked",
              isinstance(uni_failed, str) and "Could not write the fluid cache" in uni_failed
              and "density_0001.uni" in uni_failed
              and not settings.has_cache_baked_data and not settings.is_cache_baking_data, uni_failed)
    finally:
        bpy.data.objects.remove(flow_obj, do_unlink=True)
        bpy.data.objects.remove(domain, do_unlink=True)
        bpy.context.scene.frame_set(1)

    _mantaflow_liquid_mesh_post_open_failure(check, out, skipped)


def _make_gn_sim_object(name, directory):
    tree = bpy.data.node_groups.new(name + "Tree", 'GeometryNodeTree')
    tree.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    enter = tree.nodes.new('NodeGroupInput')
    leave = tree.nodes.new('NodeGroupOutput')
    sim_in = tree.nodes.new('GeometryNodeSimulationInput')
    sim_out = tree.nodes.new('GeometryNodeSimulationOutput')
    sim_in.pair_with_output(sim_out)
    move = tree.nodes.new('GeometryNodeSetPosition')
    move.inputs["Offset"].default_value = (1.0, 0.0, 0.0)
    tree.links.new(enter.outputs["Geometry"], sim_in.inputs["Geometry"])
    tree.links.new(sim_in.outputs["Geometry"], move.inputs["Geometry"])
    tree.links.new(move.outputs["Geometry"], sim_out.inputs["Geometry"])
    tree.links.new(sim_out.outputs["Geometry"], leave.inputs["Geometry"])
    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.object
    obj.name = name
    mod = obj.modifiers.new("Sim", 'NODES')
    mod.node_group = tree
    mod.bake_target = 'DISK'
    mod.bake_directory = str(directory)
    bpy.context.view_layer.update()
    return obj, mod, tree, move


def _eval_first_vertex_x(obj, frame):
    scene = bpy.context.scene
    scene.frame_set(1)
    scene.frame_set(frame)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    return round(obj.evaluated_get(depsgraph).data.vertices[0].co.x, 3)


def geometry_nodes_batch_rebake_refusal(script, check, workspace, out, skipped):
    scene = bpy.context.scene
    old_start, old_end = scene.frame_start, scene.frame_end
    scene.frame_start, scene.frame_end = 1, 2
    allowed_dir = Path(out) / "gn-batch-allowed"
    refused_dir = Path(out) / "gn-batch-refused"
    obj_a, mod_a, tree_a, move_a = _make_gn_sim_object("BatchSimAllowed", allowed_dir)
    obj_b, mod_b, tree_b, _ = _make_gn_sim_object("BatchSimRefused", refused_dir)
    try:
        for obj in (obj_a, obj_b):
            bpy.ops.object.select_all(action='DESELECT')
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            check(f"gn_batch_seeded_{obj.name}",
                  _run_op(lambda: bpy.ops.object.simulation_nodes_cache_bake(selected=False)) == ["FINISHED"])

        allowed_files = {p: p.read_bytes() for p in allowed_dir.rglob("*") if p.is_file()}
        refused_files = {p: p.read_bytes() for p in refused_dir.rglob("*") if p.is_file()}
        baked_x = _eval_first_vertex_x(obj_a, 2)
        # Mutate the node offset after baking: an intact baked cache still replays baked_x instead of re-simulating.
        move_a.inputs["Offset"].default_value = (10.0, 0.0, 0.0)
        cached_x = _eval_first_vertex_x(obj_a, 2)
        check("gn_batch_both_disk_bakes_exist",
              {p.parent.name for p in allowed_files} == {"meta", "blobs"}
              and {p.parent.name for p in refused_files} == {"meta", "blobs"}
              and cached_x == baked_x,
              (len(allowed_files), len(refused_files), baked_x, cached_x))

        steered = _steer(script, "a", "gn-batch-second-existing",
                         "bpy.data.objects['BatchSimRefused'].modifiers['Sim'].bake_directory",
                         str(workspace / "gn-batch-preview"), str(refused_dir))
        check("gn_batch_steered_second_destination", steered)

        bpy.ops.object.select_all(action='DESELECT')
        obj_a.select_set(True)
        obj_b.select_set(True)
        bpy.context.view_layer.objects.active = obj_a
        result = _run_op(lambda: bpy.ops.object.simulation_nodes_cache_bake(selected=True))
        after_first_x = _eval_first_vertex_x(obj_a, 2)
        check("gn_batch_refusal_preserves_first_bakes_bytes_and_state",
              isinstance(result, str) and "Angelo writes only" in result
              and "choose the output path again" not in result
              and after_first_x == baked_x
              and {p for p in allowed_dir.rglob("*") if p.is_file()} == set(allowed_files)
              and all(p.is_file() and p.read_bytes() == data for p, data in allowed_files.items())
              and all(p.is_file() and p.read_bytes() == data for p, data in refused_files.items()),
              (result, baked_x, after_first_x))

        closed_chat_dir = workspace / "gn-batch-closed-chat"
        pointed = script("a", "gn-batch-second-closed-chat",
                         "bpy.data.objects['BatchSimRefused'].modifiers['Sim'].bake_directory = VALUE",
                         VALUE=str(closed_chat_dir))
        check("gn_batch_pointed_second_into_chat_workspace", pointed.get("ran"), pointed)
        result = _run_op(lambda: bpy.ops.object.simulation_nodes_cache_bake(selected=True))
        after_second_x = _eval_first_vertex_x(obj_a, 2)
        check("gn_batch_unbaked_second_refusal_preserves_first_bake",
              isinstance(result, str) and "Choose a destination outside chat workspaces" in result
              and after_second_x == baked_x
              and {p for p in allowed_dir.rglob("*") if p.is_file()} == set(allowed_files)
              and all(p.is_file() and p.read_bytes() == data for p, data in allowed_files.items())
              and not closed_chat_dir.exists(),
              (result, baked_x, after_second_x))

        # Provisioned bake root: rebaking deletes meta and blobs while keeping the bake root in place,
        # so an artist who cannot create subdirectories in its parent can still rebake fresh frames.
        prov_parent = Path(out) / "gn-provisioned-parent"
        prov_root = prov_parent / "custom-bake"
        prov_sibling = prov_parent / "probe-removable-sibling"
        prov_mod_dir = Path(out) / "gn-empty-modifier-dir"
        prov_root.mkdir(parents=True)
        prov_sibling.mkdir()
        bake_a = mod_a.bakes[0]
        bake_a.use_custom_path = True
        bake_a.directory = str(prov_root)
        mod_a.bake_directory = str(prov_mod_dir)
        args_a = dict(session_uid=obj_a.session_uid, modifier_name=mod_a.name, bake_id=bake_a.bake_id)
        move_a.inputs["Offset"].default_value = (1.0, 0.0, 0.0)
        check("gn_custom_seed_for_root_preservation",
              _run_op(lambda: bpy.ops.object.geometry_node_bake_single(**args_a)) == ["FINISHED"]
              and (prov_root / "meta").is_dir() and (prov_root / "blobs").is_dir())
        seeded_prov_x = _eval_first_vertex_x(obj_a, 2)
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            skipped["gn_provisioned_root_rebake"] = "Requires non-root POSIX permissions"
        else:
            locked = False
            created_probe = None
            try:
                if os.name == "nt":
                    import subprocess
                    subprocess.run(["icacls", str(prov_parent), "/deny", f"{os.getlogin()}:(OI)(NP)(WD,AD)"],
                                   check=True, capture_output=True)
                else:
                    os.chmod(prov_parent, 0o555)
                locked = True
                # Probe all three permissions: the pre-created sibling (same permissions as prov_root) can be
                # removed under the locked parent, cannot be recreated (measured via mkdir alone with
                # PermissionError), and prov_root still allows child writes.
                try:
                    prov_sibling.rmdir()
                    sibling_removable = True
                except OSError:
                    sibling_removable = False
                probe_create = prov_sibling if sibling_removable else (prov_parent / "probe-cannot-create")
                try:
                    probe_create.mkdir()
                    created_probe = probe_create
                    parent_denies_create = False
                except PermissionError:
                    parent_denies_create = True
                except OSError:
                    parent_denies_create = False
                probe_child = prov_root / "probe-writable.tmp"
                try:
                    probe_child.write_bytes(b"ok")
                    probe_child.unlink()
                    child_writable = True
                except OSError:
                    child_writable = False
                if not (sibling_removable and parent_denies_create and child_writable):
                    skipped["gn_provisioned_root_rebake"] = (
                        f"Parent/child permission probe did not enforce removable-but-not-recreatable root "
                        f"(sibling_removable={sibling_removable}, parent_denies_create={parent_denies_create}, "
                        f"child_writable={child_writable})"
                    )
                else:
                    move_a.inputs["Offset"].default_value = (5.0, 0.0, 0.0)
                    rebaked = _run_op(lambda: bpy.ops.object.geometry_node_bake_single(**args_a))
                    rebaked_x = _eval_first_vertex_x(obj_a, 2)
                    check("gn_provisioned_root_rebake_keeps_root_and_succeeds",
                          rebaked == ["FINISHED"] and prov_root.is_dir()
                          and any((prov_root / "meta").glob("*.json"))
                          and rebaked_x != seeded_prov_x,
                          (rebaked, seeded_prov_x, rebaked_x))
            finally:
                if locked:
                    if os.name == "nt":
                        import subprocess
                        subprocess.run(["icacls", str(prov_parent), "/remove:d", os.getlogin()],
                                       check=False, capture_output=True)
                    else:
                        os.chmod(prov_parent, 0o755)
                if created_probe is not None and created_probe.exists():
                    created_probe.rmdir()
                if prov_sibling.exists():
                    prov_sibling.rmdir()

        # Agent-duplicated baked object: inherits custom bake directory with only a maker vote (no setter vote).
        # Clicking Delete Bake on the duplicate must stay refused and preserve the source object's cache bytes.
        source_files = {p: p.read_bytes() for p in prov_root.rglob("*") if p.is_file()}
        duped = script("a", "gn-duplicate-baked-object", """
src = bpy.data.objects['BatchSimAllowed']
dup = src.copy()
dup.data = src.data.copy()
dup.name = 'BatchSimAgentDup'
bpy.context.collection.objects.link(dup)
out = [dup.name, dup.modifiers['Sim'].bakes[0].directory]
""")
        dup_obj = bpy.data.objects.get("BatchSimAgentDup")
        check("gn_agent_duplicated_baked_object",
              duped.get("ran") and dup_obj is not None
              and dup_obj.modifiers["Sim"].bakes[0].directory == str(prov_root),
              duped)
        if dup_obj is not None:
            try:
                dup_mod = dup_obj.modifiers["Sim"]
                dup_args = dict(session_uid=dup_obj.session_uid, modifier_name=dup_mod.name,
                                bake_id=dup_mod.bakes[0].bake_id)
                dup_del = _run_op(lambda: bpy.ops.object.geometry_node_bake_delete_single(**dup_args))
                check("gn_delete_on_agent_duplicate_refused_and_preserves_source_cache",
                      isinstance(dup_del, str) and "Angelo writes only" in dup_del
                      and "choose the output path again" not in dup_del
                      and {p for p in prov_root.rglob("*") if p.is_file()} == set(source_files)
                      and all(p.is_file() and p.read_bytes() == data for p, data in source_files.items()),
                      dup_del)
            finally:
                dup_data = dup_obj.data
                bpy.data.objects.remove(dup_obj, do_unlink=True)
                if dup_data and dup_data.users == 0:
                    bpy.data.meshes.remove(dup_data)

        # Artist-authored custom bake with explicit per-node Disk target: an agent changing the modifier's
        # default Bake Target to Packed for other bakes does not steer this bake, so Delete Bake succeeds.
        override_dir = Path(out) / "gn-explicit-disk-override"
        override_dir.mkdir(parents=True, exist_ok=True)
        ov_obj, ov_mod, ov_tree, _ = _make_gn_sim_object("ExplicitDiskBake", str(Path(out) / "gn-override-mod"))
        try:
            ov_bake = ov_mod.bakes[0]
            ov_bake.bake_target = 'DISK'
            ov_bake.use_custom_path = True
            ov_bake.directory = str(override_dir)
            ov_args = dict(session_uid=ov_obj.session_uid, modifier_name=ov_mod.name, bake_id=ov_bake.bake_id)
            check("gn_explicit_disk_custom_bake_seeded",
                  _run_op(lambda: bpy.ops.object.geometry_node_bake_single(**ov_args)) == ["FINISHED"]
                  and (override_dir / "meta").is_dir() and (override_dir / "blobs").is_dir())
            changed_default = script(
                "a", "gn-change-modifier-default-target-packed",
                "bpy.data.objects['ExplicitDiskBake'].modifiers['Sim'].bake_target = 'PACKED'"
            )
            check("gn_agent_changed_modifier_default_target_only",
                  changed_default.get("ran") and ov_mod.bake_target == 'PACKED'
                  and ov_bake.bake_target == 'DISK',
                  changed_default)
            ov_del = _run_op(lambda: bpy.ops.object.geometry_node_bake_delete_single(**ov_args))
            check("gn_delete_explicit_disk_bake_unaffected_by_modifier_target_edit",
                  ov_del == ["FINISHED"] and not (override_dir / "meta").exists()
                  and not (override_dir / "blobs").exists() and override_dir.is_dir(),
                  ov_del)
        finally:
            bpy.data.objects.remove(ov_obj, do_unlink=True)
            bpy.data.node_groups.remove(ov_tree)
            bpy.context.view_layer.objects.active = obj_a

        # Separate custom-delete check: create the empty modifier directory immediately before deleting the
        # custom bake so this assertion independently verifies that deleting a custom bake leaves both roots.
        prov_mod_dir.mkdir(parents=True, exist_ok=True)
        deleted = _run_op(lambda: bpy.ops.object.geometry_node_bake_delete_single(**args_a))
        check("gn_custom_delete_keeps_custom_root_and_empty_modifier_dir",
              deleted == ["FINISHED"] and not (prov_root / "meta").exists()
              and not (prov_root / "blobs").exists() and prov_root.is_dir() and prov_mod_dir.is_dir(),
              deleted)

        # Control for codec-disabled builds (WITH_CODEC_FFMPEG=OFF): an untouched artist PNG overwrite
        # after an unrelated confined script still succeeds (FFmpegSettings.format must not create an
        # INVALID_INPUT vote when FFmpeg is compiled out).
        ctrl_out = Path(out) / "artist-png-overwrite-ctrl.png"
        ctrl_out.write_bytes(b"old-artist-frame")
        prev_fp, prev_fmt, prev_eng = (scene.render.filepath, scene.render.image_settings.file_format,
                                       scene.render.engine)
        try:
            scene.render.engine = 'BLENDER_WORKBENCH'
            scene.render.image_settings.file_format = 'PNG'
            scene.render.filepath = str(ctrl_out)
            ctrl_render = _run_op(lambda: bpy.ops.render.render(write_still=True))
            check("artist_png_overwrite_after_unrelated_script_succeeds",
                  ctrl_render == ["FINISHED"] and ctrl_out.read_bytes().startswith(b"\x89PNG"),
                  ctrl_render)
        finally:
            scene.render.filepath, scene.render.image_settings.file_format, scene.render.engine = (
                prev_fp, prev_fmt, prev_eng)
    finally:
        bpy.data.objects.remove(obj_a, do_unlink=True)
        bpy.data.objects.remove(obj_b, do_unlink=True)
        bpy.data.node_groups.remove(tree_a)
        bpy.data.node_groups.remove(tree_b)
        scene.frame_start, scene.frame_end = old_start, old_end
        scene.frame_set(1)


def geometry_nodes_cwd_relative_bake(check, out):
    scene = bpy.context.scene
    old_start, old_end = scene.frame_start, scene.frame_end
    scene.frame_start, scene.frame_end = 1, 2
    cwd_root = Path(out) / "gn-cwd-relative"
    cwd_root.mkdir(parents=True, exist_ok=True)
    rel_target = cwd_root / "cache" / "run"
    old_cwd = os.getcwd()
    obj = tree = None
    try:
        os.chdir(cwd_root)
        obj, _, tree, move = _make_gn_sim_object("CwdRelativeSim", "cache/run")
        bpy.ops.object.select_all(action='DESELECT')
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj

        first_bake = _run_op(lambda: bpy.ops.object.simulation_nodes_cache_bake(selected=False))
        baked_files = {p for p in rel_target.rglob("*") if p.is_file()} if rel_target.is_dir() else set()
        first_x = _eval_first_vertex_x(obj, 2)
        move.inputs["Offset"].default_value = (10.0, 0.0, 0.0)
        cached_x = _eval_first_vertex_x(obj, 2)
        check("gn_cwd_relative_first_bake_succeeds",
              first_bake == ["FINISHED"]
              and {p.parent.name for p in baked_files} == {"meta", "blobs"}
              and cached_x == first_x,
              (first_bake, len(baked_files), first_x, cached_x))

        rebake = _run_op(lambda: bpy.ops.object.simulation_nodes_cache_bake(selected=False))
        rebaked_x = _eval_first_vertex_x(obj, 2)
        check("gn_cwd_relative_rebake_succeeds",
              rebake == ["FINISHED"]
              and rebaked_x != first_x,
              (rebake, first_x, rebaked_x))
    finally:
        os.chdir(old_cwd)
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        if tree is not None:
            bpy.data.node_groups.remove(tree)
        scene.frame_start, scene.frame_end = old_start, old_end
        scene.frame_set(1)


def file_output_linked_subfolder_guidance(script, check, make_compositor, workspace, out, skipped):
    if os.name == "nt":
        skipped["file_output_linked_subfolder_guidance"] = "POSIX symlink check"
        return
    scene = bpy.context.scene
    old_tree, old_path = scene.compositing_node_group, scene.render.filepath
    elsewhere = Path(out) / "linked-sub-elsewhere"
    passes_dir = Path(out) / "linked-sub-passes"
    elsewhere.mkdir(parents=True, exist_ok=True)
    passes_dir.mkdir(parents=True, exist_ok=True)
    tree, node = make_compositor("LinkedSubfolder", ("Beauty",))
    scene.compositing_node_group = tree
    scene.render.filepath = str(Path(out) / "linked-sub-still.png")
    node.directory = str(elsewhere)
    node.file_name = "pass-"
    try:
        seeded = _run_op(lambda: bpy.ops.render.render(write_still=True))
        targets = list(elsewhere.glob("pass-*.png"))
        check("linked_subfolder_seeded_target", seeded == ["FINISHED"] and len(targets) == 1,
              (seeded, [str(p) for p in targets]))
        if len(targets) != 1:
            return
        target = targets[0]
        marker = b"Artist file behind linked subfolder"
        target.write_bytes(marker)

        (passes_dir / "linked").symlink_to(elsewhere)
        node.directory = str(passes_dir)
        node.file_name = "linked/pass-"
        steered = _steer(script, "a", "linked-sub-directory",
                         f"bpy.data.node_groups[{tree.name!r}].nodes[{node.name!r}].directory",
                         str(workspace / "linked-sub-preview"), str(passes_dir))
        check("linked_subfolder_steered_directory", steered)
        result = _run_op(lambda: bpy.ops.render.render(write_still=True))
        check("linked_subfolder_withholds_reselect_guidance",
              isinstance(result, str) and "Angelo writes only" in result
              and target.name in result and "choose the output path again" not in result
              and target.read_bytes() == marker, result)
    finally:
        scene.compositing_node_group, scene.render.filepath = old_tree, old_path
        bpy.data.node_groups.remove(tree)


def point_cache_boundary_failures(script, check, workspace, out, skipped=None):
    scene = bpy.context.scene
    project_dir = Path(out) / "ptcache-boundary"
    project_dir.mkdir(parents=True, exist_ok=True)
    blend = project_dir / "project.blend"
    saved = bpy.ops.wm.save_as_mainfile(filepath=str(blend), check_existing=False, relative_remap=False)
    check("ptcache_boundary_saved_project", saved == {'FINISHED'} and blend.is_file())
    cache_dir = project_dir / "blendcache_project"

    # 1. Refused clear at the start of synchronous point-cache bake.
    # Under S1 the open person document folder (`project_dir`) is an admitted document write root, so
    # test refused clear on an external disk cache outside `project_dir` whose filepath an agent steered.
    refused_dir = Path(out) / "ptcache-refused-clear"
    refused_dir.mkdir(parents=True, exist_ok=True)
    bpy.ops.mesh.primitive_plane_add()
    clear_obj = bpy.context.object
    clear_obj.name = "RefusedClearCloth"
    clear_cache = clear_obj.modifiers.new("Cloth", 'CLOTH').point_cache
    clear_cache.name = "Clear Fabric"
    clear_cache.frame_start, clear_cache.frame_end = 1, 3
    clear_cache.use_disk_cache = True
    try:
        for frame in (1, 2, 3):
            scene.frame_set(frame)
        for src in cache_dir.glob("Clear Fabric_*.bphys"):
            (refused_dir / src.name).write_bytes(src.read_bytes())
        clear_cache.filepath = str(refused_dir)
        clear_cache.use_external = True
        before = {p: p.read_bytes() for p in refused_dir.glob("Clear Fabric_*.bphys")}
        check("ptcache_refused_clear_seeded_frames",
              bool(before) and all(b.startswith(b"BPHYSICS") for b in before.values()))
        steered = _steer(script, "a", "ptcache-refused-clear",
                         "bpy.data.objects['RefusedClearCloth'].modifiers['Cloth'].point_cache.filepath",
                         str(workspace / "clear-preview"), str(refused_dir))
        with bpy.context.temp_override(point_cache=clear_cache):
            bpy.ops.ptcache.free_bake()
        check("ptcache_refused_clear_steered", steered and not clear_cache.is_baked)
        with bpy.context.temp_override(point_cache=clear_cache):
            result = _run_op(lambda: bpy.ops.ptcache.bake('EXEC_DEFAULT', bake=True))
        check("ptcache_refused_clear_reports_and_preserves_frames",
              isinstance(result, str) and "Angelo writes only" in result
              and any(p.name in result for p in before)
              and not clear_cache.is_baked
              and all(p.is_file() and p.read_bytes() == data for p, data in before.items()), result)
    finally:
        bpy.data.objects.remove(clear_obj, do_unlink=True)
        scene.frame_set(1)

    # 2. Failure during final frame-restoration evaluation in a mixed simulation scene.
    bpy.ops.mesh.primitive_plane_add(location=(0, 0, 0))
    ok_obj = bpy.context.object
    ok_obj.name = "AllowedCloth"
    ok_cache = ok_obj.modifiers.new("Cloth", 'CLOTH').point_cache
    ok_cache.name = "Allowed Fabric"
    ok_cache.frame_start, ok_cache.frame_end = 1, 3
    ok_cache.use_disk_cache = True

    seed_dir = project_dir / "late-external-seed"
    seed_dir.mkdir(parents=True, exist_ok=True)
    for frame in (3, 6):
        (seed_dir / f"Late Fabric_{frame:06d}_00.bphys").touch()
    closed_dir = Path(workspace) / "late-closed-cache"
    closed_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.mesh.primitive_plane_add(location=(3, 0, 0))
    late_obj = bpy.context.object
    late_obj.name = "LateCloth"
    late_cache = late_obj.modifiers.new("Cloth", 'CLOTH').point_cache
    late_cache.name = "Late Fabric"
    late_cache.frame_start, late_cache.frame_end = 3, 6
    late_cache.filepath = str(seed_dir)
    late_cache.use_external = True
    try:
        pointed = script("a", "ptcache-late-closed-chat",
                         "bpy.data.objects['LateCloth'].modifiers['Cloth'].point_cache.filepath = VALUE",
                         VALUE=str(closed_dir))
        with bpy.context.temp_override(point_cache=late_cache):
            bpy.ops.ptcache.free_bake()
        # Sweep 1..3 finishes AllowedCloth and initializes LateCloth at startframe 3; restoring artist's
        # frame 4 then steps LateCloth 3->4 and attempts its first disk write into the closed chat workspace.
        scene.frame_current = 4
        check("ptcache_late_boundary_armed_at_frame_4",
              pointed.get("ran") and scene.frame_current == 4
              and late_cache.use_disk_cache and not late_cache.is_baked and not ok_cache.is_baked, pointed)
        with bpy.context.temp_override(point_cache=ok_cache):
            result = _run_op(lambda: bpy.ops.ptcache.bake('EXEC_DEFAULT', bake=True))
        check("ptcache_late_boundary_failure_does_not_publish_baked_flags",
              isinstance(result, str) and "Choose a destination outside chat workspaces" in result
              and "Late Fabric_000003_00.bphys" in result
              and (cache_dir / "Allowed Fabric_000003_00.bphys").is_file()
              and not ok_cache.is_baked and ok_cache.is_outdated
              and not list(closed_dir.glob("*")),
              (result, ok_cache.is_baked, ok_cache.is_outdated))
    finally:
        bpy.data.objects.remove(late_obj, do_unlink=True)
        bpy.data.objects.remove(ok_obj, do_unlink=True)
        scene.frame_set(1)

    # 3. Post-open disk write/close failure under RLIMIT_FSIZE reports filename, stays unbaked, and retries cleanly.
    if resource is None or not hasattr(resource, "RLIMIT_FSIZE"):
        if skipped is not None:
            skipped["ptcache_post_open_io_failure"] = "POSIX RLIMIT_FSIZE is unavailable"
        return
    bpy.ops.mesh.primitive_plane_add(location=(6, 0, 0))
    fsize_obj = bpy.context.object
    fsize_obj.name = "FsizeCloth"
    fsize_cache = fsize_obj.modifiers.new("Cloth", 'CLOTH').point_cache
    fsize_cache.name = "Fsize Fabric"
    fsize_cache.frame_start, fsize_cache.frame_end = 1, 2
    fsize_cache.use_disk_cache = True
    try:
        with bpy.context.temp_override(point_cache=fsize_cache):
            fsize_failed = _run_with_fsize_limit(16, lambda: bpy.ops.ptcache.bake('EXEC_DEFAULT', bake=True))
        fsize_files = list(cache_dir.glob("Fsize Fabric_*.bphys"))
        check("ptcache_post_open_io_failure_reported_and_unbaked",
              isinstance(fsize_failed, str)
              and "Could not write the point cache" in fsize_failed
              and "Fsize Fabric_" in fsize_failed and ".bphys" in fsize_failed
              and bool(fsize_files) and any(p.stat().st_size <= 16 for p in fsize_files)
              and not fsize_cache.is_baked and fsize_cache.is_outdated,
              (fsize_failed, [(p.name, p.stat().st_size) for p in fsize_files],
               fsize_cache.is_baked, fsize_cache.is_outdated))
        with bpy.context.temp_override(point_cache=fsize_cache):
            fsize_retried = _run_op(lambda: bpy.ops.ptcache.bake('EXEC_DEFAULT', bake=True))
        retried_files = list(cache_dir.glob("Fsize Fabric_*.bphys"))
        check("ptcache_post_open_io_retry_succeeds",
              fsize_retried == ["FINISHED"] and fsize_cache.is_baked
              and bool(retried_files) and all(p.stat().st_size > 16 for p in retried_files),
              (fsize_retried, [(p.name, p.stat().st_size) for p in retried_files], fsize_cache.is_baked))
    finally:
        bpy.data.objects.remove(fsize_obj, do_unlink=True)
        scene.frame_set(1)
