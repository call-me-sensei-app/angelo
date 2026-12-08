# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Committed-state cases for the Waves typed operations, run by test_blender_program_commit_effects.py.

Each kind runs in a program through the suite's own harness: ``execute_case`` (the target object's committed state
equals its staged state, what the program declared holds after commit and after Redo, one Undo restores the original
and everything else the program made, one Redo every effect) or, for kinds whose effect spans objects or the scene,
``custom_case`` (declared state after commit and Redo, original state after Undo). Fixtures
(program_commit_waves_fixtures.py) are built at known sizes, places and rotations, and each check states what the
operation must leave exactly (world-space vertex sets, parts, bounds, volume, facing, sampled animation), so a partial
or wrong result fails, not only an error.

Known limits and expected R3 product failures (reviews r1-r7): F-Curve and NLA-strip modifiers are compared by type,
not their settings; object_place_on_surface's tiles are level, so an unrequested normal alignment that leaves an
upright box upright is not distinguished; file-backed bundle hydration (``program_stage_bundle.py``) constructs a fresh
``StagedActionContext`` with an empty ``created_ids`` list, so the exclusion for kernel-created IDs inheriting a
reference marker is proven via host comparator tests rather than through file hydration; ``keyframe_signature``
includes ``back`` overshoot (BACK) and ``amplitude``/``period`` (ELASTIC) alongside easing and Bézier handles, and
compares those fields verbatim even on segments (such as LINEAR or CONSTANT) whose playback ignores them. Two known
product defects on R3 stay red until their separate fixes merge: (1) the suite's existing 'shape_keys' case, because
committing a mesh's first shape key leaves no active shape key (bugfix/v2.3.0-commit-active-shape-key); and (2)
'shape_key_cleanup', because file-backed staging clears the direct-Key driver target and default
``remove_broken_drivers=True`` (``shape_key_tools.py``) deletes the valid driver (bugfix/v2.3.0-stage-key-references;
the preservation assertion stays enforced).
"""

import math

import bpy
from mathutils import Vector

from program_commit_waves_fixtures import HEIGHT, Fixtures, rotation_about

ORDER = ('create_lathe', 'create_sweep', 'material_pbr_preset', 'mesh_boolean', 'mesh_bridge_fill', 'mesh_cleanup',
         'object_align', 'object_arrange', 'object_place_on_surface', 'pattern_linear', 'pattern_radial',
         'root_motion_extract', 'rig_retarget', 'scene_studio_setup', 'shape_key_batch', 'shape_key_cleanup',
         'shape_key_sync')
WRAPPED = {'root_motion_extract': 'angelo.extract_root_motion', 'rig_retarget': 'angelo.retarget_animation'}


def run(suite):
    cases = Cases(suite)
    for name in ORDER:
        getattr(cases, name)()


def close(a, b, tolerance=1e-4):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def cyclorama_behind_subject(camera, subject_corners, wall_points):
    """Whether every cyclorama wall point has greater camera-space depth than the farthest subject corner."""
    if not subject_corners or not wall_points:
        return False
    eye = camera.matrix_world.translation
    forward = (camera.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()
    depth = lambda p: (p - eye).dot(forward)
    farthest_subject = max(depth(c) for c in subject_corners)
    return all(depth(p) > farthest_subject for p in wall_points)


class Cases(Fixtures):
    def case(self, label, operations, target, **options):
        self.s.execute_case(label, operations, target=target, intended_after_redo=True, **options)

    def wrapped(self, kind):
        """The add-on's seal holds this kind's own operator (not only some wrapped operator)."""
        self.s.wrapped_kinds_ready()
        from angelo_agent import wrapped_op_seal
        self.s.check(kind + '_operator_sealed', WRAPPED[kind] in wrapped_op_seal.sealed(),
                     {'sealed': sorted(wrapped_op_seal.sealed())})

    # Parametric creation --------------------------------------------------------------------------------------------
    def create_lathe(self):
        # A cup: outer radius 0.4, height 0.9, wall and base 0.04, 16 segments. The polygonal solid's volume is exact:
        # the outer 16-gon prism (r 0.4, h 0.9) less the inner one (r 0.36, h 0.86, from the 0.04 base to the rim);
        # an inner floor anywhere else, or a solid lathe, has another volume.
        poly = 16 * 0.5 * math.sin(2 * math.pi / 16)
        volume = poly * (0.4 ** 2 * 0.9 - 0.36 ** 2 * 0.86)

        def cup(obj):
            co = [v.co for v in obj.data.vertices]
            ring = [c for c in co if math.hypot(c.x, c.y) > 1e-4]
            angles = {round(math.degrees(math.atan2(c.y, c.x)) % 360.0, 2) for c in ring}
            rim = {round(math.hypot(c.x, c.y), 4) for c in ring if abs(c.z - 0.9) < 1e-4}
            floor = [c for c in co if abs(c.z - 0.04) < 1e-4]
            return (obj.type == 'MESH' and len(angles) == 16 and rim == {0.4, 0.36} and floor
                    and close((min(c.z for c in co), max(c.z for c in co)), (0.0, 0.9))
                    and self.boundary_edges(obj) == 0 and self.face_parts(obj) == 1
                    and abs(self.volume(obj) - volume) < 1e-4)
        self.case('create_lathe', [self.s.op('create_lathe', None, {
            'name': 'Commit lathe', 'alias': 'created', 'profile': [[0.0, 0.0], [0.4, 0.0], [0.4, 0.9]],
            'segments': 16, 'thickness': 0.04})], 'Commit lathe', intended=cup)

    def create_sweep(self):
        # A 0.3 x 0.1 rectangle swept along an L (2 m along +X, then 1 m along +Y) in the XY plane, capped: one
        # connected closed surface through the bend, every vertex 0.05 above or below the plane, both legs present,
        # ends at x = 0 and y = 1, and the profile's volume along the 3 m path (0.09; a rounded corner may add up to
        # a few thousandths).
        def swept(obj):
            co = [v.co for v in obj.data.vertices]
            if not co:
                return False
            low, high = self.bounds(co)
            first_leg = any(c.x < 0.5 and abs(c.y) <= 0.1501 for c in co)
            second_leg = any(c.y > 0.5 and abs(c.x - 2) <= 0.1501 for c in co)
            return (self.face_parts(obj) == 1 and all(abs(abs(c.z) - 0.05) < 1e-4 for c in co) and first_leg
                    and second_leg and close(low[:2], (0.0, -0.15), 1e-3) and close(high[:2], (2.15, 1.0), 1e-3)
                    and self.boundary_edges(obj) == 0 and abs(self.volume(obj) - 0.09) < 0.004)
        self.case('create_sweep', [self.s.op('create_sweep', None, {
            'name': 'Commit sweep', 'alias': 'created', 'path': [[0, 0, 0], [2, 0, 0], [2, 1, 0]],
            'profile_preset': 'RECT', 'width': 0.3, 'height': 0.1, 'cap_ends': True})], 'Commit sweep',
            intended=swept)

    def material_pbr_preset(self):
        # STONE: the crack network (Voronoi DISTANCE_TO_EDGE) feeds the crack mask, the mask the height, the height
        # both the bump (into the shader's normal) and the colour mix (into its base colour), whose two colours are
        # the preset's stone palette; the shader feeds the output.
        target = self.box('Commit stone box', location=(0, -6, 0))
        palette = ([0.28, 0.27, 0.25, 1.0], [0.46, 0.45, 0.42, 1.0])

        def stone(obj):
            material = obj.material_slots[0].material if obj.material_slots else None
            if material is None or material.name != 'Commit stone' or material.node_tree is None:
                return False
            nodes, links = material.node_tree.nodes, material.node_tree.links
            bsdf = next((n for n in nodes if n.bl_idname == 'ShaderNodeBsdfPrincipled'), None)
            out = next((n for n in nodes if n.bl_idname == 'ShaderNodeOutputMaterial'), None)
            cracks, color = nodes.get('StoneCracks'), nodes.get('StoneColor')
            if None in (bsdf, out, cracks, color):
                return False
            active = [l for l in links if not l.is_muted and l.is_valid]
            linked = {(l.from_node.name, l.to_node.name) for l in active}
            into = {(l.from_node.name, l.to_node.name, l.to_socket.name) for l in active}
            colors = [[round(v, 5) for v in color.inputs[i].default_value] for i, s in enumerate(color.inputs)
                      if s.type == 'RGBA' and not s.is_linked]
            return (cracks.feature == 'DISTANCE_TO_EDGE'
                    and {('StoneCracks', 'CrackMask'), ('CrackMask', 'StoneHeight'), ('StoneHeight', 'PBR_Bump'),
                         ('StoneHeight', 'StoneColor')} <= linked
                    and {('StoneHeight', 'PBR_Bump', 'Height'), ('PBR_Bump', bsdf.name, 'Normal'),
                         ('StoneColor', bsdf.name, 'Base Color'),
                         (bsdf.name, out.name, 'Surface')} <= into
                    and bsdf.inputs['Roughness'].is_linked and colors == [list(c) for c in palette])
        self.case('material_pbr_preset', [self.s.op('material_pbr_preset', self.s.handle(target), {
            'preset': 'STONE', 'name': 'Commit stone'})], target.name, writes=[target], intended=stone)

    # Mesh edits -----------------------------------------------------------------------------------------------------
    def mesh_boolean(self):
        # A 2 m box minus a 2 m cutter moved 1 m along +X: what is left is the box's -X half, x [-1, 0], y and z
        # [-1, 1], volume 4. The cutter is read only: it stays exactly as declared (a 2 m cube at (1, -10, 0)), and
        # Undo removes it with the program.
        target = self.box('Commit boolean', location=(0, -10, 0))
        cutter = lambda: self.objects().get('Commit cutter')
        declared_cutter = self.key([Vector(p) + Vector((1, -10, 0)) for p in self.box_geometry()[0]])

        def cut(obj):
            low, high = self.bounds([v.co for v in obj.data.vertices])
            kept = cutter()
            return (close(low, (-1, -1, -1)) and close(high, (0, 1, 1)) and abs(self.volume(obj) - 4.0) < 1e-3
                    and self.boundary_edges(obj) == 0 and kept is not None
                    and self.key(self.world_points(kept)) == declared_cutter)
        self.case('mesh_boolean', [
            self.s.op('create_primitive', None, {'primitive': 'CUBE', 'name': 'Commit cutter', 'alias': 'cutter',
                                                 'size': 2.0, 'location': [1, -10, 0]}),
            self.s.op('mesh_boolean', self.s.handle(target), {'operation': 'DIFFERENCE', 'cutter': '$cutter'})],
            target.name, writes=[target], intended=cut, restored=lambda: cutter() is None)

    def mesh_bridge_fill(self):
        # An open 8-sided tube of radius 1: capping keeps its 8 side quads on their original vertices (radius 1, z
        # +-1) and seals each end loop with faces in that loop's plane.
        target = self.open_tube('Commit tube', (0, -14, 0))
        original = self.key(self.world_points(target))

        def capped(obj):
            co = obj.data.vertices
            polys = obj.data.polygons
            sides = [p for p in polys if len(p.vertices) == 4 and abs(p.normal.z) < 1e-4
                     and all(abs(math.hypot(co[i].co.x, co[i].co.y) - 1) < 1e-4 for i in p.vertices)]
            top = [p for p in polys if p.normal.z > 0.999 and all(abs(co[i].co.z - 1) < 1e-4 for i in p.vertices)]
            bottom = [p for p in polys if p.normal.z < -0.999 and all(abs(co[i].co.z + 1) < 1e-4 for i in p.vertices)]
            kept = set(original) <= set(self.key(self.world_points(obj)))
            return (len(sides) == 8 and kept and bool(top) and bool(bottom) and self.boundary_edges(obj) == 0
                    and self.volume(obj) > 0)
        self.case('mesh_bridge_fill', [self.s.op('mesh_bridge_fill', self.s.handle(target), {
            'operation': 'CAP_HOLES'})], target.name, writes=[target], intended=capped)

    def mesh_cleanup(self):
        # Every requested step has something to do: one corner is split (two coincident vertices, each used by
        # faces), every face is wound inward, and a loose edge floats beside the box. Afterwards: 8 vertices, 6 faces
        # wound outward (volume +8), closed, no loose edge.
        vertices, faces = self.box_geometry()
        vertices.append(vertices[0])                                                         # vertex 8 on vertex 0,
        faces = [tuple(8 if (i == 0 and k % 2) else i for i in f) for k, f in enumerate(faces)]   # used by faces;
        faces = [tuple(reversed(f)) for f in faces]                                               # inward winding
        vertices += [(3, 0, 0), (4, 0, 0)]
        target = self.mesh('Commit dirty', vertices, faces, (0, -18, 0), edges=[(9, 10)])
        self.s.check('mesh_cleanup_fixture_is_dirty', len(target.data.vertices) == 11 and self.volume(target) < 0
                     and self.boundary_edges(target) > 0)

        def clean(obj):
            center = sum((v.co for v in obj.data.vertices), Vector()) / max(1, len(obj.data.vertices))
            return (len(obj.data.vertices) == 8 and len(obj.data.polygons) == 6 and len(obj.data.edges) == 12
                    and self.boundary_edges(obj) == 0 and abs(self.volume(obj) - 8.0) < 1e-4
                    and all((p.center - center).dot(p.normal) > 0 for p in obj.data.polygons))
        self.case('mesh_cleanup', [self.s.op('mesh_cleanup', self.s.handle(target), {
            'merge_distance': 0.001, 'delete_loose': True, 'recalculate_normals': True})], target.name,
            writes=[target], intended=clean)

    def pattern_linear(self):
        # A 1 x 0.5 x 0.25 box turned 90 degrees about Z, copied 3 times 2 m apart along world +X (the offset is in
        # world space): each copy is the seed's world-space vertices moved by (2k, 0, 0), with all 6 faces.
        target = self.box('Commit linear', size=(1.0, 0.5, 0.25), location=(0, -22, 0), rotation_z=math.pi / 2)
        seed = self.world_points(target)
        expected = [[p + Vector((2.0 * k, 0, 0)) for p in seed] for k in range(3)]
        self.case('pattern_linear', [self.s.op('pattern_linear', self.s.handle(target), {
            'count': 3, 'offset': [2.0, 0, 0]})], target.name, writes=[target],
            intended=lambda obj: len(obj.data.vertices) == 24 and self.same_parts(obj, expected)
            and self.part_faces(obj) == [6, 6, 6] and self.boundary_edges(obj) == 0)

    def pattern_radial(self):
        # A 0.4 x 0.2 x 0.1 box 1.5 m from its object's origin, the object at (0, -26, 0.5) turned 30 degrees: four
        # copies about the world Z axis through (0, -26, 0), each the seed's world vertices turned k * 90 degrees,
        # with all 6 faces.
        target = self.box('Commit radial', size=(0.4, 0.2, 0.1), location=(0, -26, 0.5), rotation_z=math.radians(30),
                          center=(1.5, 0, 0))
        seed = self.world_points(target)
        turn = lambda k: rotation_about(Vector((0, -26, 0)), 'Z', math.radians(90 * k))
        expected = [[turn(k) @ p for p in seed] for k in range(4)]
        self.case('pattern_radial', [self.s.op('pattern_radial', self.s.handle(target), {
            'count': 4, 'axis': 'z', 'center': [0.0, -26.0, 0.0]})], target.name, writes=[target],
            intended=lambda obj: len(obj.data.vertices) == 32 and self.same_parts(obj, expected)
            and self.part_faces(obj) == [6, 6, 6, 6] and self.boundary_edges(obj) == 0)

    # Placement ------------------------------------------------------------------------------------------------------
    def object_align(self):
        # MIN Z to 0: only the location moves (to (5, -30, 1)); rotation and scale are kept; the base is at z 0.
        target = self.box('Commit align', location=(5, -30, 3))
        self.case('object_align', [self.s.op('object_align', self.s.handle(target), {
            'mode': 'MIN', 'axis': 'Z', 'value': 0.0})], target.name, writes=[target],
            intended=lambda obj: close(obj.location, (5, -30, 1), 1e-5) and close(obj.scale, (1, 1, 1), 1e-6)
            and close(obj.rotation_euler, (0, 0, 0), 1e-6) and abs(self.world_bounds(obj)[0][2]) < 1e-5)

    def object_place_on_surface(self):
        # An elevated floor at z = 2 with a 0.5 m pit under one corner of the box's footprint (not under its centre).
        # MIN_FOOTPRINT (the default) casts the centre and the four footprint corners and rests the base on the lowest
        # hit, so the base never floats: base 1.5, centre 2.5. A centre-only ray (or MAX_FOOTPRINT) gives 3.0, a drop
        # to the world floor 1.0.
        quad = lambda x0, x1, y0, y1, z: [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]
        tiles = [quad(-5, 5, -5, 0.5, 2), quad(-5, 0.5, 0.5, 5, 2), quad(1.5, 5, 0.5, 5, 2), quad(0.5, 1.5, 1.5, 5, 2),
                 quad(0.5, 1.5, 0.5, 1.5, 1.5)]
        floor = self.mesh('Commit floor', [p for tile in tiles for p in tile],
                          [tuple(range(4 * i, 4 * i + 4)) for i in range(len(tiles))], (0, -36, 0))
        target = self.box('Commit dropped', location=(0, -36, 6), rotation_z=0.4)
        turned = [[round(v, 6) for v in row] for row in target.matrix_world.to_3x3()]
        self.case('object_place_on_surface', [self.s.op('object_place_on_surface', self.s.handle(target), {
            'surface': self.s.handle(floor), 'contact_mode': 'MIN_FOOTPRINT'})], target.name, writes=[target],
            reads=[floor], intended=lambda obj: close(obj.location, (0, -36, 2.5), 1e-4)
            and [[round(v, 6) for v in row] for row in obj.matrix_world.to_3x3()] == turned
            and abs(self.world_bounds(obj)[0][2] - 1.5) < 1e-4)

    def object_arrange(self):
        # A 1 m box at (0, -40, 0) stacked three high with 0.5 m gaps: two linked copies (STACK links by default) whose
        # world transforms are the source's moved up 1.5 and 3 (same rotation and scale), so the boxes span z
        # [-0.5, 0.5], [1, 2] and [2.5, 3.5]; the source stays exactly where it was.
        source = self.box('Commit stack', size=(1.0, 1.0, 1.0), location=(0, -40, 0))
        data_name = source.data.name
        matrix = lambda z: [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, -40.0], [0.0, 0.0, 1.0, z], [0.0, 0.0, 0.0, 1.0]]

        def placed():
            return sorted([[round(v, 5) + 0.0 for v in row] for row in obj.matrix_world] for obj in self.objects()
                          if obj.type == 'MESH' and obj.data.name == data_name)
        self.s.custom_case('object_arrange', [self.s.op('object_arrange', None, {
            'sources': [self.s.handle(source)], 'mode': 'STACK', 'count': 3, 'axis': 'Z', 'gap': 0.5})],
            lambda: placed() == sorted([matrix(0.0), matrix(1.5), matrix(3.0)]),
            lambda: placed() == [matrix(0.0)], reads=[source])

    def scene_studio_setup(self):
        # PRODUCT_STUDIO for a 2 m box standing on z = 0 at (0, -44): the active camera frames it (every corner in
        # view, its projection filling the preset's 0.72 of the frame, inside the clip range), the preset's three
        # area softboxes are lit and aimed at it, and the cyclorama is seated under the subject and rises behind it
        # (every point of its wall above the subject has greater camera-space depth than the farthest subject corner).
        from bpy_extras.object_utils import world_to_camera_view
        subject = self.box('Commit subject', location=(0, -44, 1))
        scene = lambda: self.window().scene
        was = scene().camera.name if scene().camera else None
        prefix = 'CommitStudio'
        lights = [prefix + '_' + s for s in ('KeySoftbox', 'FillSoftbox', 'RimSoftbox')]

        def applied():
            camera, objects = scene().camera, scene().objects
            if camera is None or camera.name != 'Commit studio cam' or camera.type != 'CAMERA':
                return False
            box = objects['Commit subject']
            corners = [box.matrix_world @ Vector(c) for c in box.bound_box]
            view = [world_to_camera_view(scene(), camera, c) for c in corners]
            fill = max(max(p.x for p in view) - min(p.x for p in view), max(p.y for p in view) - min(p.y for p in view))
            framed = all(0 <= p.x <= 1 and 0 <= p.y <= 1 and camera.data.clip_start < p.z < camera.data.clip_end
                         for p in view) and abs(fill - 0.72) < 0.025   # the preset's default fill ratio
            center = box.matrix_world.translation

            def aimed(light):
                to_center = (center - light.matrix_world.translation).normalized()
                return (light.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized().dot(to_center) > 0.99
            lit = all(objects.get(n) is not None and objects[n].type == 'LIGHT' and objects[n].data.type == 'AREA'
                      and objects[n].data.energy > 0 and aimed(objects[n]) for n in lights)
            backdrop = objects.get(prefix + '_Cyclorama')
            if backdrop is None:
                return False
            low, high = self.world_bounds(backdrop)
            wall = [p for p in self.world_points(backdrop) if p.z > 2.0]   # the cove's rise, above the subject's top
            behind = cyclorama_behind_subject(camera, corners, wall)
            return (framed and lit and behind and close(backdrop.location, (0, -44, -2e-4), 1e-4) and -5e-4 <= low[2] < 0.0
                    and high[2] - low[2] > 2.0 and len({round(v.co.z, 3) for v in backdrop.data.vertices}) > 2)
        scene_handle = self.s.scene_settings.execute(self.window(), {})['handle']
        self.s.custom_case('scene_studio_setup', [self.s.op('scene_studio_setup', scene_handle, {
            'subjects': [self.s.handle(subject)], 'preset': 'PRODUCT_STUDIO', 'camera_name': 'Commit studio cam',
            'make_active_camera': True, 'include_lights': True, 'backdrop': 'CYCLORAMA', 'prefix': prefix})],
            applied, lambda: (scene().camera.name if scene().camera else None) == was
            and not any(obj.name.startswith(prefix) or obj.name == 'Commit studio cam' for obj in scene().objects),
            reads=[subject], scene=True)

    # Animation and rigs ---------------------------------------------------------------------------------------------
    def root_motion_extract(self):
        # IN_PLACE on a walk: at every sampled frame (both ends included) the hips stand over their rest position
        # (no horizontal travel) at the walk's own height (the vertical bob kept), every bone but the Root keeps its
        # rotation, and the keys still span the clip.
        self.wrapped('root_motion_extract')
        walker = self.rig('CommitWalk', 30.0, walking=True)
        hips = self.sample(walker, self.hips_world)
        turns = self.sample(walker, self.rotations)
        root = self.sample(walker, self.root_rotation)
        span = self.key_span(walker)
        self.s.check('root_motion_fixture_walks', max((h - hips[0]).xy.length for h in hips) > 0.05 * HEIGHT)

        def in_place(obj):
            rest = self.hips_rest(obj)
            now = self.sample(obj, self.hips_world)
            return (all((h.xy - rest.xy).length < 1e-3 * HEIGHT for h in now)
                    and all(abs(a.z - b.z) < 1e-4 * HEIGHT for a, b in zip(now, hips))
                    and all(abs(q.dot(r)) > 1 - 1e-6 for row, ref in zip(self.sample(obj, self.rotations), turns)
                            for q, r in zip(row, ref))
                    and all(abs(q.dot(r)) > 1 - 1e-6 for q, r in zip(self.sample(obj, self.root_rotation), root))
                    and self.key_span(obj) == span)
        self.case('root_motion_extract', [self.s.op('root_motion_extract', self.s.handle(walker), {'mode': 'IN_PLACE'})],
                  walker.name, writes=[walker], intended=in_place)

    def rig_retarget(self):
        # Onto a rig of the same proportions: at every sampled frame (both ends included) each limb's direction in
        # armature space equals the source's, the hips travel exactly as the source's do (KEEP: the walk's
        # displacement from its first frame), and the keys span the source clip.
        self.wrapped('rig_retarget')
        source = self.rig('CommitRetargetWalk', 38.0, walking=True)
        target = self.rig('CommitTakes', 42.0, walking=False)
        poses = self.sample(source, self.limb_directions)
        trajectory = self.sample(source, self.hips_world)
        travel = [h - trajectory[0] for h in trajectory]
        span = self.key_span(source)

        def carried(obj):
            if obj.animation_data is None or obj.animation_data.action is None:
                return False
            now = self.sample(obj, self.limb_directions)
            hips = self.sample(obj, self.hips_world)
            moved = [h - hips[0] for h in hips]
            return (all((a - b).length < 1e-3 for row, ref in zip(now, poses) for a, b in zip(row, ref))
                    and max(t.length for t in travel) > 0.05 * HEIGHT
                    and all((a - b).length < 1e-3 * HEIGHT for a, b in zip(moved, travel))
                    and self.key_span(obj) == span)
        self.case('rig_retarget', [self.s.op('rig_retarget', self.s.handle(target), {'source': self.s.handle(source)})],
                  target.name, writes=[target], reads=[source], intended=carried)

    # Shape keys -----------------------------------------------------------------------------------------------------
    def shape_key_sync(self):
        # COPY_VALUES (slider ranges matched by default): each target key takes the source key's slider range, value
        # and mute state; the target's own shapes (different from the source's) stay.
        source = self.keyed('Commit face', (0, -50, 0), [('smile', (0, 0, .3)), ('blink', (0, 0, -.2))])
        target = self.keyed('Commit mask', (3, -50, 0), [('smile', (0, .1, .1)), ('blink', (.2, 0, -.4))])
        blocks = source.data.shape_keys.key_blocks
        blocks['smile'].slider_min, blocks['smile'].slider_max = -0.5, 2.0
        blocks['smile'].value = 1.4
        blocks['blink'].value, blocks['blink'].mute = 0.25, True
        self.settle()
        shapes = {name: self.deltas(target, name) for name in ('smile', 'blink')}
        state = lambda obj: [[round(b.value, 5), b.mute, round(b.slider_min, 5), round(b.slider_max, 5)]
                             for b in (obj.data.shape_keys.key_blocks[n] for n in ('smile', 'blink'))]
        expected = [[1.4, False, -0.5, 2.0], [0.25, True, 0.0, 1.0]]
        self.case('shape_key_sync', [self.s.op('shape_key_sync', self.s.handle(source), {
            'action': 'COPY_VALUES', 'targets': [self.s.handle(target)]})], target.name,
            reads=[source], writes=[target], file_fallback=True,
            intended=lambda obj: state(obj) == expected and all(self.deltas(obj, n) == shapes[n] for n in shapes))
        # LINK: the target's key is driven by the source object's key, live: after commit (and Redo, where the
        # driver's target must be the live source, not a staged copy), changing the source changes the target.
        source = self.keyed('Commit link face', (0, -62, 0), [('smile', (0, 0, .3))])
        target = self.keyed('Commit link mask', (3, -62, 0), [('smile', (0, .1, .1))])

        def follows(obj):
            live = self.objects()['Commit link face']
            readings = []
            for value in (0.37, 0.81):
                live.data.shape_keys.key_blocks['smile'].value = value
                self.window().view_layer.update()
                evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
                readings.append(round(evaluated.data.shape_keys.key_blocks['smile'].value, 4))
            live.data.shape_keys.key_blocks['smile'].value = 0.0
            self.window().view_layer.update()
            return readings == [0.37, 0.81]
        self.case('shape_key_sync_link', [self.s.op('shape_key_sync', self.s.handle(source), {
            'action': 'LINK', 'targets': [self.s.handle(target)]})], target.name,
            reads=[source], writes=[target], file_fallback=True, intended=follows)

    def shape_key_cleanup(self):
        # 'zeta' and its copy 'alpha' (both unanimated, same category) have the same shape: the first in key order is
        # kept, not the first alphabetically; 'empty' moves nothing and goes; 'brow' and 'blink' stay. Survivors keep
        # their shapes, 'brow' its animation (Bezier keys at 1 and 20 with set handles), 'blink' its driver reading
        # another mesh's Key directly (that mesh outside the program: its staged reference copy maps back to the live
        # Key), driven to that key's nonzero value, and 'blink' stays the active key (index 5 -> 3).
        other = self.keyed('Commit other face', (6, -54, 0), [('smile', (0, 0, .2))])
        other.data.shape_keys.key_blocks['smile'].value = 0.5
        target = self.keyed('Commit cleanup', (0, -54, 0), [('zeta', (0, 0, .3)), ('alpha', (0, 0, .3)),
                                                            ('empty', None), ('brow', (0, .1, .2)),
                                                            ('blink', (0, 0, -.2))])
        keys = target.data.shape_keys
        for frame, value in ((1, 0.2), (20, 0.6)):
            keys.key_blocks['brow'].value = value
            keys.key_blocks['brow'].keyframe_insert('value', frame=frame)
        curve = next(c for c in self.action_curves(keys) if c.data_path == 'key_blocks["brow"].value')
        curve.keyframe_points[1].handle_left_type = 'FREE'
        curve.keyframe_points[1].handle_left = (14.0, 0.9)
        driver = keys.key_blocks['blink'].driver_add('value').driver
        driver.type = 'AVERAGE'
        variable = driver.variables.new()
        variable.type = 'SINGLE_PROP'
        variable.targets[0].id_type = 'KEY'
        variable.targets[0].id = other.data.shape_keys
        variable.targets[0].data_path = 'key_blocks["smile"].value'
        target.active_shape_key_index = 5
        self.settle()
        shapes = {name: self.deltas(target, name) for name in ('zeta', 'brow', 'blink')}
        animation = [[tuple(round(c, 5) for c in (*k.co, *k.handle_left, *k.handle_right)), k.interpolation]
                     for k in curve.keyframe_points]

        def cleaned(obj):
            live = obj.data.shape_keys
            brow = next((c for c in self.action_curves(live) if c.data_path == 'key_blocks["brow"].value'), None)
            drivers = list(live.animation_data.drivers) if live.animation_data else []
            blink = next((d for d in drivers if d.data_path == 'key_blocks["blink"].value'), None)
            other_obj = self.objects().get('Commit other face')
            other_keys = other_obj.data.shape_keys if other_obj is not None else None
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys
            if not ([b.name for b in live.key_blocks] == ['Basis', 'zeta', 'brow', 'blink']
                    and all(self.deltas(obj, n) == shapes[n] for n in shapes)
                    and (obj.active_shape_key_index, obj.active_shape_key.name) == (3, 'blink')
                    and brow is not None and [[tuple(round(c, 5) for c in (*k.co, *k.handle_left, *k.handle_right)),
                                               k.interpolation] for k in brow.keyframe_points] == animation
                    and blink is not None and not blink.mute and other_keys is not None
                    and blink.driver.variables[0].targets[0].id == other_keys
                    and blink.driver.variables[0].targets[0].data_path == 'key_blocks["smile"].value'
                    and abs(evaluated.key_blocks['blink'].value - 0.5) < 1e-5):
                return False
            # Mutate the live source so a muted driver retaining the fixture's initial 0.5 fails, then restore it.
            smile = other_keys.key_blocks['smile']
            readings = []
            try:
                for value in (0.25, 0.85):
                    smile.value = value
                    self.window().view_layer.update()
                    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys
                    readings.append(round(ev.key_blocks['blink'].value, 4))
            finally:
                smile.value = 0.5
                self.window().view_layer.update()
            return readings == [0.25, 0.85]
        self.case('shape_key_cleanup', [self.s.op('shape_key_cleanup', self.s.handle(target), {
            'remove_empty': True, 'remove_duplicates': True})], target.name, writes=[target], file_fallback=True,
            intended=cleaned)

    def shape_key_batch(self):
        # SET_VALUES at frame 12: 'smile' and 'blink' are set and keyed in the keys' bound slot at exactly (12, value)
        # (a key elsewhere that extrapolates to the value, or one in another slot, fails). The mesh also carries a
        # local World-targeted SINGLE_PROP driver ('mood', exercising generic stage_links reference resolution) and a
        # two-slot shape-key NLA clip ('squint', linear from frame 1 to 20 on its assigned slot with a four-frame
        # manual Blend Out, and a distinct constant curve on an unassigned slot) so comparator and live playback
        # verify full-influence frame 10 and half-influence fade frame 18 across commit and Redo.
        target = self.keyed('Commit batch', (0, -58, 0), [('smile', (0, 0, .3)), ('blink', (0, 0, -.2)),
                                                          ('mood', (0, .15, 0)), ('squint', (.15, 0, 0))])
        keys = target.data.shape_keys
        world = bpy.data.worlds.new('Commit driver world')
        world['mood'] = 0.35
        driver = keys.key_blocks['mood'].driver_add('value').driver
        driver.type = 'AVERAGE'
        variable = driver.variables.new()
        variable.type = 'SINGLE_PROP'
        variable.targets[0].id_type = 'WORLD'
        variable.targets[0].id = world
        variable.targets[0].data_path = '["mood"]'

        clip = bpy.data.actions.new('Commit key clip')
        used_slot = clip.slots.new(id_type='KEY', name='UsedSlot')
        unused_slot = clip.slots.new(id_type='KEY', name='UnusedSlot')
        keyframe_strip = clip.layers.new('Layer').strips.new(type='KEYFRAME')
        used_curve = keyframe_strip.channelbag(used_slot, ensure=True).fcurves.new('key_blocks["squint"].value')
        used_curve.keyframe_points.insert(1.0, 0.1)
        used_curve.keyframe_points.insert(20.0, 0.7)
        for kp in used_curve.keyframe_points:
            kp.interpolation = 'LINEAR'
        used_curve.update()
        unused_curve = keyframe_strip.channelbag(unused_slot, ensure=True).fcurves.new('key_blocks["squint"].value')
        unused_curve.keyframe_points.insert(1.0, 0.9)
        unused_curve.keyframe_points.insert(20.0, 0.0)
        for kp in unused_curve.keyframe_points:
            kp.interpolation = 'CONSTANT'
        unused_curve.update()
        track = keys.animation_data.nla_tracks.new()
        track.name = 'Commit key nla'
        nla_strip = track.strips.new('Commit key strip', 1, clip)
        nla_strip.action_slot = used_slot
        nla_strip.action_frame_start, nla_strip.action_frame_end = 1.0, 20.0
        nla_strip.frame_start, nla_strip.frame_end = 1.0, 20.0
        nla_strip.use_auto_blend = False
        nla_strip.blend_in = 0.0
        nla_strip.blend_out = 4.0
        self.settle()

        wanted = {'smile': 0.45, 'blink': 0.6}
        paths = {n: 'key_blocks["%s"].value' % n for n in wanted}
        expected_mid = round(0.1 + (0.7 - 0.1) * (10.0 - 1.0) / (20.0 - 1.0), 4)
        expected_fade = round(0.5 * (0.1 + (0.7 - 0.1) * (18.0 - 1.0) / (20.0 - 1.0)), 4)

        def keyed_at_12(obj):
            keys = obj.data.shape_keys
            curves = {c.data_path: c for c in self.action_curves(keys)}
            batch_ok = all(paths[n] in curves and abs(keys.key_blocks[n].value - v) < 1e-5
                           and any(abs(k.co.x - 12) < 1e-6 and abs(k.co.y - v) < 1e-5 for k in curves[paths[n]].keyframe_points)
                           for n, v in wanted.items())
            anim = keys.animation_data
            drivers = list(anim.drivers) if anim else []
            mood_drv = next((d for d in drivers if d.data_path == 'key_blocks["mood"].value'), None)
            live_world = bpy.data.worlds.get('Commit driver world')
            track = anim.nla_tracks.get('Commit key nla') if anim else None
            strip = track.strips[0] if track is not None and len(track.strips) == 1 else None
            if not (batch_ok and mood_drv is not None and not mood_drv.mute and live_world is not None
                    and mood_drv.driver.variables[0].targets[0].id == live_world
                    and mood_drv.driver.variables[0].targets[0].data_path == '["mood"]'
                    and strip is not None and not strip.mute
                    and not strip.use_auto_blend and abs(strip.blend_in) < 1e-5 and abs(strip.blend_out - 4.0) < 1e-5
                    and getattr(strip.action_slot, 'identifier', None) == 'KEUsedSlot'):
                return False
            scene = self.window().scene
            prev_frame = scene.frame_current
            readings = []
            try:
                for value in (0.2, 0.75):
                    live_world['mood'] = value
                    live_world.update_tag()
                    self.window().view_layer.update()
                    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys
                    readings.append(round(ev.key_blocks['mood'].value, 4))
                scene.frame_set(10)
                mid = round(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks['squint'].value, 4)
                scene.frame_set(18)
                fade = round(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks['squint'].value, 4)
            finally:
                live_world['mood'] = 0.35
                live_world.update_tag()
                scene.frame_set(prev_frame)
                self.window().view_layer.update()
            return readings == [0.2, 0.75] and abs(mid - expected_mid) < 1e-4 and abs(fade - expected_fade) < 1e-4
        self.case('shape_key_batch', [self.s.op('shape_key_batch', self.s.handle(target), {
            'mode': 'SET_VALUES', 'values': wanted, 'frame': 12})], target.name, writes=[target], file_fallback=True,
            intended=keyed_at_12)

        # Linked duplicate sharing FaceMesh: one shape key is driven by a custom property on that mesh (own-mesh
        # target) and another by a sibling shape key on that mesh's Key (own-Key target). Batch-editing 'smile' on
        # one object isolates its mesh (e.g. FaceMesh.001) while the duplicate keeps FaceMesh; both drivers must
        # follow the edited object's own split mesh/Key (not stay on the original shared FaceMesh) after commit and
        # Redo, and Undo reunites both objects on the original shared mesh.
        face = self.keyed('Commit shared face', (0, -66, 0), [('smile', (0, 0, .3)), ('brow', (0, .1, .2)),
                                                              ('ctrl', (0, -.1, .1)), ('wink', (.1, 0, -.1))])
        face.data.name = 'FaceMesh'
        shared_mesh_name = face.data.name
        face.data['brow_gain'] = 0.4
        face_keys = face.data.shape_keys
        face_keys.key_blocks['ctrl'].value = 0.25
        brow_driver = face_keys.key_blocks['brow'].driver_add('value').driver
        brow_driver.type = 'AVERAGE'
        brow_var = brow_driver.variables.new()
        brow_var.type = 'SINGLE_PROP'
        brow_var.targets[0].id_type = 'MESH'
        brow_var.targets[0].id = face.data
        brow_var.targets[0].data_path = '["brow_gain"]'
        wink_driver = face_keys.key_blocks['wink'].driver_add('value').driver
        wink_driver.type = 'AVERAGE'
        wink_var = wink_driver.variables.new()
        wink_var.type = 'SINGLE_PROP'
        wink_var.targets[0].id_type = 'KEY'
        wink_var.targets[0].id = face_keys
        wink_var.targets[0].data_path = 'key_blocks["ctrl"].value'
        twin = bpy.data.objects.new('Commit shared face twin', face.data)
        twin.location = (4, -66, 0)
        self.window().scene.collection.objects.link(twin)
        self.settle()
        self.s.check('shape_key_batch_linked_duplicate_shares_mesh',
                     face.data == twin.data and face.data.users == 2)

        def isolated_drivers(obj):
            live_twin = self.objects().get('Commit shared face twin')
            if (live_twin is None or obj.data is None or live_twin.data is None
                    or obj.data == live_twin.data or live_twin.data.name != shared_mesh_name
                    or obj.data.name == shared_mesh_name):
                return False
            obj_keys, twin_keys = obj.data.shape_keys, live_twin.data.shape_keys
            if (obj_keys is None or twin_keys is None or obj_keys == twin_keys
                    or abs(obj_keys.key_blocks['smile'].value - 0.55) >= 1e-5
                    or abs(twin_keys.key_blocks['smile'].value) >= 1e-5):
                return False
            drivers = list(obj_keys.animation_data.drivers) if obj_keys.animation_data else []
            brow_fc = next((d for d in drivers if d.data_path == 'key_blocks["brow"].value'), None)
            wink_fc = next((d for d in drivers if d.data_path == 'key_blocks["wink"].value'), None)
            if not (brow_fc is not None and not brow_fc.mute
                    and brow_fc.driver.variables[0].targets[0].id == obj.data
                    and brow_fc.driver.variables[0].targets[0].id != live_twin.data
                    and brow_fc.driver.variables[0].targets[0].data_path == '["brow_gain"]'
                    and wink_fc is not None and not wink_fc.mute
                    and wink_fc.driver.variables[0].targets[0].id == obj_keys
                    and wink_fc.driver.variables[0].targets[0].id != twin_keys
                    and wink_fc.driver.variables[0].targets[0].data_path == 'key_blocks["ctrl"].value'):
                return False
            try:
                obj.data['brow_gain'] = 0.72
                live_twin.data['brow_gain'] = 0.15
                obj.data.update_tag()
                live_twin.data.update_tag()
                obj_keys.key_blocks['ctrl'].value = 0.65
                twin_keys.key_blocks['ctrl'].value = 0.11
                self.window().view_layer.update()
                depsgraph = bpy.context.evaluated_depsgraph_get()
                ev_obj = obj.evaluated_get(depsgraph).data.shape_keys
                ev_twin = live_twin.evaluated_get(depsgraph).data.shape_keys
                isolated_ok = (abs(ev_obj.key_blocks['brow'].value - 0.72) < 1e-4
                               and abs(ev_twin.key_blocks['brow'].value - 0.15) < 1e-4
                               and abs(ev_obj.key_blocks['wink'].value - 0.65) < 1e-4
                               and abs(ev_twin.key_blocks['wink'].value - 0.11) < 1e-4)
            finally:
                obj.data['brow_gain'] = 0.4
                live_twin.data['brow_gain'] = 0.4
                obj.data.update_tag()
                live_twin.data.update_tag()
                obj_keys.key_blocks['ctrl'].value = 0.25
                twin_keys.key_blocks['ctrl'].value = 0.25
                self.window().view_layer.update()
            return isolated_ok
        self.case('shape_key_batch_linked_duplicate', [self.s.op('shape_key_batch', self.s.handle(face), {
            'mode': 'SET_VALUES', 'values': {'smile': 0.55}, 'frame': 12})], face.name, writes=[face],
            file_fallback=True, intended=isolated_drivers,
            restored=lambda: self.objects()['Commit shared face'].data == self.objects()['Commit shared face twin'].data)
