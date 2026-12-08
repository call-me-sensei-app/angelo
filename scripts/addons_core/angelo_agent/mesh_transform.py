# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake a matrix into mesh data as Blender's Apply does: the faces keep facing out, and a collapsed object is never
inverted.

``Mesh.transform`` and ``BMesh.transform`` keep each face's corner order (a Mesh's custom normals, and its shape
keys if asked, move with it). A matrix that mirrors (a negative determinant: a -1 scale on one or three axes, an
imported mirrored part) turns every face inside out once the object's own matrix no longer carries the mirror, so a
baked mirrored part renders, exports, ray casts and shrinkwraps inside out. Blender's Apply flips the faces then
(Corrective Flip Normals); every Angelo site that bakes a matrix into data goes through ``bake`` to do the same.

The mirror is the determinant's sign, which is reliable unless an authored zero scale collapsed the object. Its world
matrix is then rank-deficient, and the rounding residue in its single-precision entries can give the determinant (and
any normalized share of it) either sign at any size: no numeric threshold separates that from a real thin basis (a
zero-scale parent under nearly cancelling turns measured -0.26 by the column-normalized share; a 2**-22 scale is
full rank and usable). So a collapse is judged by what was authored, ``collapsed``: through plain parenting, a zero in
the scale channels of the object or a parent always collapses it, whatever scales sit around it. A constraint, a
vertex parent or a bone parent on the chain can give the object another basis (a full one, a collapsed one copied from
elsewhere, a pose bone's zero scale, or none in Rest Position): its evaluated world matrix is judged then
(``degenerate``). A collapsed matrix is applied keeping the
corner order (``bake(flat=True)``: a sheet in the flattened plane keeps the side it faced), and whatever needs an
inverse refuses it. An inverse is used whenever one exists (``inverse``): no share or product tolerance. A bone
parent's basis depends on the armature's Pose or Rest Position and each bone's inheritance, so it is judged by the
evaluated matrix too: an inherited zero pose scale collapses the object in Pose Position, never in Rest Position.
Constraints that change only a location (``KEEPS_RANK``), and invalid ones, leave the authored scales to decide.

Limits: a basis a constraint, vertex parent or bone parent supplies is judged by its numbers, so one thinner than
``DEGENERATE`` relative to its size counts as collapsed; and a matrix rank-deficient without an authored zero or such an
override (a parent inverse a script wrote as rank two) that differs from rank two only below single precision is taken
at its determinant's sign. No rule separates either from a real basis that thin.

Matrices are anything indexable as rows (``mathutils.Matrix`` or nested lists), so the checks need no Blender.
"""

import math

# A collapsed world matrix's determinant against its Frobenius norm cubed: a zero scale's single-precision residue
# stays near 1e-8 to 1e-7; a zero-scaled object whose constraint or vertex parent gives it a full basis is far above.
DEGENERATE = 1e-6


class SingularTransform(ValueError):
    """The transform has no inverse (a collapsed object, or a determinant that is zero or not finite). Raised by the
    checks callers run before they change anything."""


def _linear(matrix):
    return [[float(matrix[row][column]) for column in range(3)] for row in range(3)]


def determinant(matrix):
    """The determinant of the matrix's 3x3 linear part."""
    m = _linear(matrix)
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def mirrors(matrix):
    """Whether the matrix turns faces inside out (a negative determinant)."""
    return determinant(matrix) < 0.0


def degenerate(matrix):
    """Whether the linear part is degenerate as single precision holds it: its determinant is below the size a zero
    scale's rounding residue reaches against its overall size (the Frobenius norm cubed), or not finite."""
    m, det = _linear(matrix), determinant(matrix)
    size = math.sqrt(sum(value * value for row in m for value in row)) ** 3
    return not (math.isfinite(det) and math.isfinite(size)) or abs(det) <= DEGENERATE * size


# Constraints that change only a location: they never touch a basis. (Rotation constraints can rebuild it from the
# column lengths, restoring full rank: Track To, Copy Rotation in Replace mode.)
KEEPS_RANK = frozenset({"COPY_LOCATION", "LIMIT_LOCATION", "LIMIT_DISTANCE", "FLOOR"})


def _overrides(owner):
    """Whether ``owner`` (an object or a pose bone) has an active constraint that can replace its basis (valid, not
    muted, with influence, of any type but ``KEEPS_RANK``'s). Blender skips an invalid one (no target)."""
    return any(not getattr(c, "mute", False) and getattr(c, "influence", 1.0) > 0.0 and getattr(c, "is_valid", True)
               and getattr(c, "type", "") not in KEEPS_RANK for c in getattr(owner, "constraints", ()))


def _chain(obj):
    """``(zero, overridden)`` along ``obj``'s parent chain: an authored zero scale on an object of it, and whether a
    constraint, a vertex parent or a bone parent can make a basis on it other than its channels say."""
    zero = overridden = False
    for _depth in range(1000):   # A parent chain is finite; the bound only guards a malformed one.
        if obj is None:
            return zero, overridden
        zero = zero or any(value == 0.0 for channel in ("scale", "delta_scale")
                           for value in getattr(obj, channel, (1.0, 1.0, 1.0)))
        overridden = overridden or _overrides(obj) or getattr(obj, "parent_type", "") in {"VERTEX", "VERTEX_3"}
        parent = getattr(obj, "parent", None)
        # A bone parent's basis depends on Rest/Pose Position and each bone's inheritance: judged by the result.
        overridden = overridden or getattr(obj, "parent_type", "") == "BONE"
        obj = parent
    return True, True


def collapsed(obj):
    """Whether ``obj``'s world matrix is flat by what was authored: a zero scale through plain parenting; with a
    constraint, vertex parent or bone parent on the chain (a bone's basis follows Pose or Rest Position), its evaluated
    world matrix is ``degenerate``. Its determinant's sign is
    rounding residue then."""
    zero, overridden = _chain(obj)
    return degenerate(obj.matrix_world) if overridden else zero


def _invert(matrix):
    """The 3x3 linear part's inverse as rows (double precision), for a matrix with no ``inverted``."""
    m, det = _linear(matrix), determinant(matrix)
    if det == 0.0 or not math.isfinite(det):
        raise ValueError("no inverse")
    return [[(m[(c + 1) % 3][(r + 1) % 3] * m[(c + 2) % 3][(r + 2) % 3]
              - m[(c + 1) % 3][(r + 2) % 3] * m[(c + 2) % 3][(r + 1) % 3]) / det for c in range(3)] for r in range(3)]


def inverse(matrix):
    """``matrix.inverted()`` for any matrix that has one (a finite, non-zero determinant), else ``SingularTransform``
    (never a bare ``ValueError``). No closeness test: a thin turned basis (4e-6 on one axis, rotated) has a sound
    inverse whose single-precision products miss the identity by more than any fixed tolerance; a collapsed object is
    refused by its caller through ``collapsed`` first."""
    det = determinant(matrix)
    if det == 0.0 or not math.isfinite(det):
        raise SingularTransform("the transform has no inverse")
    try:
        found = matrix.inverted() if hasattr(matrix, "inverted") else _invert(matrix)
    except ValueError:
        raise SingularTransform("the transform has no inverse") from None
    if not all(math.isfinite(value) for row in _linear(found) for value in row):
        raise SingularTransform("the transform has no inverse")
    return found


def wound(tris, matrix, flat=False):
    """Triangles (an ``(n, 3)`` index array) read in ``matrix``'s space wound as that space shows them: each one's
    last two corners swapped when the matrix mirrors (never for a collapsed object, ``flat``), so a tree or a contact
    test built from them sees the side Blender draws."""
    return tris[:, [0, 2, 1]] if not flat and mirrors(matrix) else tris


def bake(data, matrix, *, flat=False, shape_keys=False):
    """Transform a ``bpy.types.Mesh`` or a ``bmesh.types.BMesh`` by ``matrix`` and reverse its faces' winding when
    the matrix mirrors, as Blender's Apply. A BMesh's face normals are recomputed. ``flat``: the matrix comes from a
    collapsed object (``collapsed``): applied keeping the corner order, since its determinant's sign is rounding
    residue. Returns whether the faces were reversed."""
    flip = not flat and mirrors(matrix)
    import bmesh
    if isinstance(data, bmesh.types.BMesh):
        _bake_bmesh(data, matrix, flip)
    else:
        _bake_mesh(data, matrix, flip, shape_keys)
    return flip


def _bake_bmesh(bm, matrix, flip):
    import bmesh
    bm.transform(matrix)
    if flip:
        bmesh.ops.reverse_faces(bm, faces=list(bm.faces), flip_multires=False)
    # transform moves the vertices only: tessellation and volume read the stored normals.
    bm.normal_update()


def _bake_mesh(mesh, matrix, flip, shape_keys):
    mesh.transform(matrix, shape_keys=shape_keys)   # A Mesh computes its normals from its positions.
    if flip:
        mesh.flip_normals()
    mesh.update()
