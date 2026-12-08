# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# The Godot side of fbx_engine_e2e/run_engines.py (headless, -s, after --import). Loads every imported .fbx and .glb
# scene of the project with Godot's own importer's result and reads it as plain facts: skeleton bones (name, parent,
# global rest position), meshes (global box, blend shape names), animations (name, length in seconds). Writes
# ANGELO_GODOT_REPORT. Transforms are composed down the tree here: the instanced scene is read before the tree's first
# frame, where Node3D.global_transform is not yet valid (every mesh read in its own space, 2026-11-27). A mesh's
# "drawn" box is its vertices as Godot draws them: blend shapes at their weights, a skinned mesh through its skeleton
# (skeleton * bone pose * bind pose, where the MeshInstance's own transform drops out); "low"/"high" stay the
# MeshInstance's AABB, which counts every blend shape target and ignores the skin (2026-11-27). Test only.
extends SceneTree

var out := {}

func _global(node: Node) -> Transform3D:
	var xf := Transform3D.IDENTITY
	var n := node
	while n != null and n != get_root():
		if n is Node3D:
			xf = (n as Node3D).transform * xf
		n = n.get_parent()
	return xf

func _drawn(mi: MeshInstance3D, xf: Transform3D) -> Array:
	var mesh := mi.mesh
	var skel: Skeleton3D = null
	if mi.skin != null and not mi.skeleton.is_empty():
		skel = mi.get_node_or_null(mi.skeleton) as Skeleton3D
	var skel_xf := _global(skel) if skel != null else xf
	var lo := Vector3(INF, INF, INF)
	var hi := Vector3(-INF, -INF, -INF)
	var weights := []
	var shape_count := 0
	if mesh is ArrayMesh:
		shape_count = (mesh as ArrayMesh).get_blend_shape_count()
	for i in shape_count:
		weights.append(mi.get_blend_shape_value(i))
	for surface in mesh.get_surface_count():
		var arrays := mesh.surface_get_arrays(surface)
		var verts: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
		var shapes: Array = []
		if shape_count > 0:
			shapes = Array(mesh.surface_get_blend_shape_arrays(surface))
		var bones = arrays[Mesh.ARRAY_BONES]
		var bone_w = arrays[Mesh.ARRAY_WEIGHTS]
		var per := 0
		if skel != null and bones != null and verts.size() > 0:
			per = bones.size() / verts.size()
		for v in verts.size():
			var p := verts[v]
			for k in shapes.size():
				if weights[k] == 0.0:
					continue
				var target: Vector3 = shapes[k][Mesh.ARRAY_VERTEX][v]
				if (mesh as ArrayMesh).blend_shape_mode == Mesh.BLEND_SHAPE_MODE_RELATIVE:
					p += weights[k] * target
				else:
					p += weights[k] * (target - verts[v])
			var world := xf * p
			if per > 0:
				var acc := Vector3.ZERO
				var total := 0.0
				for j in per:
					var w: float = bone_w[v * per + j]
					if w == 0.0:
						continue
					var bind: int = bones[v * per + j]
					var bone := mi.skin.get_bind_bone(bind)
					if bone < 0:
						bone = skel.find_bone(mi.skin.get_bind_name(bind))
					if bone < 0:
						continue
					acc += w * (skel.get_bone_global_pose(bone) * mi.skin.get_bind_pose(bind) * p)
					total += w
				if total > 0.0:
					world = skel_xf * (acc / total)
			lo = lo.min(world)
			hi = hi.max(world)
	if lo.x == INF:
		return []
	return [[lo.x, lo.y, lo.z], [hi.x, hi.y, hi.z]]

func _walk(node: Node, entry: Dictionary, parent_xf: Transform3D) -> void:
	var xf := parent_xf
	if node is Node3D:
		xf = parent_xf * (node as Node3D).transform
	if node is Skeleton3D:
		var sk := node as Skeleton3D
		var bones := []
		for i in sk.get_bone_count():
			var parent := sk.get_bone_parent(i)
			var rest := xf * sk.get_bone_global_rest(i)
			bones.append({"name": sk.get_bone_name(i), "parent": "" if parent < 0 else sk.get_bone_name(parent),
				"head": [rest.origin.x, rest.origin.y, rest.origin.z]})
		entry["skeletons"].append(bones)
	if node is MeshInstance3D:
		var mi := node as MeshInstance3D
		if mi.mesh != null:
			var box := xf * mi.get_aabb()
			var shapes := []
			if mi.mesh is ArrayMesh:
				for i in (mi.mesh as ArrayMesh).get_blend_shape_count():
					shapes.append(String((mi.mesh as ArrayMesh).get_blend_shape_name(i)))
			var item := {"name": String(mi.name), "low": [box.position.x, box.position.y, box.position.z],
				"high": [box.end.x, box.end.y, box.end.z], "shape_keys": shapes}
			var drawn := _drawn(mi, xf)
			if not drawn.is_empty():
				item["drawn_low"] = drawn[0]
				item["drawn_high"] = drawn[1]
			entry["meshes"].append(item)
	if node is AnimationPlayer:
		var player := node as AnimationPlayer
		for name in player.get_animation_list():
			var anim := player.get_animation(name)
			entry["clips"].append({"name": String(name), "seconds": anim.length})
	for child in node.get_children():
		_walk(child, entry, xf)

func _init() -> void:
	var report := {"engine": Engine.get_version_info()["string"], "files": {}}
	var dir := DirAccess.open("res://")
	for file in dir.get_files():
		if not (file.ends_with(".fbx") or file.ends_with(".glb")):
			continue
		var entry := {"skeletons": [], "meshes": [], "clips": []}
		var scene := load("res://" + file) as PackedScene
		if scene == null:
			entry["error"] = "not imported"
		else:
			var root := scene.instantiate()
			get_root().add_child(root)
			_walk(root, entry, Transform3D.IDENTITY)
			root.queue_free()
		report["files"][file] = entry
	var stream := FileAccess.open(OS.get_environment("ANGELO_GODOT_REPORT"), FileAccess.WRITE)
	stream.store_string(JSON.stringify(report))
	stream.close()
	quit()
