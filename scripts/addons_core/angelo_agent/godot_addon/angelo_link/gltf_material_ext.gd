# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
#
# Shared GLTFDocumentExtension for both Angelo's live preview and durable .glb/.blend re-imports in Godot 4.4+.
# Reads extras.angelo_material to stamp stable UIDs, apply OpenPBR lobes & deep-parallax POM on StandardMaterial3D,
# and compile procedural/OpenPBR-extended .gdshader graphs into ShaderMaterial while preserving Godot's lighting/GI.
@tool
extends GLTFDocumentExtension


static func _color_from_array(raw: Variant, is_linear: bool) -> Color:
	if not (raw is Array):
		return Color.WHITE
	var arr: Array = raw
	if arr.size() < 3:
		return Color.WHITE
	var a: float = float(arr[3]) if arr.size() > 3 else 1.0
	var col: Color = Color(float(arr[0]), float(arr[1]), float(arr[2]), a)
	return col.linear_to_srgb() if is_linear else col


static func apply_standard_params(mat: StandardMaterial3D, params: Dictionary, params_srgb: Dictionary) -> void:
	if params_srgb.has("base_color"):
		mat.albedo_color = _color_from_array(params_srgb["base_color"], false)
	elif params.has("base_color"):
		mat.albedo_color = _color_from_array(params["base_color"], true)
	if params.has("roughness"):
		mat.roughness = clampf(float(params["roughness"]), 0.0, 1.0)
	if params.has("metallic"):
		mat.metallic = clampf(float(params["metallic"]), 0.0, 1.0)
	if params.has("specular_ior_level"):
		mat.metallic_specular = clampf(float(params["specular_ior_level"]), 0.0, 1.0)
	if params.has("coat_weight"):
		var cw: float = clampf(float(params["coat_weight"]), 0.0, 1.0)
		mat.clearcoat_enabled = cw > 0.001
		mat.clearcoat = cw
	if params.has("coat_roughness"):
		mat.clearcoat_roughness = clampf(float(params["coat_roughness"]), 0.0, 1.0)
	if params.has("emission_strength") or params.has("emission_color") or params_srgb.has("emission_color"):
		var es: float = maxf(float(params.get("emission_strength", mat.emission_energy_multiplier)), 0.0)
		mat.emission_enabled = es > 0.001
		mat.emission_energy_multiplier = es
		if params_srgb.has("emission_color"):
			mat.emission = _color_from_array(params_srgb["emission_color"], false)
		elif params.has("emission_color"):
			mat.emission = _color_from_array(params["emission_color"], true)
	if params.has("alpha"):
		var al: float = clampf(float(params["alpha"]), 0.0, 1.0)
		var cur: Color = mat.albedo_color
		mat.albedo_color = Color(cur.r, cur.g, cur.b, al)
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA if al < 0.999 else BaseMaterial3D.TRANSPARENCY_DISABLED
	if params.has("subsurface_weight"):
		var sw: float = clampf(float(params["subsurface_weight"]), 0.0, 1.0)
		mat.subsurf_scatter_enabled = sw > 0.001
		mat.subsurf_scatter_strength = sw
	if params.has("specular_anisotropy"):
		var an: float = clampf(float(params["specular_anisotropy"]), -1.0, 1.0)
		mat.anisotropy_enabled = absf(an) > 0.001
		mat.anisotropy = an
	if params.has("geometry_thin_walled"):
		mat.cull_mode = BaseMaterial3D.CULL_DISABLED if bool(params["geometry_thin_walled"]) else BaseMaterial3D.CULL_BACK
	if params.has("pom_depth"):
		var pd: float = clampf(float(params["pom_depth"]), 0.0, 0.5)
		mat.heightmap_enabled = pd > 0.0001
		mat.heightmap_deep_parallax = pd > 0.0001
		mat.heightmap_scale = pd


static func apply_shader_params(mat: ShaderMaterial, params: Dictionary, params_srgb: Dictionary) -> void:
	if params_srgb.has("base_color"):
		mat.set_shader_parameter("u_base_color", _color_from_array(params_srgb["base_color"], false))
	elif params.has("base_color"):
		mat.set_shader_parameter("u_base_color", _color_from_array(params["base_color"], true))
	var map: Dictionary = {
		"roughness": "u_roughness", "metallic": "u_metallic", "specular_ior_level": "u_specular",
		"coat_weight": "u_coat_weight", "coat_roughness": "u_coat_roughness",
		"emission_strength": "u_emission_strength", "alpha": "u_alpha",
		"subsurface_weight": "u_sss_strength", "specular_anisotropy": "u_anisotropy",
		"thin_film_thickness": "u_thin_film_thickness", "thin_film_ior": "u_thin_film_ior",
		"sheen_weight": "u_sheen_weight", "sheen_roughness": "u_sheen_roughness",
		"pom_depth": "u_pom_depth", "pom_steps": "u_pom_steps",
	}
	for key: Variant in map.keys():
		var k: String = str(key)
		if params.has(k):
			mat.set_shader_parameter(str(map[k]), params[k])
	if params_srgb.has("emission_color"):
		mat.set_shader_parameter("u_emission_color", _color_from_array(params_srgb["emission_color"], false))
	elif params.has("emission_color"):
		mat.set_shader_parameter("u_emission_color", _color_from_array(params["emission_color"], true))
	if params_srgb.has("sheen_tint"):
		mat.set_shader_parameter("u_sheen_tint", _color_from_array(params_srgb["sheen_tint"], false))


static func build_shader_material(shader_code: String, uniforms: Dictionary, source_mat: Material) -> ShaderMaterial:
	if shader_code == "":
		return null
	var shader: Shader = Shader.new()
	shader.code = shader_code
	var smat: ShaderMaterial = ShaderMaterial.new()
	smat.shader = shader
	if source_mat != null:
		smat.resource_name = source_mat.resource_name
	for ukey: Variant in uniforms.keys():
		var uname: String = str(ukey)
		var uval: Variant = uniforms[ukey]
		if uval is Array:
			smat.set_shader_parameter(uname, _color_from_array(uval, false))
		elif uval is float or uval is int or uval is bool:
			smat.set_shader_parameter(uname, uval)
	if source_mat is StandardMaterial3D:
		var std: StandardMaterial3D = source_mat
		if std.albedo_texture != null:
			for ukey: Variant in uniforms.keys():
				var uname: String = str(ukey)
				if uname.begins_with("u_tex_"):
					smat.set_shader_parameter(uname, std.albedo_texture)
					break
		if std.heightmap_texture != null and uniforms.has("u_pom_height"):
			smat.set_shader_parameter("u_pom_height", std.heightmap_texture)
	return smat


func _import_post(state: GLTFState, root: Node) -> Error:
	if state == null or root == null:
		return OK
	var gltf_json: Dictionary = state.get_json()
	var json_mats: Variant = gltf_json.get("materials")
	if not (json_mats is Array):
		return OK
	var mats_arr: Array = json_mats
	var state_mats: Array[Material] = state.get_materials()
	var replacements: Dictionary = {}
	for idx: int in range(mini(mats_arr.size(), state_mats.size())):
		var entry: Variant = mats_arr[idx]
		if not (entry is Dictionary):
			continue
		var entry_dict: Dictionary = entry
		var extras: Variant = entry_dict.get("extras")
		if not (extras is Dictionary):
			continue
		var extras_dict: Dictionary = extras
		var meta_raw: Variant = extras_dict.get("angelo_material")
		if not (meta_raw is Dictionary):
			continue
		var meta: Dictionary = meta_raw
		var mat: Material = state_mats[idx]
		if mat == null:
			continue
		var uid: String = str(meta.get("uid", ""))
		var topo: String = str(meta.get("topology_hash", ""))
		if uid != "":
			mat.set_meta("angelo_uid", uid)
		if topo != "":
			mat.set_meta("angelo_topology_hash", topo)
		var gd_code: String = str(meta.get("gdshader", ""))
		if gd_code != "":
			var uniforms: Dictionary = meta.get("gdshader_uniforms", {}) if meta.get("gdshader_uniforms") is Dictionary else {}
			var compiled: ShaderMaterial = build_shader_material(gd_code, uniforms, mat)
			if compiled != null:
				if uid != "":
					compiled.set_meta("angelo_uid", uid)
				if topo != "":
					compiled.set_meta("angelo_topology_hash", topo)
				replacements[mat] = compiled
		elif mat is StandardMaterial3D:
			var std: StandardMaterial3D = mat
			var pom: Variant = meta.get("pom")
			if pom is Dictionary:
				var pom_dict: Dictionary = pom
				var depth: float = clampf(float(pom_dict.get("depth", 0.04)), 0.0, 0.5)
				std.heightmap_enabled = depth > 0.0001
				std.heightmap_deep_parallax = depth > 0.0001
				std.heightmap_scale = depth
			apply_standard_params(std, meta, {})
	if not replacements.is_empty():
		_swap_materials(root, replacements)
	return OK


static func _swap_materials(root: Node, replacements: Dictionary) -> void:
	var stack: Array[Node] = [root]
	while not stack.is_empty():
		var node: Node = stack.pop_back()
		if node is ImporterMeshInstance3D:
			var imi: ImporterMeshInstance3D = node
			var imesh: ImporterMesh = imi.mesh
			if imesh != null:
				for s: int in range(imesh.get_surface_count()):
					var cur: Material = imesh.get_surface_material(s)
					if cur != null and replacements.has(cur):
						imesh.set_surface_material(s, replacements[cur])
		elif node is MeshInstance3D:
			var mi: MeshInstance3D = node
			if mi.mesh != null:
				for s: int in range(mi.mesh.get_surface_count()):
					var cur: Material = mi.get_active_material(s)
					if cur != null and replacements.has(cur):
						mi.set_surface_override_material(s, replacements[cur])
		for child: Node in node.get_children(true):
			stack.append(child)
