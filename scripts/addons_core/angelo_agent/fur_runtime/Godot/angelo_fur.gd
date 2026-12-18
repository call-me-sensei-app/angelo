# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
extends MeshInstance3D
## Attach to the imported skinned mesh. Select the fur surface in the inspector.

const FUR_SHADER := preload("angelo_fur.gdshader")
@export_range(0, 1000) var surface := 0
@export_range(0, 6) var shell_count := 3
@export_range(0.0, 1.0, 0.001, "or_greater") var depth := 0.087
@export var sweep := Vector2(0.0, -0.48)
@export_range(1.0, 1024.0) var density := 28.0
@export_range(0.0, 1000.0, 0.1, "or_greater") var cutoff_distance := 8.0

var _slot: int
var _original: Material
var _coat: Material
var _margin: float

func _ready() -> void:
    set_process(false)
    if shell_count == 0 or depth <= 0.0:
        return
    if not mesh or surface >= mesh.get_surface_count() or material_override:
        push_warning("Angelo Fur needs a valid surface without a global material override.")
        return
    var base := get_active_material(surface) as BaseMaterial3D
    if not base or not base.albedo_texture or base.next_pass:
        push_warning("Select the textured fur material without any existing next pass.")
        return
    _slot = surface
    _original = get_surface_override_material(_slot)
    _margin = extra_cull_margin
    extra_cull_margin += depth * (1.0 + sweep.length())
    _coat = base.duplicate()
    var tail := _coat
    for i in range(shell_count):
        var shell := ShaderMaterial.new()
        shell.shader = FUR_SHADER
        shell.set_shader_parameter("coat_texture", base.albedo_texture)
        shell.set_shader_parameter("fraction", float(i + 1) / shell_count)
        shell.set_shader_parameter("depth", depth)
        shell.set_shader_parameter("sweep", sweep)
        shell.set_shader_parameter("density", density)
        tail.next_pass = shell
        tail = shell
    set_surface_override_material(_slot, _coat)
    set_process(cutoff_distance > 0.0)

func _process(_delta: float) -> void:
    var camera := get_viewport().get_camera_3d()
    if not camera:
        return
    var current := get_surface_override_material(_slot)
    if current != _original and current != _coat:
        set_process(false)
        return
    var near_camera := global_position.distance_squared_to(camera.global_position) < cutoff_distance * cutoff_distance
    var wanted := _coat if near_camera else _original
    if current != wanted:
        set_surface_override_material(_slot, wanted)

func _exit_tree() -> void:
    if _coat:
        if mesh and _slot < mesh.get_surface_count() and get_surface_override_material(_slot) == _coat:
            set_surface_override_material(_slot, _original)
        extra_cull_margin = _margin
        _coat = null
        request_ready()
