# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
#
# Angelo Link: "Edit in Angelo" on a .blend or .glb asset (Scene dock, FileSystem dock, or the Angelo menu in the 3D
# editor's toolbar). Angelo asks the person before it opens the asset, then every change made there shows live on
# the asset's instances in this editor (live_preview.gd). Saving in Angelo updates the asset file; this plugin
# re-imports it, which replaces the live preview with the real asset. Nothing is written into the edited scene.
#
# Needs Godot 4.4 or newer (EditorContextMenuPlugin). This file names no class or method newer than Godot 4.2, so an
# older editor loads it and says what it needs instead of failing to parse. Every file is statically typed, so a
# project that raises GDScript warnings to errors for addons loads the plugin too.
@tool
extends EditorPlugin

## Emitted for every notice shown to the person (a toast in the editor).
signal notified(text: String, warning: bool)

const LinkClient := preload("link_client.gd")
const LivePreview := preload("live_preview.gd")
const VERSION: String = "1.0.0"
const MINIMUM: Array[int] = [4, 4]
const KINDS: Array[String] = ["blend", "glb"]
const IMPORTED_SCENES: Array[String] = ["gltf", "fbx", "obj", "dae"]
const BLENDER_PATH: String = "filesystem/import/blender/blender_path"
const SLOT_SCENE_TREE: int = 0   # EditorContextMenuPlugin.CONTEXT_SLOT_SCENE_TREE
const SLOT_FILESYSTEM: int = 1   # EditorContextMenuPlugin.CONTEXT_SLOT_FILESYSTEM
const SEVERITY_INFO: int = 0     # EditorToaster.SEVERITY_INFO
const SEVERITY_WARNING: int = 1  # EditorToaster.SEVERITY_WARNING
const REIMPORT_RETRY: float = 0.25    # Seconds between tries of a re-import Godot refused while importing.
const REIMPORT_GIVE_UP: float = 30.0  # Seconds after the save that a refused re-import stops being tried.

enum Item { EDIT, STOP, USE_ANGELO, STATUS, DISMISS, PUSH_MAT }

var client: LinkClient = null
var preview: LivePreview = null
var _gltf_ext: GLTFDocumentExtension = null
var _blobs: Dictionary = {}      # sha256 -> PackedByteArray
var linked: String = ""          # res:// path of the asset linked to Angelo, or "".
var waiting: String = ""         # res:// path of a request Angelo hasn't answered yet.
var _waiting_id: String = ""     # That request's id: only its own answer ends the wait (an earlier one may come first).
var _closing: String = ""        # The asset this editor stopped: its saves still re-import until Angelo's "ended".
var lost: String = ""            # res:// path that was live when the connection dropped, until relinked or dismissed.
var saving: int = -1             # The "save" of Angelo's newest "saved" for the linked asset, until it's re-imported.
## Saved assets this plugin's own reimport_files() has not run for yet (_try_reimport), each with its own clock:
## {res:// path: [seconds since the save, seconds until the next try]}. One per asset, so a save of another asset (the
## link switched while Godot imported) never drops one still owed.
var _owed: Dictionary = {}
var _reimporting_now: String = ""   # The asset _try_reimport is asking Godot to re-import right now.
## An owed asset, or "" when nothing is owed (fixtures read it).
var reimport_owed: String:
	get:
		return "" if _owed.is_empty() else str(_owed.keys()[0])
var last_message: String = ""    # The newest notice shown to the person (fixtures read it).
var _menus: Array[RefCounted] = []
var _button: MenuButton = null
var _icon: Texture2D = null
var _next_id: int = 1
var _since_refresh: float = 0.0
var _blender_dialog: ConfirmationDialog = null
var _exiting: bool = false


func _enter_tree() -> void:
	if not supported():
		push_error("Angelo Link needs Godot %d.%d or newer; this is Godot %s." % [MINIMUM[0], MINIMUM[1],
				str(Engine.get_version_info().get("string", ""))])
		return
	var script: Script = get_script()
	_icon = load(script.resource_path.get_base_dir().path_join("icon.svg"))
	client = LinkClient.new({"engine": "godot", "godot": str(Engine.get_version_info().get("string", "")),
			"project": _project_root(), "project_name": _project_name(), "plugin": VERSION,
			# "acks": previewed/reimported; "bidirectional"/"shaders"/"material_v2"/"blobs": Live Link v2 (v3.3.0).
			"capabilities": ["durable", "live", "acks", "bidirectional", "shaders", "material_v2", "blobs"]})
	_connect(client.message, _on_message)
	_connect(client.state_changed, _on_state)
	preview = LivePreview.new()
	var ext_script: Variant = load(script.resource_path.get_base_dir().path_join("gltf_material_ext.gd"))
	if ext_script is GDScript:
		var ext_inst: Variant = (ext_script as GDScript).new()
		if ext_inst is GLTFDocumentExtension:
			_gltf_ext = ext_inst as GLTFDocumentExtension
			GLTFDocument.register_gltf_document_extension(_gltf_ext, false)
	_add_context_menus(script.resource_path.get_base_dir().path_join("context_menu.gd"))
	_button = MenuButton.new()
	_button.flat = false
	_button.theme_type_variation = "FlatMenuButton"   # How the 3D editor's own toolbar menus (View, Transform) look.
	_button.icon = _icon
	_button.text = "Angelo"
	_button.tooltip_text = "Edit assets in Angelo and see the changes here live"
	_button.switch_on_hover = true   # Like the 3D editor's other toolbar menus.
	_connect(_button.get_popup().id_pressed, _on_menu)
	_connect(_button.about_to_popup, _fill_menu)
	add_control_to_container(CONTAINER_SPATIAL_EDITOR_MENU, _button)
	_connect(scene_changed, _on_scene_changed)
	_connect(EditorInterface.get_resource_filesystem().resources_reimported, _on_reimported)
	Engine.set_meta("angelo_link", self)
	_update_button()
	set_process(true)


func _exit_tree() -> void:
	_exiting = true
	set_process(false)
	if Engine.has_meta("angelo_link") and Engine.get_meta("angelo_link") == self:
		Engine.remove_meta("angelo_link")
	if client == null:
		return   # An editor older than the plugin needs: nothing was set up.
	if linked != "" and client.is_ready():
		client.request({"type": "close", "id": _new_id(), "project": _project_root(), "asset": linked})
	linked = ""
	waiting = ""
	preview.clear()
	if _gltf_ext != null:
		GLTFDocument.unregister_gltf_document_extension(_gltf_ext)
		_gltf_ext = null
	client.close()
	for menu: RefCounted in _menus:
		var _removed: Variant = call("remove_context_menu_plugin", menu)
	_menus.clear()
	remove_control_from_container(CONTAINER_SPATIAL_EDITOR_MENU, _button)
	_button.queue_free()
	_button = null
	if _blender_dialog != null:
		_blender_dialog.queue_free()
		_blender_dialog = null
	var filesystem: EditorFileSystem = EditorInterface.get_resource_filesystem()
	if filesystem.resources_reimported.is_connected(_on_reimported):
		filesystem.resources_reimported.disconnect(_on_reimported)


var _since_sync_poll: float = 0.0
var _last_node_xforms: Dictionary = {}   # instance_id -> [position, quaternion, scale]
var _suppress_until: Dictionary = {}     # instance_id -> Time.get_ticks_msec()


func push_transform_delta(node: Node3D) -> void:
	if node == null or linked == "" or client == null or not client.is_ready():
		return
	var pos: Vector3 = node.position
	var q: Quaternion = node.quaternion
	var s: Vector3 = node.scale
	client.request({
		"type": "transform_sync", "name": String(node.name),
		"location": [pos.x, pos.y, pos.z],
		"rotation_quat": [q.x, q.y, q.z, q.w],
		"scale": [s.x, s.y, s.z],
	})


func push_material_delta(mat_name: String, params: Dictionary, color_space: String = "srgb") -> void:
	if mat_name == "" or params.is_empty() or linked == "" or client == null or not client.is_ready():
		return
	client.request({"type": "material_params", "material": mat_name, "parameters": params,
			"color_space": color_space, "origin": "manual"})


func push_selected_material() -> void:
	var node: Node = _selected_node()
	if not (node is MeshInstance3D):
		_notify("Select a MeshInstance3D to send its material parameters to Angelo.", true)
		return
	var mi: MeshInstance3D = node as MeshInstance3D
	if mi.mesh == null or mi.mesh.get_surface_count() <= 0:
		return
	var mat: Material = mi.get_active_material(0)
	if not (mat is StandardMaterial3D):
		_notify("Selected surface does not use a StandardMaterial3D.", true)
		return
	var std: StandardMaterial3D = mat as StandardMaterial3D
	var c: Color = std.albedo_color
	var params: Dictionary = {
		"base_color": [c.r, c.g, c.b, c.a],
		"roughness": std.roughness,
		"metallic": std.metallic,
		"specular_ior_level": std.metallic_specular,
		"coat_weight": std.clearcoat if std.clearcoat_enabled else 0.0,
		"coat_roughness": std.clearcoat_roughness,
		"emission_strength": std.emission_energy_multiplier if std.emission_enabled else 0.0,
		"emission_color": [std.emission.r, std.emission.g, std.emission.b, 1.0],
		"alpha": c.a,
	}
	push_material_delta(std.resource_name, params, "srgb")
	_notify("Sent %s parameters to Angelo." % std.resource_name, false)


func _linked_roots() -> Array[Node]:
	var roots: Array[Node] = []
	if linked == "":
		return roots
	var scene_root: Node = EditorInterface.get_edited_scene_root()
	if scene_root == null:
		return roots
	var stack: Array[Node] = [scene_root]
	while not stack.is_empty():
		var n: Node = stack.pop_back()
		if n.scene_file_path == linked:
			roots.append(n)
			continue
		for child: Node in n.get_children():
			stack.append(child)
	return roots


func _find_linked_node(target_name: String) -> Node:
	if target_name == "":
		return null
	for r: Node in _linked_roots():
		if String(r.name) == target_name:
			return r
		var found: Node = r.find_child(target_name, true, false)
		if found != null:
			return found
	return null


func _poll_outbound_edits() -> void:
	if linked == "" or client == null or not client.is_ready():
		_last_node_xforms.clear()
		return
	var now_ms: int = Time.get_ticks_msec()
	var seen: Dictionary = {}
	for r: Node in _linked_roots():
		var stack: Array[Node] = [r]
		while not stack.is_empty():
			var n: Node = stack.pop_back()
			if n is Node3D:
				var n3: Node3D = n as Node3D
				var nid: int = n3.get_instance_id()
				seen[nid] = true
				var cur: Array = [n3.position, n3.quaternion, n3.scale]
				if int(_suppress_until.get(nid, 0)) > now_ms:
					_last_node_xforms[nid] = cur
				elif _last_node_xforms.has(nid):
					var prev: Array = _last_node_xforms[nid]
					if (prev[0] as Vector3).distance_squared_to(cur[0]) > 1e-8 or not (prev[1] as Quaternion).is_equal_approx(cur[1]) or (prev[2] as Vector3).distance_squared_to(cur[2]) > 1e-8:
						_last_node_xforms[nid] = cur
						push_transform_delta(n3)
				else:
					_last_node_xforms[nid] = cur
			for child: Node in n.get_children():
				stack.append(child)
	for nid: Variant in _last_node_xforms.keys():
		if not seen.has(nid):
			var _erased: bool = _last_node_xforms.erase(nid)


func _process(delta: float) -> void:
	client.poll()
	for asset: String in _owed.keys():   # Refused last time: Godot was importing (its own scan of the file, say).
		var clock: Array = _owed[asset]
		clock[0] += delta
		clock[1] -= delta
		if clock[1] > 0.0 and clock[0] <= REIMPORT_GIVE_UP:
			continue
		clock[1] = REIMPORT_RETRY
		_try_reimport(asset)   # Also once past the limit: a long blocking import ends in one long frame, Godot now free.
		if _owed.has(asset) and clock[0] > REIMPORT_GIVE_UP:
			var _given_up: bool = _owed.erase(asset)
			_notify("Godot was busy importing and didn't re-import %s. Use Reload Saved Scene to see the saved asset."
					% asset.get_file(), true)
	_since_refresh += delta
	if _since_refresh > 0.5:
		_since_refresh = 0.0
		preview.refresh_hidden()
	_since_sync_poll += delta
	if _since_sync_poll >= 0.1:
		_since_sync_poll = 0.0
		_poll_outbound_edits()


## Whether this editor has what the plugin needs (Godot 4.4: EditorContextMenuPlugin).
static func supported() -> bool:
	var info: Dictionary = Engine.get_version_info()
	var version: Array[int] = [LinkClient.int_of(info.get("major")), LinkClient.int_of(info.get("minor"))]
	return (version[0] > MINIMUM[0] or (version[0] == MINIMUM[0] and version[1] >= MINIMUM[1])) \
			and ClassDB.class_exists("EditorContextMenuPlugin")


func _add_context_menus(path: String) -> void:
	var menu_script: GDScript = load(path)
	for slot: int in [SLOT_SCENE_TREE, SLOT_FILESYSTEM]:
		var filesystem: bool = slot == SLOT_FILESYSTEM
		var target: Callable = _file_target if filesystem else _scene_target
		var menu: Variant = menu_script.new(filesystem, _icon, target, edit_asset.bind(""), edit_node)
		if menu is RefCounted:
			var _added: Variant = call("add_context_menu_plugin", slot, menu)
			var plugin: RefCounted = menu
			_menus.append(plugin)


# What the person does --------------------------------------------------------------------------------------------

static func editable_asset(path: String) -> bool:
	return path.begins_with("res://") and path.get_extension().to_lower() in KINDS


## The asset a node comes from: the node itself or its nearest ancestor made from a .blend or .glb.
static func asset_of(node: Node) -> String:
	var root: Node = EditorInterface.get_edited_scene_root()
	var current: Node = node
	while current != null and current != root:
		if editable_asset(current.scene_file_path):
			return current.scene_file_path
		current = current.get_parent()
	return ""


## The imported 3D scene file (.gltf, .fbx, …) a node comes from, when it isn't a .blend or .glb: "" otherwise.
static func other_scene_of(node: Node) -> String:
	var root: Node = EditorInterface.get_edited_scene_root()
	var current: Node = node
	while current != null and current != root:
		if current.scene_file_path.get_extension().to_lower() in IMPORTED_SCENES:
			return current.scene_file_path
		current = current.get_parent()
	return ""


func edit_node(node: Node) -> void:
	var asset: String = asset_of(node)
	if asset != "":
		edit_asset(asset, String(node.name))
		return
	var other: String = other_scene_of(node)
	if other != "":
		_notify(("%s comes from %s. Angelo edits .blend and .glb assets: export it as a .glb with Scene ▸ Export As "
				+ "▸ glTF 2.0 Scene, then use that.") % [node.name, other.get_file()], true)
	else:
		_notify("%s isn't from a .blend or .glb file. Angelo edits assets imported from those files." % node.name, true)


func edit_asset(asset: String, node_name: String) -> void:
	if not client.ensure_connected():
		_notify(client.last_error, true)
		return
	waiting = asset
	_waiting_id = _new_id()
	client.request({"type": "open", "id": _waiting_id, "project": _project_root(), "project_name": _project_name(),
			"asset": asset, "node": node_name})
	_update_button()


func stop_link() -> void:
	if linked != "" and client.is_ready():
		client.request({"type": "close", "id": _new_id(), "project": _project_root(), "asset": linked})
		_closing = linked   # A save Angelo is still writing reaches here before its "ended" (engine_link.rst).
	linked = ""
	waiting = ""
	preview.clear()
	_update_button()


## Context menus: what "Edit in Angelo" would edit for a FileSystem path or a Scene dock node ("" hides the entry).
func _file_target(path: String) -> String:
	return path if editable_asset(path) else ""


func _scene_target(_path: String) -> String:
	var node: Node = _selected_node()
	if node == null:
		return ""
	var asset: String = asset_of(node)
	return asset if asset != "" else other_scene_of(node)


func _selected_node() -> Node:
	var selected: Array = EditorInterface.get_selection().get_selected_nodes()
	if selected.size() != 1 or not (selected[0] is Node):
		return null
	var node: Node = selected[0]
	return node


# Angelo's messages ----------------------------------------------------------------------------------------------

func _on_message(header: Dictionary, payload: PackedByteArray) -> void:
	var asset: String = LinkClient.text_of(header.get("asset"))
	match LinkClient.text_of(header.get("type")):
		"pending":
			_notify("Angelo is asking whether to open %s." % asset.get_file(), false)
			_bring_angelo_forward()
		"opened":
			linked = asset
			var answer: String = LinkClient.text_of(header.get("id"))   # None: the agent's request, by asset.
			if answer == _waiting_id if answer != "" else waiting == asset:   # Not an earlier request's late answer.
				waiting = ""
			lost = ""
			_notify("%s is open in Angelo. Changes made there show here live." % asset.get_file(), false)
		"refused":
			if LinkClient.text_of(header.get("code")) != "superseded":
				var reason: String = LinkClient.text_of(header.get("message"))
				_notify(reason if reason != "" else "Angelo didn't open the asset.", true)
			if LinkClient.text_of(header.get("id")) == _waiting_id:
				waiting = ""
		"scene":
			if asset == linked and linked != "":
				var version: int = LinkClient.int_of(header.get("version"))
				var shown: int = preview.show_export(asset, version, payload)
				if shown == 0 and preview.last_error != "":
					_notify(preview.last_error, true)
					_report(asset, "preview_failed", {"version": version, "message": preview.last_error})
				else:
					_report(asset, "previewed", {"version": version, "instances": shown})
		"saved":
			if asset != "" and (asset == linked or asset == _closing):
				saving = LinkClient.int_of(header.get("save")) if header.has("save") else -1
				_reimport(asset)
		"closed":
			if asset == _closing:
				_closing = ""
		"ended":
			if asset == _closing:
				_closing = ""
			if asset == linked and linked != "":
				linked = ""
				preview.clear()
				if LinkClient.text_of(header.get("reason")) != "engine":   # Not when this editor asked.
					_notify("Angelo stopped editing %s. It shows here as last saved." % asset.get_file(), false)
		"scene_delta":
			_apply_scene_delta(header, payload)
		"material_state":
			_apply_material_state(header, payload)
		"material_params":
			_apply_material_params(header)
		"blob_put":
			var bhash: String = LinkClient.text_of(header.get("hash"))
			if bhash != "" and not payload.is_empty():
				_blobs[bhash] = payload
		"status":
			var code: String = LinkClient.text_of(header.get("code"))
			_notify(LinkClient.text_of(header.get("message")), code.ends_with("failed"))
	_update_button()


## Live Link v2: apply compiled spatial shader + parameters onto visible preview meshes and report status.
func _apply_material_state(header: Dictionary, payload: PackedByteArray) -> void:
	if linked == "":
		return
	var uid: String = LinkClient.text_of(header.get("uid"))
	var mat_name: String = LinkClient.text_of(header.get("material"))
	var topo: String = LinkClient.text_of(header.get("topology_hash"))
	var lang: String = LinkClient.text_of(header.get("shader_language"))
	var shash: String = LinkClient.text_of(header.get("shader_hash"))
	var shader_code: String = ""
	if lang == "gdshader":
		if not payload.is_empty():
			_blobs[shash] = payload
			shader_code = payload.get_string_from_utf8()
		elif shash != "" and _blobs.has(shash):
			var cached: PackedByteArray = _blobs[shash]
			shader_code = cached.get_string_from_utf8()
		elif shash != "" and client != null and client.is_ready():
			client.request({"type": "blob_need", "hashes": [shash]})
	var uniforms: Dictionary = header.get("uniforms", {}) if header.get("uniforms") is Dictionary else {}
	var swapped: int = 0
	if shader_code != "":
		swapped = preview.apply_material_shader(uid, mat_name, topo, shader_code, uniforms)
	var params: Dictionary = header.get("parameters", {}) if header.get("parameters") is Dictionary else {}
	var params_srgb: Dictionary = header.get("parameters_srgb", {}) if header.get("parameters_srgb") is Dictionary else {}
	var patched: int = preview.apply_material_params(uid, mat_name, params, params_srgb)
	if client != null and client.is_ready():
		client.request({"type": "material_status", "uid": uid, "material": mat_name,
				"topology_hash": topo, "status": "applied", "swapped": swapped, "patched": patched})


func _apply_material_params(header: Dictionary) -> void:
	if linked == "":
		return
	var uid: String = LinkClient.text_of(header.get("uid"))
	var mat_name: String = LinkClient.text_of(header.get("material"))
	var params: Dictionary = header.get("parameters", {}) if header.get("parameters") is Dictionary else {}
	var params_srgb: Dictionary = header.get("parameters_srgb", {}) if header.get("parameters_srgb") is Dictionary else {}
	var _patched: int = preview.apply_material_params(uid, mat_name, params, params_srgb)


## Bidirectional Live-Link v3.3.0: apply incremental transforms, preview materials, lights & vertex deltas.
func _apply_scene_delta(header: Dictionary, payload: PackedByteArray) -> void:
	if linked == "":
		return
	var ur: EditorUndoRedoManager = get_undo_redo()
	var now_ms: int = Time.get_ticks_msec()
	var transforms: Array = header.get("transforms", [])
	if not transforms.is_empty():
		ur.create_action("Angelo Live Sync")
		for item_v: Variant in transforms:
			if not (item_v is Dictionary):
				continue
			var item: Dictionary = item_v as Dictionary
			var target: Node = _find_linked_node(str(item.get("name", "")))
			if target is Node3D:
				var t3: Node3D = target as Node3D
				var nid: int = t3.get_instance_id()
				_suppress_until[nid] = now_ms + 400
				var loc: Array = item.get("location", [])
				if loc.size() == 3:
					var new_pos: Vector3 = Vector3(float(loc[0]), float(loc[1]), float(loc[2]))
					ur.add_do_property(t3, "position", new_pos)
					ur.add_undo_property(t3, "position", t3.position)
				var q: Array = item.get("rotation_quat", [])
				if q.size() == 4:
					var new_q: Quaternion = Quaternion(float(q[0]), float(q[1]), float(q[2]), float(q[3])).normalized()
					ur.add_do_property(t3, "quaternion", new_q)
					ur.add_undo_property(t3, "quaternion", t3.quaternion)
				var sc: Array = item.get("scale", [])
				if sc.size() == 3:
					var new_sc: Vector3 = Vector3(float(sc[0]), float(sc[1]), float(sc[2]))
					ur.add_do_property(t3, "scale", new_sc)
					ur.add_undo_property(t3, "scale", t3.scale)
				if item.has("visible"):
					ur.add_do_property(t3, "visible", bool(item["visible"]))
					ur.add_undo_property(t3, "visible", t3.visible)
		ur.commit_action()
	var lights: Array = header.get("lights", [])
	for l_v: Variant in lights:
		if not (l_v is Dictionary):
			continue
		var l_item: Dictionary = l_v as Dictionary
		var lnode: Node = _find_linked_node(str(l_item.get("name", "")))
		if lnode is Light3D:
			var l3: Light3D = lnode as Light3D
			if l_item.has("energy"):
				l3.light_energy = float(l_item["energy"])
			var col: Array = l_item.get("color", [])
			if col.size() >= 3:
				l3.light_color = Color(float(col[0]), float(col[1]), float(col[2])).linear_to_srgb()
	var mats: Array = header.get("materials", [])
	for m_v: Variant in mats:
		if not (m_v is Dictionary):
			continue
		var m_item: Dictionary = m_v as Dictionary
		var params: Dictionary = m_item.get("parameters", {}) if m_item.get("parameters") is Dictionary else {}
		var params_srgb: Dictionary = m_item.get("parameters_srgb", {}) if m_item.get("parameters_srgb") is Dictionary else {}
		var _p: int = preview.apply_material_params(
				LinkClient.text_of(m_item.get("uid")), LinkClient.text_of(m_item.get("material")), params, params_srgb)
	var mesh_deltas: Array = header.get("mesh_deltas", [])
	for md_v: Variant in mesh_deltas:
		if not (md_v is Dictionary) or payload.is_empty():
			continue
		var md: Dictionary = md_v as Dictionary
		var mnode: Node = _find_linked_node(str(md.get("name", "")))
		var off: int = int(md.get("byte_offset", 0))
		var blen: int = int(md.get("byte_length", 0))
		if mnode is MeshInstance3D and (mnode as MeshInstance3D).mesh is ArrayMesh and off >= 0 and blen > 0 and off + blen <= payload.size():
			var floats: PackedFloat32Array = payload.slice(off, off + blen).to_float32_array()
			var nv: int = int(floats.size() / 3)
			var am: ArrayMesh = (mnode as MeshInstance3D).mesh as ArrayMesh
			if am.get_surface_count() > 0:
				var arrs: Array = am.surface_get_arrays(0)
				if arrs.size() > Mesh.ARRAY_VERTEX and arrs[Mesh.ARRAY_VERTEX] is PackedVector3Array and (arrs[Mesh.ARRAY_VERTEX] as PackedVector3Array).size() == nv:
					var verts: PackedVector3Array = PackedVector3Array()
					var _rz: int = verts.resize(nv)
					for vi: int in range(nv):
						verts[vi] = Vector3(floats[vi * 3], floats[vi * 3 + 1], floats[vi * 3 + 2])
					arrs[Mesh.ARRAY_VERTEX] = verts
					var smat: Material = am.surface_get_material(0)
					am.clear_surfaces()
					am.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrs)
					if smat != null:
						am.surface_set_material(0, smat)


## The connection's state: when it drops (Angelo quit, crashed or turned the link off) the preview ends, said once.
func _on_state(state: String) -> void:
	if state == "off" and not _exiting:
		if linked != "":
			var asset: String = linked
			linked = ""
			waiting = ""
			lost = asset   # The toolbar keeps saying so after the notice fades.
			preview.clear()
			_notify("Lost the connection to Angelo. %s shows here as last saved." % asset.get_file(), true)
		elif waiting != "":
			waiting = ""
			_notify(client.last_error if client.last_error != "" else "Lost the connection to Angelo.", true)
	_update_button()


func _on_scene_changed(_root: Node) -> void:
	var _shown: int = preview.apply()


func _reimport(asset: String) -> void:
	if asset.get_extension().to_lower() == "blend" and not _blender_import_ready():
		_offer_angelo_importer(asset)
		return
	_owed[asset] = [0.0, REIMPORT_RETRY]
	_try_reimport(asset)


## Ask Godot to re-import the owed asset. reimport_files() runs at once and emits resources_reimported, which settles
## it (_on_reimported); while Godot is importing already it refuses, with only an error in its log, so the asset stays
## owed and _process asks again next frame. Godot's own import of the file never settles it: it may have read the
## bytes from before Angelo's save, and showed them until Reload Saved Scene (Godot showcase, 2026-11-15).
func _try_reimport(asset: String) -> void:
	var filesystem: EditorFileSystem = EditorInterface.get_resource_filesystem()
	if filesystem.is_scanning() or _reimporting_now != "":
		return
	_reimporting_now = asset
	filesystem.reimport_files(PackedStringArray([asset]))
	_reimporting_now = ""


func _on_reimported(resources: PackedStringArray) -> void:
	if _reimporting_now != "" and _reimporting_now in resources:
		var _settled: bool = _owed.erase(_reimporting_now)   # This plugin's own re-import ran: the saved bytes are in.
	elif linked != "" and _owed.has(linked) and linked in resources:
		return   # Godot's own import of it, perhaps of the earlier bytes: the owed one follows and reports.
	if linked != "" and linked in resources:
		preview.clear()   # The instances were rebuilt from the saved asset; the next change brings a new preview.
		preview.asset = linked
		_report(linked, "reimported", {"save": saving} if saving >= 0 else {})
		saving = -1


## Tell Angelo what this editor did with the linked asset (an acknowledgement: "previewed", "reimported", ...).
func _report(asset: String, code: String, extra: Dictionary) -> void:
	if client == null or not client.is_ready():
		return
	var header: Dictionary = {"type": "status", "asset": asset, "code": code}
	header.merge(extra)
	client.request(header)


# Godot's .blend importer ---------------------------------------------------------------------------------------

func _blender_import_ready() -> bool:
	var enabled: Variant = ProjectSettings.get_setting("filesystem/import/blender/enabled", true)
	if enabled is bool and not enabled:
		return false
	var path: String = str(EditorInterface.get_editor_settings().get_setting(BLENDER_PATH))
	return path != "" and FileAccess.file_exists(path)


## Angelo's executable for Godot's Blender path, from the running Angelo's record ("" when it isn't running).
func _angelo_binary() -> String:
	return LinkClient.text_of(LinkClient.read_record().get("binary"))


func _offer_angelo_importer(asset: String) -> void:
	if _blender_dialog == null:
		_blender_dialog = ConfirmationDialog.new()
		_blender_dialog.title = "Import .blend Files with Angelo"
		_blender_dialog.ok_button_text = "Use Angelo"
		_blender_dialog.cancel_button_text = "Not Now"
		_blender_dialog.dialog_autowrap = true
		_blender_dialog.min_size = Vector2i(460, 0)
		_connect(_blender_dialog.confirmed, _use_angelo_importer)
		EditorInterface.get_base_control().add_child(_blender_dialog)
	_blender_dialog.set_meta("asset", asset)
	var reason: String = ("Godot imports .blend files by running Blender, and no Blender is set up in this editor."
			if asset != "" else "Godot imports .blend files by running Blender.")
	var then: String = (" Godot then re-imports %s." % asset.get_file()) if asset != "" else ""
	_blender_dialog.dialog_text = ("%s\n\nUse Angelo instead? Godot runs it in the background for each import "
			+ "(Editor Settings ▸ FileSystem ▸ Import ▸ Blender ▸ Blender Path).%s") % [reason, then]
	_blender_dialog.popup_centered()


func _use_angelo_importer() -> void:
	var binary: String = _angelo_binary()
	if binary == "" or not FileAccess.file_exists(binary):
		_notify("Couldn't find Angelo's application. Open Angelo and try again, or set the Blender path in Editor "
				+ "Settings ▸ FileSystem ▸ Import ▸ Blender.", true)
		return
	EditorInterface.get_editor_settings().set_setting(BLENDER_PATH, binary)
	var asset: String = LinkClient.text_of(_blender_dialog.get_meta("asset", ""))
	if asset != "":
		EditorInterface.get_resource_filesystem().reimport_files(PackedStringArray([asset]))
	else:
		_notify("Godot now imports .blend files with Angelo.", false)


# Presentation ---------------------------------------------------------------------------------------------------

func _fill_menu() -> void:
	var popup: PopupMenu = _button.get_popup()
	popup.clear()
	var node: Node = _selected_node()
	var target: String = asset_of(node) if node != null else ""
	if target == "" and linked == "" and waiting == "" and node == null and _selected_file() != "":
		target = _selected_file()
	popup.add_icon_item(_icon, ("Edit %s in Angelo" % target.get_file()) if target != "" else "Edit Selection in Angelo",
			Item.EDIT)
	popup.set_item_disabled(popup.get_item_index(Item.EDIT), target == "")
	if target == "":
		popup.set_item_tooltip(popup.get_item_index(Item.EDIT),
				"Select one node made from a .blend or .glb file in the Scene dock.")
	popup.set_item_metadata(popup.get_item_index(Item.EDIT), target)
	popup.add_item("Stop Live Link", Item.STOP)
	popup.set_item_disabled(popup.get_item_index(Item.STOP), linked == "")
	popup.add_item("Send Selected Material to Angelo", Item.PUSH_MAT)
	popup.set_item_disabled(popup.get_item_index(Item.PUSH_MAT), linked == "" or not (node is MeshInstance3D))
	if lost != "":
		popup.add_item("Dismiss Lost Connection", Item.DISMISS)
	popup.add_separator()
	popup.add_item("Use Angelo to Import .blend Files…", Item.USE_ANGELO)
	var binary: String = _angelo_binary()
	var current: String = str(EditorInterface.get_editor_settings().get_setting(BLENDER_PATH))
	popup.set_item_disabled(popup.get_item_index(Item.USE_ANGELO), binary == "" or current == binary)
	if binary == "":
		popup.set_item_tooltip(popup.get_item_index(Item.USE_ANGELO), "Open Angelo first.")
	elif current == binary:
		popup.set_item_tooltip(popup.get_item_index(Item.USE_ANGELO), "Godot already imports .blend files with Angelo.")
	popup.add_separator(_status_text())
	popup.add_item("", Item.STATUS)   # Never shown: keeps Item.STATUS reserved for older fixtures.
	popup.remove_item(popup.get_item_index(Item.STATUS))


func _on_menu(id: int) -> void:
	match id:
		Item.EDIT:
			var popup: PopupMenu = _button.get_popup()
			var target: String = LinkClient.text_of(popup.get_item_metadata(popup.get_item_index(Item.EDIT)))
			var node: Node = _selected_node()
			if node != null and asset_of(node) == target:
				edit_node(node)
			elif target != "":
				edit_asset(target, "")
		Item.STOP:
			stop_link()
		Item.PUSH_MAT:
			push_selected_material()
		Item.DISMISS:
			lost = ""
			_update_button()
		Item.USE_ANGELO:
			if _angelo_binary() != "":
				_offer_angelo_importer("")


## The one .blend or .glb file selected in the FileSystem dock ("" for none, several, or another kind).
func _selected_file() -> String:
	var paths: PackedStringArray = EditorInterface.get_selected_paths()
	return paths[0] if paths.size() == 1 and editable_asset(paths[0]) else ""


func _status_text() -> String:
	if linked != "":
		return "Live: %s" % linked.get_file()
	if lost != "":
		return "Connection lost: %s shows as last saved" % lost.get_file()
	if waiting != "":
		return "Waiting for Angelo to open %s…" % waiting.get_file()
	if client.is_ready():
		return "Connected to Angelo"
	if not LinkClient.read_record().is_empty():
		return "Angelo is open"
	return "Angelo isn't open"


## The toolbar always shows the link's state, coloured like the editor's own status text: live (success), waiting
## (warning), connection lost (error, until the person links again or dismisses it), or plain when not linked.
func _update_button() -> void:
	if _button == null:
		return
	var color_name: String = ""
	if linked != "":
		_button.text = "Angelo: Live"
		_button.tooltip_text = "%s is live from Angelo. Open this menu to stop the live link." % linked.get_file()
		color_name = "success_color"
	elif waiting != "":
		_button.text = "Angelo: Waiting…"
		_button.tooltip_text = "Answer the request in Angelo to open %s." % waiting.get_file()
		color_name = "warning_color"
	elif lost != "":
		_button.text = "Angelo: Connection Lost"
		_button.tooltip_text = ("The link to Angelo was lost (Angelo quit, crashed or stopped answering). %s shows "
				+ "here as last saved. Use Edit in Angelo to link again.") % lost.get_file()
		color_name = "error_color"
	else:
		_button.text = "Angelo"
		_button.tooltip_text = "Edit assets in Angelo and see the changes here live"
	for state: String in ["font_color", "font_hover_color", "font_pressed_color", "font_focus_color",
			"icon_normal_color", "icon_hover_color", "icon_pressed_color", "icon_focus_color"]:
		if color_name == "":
			_button.remove_theme_color_override(state)
		else:
			_button.add_theme_color_override(state, _editor_color(color_name))


## What the toolbar button says now (fixtures read it).
func toolbar_text() -> String:
	return _button.text if _button != null else ""


## One of the editor theme's status colours (success_color, warning_color, error_color), as its own panels use them.
func _editor_color(color_name: String) -> Color:
	var theme: Theme = EditorInterface.get_editor_theme()
	if theme != null and theme.has_color(color_name, "Editor"):
		return theme.get_color(color_name, "Editor")
	return Color.WHITE


func _notify(text: String, warning: bool) -> void:
	if text == "":
		return
	last_message = text
	notified.emit(text, warning)
	var toaster: Variant = EditorInterface.call("get_editor_toaster") \
			if EditorInterface.has_method("get_editor_toaster") else null
	if toaster is Object:
		var target: Object = toaster
		var severity: int = SEVERITY_WARNING if warning else SEVERITY_INFO
		var _toasted: Variant = target.call("push_toast", "Angelo Link: " + text, severity)
	elif warning:
		push_warning("Angelo Link: " + text)
	else:
		print("Angelo Link: " + text)


func _bring_angelo_forward() -> void:
	if OS.get_name() == "macOS" and client.app_path.ends_with(".app") and DirAccess.dir_exists_absolute(client.app_path):
		var _pid: int = OS.create_process("open", PackedStringArray(["-a", client.app_path]))


func _project_root() -> String:
	return ProjectSettings.globalize_path("res://").trim_suffix("/")


func _project_name() -> String:
	return str(ProjectSettings.get_setting("application/config/name", ""))


func _new_id() -> String:
	_next_id += 1
	return str(_next_id)


static func _connect(source: Signal, target: Callable) -> void:
	if not source.is_connected(target) and source.connect(target) != OK:
		push_error("Angelo Link couldn't connect to %s." % source.get_name())
