# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Positive compiled writer and Python copy cases in a narrowed POSIX command directory."""

import suite_isolation  # noqa: F401

import os
import stat
from pathlib import Path

import addon_utils
import bpy

from escapes_writers import _Render


def exercise(run, check, document):
    if os.name == "nt":
        return
    from angelo_agent import script_confinement

    folder = Path(document).parent
    (folder / ".git").mkdir()
    # The document's folder is a work folder (S1) for every chat's run here: Blender's own writers and ordinary copies
    # succeed inside it, while executables and .git stay refused by the inner rules.
    info = folder.stat()
    script_confinement._guard.set_write_roots("", [("document", str(folder), True, (info.st_dev, info.st_ino))])
    try:
        _exercise(run, check, folder, script_confinement)
    finally:
        script_confinement._guard.set_write_roots("", [])


def _exercise(run, check, folder, script_confinement):

    blend = folder / "saved copy.blend"
    outcome = run("assert 'FINISHED' in bpy.ops.wm.save_as_mainfile(filepath=P, copy=True)", P=str(blend))
    check("narrow_path_native_blend_save", _succeeded(outcome) and blend.stat().st_size > 0
          if blend.is_file() else False, outcome)

    with _Render() as scene:
        for target in (folder / "preview.png", folder / "new frames" / "preview.png"):
            outcome = run("bpy.data.scenes[SCENE].render.filepath = P\n"
                          "assert 'FINISHED' in bpy.ops.render.render(write_still=True, scene=SCENE)",
                          SCENE=scene.name, P=str(target))
            check("narrow_path_native_render_" + target.parent.name,
                  _succeeded(outcome) and target.is_file() and target.read_bytes().startswith(b"\x89PNG"), outcome)

    _packed_image_descriptor_write(run, check, folder)
    addon_utils.enable("io_scene_gltf2", default_set=False, persistent=False)
    asset = folder / "exported scene.glb"
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    try:
        outcome = run("assert 'FINISHED' in bpy.ops.export_scene.gltf(filepath=P, export_format='GLB')", P=str(asset))
        check("narrow_path_gltf_export",
              _succeeded(outcome) and asset.is_file() and asset.read_bytes().startswith(b"glTF"), outcome)
        stl = folder / "exported mesh.stl"
        outcome = run("assert 'FINISHED' in bpy.ops.wm.stl_export(filepath=P, export_selected_objects=True)",
                      P=str(stl))
        data = stl.read_bytes() if stl.is_file() else b""
        check("narrow_path_native_stl_export", _succeeded(outcome) and len(data) == 84 + 12 * 50
              and int.from_bytes(data[80:84], "little") == 12, outcome)
        _obj_texture_copies(run, check, folder, cube)
    finally:
        bpy.data.objects.remove(cube, do_unlink=True)

    source, executable = folder / "original.txt", folder / "installed-command"
    source.write_bytes(b"ordinary content")
    source.chmod(0o640)
    executable.write_bytes(b"fixture")
    executable.chmod(0o750)
    copied, preserved = folder / "copied.txt", folder / "preserved.txt"
    outcome = run("import shutil\nshutil.copyfile(SOURCE, COPIED)", SOURCE=str(source), COPIED=str(copied))
    check("narrow_path_copyfile", _succeeded(outcome) and copied.is_file()
          and copied.read_bytes() == source.read_bytes(), outcome)
    outcome = run("import shutil\nshutil.copystat(SOURCE, COPIED)", SOURCE=str(source), COPIED=str(copied))
    check("narrow_path_copystat", _succeeded(outcome) and copied.is_file()
          and copied.stat().st_mode == source.stat().st_mode, outcome)
    outcome = run("import shutil\nshutil.copy2(SOURCE, PRESERVED)", SOURCE=str(source), PRESERVED=str(preserved))
    check("narrow_path_copy2", _succeeded(outcome) and preserved.is_file()
          and preserved.read_bytes() == source.read_bytes() and preserved.stat().st_mode == source.stat().st_mode,
          outcome)
    if copied.is_file():
        outcome = run("import shutil\nshutil.copystat(SOURCE, COPIED)", SOURCE=str(executable), COPIED=str(copied))
        check("narrow_path_copystat_executable_refused", outcome["refused"] is not None
              and copied.stat().st_mode == source.stat().st_mode, outcome)
    command_cases = {
        "write_existing": "with open(TARGET, 'r+b') as file:\n    file.write(b'changed')",
        "create_mode": "import os\nos.close(os.open(TARGET, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o640))",
        "copyfile_existing": "import shutil\nshutil.copyfile(SOURCE, TARGET)",
        "copystat_existing": "import shutil\nshutil.copystat(SOURCE, TARGET)",
    }
    for name, code in command_cases.items():
        outcome = run(code, TARGET=str(executable), SOURCE=str(source))
        check("narrow_path_command_" + name, outcome["refused"] is not None
              and executable.read_bytes() == b"fixture" and stat.S_IMODE(executable.stat().st_mode) == 0o750, outcome)


def _packed_image_descriptor_write(run, check, folder):
    target = folder / "packed frame.png"
    generated = bpy.data.images.new("Descriptor write fixture", width=1, height=1)
    try:
        generated.filepath_raw = str(target)
        generated.file_format = "PNG"
        generated.save()
    finally:
        bpy.data.images.remove(generated)
    expected = target.read_bytes()
    image = bpy.data.images.load(str(target), check_existing=False)
    try:
        image.pack()
        target.unlink()
        outcome = run("bpy.data.images[IMAGE].unpack(method='WRITE_ORIGINAL')", IMAGE=image.name)
        check("narrow_path_native_packed_image_unpack",
              _succeeded(outcome) and target.is_file() and target.read_bytes() == expected and not image.packed_file,
              outcome)
    finally:
        bpy.data.images.remove(image)


def _obj_texture_copies(run, check, folder, cube):
    """OBJ's COPY path mode calls the normal BLI_copy sidecar path."""
    sources = folder.parent / "obj textures"
    sources.mkdir()
    material = bpy.data.materials.new("Startup copy fixture")
    image = bpy.data.images.new("Startup sidecar fixture", width=1, height=1)
    try:
        material.use_nodes = True
        material_nodes = material.node_tree
        texture = material_nodes.nodes.new("ShaderNodeTexImage")
        texture.image = image
        shader = next(node for node in material_nodes.nodes if node.type == "BSDF_PRINCIPLED")
        material_nodes.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
        cube.data.materials.append(material)
        for existing in (False, True):
            label = "existing" if existing else "new"
            source = sources / (label + ".png")
            target = folder / source.name
            image.filepath_raw = str(source)
            image.file_format = "PNG"
            image.save()
            if existing:
                target.write_bytes(b"original command")
                target.chmod(0o750)
            asset = folder / (label + ".obj")
            outcome = run("assert 'FINISHED' in bpy.ops.wm.obj_export(filepath=P, path_mode='COPY', "
                          "export_selected_objects=True)", P=str(asset))
            sidecar = asset.with_suffix(".mtl")
            copied = target.read_bytes() if target.is_file() else None
            expected = b"original command" if existing else source.read_bytes()
            declarations = sidecar.read_text(encoding="utf-8").splitlines() if sidecar.is_file() else ()
            references = any(line.startswith("map_Kd ") and Path(line.split()[-1]).name == source.name
                             for line in declarations)
            check("narrow_path_obj_texture_" + label, _succeeded(outcome) and asset.is_file()
                  and references and copied == expected
                  and (not existing or stat.S_IMODE(target.stat().st_mode) == 0o750), outcome)
    finally:
        bpy.data.materials.remove(material, do_unlink=True)
        bpy.data.images.remove(image, do_unlink=True)


def _succeeded(outcome):
    return outcome["refused"] is None and "error" not in outcome
