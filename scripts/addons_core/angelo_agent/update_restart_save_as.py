# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Save and Restart's Save As for an untitled file: the restart's own operator opens the File Browser, so the restart
goes on only when this very save succeeds (``execute`` saves and returns the result) and ends the moment the person
cancels it (``cancel``). No other save, File Browser or Asset Browser counts, and its ``token`` ties it to one restart
(the maintainer's final audit of 2.2.0, P1-13; review of 7dcf445cc78, MUST 1)."""

import os

from bpy.props import BoolProperty, StringProperty
from bpy.types import Operator

BLEND_EXTENSIONS = (".blend", ".ble", ".blend.gz")   # i18n: file extensions (BKE_blendfile_extension_check)
FILE_MAX = 1024   # Blender's path buffer in bytes, its NUL included (BLI_path_utils.hh): every copy of the path.


CUT_MARGIN = 5   # Bytes a cut join can lose more: RNA drops a partial character, up to 5 of one Blender's scanner
                 # reads as 6 bytes long (legacy sequences: string_utf8.cc), which a raw Linux file name can hold.


def fits(path):
    """Whether ``path`` is surely whole, in the bytes Blender writes (the filesystem codec). Blender cuts a directory
    joined with a file name at 1,023 bytes (``BLI_path_join``) and RNA then drops a partial character, so a cut path
    can arrive 1,018 to 1,023 bytes long: any path that long is refused, never one Blender may have shortened."""
    return len(os.fsencode(path)) < FILE_MAX - 1 - CUT_MARGIN


def blend_path(path):
    """``path`` as Blender's own Save As names it (``wm_save_mainfile_check``): kept when it ends in a .blend file
    extension (any case), else its trailing dots dropped and ``.blend`` appended (``BLI_path_extension_ensure``)."""
    return path if path.lower().endswith(BLEND_EXTENSIONS) else path.rstrip(".") + ".blend"


class ANGELO_OT_restart_save_as(Operator):
    bl_idname = "angelo.restart_save_as"
    bl_label = "Save and Restart"   # The save card's button the person pressed; the File Browser's button says it too.
    bl_options = {'INTERNAL'}

    filepath: StringProperty(subtype='FILE_PATH', maxlen=FILE_MAX - 1, options={'SKIP_SAVE'})   # +1: its NUL.
    filter_blender: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    check_existing: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    token: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        if not self.filepath:
            self.filepath = "untitled.blend"   # As Blender's own Save As of an untitled file.
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def check(self, context):
        """Blender runs this whenever the File Browser's name changes, before it shows the Overwrite warning: the
        name gets its extension there, so the warning, the person's confirmation and the write name the same file."""
        path = blend_path(self.filepath)
        if path == self.filepath or not fits(self.filepath) or not fits(path):   # A cut name is never touched.
            return False   # A name too long for Blender's buffer once extended is left as typed: execute refuses it.
        self.filepath = path
        return True

    def execute(self, context):
        from . import update_restart
        if blend_path(self.filepath) != self.filepath or not fits(self.filepath):   # Never shown with its extension,
            update_restart._save_as_refused(self.token)   # or cut at Blender's limit: never written under another name.
            return {'CANCELLED'}
        return update_restart._saved_as(self.token, self.filepath)   # The confirmed path, unchanged.

    def cancel(self, context):
        from . import update_restart
        update_restart._save_as_cancelled(self.token)
