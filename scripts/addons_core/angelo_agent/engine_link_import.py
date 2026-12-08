# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The working .blend of a linked asset Angelo can't open itself (.glb, .fbx): a new document with the asset imported
by Blender's importer for its kind, saved at the asset's working path (doc/angelo/engine_link.rst, "Saving and working
files"). Main thread; ``engine_link.accept`` runs it in the window the asset opens in.
"""

import os

import bpy

from . import engine_link_assets as assets, engine_link_reads as reads, owned_paths, private_roots, shared_replace


def recheck(asset):
    """At Open: ``asset`` checked again as when its editor named it (``assets.inside``, by identity, with its engine's
    texts), on the timed lookup path (a ``engine_link_reads.Lookup`` under its deadline; late is refused as
    unreadable). An alias in the project retargeted while the request waited, to a file outside it or to Angelo's
    working folder (a hard link included), is refused here, before any byte of it is read. Returns ``(source,
    checked)``: the path the copy is read through (an FBX's ``source_file``, the same file as checked; else the path
    the engine named), and ``engine_link_held.CheckedFile``: the checked file's stat, taken on the file opened at its
    resolved path, and the folder its buffers, images or textures are read beneath with that folder's own stat. Every
    later read is bound to them: the held copy (``engine_link_held.held_copy``), the staged sidecars, both FBX
    importers' texture root, and Blender's read of an asset .blend (``open_blend``). Raises AssetError."""
    lookup = reads.Lookup(lambda: _checked(asset))
    lookup.wait(reads.READ_S + reads.QUICK_S)
    return lookup.value(asset.ident)


def _checked(asset):
    from pathlib import Path
    from . import engine_link_held as held
    adapter = assets.adapter(asset.engine)
    root, path, _parts = assets.inside(asset.project, asset.relative, adapter.REFUSED, asset.ident, adapter.KINDS)

    def refused(code):
        return assets.AssetError(code, asset.ident, adapter.REFUSED[code])

    def within(found):   # In the project, never the working folder.
        return found.is_relative_to(root) and not assets._in_working_folder(root, found)
    # Each identity is taken on what was opened at the resolved path, through no link in any component, so the path
    # whose containment is checked is the one whose file (and folder) every later read is bound to: never a stat of a
    # name a retarget could have moved between the resolution and the stat.
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise refused("missing") from None
    if not within(resolved):
        raise refused("outside")
    try:
        info = held.open_checked(resolved)
    except OSError:
        raise refused("missing") from None
    if held.working_file_link(root, info):   # On the opened file: a hard link made since the lookup counts.
        raise refused("outside")
    source = asset.path if asset.kind != ".fbx" else source_file(asset)
    if source is None:
        raise refused("outside")
    try:   # The folder its buffers, images or textures are read beneath: the one the path its editor named is in.
        folder = Path(source).parent.resolve(strict=True)
    except (OSError, RuntimeError):
        raise refused("missing") from None
    if not within(folder):
        raise refused("outside")
    try:   # Held, and holding the checked file under the source's name: one handle binds the pair.
        folder_info = held.folder_holding(folder, Path(source).name, info)
    except OSError:
        raise refused("outside") from None
    return source, held.CheckedFile(info, folder, folder_info)


def still(source, checked):
    """Whether ``source`` still names the file Open checked (``checked``, its stat): an alias retargeted since reads
    as another file."""
    from .engine_link_held import same_file
    try:
        return same_file(os.stat(source), checked)
    except OSError:
        return False


def checked_digest(source, checked):
    """The digest (``assets.digest``'s) of the checked file's bytes, read through a descriptor that is that file;
    OSError when ``source`` names another file now."""
    import hashlib
    hasher = hashlib.sha256()
    from .engine_link_held import same_file
    with shared_replace.open_file(source) as handle:   # Never refuses the write-back's replace.
        if not same_file(os.fstat(handle.fileno()), checked):
            raise OSError("%s changed since Angelo checked it" % os.path.basename(source))
        for block in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest()


def read_checked(asset, checked, path):
    """In ``load_post`` of an asset .blend's Open: whether the file the load read is the one Open checked, identified on
    Blender's own read descriptor (``document_file_identity.loaded``); a process without that record links nothing (a
    stat of the path now could be of another file than the one read). A working .blend is Angelo's own file: always
    True."""
    if checked is None or asset.kind != ".blend":
        return True
    from . import document_file_identity
    from .engine_link_held import same_file
    found = document_file_identity.loaded(path)
    return found is not None and same_file(found, checked)


def open_blend(path, checked, use_scripts):
    """``wm.open_mainfile`` of an asset .blend that reads only the file Open checked: the open carries its identity
    (``angelo_expect_identity``, ``engine_link_held.identity_text``), so that very load's format check and blend
    reader fail, before reading a byte or replacing the open document, on any other file, and no other load can take
    it. A binary without the property opens as before, and ``read_checked`` refuses to link another."""
    from .engine_link_held import identity_text
    extra = {}
    if "angelo_expect_identity" in bpy.ops.wm.open_mainfile.get_rna_type().properties:
        extra["angelo_expect_identity"] = identity_text(checked)
    return bpy.ops.wm.open_mainfile(filepath=path, use_scripts=use_scripts, **extra)


def current(asset, source, checked):
    """``engine_link_assets.working_is_current`` for Open: the checked file's bytes against the working file's stamp."""
    return os.path.isfile(assets.working_path(asset)) and assets.read_stamp(asset) == checked_digest(source, checked)


def working_file(asset, writing, source=None, checked=None, moved=None, replacing=None):
    """Import ``asset`` from ``source`` (``recheck``'s, with its ``checked``; else checked here, and a plain stat given
    must be the file found) into a new document and save it as its working .blend; returns the operator result. A
    working .blend the asset no longer matches (changed outside Angelo) is kept beside it as ``<name>.previous.blend``
    (said after Open).

    Everything is read from one held input (``engine_link_held``): the checked file's bytes copied into a private
    folder through a descriptor that is that file, a glTF's sidecars read beneath the folder the check held (still
    that folder) through a held handle and staged beside the copy; the reference check, the digest and the importer
    read those, and an FBX's textures come through both importers' held folder, the check's folder, which they
    compare with its identity before reading (``angelo_texture_root_identity``). Anything refused here is refused
    before the document or the working file changes; an FBX folder swapped after its check here is refused by the
    importer, after the document was replaced (doc/angelo/engine_link.rst). ``writing(True/False)`` brackets the
    save, so the link doesn't take it for a person's edit; ``moved()`` is called once the old working file was set
    aside, ``replacing()`` once the document was replaced (its live link ends then, never before a refusal
    made here; the importer's own late FBX refusal comes after it)."""
    from . import engine_link_held as held
    if not isinstance(checked, held.CheckedFile):
        given = checked
        try:
            source, checked = recheck(asset)
        except assets.AssetError as error:
            print("Angelo engine link:", error.english())
            return {'CANCELLED'}
        if given is not None and not held.same_file(checked.info, given):
            print("Angelo engine link: the asset changed since Angelo checked it")
            return {'CANCELLED'}
    with private_roots.TemporaryDirectory("angelo-engine-link-") as scratch:
        private = os.path.join(scratch, "asset")
        os.mkdir(private)
        # The stamp names the bytes the import reads, so it is taken before the import, never after: a digest taken
        # after it could name a version the engine wrote meanwhile, and the next link would open this working .blend
        # as current for it (and its next save write the older import over it). A write after it makes the stamp
        # differ from the file, so the next link imports again.
        try:
            copy, imported = held.held_copy(source, checked, private)
        except OSError as error:   # Unreadable or retargeted now: nothing changed, nothing of another file read.
            print("Angelo engine link:", error)
            return {'CANCELLED'}
        staged = {}
        if asset.kind != ".fbx":
            from .gltf_checks import Refused, check_file
            try:   # Before anything changes: a model referring to files outside its own folder is not imported.
                check_file(copy, self_contained=False)
                staged = held.stage_sidecars(copy, checked)
            except (Refused, held.Refused) as error:
                print("Angelo engine link:", error)
                return {'CANCELLED'}
        identity = None
        if asset.kind == ".fbx":   # The folder the importers will hold, checked before the document changes.
            try:
                held.verify_folder(checked)
            except OSError as error:
                print("Angelo engine link:", error)
                return {'CANCELLED'}
            if held.importers_hold(checked.folder):   # Else (a UNC share) its external textures are left out.
                identity = held.identity_text(checked.folder_info)
        assets.ensure_working_folder(asset)
        # The working file is one C vouched for when the editor named its asset (``assets.inside``), whatever object
        # names it now: a script that reached Python state can't make this replace or save land on a person's file.
        owned_paths.require_writable(asset.editable)
        owned_paths.require_writable(assets.previous_path(asset))
        if os.path.isfile(asset.editable):
            # Refused: raised.
            shared_replace.replace(asset.editable, assets.previous_path(asset), shown=asset.editable)
            if moved is not None:
                moved()
        result = bpy.ops.wm.read_homefile(use_empty=True)
        if "FINISHED" not in result:
            return result
        if replacing is not None:
            replacing()
        try:
            result = import_file(copy, asset.kind, base=str(checked.folder), identity=identity)
        finally:   # Imported or not, nothing in the document names the private folder, which is gone after this.
            _name_originals(private, checked.folder, staged)
        if "FINISHED" not in result:
            return result
    writing(True)
    try:
        result = bpy.ops.wm.save_as_mainfile(filepath=asset.editable, check_existing=False)
    finally:
        writing(False)
    if "FINISHED" in result:
        try:
            assets.write_stamp(asset, imported)
        except OSError as error:   # The open goes on; the next save stamps it (engine_link_saves.written).
            print("Angelo engine link: the working file's stamp could not be written:", error)
    return result


def _name_originals(private, original, staged):
    """Nothing in the document names the private folder once it is gone. An image the importer loaded from a staged
    file (``staged``: staged path -> the project's file; its pixels are packed) and its packed copies name the
    project's file again. Any other image there (a placeholder for a file staging left out: refused, through a link,
    hard-linked) is kept inert: no path (Blender would follow one to the file staging refused), its intended name kept
    as ``angelo_missing_source``."""
    base = os.path.normcase(os.path.normpath(private))
    admitted = {os.path.normcase(os.path.normpath(path)): found for path, found in staged.items()}

    def placed(path):   # (in the private folder, the project's file when it was staged)
        if not path:
            return False, None
        found = os.path.normcase(os.path.normpath(bpy.path.abspath(path)))
        if found != base and not found.startswith(base + os.sep):
            return False, None
        return True, admitted.get(found)
    for image in bpy.data.images:
        inside, found = placed(image.filepath_raw)
        if inside and found is None:
            image["angelo_missing_source"] = os.path.join(
                str(original), os.path.relpath(os.path.normpath(bpy.path.abspath(image.filepath_raw)), private))
        if inside:
            image.filepath_raw = found or ""
        for packed in getattr(image, "packed_files", ()):
            inside, found = placed(packed.filepath)
            if inside:
                packed.filepath = found or ""


def source_file(asset):
    """The FBX path the digest and import read, whose folder is its FOLDER texture root, or None: the asset's folder
    resolved, with its own file name. FOLDER refuses a link in any part of its root, so a folder link is followed
    once, here; a file that is itself a link keeps its folder, beside which the importers find its textures, as
    before. The file's target must still be in the project and not under its working folder by name;
    ``engine_link_assets.inside`` checked it by identity when the editor named it (on the timed lookup path), so a
    link retargeted since to another file that passes both is followed."""
    from pathlib import Path
    root, spelled = Path(asset.project).resolve(), Path(asset.path)
    try:
        folder, target = spelled.parent.resolve(strict=True), spelled.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    for found in (folder, target):
        if not found.is_relative_to(root):
            return None
        parts = found.relative_to(root).parts
        if parts and parts[0].casefold() == assets.WORKING_FOLDER:
            return None
    if not target.is_file():
        return None
    return str(folder / spelled.name)


def import_file(path, kind, base=None, identity=None):
    """Blender's importer for a linked asset's kind, into the current (empty) document; Solid view then shows what
    each imported material's graph shows (``material_display_sync``, as every import does). ``base``: an FBX's
    texture folder, held as its root and the folder its textures resolve beside (a held copy's original's); the
    file's own folder when None. ``identity``: that folder's as Open's check found it; both importers refuse another."""
    from . import material_display_sync as display
    before = display.known()
    if kind == ".fbx":
        from pathlib import Path
        from .fbx_import import import_fbx
        folder = Path(base) if base is not None else Path(path).parent
        result = import_fbx(path, textures="FOLDER", root=folder, base=folder, identity=identity)
    else:
        from .web_export import _addon
        _addon()
        from .gltf_morph import import_options
        result = bpy.ops.import_scene.gltf(filepath=path, **import_options(path))
    if "FINISHED" in result:
        display.sync_added(before)
    return result
