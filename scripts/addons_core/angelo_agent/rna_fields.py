# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which RNA declarations the exact walkers read: the fields they skip, and the pointers and collections a
dependency link walk follows (``program_dependencies._walk_links``, custom-link admission).

The declarations come from the ``bl_rna`` passed in. Host tests use plain declarations.
"""

import contextlib
from functools import partial
import threading
from types import BuiltinFunctionType, MappingProxyType

from . import exact_fence
from .display_text import Text
from .program_job_state import ProgramError

try:
    from bpy.types import _angelo_walk_pointer
except ImportError:  # Host tests have no native pointer storage.
    _angelo_walk_pointer = getattr

try:
    from bpy.types import PropertyGroup, _angelo_registered_group
except ImportError:  # Host tests have no native PropertyGroup declarations.
    PropertyGroup = ()

try:
    from _bpy import _angelo_fingerprint
    _validate_storage = getattr(_angelo_fingerprint, "validate_runtime_storage", None)
except ImportError:
    _validate_storage = None


def _effective_declarations(rna):
    props = rna.properties
    # Blender enumerates base declarations first, but attribute lookup prefers
    # the most derived one. Replace shadowed declarations before filtering any field.
    return MappingProxyType(dict(props) if isinstance(props, dict) else {prop.identifier: prop for prop in props})


_DECL_LOCAL = threading.local()


@contextlib.contextmanager
def declaration_memo():
    """Share immutable RNA property declaration maps across one synchronous read span without opening an exact fence.

    Unlike ``exact_fence.fence()``, this installs no native callback/enum scope (dynamic enum reads keep returning
    their normal values) and lives strictly until the ``with`` block exits.
    """
    existing = getattr(_DECL_LOCAL, "tables", None)
    if existing is not None:
        yield None
        return
    tables = {}
    _DECL_LOCAL.tables = tables
    try:
        yield None
    finally:
        _DECL_LOCAL.tables = None


def property_declarations(rna, *, group=False):
    """Declarations by effective identifier, in RNA order, shared within an exact fence or declaration_memo."""
    if exact_fence.current() is not None:
        return exact_fence.table("declarations", rna, _effective_declarations, registered=group)
    tables = getattr(_DECL_LOCAL, "tables", None)
    if tables is None:
        return _effective_declarations(rna)
    gen = exact_fence.declaration_generation()
    if not group and getattr(rna, "is_runtime", True) is not False:
        ptr = rna.as_pointer() if PropertyGroup and hasattr(rna, "as_pointer") else None
        if ptr is None:
            return _effective_declarations(rna)
        rg_key = ("rg", gen, ptr)
        is_reg = tables.get(rg_key)
        if is_reg is None:
            is_reg = tables[rg_key] = bool(_angelo_registered_group(rna))
        if not is_reg:
            return _effective_declarations(rna)
        key = ("decl", gen, "ptr", ptr)
    elif group:
        ptr = rna.as_pointer()
        if not ptr:
            return _effective_declarations(rna)
        key = ("decl", gen, "ptr", ptr)
    else:
        identifier = getattr(rna, "identifier", None)
        if not isinstance(identifier, str) or not identifier:
            return _effective_declarations(rna)
        key = ("decl", gen, "id", identifier)
    found = tables.get(key)
    if found is None:
        found = tables[key] = _effective_declarations(rna)
    return found


def registered_group(rna):
    key = (rna.as_pointer(), exact_fence.declaration_generation())
    return exact_fence.check("registered_group", key, lambda: _angelo_registered_group(rna))


def group_pointer_type(prop):
    """The declared group type owned by a runtime pointer, if any."""
    if not PropertyGroup or not getattr(prop, "is_runtime", False):
        return None
    fixed = prop.fixed_type
    return fixed if fixed is not None and registered_group(fixed) else None


def python_read_refusal(owner, name):
    """The shared refusal from a declaration check or the native RNA dispatch boundary."""
    details = {"rna_type": owner, "rna_property": name}
    if name is None:
        return ProgramError(Text("Reading {owner} can run a Python wrapper callback. Use reviewed Python to work "
                                 "with this type.", owner=owner), code="UNSUPPORTED", details=details)
    return ProgramError(Text("{owner}.{name} is a type-level declaration whose read runs Python for every instance "
                             "of {owner}. Use reviewed Python to work with this property.", owner=owner, name=name),
                        code="UNSUPPORTED", details=details)


def storage_refusal(owner, name, reason="incompatible_storage"):
    return ProgramError(Text("{name} could not be read", name=f"{owner}.{name}"), code="UNSUPPORTED",
                        details={"rna_type": owner, "rna_property": name, "reason": reason})


def native_field_refusal(error):
    """Translate a native failure at the declared field without retrying its owner."""
    if len(error.args) != 3:
        return None
    reason, owner, name = error.args
    if reason == "rna_storage":
        return storage_refusal(owner, name)
    # rna_dynamic_array (no known storage reader): None, so the caller uses the guarded Python walk,
    # which reads the value; refusing would stop exact programs on ordinary scenes.
    if reason == "rna_python_read":
        return python_read_refusal(owner, name)
    return None


def read_walk_field(prop, holder, name):
    """Read one field after checking its backing type. A pointer read never allocates a group."""
    if not getattr(prop, "is_runtime", False):
        return getattr(holder, name)
    try:
        if isinstance(_validate_storage, BuiltinFunctionType):
            _validate_storage(holder, prop)
        return _angelo_walk_pointer(holder, name) if prop.type == "POINTER" else getattr(holder, name)
    except ValueError as error:
        refusal = native_field_refusal(error)
        if refusal is None:
            raise
        raise refusal from error
    except TypeError as error:
        raise storage_refusal(holder.bl_rna.identifier, name) from error


def refuses_exact_read(prop):
    if not getattr(prop, "is_python_callback", False):
        return False
    if getattr(prop, "type", None) == "ENUM":
        # Metadata also marks dynamic items. Only the native fence can distinguish
        # those from computed values and return the stored integer at dispatch.
        fence = exact_fence.current()
        return fence is None or fence.native_scope is None
    return True


def skips_fingerprint_read(prop):
    """A Python-computed field with no RNA storage to include in the fingerprint."""
    if not getattr(prop, "is_python_callback", False):
        return False
    try:
        from bpy.types import _angelo_storage_less_getter
    except ImportError:  # Host tests and older Blender builds cannot prove storage provenance.
        return False
    return isinstance(_angelo_storage_less_getter, BuiltinFunctionType) and _angelo_storage_less_getter(prop)


def require_callback_free(rna, prop):
    if refuses_exact_read(prop):
        raise python_read_refusal(rna.identifier, prop.identifier)


def read_declared(holder, name, default=None):
    """Read an optional RNA field only after checking its declaration. Host stand-ins can be plain objects."""
    rna = getattr(holder, "bl_rna", None)
    if rna is None:
        return getattr(holder, name, default)
    prop = property_declarations(rna).get(name)
    if prop is None:
        return default
    require_callback_free(rna, prop)
    return read_walk_field(prop, holder, name)


def read_optional(holder, name, default=None):
    """Keep descriptive reads available outside a fence. Exact reads use declarations for optional fields."""
    return read_declared(holder, name, default) if exact_fence.current() is not None else getattr(holder, name, default)


_RNA_SKIP = frozenset({"rna_type", "users", "users_collection", "users_scene", "original", "id_data", "library",
                       "override_library", "asset_data", "preview", "is_evaluated", "is_runtime_data",
                       "is_updated", "is_updated_data", "is_updated_transform", "tag", "session_uid",
                       "is_embedded_data", "is_missing", "is_library_indirect", "is_editable", "is_editmode",
                       "dimensions", "bound_box", "matrix_world", "matrix_local", "dimensions_max",
                       "depsgraph", "object_instances", "evaluated_geometry", "storage_type",
                       # A point cache's status text, rewritten by playback; not a setting.
                       "info",
                       # Why a Subdivision modifier is not on the GPU, rewritten by evaluation; not a setting.
                       "gpu_subdivision_status",
                       # Hashed explicitly by _fingerprint with its per-assignment charge.
                       "angelo_vertex_group_weights"})


def value_fields(rna, *, group=False):
    """Stored declarations in RNA order. The native fence reads stored dynamic enums as numbers."""
    fields = []
    for name, prop in property_declarations(rna, group=group).items():
        ignored = name in _RNA_SKIP or (prop.is_readonly and name.startswith("is_"))
        # Add-on settings on a registered group can share a name with a built-in view.
        if (ignored and not (group and prop.is_runtime)) or skips_fingerprint_read(prop):
            continue
        kind = "PYTHON" if refuses_exact_read(prop) else prop.type
        group_type = group_pointer_type(prop) if kind == "POINTER" else None
        reader = partial(read_walk_field, prop) if getattr(prop, "is_runtime", False) else getattr
        fields.append((name, kind, reader, group_type))
    return tuple(fields)


def _group_value_fields(rna):
    return value_fields(rna, group=True)


def group_value_fields(rna):
    return exact_fence.table("group_values", rna, _group_value_fields, registered=True)


# Per-element views whose items declare no pointer or collection (so hold no ID link and no ID property),
# by owning struct; every Attribute's ``data`` too. Iterating them visited each point of hair or a drawing.
ELEMENT_VIEWS = {"Curves": frozenset({"curves", "points", "position_data", "curve_offset_data", "normals"}),
                 "PointCloud": frozenset({"points"}), "GreasePencilDrawing": frozenset({"curve_offsets"}),
                 # An F-Curve's keys and samples (Keyframe and FCurveSample declare only scalars): a baked take
                 # holds millions, which a link walk would otherwise visit and charge one by one.
                 "FCurve": frozenset({"keyframe_points", "sampled_points"}),
                 # A shape key's points (ShapeKeyPoint, ShapeKeyBezierPoint, ShapeKeyCurvePoint: values only,
                 # exposed via both ``data`` and ``points`` in Blender 5.3): a dense mesh's shape keys hold millions.
                 "ShapeKey": frozenset({"data", "points"})}
_VIEW_NAMES = frozenset().union(*ELEMENT_VIEWS.values(), {"data"})


def _element_view(rna, name):
    """Whether collection ``name`` of struct ``rna`` is an element view (read only for the few view names)."""
    if name in ELEMENT_VIEWS.get(getattr(rna, "identifier", None), ()):
        return True
    base = rna if name == "data" else None
    while base is not None:  # FloatAttribute -> Attribute: an RNA struct's declared base chain.
        if getattr(base, "identifier", None) == "Attribute":
            return True
        base = getattr(base, "base", None)
    return False


def _collection_kind(prop):
    """COLLECTION, or IDS: a collection whose declared item type is an ID (a curve's materials)."""
    base = getattr(prop, "fixed_type", None)  # Every RNA collection declares one; host stand-ins may not.
    while base is not None and base.identifier != "ID":
        base = base.base
    return "COLLECTION" if base is None else "IDS"


def link_fields(rna, *, group=False):
    """(identifier, kind, property) of every pointer and collection a link walk reads, in RNA order.

    Only these declarations can contain dependency edges. Scalar/array values
    are checked by their existing owners; fetching them in a link walk adds
    work (and getter calls) without yielding links. Nor can element views
    (``test_blender_borrowed_materials_closure`` proves their item types are leaves).
    """
    fields = []
    for name, prop in property_declarations(rna, group=group).items():
        kind = prop.type
        if (kind not in ("POINTER", "COLLECTION") or (name in _RNA_SKIP and not (group and prop.is_runtime))
                or skips_fingerprint_read(prop)):
            continue
        if kind == "COLLECTION":
            if not group and name in _VIEW_NAMES and _element_view(rna, name):
                continue
            kind = _collection_kind(prop)
        fields.append((name, kind, prop))
    return tuple(fields)


def _group_link_fields(rna):
    return link_fields(rna, group=True)


def group_link_fields(rna):
    return exact_fence.table("group_links", rna, _group_link_fields, registered=True)


_PLACEHOLDER_TYPES = frozenset({"UnknownType", "AnyType"})


def link_free_classifier(types, subtyped=None):
    """``free(prop)``: whether collection ``prop``'s items can hold no ID link at any depth, from the declarations.

    An item type is link free when no registered RNA type derives from it (a collection item is its refined type, so
    a base without pointers says nothing about its subtypes, e.g. Modifier) and every property it declares, outside
    ``_RNA_SKIP``, is a value or a collection of link-free items. A particle's hair keys are; a type in a cycle is
    not (unproven). A link walk then never iterates them; they still yield every value to the fingerprint, and
    custom-property admission still reads their elements.

    ``subtyped(identifier)``: whether any registered type derives from it; by default ``types`` (``bpy.types``) is
    scanned once for this classifier. A placeholder item type (``UnknownType``, ``AnyType``: the items' real types
    are not declared, as for a shape key's points) is never proven free.
    """
    if subtyped is None:
        bases = set()
        for name in dir(types):
            try:
                rna = getattr(getattr(types, name), "bl_rna", None)
            except Exception:  # A type that cannot be built is not a base of anything readable here.
                continue
            base = getattr(rna, "base", None)
            while base is not None:
                bases.add(base.identifier)
                base = base.base
        subtyped = bases.__contains__
    memo = {}

    def free_type(rna):
        identifier = rna.identifier
        if identifier in _PLACEHOLDER_TYPES:
            return False
        if identifier not in memo:
            memo[identifier] = False  # In progress: a cycle is not proven free.
            memo[identifier] = not subtyped(identifier) and all(
                (prop.identifier in _RNA_SKIP and not getattr(prop, "is_runtime", False))
                or prop.type not in ("POINTER", "COLLECTION") or skips_fingerprint_read(prop)
                or (prop.type == "COLLECTION" and getattr(prop, "fixed_type", None) is not None
                    and _collection_kind(prop) == "COLLECTION" and free_type(prop.fixed_type))
                for prop in property_declarations(rna).values())
        return memo[identifier]

    def free(prop):
        fixed = getattr(prop, "fixed_type", None)
        return fixed is not None and free_type(fixed)

    return free


def python_subtyped(types, primed):
    """``subtyped`` for link_free_classifier from the Python classes of ``types`` (``bpy.types``): any subclass of an
    identifier's class. ``bpy.types`` builds a type's class on first access, so the first call per process (``primed``
    a one-slot list) touches every name. A class Python registers later is a subclass at once; a struct C creates at
    run time (generated node or operator property structs) has its class only once accessed, and none of those is a
    collection item type of scene data. An unknown identifier counts as subtyped (not proven free)."""
    if not primed[0]:
        for name in dir(types):
            try:
                getattr(types, name)
            except Exception:  # A type that cannot be built derives from nothing readable here.
                continue
        primed[0] = True

    def subtyped(identifier):
        cls = getattr(types, identifier, None)
        if not isinstance(cls, type):
            return True
        return bool(type.__subclasses__(cls))

    return subtyped
