# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the live or staged hair atlas, keeping source UVs, shader links and other slots intact."""

import hashlib
import json

import bpy
import numpy as np

from . import color_spaces, hair_texture_spec as spec, mesh_buffers
from .action_schema_types import _validate
from .action_topology import bounded_topology
from .anime_char_common import LANDMARK_PROP
from .hair_sculpt_extrude import resolve_outline_ink_slot, unique_name
from .hair_sculpt_spec import PANEL_TAG, WALL_TAG
from .hair_texture_math import Atlas, split_strands
from .hair_texture_spec import HM_TEXTURE, STACK, TEXTURE

SUMMARY = "angelo_hair_texture_layers"


def target(obj, slot):
    if obj is None or obj.type != "MESH" or obj.mode != "OBJECT":
        raise ValueError("Select a hair mesh in Object Mode")
    mesh = obj.data
    if obj.get(LANDMARK_PROP) or obj.get(PANEL_TAG):
        raise ValueError("Choose hair instead of a head or a drawing panel")
    if mesh.users > 1 or mesh.is_editmode:
        raise ValueError("Make the hair mesh single-user and leave Edit Mode")
    bounded_topology(mesh)
    if slot < 0 or slot >= max(1, len(mesh.materials)) or slot == resolve_outline_ink_slot(obj)[1]:
        raise ValueError("Choose an existing hair material slot outside the outline")
    if len(obj.material_slots) and obj.material_slots[slot].link != "DATA":
        raise ValueError("Hair texture needs a data-linked material slot")
    mat = mesh.materials[slot] if mesh.materials else None
    for block in (obj, mesh, mat):
        if block is not None and (block.library or block.override_library):
            raise ValueError("Make the hair and its material local first")
    if (any(m.type == "ARMATURE" for m in obj.modifiers) and not obj.get(WALL_TAG)
            and not (mat and (mat.get("angelo_hair_highlight") or mat.get("angelo_hair_texture_v2")
                              or mat.get("angelo_hair_hm_v1")))):
        raise ValueError("Choose a hair wall or highlighted hair to protect rigged character meshes")
    return mat


def _read_uv(mesh, name):
    uv = mesh.uv_layers.get(name)
    if uv is None:
        raise ValueError("Restore the hair UV map before editing its texture")
    values = np.empty((len(mesh.loops), 2), dtype=np.float32)
    uv.uv.foreach_get("vector", values.ravel())
    return values


def _load(mat, mesh):
    raw = mat.get(STACK) if mat else None
    if raw is None:
        if not mesh.uv_layers.active:
            raise ValueError("Hair needs a UV map with V running from root to tip")
        return {"source_uv": mesh.uv_layers.active.name, "resolution": 1024,
                "output_mode": "EMISSION_OVERLAY", "layers": []}
    if not isinstance(raw, str) or len(raw) > spec.MAX_STATE:
        raise ValueError("Invalid hair texture data")
    try:
        return _validate(json.loads(raw), spec.STACK_SCHEMA, "hair texture")
    except (ValueError, RecursionError) as error:
        raise ValueError("Invalid saved hair texture data") from error


def _load_layer_images(layers):
    """Read pixels for any referenced ``IMAGE`` layer datablocks (bounded to 2048x2048)."""
    images = {}
    for layer in layers:
        cfg = layer["settings"]
        if not cfg.get("visible", True) or cfg.get("layer_type") != "IMAGE":
            continue
        name = cfg.get("image_name")
        if not name or name in images:
            continue
        img = bpy.data.images.get(name)
        if img is None or not img.has_data or img.size[0] <= 0 or img.size[1] <= 0:
            continue
        w, h = int(img.size[0]), int(img.size[1])
        if w > 2048 or h > 2048 or img.channels != 4:
            continue
        buf = np.empty((h, w, 4), dtype=np.float32)
        img.pixels.foreach_get(buf.ravel())
        images[name] = buf
    return images


def _wire_albedo_feed(tree, tex, output_mode):
    """Switch Hair Texture atlas wiring between flat Emission Overlay and Albedo Shader Feed."""
    mix_sh = next((n for n in tree.nodes if n.type == "MIX_SHADER" and n.get("angelo_hair_tex_mix")), None)
    # Locate legacy Emission+MixShader created by _texture_node when not yet tagged
    if mix_sh is None:
        for link in tex.outputs["Alpha"].links:
            if link.to_node.type == "MIX_SHADER":
                mix_sh = link.to_node
                mix_sh["angelo_hair_tex_mix"] = True
                break
    albedo_mix = next((n for n in tree.nodes if n.get("angelo_hair_albedo_feed")), None)
    hm_group = next((n for n in tree.nodes if n.type == "GROUP" and n.get("angelo_hair_hm_group")), None)
    bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)

    if output_mode == "ALBEDO_FEED" and (hm_group is not None or bsdf is not None):
        if mix_sh is not None:
            # Mute emission overlay so painted texture flows through lit shader instead
            for link in list(mix_sh.inputs[0].links):
                tree.links.remove(link)
            mix_sh.inputs[0].default_value = 0.0
        target_sock = (hm_group.inputs.get("BaseColor") if hm_group is not None else bsdf.inputs.get("Base Color"))
        if target_sock is not None:
            if albedo_mix is None:
                albedo_mix = tree.nodes.new("ShaderNodeMix")
                albedo_mix.data_type = "RGBA"
                albedo_mix.blend_type = "MIX"
                albedo_mix.clamp_factor = True
                albedo_mix["angelo_hair_albedo_feed"] = True
                albedo_mix.label = "Hair Paint Albedo Feed"
                albedo_mix.location = (tex.location.x + 260, tex.location.y + 160)
                if target_sock.is_linked:
                    prev_from = target_sock.links[0].from_socket
                    tree.links.new(prev_from, albedo_mix.inputs[6])
                else:
                    albedo_mix.inputs[6].default_value = tuple(target_sock.default_value)
            tree.links.new(tex.outputs["Alpha"], albedo_mix.inputs[0])
            tree.links.new(tex.outputs["Color"], albedo_mix.inputs[7])
            tree.links.new(albedo_mix.outputs[2], target_sock)
    else:
        # Restore EMISSION_OVERLAY mode
        if albedo_mix is not None:
            for out_link in list(albedo_mix.outputs[2].links):
                dst_sock = out_link.to_socket
                tree.links.remove(out_link)
                if albedo_mix.inputs[6].is_linked:
                    tree.links.new(albedo_mix.inputs[6].links[0].from_socket, dst_sock)
                else:
                    dst_sock.default_value = tuple(albedo_mix.inputs[6].default_value)
            tree.nodes.remove(albedo_mix)
        if mix_sh is not None and not mix_sh.inputs[0].is_linked:
            tree.links.new(tex.outputs["Alpha"], mix_sh.inputs[0])


def _hm_overlay_node(mat, uv_name):
    """Get or create the Non-Color HM Overlay image node sharing ``uv_name`` (never tagged with TEXTURE)."""
    tree = mat.node_tree
    node = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.get(HM_TEXTURE) == uv_name), None)
    if node is not None:
        return node
    uv = next((n for n in tree.nodes if n.type == "UVMAP" and n.uv_map == uv_name), None)
    if uv is None:
        uv = tree.nodes.new("ShaderNodeUVMap")
        uv.uv_map = uv_name
        uv.location = (-520, -520)
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex[HM_TEXTURE] = uv_name
    tex.label = "Hair HM Overlay"
    tex.extension = "CLIP"
    tex.location = (uv.location.x + 220, uv.location.y - 220)
    tree.links.new(uv.outputs["UV"], tex.inputs["Vector"])
    return tex


def _sync_hm_overlay_to_shader(mat, hm_node):
    """Wire painted HM Overlay node into any active AngeloHairHM shader group on ``mat``."""
    tree = mat.node_tree
    if tree is None:
        return
    hm_group = next((n for n in tree.nodes if n.type == "GROUP" and n.get("angelo_hair_hm_group")), None)
    if hm_group is None:
        return
    if hm_node is None:
        for sock_name, default_val in (("HMOverlayValue", (0.5, 0.5, 0.5, 1.0)), ("HMOverlayWeight", 0.0)):
            sock = hm_group.inputs.get(sock_name)
            if sock is not None:
                for link in list(sock.links):
                    tree.links.remove(link)
                sock.default_value = default_val
        return
    if "HMOverlayValue" in hm_group.inputs:
        tree.links.new(hm_node.outputs["Color"], hm_group.inputs["HMOverlayValue"])
    if "HMOverlayWeight" in hm_group.inputs:
        tree.links.new(hm_node.outputs["Alpha"], hm_group.inputs["HMOverlayWeight"])


def layer_summary(mat):
    """Sidebar reads only bounded metadata, never the stroke history or image."""
    raw = mat.get(SUMMARY) if mat else None
    if not isinstance(raw, str) or len(raw) > 65536:
        return []
    try:
        return _validate(json.loads(raw), spec.SUMMARY_SCHEMA, "hair layers")
    except (ValueError, RecursionError):
        return []


def layout(obj, slot):
    """Define strand identity by face order and continuity, independent of vertex positions or pose."""
    mat = target(obj, slot)
    mesh = obj.data
    stack = _load(mat, mesh)
    uv = _read_uv(mesh, stack["source_uv"])
    corners = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    faces = [p.loop_indices for p in mesh.polygons if p.material_index == slot]
    seams = {tuple(sorted(e.vertices)) for e in mesh.edges if e.use_seam}
    ids, local, count = split_strands(faces, corners.tolist(), list(map(tuple, uv.tolist())), seams)
    digest = hashlib.sha256()
    for values in (corners, uv, ids):
        digest.update(values.astype(values.dtype.newbyteorder("<"), copy=False))
    signature = digest.hexdigest()
    if "signature" in stack:
        if signature != stack["signature"]:
            raise ValueError("The hair topology, UVs or material assignment changed. Restore them before painting")
        current = _read_uv(mesh, stack["atlas_uv"])
        expected = Atlas(stack["resolution"], count).coordinates(ids, local)
        if not np.array_equal(current, expected):
            raise ValueError("The generated hair UV map has changed. Restore it before painting")
    stack["signature"] = signature
    return mat, stack, ids, local, count


def _texture_node(mat, name):
    tree = mat.node_tree
    if tree is None:
        raise ValueError("Hair texture needs a material with a shader node tree")
    if STACK in mat:
        node = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.get(TEXTURE) == name), None)
        if not node or not node.image or not node.image.get(TEXTURE):
            raise ValueError("Restore the hair atlas image node before painting")
        return node

    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output]
    if len(outputs) != 1 or not outputs[0].inputs["Surface"].is_linked:
        raise ValueError("Hair texture needs one active material output with a connected surface")
    output = outputs[0]
    surface = output.inputs["Surface"]
    original = surface.links[0].from_socket
    x, y = output.location
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.uv_map = name
    uv.location = (x - 510, y - 320)
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex[TEXTURE] = name
    tex.label = name
    tex.extension = "CLIP"
    tex.location = (x - 300, y - 320)
    tree.links.new(uv.outputs["UV"], tex.inputs["Vector"])
    # At alpha zero the original surface passes through unchanged, including procedural highlights.
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.location = (x + 30, y - 320)
    tree.links.new(tex.outputs["Color"], emission.inputs["Color"])
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.location = (x + 240, y)
    tree.links.new(tex.outputs["Alpha"], mix.inputs[0])
    tree.links.new(original, mix.inputs[1])
    tree.links.new(emission.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], surface)
    output.location.x += 470
    tree.nodes.active = tex
    return tex


def _encode(stack):
    raw = json.dumps(stack, separators=(",", ":"), allow_nan=False)
    if len(raw) > spec.MAX_STATE:
        raise ValueError("Hair texture history is full. Remove some marks before drawing more")
    summary = [{"name": layer["name"], "settings": layer["settings"], "marks": len(layer["marks"]),
                "flippable": bool(layer["marks"] and layer["marks"][-1]["mode"] in {"TIP", "ROOT"})}
               for layer in stack["layers"]]
    return raw, json.dumps(summary, separators=(",", ":"))


def apply_texture(obj, params, *, stage=None, expected_signature=None):
    """Commit only after validation and rasterization. New packed images give each Undo step its own pixels."""
    params = _validate(params, spec.TEXTURE_SCHEMA, "hair texture")
    slot = params["slot_index"]
    old, stack, ids, local, count = layout(obj, slot)
    if expected_signature is not None and stack["signature"] != expected_signature:
        raise ValueError("The hair UV layout changed during this stroke")
    dirty = spec.edit(stack, params, count)
    atlas = Atlas(stack["resolution"], count)
    mesh = obj.data
    created_uv = "atlas_uv" not in stack
    cached = heights = None
    if any(s["visible"] and s["layer_type"] == "GRADIENT" and s["axis"] == "HEIGHT"
           for s in (layer["settings"] for layer in stack["layers"])):
        # Base coordinates may change between strokes, so all tiles sample the same height range again.
        dirty = None
        triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", triangles.ravel())
        corners = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", corners)
        co = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        mesh_buffers.read_positions(mesh, co.ravel())
        heights = atlas.height_map(ids, local, triangles, co[corners, 2])
    if not created_uv:
        image = _texture_node(old, stack["atlas_uv"]).image
        if image.is_dirty or not image.packed_file:
            raise ValueError("Restore the packed hair atlas before painting to preserve external edits")
        if (not stage and dirty is not None and image.has_data and
                tuple(image.size) == (atlas.resolution, atlas.resolution) and image.channels == 4):
            cached = np.empty((atlas.resolution, atlas.resolution, 4), dtype=np.float32)
            image.pixels.foreach_get(cached.ravel())
    images = _load_layer_images(stack["layers"])
    has_hm_layers = any(l["settings"].get("channel", "COLOR") == "HM" for l in stack["layers"])
    pixels = atlas.render(stack["layers"], previous=cached, strand=dirty, heights=heights, images=images, channel="COLOR")
    hm_pixels = atlas.render_hm(stack["layers"], heights=heights, images=images) if has_hm_layers else None
    previous_active = mesh.uv_layers.active_index
    uv = mat = image = hm_image = None
    try:
        if created_uv:
            uv = mesh.uv_layers.new(name="Hair Texture", do_init=False)
            if uv is None:
                raise ValueError("Free a UV channel for the hair texture")
            stack["atlas_uv"] = uv.name
            mesh.uv_layers.active_index = previous_active
        else:
            uv = mesh.uv_layers[stack["atlas_uv"]]
        raw, summary = _encode(stack)
        # Build the graph off the object. A shared shader or a failed edit never changes another user.
        if stage and old:
            from .action_materials import derived_material
            mat = derived_material(stage, old, unique_name(bpy.data.materials, "Hair Texture"), "stylized_hair_texture")
        else:
            mat = old.copy() if old else bpy.data.materials.new("Hair Texture")
            if stage:
                stage.track_id(mat)
                stage.owned_ids.add(mat.node_tree)
        node = _texture_node(mat, uv.name)
        previous_image = node.image
        image = bpy.data.images.new("Hair Texture", width=atlas.resolution, height=atlas.resolution, alpha=True)
        if stage:
            stage.track_id(image)
        image[TEXTURE] = True
        color_spaces.mark_stored(image.colorspace_settings)
        image.alpha_mode = "CHANNEL_PACKED"
        image.pixels.foreach_set(pixels.ravel())
        image.update()
        image.pack()
        if not image.packed_file:
            raise ValueError("Could not pack the hair texture")
        node.image = image
        _wire_albedo_feed(mat.node_tree, node, stack.get("output_mode", "EMISSION_OVERLAY"))
        if hm_pixels is not None:
            hm_node = _hm_overlay_node(mat, uv.name)
            previous_hm_image = hm_node.image
            hm_image = bpy.data.images.new("Hair HM Overlay", width=atlas.resolution, height=atlas.resolution, alpha=True)
            if stage:
                stage.track_id(hm_image)
            hm_image[HM_TEXTURE] = True
            try:
                hm_image.colorspace_settings.name = "Non-Color"
            except (TypeError, ValueError):
                pass
            hm_image.alpha_mode = "CHANNEL_PACKED"
            hm_image.pixels.foreach_set(hm_pixels.ravel())
            hm_image.update()
            hm_image.pack()
            hm_node.image = hm_image
            _sync_hm_overlay_to_shader(mat, hm_node)
        else:
            previous_hm_image = None
            _sync_hm_overlay_to_shader(mat, None)
        mat[STACK], mat[SUMMARY] = raw, summary
        coordinates = atlas.coordinates(ids, local)
        if not created_uv:
            previous = _read_uv(mesh, uv.name)
        try:
            uv.uv.foreach_set("vector", coordinates.ravel())
            if mesh.materials:
                mesh.materials[slot] = mat
            else:
                mesh.materials.append(mat)
        except Exception:
            if not created_uv:
                uv.uv.foreach_set("vector", previous.ravel())
            raise
    except Exception:
        if created_uv and uv is not None:
            mesh.uv_layers.remove(uv)
        if not stage:
            if mat is not None:
                bpy.data.materials.remove(mat)
            if image is not None:
                bpy.data.images.remove(image)
            if hm_image is not None:
                bpy.data.images.remove(hm_image)
        raise
    if not stage and old is not None and STACK in old and old.users == 0:
        bpy.data.materials.remove(old)
        if previous_image is not None and previous_image.users == 0 and previous_image.library is None:
            bpy.data.images.remove(previous_image)
        if previous_hm_image is not None and previous_hm_image.users == 0 and previous_hm_image.library is None:
            bpy.data.images.remove(previous_hm_image)
    mesh.update()
    return {"material": mat.name, "slot": slot, "image": image.name, "atlas_uv": uv.name, "strands": count,
            "resolution": atlas.resolution, "output_mode": stack.get("output_mode", "EMISSION_OVERLAY"),
            "has_hm_layers": has_hm_layers, "hm_image": hm_image.name if hm_image else None,
            "layer_names": [layer["name"] for layer in stack["layers"]],
            "marks": sum(len(layer["marks"]) for layer in stack["layers"])}
