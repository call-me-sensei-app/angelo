# SPDX-FileCopyrightText: 2018-2021 The glTF-Blender-IO authors
#
# SPDX-License-Identifier: Apache-2.0

import typing
import array
from ...io.com import constants as gltf2_io_constants


class BinaryData:
    """Store for gltf binary data that can later be stored in a buffer."""

    def __init__(self, data: bytes, bufferViewTarget=None):
        if not isinstance(data, bytes):
            raise TypeError("Data is not a bytes array")
        self.data = data
        self.bufferViewTarget = bufferViewTarget
        self._hash = None
        self._pending = False

    def _set_data(self, data: bytes):
        if not isinstance(data, bytes):
            raise TypeError("Data is not a bytes array")
        self.data = data
        self._hash = None
        self._pending = False

    def __eq__(self, other):
        if self is other:
            return True
        if not isinstance(other, BinaryData):
            return False
        if self._pending or other._pending:
            return False
        if len(self.data) != len(other.data):
            return False
        if self._hash is not None and other._hash is not None and self._hash != other._hash:
            return False
        return self.data == other.data

    def __hash__(self):
        if self._pending:
            return id(self)
        h = self._hash
        if h is None:
            h = hash(self.data)
            self._hash = h
        return h

    def set_extension(self, extension_name, extension_data):
        if not hasattr(self, 'extensions'):
            self.extensions = {}
        self.extensions[extension_name] = extension_data

    @classmethod
    def from_list(cls,
                  lst: typing.List[typing.Any],
                  gltf_component_type: gltf2_io_constants.ComponentType,
                  bufferViewTarget=None):
        format_char = gltf2_io_constants.ComponentType.to_type_code(gltf_component_type)
        return BinaryData(array.array(format_char, lst).tobytes(), bufferViewTarget)

    @property
    def byte_length(self):
        return len(self.data)
