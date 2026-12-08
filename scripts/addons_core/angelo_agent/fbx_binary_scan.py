# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded binary FBX walk for the Fab prescan and Team Library admission."""

import os
import re
import struct
import zlib

from .fbx_file import BINARY_HEADER_SIZE, MEDIA_NODES, PATH_FIELDS, PROPERTY_VALUE_START, shader_filename
from .fbx_import import PYTHON_MIN_VERSION
from .gltf_checks import Refused
from .untrusted_paths import local_form

MiB = 1024 * 1024
MAX_DECODED = 1024 * MiB
MAX_FBX_NODES = 2_000_000
MAX_FBX_DEPTH = 48
_ARRAY_ITEM = {ord("f"): 4, ord("d"): 8, ord("l"): 8, ord("i"): 4, ord("b"): 1, ord("c"): 1}
_SCALAR = {ord("Y"): 2, ord("C"): 1, ord("B"): 1, ord("Z"): 1, ord("I"): 4, ord("F"): 4,
           ord("D"): 8, ord("L"): 8}


def scan_binary(handle, header, *, check_image=None, image_header=0):
    """Scan paths for Fab, or also enforce Team Library's embedded image and array limits."""
    paths_only = check_image is None
    version = header.version or 0
    if (header.kind != "binary" or not (3000 if paths_only else 7100) <= version <= 7700
            or not paths_only and header.endian != "<"):
        raise Refused("FBX version %s isn't supported; export FBX 7.1 to 7.7 (binary) or GLB." % version)
    record = struct.Struct(header.endian + ("QQQB" if version >= 7500 else "IIIB"))
    size = os.fstat(handle.fileno()).st_size
    # Match fbx_import.importer_for() for binary headers. Only the Python route can use a media name as a path.
    name_fallback = header.endian == "<" and version >= PYTHON_MIN_VERSION
    totals = {"decoded": 0, "nodes": 0, "textures": 0, "paths_only": paths_only,
              "check_image": check_image, "image_header": image_header, "name_fallback": name_fallback}
    try:
        _fbx_nodes(handle, record, BINARY_HEADER_SIZE, size, 0, totals)
    except struct.error:
        raise Refused("This FBX file is truncated.") from None
    return {"textures": totals["textures"]}


def _fbx_nodes(handle, record, start, stop, depth, totals, paths=None, property_start=0):
    """Walk one node list in ``[start, stop)``, up to its closing null record.

    The Python importer can use the element name as a path when the first field of each spelling is empty or absent."""
    if depth > MAX_FBX_DEPTH:
        raise Refused("This FBX file nests too deeply.")
    position = start
    while position + record.size <= stop:
        handle.seek(position)
        end, count, length, name_length = record.unpack(handle.read(record.size))
        if end == 0:
            return
        totals["nodes"] += 1
        if not position < end <= stop or totals["nodes"] > MAX_FBX_NODES:
            raise Refused("This FBX file is malformed.")
        name = handle.read(name_length)
        properties = position + record.size + name_length
        if properties + length > end:
            raise Refused("This FBX file is malformed.")
        check_name = totals["name_fallback"] and name in MEDIA_NODES
        strings, first_fields = ([], {}) if check_name else (None, None)
        _fbx_properties(handle, record.format[0], name, count, properties, properties + length,
                        totals, strings, paths, property_start)
        if properties + length < end:
            value_start = PROPERTY_VALUE_START.get(name, 0)
            _fbx_nodes(handle, record, properties + length, end, depth + 1, totals, first_fields, value_start)
        if strings and not any(first_fields.values()):
            for value in strings:   # Its name ("Name\x00\x01Class") is the path the importer opens.
                _check_fbx_path(value.split(b"\x00\x01", 1)[0], network_only=bool(totals.get("paths_only")))
        position = end
    if depth:
        raise Refused("This FBX file is truncated.")


def _fbx_properties(handle, endian, name, count, start, stop, totals, strings, paths, property_start):
    handle.seek(start)
    first_path_field = paths is not None and name in PATH_FIELDS and name not in paths
    if first_path_field:
        paths[name] = False  # An empty or valueless first node shadows all later nodes of this spelling.
    is_shader_path = False
    for index in range(count):
        code = handle.read(1)
        if not code:
            raise Refused("This FBX file is truncated.")
        code = code[0]
        if code in _SCALAR:
            handle.seek(_SCALAR[code], os.SEEK_CUR)
        elif code in _ARRAY_ITEM:
            raw = handle.read(12)
            if len(raw) < 12:
                raise Refused("This FBX file is truncated.")
            length, encoding, compressed = struct.unpack(endian + "III", raw)
            declared = length * _ARRAY_ITEM[code]
            totals["decoded"] += declared
            if totals["decoded"] > MAX_DECODED or handle.tell() + compressed > stop:
                raise Refused("This FBX file decodes to more than %d MB, or is malformed; it wasn't imported."
                              % (MAX_DECODED // MiB))
            if totals.get("paths_only"):
                handle.seek(compressed, os.SEEK_CUR)
            elif encoding == 1:
                _bounded_inflate(handle.read(compressed), declared)
            elif encoding == 0 and compressed == declared:
                handle.seek(compressed, os.SEEK_CUR)
            else:
                raise Refused("This FBX file has a malformed array.")
        elif code in (ord("S"), ord("R")):
            raw = handle.read(4)
            if len(raw) < 4:
                raise Refused("This FBX file is truncated.")
            length = struct.unpack(endian + "I", raw)[0]
            if handle.tell() + length > stop:
                raise Refused("This FBX file is malformed.")
            if name == b"Content" and code == ord("R") and length > 0 and not totals.get("paths_only"):
                data = handle.read(min(length, totals["image_header"]))
                handle.seek(length - len(data), os.SEEK_CUR)
                totals["textures"] += 1
                totals["check_image"](data, "A texture embedded in this FBX file", totals)
            elif name in PATH_FIELDS or (is_shader_path and property_start <= index <= property_start + 1):
                value = handle.read(length)
                _check_fbx_path(value, network_only=bool(totals.get("paths_only")))
                if first_path_field and index == 0:
                    paths[name] = bool(value)
            elif property_start and index == 0:
                is_shader_path = shader_filename(handle.read(length))
            elif strings is not None and code == ord("S"):
                strings.append(handle.read(length))
            else:
                handle.seek(length, os.SEEK_CUR)
        else:
            raise Refused("This FBX file has an unknown property type.")
    if handle.tell() != stop:
        raise Refused("This FBX file is malformed.")


def _check_fbx_path(raw, network_only=False):
    """A texture path never names another computer or a device; for a lone downloaded file it never climbs out of
    its folder either (``network_only``: a reader that unpacked a whole folder relinks the rest itself)."""
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise Refused("This FBX file is malformed.") from None
    if not local_form(text):
        raise Refused("This FBX file points at a file on another computer or a device; it wasn't imported.")
    if not network_only and ".." in re.split(r"[\\/]", text):
        raise Refused("This FBX file points at files outside its folder; it wasn't imported. Embed the textures "
                      "(or save as GLB).")


def _bounded_inflate(data, declared):
    inflater = zlib.decompressobj()
    try:
        output = inflater.decompress(data, declared + 1)
    except zlib.error:
        raise Refused("This FBX file has a corrupt compressed array.") from None
    if len(output) != declared or inflater.unconsumed_tail or not inflater.eof:
        raise Refused("This FBX file's compressed data doesn't match its declared size; it wasn't imported.")
