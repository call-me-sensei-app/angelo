# SPDX-FileCopyrightText: 2018-2021 The glTF-Blender-IO authors
#
# SPDX-License-Identifier: Apache-2.0

#
# Imports
#

import json
import os
import struct
import tempfile
from ...io.exp.user_extensions import export_user_extensions

#
# Globals
#

#
# Functions
#
from collections import OrderedDict


def save_gltf(gltf, export_settings, encoder, glb_buffer):
    # Use a class here, to be able to pass data by reference to hook (to be able to change them inside hook)
    class GlTF_format:
        def __init__(self, indent, separators):
            self.indent = indent
            self.separators = separators

    gltf_format = GlTF_format(None, (',', ':'))

    if export_settings['gltf_format'] != 'GLB':
        gltf_format.indent = "\t"
        # The comma is typically followed by a newline, so no trailing whitespace is needed on it.
        # No space before and after ':' to save space
        gltf_format.separators = (',', ':')

    sort_order = [
        "asset",
        "extensionsUsed",
        "extensionsRequired",
        "extensions",
        "extras",
        "scene",
        "scenes",
        "nodes",
        "cameras",
        "animations",
        "materials",
        "meshes",
        "textures",
        "images",
        "skins",
        "accessors",
        "bufferViews",
        "samplers",
        "buffers"
    ]

    export_user_extensions('gather_gltf_encoded_hook', export_settings, gltf_format, sort_order)

    gltf_ordered = OrderedDict(sorted(gltf.items(), key=lambda item: sort_order.index(item[0])))
    gltf_encoded = json.dumps(
        gltf_ordered,
        indent=gltf_format.indent,
        separators=gltf_format.separators,
        cls=encoder,
        allow_nan=False)

    #

    if export_settings['gltf_format'] != 'GLB':
        file = open(export_settings['gltf_filepath'], "w", encoding="utf8", newline="\n")
        file.write(gltf_encoded)
        file.write("\n")
        file.close()

        binary = export_settings['gltf_binary']
        if len(binary) > 0 and not export_settings['gltf_embed_buffers']:
            file = open(export_settings['gltf_filedirectory'] + export_settings['gltf_binaryfilename'], "wb")
            file.write(binary)
            file.close()

    else:
        gltf_data = gltf_encoded.encode()
        binary = glb_buffer

        length_gltf = len(gltf_data)
        spaces_gltf = (4 - (length_gltf & 3)) & 3
        length_gltf += spaces_gltf

        length_bin = len(binary)
        zeros_bin = (4 - (length_bin & 3)) & 3
        length_bin += zeros_bin

        length = 12 + 8 + length_gltf
        if length_bin > 0:
            length += 8 + length_bin

        max_u32 = 0xFFFFFFFF
        if length_gltf > max_u32 or length_bin > max_u32 or length > max_u32:
            raise ValueError(
                f"GLB size exceeds 32-bit format limit (total={length}, json={length_gltf}, bin={length_bin})"
            )

        header = struct.pack("<4sII", b'glTF', 2, length)
        json_header = struct.pack("<I4s", length_gltf, b'JSON')
        bin_header = struct.pack("<I4s", length_bin, b'BIN\0') if length_bin > 0 else b''

        filepath = export_settings['gltf_filepath']
        target_dir = os.path.dirname(os.path.abspath(filepath)) or "."
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                    mode="wb", dir=target_dir, prefix="angelo_glb_", suffix=".tmp", delete=False) as file:
                tmp_path = file.name
                file.write(header)
                file.write(json_header)
                file.write(gltf_data)
                if spaces_gltf:
                    file.write(b' ' * spaces_gltf)
                if length_bin > 0:
                    file.write(bin_header)
                    if hasattr(binary, "write_to"):
                        binary.write_to(file)
                    else:
                        file.write(binary)
                    if zeros_bin:
                        file.write(b'\0' * zeros_bin)
            os.replace(tmp_path, filepath)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    return True
