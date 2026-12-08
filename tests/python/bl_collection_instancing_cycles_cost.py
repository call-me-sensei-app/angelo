# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Angelo: what the collection dependency-cycle check costs (bl_collection_instancing_cycles.py tests it).

Not a ctest: a probe run by hand against two builds, alternately, three times each:
``blender -b --factory-startup --python tests/python/bl_collection_instancing_cycles_cost.py -- OUT.json SAVED.blend``.
The scene: 40 leaf kits of 200 objects, 10 mid kits instancing 8 leaves each, a top kit instancing every mid kit,
20 area collections, and 2,000 collections under one more each holding an instancer of the top kit. It times
5,000 links of top-kit instancers (made first, then linked), the common loop (a new
empty, its instance collection set, linked) 5,000 times, 400 child links, a depsgraph update, a save and open (the
read-time repair), and a remap of one object and one collection (the remap repair). Results, Linux release build,
R0 vs the check: see the commit that adds this file.
"""
import json
import sys
import time

import bpy

out_path, saved = sys.argv[sys.argv.index("--") + 1:][:2]
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
results = {}

# Kits: 40 leaf kits of 200 objects, 10 mid kits each instancing 8 leaf kits, one top kit instancing every mid kit.
leaves = []
for i in range(40):
    kit = bpy.data.collections.new("Leaf%d" % i)
    for j in range(200):
        kit.objects.link(bpy.data.objects.new("L%d_%d" % (i, j), None))
    leaves.append(kit)
mids = []
for i in range(10):
    kit = bpy.data.collections.new("Mid%d" % i)
    for j in range(8):
        ob = bpy.data.objects.new("M%d_%d" % (i, j), None)
        ob.instance_type = 'COLLECTION'
        ob.instance_collection = leaves[(i * 8 + j) % len(leaves)]
        kit.objects.link(ob)
    mids.append(kit)
top = bpy.data.collections.new("Top")
for i, mid in enumerate(mids):
    ob = bpy.data.objects.new("T%d" % i, None)
    ob.instance_type = 'COLLECTION'
    ob.instance_collection = mid
    top.objects.link(ob)

areas = [bpy.data.collections.new("Area%d" % i) for i in range(20)]
for area in areas:
    scene.collection.children.link(area)

# 1. Bulk link: 5,000 instancers of the top kit (each add walks what it shows).
instancers = []
for i in range(5000):
    ob = bpy.data.objects.new("I%d" % i, None)
    ob.instance_type = 'COLLECTION'
    ob.instance_collection = top
    instancers.append(ob)
start = time.perf_counter()
for i, ob in enumerate(instancers):
    areas[i % len(areas)].objects.link(ob)
results["link_5000_instancers_s"] = time.perf_counter() - start

# 1b. The common loop: a new empty, its instance collection set (RNA setter), linked; 5,000 times, through bpy.
start = time.perf_counter()
for i in range(5000):
    ob = bpy.data.objects.new("J%d" % i, None)
    ob.instance_type = 'COLLECTION'
    ob.instance_collection = top
    areas[i % len(areas)].objects.link(ob)
results["new_set_link_5000_instancers_s"] = time.perf_counter() - start

# 2. Child links: every leaf kit linked under 20 areas (400 child adds, each a cycle check).
start = time.perf_counter()
for area in areas:
    for leaf in leaves[:20]:
        area.children.link(leaf)
results["link_400_children_s"] = time.perf_counter() - start

# 2b. A wide hierarchy (review r10): 2,000 collections under one area, each holding an instancer of the same top
# kit. A whole-Main parent rebuild (open, a collection remap) walked what each child link shows once per link:
# O(links x kit); one walk of the graph now proves it acyclic for all of them.
wide_parent = bpy.data.collections.new("Wide")
scene.collection.children.link(wide_parent)
start = time.perf_counter()
for i in range(2000):
    child = bpy.data.collections.new("W%d" % i)
    ob = bpy.data.objects.new("WI%d" % i, None)
    ob.instance_type = 'COLLECTION'
    ob.instance_collection = top
    child.objects.link(ob)
    wide_parent.children.link(child)
results["build_wide_2000_children_s"] = time.perf_counter() - start

# 3. Depsgraph update of the whole scene.
start = time.perf_counter()
bpy.context.view_layer.update()
results["view_layer_update_s"] = time.perf_counter() - start

# 4. Save, then open (the read path's repair walk).
bpy.ops.wm.save_as_mainfile(filepath=saved)
start = time.perf_counter()
bpy.ops.wm.open_mainfile(filepath=saved)
results["open_mainfile_s"] = time.perf_counter() - start

# 5b. A remap of one object (the remap path's repair walk).
spare_ob = bpy.data.objects.new("SpareOb", None)
start = time.perf_counter()
bpy.data.objects["I0"].user_remap(spare_ob)
results["object_remap_s"] = time.perf_counter() - start

# 5. A remap of one collection (the remap path's repair walk).
spare = bpy.data.collections.new("Spare")
start = time.perf_counter()
bpy.data.collections["Leaf39"].user_remap(spare)
results["collection_remap_s"] = time.perf_counter() - start

with open(out_path, "w") as f:
    json.dump(results, f)
print("COST", json.dumps(results))
