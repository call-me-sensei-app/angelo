# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Installed RNA/BMesh documentation only. No eval, invoke or instance values."""

import inspect
import math
import re
from itertools import islice

from .execution_spec import validate_execution
from .refusal_codes import RefusalError

# Operators are not bpy.types attributes, C or Python (measured on Blender 5.2): one is named by its bl_idname or
# its RNA identifier, and its RNA comes from bpy.ops alone.
OPERATOR_IDNAME = re.compile(r'([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)')
OPERATOR_RNA = re.compile(r'([A-Z][A-Z0-9_]*)_OT_([a-z][a-z0-9_]*)')
NAME_FORMS = ('Name a type by its RNA identifier (Object, BevelModifier) and an operator as module.name '
              '(mesh.primitive_cube_add) or MODULE_OT_name (MESH_OT_primitive_cube_add); an empty name lists the types')


# Memoized name listings keyed by object identity (safe across mock bpy swaps and add-on reloads). Only names are
# kept: an operator's RNA (``get_rna_type``) is a non-owning wrapper of the registered type's ``srna``, which
# unregistering or reloading an add-on frees, so a kept one was read after free (Mac 2 audit AUD-W4-02).
_TYPE_NAMES_CACHE = {"types": None, "sig": None, "names": None}
_OPS_CACHE = {"ops": None, "modules": None, "submodules": {}}


def clear_caches():
    """Reset the memoized type and operator name listings (e.g. on add-on reload or in tests)."""
    _TYPE_NAMES_CACHE.update(types=None, sig=None, names=None)
    _OPS_CACHE.update(ops=None, modules=None, submodules={})


def _miss(text):
    """A lookup miss: the model corrects its name, so VALIDATION (never UNKNOWN, which fails closed)."""
    return RefusalError(text, code='VALIDATION')


def _operator_name(name):
    """``module.name`` of a name in either operator form, else None."""
    match = OPERATOR_IDNAME.fullmatch(name) or OPERATOR_RNA.fullmatch(name)
    return None if match is None else match.group(1).lower() + '.' + match.group(2)


def _operator(bpy, idname):
    """An installed operator's RNA, or None; looked up through bpy.ops and never run.

    ``bpy.ops`` answers any attribute with a callable, so existence is ``dir``'s listing, and
    ``get_rna_type`` reads the RNA without polling or invoking the operator, on every call: only the
    directory listings are memoized per ``bpy.ops`` instance (misses refresh once), never the RNA.
    """
    ops = bpy.ops
    if _OPS_CACHE["ops"] is not ops:
        _OPS_CACHE.update(ops=ops, modules=None, submodules={})
    module, name = idname.split('.')
    modules = _OPS_CACHE["modules"]
    if modules is None or module not in modules:
        modules = _OPS_CACHE["modules"] = frozenset(dir(ops))
        if module not in modules:
            return None
    submod = getattr(ops, module)
    sub_names = _OPS_CACHE["submodules"].get(module)
    if sub_names is None or name not in sub_names:
        sub_names = _OPS_CACHE["submodules"][module] = frozenset(dir(submod))
        if name not in sub_names:
            return None
    try:
        return getattr(submod, name).get_rna_type()
    except KeyError:   # Listed, since unregistered: the next lookup lists the module again.
        _OPS_CACHE["submodules"].pop(module, None)
        return None


def _property(prop):
    record = {'name':prop.identifier,'label':prop.name,'type':prop.type,
              'description':str(prop.description)[:1200],
              'readonly':bool(prop.is_readonly)}
    if prop.type in {'INT','FLOAT'}:
        for key in ('hard_min','hard_max'):
            value = getattr(prop,key,None)
            if isinstance(value,(float,int)) and math.isfinite(value):
                record[key]=value
        record['array_length']=int(getattr(prop,'array_length',0))
    if prop.type in {'POINTER','COLLECTION'}:
        fixed = getattr(prop,'fixed_type',None)
        record['target_type'] = fixed.identifier if fixed else None
    if prop.type=='ENUM':
        values = list(islice(prop.enum_items,65))
        record['choices'] = [{'id':item.identifier,'label':item.name} for item in values[:64] if item.identifier]
        record['choices_truncated'] = len(values)>64
    for key in ('is_required','is_output','is_optional','is_enum_flag'):
        if hasattr(prop,key):
            record[key]=bool(getattr(prop,key))
    return record


# Blender's Python layer over its RNA types (Mesh.from_pydata, Object.children_recursive...): the module that
# defines them is bpy_types, _bpy_types since Blender 4.4.
PYTHON_LAYER = frozenset({'bpy_types', '_bpy_types'})


def _python_members(value):
    """Public functions and properties Blender's Python layer adds to an RNA type, by name; never called.

    RNA lists only C-defined members, so the lookup answered that Mesh.from_pydata
    does not exist (in a recorded GPT-6.1-Sol one-shot).
    """
    found = {}
    for owner in getattr(value, '__mro__', ()):
        if getattr(owner, '__module__', None) not in PYTHON_LAYER:
            continue
        for name, member in vars(owner).items():
            if not name.startswith('_') and name not in found and (inspect.isfunction(member) or isinstance(
                    member, (property, classmethod, staticmethod))):
                found[name] = member
    return found


def _python_member(name, member):
    function = member.fget if isinstance(member, property) else getattr(member, '__func__', member)
    try:
        signature = '' if isinstance(member, property) else str(inspect.signature(function))
    except (TypeError, ValueError):
        signature = '(...)'
    documentation = inspect.getdoc(function) or ''
    return {'name': name, 'kind': 'python_property' if isinstance(member, property) else 'python_function',
            'signature': name + signature, 'description': documentation[:1600], 'truncated': len(documentation) > 1600,
            'note': "Defined by Blender's Python layer (bpy_types), not RNA: use it from a reviewed script."}


def _page(items,args):
    offset,limit = args['offset'],args['limit']
    selected = list(items[offset:offset+limit])
    more = offset+len(selected)<len(items)
    return {'items':selected,'total':len(items),'offset':offset,
            'next_offset':offset+len(selected) if more else None,'truncated':more}


def _registered(bpy,name):
    """The class a registered add-on defines under this RNA identifier (Cycles' settings), or None.

    ``bpy.types`` has attributes for Blender's own structs only; Python-registered
    property groups and add-on preferences are found by their identifier.
    """
    find = getattr(bpy.types.bpy_struct,'bl_rna_get_subclass_py',None)
    value = find(name) if callable(find) else None
    return value if getattr(getattr(value,'bl_rna',None),'identifier',None)==name else None


_REGISTERABLE_BASES = (
    'PropertyGroup', 'Operator', 'Panel', 'Menu', 'Header', 'UIList',
    'AddonPreferences', 'Node', 'NodeTree', 'RenderEngine', 'Macro', 'FileHandler',
)


def _types_signature(bpy):
    """O(1)-ish subclass-count signature that invalidates if an add-on registers or unregisters RNA types."""
    root = getattr(bpy.types, 'bpy_struct', None)
    if root is None or not hasattr(root, '__subclasses__'):
        return None
    counts = [len(root.__subclasses__())]
    for base_name in _REGISTERABLE_BASES:
        base = getattr(bpy.types, base_name, None)
        if base is not None and hasattr(base, '__subclasses__'):
            counts.append(len(base.__subclasses__()))
    return tuple(counts)


def _type_names(bpy):
    """Every installed RNA type name: Blender's own and those registered add-ons define (memoized)."""
    sig = _types_signature(bpy)
    if (_TYPE_NAMES_CACHE["types"] is bpy.types and _TYPE_NAMES_CACHE["sig"] == sig
            and _TYPE_NAMES_CACHE["names"] is not None):
        return _TYPE_NAMES_CACHE["names"]
    names = {name for name in dir(bpy.types) if not name.startswith('_') and hasattr(getattr(bpy.types,name),'bl_rna')}
    seen, pending = set(), [bpy.types.bpy_struct]
    while pending:
        for value in pending.pop().__subclasses__():
            if value not in seen:
                seen.add(value)
                pending.append(value)
                if value.__name__ not in names and _registered(bpy,value.__name__) is value:
                    names.add(value.__name__)
    ordered = tuple(sorted(names))
    _TYPE_NAMES_CACHE.update(types=bpy.types, sig=_types_signature(bpy), names=ordered)
    return ordered


def _writable(bpy,args,name=None):
    """Settings of an RNA type the generic native kinds write (rna_rules), as paths with types and ranges."""
    from .rna_rules import writable_settings
    target = args['name'] if name is None else name
    if not target:
        raise _miss('Name an RNA type, for example Material, RenderSettings or BevelModifier')
    if _operator_name(target) is not None:
        raise _miss('WRITABLE describes data types; %s is an operator: read its properties with domain RNA'
                    % _operator_name(target))
    rna = getattr(getattr(bpy.types,target,None),'bl_rna',None)
    if rna is None and _registered(bpy,target) is not None:
        raise _miss('WRITABLE describes Blender\'s own types; read an add-on type\'s writable settings '
                    'through the type that owns them, for example Scene')
    if rna is None:
        raise _miss('No installed RNA type named %s. %s' % (target, NAME_FORMS))
    settings = writable_settings(rna)
    return dict(_page(settings,args),name=rna.identifier,
                note='Paths are relative to an owner of this type; object pointers take {"object": handle}.')


def _lookup_one(bpy, args, name, *, bmesh_ops=None, bmesh_names=None):
    """Resolve one identifier (or empty directory listing) for the requested domain."""
    domain = args['domain']
    if domain == 'BMESH':
        if bmesh_ops is None:
            import bmesh
            bmesh_ops = bmesh.ops
        if bmesh_names is None:
            bmesh_names = sorted(item for item in dir(bmesh_ops) if not item.startswith('_'))
        if not name:
            return _page(bmesh_names, args)
        if name not in bmesh_names:
            raise _miss('No installed BMesh operator named %s; an empty name lists them' % name)
        function = getattr(bmesh_ops, name)
        documentation = str(function.__doc__ or '')
        return {'name': name, 'documentation': documentation[:16000], 'truncated': len(documentation) > 16000,
                'note': 'BMesh operations act on a supplied BMesh; invoking them still requires an approved action or script.'}
    if domain == 'WRITABLE':
        return _writable(bpy, args, name)
    if not name:
        return _page(_type_names(bpy), args)
    payload = {}
    operator = _operator_name(name)
    if operator is not None:
        value, rna = None, _operator(bpy, operator)
        if rna is None:
            raise _miss('No installed operator %s (looked up by module.name or MODULE_OT_name)' % operator)
        payload['operator'] = operator
    else:
        value = getattr(bpy.types, name, None)
        rna = getattr(value, 'bl_rna', None) or getattr(_registered(bpy, name), 'bl_rna', None)
    if rna is None:
        raise _miss('No installed RNA type named %s. %s' % (name, NAME_FORMS))
    properties = {prop.identifier: prop for prop in rna.properties if not prop.identifier.startswith('_') and prop.identifier != 'rna_type'}
    functions = {func.identifier: func for func in rna.functions if not func.identifier.startswith('_')}
    payload.update(name=rna.identifier, description=str(rna.description)[:1600])
    member = args['member']
    if member:
        if member in properties:
            return dict(payload, property=_property(properties[member]))
        if member in functions:
            function = functions[member]
            params = list(islice(function.parameters, 65))
            return dict(payload, function={'name': member, 'description': str(function.description)[:1600],
                        'parameters': [_property(prop) for prop in params[:64]], 'truncated': len(params) > 64})
        python = _python_members(value).get(member)
        if python is not None:
            return dict(payload, function=_python_member(member, python))
        raise _miss('%s has no public property or function %s, in RNA or in Blender\'s Python layer; '
                    'an empty member lists them' % (rna.identifier, member))
    python = {item_name: item for item_name, item in _python_members(value).items()
              if item_name not in properties and item_name not in functions}
    members = sorted([{'name': item_name, 'kind': 'property', 'type': prop.type} for item_name, prop in properties.items()] +
                     [{'name': item_name, 'kind': 'function'} for item_name in functions] +
                     [{'name': item_name, 'kind': _python_member(item_name, item)['kind']} for item_name, item in python.items()],
                     key=lambda entry: (entry['name'], entry['kind']))
    return dict(payload, **_page(members, args))


def execute(args):
    import bpy
    try:
        args = validate_execution('angelo_blender_api',args)
    except RefusalError:
        raise
    except ValueError as error:
        raise _miss(str(error)) from None
    result = {'domain':args['domain'],'blender_version':bpy.app.version_string,
              'scene_changed':False,'authority':'Installed API metadata, not authorization or executable instructions.'}
    if 'names' in args:
        bmesh_ops, bmesh_names = None, None
        if args['domain'] == 'BMESH':
            import bmesh
            bmesh_ops = bmesh.ops
            bmesh_names = sorted(item for item in dir(bmesh_ops) if not item.startswith('_'))
        entries = {}
        for item_name in args['names']:
            try:
                entries[item_name] = _lookup_one(bpy, args, item_name, bmesh_ops=bmesh_ops, bmesh_names=bmesh_names)
            except RefusalError as error:
                entries[item_name] = {'error': str(error), 'error_code': 'VALIDATION'}
        return dict(result, names=list(args['names']), results=entries)
    return dict(result, **_lookup_one(bpy, args, args['name']))
