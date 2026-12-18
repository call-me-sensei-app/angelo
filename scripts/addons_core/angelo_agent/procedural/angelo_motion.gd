# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
extends Node3D
## The matching Skeleton3D uses the take in metres. Supply a JSON path and assign the skeleton.

@export var skeleton: Skeleton3D
@export_file("*.json") var motion_file := "res://Motion.json"
@export var playing := true
@export var loop := false
@export var speed := 1.0
@export var travel := 1.0
@export var left_lift := 0.0
@export var right_lift := 0.0
@export var trace_floor := false
@export_flags_3d_physics var floor_mask := 1
@export var pose_offsets: Array[Vector3] = []

var seconds := 0.0
var _data: Dictionary
var _ids := PackedInt32Array()
var _bind: Array[Quaternion] = []
var _rest: Array[Vector3] = []
var _turns: Array[Quaternion] = []
var _points: Array[Vector3] = []
var _align := Quaternion.IDENTITY
var _origin := Vector3.ZERO
var _edits := {}
var _frames: int
var _fps: float
var _hips: int

func _ready() -> void:
    if _data.is_empty() and not load_motion(motion_file):
        push_error("Angelo Motion requires a Godot take and matching Skeleton3D.")

func load_motion(path: String) -> bool:
    if not is_instance_valid(skeleton) or not FileAccess.file_exists(path):
        return false
    var parsed = JSON.parse_string(FileAccess.get_file_as_string(path))
    if not parsed is Dictionary or parsed.get("version") != 1 or parsed.get("engine") != "GODOT":
        return false
    for key in ["bones","parents","poses","releases","legs","rest","samples","pins"]:
        if not parsed.get(key) is Array:
            return false
    for key in ["frames","hips","fps"]:
        if typeof(parsed.get(key)) not in [TYPE_INT, TYPE_FLOAT]:
            return false
    var n: int = parsed.bones.size()
    var frames := int(parsed.frames)
    var hips := int(parsed.hips)
    if n < 7 or n > 512 or frames < 2 or frames > 10000 or hips < 0 or hips >= n:
        return false
    if parsed.fps <= 0 or parsed.fps > 1000 or parsed.samples.size() != frames*n*7:
        return false
    if parsed.rest.size() != n*3 or parsed.parents.size() != n or parsed.pins.size() != frames*4:
        return false
    if parsed.poses.size() < 2 or parsed.poses.size() != parsed.releases.size() or parsed.legs.size() != 6:
        return false
    for key in ["parents","poses","releases","legs","rest","samples","pins"]:
        for v in parsed[key]:
            if typeof(v) not in [TYPE_INT, TYPE_FLOAT] or not is_finite(v):
                return false
    if parsed.poses[0] != 0 or parsed.releases[-1] != frames-1:
        return false
    for i in parsed.poses.size():
        if parsed.poses[i] > parsed.releases[i] or (i and parsed.poses[i] <= parsed.releases[i-1]):
            return false
    for j in parsed.legs:
        if j < 0 or j >= n or j != int(j):
            return false
    for i in range(0, frames*4, 2):
        if parsed.pins[i] < 0 or parsed.pins[i] >= frames or not (0 <= parsed.pins[i+1] and parsed.pins[i+1] <= 1):
            return false
    var ids := PackedInt32Array()
    var bind: Array[Quaternion] = []
    var actual: Array[Vector3] = []
    var reference: Array[Vector3] = []
    for i in n:
        var parent: int = int(parsed.parents[i])
        if parent >= i or parent < -1 or not parsed.bones[i] is String:
            return false
        var idx := skeleton.find_bone(parsed.bones[i])
        if idx == -1 or ids.has(idx):
            push_error("Missing or duplicate bone " + parsed.bones[i])
            return false
        if parent >= 0:
            var ancestor := skeleton.get_bone_parent(idx)
            while ancestor >= 0 and ancestor != ids[parent]:
                ancestor = skeleton.get_bone_parent(ancestor)
            if ancestor < 0:
                return false
        ids.append(idx)
        var bone := skeleton.get_bone_global_rest(idx)
        actual.append(bone.origin)
        bind.append(bone.basis.get_rotation_quaternion())
        reference.append(Vector3(parsed.rest[3*i], parsed.rest[3*i+1], parsed.rest[3*i+2]))
    var left := int(parsed.legs[0])
    var right := int(parsed.legs[3])
    var x := (reference[left]-reference[right]).slide(Vector3.UP)
    var y := (actual[left]-actual[right]).slide(Vector3.UP)
    if x.is_zero_approx() or y.is_zero_approx():
        return false
    var basis_turn := Quaternion(Vector3.UP, x.signed_angle_to(y, Vector3.UP))
    var offset := actual[hips] - basis_turn * reference[hips]
    for i in n:
        if actual[i].distance_to(offset + basis_turn * reference[i]) > 0.02:
            push_error("Rest pose mismatch at " + parsed.bones[i])
            return false
    _frames = frames
    _fps = parsed.fps
    _hips = hips
    _ids = ids
    _bind = bind
    _rest = actual
    _align = basis_turn
    _origin = offset
    _data = parsed
    _edits.clear()
    _turns.resize(n)
    _points.resize(n)
    pose_offsets.resize(parsed.poses.size())
    seek(0.0)
    return true

func set_pose_turn(pose: int, bone: String, turn: Quaternion) -> bool:
    if _data.is_empty() or pose < 0 or pose >= _data.poses.size() or not turn.is_normalized():
        return false
    var j: int = _data.bones.find(bone)
    if j < 0:
        return false
    _edits[pose*_ids.size()+j] = turn
    return true

func _point(frame: int, bone: int) -> Vector3:
    var i := (frame*_ids.size()+bone)*7
    var s: Array = _data.samples
    return _origin + _align * Vector3(s[i],s[i+1],s[i+2])

func _turn(frame: int, bone: int) -> Quaternion:
    var i := (frame*_ids.size()+bone)*7+3
    var s: Array = _data.samples
    return Quaternion(s[i],s[i+1],s[i+2],s[i+3]).normalized()

func _span(frame: float) -> Vector3:
    var a := 0
    while a+1 < _data.poses.size() and frame >= _data.poses[a+1]:
        a += 1
    var b := mini(a+1, _data.poses.size()-1)
    var t := 0.0 if a == b else smoothstep(_data.releases[a], _data.poses[b], frame)
    return Vector3(a,b,t)

func _warp(frame: float) -> Vector3:
    var span := _span(frame)
    var f := int(frame)
    var delta := _point(f,_hips).lerp(_point(mini(f+1,_frames-1),_hips),frame-f) - _point(0,_hips)
    delta.y = 0
    return delta*(travel-1) + pose_offsets[int(span.x)].lerp(pose_offsets[int(span.y)],span.z)

func _rotate_tree(joint: int, q: Quaternion) -> void:
    for i in range(joint,_ids.size()):
        var j := i
        while j > joint:
            j = int(_data.parents[j])
        if j == joint:
            _points[i] = _points[joint] + q*(_points[i]-_points[joint])
            _turns[i] = q*_turns[i]

func _contact(side: int, foot: int, frame: int) -> Vector3:
    var i := frame*4 + 2*side
    var weight: float = _data.pins[i+1]
    if weight <= 0:
        return _points[foot]
    var anchor := int(_data.pins[i])
    var goal := _point(anchor,foot) + _warp(anchor)
    if trace_floor and skeleton.is_inside_tree() and Engine.is_in_physics_frame():
        var p := skeleton.to_global(goal)
        var ray := PhysicsRayQueryParameters3D.create(p+Vector3.UP*.6, p-Vector3.UP*.6, floor_mask)
        var hit := skeleton.get_world_3d().direct_space_state.intersect_ray(ray)
        if not hit.is_empty():
            goal.y = skeleton.to_local(hit.position).y + _rest[foot].y
    goal.y += left_lift if side == 0 else right_lift
    return _points[foot].lerp(goal,weight)

func _plant(side: int, a: int, b: int, t: float) -> void:
    var h := int(_data.legs[side*3])
    var k := int(_data.legs[side*3+1])
    var f := int(_data.legs[side*3+2])
    var target := _contact(side,f,a).lerp(_contact(side,f,b),t)
    var upper := _points[k]-_points[h]
    var lower := _points[f]-_points[k]
    var offset := target-_points[h]
    var u := upper.length()
    var l := lower.length()
    if minf(minf(u,l),offset.length()) < .00001 or target.distance_to(_points[f]) < .00002:
        return
    var axis := offset.normalized()
    var pole := upper.slide(axis)
    if pole.length_squared() < 1e-10:
        pole = Vector3.FORWARD.slide(axis)
    var d := clampf(offset.length(),absf(u-l)+1e-6,u+l-1e-6)
    var along := (u*u + d*d - l*l)/(2*d)
    var bend := axis*along + pole.normalized()*sqrt(maxf(0,u*u-along*along))
    var foot := _turns[f]
    _rotate_tree(h,Quaternion(upper.normalized(),bend.normalized()))
    _rotate_tree(k,Quaternion((_points[f]-_points[k]).normalized(),(axis*d-bend).normalized()))
    _rotate_tree(f,foot*_turns[f].inverse())

func seek(time: float) -> void:
    if _data.is_empty() or not is_finite(time) or not is_instance_valid(skeleton) or pose_offsets.size() != _data.poses.size():
        return
    seconds = clampf(time,0,(_frames-1)/_fps)
    var frame := minf(seconds*_fps,_frames-1)
    var a := int(frame)
    var b := mini(a+1,_frames-1)
    var t := frame-a
    var delta := _warp(frame)
    for i in _ids.size():
        _points[i] = _point(a,i).lerp(_point(b,i),t) + delta
        _turns[i] = _align * _turn(a,i).slerp(_turn(b,i),t) * _align.inverse() * _bind[i]
    if not _edits.is_empty():
        var span := _span(frame)
        for i in _ids.size():
            var x: Quaternion = _edits.get(int(span.x)*_ids.size()+i,Quaternion.IDENTITY)
            var y: Quaternion = _edits.get(int(span.y)*_ids.size()+i,Quaternion.IDENTITY)
            if x != Quaternion.IDENTITY or y != Quaternion.IDENTITY:
                _rotate_tree(i,x.slerp(y,span.z))
    _plant(0,a,b,t)
    _plant(1,a,b,t)
    for i in _ids.size():
        skeleton.set_bone_global_pose(_ids[i],Transform3D(Basis(_turns[i]),_points[i]))

func _physics_process(delta: float) -> void:
    if not playing or _data.is_empty():
        return
    var next := seconds + delta*speed
    var end := (_frames-1)/_fps
    seek(fposmod(next,end) if loop and (next < 0 or next > end) else next)
