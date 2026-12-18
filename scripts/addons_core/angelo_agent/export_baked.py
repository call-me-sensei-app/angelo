# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's glTF exports with a target's baked material in place of its own, in the file only.

Contract: doc/angelo/long_jobs.rst, "Baked materials at export". A ``BAKE_MAPS`` job that makes its baked material
binds each target to it (``bind``): ``Object.angelo_baked`` holds the material, the source objects and cage the bake
rendered from, whether it baked AO, and a digest of everything the bake read (``export_baked_reads``: the geometry,
attributes and normals of every object it rendered from, the materials and images whose shading it read, the
placements it depended on and, for AO, the geometry within reach). Angelo's glTF exports (the web export and
preview, the engine link's live scene and its write-back) ask ``plan`` which exported objects have a current
binding. Those are written with their baked material in every slot; an object changed since its bake keeps its own
materials and the export says so (``stale``), so stale maps never ship silently, and so does a set whose packing
glTF can't carry (``packing``: Unity's mask map inverts smoothness and Unreal's normal is DirectX, which Blender's
glTF exporter can't write through the material's unpacking nodes and which a glTF reader would flip again). The
person's slots never change: in this session the glTF exporter's ``gather_mesh_materials_hook`` swaps the materials
it writes (``active``, ``substitute``); the engine link's write-back runs in a disposable background Angelo, which
assigns them to its own copy (``engine_link_writeback.CHILD``, from ``plan``'s ``used``).

``plan`` costs one property read per exported object when nothing is bound; the digest is computed only for
bound objects, with one ``Reader`` per export. Main thread only.
"""

from contextlib import contextmanager

from . import edit_tool_hold
import bpy
from bpy.props import BoolProperty, CollectionProperty, IntProperty, PointerProperty, StringProperty


def __getattr__(name):
    if name == "Reader":
        from .export_baked_reads import Reader
        return Reader
    raise AttributeError(name)


def _reader_cls():
    return globals().get("Reader") or __getattr__("Reader")

GLTF_PACKINGS = frozenset({"GLTF", "ORM", "SEPARATE"})   # Packings a glTF file carries as baked (bake_maps_spec).
EXPORT_IDS = frozenset({"angelo_web", "angelo_link", "angelo_link_web"})   # web_export.EXPORT_ID,
# engine_link_assets.EXPORT_ID and web_link_assets.LIVE_EXPORT_ID.
NONE = {"substitutes": {}, "used": [], "stale": [], "nearby": [], "packing": [], "updated": []}   # The option off.
# What a digest describes (``ANGELO_PG_baked.scheme``). 1 (1.0.10): the pixels a bake copies from memory and each
# image's resolved path. A binding of an earlier scheme (0, unset) that reads as stale was made before that, so the
# export names it once as the update's doing (``updated``) rather than as an edit.
SCHEME = 1
_SUBSTITUTES = {}   # session_uid -> baked material, while an Angelo export runs (``active``).
_CURRENT = {}   # session_uid -> verified digest of a current binding of an earlier scheme, for ``_record``.


# One object a high-to-low bake rendered from (``ANGELO_PG_baked.sources``).
class ANGELO_PG_baked_source(bpy.types.PropertyGroup):
    object: PointerProperty(type=bpy.types.Object)


# A target's baked material, its packing preset, the digest of what its bake read and what else it read: its source
# objects and cage, and whether it baked AO (``Object.angelo_baked``). A comment, not a docstring: a property group's
# docstring becomes an interface description.
class ANGELO_PG_baked(bpy.types.PropertyGroup):
    material: PointerProperty(type=bpy.types.Material)
    digest: StringProperty()
    packing: StringProperty()
    own: StringProperty()   # The digest without the AO reach (``export_baked_reads.Reader.digests``).
    sources: CollectionProperty(type=ANGELO_PG_baked_source)
    cage: PointerProperty(type=bpy.types.Object)
    ao: BoolProperty()
    scheme: IntProperty()   # ``SCHEME`` when bound; 0 for a binding made before 1.0.10.


def binding(obj):
    """The object's bound baked material, or None (also when this process never registered the property)."""
    settings = getattr(obj, "angelo_baked", None)
    return None if settings is None else settings.material


def bind(obj, material, digest_, packing, sources=(), cage=None, ao=False, own=""):
    """Bind ``obj`` to its newest baked ``material`` with the ``digest`` its bake read (and ``own``, the same without
    the AO reach), its ``packing`` preset and what the bake read besides the target (``digest``'s ``sources``,
    ``cage`` and ``ao``)."""
    settings = obj.angelo_baked
    settings.material, settings.digest, settings.packing, settings.own = material, digest_, packing, own
    settings.sources.clear()
    for source in sources:
        settings.sources.add().object = source
    settings.cage, settings.ao, settings.scheme = cage, bool(ao), SCHEME


def digest(obj, depsgraph, sources=(), cage=None, ao=False, reader=None):
    """What a bake of ``obj`` (from ``sources``, through ``cage``, with an AO map when ``ao``) read now, as a hex
    string (``export_baked_reads``). ``reader`` shares one export's reads between objects."""
    return digests(obj, depsgraph, sources, cage, ao, reader)[0]


def digests(obj, depsgraph, sources=(), cage=None, ao=False, reader=None):
    """``digest`` and the same without the AO reach: ``(all, own)``."""
    return (reader or _reader_cls()(depsgraph)).digests(obj, list(sources), cage, ao)


# -- export -------------------------------------------------------------------------------------------------------

def plan(objects, depsgraph):
    """Which of ``objects`` export with their baked material: ``{"substitutes": {session_uid: material},
    "used": [(object, material)], "stale": [object], "nearby": [object], "packing": [(object, packing)],
    "updated": [object]}`` (names, in the order given). ``nearby`` are the stale objects whose own inputs are unchanged:
    what changed is geometry within their baked AO's reach. ``updated`` are the stale objects bound before the digest's
    current ``SCHEME``: an export says once that the update reads them as changed."""
    substitutes, used, stale, nearby, packing, updated = {}, [], [], [], [], []
    reader = None
    for obj in objects:
        material = binding(obj) if obj.type == "MESH" else None
        if material is None:
            continue
        if obj.material_slots and all(slot.material == material for slot in obj.material_slots):
            continue   # Already assigned (Use Baked Material): the export writes it as it is.
        if obj.angelo_baked.packing not in GLTF_PACKINGS:
            packing.append((obj.name, obj.angelo_baked.packing))
            continue
        settings = obj.angelo_baked
        reader = reader or _reader_cls()(depsgraph)
        try:
            now, own = digests(obj, depsgraph, [item.object for item in settings.sources], settings.cage,
                               settings.ao, reader)
        except (RuntimeError, TypeError, ValueError, AttributeError, ReferenceError) as error:
            print("Angelo: the baked material of %s could not be checked (%s); its own materials are written"
                  % (obj.name, type(error).__name__))
            now = own = None   # Unknown is stale: the export keeps the object's own materials and says so.
        if now != settings.digest:
            stale.append(obj.name)
            if settings.scheme < SCHEME:
                updated.append(obj.name)   # Before the nearby check: this update reads the AO's reach anew too.
            elif settings.own and own == settings.own:
                nearby.append(obj.name)
            continue
        if settings.scheme < SCHEME and obj.library is None:
            _CURRENT[obj.session_uid] = now   # Current under this scheme too: a later change is an edit (``_record``).
        substitutes[obj.session_uid] = material
        used.append((obj.name, material.name))
    if _CURRENT and not bpy.app.timers.is_registered(_record):
        bpy.app.timers.register(_record, first_interval=0.0)
    return {"substitutes": substitutes, "used": used, "stale": stale, "nearby": nearby, "packing": packing,
            "updated": updated}


@edit_tool_hold.guarded   # Touches Blender data: waits for the person's operation.
def _record():
    """Record ``SCHEME`` on the bindings a plan found current although made before it: their digest already says what
    a bake reads now, so a later change is the person's edit, said as such (``baked_stale``), never the update's.
    After the plan, never inside it (an export's plan writes nothing), and as an ID property write: no depsgraph
    update, so no live preview exports again for it."""
    if bpy.app.is_job_running("RENDER") or bpy.app.is_job_running("OBJECT_BAKE"):
        return 1.0   # A render reads the scene on its own thread: write once it ends.
    pending = dict(_CURRENT)
    _CURRENT.clear()
    for obj in bpy.data.objects:   # Only the binding verified: an undo step may hold another with the same uid.
        if (obj.session_uid in pending and obj.library is None and binding(obj) is not None
                and obj.angelo_baked.digest == pending[obj.session_uid]):
            obj.angelo_baked["scheme"] = SCHEME
    return None


@contextmanager
def active(found):
    """While an Angelo glTF export runs, ``substitute`` swaps the materials of ``found["substitutes"]``."""
    _SUBSTITUTES.clear()
    _SUBSTITUTES.update(found["substitutes"])
    try:
        yield
    finally:
        _SUBSTITUTES.clear()


def substitute(materials, blender_object, export_settings):
    """The glTF exporter's ``gather_mesh_materials_hook`` for Angelo's exports: every slot of a planned object is
    written with its baked material (``materials`` is the exporter's list for this object's mesh)."""
    if not _SUBSTITUTES or export_settings.get("gltf_export_id") not in EXPORT_IDS:
        return
    material = _SUBSTITUTES.get(blender_object.session_uid)
    if material is not None:
        materials[:] = [material] * max(1, len(materials))


def register():
    bpy.utils.register_class(ANGELO_PG_baked_source)
    bpy.utils.register_class(ANGELO_PG_baked)
    bpy.types.Object.angelo_baked = PointerProperty(type=ANGELO_PG_baked)


def unregister():
    del bpy.types.Object.angelo_baked
    bpy.utils.unregister_class(ANGELO_PG_baked)
    bpy.utils.unregister_class(ANGELO_PG_baked_source)
