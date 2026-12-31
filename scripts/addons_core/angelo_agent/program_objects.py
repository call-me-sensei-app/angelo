# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stage creation, graph closure and closed kernel execution.
Object copies come from program_object_clones; program_storage removes stage IDs before any yield."""

import contextlib, copy, time, uuid  # noqa: E401

from . import exact_fence
from .program_jobs import ProgramError
from .legacy_names import PROGRAM_STAGE
from .program_cleanup import require_cleanup_complete
from .program_fields import remap_parent
from .program_object_clones import ProgramObjectClonesMixin
from .program_object_clones import MATERIAL_SOURCE, _object_only_program  # noqa: F401 (re-exported)
from .program_dependencies import Stage, MAX_STAGE_IDS, _bpy, _embedded_links, _uid
from .program_verification import touched_paths, modified_row  # noqa: F401 (re-exported)
from .program_names import (CLAIMS, FORWARD, KEPT_ELSEWHERE, REPEATS, REQUESTED, held_repeats, private_name,
                            requested_names)
from . import stage_copy, stage_links, stage_names
from .wrapped_op_cost import SPENT_KEY

WEIGHT_SETTINGS = ("use_auto_normalize", "use_multipaint", "vertex_group_weight", "vertex_group_subset",
                   "vertex_group_user")


def stage_scene_context(scene):
    """The stage scene and its view layer as a pair without a window, so Blender RNA updates target the stage
    rather than the artist's active object (keeps Sculpt Multires authority intact across view-layer updates)."""
    return _bpy().context.temp_override(scene=scene, view_layer=scene.view_layers[0])


class ProgramObjectsMixin(ProgramObjectClonesMixin):
    def create_stage(self, binding):
        self.ensure_main_thread()
        require_cleanup_complete()
        kept, forward = self.plan_names(binding)  # Before staging: an ambiguous name refuses here (program_names).
        # Materials a program cannot write stay live in their slots and are
        # cleared before every yield (stage_borrowing). Decided by reads, inside
        # the job's exact fence when bind just walked the same closures.
        from . import program_flesh, stage_borrowing
        borrowing = stage_borrowing.plan(binding)
        collider_sources = program_flesh.verify(binding.get("colliders"))  # A body copy briefly adds a collection user.
        exact_fence.end()  # From here on, staging creates and edits IDs.
        bpy = _bpy()
        suffix = uuid.uuid4().hex
        scene = bpy.data.scenes.new("__angelo_stage_" + suffix)
        with stage_scene_context(scene):
            # A new scene takes the Auto-Keying preference (Blender's scene defaults): no staged operator keys.
            scene.tool_settings.use_keyframe_insert_auto = False
            # Vertex group operators read these from the scene they run in: the person's, never a new scene's
            # defaults (Blender 5.3's turn Auto Normalize on, which would zero the other groups' weights).
            for name in WEIGHT_SETTINGS:
                setattr(scene.tool_settings, name, getattr(self.scene.tool_settings, name))
            if not binding.get("scene"):   # A bound Scene's timeline arrives with its setter-free settings seed.
                # The bound timeline (program_frames.timeline, fenced by check_context to the person's scene), never
                # 1-250 at 24 fps; the frame rate before anything is evaluated, so what is driven by seconds (Scene
                # Time, simulations) stands at this frame as in the person's scene (stage_time_map.require_evaluation).
                scene.frame_start, scene.frame_end = self.timeline[0], self.timeline[1]
                scene.render.fps, scene.render.fps_base = self.scene.render.fps, self.scene.render.fps_base
                # And Time Stretching's maps: the scene time Blender evaluates at is the frame scaled by them
                # (BKE_scene_ctime_get), which Build, Wave and animation read; a new scene maps 100 to 100.
                scene.render.frame_map_old = self.scene.render.frame_map_old
                scene.render.frame_map_new = self.scene.render.frame_map_new
                scene.frame_current, scene.frame_subframe = self.scene.frame_current, self.scene.frame_subframe
        collection = bpy.data.collections.new("__angelo_stage_objects_" + suffix)
        scene.collection.children.link(collection)
        scene[PROGRAM_STAGE[0]] = suffix
        from .stage_routes import hold
        hold(scene)  # Held until the complete routing check releases one evaluation.
        stage = Stage(scene, collection, scene.view_layers[0], binding, originals=binding["originals"],
                      owned_ids=[scene, collection], borrowing=borrowing)
        stage.extras[stage_names.STAGE] = suffix[:8]  # Copies take private names (stage_names), never "X.001".
        try:
            # The complete dependency graph must be private before its first
            # serialized yield; incomplete clone graphs would serialize live
            # original dependencies into the bundle. This is one bounded phase.
            handles = tuple(binding["handles"])
            pre_copies = (stage_copy.copy_isolated_batch(
                [binding["originals"][handle] for handle in handles], 1, lambda block: self._track(stage, block))
                if len(handles) > 1 else None)
            for index, handle in enumerate(handles):
                self.copy_object(stage, handle, pre_copy=None if pre_copies is None else pre_copies[index])
            program_flesh.stage_copies(self, stage, collider_sources)
            if borrowing is not None and len(stage.owned_ids) + stage_borrowing.clone_bound(stage) > MAX_STAGE_IDS:
                # An inspection privatizes the borrowed slots (retain_stage); if that might not fit in the
                # stage's ID budget, clone now, so the budget refuses here, at staging, as it did before.
                self.unborrow(stage)
            kinds = {operation["kind"] for operation in binding["program"]["operations"]}
            if "scene_assemble" in kinds:
                self._stage_v330_assemblies(stage)
            stage.extras["live_names"] = dict(stage.logical_names)
            stage.extras[REQUESTED] = requested_names(binding["program"]["operations"])  # Copies avoid them.
            stage.extras[REPEATS] = held_repeats(binding["program"]["operations"], _bpy().data.objects.get)
            if kept:
                stage.extras[KEPT_ELSEWHERE] = kept
            if forward:
                stage.extras[FORWARD] = forward
            from .anim_stage import record
            record(stage, self.scene)  # Live Action users and sources, NLA strip Actions, markers (anim_stage).
            checks = binding["obligations"].checks()
            collection_kinds = {"collection_link", "object_duplicate", "mesh_separate", "visibility_set",
                                "object_convert", "batch", "anime_lineart", "object_arrange",
                                "mesh_from_data", "mesh_profile", "mesh_heightfield", "mesh_parametric",
                                "repeat", "generate", "scene_assemble"}
            if kinds & collection_kinds or any(check.get("kind") == "collection_membership" for check in checks):
                self.record_collections(stage)  # A membership check reads these, never the private stage collection.
            if "visibility_set" in kinds or any(check.get("kind") == "visibility" for check in checks):
                self.record_visibility(stage)
            with stage_scene_context(scene):   # The bound scene's settings, written on the stage scene.
                if binding.get("scene"):
                    self.copy_scene_settings(stage)
            from .material_sharing import stage_property_facts
            stage_property_facts(stage)  # Bound users of the materials property_set writes in place, for the kernel.
            if kinds & {"node_edit", "material_principled", "shader_nodes", "material_pbr_preset",
                        "node_graph_patch", "material_pbr_setup", "image_to_pbr"}:
                # Sharing facts of every tree node_edit or a material edit in place may change; a private World copy.
                from .node_edit_commit import prepare
                prepare(self, stage)
            if "scene_take_manage" in kinds:
                from .action_takes_ops import prepare_stage_takes
                prepare_stage_takes(self.scene, stage)
            if "light_mixer_adjust" in kinds:
                from .action_light_mixer_ops import prepare_stage_light_mixer
                prepare_stage_light_mixer(self.scene, stage)
            self.finish_stage(stage)
            from .program_material_facts import initialize_clones
            initialize_clones(stage)
            return stage
        except Exception:
            self.discard(stage)
            raise

    def _stage_v330_assemblies(self, stage):
        """Stage private writable copies of live scene_assemble members across programs (FABLE-01)."""
        asm_ids = {
            op["parameters"].get("assembly_id")
            for op in stage.binding["program"]["operations"]
            if op.get("kind") == "scene_assemble" and isinstance(op.get("parameters"), dict)
            and op["parameters"].get("assembly_id")
        }
        if not asm_ids:
            return
        stage.originals = dict(stage.originals)
        already = {int(orig.session_uid): h for h, orig in stage.originals.items()}
        asm_live = {}
        for live_obj in self.scene.objects:
            a_root = live_obj.get("_angelo_assembly_root")
            if a_root not in asm_ids:
                continue
            uid = int(live_obj.session_uid)
            handle = already.get(uid)
            if handle is None:
                handle = f"__asm_live:{uid}"
                stage.originals[handle] = live_obj
                self.copy_object(stage, handle)
            asm_live[handle] = {
                "live_uid": uid,
                "name": live_obj.name,
                "assembly_id": str(a_root),
                "assembly_key": live_obj.get("_angelo_assembly_key"),
            }
        if asm_live:
            stage.extras["v330_assembly_live"] = asm_live

    def plan_names(self, binding):
        """The deleted objects another scene keeps, and the requests that take a name released later (program_names)."""
        from .action_catalog import deleted_references
        from .program_names import kept_elsewhere, plan_names
        operations, originals = binding["program"]["operations"], binding["originals"]
        deleted = {reference for operation in operations for reference in deleted_references(operation)}
        kept = kept_elsewhere(originals, deleted, [self.scene.collection, *_scene_collections(self.scene)]) if deleted else []
        return kept, plan_names(operations, {handle: obj.name for handle, obj in originals.items()}, kept)


    def record_collections(self, stage):
        """The bound scene's collection names, editability and each declared object's memberships, for intents."""
        from .program_memberships import record_collections
        record_collections(self.scene, stage)


    def record_visibility(self, stage):
        """Each declared object's view-layer hide state (None: no Base), which staged visibility checks read, and
        the view layer's collection tree, which tells whether an object will have a Base (action_visibility)."""
        from .action_visibility import hidden_state, layer_tree, LAYER_TREE
        stage.extras["live_hidden"] = {handle: hidden_state(original, self.view_layer)
                                       for handle, original in stage.originals.items()}
        stage.extras[LAYER_TREE] = layer_tree(self.view_layer)


    def copy_scene_settings(self, stage):
        """Seed the bound Scene's storage before the staged program calls any setter."""
        from . import stage_links
        from .id_session import original_uid
        from .program_preimages import BEFORE, stage_scene_paths

        seed = getattr(stage_links._module(), "seed_scene_settings", None)
        if seed is None:
            from .ui_text import n_
            raise ProgramError(n_("This build cannot copy the bound scene's settings. Rebuild Angelo before applying changes."),
                               code="UNSUPPORTED")
        copies = {original_uid(original): stage.objects[handle] for handle, original in stage.originals.items()}
        source = self.scene
        camera, cage = source.camera, source.render.bake.cage_object
        args = (source, stage.scene, copies.get(original_uid(camera)) if camera is not None else None,
                copies.get(original_uid(cage)) if cage is not None else None)
        if BEFORE in stage.binding:
            seed(*args, True)
        else:
            seed(*args)
        stage_scene_paths(self, stage)
        if any(operation["kind"] == "world_configure" for operation in stage.binding["program"]["operations"]):
            self.copy_world(stage)
        elif self.scene.world is not None and any(
            operation["kind"] == "node_graph_patch" and (operation.get("parameters") or {}).get("domain") == "WORLD"
            for operation in stage.binding["program"]["operations"]
        ):
            from .node_edit_commit import private_world
            from .node_edit_spec import SOURCE
            wcopy = private_world(self, stage, self.scene.world)
            wcopy[SOURCE] = int(self.scene.world.session_uid)
            stage.scene.world = wcopy
        if any(
            operation["kind"] == "node_graph_patch" and (operation.get("parameters") or {}).get("domain") == "COMPOSITOR"
            for operation in stage.binding["program"]["operations"]
        ):
            from . import compositor_stack
            live_effects = getattr(self.scene, "compositor_effects", None)
            if live_effects is not None and len(live_effects) > 0:
                seeded = []
                for idx, eff in enumerate(live_effects):
                    ng = getattr(eff, "node_group", None)
                    if ng is not None:
                        c_ng = self._track(stage, ng.copy())
                        seeded.append({"index": idx, "name": getattr(eff, "name", ""), "orig_name": ng.name, "tree": c_ng})
                stage.extras["v330_compositor_seeded"] = seeded
                active_idx = int(getattr(live_effects, "active_index", 0) or 0)
                stage.extras["v330_compositor_active_index"] = active_idx
            else:
                live_comp = next(iter(compositor_stack.groups(self.scene)), None)
                if live_comp is not None:
                    c_ng = self._track(stage, live_comp.copy())
                    stage.extras["v330_compositor_seeded"] = [{"index": 0, "name": "", "orig_name": live_comp.name, "tree": c_ng}]
                    stage.extras["v330_compositor_active_index"] = 0


    def copy_world(self, stage):
        """Give the stage scene a private copy of the bound World, without its environment image."""
        from .action_world import stage_world
        stage_world(self, stage)


    def finish_stage(self, stage):
        exact_fence.end()  # Remaps pointers while walking links.
        from .stage_borrowing import owns_animated
        if owns_animated(stage):
            # A staged copy is animated although _plan saw no animation. Nothing has evaluated this new
            # stage yet, so nothing went through a borrowed slot: clone now, as for a program that borrows nothing.
            self.unborrow(stage)
        stage_links.close(self, stage)  # Every other link names the stage too (reference copies), or it is refused.
        if owns_animated(stage):
            # Closing links can add an animated reference copy (a World reached by a custom pointer, for example).
            # No evaluation has run yet: privatize borrowed slots, then close the new material copies too.
            self.unborrow(stage)
            stage_links.close(self, stage)
        from .action_kernels import StagedActionContext
        mapping = {int(obj.session_uid): stage.objects[handle] for handle, obj in stage.originals.items()}
        # A stage-owned object (a reference copy: a Flesh collider's pivot or offset object, stage_links) is the
        # stage's own: a link to it never escapes; commit points every link past it (stage_links.commit).
        owned = {int(block.session_uid) for block in stage.owned_ids if block is not None}
        for block in tuple(stage.owned_ids):
            if isinstance(block, (_bpy().types.Scene, _bpy().types.Collection)):
                continue  # Fresh stage container settings contain no source object links.
            for holder, prop, dependency in list(_embedded_links(block)):  # The whole walk before a write.
                if isinstance(dependency, _bpy().types.Object):
                    private = mapping.get(int(dependency.session_uid))
                    if (private is None and int(dependency.session_uid) not in owned
                            and not any(dependency == value for value in stage.objects.values())):
                        raise ProgramError("An undeclared object dependency would escape the private stage: " +
                                           dependency.name[:64] + " via " + holder.bl_rna.identifier + "." + prop.identifier,
                                               code='INTERNAL_ERROR')
                    if private is not None:
                        if prop.is_readonly:
                            raise ProgramError("A readonly dependency cannot be remapped safely", code='UNSUPPORTED')
                        if isinstance(holder, _bpy().types.Object) and prop.identifier == "parent":
                            remap_parent(holder, private)
                        else:
                            setattr(holder, prop.identifier, private)
        scene = stage.binding.get("scene")
        from .kept_values import FOLLOW, follow
        stage.extras[FOLLOW] = follow(stage.binding["program"])  # What the program has Blender evaluate.
        program_ops = tuple(copy.deepcopy(op) for op in ((stage.binding or {}).get("program") or {}).get("operations") or ())
        stage.extras["program_operations"] = [copy.deepcopy(op) for op in program_ops]
        stage.context = StagedActionContext(stage.scene, stage.collection, objects=stage.objects,
                                           owned_ids=stage.owned_ids, view_layer=stage.view_layer,
                                           scene_handles=(scene["handle"],) if scene else (), extras=stage.extras,
                                           operations=program_ops)
        stage.context._stage_owned_ids = stage.owned_ids
        stage.context.live_scene = self.scene
        stage.context.borrowing = stage.borrowing
        stage.context.originals = stage.originals
        stage.context.collider_binding = stage.binding.get("colliders")
        stage.context.controller = getattr(self, "controller", None)
        self._update_stage(stage)


    def _update_stage(self, stage):
        exact_fence.end()  # Evaluation runs drivers and depsgraph handlers.
        from .action_budget import assert_evaluated, assert_stage_budgets
        from .kept_values import kept_update
        assert_stage_budgets(stage.context)
        from . import stage_routes
        stage_routes.guarded(stage, lambda: kept_update(stage.context, stage.view_layer.update))
        assert_evaluated(stage.view_layer.depsgraph, stage.collection.objects)


    @contextlib.contextmanager
    def _override(self, stage):
        """The program's window, then the stage's scene and view layer as one pair in an override of their own.

        Given in the same call, the window resets the scene to the artist's (``CTX_wm_window_set`` drops a
        Python ``scene`` override) while ``view_layer`` stays the stage's. An operator a kernel then calls
        without binding the pair again (``action_particles.copy_settings``) has Blender update a depsgraph
        of the artist's scene with the stage's view layer, and the app crashes.
        """
        bpy = _bpy()
        with bpy.context.temp_override(window=self.window), \
                bpy.context.temp_override(scene=stage.scene, view_layer=stage.view_layer):
            yield


    @exact_fence.program_reads()
    def apply(self, stage, operation):
        exact_fence.end()  # A kernel edits the stage.
        from .action_catalog import resource_dependencies
        from .action_kernels import apply_operation
        from .program_material_facts import begin_operation, finish_operation
        from . import node_graph_auto_layout as _ng_auto
        before_tree_keys = _ng_auto.snapshot_stage_tree_keys(stage) if operation["kind"] not in ("node_graph_patch", "node_edit") else None
        proof = begin_operation(stage, operation)
        started = time.perf_counter()
        try:
            with self._override(stage):
                outcome = apply_operation(stage.context, operation)
                if before_tree_keys is not None:
                    _ng_auto.auto_layout_stage_trees(stage, before_tree_keys)
        finally:   # Every operation's main-thread time: a wrapped kind admits itself against what is left of the turn.
            extras = stage.context.extras
            extras[SPENT_KEY] = extras.get(SPENT_KEY, 0.0) + time.perf_counter() - started
        finish_operation(stage, operation, proof)
        claims = stage.extras.get(CLAIMS)
        if claims and isinstance(outcome, dict) and outcome.get("object") in claims:
            outcome["object"] = claims[outcome["object"]]  # A new object's committed name, never its placeholder.
        elif isinstance(outcome, dict) and private_name(outcome.get("object")):
            # A declared object's private copy ("__angelo_copy_<id>_Cube"): the name the person knows it by.
            from .program_names import current_name
            reference = next((handle for handle, obj in stage.objects.items() if obj.name == outcome["object"]), None)
            if reference is not None:
                outcome["object"] = current_name(stage.extras, reference, stage.objects[reference])
        if isinstance(outcome, dict) and stage_names.mentions(outcome):  # A staged copy's private name.
            outcome = stage_names.shown(stage.extras, outcome)
        target = operation["target"]
        if target is not None and not (isinstance(outcome, dict) and outcome.get("target_read_only")):
            dependencies = resource_dependencies(operation)
            resources = stage.changes.setdefault(target, set())
            mutates = dependencies["mutates"]
            if isinstance(outcome, dict) and outcome.get("edited_in_place"):
                resources.add("node_trees")  # An existing material edited in place (node_edit_commit.transfer_trees).
                if outcome.get("shared_policy") == "ALL_USERS" and not outcome.get("assigned_faces"):
                    # Only the tree changed: the mesh is not swapped, so an instance keeps its shared data.
                    mutates = [family for family in mutates if family not in ("mesh", "materials")]
            resources.update(mutates)
            resources.add("kind:" + operation["kind"])
            # Each written setting path; commit transfers exactly these.
            resources.update("prop:" + path for path in dependencies["properties"])
        for reference, families in (outcome.get("writes") or {}).items() if isinstance(outcome, dict) else ():
            stage.changes.setdefault(reference, set()).update(families)  # A batch moved its declared sources.
        return outcome


def _scene_collections(scene):
    """Every collection in the scene's hierarchy below its master collection, once each."""
    seen, pending = set(), list(scene.collection.children)
    while pending:
        collection = pending.pop(0)
        if collection.session_uid in seen:
            continue
        seen.add(collection.session_uid)
        yield collection
        pending.extend(collection.children)
