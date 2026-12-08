# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fresh, bounded numeric Attribute.data hashes, not a revision cache.

Only homogeneous numeric RNA layouts are eligible. Every exposed scalar/vector
field is included, even alternate color views. Strings, pointers and collections
retain the caller's exact recursive path. Tags bind RNA type, attribute name,
domain, data type, count, field names and shapes; no pointer is used as content.
"""

from array import array
import hashlib
import json
import math
import sys

from .program_jobs import ProgramError
from .rna_fields import PropertyGroup, property_declarations, require_callback_free, skips_fingerprint_read
from .scene_geometry import mesh_array
from .scene_read_values import all_finite


def charge_packed(budget, size, message):
    """Charge bytes hashed from one C copy to the packed slot of a two-slot budget.

    A legacy one-slot budget keeps charging its single item count.
    """
    slot = 1 if len(budget) > 1 else 0
    if size > budget[slot]:
        raise ProgramError(message, code='LIMIT_EXCEEDED')
    budget[slot] -= size


def packed_bytes_value(value, *, budget):
    """Hash every fresh RNA byte, charged to the packed byte budget."""
    charge_packed(budget, len(value), 'Exact RNA byte preconditions exceed the bounded fingerprint budget')
    digest = hashlib.blake2b(digest_size=32)
    digest.update(json.dumps(['rna_bytes_v1', len(value)], separators=(',', ':')).encode())
    digest.update(value)
    return {'packed_rna_bytes_v1': {'length': len(value), 'digest': digest.hexdigest()}}


def hash_mesh_storage(digest, mesh, budget):
    """Add the mesh's topology and vertex group weights to its exact digest."""
    for domain, collection, prop, kind, width in (("POINT", mesh.vertices, "co", "f", 3),
                                                  ("EDGE", mesh.edges, "vertices", "i", 2),
                                                  ("CORNER", mesh.loops, "vertex_index", "i", 1),
                                                  ("FACE", mesh.polygons, "loop_total", "i", 1)):
        digest.update(mesh_array(mesh, domain, collection, prop, kind, width)[0].tobytes())
    from .rna_fields import read_declared
    native = read_declared(mesh, "angelo_vertex_group_weights")
    if isinstance(native, bytes):
        if len(native) % 12:
            raise ProgramError("Exact vertex-group preconditions exceed the bounded budget", code='INTERNAL_ERROR')
        budget[0] -= len(native) // 12  # One native (vertex, group, weight) record per assignment.
        if budget[0] < 0:
            raise ProgramError("Exact vertex-group preconditions exceed the bounded budget", code='LIMIT_EXCEEDED')
        digest.update(b"native_vertex_group_weights_v1")
        digest.update(native)
    else:
        groups = [[(group.group, float(group.weight)) for group in vertex.groups] for vertex in mesh.vertices]
        budget[0] -= sum(len(items) for items in groups)
        if budget[0] < 0:
            raise ProgramError("Exact vertex-group preconditions exceed the bounded budget", code='LIMIT_EXCEEDED')
        digest.update(json.dumps(groups, allow_nan=False, separators=(",", ":")).encode())


def _field_layout(prop):
    if prop.type not in {'BOOLEAN', 'INT', 'FLOAT'}:
        return None
    if prop.is_array:
        shape = [int(size) for size in prop.array_dimensions if size]
        width = math.prod(shape)
        if not shape or width != prop.array_length or not 1 <= width <= 64:
            return None
        # The generic walker counts each nested array and each numeric leaf.
        cost, partial = 1, 1
        for size in shape:
            partial *= size
            cost += partial
    else:
        shape, width, cost = [], 1, 1
    return {'name': prop.identifier, 'type': prop.type, 'shape': shape,
            'width': width, 'cost': cost, 'array_code': {'BOOLEAN': 'b', 'INT': 'i', 'FLOAT': 'f'}[prop.type]}


def packed_attribute_values(attribute, collection, *, budget, skip_names, child_depth=1):
    """Return complete packed metadata or None for the exact generic fallback.

    A two-slot budget is charged the bytes hashed, in its packed slot; a legacy
    one-slot budget keeps the recursive layout's work count. Charges happen
    before any array allocation. Unsupported bulk access falls back with
    no budget consumption; nonfinite values and exhausted budgets fail closed.
    All reads are fresh foreach_get calls on the original RNA data, not a graph.
    """
    count = len(collection)
    if count == 0:
        return None  # Parent metadata already binds the empty attribute's type/domain.
    first = collection[0]
    if isinstance(first, PropertyGroup):
        return None  # Group rows can also carry raw custom keys and nested registered settings.
    rna = first.bl_rna
    child_type = rna.identifier
    fields = []
    for prop in property_declarations(rna).values():
        if (prop.identifier in skip_names or (prop.is_readonly and prop.identifier.startswith('is_'))
                or skips_fingerprint_read(prop)):
            continue
        require_callback_free(rna, prop)  # foreach_get can invoke the getter for every element.
        field = _field_layout(prop)
        if field is None:
            return None
        if child_depth + 1 + len(field['shape']) > 16:
            return None  # Retain the generic recursion's depth failure, not a bypass.
        fields.append(field)
    if not fields:
        return None
    work = count * (1 + sum(field['cost'] for field in fields))
    if len(budget) > 1:
        work = count * sum(field['width'] * {'b': 1, 'i': 4, 'f': 4}[field['array_code']] for field in fields)
    if work > budget[1 if len(budget) > 1 else 0]:
        raise ProgramError('Exact numeric attribute preconditions exceed the bounded fingerprint budget', code='LIMIT_EXCEEDED')
    tag_fields = ("name", "data_type", "domain")
    attribute_rna = getattr(attribute, "bl_rna", None)
    if attribute_rna is not None:
        declarations = property_declarations(attribute_rna)
        if any(skips_fingerprint_read(declarations.get(name)) for name in tag_fields):
            return None  # The recursive path has no need to read a computed tag.
    attribute_tag = [child_type, *(getattr(attribute, name) for name in tag_fields), count]
    del first  # Bulk access may materialize storage; do not retain a value RNA pointer.
    fields_digest = []
    for field in fields:
        # All products/counts were checked against the remaining logical work
        # budget first. Keep one field buffer live at a time, never every field.
        packed = array(field['array_code'], [0]) * (count * field['width'])
        try:
            collection.foreach_get(field['name'], packed)
        except (TypeError, RuntimeError):
            return None  # An uncommon RNA storage/accessor retains exact recursion.
        if field['type'] == 'FLOAT' and not all_finite(packed):
            raise ProgramError('Non-finite source attribute values cannot be staged', code='VALIDATION')
        if packed.itemsize != {'b': 1, 'i': 4, 'f': 4}[field['array_code']]:
            return None  # Unexpected platform ABI: use the portable recursive path.
        if sys.byteorder != 'little':
            packed.byteswap()
        tag = ['numeric_attribute_field_v1', *attribute_tag, field['name'], field['type'], field['shape']]
        digest = hashlib.blake2b(digest_size=32)
        digest.update(json.dumps(tag, separators=(',', ':'), allow_nan=False).encode())
        digest.update(memoryview(packed).cast('B'))
        fields_digest.append({'name': field['name'], 'type': field['type'], 'shape': field['shape'],
                              'count': count, 'digest': digest.hexdigest()})
    budget[1 if len(budget) > 1 else 0] -= work
    return {'packed_numeric_attribute_v1': fields_digest}
