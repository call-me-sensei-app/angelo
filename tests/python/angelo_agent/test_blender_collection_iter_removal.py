# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A loop that applies or removes the item it was just given keeps going, as in stock Blender.

``for m in ob.modifiers: bpy.ops.object.modifier_apply(modifier=m.name)`` and
``for m in ob.modifiers: ob.modifiers.remove(m)`` are common script idioms (upstream's own
``tests/python/modules/mesh_test.py`` applies modifiers this way, used by every ``geo_node_*`` test). A collection
iterator advances past the item before returning it, so freeing that item leaves its cursor valid; stock 5.3.0
finishes these loops. Angelo's iterator guard (``bpy_rna.cc``, "Dependent Wrappers") once also watched the returned
item and ended the iteration with "bpy_prop_collection_iter: the collection's data has been removed" after the first
item (present since 2.0.0). It now ends the iteration only for what its next step reads: the collection's owner,
the item under the cursor, and the memory the native iterator reads to reach it (a ListBase link, the slot of a
pointer array). When only that memory was replaced (``remove()`` reallocated a pointer array) and the cursor item
lives, the iterator finds the cursor item again in the live collection and goes on.

Checks, each in its own child process of this binary (a crash fails that case only), one or more per kind:
* ListBase whose item is the link: applying or removing the returned item in the loop (modifiers by operator, the
  result compared with the same applies over a list of names; modifiers, constraints, vertex groups, node-tree nodes,
  timeline markers and ``bpy.data`` IDs by ``remove()``) visits every item once and leaves none;
* ListBase whose item is behind a link: a collection's objects unlinked, a view layer's objects removed, in the loop;
* custom iterators that do not track their storage: a sequencer's strips_all (its own snapshot) where a removal also
  removes an effect strip ahead, and Scene.objects (it reads one ahead), removed in the loop;
* pointer arrays that ``remove()`` reallocates: a layered Action channel bag's F-Curves and groups, an Action's slots,
  an Action group's channels, a mesh's materials popped: every item visited once;
* for an iterator that tracks its storage (ListBase, arrays), a removed item AHEAD of the cursor is skipped, the rest
  visited (as in stock); a custom look-ahead or snapshot iterator does not notice such an item (a stated limit,
  doc/angelo/agent_execution.rst);
* stops with ``ReferenceError`` instead of reading retired memory (stock 5.3.0 reads it): the cursor's own item
  removed (a modifier, an ID, a material whose slot survives it, Scene.objects' next object), the cursor's object
  unlinked, a pointer array holding the cursor item twice
  (ambiguous), the owner freed; and index-addressed collections whose ``remove()`` retires the cursor slot (a custom
  property collection, ``material_slots``), a stated limit;
* attributes removed in the loop (the iterator walks its own snapshot): every one visited;
* the last item removed: the loop's own iterator ends normally.

Background only. No add-on, provider, account or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import tempfile
from pathlib import Path

import bpy

CHILD_FLAG = "--angelo-iter-removal-case"
MODIFIERS = (("Bevel", "BEVEL"), ("Solidify", "SOLIDIFY"), ("Array", "ARRAY"), ("Weld", "WELD"))


def _cube(name="Cube"):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], [],
                     [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _with_modifiers(name):
    obj = _cube(name)
    for label, kind in MODIFIERS:
        obj.modifiers.new(label, kind)
    return obj


def _apply(obj, name):
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=name)


def _counts(obj):
    return (len(obj.data.vertices), len(obj.data.edges), len(obj.data.polygons))


def _raises(attempt):
    try:
        attempt()
    except ReferenceError:
        return "ReferenceError"
    except Exception as error:  # Anything else is a different behaviour; report it.
        return "%s: %s" % (type(error).__name__, error)
    return "no error"


def _expect(results, key, actual, expected):
    results[key] = "ok" if actual == expected else "%r != %r" % (actual, expected)


def case_modifiers_applied_in_loop():
    looped, listed = _with_modifiers("Looped"), _with_modifiers("Listed")
    seen = []
    for modifier in looped.modifiers:
        seen.append(modifier.name)
        _apply(looped, modifier.name)
    for name in [m.name for m in listed.modifiers]:
        _apply(listed, name)
    results = {}
    _expect(results, "visited", seen, [label for label, _kind in MODIFIERS])
    _expect(results, "left", len(looped.modifiers), 0)
    _expect(results, "geometry", _counts(looped), _counts(listed))
    return results


def case_modifiers_removed_in_loop():
    obj = _with_modifiers("Cube")
    seen = []
    for modifier in obj.modifiers:
        seen.append(modifier.name)
        obj.modifiers.remove(modifier)
    results = {}
    _expect(results, "visited", seen, [label for label, _kind in MODIFIERS])
    _expect(results, "left", len(obj.modifiers), 0)
    return results


def case_constraints_removed_in_loop():
    obj = _cube()
    for kind in ("COPY_LOCATION", "LIMIT_ROTATION", "DAMPED_TRACK"):
        obj.constraints.new(kind)
    names = [c.name for c in obj.constraints]
    seen = []
    for constraint in obj.constraints:
        seen.append(constraint.name)
        obj.constraints.remove(constraint)
    results = {}
    _expect(results, "visited", seen, names)
    _expect(results, "left", len(obj.constraints), 0)
    return results


def case_vertex_groups_removed_in_loop():
    obj = _cube()
    for name in ("A", "B", "C"):
        obj.vertex_groups.new(name=name)
    seen = []
    for group in obj.vertex_groups:
        seen.append(group.name)
        obj.vertex_groups.remove(group)
    results = {}
    _expect(results, "visited", seen, ["A", "B", "C"])
    _expect(results, "left", len(obj.vertex_groups), 0)
    return results


def case_nodes_removed_in_loop():
    tree = bpy.data.node_groups.new("Tree", "ShaderNodeTree")
    for kind in ("ShaderNodeMath", "ShaderNodeMix", "ShaderNodeValue", "ShaderNodeClamp"):
        tree.nodes.new(kind)
    names = [n.name for n in tree.nodes]
    seen = []
    for node in tree.nodes:
        seen.append(node.name)
        tree.nodes.remove(node)
    results = {}
    _expect(results, "visited", seen, names)
    _expect(results, "left", len(tree.nodes), 0)
    return results


def case_markers_removed_in_loop():
    markers = bpy.context.scene.timeline_markers
    for frame in (1, 5, 9):
        markers.new("F%d" % frame, frame=frame)
    seen = []
    for marker in markers:
        seen.append(marker.name)
        markers.remove(marker)
    results = {}
    _expect(results, "visited", seen, ["F1", "F5", "F9"])
    _expect(results, "left", len(markers), 0)
    return results


def case_ids_removed_in_loop():
    for i in range(4):
        bpy.data.materials.new("Loop%d" % i)
    kept = bpy.data.materials.new("Kept")
    seen = []
    for material in bpy.data.materials:
        seen.append(material.name)
        if material.name.startswith("Loop"):
            bpy.data.materials.remove(material)
    for i in range(3):
        _cube("Obj%d" % i)
    objects_seen = []
    for obj in bpy.data.objects:
        objects_seen.append(obj.name)
        bpy.data.objects.remove(obj)
    results = {}
    ours = ("Loop", "Kept")  # Only the materials this case made (a factory file may hold others).
    _expect(results, "materials_visited", sorted(n for n in seen if n.startswith(ours)),
            ["Kept", "Loop0", "Loop1", "Loop2", "Loop3"])
    _expect(results, "materials_left", [m.name for m in bpy.data.materials if m.name.startswith(ours)], [kept.name])
    _expect(results, "objects_visited", objects_seen, ["Obj0", "Obj1", "Obj2"])
    _expect(results, "objects_left", len(bpy.data.objects), 0)
    return results


def case_collection_objects_unlinked_in_loop():
    collection = bpy.data.collections.new("Group")
    bpy.context.scene.collection.children.link(collection)
    for i in range(3):
        collection.objects.link(bpy.data.objects.new("Empty%d" % i, None))
    seen = []
    for obj in collection.objects:
        seen.append(obj.name)
        collection.objects.unlink(obj)
    results = {}
    _expect(results, "visited", seen, ["Empty0", "Empty1", "Empty2"])
    _expect(results, "left", len(collection.objects), 0)
    _expect(results, "objects_kept", len(bpy.data.objects), 3)
    return results


def case_item_ahead_removed():
    """The cursor is on the second item when the first is returned: removing the third skips it."""
    obj = _with_modifiers("Cube")
    seen = []
    for modifier in obj.modifiers:
        seen.append(modifier.name)
        if modifier.name == "Bevel":
            obj.modifiers.remove(obj.modifiers["Array"])
    results = {}
    _expect(results, "visited", seen, ["Bevel", "Solidify", "Weld"])
    _expect(results, "left", [m.name for m in obj.modifiers], ["Bevel", "Solidify", "Weld"])
    return results


def case_cursor_item_removed():
    """The next item to return is freed: the next step raises instead of reading freed memory."""
    obj = _with_modifiers("Cube")
    walk = iter(obj.modifiers)
    first = next(walk)
    obj.modifiers.remove(obj.modifiers["Solidify"])
    _churn = [obj.modifiers.new("Churn%d" % i, 'WELD') for i in range(20)]
    results = {}
    _expect(results, "first", first.name, "Bevel")
    _expect(results, "next_step", _raises(lambda: next(walk)), "ReferenceError")
    _expect(results, "collection_still_reads", [m.name for m in obj.modifiers][:3], ["Bevel", "Array", "Weld"])
    return results


def case_owner_freed_still_raises():
    """The owner freed with a step still to come raises; once the iteration has ended it reads nothing, so it stays
    ended (StopIteration, as in stock). An owner freed under an iterator with no tracked cursor or storage (a
    dependency graph) is test_blender_instance_alias_wrappers' iterator_kept_across_graph_free."""
    live, ended = _with_modifiers("Live"), _cube("Ended")
    ended.modifiers.new("Only", 'WELD')
    live_walk, ended_walk = iter(live.modifiers), iter(ended.modifiers)
    next(live_walk)
    next(ended_walk)
    bpy.data.objects.remove(live)
    bpy.data.objects.remove(ended)
    _churn = [bpy.data.meshes.new("churn%d" % i) for i in range(50)]
    results = {}
    _expect(results, "step_to_come", _raises(lambda: next(live_walk)), "ReferenceError")
    _expect(results, "already_ended", _raises(lambda: next(ended_walk)), "StopIteration: ")
    return results


def case_last_item_removed_ends():
    obj = _cube()
    obj.modifiers.new("Only", 'WELD')
    walk = iter(obj.modifiers)
    only = next(walk)
    obj.modifiers.remove(only)
    results = {}
    _expect(results, "loop_iterator", _raises(lambda: next(walk)), "StopIteration: ")
    _expect(results, "collection_empty", len(obj.modifiers), 0)
    return results


def _animated(name="Animated"):
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
    for frame in (1, 5):
        for path in ("location", "rotation_euler", "scale"):
            obj.keyframe_insert(path, frame=frame)
    from bpy_extras import anim_utils
    action = obj.animation_data.action
    return obj, action, anim_utils.action_get_channelbag_for_slot(action, obj.animation_data.action_slot)


def case_fcurves_removed_in_loop():
    """Channelbag.fcurves is a pointer array that remove() replaces (and frees the F-Curve)."""
    _obj, _action, bag = _animated()
    names = [(fc.data_path, fc.array_index) for fc in bag.fcurves]
    seen = []
    for fcurve in bag.fcurves:
        seen.append((fcurve.data_path, fcurve.array_index))
        bag.fcurves.remove(fcurve)
    results = {}
    _expect(results, "nine_channels", len(names), 9)
    _expect(results, "visited", seen, names)
    _expect(results, "left", len(bag.fcurves), 0)
    return results


def case_groups_removed_in_loop():
    _obj, _action, bag = _animated()
    for name in ("Extra A", "Extra B"):
        bag.groups.new(name)
    names = [g.name for g in bag.groups]
    seen = []
    for group in bag.groups:
        seen.append(group.name)
        bag.groups.remove(group)
    results = {}
    _expect(results, "visited", seen, names)
    _expect(results, "left", len(bag.groups), 0)
    return results


def case_group_channels_removed_in_loop():
    """ActionGroup.channels walks the channel bag's F-Curve array, which each remove() replaces. Removing the last
    channel also removes the emptied group, the iterator's owner, after the iteration ended: the loop ends."""
    _obj, _action, bag = _animated()
    group = bag.groups[0]
    names = [fc.data_path for fc in group.channels]
    seen = []
    for fcurve in group.channels:
        seen.append(fcurve.data_path)
        bag.fcurves.remove(fcurve)
    results = {}
    _expect(results, "visited", seen, names)
    _expect(results, "fcurves_left", len(bag.fcurves), 0)
    return results


def case_slots_removed_in_loop():
    action = bpy.data.actions.new("Slots")
    for name in ("A", "B", "C"):
        action.slots.new(id_type='OBJECT', name=name)
    names = [slot.identifier for slot in action.slots]
    seen = []
    for slot in action.slots:
        seen.append(slot.identifier)
        action.slots.remove(slot)
    results = {}
    _expect(results, "visited", seen, names)
    _expect(results, "left", len(action.slots), 0)
    return results


def case_materials_popped_in_loop():
    """Mesh.materials is a pointer array; pop() reallocates it without freeing the material."""
    mesh = _cube().data
    for name in ("Red", "Green", "Blue"):
        mesh.materials.append(bpy.data.materials.new(name))
    seen = []
    for material in mesh.materials:
        seen.append(material.name)
        mesh.materials.pop(index=0)
    results = {}
    _expect(results, "visited", seen, ["Red", "Green", "Blue"])
    _expect(results, "left", len(mesh.materials), 0)
    _expect(results, "materials_kept", len([m for m in bpy.data.materials if m.name in ("Red", "Green", "Blue")]), 3)
    return results


def case_materials_twice_ambiguous():
    """The cursor's material is in the array twice after pop(): which one comes next is ambiguous, so it raises."""
    mesh = _cube().data
    red, blue = bpy.data.materials.new("Red"), bpy.data.materials.new("Blue")
    for material in (red, blue, blue):
        mesh.materials.append(material)
    walk = iter(mesh.materials)
    first = next(walk)
    mesh.materials.pop(index=0)
    results = {}
    _expect(results, "first", first.name, "Red")
    _expect(results, "next_step", _raises(lambda: next(walk)), "ReferenceError")
    return results


def case_view_layer_objects_removed_in_loop():
    """ViewLayer.objects walks the view layer's Bases. A removed object's Base is dropped only at the next sync, so
    this shows the loop goes on in its own order; the retired-link paths are the Collection.objects cases."""
    for i in range(3):
        _cube("Obj%d" % i)
    bpy.context.view_layer.update()   # The view layer's object list is synced lazily.
    order = [obj.name for obj in bpy.context.view_layer.objects]
    seen = []
    for obj in bpy.context.view_layer.objects:
        seen.append(obj.name)
        bpy.data.objects.remove(obj)
    bpy.context.view_layer.update()   # Again: its list of removed objects is dropped at the next sync.
    results = {}
    _expect(results, "visited", seen, order)
    _expect(results, "left", len(bpy.context.view_layer.objects), 0)
    _expect(results, "objects_left", len([o for o in bpy.data.objects if o.name.startswith("Obj")]), 0)
    return results


def case_cursor_object_unlinked():
    """Collection.objects walks links: the cursor object's link freed (the object lives, out of the collection)."""
    collection = bpy.data.collections.new("Group")
    bpy.context.scene.collection.children.link(collection)
    for i in range(3):
        collection.objects.link(bpy.data.objects.new("Empty%d" % i, None))
    walk = iter(collection.objects)
    first = next(walk)
    collection.objects.unlink(bpy.data.objects["Empty1"])
    _churn = [bpy.data.collections.new("Churn%d" % i) for i in range(20)]
    results = {}
    _expect(results, "first", first.name, "Empty0")
    _expect(results, "next_step", _raises(lambda: next(walk)), "ReferenceError")
    return results


def case_cursor_id_removed():
    """bpy.data walks the IDs themselves: the cursor ID freed."""
    for i in range(3):
        bpy.data.materials.new("Cursor%d" % i)
    walk = iter(bpy.data.materials)
    first = next(walk)
    while not first.name.startswith("Cursor"):
        first = next(walk)
    bpy.data.materials.remove(bpy.data.materials["Cursor1"])
    _churn = [bpy.data.materials.new("Churn%d" % i) for i in range(20)]
    results = {}
    _expect(results, "first", first.name, "Cursor0")
    _expect(results, "next_step", _raises(lambda: next(walk)), "ReferenceError")
    return results


def case_strips_removed_with_their_effects():
    """SequenceEditor.strips_all walks a snapshot of strip pointers it owns. Removing a strip also removes the effect
    strips that use it, which may be ahead of the cursor: the loop goes on over the strips that are left."""
    sed = bpy.context.scene.sequence_editor_create()
    source = sed.strips.new_effect("Source", 'COLOR', channel=1, frame_start=1, length=10)
    sed.strips.new_effect("Other", 'COLOR', channel=2, frame_start=1, length=10)
    sed.strips.new_effect("Blur", 'GAUSSIAN_BLUR', channel=3, frame_start=1, length=10, input1=source)
    order = [strip.name for strip in sed.strips_all]
    seen = []
    for strip in sed.strips_all:
        seen.append(strip.name)
        if strip.type == 'COLOR':
            sed.strips.remove(strip)
    results = {}
    _expect(results, "order", order, ["Source", "Other", "Blur"])
    _expect(results, "visited", seen, ["Source", "Other"])
    _expect(results, "left", len(sed.strips_all), 0)
    return results


def case_cursor_id_freed_in_a_pointer_array():
    """A mesh's materials [A, A, B]: removing A nulls both slots (the array stays), so the cursor (A in slot 1) is
    freed while its slot lives. It raises instead of making a wrapper of the freed material (stock does)."""
    mesh = _cube().data
    first, second = bpy.data.materials.new("A"), bpy.data.materials.new("B")
    for material in (first, first, second):
        mesh.materials.append(material)
    walk = iter(mesh.materials)
    returned = next(walk).name
    bpy.data.materials.remove(first)
    _churn = [bpy.data.materials.new("Churn%d" % i) for i in range(20)]
    results = {}
    _expect(results, "returned", returned, "A")
    _expect(results, "next_step", _raises(lambda: next(walk)), "ReferenceError")
    _expect(results, "slots", [m.name if m else None for m in mesh.materials], [None, None, "B"])
    return results


def case_scene_objects_cursor_removed():
    """Scene.objects is a custom iterator (it reads one object ahead): the next object freed in the body raises."""
    for i in range(3):
        _cube("Obj%d" % i)
    order = [obj.name for obj in bpy.context.scene.objects]
    walk = iter(bpy.context.scene.objects)
    returned = next(walk).name
    bpy.data.objects.remove(bpy.data.objects[order[1]])
    _churn = [bpy.data.objects.new("Churn%d" % i, None) for i in range(20)]
    results = {}
    _expect(results, "returned", returned, order[0])
    _expect(results, "next_step", _raises(lambda: next(walk)), "ReferenceError")
    return results


def case_scene_objects_removed_in_loop():
    """The returned object removed in a Scene.objects loop: the rest are visited."""
    for i in range(3):
        _cube("Obj%d" % i)
    order = [obj.name for obj in bpy.context.scene.objects]
    seen = []
    for obj in bpy.context.scene.objects:
        seen.append(obj.name)
        bpy.data.objects.remove(obj)
    results = {}
    _expect(results, "visited", seen, order)
    _expect(results, "left", len(bpy.context.scene.objects), 0)
    return results


class _Item(bpy.types.PropertyGroup):
    value: bpy.props.IntProperty()


def case_custom_collection_removed_in_loop():
    """A custom property collection is index-addressed: remove(0) retires the cursor's slot. Stated limit: it raises."""
    bpy.utils.register_class(_Item)
    bpy.types.Object.angelo_items = bpy.props.CollectionProperty(type=_Item)
    obj = _cube()
    for value in range(3):
        obj.angelo_items.add().value = value
    walk = iter(obj.angelo_items)
    first = next(walk).value
    obj.angelo_items.remove(0)
    results = {}
    _expect(results, "first", first, 0)
    _expect(results, "next_step", _raises(lambda: next(walk)), "ReferenceError")
    _expect(results, "collection_still_reads", [item.value for item in obj.angelo_items], [1, 2])
    return results


def case_material_slots_removed_in_loop():
    """material_slots is index-addressed: removing a slot retires the cursor's slot. Stated limit: it raises."""
    obj = _cube()
    for name in ("Red", "Green", "Blue"):
        obj.data.materials.append(bpy.data.materials.new(name))
    walk = iter(obj.material_slots)
    next(walk)
    obj.active_material_index = 0
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.material_slot_remove()
    results = {}
    _expect(results, "next_step", _raises(lambda: next(walk)), "ReferenceError")
    _expect(results, "slots_left", len(obj.material_slots), 2)
    return results


def case_attributes_removed_in_loop():
    """The attribute iterator walks its own snapshot and re-finds each attribute by name."""
    mesh = _cube().data
    for name in ("x_a", "x_b", "keep", "x_c"):
        mesh.attributes.new(name, 'FLOAT', 'POINT')
    seen = []
    for attribute in mesh.attributes:
        seen.append(attribute.name)
        if attribute.name.startswith("x_"):
            mesh.attributes.remove(attribute)
    results = {}
    _expect(results, "custom_visited", [n for n in seen if n.startswith(("x_", "keep"))], ["x_a", "x_b", "keep", "x_c"])
    _expect(results, "left", sorted(a.name for a in mesh.attributes if a.name.startswith(("x_", "keep"))), ["keep"])
    return results


CASES = {name[len("case_"):]: fn for name, fn in globals().items() if name.startswith("case_")}


def run_child(name):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        results = CASES[name]()
    except Exception as error:
        results = {"setup": "%s: %s" % (type(error).__name__, error)}
    print("ANGELO_ITER_REMOVAL_CASE " + json.dumps({"case": name, "results": results}), flush=True)


def run_parent():
    assert "--factory-startup" in sys.argv, "Use a disposable factory-startup Blender instance"
    assert bpy.app.background, "Run with --background"
    out = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-collection-iter-removal"))
    out.mkdir(parents=True, exist_ok=True)
    report = {"success": False, "cases": {}, "failed": [], "binary": bpy.app.binary_path, "paid_requests": 0}
    for name in CASES:
        command = [bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "3",
                   "--python", __file__, "--", CHILD_FLAG, name]
        try:
            child = subprocess.run(command, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            report["cases"][name] = {"exit": "timeout"}
            report["failed"].append(name)
            continue
        lines = [line for line in child.stdout.splitlines() if line.startswith("ANGELO_ITER_REMOVAL_CASE ")]
        results = json.loads(lines[-1].split(" ", 1)[1])["results"] if lines else {}
        ok = child.returncode == 0 and bool(results) and all(value == "ok" for value in results.values())
        report["cases"][name] = {"exit": child.returncode, "results": results,
                                 "stderr_tail": child.stderr[-600:] if not ok else ""}
        if not ok:
            report["failed"].append(name)
    report["success"] = bool(report["cases"]) and not report["failed"]
    (out / "collection-iter-removal.json").write_text(json.dumps(report, indent=2))
    print("ANGELO_COLLECTION_ITER_REMOVAL", json.dumps({"success": report["success"], "failed": report["failed"]}),
          flush=True)


if CHILD_FLAG in sys.argv:
    run_child(sys.argv[sys.argv.index(CHILD_FLAG) + 1])
else:
    run_parent()
