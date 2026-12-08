# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the chat's file tools write, as the person knows it: a saved .blend's chat writes in that file's folder
(``ui``: its ``FileWorkspace`` is the .blend's folder), an unsaved one's in the chat's own folder.

Approval cards name the place in these words, never "the file workspace", Angelo's own word for it (2.2.0 UI/UX audit
FX-3: the engine and web export cards said "in the file workspace"). Each card keeps a whole sentence per place, so
every language words the place in its own grammar (``test_native_step_truth``)."""

from pathlib import Path

from .ui_text import iface_, plural_


def in_blend_folder(controller=None):
    """Whether ``controller``'s (default: the shown chat's) file tools write in the saved .blend's folder."""
    try:
        if controller is None:
            from .ui import get_controller
            controller = get_controller()
        return Path(controller.files.root).resolve() != Path(controller.workspace).resolve()
    except Exception:  # noqa: BLE001 - no chat (a host test, a closing window): the chat's own folder.
        return False


def taken(relative, controller=None):
    """Whether ``relative`` (a file tool's admitted relative path) names a file that already exists where the chat
    writes: an export then writes a new file next to it, never over it, and its card says so (2.2.0 UI/UX audit FX-2:
    the card named one file and the result another). Display only: the write itself picks its free name."""
    try:
        if controller is None:
            from .ui import get_controller
            controller = get_controller()
        from .files import relative_path
        return (Path(controller.files.root) / relative_path(relative)).exists()
    except Exception:  # noqa: BLE001 - no chat, or a path the tool will refuse: nothing to say about it.
        return False


def approval_message(name, args):
    """The workspace file tools' approval copy, with a whole sentence for each location."""
    saved = in_blend_folder()
    if name == "angelo_write_file":
        size = len(args["content"].encode("utf-8"))
        if saved:
            body = plural_(size, "Save {count:,} byte of text in your .blend file's folder.",
                           "Save {count:,} bytes of text in your .blend file's folder.")
        else:
            body = plural_(size, "Save {count:,} byte of text in this chat's own folder.",
                           "Save {count:,} bytes of text in this chat's own folder.")
        return {"title": iface_("Write {path}", path=args["path"]), "body": body,
                "warning": iface_("Existing contents will be replaced. Restoring a snapshot reverts this file; "
                                  "Undo doesn't.")}
    body = (iface_("Remove this file from your .blend file's folder.") if saved else
            iface_("Remove this file from this chat's own folder."))
    return {"title": iface_("Delete {path}", path=args["path"]), "body": body,
            "warning": iface_("A copy is kept, so restoring a snapshot brings the file back. Undo doesn't.")}
