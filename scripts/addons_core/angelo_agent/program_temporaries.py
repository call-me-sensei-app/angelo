# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary objects inside one program: parts joined into another, cutters deleted, sources converted away.

A person building one object from parts in Blender makes the parts, joins them into the first, deletes a boolean
cutter once the boolean is applied, and converts a text or curve without keeping it. Until 2.2.0 a program refused
all three when the object was one it had made itself (object_join of a $alias source, object_delete of a $alias,
object_convert of a $alias without keep_original), so a model spent extra programs and rounds finding another way,
and a turn could end with nothing built. Recorded in the build-accuracy runs (develop set, 2026-11-26): Opus 5.5
planter (both trials, a joined part and a cutter deleted after use) and Gemini 4 Carbon counter, lamps (both trials),
planter and shelf.

An object the program made and then removes this way is *used up*: it leaves the stage at that point of the program,
as Blender deletes it then, so commit never links it and no approval names it (``deleted_references`` lists existing
objects only; ``program_commit_scope`` approves exactly those). Every later reference to it is refused, in the spec
before staging (``program_spec``) and on the stage (``StagedActionContext.resolve``). Only an object nothing else
still needs is used up: one whose data a surviving linked copy shares, or that has children, is refused in words
that say what to do instead.
"""

from .program_holders import holders
from .refusal_codes import RefusalError

CONSUMED = "consumed"  # extras: the $aliases this program used up, in order.
USED_OBJECTS = "used_up_objects"  # extras: private name on the stage -> the $alias it was (stage_words).
USED_UP = ("%s is used up earlier in this program (joined into another object, deleted, or converted without "
           "keep_original); it no longer exists, so target the object that holds it now")
# Records kernels keep per object reference (see their modules); a used-up alias leaves each.
_PER_REFERENCE = ("memberships", "collections", "linked_duplicates", "live_names", "posed_bones", "posed_channels")


def removed_references(operation):
    """Every object an operation removes: object_delete's target, object_join's sources and, without
    keep_original, object_convert's source (existing handles and this program's $aliases alike)."""
    kind, params = operation['kind'], operation.get('parameters') or {}
    if kind == 'object_delete':
        return (operation['target'],)
    if kind == 'object_join':
        return tuple(params.get('sources', ()))
    return (params['source'],) if kind == 'object_convert' and not params.get('keep_original', True) else ()


def consumed_references(operation):
    """The objects this program made that ``operation`` uses up (its removed $aliases)."""
    return tuple(reference for reference in removed_references(operation) if reference.startswith('$'))


def used_up(extras, reference):
    return reference in extras.get(CONSUMED, ())


def require_consumable(context, reference, obj, kind):
    """Refuse using up ``reference`` while a surviving object of this program still needs it."""
    consumed = context.extras.get(CONSUMED, ())
    sharers = sorted(alias for alias, source in context.extras.get("linked_duplicates", {}).items()
                     if source == reference and alias not in consumed)
    if sharers:
        raise RefusalError("%s SHARED_DATA: %s shares the data of %s (a linked copy made earlier in this program); "
                           "make full copies (linked: false), or use the copies up first"
                           % (kind, ", ".join(sharers[:4]), reference), code='VALIDATION')
    if obj.children:
        raise RefusalError("%s CHILDREN: %s has child objects; unparent them first, or use them up first"
                           % (kind, reference), code='VALIDATION')
    rows = holders(context, obj, set(context.extras.get(USED_OBJECTS) or ()))
    if rows:
        held = ", ".join(sorted(words for words, _ in rows)[:4])
        if all(actionable for _, actionable in rows):
            raise RefusalError("%s OBJECT_IN_USE: %s uses %s (a camera focus, a bevel or taper, a curve to follow, a "
                               "particle or node instance, the scene camera or a timeline marker); clear that first"
                               % (kind, held, reference), code='VALIDATION')
        # A keeper no kernel can address (an ID nothing holds, a scene pointer no kernel sets): advice to clear it
        # could never work (break-it F2 be5cff256e9 N-3).
        raise RefusalError("%s OBJECT_IN_USE: %s uses %s, and this program cannot clear that; keep %s instead of "
                           "using it up" % (kind, held, reference, reference), code='VALIDATION')


def consume(context, reference, kind):
    """Take the staged object of ``reference`` (an alias of this program) off the stage, as Blender deletes it.

    It leaves the stage's collection, so no evaluation, check or commit sees it again, and takes a private name, so
    its name is free at once; it stays one of the stage's own IDs (a fake user keeps it through a file-backed
    suspension) until the stage ends or commit's cleanup frees it with the stage's other unused IDs. Freeing it here
    left the stage's depsgraph holding it until its next rebuild: the next audit read a freed ID and Blender crashed
    (VM run of test_blender_program_temporaries, 2026-11-27). A plain copy made from it keeps the memberships it
    recorded and follows its source's own source; each per-reference record drops the alias.
    """
    import uuid
    from .action_object_management import require_deletable
    from .program_names import CLAIMS, USED
    obj = context.resolve(reference)
    require_consumable(context, reference, obj, kind)
    require_deletable(context, obj, kind)
    extras = context.extras
    sources = extras.get("duplicate_sources", {})
    origin = sources.pop(reference, None)
    for alias, source in list(sources.items()):
        if source == reference:
            if origin is None:
                del sources[alias]
            else:
                sources[alias] = origin
    for key in _PER_REFERENCE:
        table = extras.get(key)
        if isinstance(table, dict):
            table.pop(reference, None)
    (extras.get("visibility") or {}).get("objects", {}).pop(reference, None)
    claims = extras.get(CLAIMS)
    if claims:
        claims.pop(obj.name, None)
    del context.aliases[reference]
    for collection in tuple(obj.users_collection):
        collection.objects.unlink(obj)
    # Blender's delete takes it out of its parent's children and nulls pointers to it; Object.children reads every
    # object in Main, and the serialized stage audit walks dead used-up IDs' data (e.g. a deleted camera's DOF focus).
    import bpy
    from .program_dependencies import _embedded_links
    obj.parent = None
    for user in bpy.data.user_map(subset={obj}).get(obj, ()):
        if user == obj or isinstance(user, (bpy.types.Scene, bpy.types.Collection)):
            continue
        for holder, prop, target in list(_embedded_links(user)):
            if target == obj and not prop.is_readonly:
                setattr(holder, prop.identifier, None)
    obj.use_fake_user = True
    obj.name = USED + uuid.uuid4().hex[:12]
    context.topology_versions.pop(obj, None)
    extras.setdefault(CONSUMED, []).append(reference)
    extras.setdefault(USED_OBJECTS, {})[obj.name] = reference
