# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
#
# Opt-in debug-build runtime Live Sync for Godot 4.4+: add as an Autoload (or drop into a test level) to stream
# Angelo's live .glb changes — INCLUDING OMI StaticBody3D / CollisionShape3D doorway & level colliders — directly
# into a running debug game over loopback (127.0.0.1). Does nothing in release exports (OS.is_debug_build() guard).
extends Node

const LinkClient := preload("link_client.gd")
const GltfMaterialExt := preload("gltf_material_ext.gd")

@export var enabled_in_debug: bool = true
@export var target_asset: String = ""

var _client: LinkClient = null
var _ext: GLTFDocumentExtension = null
var _active_asset: String = ""
var _swapped: Dictionary = {}   # original instance_id -> live Node3D replacement


func _ready() -> void:
	if not enabled_in_debug or not OS.is_debug_build():
		set_process(false)
		return
	_ext = GltfMaterialExt.new()
	var project_root: String = ProjectSettings.globalize_path("res://").trim_suffix("/")
	var project_name: String = str(ProjectSettings.get_setting("application/config/name", ""))
	_client = LinkClient.new({
		"engine": "godot",
		"godot": str(Engine.get_version_info().get("string", "")),
		"project": project_root,
		"project_name": project_name,
		"plugin": "1.1.0-runtime",
		"capabilities": ["live", "play_sync", "bidirectional", "shaders", "material_v2"],
	})
	var _c1: int = _client.message.connect(_on_message)
	var _ok: bool = _client.ensure_connected()


func _exit_tree() -> void:
	_restore_all()
	if _client != null:
		_client.close()
		_client = null


func _process(_delta: float) -> void:
	if _client != null:
		_client.poll()


func _on_message(header: Dictionary, payload: PackedByteArray) -> void:
	var kind: String = LinkClient.text_of(header.get("type"))
	var asset: String = LinkClient.text_of(header.get("asset"))
	if target_asset != "" and asset != "" and asset != target_asset:
		return
	if kind == "scene" and not payload.is_empty():
		_active_asset = asset
		_apply_runtime_glb(asset, payload)
	elif kind == "ended" and (asset == "" or asset == _active_asset):
		_restore_all()
		_active_asset = ""


func _apply_runtime_glb(asset_path: String, glb: PackedByteArray) -> void:
	var root: Node = get_tree().current_scene
	if root == null:
		return
	var instances: Array[Node3D] = _find_instances(root, asset_path)
	if instances.is_empty():
		return
	for inst: Node3D in instances:
		var built: Node3D = _build_runtime_scene(glb)
		if built == null:
			break
		var iid: int = inst.get_instance_id()
		if _swapped.has(iid):
			var prev: Variant = _swapped[iid]
			if prev is Node and is_instance_valid(prev):
				var prev_node: Node = prev
				prev_node.queue_free()
		_set_collisions_disabled(inst, true)
		inst.visible = false
		built.name = "AngeloLiveRuntime_" + inst.name
		built.transform = inst.transform
		var parent: Node = inst.get_parent()
		if parent != null:
			parent.add_child(built)
			_swapped[iid] = built


func _build_runtime_scene(glb: PackedByteArray) -> Node3D:
	var doc: GLTFDocument = GLTFDocument.new()
	var state: GLTFState = GLTFState.new()
	if _ext != null:
		GLTFDocument.register_gltf_document_extension(_ext, false)
	var err: Error = doc.append_from_buffer(glb, "", state)
	var scene: Node = doc.generate_scene(state) if err == OK else null
	if _ext != null:
		GLTFDocument.unregister_gltf_document_extension(_ext)
	if scene == null:
		return null
	if scene is Node3D:
		return scene as Node3D
	var wrap: Node3D = Node3D.new()
	wrap.add_child(scene)
	return wrap


func _restore_all() -> void:
	for iid_var: Variant in _swapped.keys():
		var iid: int = int(iid_var)
		var orig: Object = instance_from_id(iid)
		if orig is Node3D and is_instance_valid(orig):
			var node: Node3D = orig as Node3D
			node.visible = true
			_set_collisions_disabled(node, false)
		var live_obj: Variant = _swapped[iid_var]
		if live_obj is Node and is_instance_valid(live_obj):
			var live_node: Node = live_obj
			live_node.queue_free()
	_swapped.clear()


static func _find_instances(root: Node, asset_path: String) -> Array[Node3D]:
	var found: Array[Node3D] = []
	var stack: Array[Node] = [root]
	while not stack.is_empty():
		var n: Node = stack.pop_back()
		if n != root and n.scene_file_path == asset_path and n is Node3D:
			found.append(n as Node3D)
			continue
		for child: Node in n.get_children():
			stack.append(child)
	return found


static func _set_collisions_disabled(root: Node, disabled: bool) -> void:
	var stack: Array[Node] = [root]
	while not stack.is_empty():
		var n: Node = stack.pop_back()
		if n is CollisionShape3D:
			var cs: CollisionShape3D = n as CollisionShape3D
			cs.disabled = disabled
		elif n is CollisionPolygon3D:
			var cp: CollisionPolygon3D = n as CollisionPolygon3D
			cp.disabled = disabled
		for child: Node in n.get_children(true):
			stack.append(child)
