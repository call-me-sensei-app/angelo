# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""FBX texture choices on generated materials and local pictures."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import base64
import ctypes
import json
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import addon_utils
import bpy
from host_test_policy import environment_skip

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-fbx-textures-qa"))
REFERENCE_PROPERTY = "angelo_fbx_texture_reference"
POLICIES = ("ALL", "FOLDER", "EMBEDDED", "REFERENCES")
FORMATS = ("binary-7400", "binary-7500", "ascii-7400", "ascii-6100")


@dataclass(frozen=True)
class Picture:
    label: str
    relative: str
    absolute: str
    file: Path
    folder_texture: bool
    embedded: bool = False

    @property
    def basename(self):
        return (self.relative or self.absolute).rpartition("/")[2]


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)


def write_picture(path, dimensions):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = bpy.data.images.new(path.name, *dimensions, alpha=False)
    image.filepath_raw = str(path)
    image.file_format = "PNG"
    image.save()
    bpy.data.images.remove(image)


def export_binary(path, version, picture, socket="Metallic"):
    from io_scene_fbx import export_fbx_bin

    bpy.ops.mesh.primitive_plane_add()
    image = bpy.data.images.load(str(picture.file), check_existing=False)
    if picture.embedded:
        image.pack()
    material = bpy.data.materials.new("Canvas")
    texture = material.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    shader = material.node_tree.nodes["Principled BSDF"]
    material.node_tree.links.new(texture.outputs["Color"], shader.inputs[socket])
    bpy.context.object.data.materials.append(material)
    # The exporter writes the model, material, texture and media. Set the two
    # authored file names independently of its automatic path mode.
    names = picture.absolute, picture.relative
    with (mock.patch.object(export_fbx_bin, "FBX_VERSION", version),
          mock.patch.object(export_fbx_bin, "_gen_vid_path", return_value=names)):
        assert bpy.ops.export_scene.fbx(filepath=str(path), path_mode="COPY", embed_textures=picture.embedded,
                                        bake_anim=False) == {"FINISHED"}


def write_ascii(path, version, picture, channel="DiffuseColor"):
    legacy = version == 6100
    version_label = "6.1.0" if legacy else "7.4.0"
    fields = "Properties60" if legacy else "Properties70"
    diffuse = ('Property: "DiffuseColor", "Color", "A",0.8,0.8,0.8' if legacy else
               'P: "DiffuseColor", "Color", "", "A",0.8,0.8,0.8')
    model, material, texture, video = (
        ('"Model::Canvas"', '"Material::Ink"', '"Texture::Ink"', '"Video::Ink"') if legacy else (1, 2, 3, 4)
    )
    identifiers = "" if legacy else "Model::Canvas"
    model_header = f'{model}, "Mesh"' if legacy else f'{model}, "{identifiers}", "Mesh"'
    material_header = f'{material}, ""' if legacy else f'{material}, "Material::Ink", ""'
    texture_header = f'{texture}, ""' if legacy else f'{texture}, "Texture::Ink", ""'
    video_header = f'{video}, "Clip"' if legacy else f'{video}, "Video::Ink", "Clip"'
    layer = '''
        LayerElementMaterial: 0 {
            Version: 101
            MappingInformationType: "AllSame"
            ReferenceInformationType: "IndexToDirect"
            Materials: 0
        }
        Layer: 0 {
            LayerElement: {
                Type: "LayerElementMaterial"
                TypedIndex: 0
            }
        }'''
    vertices = "0,0,0, 1,0,0, 0,1,0"
    indices = "0,1,-3"
    if legacy:
        meshes = f"""Model: {model_header} {{
            Version: 232
            Vertices: {vertices}
            PolygonVertexIndex: {indices}
            {layer}
        }}"""
        root, connect, geometry = '"Model::Scene"', "Connect", ""
    else:
        meshes = f"""Model: {model_header} {{ Version: 232 }}
        Geometry: 5, "Geometry::Canvas", "Mesh" {{
            Vertices: *9 {{ a: {vertices} }}
            PolygonVertexIndex: *3 {{ a: {indices} }}
            {layer.replace("Materials: 0", "Materials: *1 { a: 0 }")}
        }}"""
        root, connect, geometry = 0, "C", f'C: "OO",5,{model}'
    content = ""
    if picture.embedded:
        encoded = base64.b64encode(picture.file.read_bytes()).decode("ascii")
        content = f'Content: ,\n            "{encoded}"'
    path.write_text(f'''; FBX {version_label} project file
FBXHeaderExtension: {{
    FBXHeaderVersion: 1003
    FBXVersion: {version}
}}
Objects: {{
    {meshes}
    Material: {material_header} {{
        ShadingModel: "phong"
        {fields}: {{
            {diffuse}
        }}
    }}
    Texture: {texture_header} {{
        Type: "TextureVideoClip"
        FileName: "{picture.absolute}"
        RelativeFilename: "{picture.relative}"
    }}
    Video: {video_header} {{
        Type: "Clip"
        Filename: "{picture.absolute}"
        RelativeFilename: "{picture.relative}"
        {content}
    }}
}}
Connections: {{
    {geometry}
    {connect}: "OO",{model},{root}
    {connect}: "OO",{material},{model}
    {connect}: "OP",{texture},{material},"{channel}"
    {connect}: "OO",{video},{texture}
}}
''', encoding="utf-8")


def import_operator(importer):
    return bpy.ops.wm.fbx_import if importer == "NATIVE" else bpy.ops.import_scene.fbx


def import_picture(importer, policy, path, picture, format_name, *, search=False):
    fresh()
    operator = import_operator(importer)
    props = operator.get_rna_type().properties
    assert props["angelo_texture_access"].is_hidden and props["angelo_texture_access"].is_skip_save
    assert props["angelo_texture_root"].is_hidden and props["angelo_texture_root"].is_skip_save
    options = {"use_image_search": search} if importer == "PYTHON" else {}
    if importer == "PYTHON" and format_name.startswith("ascii"):
        try:
            operator(filepath=str(path), angelo_texture_access=policy, **options)
        except RuntimeError as exc:
            assert "ASCII FBX files are not supported" in str(exc)
        else:
            raise AssertionError("Expected the Python importer's ASCII format report")
        assert not bpy.data.images
        return

    live = bpy.data.images.load(str(picture.file), check_existing=False) if policy != "ALL" else None
    if live:
        live.colorspace_settings.name = "sRGB"
    existing = {image.session_uid for image in bpy.data.images}
    assert operator(filepath=str(path), angelo_texture_access=policy, **options) == {"FINISHED"}
    assert any(obj.type == "MESH" for obj in bpy.context.scene.objects)
    images = [image for image in bpy.data.images if image.session_uid not in existing]
    nodes = [node for material in bpy.data.materials if material.node_tree
             for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image]
    empty_slots = [node for material in bpy.data.materials if material.node_tree
                   for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and not node.image]
    if live:
        assert live.colorspace_settings.name == "sRGB" and not live.packed_file
    if not picture.embedded and policy == "EMBEDDED":
        assert not images and not nodes and not empty_slots
        return
    if not picture.embedded and policy == "FOLDER" and not picture.folder_texture:
        # Left out, its slot kept as an empty image node (what the standard import leaves for a missing file).
        assert not images and not nodes and empty_slots
        assert all(node.outputs["Color"].is_linked and not node.outputs["Alpha"].is_linked for node in empty_slots)
        return
    assert images and nodes and all(node.image in images for node in nodes)
    if picture.embedded or policy == "FOLDER":
        assert all(image.packed_file and bytes(image.packed_file.data) == picture.file.read_bytes()
                   for image in images)
        if policy != "ALL":
            assert all(image.source == "FILE" and not image.filepath for image in images)
    elif policy == "REFERENCES":
        assert all(image.source == "GENERATED" and not image.packed_file and not image.filepath
                   and image.get(REFERENCE_PROPERTY) == picture.basename for image in images)
    else:
        assert all(not image.packed_file and image.source == "FILE"
                   and Path(bpy.path.abspath(image.filepath)).resolve() == picture.file.resolve() for image in images)


def run_matrix(work, checks, skips):
    folder = work / "import"
    (work / "nearby").mkdir()
    pictures = (
        Picture("same_folder", "pigment.png", "", folder / "pigment.png", True),
        Picture("subfolder", "maps/weave.png", "", folder / "maps" / "weave.png", True),
        Picture("absolute_in_folder", "", (folder / "oak.png").as_posix(), folder / "oak.png", True),
        Picture("absolute", "", (work / "photos" / "velvet.png").as_posix(),
                work / "photos" / "velvet.png", False),
        Picture("parent_folder", "../photos/linen.png", "", work / "photos" / "linen.png", False),
        Picture("folder_round_trip", "../nearby/../import/twill.png", "", folder / "twill.png", False),
        Picture("embedded", "packed.png", "", work / "packed.png", False, embedded=True),
    )
    fresh()
    for index, picture in enumerate(pictures):
        write_picture(picture.file, (2 + index, 3 + index))
    for label, name, destination in (
        ("file_link", "sample.png", work / "photos" / "velvet.png"),
        ("local_file_link", "swatch.png", folder / "pigment.png"),
        ("folder_link", "album", work / "photos"),
    ):
        link = folder / name
        directory = destination.is_dir()
        try:
            link.symlink_to(destination, target_is_directory=directory)
        except (OSError, NotImplementedError) as exc:
            skips[label] = "This filesystem cannot create the fixture link (%s)" % type(exc).__name__
        else:
            file = link / "velvet.png" if directory else link
            pictures += (Picture(label, file.relative_to(folder).as_posix(), "", file, False),)

    for format_name in FORMATS:
        kind, version = format_name.split("-")
        for picture in pictures:
            fresh()
            path = folder / f"{format_name}-{picture.label}.fbx"
            if kind == "binary":
                export_binary(path, int(version), picture)
            else:
                write_ascii(path, int(version), picture)
            for importer in ("NATIVE", "PYTHON"):
                for policy in POLICIES:
                    import_picture(importer, policy, path, picture, format_name)
                    checks[f"{format_name}:{picture.label}:{importer}:{policy}"] = True


def empty_native_slots(work, checks):
    folder = work / "paper-maps"
    source = folder / "original.png"
    fresh()
    write_picture(source, (5, 7))
    picture = Picture("paint", "paints/absent.png", "", source, False)
    for socket in ("Base Color", "Normal"):
        fresh()
        path = folder / f"{socket}.fbx"
        if socket == "Base Color":
            export_binary(path, 7500, picture, socket=socket)
        else:
            write_ascii(path, 7400, picture, channel="NormalMap")
        fresh()
        assert bpy.ops.wm.fbx_import(filepath=str(path), angelo_texture_access="FOLDER") == {"FINISHED"}
        assert not bpy.data.images
        graph, = (material.node_tree for material in bpy.data.materials if material.node_tree)
        texture, = (node for node in graph.nodes if node.type == "TEX_IMAGE")
        assert texture.image is None and not texture.outputs["Alpha"].is_linked
        shader, = (node for node in graph.nodes if node.type == "BSDF_PRINCIPLED")
        link, = (link for link in graph.links if link.to_node == shader and link.to_socket.name == socket)
        if socket == "Normal":
            assert link.from_node.type == "NORMAL_MAP"
            color, = (link for link in graph.links if link.from_node == texture)
            assert color.to_node == link.from_node and color.to_socket.name == "Color"
        else:
            assert link.from_node == texture and not shader.inputs["Alpha"].is_linked
        checks[f"empty_slot:{socket}"] = True


def foreign_author_paths(work, checks):
    folder = work / "texture-copies"

    def foreign(name):
        if os.name == "nt":
            return f"/author/drafts/maps/{name}"
        return rf"R:\author\drafts\maps\{name}"

    cases = (
        ("foreign_absolute", foreign("chalk.png"), "chalk.png", True),
        ("unc", r"\\artist.invalid\archive\drafts\ink.png", "ink.png", True),
        ("subfolder_only", foreign("lace.png"), "maps/lace.png", False),
        ("parent_step", foreign("../wash.png"), "wash.png", False),
        ("unc_share_root", "//artist.invalid/swatch.png", "swatch.png", False),
        # Held out (the R3 Windows red): a full UNC path spelled with forward slashes is found beside the FBX like the
        # backslash one; a device-prefixed share root names no file either.
        ("unc_full_forward", "//artist.invalid/share/sketch.png", "sketch.png", True),
        ("unc_device_share_root", "//?/UNC/artist.invalid/stamp.png", "stamp.png", False),
    )
    if os.name != "nt":
        cases += (("reserved_basename", foreign("NUL.png"), "NUL.png", False),)
    for label, reference, local, expected in cases:
        fresh()
        source = folder / local
        write_picture(source, (4, 6))
        picture = Picture(label, "", reference, source, expected)
        path = folder / f"{label}.fbx"
        export_binary(path, 7500, picture)
        for importer in ("NATIVE", "PYTHON"):
            import_picture(importer, "FOLDER", path, picture, "binary-7500", search=True)
            checks[f"beside_fbx:{label}:{importer}"] = True


def export_binary_nodes(path, source, texture_names, video_names, document_url=None):
    """A binary FBX whose Texture and Video nodes carry different authored names ((absolute, relative) each), as other
    applications write them; ``document_url`` replaces the exporter's "/foobar.fbx" (same byte length)."""
    import inspect
    from io_scene_fbx import export_fbx_bin

    bpy.ops.mesh.primitive_plane_add()
    image = bpy.data.images.load(str(source), check_existing=False)
    material = bpy.data.materials.new("Canvas")
    texture = material.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    shader = material.node_tree.nodes["Principled BSDF"]
    material.node_tree.links.new(texture.outputs["Color"], shader.inputs["Metallic"])
    bpy.context.object.data.materials.append(material)

    def names(_img, _scene_data):
        return texture_names if inspect.stack()[1].function == "fbx_data_texture_file_elements" else video_names
    with (mock.patch.object(export_fbx_bin, "FBX_VERSION", 7500),
          mock.patch.object(export_fbx_bin, "_gen_vid_path", side_effect=names)):
        assert bpy.ops.export_scene.fbx(filepath=str(path), path_mode="COPY", bake_anim=False) == {"FINISHED"}
    if document_url is not None:
        data = path.read_bytes()
        assert len(document_url) == len(b"/foobar.fbx") and data.count(b"/foobar.fbx") >= 1
        path.write_bytes(data.replace(b"/foobar.fbx", document_url))


def written_references(work, checks):
    """Both importers read a reference only as the file wrote it, on every platform (R3 Windows red, review r1):
    - a Texture with no names takes its Video's written relative, then absolute name (REFERENCES records it);
    - a UNC share root written in a Video's relative name names no file;
    - with no name written anywhere, the node's own name ("metallic_texture") is never looked up beside the FBX;
    - an empty relative name is never made up from the absolute one and DocumentUrl: with DocumentUrl
      "//ab/xx.fbx" ufbx would derive "swatch.png" from the share root "//ab/swatch.png" and find the decoy."""
    folder = work / "written-references"
    source = folder / "picture.png"
    write_picture(source, (4, 6))
    write_picture(folder / "ink.png", (4, 6))
    write_picture(folder / "swatch.png", (4, 6))   # The decoy a made-up name would find.
    write_picture(folder / "metallic_texture", (4, 6))   # A file named like the texture node the exporter writes.
    cases = (
        # label, texture (absolute, relative), video (absolute, relative), DocumentUrl, REFERENCES name, FOLDER image
        ("video_absolute", ("", ""), ("/artist/ink.png", ""), None, "ink.png", "ink.png"),
        ("video_relative_share_root", ("", ""), ("", "//artist.invalid/swatch.png"), None, None, None),
        ("no_reference", ("", ""), ("", ""), None, None, None),
        ("derived_share_root", ("//ab/swatch.png", ""), ("//ab/swatch.png", ""), b"//ab/xx.fbx", None, None),
    )
    for label, texture_names, video_names, document_url, recorded, found in cases:
        fresh()
        path = folder / f"{label}.fbx"
        export_binary_nodes(path, source, texture_names, video_names, document_url)
        for importer in ("NATIVE", "PYTHON"):
            for policy in ("REFERENCES", "FOLDER"):
                fresh()
                options = {"use_image_search": True} if importer == "PYTHON" else {}
                assert import_operator(importer)(filepath=str(path), angelo_texture_access=policy,
                                                 **options) == {"FINISHED"}
                if policy == "REFERENCES":
                    got = [image.get("angelo_fbx_texture_reference") for image in bpy.data.images]
                    assert got == ([] if recorded is None else [recorded]), (label, importer, policy, got)
                else:
                    got = [image.name for image in bpy.data.images]
                    assert got == ([] if found is None else [found]), (label, importer, policy, got)
                checks[f"written_reference:{label}:{importer}:{policy}"] = True


def held_video_absolute_retry(work, checks, skips):
    """A Video's absolute-filename beside-the-FBX retry through an identity-held TextureFolder (B3 + written-paths):
    - matching folder identity loads an ordinary file beside the checked base folder (even from a held FBX copy);
    - a beside-the-FBX symlink escaping the held folder is refused (no image loaded);
    - a beside-the-FBX hard link is refused (no image loaded);
    - a mismatched folder identity refuses the whole import without changing the scene."""
    from angelo_agent import fbx_textures
    folder = work / "held-video-retry"
    outside = work / "held-video-outside"
    copy_dir = work / "held-video-copy"
    folder.mkdir(parents=True)
    outside.mkdir(parents=True)
    copy_dir.mkdir(parents=True)
    source = folder / "picture.png"
    ink = folder / "ink.png"
    secret = outside / "secret.png"
    write_picture(source, (4, 6))
    write_picture(ink, (5, 7))
    write_picture(secret, (3, 3))
    ink_bytes = ink.read_bytes()
    identity = fbx_textures._identity_text(os.stat(folder))
    if identity is None:
        skips["held_video_absolute_retry"] = environment_skip("The filesystem cannot number the fixture folder")
        return
    video_abs = r"R:\artist\ink.png" if os.name == "nt" else "/artist/ink.png"
    fresh()
    fbx_path = folder / "video_abs.fbx"
    export_binary_nodes(fbx_path, source, ("", ""), (video_abs, ""))
    copy_path = copy_dir / "video_abs.fbx"
    copy_path.write_bytes(fbx_path.read_bytes())

    def call_held(importer, expected_identity):
        options = {
            "filepath": str(copy_path),
            "angelo_texture_access": "FOLDER",
            "angelo_texture_root": str(folder),
            "angelo_texture_base": str(folder),
            "angelo_texture_root_identity": expected_identity,
        }
        if importer == "PYTHON":
            options["use_image_search"] = True
        return import_operator(importer)(**options)

    for importer in ("NATIVE", "PYTHON"):
        fresh()
        assert call_held(importer, identity) == {"FINISHED"}
        images = list(bpy.data.images)
        assert len(images) == 1 and images[0].name == "ink.png", images
        assert images[0].packed_file and bytes(images[0].packed_file.data) == ink_bytes
        assert not images[0].filepath
        checks[f"held_video_abs_retry:ordinary:{importer}"] = True

    ink.unlink()
    try:
        ink.symlink_to(secret)
    except (OSError, NotImplementedError) as exc:
        skips["held_video_abs_retry_symlink"] = "This filesystem cannot create the fixture link (%s)" % type(exc).__name__
    else:
        for importer in ("NATIVE", "PYTHON"):
            fresh()
            assert call_held(importer, identity) == {"FINISHED"}
            assert not bpy.data.images, [img.name for img in bpy.data.images]
            checks[f"held_video_abs_retry:symlink_refused:{importer}"] = True
        ink.unlink()

    maps_link = folder / "maps"
    try:
        maps_link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        skips["held_video_abs_retry_dir_symlink"] = (
            "This filesystem cannot create the fixture link (%s)" % type(exc).__name__
        )
    else:
        sub_abs = r"R:\artist\maps\secret.png" if os.name == "nt" else "/artist/maps/secret.png"
        fresh()
        sub_fbx = folder / "video_abs_sub.fbx"
        export_binary_nodes(sub_fbx, source, ("", ""), (sub_abs, ""))
        sub_copy = copy_dir / "video_abs_sub.fbx"
        sub_copy.write_bytes(sub_fbx.read_bytes())
        for importer in ("NATIVE", "PYTHON"):
            fresh()
            opts = {
                "filepath": str(sub_copy),
                "angelo_texture_access": "FOLDER",
                "angelo_texture_root": str(folder),
                "angelo_texture_base": str(folder),
                "angelo_texture_root_identity": identity,
            }
            if importer == "PYTHON":
                opts["use_image_search"] = True
            assert import_operator(importer)(**opts) == {"FINISHED"}
            assert not bpy.data.images, [img.name for img in bpy.data.images]
            checks[f"held_video_abs_retry:dir_symlink_refused:{importer}"] = True
        maps_link.unlink()

    try:
        os.link(secret, ink)
    except (OSError, NotImplementedError) as exc:
        skips["held_video_abs_retry_hardlink"] = "This filesystem cannot create the fixture hard link (%s)" % type(exc).__name__
    else:
        for importer in ("NATIVE", "PYTHON"):
            fresh()
            assert call_held(importer, identity) == {"FINISHED"}
            assert not bpy.data.images, [img.name for img in bpy.data.images]
            checks[f"held_video_abs_retry:hardlink_refused:{importer}"] = True
        ink.unlink()

    ink.write_bytes(ink_bytes)
    for importer in ("NATIVE", "PYTHON"):
        fresh()
        try:
            result = call_held(importer, "1:2:3")
        except RuntimeError as error:
            assert "texture folder changed since Angelo checked it" in str(error), str(error)
        else:
            assert "CANCELLED" in result, result
        assert not bpy.data.objects and not bpy.data.images
        checks[f"held_video_abs_retry:identity_mismatch:{importer}"] = True


def anonymous_embedded_media(work, checks):
    """Embedded media no reference names stay each node's own (review r2 MUST): two Video nodes with identical bytes,
    different names and no file name give two images, never one shared through an empty name."""
    from types import SimpleNamespace
    from io_scene_fbx import data_types, import_fbx
    from io_scene_fbx.parse_fbx import FBXElem
    source = work / "anonymous-media" / "picture.png"
    write_picture(source, (4, 6))
    payload = source.read_bytes()

    def video(uuid, name):
        content = FBXElem(b"Content", [payload], bytearray([data_types.BYTES]), [])
        return FBXElem(b"Video", [uuid, name.encode() + b"\x00\x01Video", b"Clip"],
                       bytearray([data_types.INT64, data_types.STRING, data_types.STRING]), [content])
    fresh()
    settings = SimpleNamespace(image_cache={}, use_custom_props=False, report=lambda *_args: None)
    first = import_fbx._read_scoped_texture_image(video(1, "Ink"), settings, "EMBEDDED", None)
    second = import_fbx._read_scoped_texture_image(video(2, "Wash"), settings, "EMBEDDED", None)
    again = import_fbx._read_scoped_texture_image(video(1, "Ink"), settings, "EMBEDDED", None)
    assert first is not None and second is not None and first is not second, (first, second)
    assert again is first and {first.name, second.name} == {"Ink", "Wash"}, (first.name, second.name)
    checks["anonymous_embedded_media_kept_apart"] = True


def unc_references(work, checks):
    """REFERENCES records the file name a reference names, as Python's ntpath.basename reads it, in both importers,
    on every platform: a UNC share root (either slash, or after a device prefix) names no file; a full UNC path names
    its last component. The reference is read as the file wrote it (an empty relative filename stays empty)."""
    folder = work / "unc-references"
    cases = (
        ("root_forward", "//artist.invalid/swatch.png", None),
        ("root_backslash", r"\\artist.invalid\swatch.png", None),
        ("root_device", "//?/UNC/artist.invalid/swatch.png", None),
        ("full_forward", "//artist.invalid/share/sketch.png", "sketch.png"),
        ("full_backslash", r"\\artist.invalid\share\sketch.png", "sketch.png"),
    )
    for label, reference, expected in cases:
        fresh()
        source = folder / "picture.png"
        write_picture(source, (4, 6))
        path = folder / f"{label}.fbx"
        export_binary(path, 7500, Picture(label, "", reference, source, False))
        for importer in ("NATIVE", "PYTHON"):
            fresh()
            assert import_operator(importer)(filepath=str(path), angelo_texture_access="REFERENCES") == {"FINISHED"}
            names = [image.get("angelo_fbx_texture_reference") for image in bpy.data.images]
            assert names == ([] if expected is None else [expected]), (label, importer, names)
            checks[f"unc_reference:{label}:{importer}"] = True


def python_mount_identity(work, checks, skips):
    if os.name != "posix":
        skips["descriptor_mount_identity"] = environment_skip("The descriptor identity fixture requires POSIX")
        return
    from angelo_agent import fbx_textures

    folder = work / "mount-identities"
    nested = folder / "pieces" / "rim"
    nested.mkdir(parents=True)
    regular, leaf, below = folder / "stencil.png", folder / "trim.png", nested / "seam.png"
    for entry in (regular, leaf, below):
        entry.write_bytes(b"fixture")
    other_mount = {leaf.stat().st_ino, nested.stat().st_ino}

    def mount_id(descriptor):
        return 2 if os.fstat(descriptor).st_ino in other_mount else 1

    # Exercise both component checks even on a host without permission to create mounts.
    with mock.patch.object(fbx_textures, "_mount_identity", mount_id, create=True):
        with fbx_textures.TextureFolder(folder, None, recursive=True).held() as reader:
            assert reader.read(regular.name) == (regular.name, b"fixture")
            assert reader.read(leaf.name) is None
            assert reader.read(below.relative_to(folder).as_posix()) is None
    checks["descriptor_mount_identity"] = True


@contextmanager
def fixture_mount(label, attach, detach, skips):
    try:
        subprocess.run(attach, check=True, capture_output=True, timeout=30)
    except (OSError, subprocess.CalledProcessError):
        skips[label] = environment_skip("The host could not mount the temporary test volume")
        yield False
        return
    except subprocess.TimeoutExpired:
        subprocess.run(detach, capture_output=True, timeout=30)
        raise
    try:
        yield True
    finally:
        subprocess.run(detach, check=True, capture_output=True, timeout=30)


def mounted_folder_textures(work, checks, skips):
    folder = work / "picture-mounts"
    mountpoint = folder / "collection" / "frames"
    mountpoint.mkdir(parents=True)
    source = folder / "originals" / "weave.png"
    fresh()
    write_picture(source, (3, 7))

    def verify(label, entry, *, same_device, search=False):
        assert (entry.stat().st_dev == folder.stat().st_dev) == same_device
        assert entry.read_bytes() == source.read_bytes()
        fresh()
        path = folder / f"{label}.fbx"
        picture = Picture(label, entry.relative_to(folder).as_posix(), "", source, False)
        export_binary(path, 7500, picture)
        for importer in ("NATIVE", "PYTHON"):
            import_picture(importer, "FOLDER", path, picture, "binary-7500")
            checks[f"{label}:{importer}"] = True
        if search:
            import_picture("PYTHON", "FOLDER", path, picture, "binary-7500", search=True)
            checks[f"{label}:PYTHON:recursive"] = True

    if sys.platform == "linux":
        file_mount = folder / "collection" / "panel.png"
        file_mount.touch()
        # Both sides of each bind mount belong to this fixture's admitted folder.
        for label, original, target, entry in (
            ("bind_directory", source.parent, mountpoint, mountpoint / source.name),
            ("bind_file", source, file_mount, file_mount),
        ):
            with fixture_mount(label, ["mount", "--bind", original, target], ["umount", target], skips) as mounted:
                if mounted:
                    verify(label, entry, same_device=True, search=target == file_mount)
        attach = ["mount", "-t", "tmpfs", "-o", "size=4m", "tmpfs", mountpoint]
        detach = ["umount", mountpoint]
    else:
        skips["bind_directory"] = skips["bind_file"] = environment_skip("Bind mount fixtures require Linux")
        if sys.platform != "darwin":
            skips["different_device"] = environment_skip("The volume mount fixture requires macOS or Linux")
            return
        image = work / "pictures.dmg"
        create = ["hdiutil", "create", "-quiet", "-size", "64m", "-fs", "HFS+", "-volname", "Pictures",
                  "-layout", "GPTSPUD", image]
        try:
            subprocess.run(create, check=True, capture_output=True, timeout=30)
        except (OSError, subprocess.CalledProcessError):
            skips["different_device"] = environment_skip("The host could not create the temporary disk image")
            return
        attach = ["hdiutil", "attach", "-quiet", "-nobrowse", "-noverify", "-noautoopen", "-mountpoint", mountpoint,
                  image]
        detach = ["hdiutil", "detach", "-quiet", mountpoint]

    with fixture_mount("different_device", attach, detach, skips) as mounted:
        if mounted:
            entry = mountpoint / "insert.png"
            entry.write_bytes(source.read_bytes())
            verify("different_device", entry, same_device=False, search=True)

            fresh()
            path = mountpoint / "insert.fbx"
            picture = Picture("mounted_root", entry.name, "", entry, True)
            export_binary(path, 7500, picture)
            for importer in ("NATIVE", "PYTHON"):
                import_picture(importer, "FOLDER", path, picture, "binary-7500")
                checks[f"selected_volume:{importer}"] = True


def python_folder_search(work, checks, skips):
    fresh()
    folder = work / "search"
    local = folder / "details" / "slate.png"
    nearby = work / "photos" / "fleck.png"
    write_picture(local, (3, 5))
    write_picture(nearby, (5, 3))
    path = folder / "search.fbx"
    export_binary(path, 7400, Picture("search", "slate.png", "", local, True))
    fresh()
    options = dict(angelo_texture_access="FOLDER", use_image_search=True)
    assert bpy.ops.import_scene.fbx(filepath=str(path), **options) == {"FINISHED"}
    assert [bytes(image.packed_file.data) for image in bpy.data.images] == [local.read_bytes()]
    assert all(not image.filepath for image in bpy.data.images)
    checks["folder_search_finds_a_subfolder_picture"] = True

    alias = folder / "pictures"
    try:
        alias.symlink_to(nearby.parent, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        skips["directory_link"] = "This filesystem cannot create the fixture link (%s)" % type(exc).__name__
    else:
        fresh()
        export_binary(path, 7500, Picture("search", "fleck.png", "", nearby, False))
        fresh()
        assert bpy.ops.import_scene.fbx(filepath=str(path), **options) == {"FINISHED"}
        assert not bpy.data.images
        checks["folder_search_stays_in_its_folder"] = True


def explicit_folder(work, checks):
    fresh()
    root = work / "album"
    folder = root / "models"
    folder.mkdir(parents=True)
    local = root / "tile.png"
    write_picture(local, (3, 6))
    path = folder / "tile.fbx"
    picture = Picture("album", "", local.as_posix(), local, True)
    export_binary(path, 7500, picture)
    for importer in ("NATIVE", "PYTHON"):
        fresh()
        operator = import_operator(importer)
        assert operator(filepath=str(path), angelo_texture_access="FOLDER",
                        angelo_texture_root=str(root)) == {"FINISHED"}
        assert [bytes(image.packed_file.data) for image in bpy.data.images] == [local.read_bytes()]
        assert all(not image.filepath for image in bpy.data.images)
        checks[f"explicit_folder:{importer}"] = True


def _import_logged(operator, path):
    """Capture native operator output as well as the Python console on POSIX."""
    flush_native = ctypes.CDLL(None).fflush
    with tempfile.TemporaryFile() as log:
        sys.stdout.flush()
        sys.stderr.flush()
        flush_native(None)
        original = os.dup(1), os.dup(2)
        try:
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
            result = operator(filepath=str(path), angelo_texture_access="FOLDER")
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            flush_native(None)
            for descriptor, saved in enumerate(original, 1):
                os.dup2(saved, descriptor)
                os.close(saved)
        log.seek(0)
        return result, log.read()


def inaccessible_folder(work, checks, skips):
    if os.name != "posix":
        skips["inaccessible_folder"] = "The fixture requires POSIX directory permissions"
        return
    from angelo_agent.fbx_textures import TextureFolder

    fresh()
    folder, neighbor = work / "panels", work / "nearby-photos"
    source, path = folder / "panel.png", folder / "panel.fbx"
    write_picture(source, (6, 3))
    write_picture(neighbor / source.name, (2, 5))
    try:
        (folder / "photo-album").symlink_to(neighbor, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        skips["inaccessible_folder"] = "This filesystem cannot create the fixture link (%s)" % type(exc).__name__
        return
    picture = Picture("panel", "photo-album/panel.png", f"{neighbor}/panel.png", source, False)
    export_binary(path, 7500, picture)

    open_at, stat_path = TextureFolder._open_at, os.stat
    operations = []

    def record_open(reader, parent, name, *, directory):
        operations.append((parent, name, directory))
        if parent is not None:
            assert '/' not in name and '\\' not in name and name != '..'
        assert name != neighbor.name
        return open_at(reader, parent, name, directory=directory)

    def record_stat(name, *args, **options):
        if not isinstance(name, int):
            assert neighbor.name not in os.fsdecode(name)
        return stat_path(name, *args, **options)

    # An ordinary file with the same basename is available only to the fixture writer.
    source.unlink()
    neighbor.chmod(0)
    try:
        if os.access(neighbor, os.X_OK):
            skips["inaccessible_folder"] = "The process can traverse a folder with permissions cleared"
            return
        for importer in ("NATIVE", "PYTHON"):
            fresh()
            with (mock.patch.object(TextureFolder, "_open_at", record_open),
                  mock.patch.object(os, "stat", record_stat)):
                result, log = _import_logged(import_operator(importer), path)
            assert result == {"FINISHED"} and not bpy.data.images
            assert os.fsencode(neighbor.name) not in log, log
            checks[f"inaccessible_folder:{importer}"] = True
        assert any(parent is not None and name == "photo-album" and directory
                   for parent, name, directory in operations), operations
        checks["folder_lookups_use_single_entries"] = True
    finally:
        neighbor.chmod(0o700)


def name_replacement_after_open(work, checks):
    from angelo_agent.fbx_textures import TextureFolder

    fresh()
    folder = work / "contact-sheet"
    source, replacement = folder / "detail.png", folder / "other.png"
    write_picture(source, (7, 4))
    write_picture(replacement, (2, 6))
    original = source.read_bytes()
    path = folder / "contact.fbx"
    export_binary(path, 7400, Picture("detail", source.name, "", source, True))
    open_at = TextureFolder._open_at

    def replace_name(reader, parent, name, *, directory):
        descriptor = open_at(reader, parent, name, directory=directory)
        try:
            if not directory and name == source.name:
                source.rename(folder / "previous.png")
                replacement.rename(source)
        except OSError:
            os.close(descriptor)
            raise
        return descriptor

    fresh()
    with mock.patch.object(TextureFolder, "_open_at", replace_name):
        assert bpy.ops.import_scene.fbx(filepath=str(path), angelo_texture_access="FOLDER") == {"FINISHED"}
    image, = bpy.data.images
    assert bytes(image.packed_file.data) == original and tuple(image.size) == (7, 4)
    assert not image.filepath
    checks["packed_bytes_come_from_the_open_entry"] = True


def confined_import(work, checks):
    from angelo_agent import script_confinement
    from confinement_attacks_admit import admit

    fresh()
    folder = work / "studio-sample"
    source, file = folder / "foil.png", folder / "panel.fbx"
    write_picture(source, (4, 7))
    export_binary(file, 7400, Picture("foil", source.name, "", source, True))
    for operator in ("wm.fbx_import", "import_scene.fbx"):
        fresh()
        script = f'status = bpy.ops.{operator}(filepath=filename, angelo_texture_access="FOLDER")'
        call = f"fbx-folder:{operator}"
        admit(call, script)
        namespace = {"__name__": "__angelo_script__", "bpy": bpy, "filename": str(file)}
        _, result = script_confinement.run_confined(script, namespace, call_id=call,
                                                    finish=lambda context: context["status"])
        assert result == {"FINISHED"} and any(obj.type == "MESH" for obj in bpy.context.scene.objects)
        assert not bpy.data.images
        checks[f"confined_import:{operator}"] = True


def engine_link_folder_alias(work, checks, skips):
    """An engine asset named through an in-project folder link imports with its folder's texture packed, by both
    importers (binary 7400: Python; ASCII: native): engine_link_import opens one checked, resolved file, so the
    importer's FBX folder and its FOLDER root agree. Each goes through the production route (``working_file``: Open's
    recheck, digest, import, save): its stamp is the file's digest and the reopened working .blend holds the texture
    packed. A link out of the project, or retargeted out, gives no file and opens nothing."""
    from angelo_agent import engine_link_assets as assets, engine_link_import
    project = work / "engine-project"
    props = project / "Assets" / "Props"
    image = props / "bark.png"
    write_picture(image, (5, 7))
    alias, away = project / "Assets" / "Linked", project / "Assets" / "Away"
    try:
        alias.symlink_to(props, target_is_directory=True)
        away.symlink_to(work / "photos", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        skips["engine_link_folder_alias"] = "This filesystem cannot create the fixture link (%s)" % type(exc).__name__
        return
    picture = Picture("engine_alias", image.name, "", image, True)
    for format_name in ("binary-7400", "ascii-7400"):
        kind, version = format_name.split("-")
        fresh()
        path = props / f"engine-{format_name}.fbx"
        if kind == "binary":
            export_binary(path, int(version), picture)
        else:
            write_ascii(path, int(version), picture)
        spelled = "Assets/Linked/" + path.name
        asset = assets.Asset("unity", str(project), spelled, str(alias / path.name), ".fbx", spelled)
        source = engine_link_import.source_file(asset)
        assert source == str(path.resolve()), source
        opened_as_working_file(asset, path, image.read_bytes())
        checks[f"engine_link_folder_alias:{format_name}"] = True
    # A file that is itself a link keeps its own folder: its textures are the ones beside it, as before.
    models, preview = project / "Assets" / "Models", project / "Assets" / "Preview"
    write_picture(models / "albedo.png", (3, 3))
    write_picture(preview / "albedo.png", (6, 4))
    for format_name in ("binary-7400", "ascii-7400"):
        kind, version = format_name.split("-")
        fresh()
        real = models / f"crate-{format_name}.fbx"
        beside = Picture("engine_file_alias", "albedo.png", "", models / "albedo.png", True)
        export_binary(real, int(version), beside) if kind == "binary" else write_ascii(real, int(version), beside)
        (preview / real.name).symlink_to(real)
        spelled = "Assets/Preview/" + real.name
        asset = assets.Asset("unity", str(project), spelled, str(preview / real.name), ".fbx", spelled)
        source = engine_link_import.source_file(asset)
        assert source == str((preview / real.name).parent.resolve() / real.name), source
        opened_as_working_file(asset, real, (preview / "albedo.png").read_bytes())
        checks[f"engine_link_file_alias_keeps_its_folder:{format_name}"] = True
    outside = assets.Asset("unity", str(project), "Assets/Away/velvet.png", str(away / "velvet.png"), ".fbx",
                           "Assets/Away/velvet.png")
    assert engine_link_import.source_file(outside) is None
    checks["engine_link_link_out_of_project_gives_no_file"] = True
    # Retargeted out after it was named: Open's recheck refuses it and nothing is written.
    fresh()
    path = props / "engine-binary-7400.fbx"
    spelled = "Assets/Linked/" + path.name
    asset = assets.Asset("unity", str(project), spelled, str(alias / path.name), ".fbx", spelled)
    stamp = assets.read_stamp(asset)
    (work / "photos" / path.name).write_bytes(path.read_bytes())
    alias.unlink()
    alias.symlink_to(work / "photos", target_is_directory=True)
    assert engine_link_import.working_file(asset, lambda _on: None) == {'CANCELLED'}
    assert assets.read_stamp(asset) == stamp
    alias.unlink()
    alias.symlink_to(props, target_is_directory=True)
    checks["engine_link_retargeted_out_is_not_opened"] = True


def opened_as_working_file(asset, real, texture):
    """``asset`` opened through ``engine_link_import.working_file`` (as Open runs it): FINISHED, its stamp the digest
    of ``real`` (the bytes imported), and its working .blend, reopened, with every image packed as ``texture``."""
    from angelo_agent import engine_link_assets as assets, engine_link_import
    fresh()
    assert engine_link_import.working_file(asset, lambda _on: None) == {"FINISHED"}
    import hashlib
    wanted = hashlib.sha256(Path(real).read_bytes()).hexdigest()   # Measured apart from the code under test.
    assert assets.read_stamp(asset) == wanted, "the stamp names the bytes imported"
    assert bpy.ops.wm.open_mainfile(filepath=asset.editable, load_ui=False) == {"FINISHED"}
    images = list(bpy.data.images)
    assert images and all(found.packed_file and bytes(found.packed_file.data) == texture for found in images), \
        [found.name for found in images]


def compatibility_option(work, checks):
    fresh()
    folder = work / "compatibility"
    image = folder / "stone.png"
    write_picture(image, (4, 6))
    path = folder / "stone.fbx"
    export_binary(path, 7400, Picture("compatibility", image.name, image.as_posix(), image, True))
    fresh()
    assert bpy.ops.import_scene.fbx(filepath=str(path), angelo_embedded_textures_only=True) == {"FINISHED"}
    assert not bpy.data.images
    checks["compatibility_option_uses_embedded_textures"] = True


def main():
    checks, skips = {}, {}
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="angelo-fbx-pictures-") as directory:
        work = Path(directory).resolve()
        run_matrix(work, checks, skips)
        empty_native_slots(work, checks)
        foreign_author_paths(work, checks)
        unc_references(work, checks)
        written_references(work, checks)
        held_video_absolute_retry(work, checks, skips)
        anonymous_embedded_media(work, checks)
        python_mount_identity(work, checks, skips)
        mounted_folder_textures(work, checks, skips)
        python_folder_search(work, checks, skips)
        explicit_folder(work, checks)
        inaccessible_folder(work, checks, skips)
        name_replacement_after_open(work, checks)
        compatibility_option(work, checks)
        engine_link_folder_alias(work, checks, skips)
        confined_import(work, checks)
        fresh()
    report = {"success": bool(checks) and all(checks.values()), "checks": checks, "skips": skips}
    (OUT / "results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
