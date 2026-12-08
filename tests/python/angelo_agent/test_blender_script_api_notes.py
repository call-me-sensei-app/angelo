# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.2 itself: every renamed name script_api_notes lists, and what world_surface reads of real Worlds.

Run with --factory-startup (stock Blender 5.2 or the Angelo build). For each ``RENAMED`` row the old name is
absent from its 5.2 owner and the replacement the note gives is present. Then real World graphs: the default
grey, a linked Sky, an unlinked Sky beside a grey fallback (the try/except ``NISHITA`` script), outputs that
target one engine, and a muted link. Nothing is saved.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).
import json
import time
import os
import sys
import tempfile
from pathlib import Path

import bpy

assert '--factory-startup' in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get('ANGELO_QA_DIR') or Path(tempfile.gettempdir(), 'angelo-script-api-notes-test'))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT / 'scripts/addons_core'))
from angelo_agent import script_api_notes, world_surface  # noqa: E402

report = {'checks': {}, 'blender': bpy.app.version_string}


def check(name, condition):
    report['checks'][name] = bool(condition)
    assert condition, name


def enum_items(type_name, prop):
    return {item.identifier for item in getattr(bpy.types, type_name).bl_rna.properties[prop].enum_items}


def members(type_name):
    rna = getattr(bpy.types, type_name).bl_rna
    return {prop.identifier for prop in rna.properties} | {function.identifier for function in rna.functions}


def renamed_rows():
    rows = {row.get('string', row.get('attribute')): row for row in script_api_notes.RENAMED}
    check('sky_type_has_no_nishita', 'NISHITA' not in enum_items('ShaderNodeTexSky', 'sky_type'))
    # NISHITA's own model was renamed SINGLE_SCATTERING; a new node defaults to MULTIPLE_SCATTERING. The note names both.
    check('sky_type_has_both_replacements', {'SINGLE_SCATTERING', 'MULTIPLE_SCATTERING'}
          <= enum_items('ShaderNodeTexSky', 'sky_type'))
    check('nishita_note_names_both', all("'%s'" % value in rows['NISHITA']['note']
                                         for value in ('SINGLE_SCATTERING', 'MULTIPLE_SCATTERING')))
    world = bpy.data.worlds.new('Default sky probe')
    world.use_nodes = True
    check('a_new_sky_texture_defaults_to_multiple_scattering',
          world.node_tree.nodes.new('ShaderNodeTexSky').sky_type == 'MULTIPLE_SCATTERING')
    bpy.data.worlds.remove(world)
    scene = bpy.context.scene
    try:
        scene.render.engine = 'BLENDER_EEVEE_NEXT'
        accepted = True
    except TypeError:
        accepted = False
    scene.render.engine = 'BLENDER_EEVEE'
    check('engine_has_no_eevee_next', not accepted and scene.render.engine == 'BLENDER_EEVEE'
          and "'BLENDER_EEVEE'" in rows['BLENDER_EEVEE_NEXT']['note'])
    check('sky_has_aerosol_not_dust', 'dust_density' not in members('ShaderNodeTexSky')
          and 'aerosol_density' in members('ShaderNodeTexSky') and 'aerosol_density' in rows['dust_density']['note'])
    # dust_density is noted wherever it is used: no 5.2 type still has it.
    check('no_type_has_dust_density', not any('dust_density' in members(name) for name in dir(bpy.types)
                                               if hasattr(getattr(bpy.types, name), 'bl_rna')))
    check('action_has_no_fcurves', 'fcurves' not in members('Action') and 'fcurves' in members('ActionChannelbag'))
    obj = bpy.data.objects['Cube']
    obj.keyframe_insert('location', frame=1)
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(obj.animation_data.action, obj.animation_data.action_slot)
    check('the_noted_channelbag_route_works', 'action_get_channelbag_for_slot' in rows['fcurves']['note']
          and len(bag.fcurves) == 3)
    obj.animation_data_clear()


def worlds():
    scene = bpy.context.scene
    world = scene.world
    tree = world.node_tree
    background = next(node for node in tree.nodes if node.type == 'BACKGROUND')
    output = next(node for node in tree.nodes if node.type == 'OUTPUT_WORLD')
    shown = world_surface.shows(world, scene.render.engine)
    check('default_world_is_flat_grey', shown['shows'] == 'COLOR' and shown['family'] == 'grey')
    before = world_surface.fingerprint(scene)
    # The try/except NISHITA script: the sky node is made, its enum raises, the grey fallback runs.
    code = ("sky = tree.nodes.new('ShaderNodeTexSky')\ntry:\n    sky.sky_type = 'NISHITA'\n"
            "    tree.links.new(sky.outputs['Color'], background.inputs['Color'])\nexcept TypeError:\n"
            "    background.inputs['Color'].default_value = (0.5, 0.5, 0.5, 1)\n")
    exec(compile(code, '<script>', 'exec'), {'tree': tree, 'background': background})
    reported = world_surface.changed(scene, before)
    check('silent_fallback_reads_as_grey', reported['shows'] == 'COLOR' and reported['family'] == 'grey'
          and reported['color'] == [0.5, 0.5, 0.5])
    check('silent_fallback_is_noted', 'NISHITA' in script_api_notes.notes(code)['api_notes'][0])
    sky = next(node for node in tree.nodes if node.type == 'TEX_SKY')
    sky.sun_elevation = 0.0872665
    link = tree.links.new(sky.outputs['Color'], background.inputs['Color'])
    shown = world_surface.shows(world, scene.render.engine)
    check('linked_sky_is_reported', shown['shows'] == 'SKY' and shown['sky']['type'] == 'MULTIPLE_SCATTERING'
          and shown['sky']['sun_elevation_deg'] == 5.0 and shown['sky']['sun_bearing_deg'] == 0.0)
    link.is_muted = True
    check('muted_link_shows_the_colour', world_surface.shows(world, scene.render.engine)['shows'] == 'COLOR')
    link.is_muted = False
    cycles = tree.nodes.new('ShaderNodeOutputWorld')
    cycles.target = 'CYCLES'
    blue = tree.nodes.new('ShaderNodeBackground')
    blue.inputs['Color'].default_value = (0.05, 0.2, 0.8, 1)
    tree.links.new(blue.outputs['Background'], cycles.inputs['Surface'])
    check('engine_output_wins_for_cycles', world_surface.shows(world, 'CYCLES')['family'] == 'blue')
    check('all_output_for_eevee', world_surface.shows(world, 'BLENDER_EEVEE')['shows'] == 'SKY')
    check('output_is_active', output.is_active_output)
    check('fingerprint_sees_the_edits', world_surface.fingerprint(scene) != before)
    digests()


def digests():
    """Reviews of 4959a5bafcb and 2d605587be1 (MUST): what the World shows changes with a setting alone, or with a
    link the renderer stops following; every one reaches the script's receipt (``changed``) on real Blender nodes."""
    socket = lambda sockets, identifier: next(item for item in sockets if item.identifier == identifier)  # noqa: E731
    scene = bpy.context.scene
    world = bpy.data.worlds.new('Digest')
    world.use_nodes = True
    scene.world = world
    tree = world.node_tree
    background = next(node for node in tree.nodes if node.type == 'BACKGROUND')
    report['fingerprint_ms'] = {len(tree.nodes): cost(scene)}   # The default World.
    sky = tree.nodes.new('ShaderNodeTexSky')
    mix = tree.nodes.new('ShaderNodeMix')
    mix.data_type = 'VECTOR'
    tree.links.new(sky.outputs['Color'], socket(mix.inputs, 'Factor_Float'))
    tree.links.new(socket(mix.outputs, 'Result_Vector'), background.inputs['Color'])
    check('vector_mix_factor_shows_the_sky', world_surface.shows(world, scene.render.engine)['shows'] == 'SKY')
    before = world_surface.fingerprint(scene)
    mix.factor_mode = 'NON_UNIFORM'   # The link stays; its socket becomes unavailable.
    reported = world_surface.changed(scene, before)
    check('factor_mode_drops_the_sky_and_is_reported', reported is not None and reported['shows'] == 'NODES')
    for node in (sky, mix):
        tree.nodes.remove(node)
    colour = tree.nodes.new('ShaderNodeMix')
    colour.data_type, colour.blend_type = 'RGBA', 'ADD'
    socket(colour.inputs, 'Factor_Float').default_value = 1.0
    red = (0.8, 0.0, 0.0, 1.0)
    socket(colour.inputs, 'A_Color').default_value = socket(colour.inputs, 'B_Color').default_value = red
    tree.links.new(socket(colour.outputs, 'Result_Color'), background.inputs['Color'])
    before = world_surface.fingerprint(scene)
    colour.location = (300.0, 200.0)
    check('moving_a_node_is_not_a_change', world_surface.changed(scene, before) is None)
    colour.clamp_result = True
    check('clamp_result_is_reported', world_surface.changed(scene, before) is not None)
    ramp = tree.nodes.new('ShaderNodeValToRGB')
    before = world_surface.fingerprint(scene)
    ramp.color_ramp.elements[0].position = 0.4
    check('a_ramp_stop_is_reported', world_surface.changed(scene, before) is not None)
    group = bpy.data.node_groups.new('Digest Group', 'ShaderNodeTree')
    inner = group.nodes.new('ShaderNodeValue')
    user = tree.nodes.new('ShaderNodeGroup')
    user.node_tree = group
    before = world_surface.fingerprint(scene)
    inner.outputs[0].default_value = 0.25   # A Value node's value is its output's (an RGB node's colour too).
    check('a_node_group_edit_is_reported', world_surface.changed(scene, before) is not None)
    filler = [tree.nodes.new('ShaderNodeValue') for _ in range(300)]
    before = world_surface.fingerprint(scene)
    filler[-1].outputs[0].default_value = 0.99997   # Past the 256th node, below the 4th decimal.
    check('every_node_and_exact_values_count', world_surface.changed(scene, before) is not None)
    report['fingerprint_ms'][len(tree.nodes)] = cost(scene)
    corners(scene, tree, background, socket)


def corners(scene, tree, background, socket):
    """Review of 9b9d7290aa0 (MUST): values as stored, every curve point, and no add-on getter called."""
    value = tree.nodes.new('ShaderNodeValue')
    step = tree.nodes.new('ShaderNodeMath')
    step.operation = 'GREATER_THAN'
    step.inputs[1].default_value = 0.0
    tree.links.new(value.outputs[0], step.inputs[0])
    tree.links.new(step.outputs[0], background.inputs['Strength'])
    before = world_surface.fingerprint(scene)
    value.outputs[0].default_value = 2.0 ** -22   # Strength 0 -> 1.
    check('a_change_below_six_decimals_is_reported', world_surface.changed(scene, before) is not None)
    step.inputs[1].default_value = 0.5
    value.outputs[0].default_value = 2.0 ** -61   # Python's numeric hash equates it with 1.0.
    before = world_surface.fingerprint(scene)
    value.outputs[0].default_value = 1.0   # Strength 0 -> 1.
    check('equal_hashing_values_are_told_apart', world_surface.changed(scene, before) is not None)
    curves = tree.nodes.new('ShaderNodeRGBCurve')
    curve = curves.mapping.curves[3]
    for index in range(298):
        curve.points.new((index + 1) / 299.0, (index + 1) / 299.0)
    curves.mapping.update()
    before = world_surface.fingerprint(scene)
    curve.points[len(curve.points) - 1].location = (1.0, 0.5)
    curves.mapping.update()
    check('a_curves_last_of_300_points_is_reported', len(curve.points) == 300
          and world_surface.changed(scene, before) is not None)
    calls = []

    class CountingNode(bpy.types.ShaderNodeCustomGroup):
        bl_idname, bl_label = 'AngeloTestCountingNode', 'Counting'
        level: bpy.props.FloatProperty(get=lambda self: calls.append(1) or 1.0)
        target: bpy.props.StringProperty(get=lambda self: calls.append(2) or 'ALL')

    bpy.utils.register_class(CountingNode)
    try:
        custom = tree.nodes.new(CountingNode.bl_idname)
        group = bpy.data.node_groups.new('Digest Custom Inner', 'ShaderNodeTree')
        inner = group.nodes.new('ShaderNodeValue')
        custom.node_tree = group   # Inherited from ShaderNodeCustomGroup; Cycles evaluates it.
        before = world_surface.fingerprint(scene)
        check('no_add_on_getter_is_called', calls == [])
        inner.outputs[0].default_value = 0.75
        check('a_custom_groups_inner_edit_is_reported', world_surface.changed(scene, before) is not None)
    finally:
        for node in [node for node in tree.nodes if node.bl_idname == CountingNode.bl_idname]:
            tree.nodes.remove(node)
        bpy.utils.unregister_class(CountingNode)
    overrides(scene, tree)
    report['fingerprint_ms']['nested_groups_long_curve'] = cost(nested(scene))


def overrides(scene, tree):
    """Review of 0fad974637f (MUST): an add-on's node_tree re-registered over Blender's, and a socket whose
    default_value is add-on Python: the World is read with neither getter run."""
    calls = []

    class CountingSocket(bpy.types.NodeSocket):
        bl_idname, bl_label = 'AngeloTestCountingSocket', 'Counting Socket'
        default_value: bpy.props.FloatProperty(get=lambda self: calls.append('socket') or 1.0)

        def draw(self, context, layout, node, text):
            layout.label(text=text)

        @classmethod
        def draw_color_simple(cls):
            return (1.0, 1.0, 1.0, 1.0)

    class SocketNode(bpy.types.Node):   # An add-on's own node, in any tree, carrying its own socket.
        bl_idname, bl_label = 'AngeloTestSocketNode', 'Socket Node'

        @classmethod
        def poll(cls, ntree):
            return True

    class OverridingNode(bpy.types.ShaderNodeCustomGroup):
        bl_idname, bl_label = 'AngeloTestOverridingNode', 'Overriding'
        # A Python property under Blender's name (PointerProperty takes no getter; any other kind can shadow it).
        node_tree: bpy.props.StringProperty(get=lambda self: calls.append('node_tree') or '')

    classes = (CountingSocket, SocketNode, OverridingNode)
    registered = []
    try:
        for cls in classes:
            bpy.utils.register_class(cls)
            registered.append(cls)
        tree.nodes.new(OverridingNode.bl_idname)
        tree.nodes.new(SocketNode.bl_idname).inputs.new(CountingSocket.bl_idname, 'Level')
        calls.clear()
        world_surface.fingerprint(scene)
        check('no_override_or_socket_getter_is_called', calls == [])
    finally:
        for node in [node for node in tree.nodes if node.bl_idname in (OverridingNode.bl_idname, SocketNode.bl_idname)]:
            tree.nodes.remove(node)
        for cls in reversed(registered):
            bpy.utils.unregister_class(cls)
    report['overrides_registered'] = [cls.__name__ for cls in registered]


def base_definitions():
    """Review of 2fbff9226b8 and 23aee763087 (MUST): an add-on's properties on base types (NodeSocket.default_value,
    Node.clamp_result), registered before any World is read, leave the definitions Blender reads (a colour socket's
    own default_value, a Mix's own Clamp Result) in the digest and shows(); their getters never run. Runs first, so
    no type is known to world_surface yet."""
    calls = []
    scene = bpy.context.scene
    saved = scene.world
    world = bpy.data.worlds.new('Base definitions')
    world.use_nodes = True
    scene.world = world
    tree = world.node_tree
    background = next(node for node in tree.nodes if node.type == 'BACKGROUND')
    background.inputs['Color'].default_value = (0.2, 0.3, 0.9, 1.0)
    mix = tree.nodes.new('ShaderNodeMix')
    bpy.types.NodeSocket.default_value = bpy.props.FloatProperty(get=lambda self: calls.append('socket') or 0.0)
    bpy.types.Node.clamp_result = bpy.props.BoolProperty(get=lambda self: calls.append('node') or False)
    try:
        check('no_type_read_before_the_base_properties', not world_surface._RNA)
        shown = world_surface.shows(world, scene.render.engine, scene)
        check('a_flat_world_shows_its_colour_beside_a_base_default_value',
              shown.get('shows') == 'COLOR' and shown.get('color') == [0.2, 0.3, 0.9])
        before = world_surface.fingerprint(scene)
        background.inputs['Color'].default_value = (0.9, 0.2, 0.1, 1.0)
        check('a_native_socket_value_counts_beside_a_base_default_value',
              world_surface.changed(scene, before) is not None)
        before = world_surface.fingerprint(scene)
        mix.clamp_result = not mix.clamp_result
        check('a_mixs_own_clamp_result_counts_beside_a_base_clamp_result',
              world_surface.changed(scene, before) is not None)
        report['base_definition_calls'] = sorted(set(calls))
        check('no_base_property_getter_is_called', calls == [])
    finally:
        del bpy.types.NodeSocket.default_value
        del bpy.types.Node.clamp_result
        world_surface._RNA.clear()   # The later checks read Blender's own types, as with no add-on.
        scene.world = saved
        bpy.data.worlds.remove(world)


def registered_after_warm():
    """Review r6 of ff52fc73036 (MUST-3): world_surface caches which names a type defines natively. An add-on that
    registers a property under a native name (a Math node's mute) after a World was read must not have its getter run
    by a later read from the warm cache: the cache is read again when the type's properties change."""
    calls = []
    scene = bpy.context.scene
    saved = scene.world
    world = bpy.data.worlds.new('Registered after warm')
    world.use_nodes = True
    scene.world = world
    tree = world.node_tree
    tree.nodes.new('ShaderNodeMath')
    bpy.types.ShaderNodeMath.angelo_probe = bpy.props.BoolProperty()   # A runtime property, removed below.
    try:
        world_surface.fingerprint(scene)   # Warm: ShaderNodeMath's mute is Blender's.
        bpy.types.ShaderNodeMath.mute = bpy.props.BoolProperty(get=lambda self: calls.append('mute') or False)
        world_surface.fingerprint(scene)
        world_surface.shows(world, scene.render.engine, scene)
        report['registered_after_warm_calls'] = sorted(set(calls))
        check('a_property_registered_after_a_read_never_runs_its_getter', calls == [])
        # Review r7: one runtime property removed and a getter registered under a native name keep the type's
        # property count; the declaration epoch still tells the cache to read the type again.
        del bpy.types.ShaderNodeMath.mute
        world_surface.fingerprint(scene)   # Warm again, with angelo_probe still registered.
        del bpy.types.ShaderNodeMath.angelo_probe
        bpy.types.ShaderNodeMath.mute = bpy.props.BoolProperty(get=lambda self: calls.append('swap') or False)
        world_surface.fingerprint(scene)
        report['same_count_swap_calls'] = sorted(set(calls))
        check('a_same_count_swap_never_runs_its_getter', 'swap' not in calls)
    finally:
        for name in ('mute', 'angelo_probe'):   # Whichever this fixture still has registered.
            try:
                delattr(bpy.types.ShaderNodeMath, name)
            except (AttributeError, TypeError, RuntimeError):
                pass
        world_surface._RNA.clear()
        scene.world = saved
        bpy.data.worlds.remove(world)


def nested(scene):
    """A World of three nested groups of 50 Math nodes each and an RGB Curves of 1,000 points: a costly read."""
    world = bpy.data.worlds.new('Digest Nested')
    world.use_nodes = True
    scene.world = world
    inner = None
    for depth in range(3):
        group = bpy.data.node_groups.new('Digest Level %d' % depth, 'ShaderNodeTree')
        for _ in range(50):
            group.nodes.new('ShaderNodeMath')
        if inner is not None:
            group.nodes.new('ShaderNodeGroup').node_tree = inner
        inner = group
    world.node_tree.nodes.new('ShaderNodeGroup').node_tree = inner
    curve = world.node_tree.nodes.new('ShaderNodeRGBCurve').mapping.curves[3]
    for index in range(998):
        curve.points.new((index + 1) / 999.0, 0.5)
    return scene


def cost(scene):
    """The median of 21 fingerprints of ``scene``'s World, in ms (sky_atmosphere and agent_execution state it)."""
    times = []
    for _ in range(21):
        started = time.perf_counter()
        world_surface.fingerprint(scene)
        times.append((time.perf_counter() - started) * 1000)
    return round(sorted(times)[10], 3)


def main():
    base_definitions()   # First: before world_surface has read any type.
    registered_after_warm()
    renamed_rows()
    worlds()
    report['success'] = True


try:
    main()
except Exception:
    import traceback
    report.update(success=False, error=traceback.format_exc())
(OUT / 'script-api-notes.json').write_text(json.dumps(report, indent=2))
print('ANGELO_SCRIPT_API_NOTES', json.dumps(report), flush=True)
if not report.get('success'):
    raise RuntimeError(report['error'])
