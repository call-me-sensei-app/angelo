# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A picture or model the person gave THIS chat, brought into the scene by Angelo (2.2.0; doc/angelo/agent_chat.rst,
"Using an attachment in the scene").

The chat keeps an attachment as a private snapshot in the agent state folder (``references.ReferenceStore``), which
the script confinement keeps private (script_confinement.rst): a script that opens it is refused, so a picture the
person attached could reach the model's eyes but never the scene (a 2.1.0 user report: a reference picture for a
character). The confinement is unchanged, and no script is ever handed a file. The one route is this tool,
``angelo_attachment_file``:

* ``{reference}``: an attachment of this chat, by its id; ``{path, folder?}``: a picture or model in a folder the
  person attached as context (``attachment_folder``, read on the folder's own thread).
* **Angelo brings it in itself** (``bring_in``, main thread; ``attachment_import``): a picture as a packed image, named
  as ``image``; a model imported into a new collection, its objects named as ``objects``. One Undo step, a scene
  change (its checkpoint first). The result names no file and no path.
* **The private copy** is written to ``<state>/attachment-copies/<chat id>/`` (``copies_folder``), which no script may
  open, read there, and removed once it is in (or refused); the folder goes with the chat (``forget``). Nothing is
  copied into the chat's file workspace, which every chat shares (round-1 break-it review, item 1).
* **Only this chat's files**: ``reference`` is a canonical UUID and must name a file the person attached to this
  conversation (``attached``), read from this chat's own snapshot folder rebuilt for each call (``own_references``).
  Another chat's file, a generated view or any path is refused.
* **What is brought in**: PNG, JPEG and WebP pictures; GLB, binary FBX, OBJ, USD, STL and PLY models, judged by their
  content with the team library's checks. Never a ``.blend`` (it can carry scripts and drivers); a text attachment is
  read with ``angelo_read_reference``.
* **Approval**: Auto runs it without a card (``auto_reason``), Ask shows one naming the file (``card_target``), a
  read-only chat refuses it (``Controller._execute_tool``); a worker chat never runs it. An external app's
  conversation may bring in a file from a human-granted context folder (``{path, folder?}``), never a chat reference
  (``{reference}``).
* ``write_copy`` is a grant entry (``grant_guard.entry``): agent code that calls it is refused.

Model-facing text is English, never translated; the card's text is ``attachment_approvals``'.
"""

import errno
import hashlib
import os
import secrets
import shutil
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import grant_guard, nofollow, owned_paths

TOOL = "angelo_attachment_file"
FOLDER = "attachment-copies"   # In the state folder: <state>/attachment-copies/<chat id>/.
TEMPORARY = ".angelo-attachment-"
# The route in one sentence, where a turn carries attachments (``turn_note``) and in refusals (attachment_refusal).
ROUTE = ("Agent scripts can't open the chat's own copies of attached files (any path shown with an attached picture "
         "is one). To use an attached picture or model in the scene, call angelo_attachment_file {reference}: Angelo "
         "brings it in itself and returns image (a picture packed in bpy.data.images, for a texture, a camera "
         "background or an image empty) or objects (a model imported into a new collection), never a file path. Read "
         "a text file with angelo_read_reference. If you can't see an attached picture or bring a file in, tell the "
         "person before working from it.")
SPEC = {
    "name": TOOL,
    "description": ("Bring a picture or model the person gave THIS chat into the scene; Angelo does it, with one Undo step for a change. "
                    "A picture comes back as image, packed in bpy.data.images; a model (GLB, binary FBX, OBJ, USD, STL, "
                    "PLY) is imported into a new collection and comes back as objects. No file path is returned "
                    "(scripts can't open the chat's copies). reference: an attachment's id; or path (and folder) of "
                    "such a file in a folder attached as context."),
    "inputSchema": {"type": "object", "properties": {"reference": {"type": "string", "maxLength": 36},
                                                     "folder": {"type": "string", "maxLength": 200},
                                                     "path": {"type": "string", "maxLength": 1024}},
                    "additionalProperties": False},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}
NOT_ATTACHED = ("No file with that reference id is attached to this chat; nothing was brought in. Use a reference id "
                "from this chat's attachments.")   # i18n: model-facing
EXTERNAL_REFERENCE_REFUSED = ("External apps can bring files in only from a folder attached to this chat as context "
                              "({path, folder?}), not by chat reference id; nothing was brought in.")   # i18n: model-facing
GONE = "That attachment's file is no longer there; nothing was brought in. Ask the person to attach it again."   # i18n: model-facing
UNAVAILABLE = "The attachment couldn't be read now (%s); nothing was brought in."   # i18n: model-facing
TEXT = ("This attachment is text, not a picture or model; read it with angelo_read_reference {\"reference\": "
        "\"%s\", \"start\": 0, \"length\": 32000}. Nothing was brought in.")   # i18n: model-facing  (its schema)
IMAGE_NOTE = ("image is the packed picture in bpy.data.images[image]; use it for an image empty, a texture node, "
              "or a camera background.")   # i18n: model-facing
IMAGE_STATUS = {
    "created": " A new packed image was added in one Undo step.",
    "repaired": " The existing image was updated for saving and Unpack in one Undo step.",
    "reused": " The existing packed image was reused unchanged.",
}
MODEL_NOTE = "objects are the model's objects, in collection; work on them by name. It is one Undo step."   # i18n: model-facing
TEXT_SUFFIXES = frozenset({".txt", ".md", ".rst", ".py", ".json", ".csv", ".yaml", ".yml", ".mtl", ".svg", ".gltf",
                           ".pdf", ".gpkg", ".geojson", ".kml", ".gpx"})


class Lost(ValueError):
    """A folder copy's grant ended, or the copy was stopped, before it was in: nothing was kept."""


def validate(arguments):
    """The checked arguments (``tool_specs.validate_call``): an attachment's canonical reference id, or a folder file's
    path relative to its attached folder (``attachment_folder.check``), never both and never a path on the disk."""
    if ("reference" in arguments) == ("path" in arguments) or ("folder" in arguments and "path" not in arguments):
        raise ValueError("Name an attachment by its reference id, or a file in an attached folder by its path (and "
                         "folder), not both")
    if "path" in arguments:
        from . import attachment_folder
        return attachment_folder.check(arguments)
    try:
        value = str(uuid.UUID(arguments["reference"]))
    except (ValueError, TypeError, AttributeError, KeyError):
        raise ValueError("Name an attachment by its reference id, not a path or a name") from None
    if value != arguments["reference"]:
        raise ValueError("Name an attachment by its reference id exactly as given")
    return dict(arguments)


def attached(controller, reference):
    """The record of ``reference`` among this chat's attachments (this turn's and every message's), or None. The same
    lookup ``angelo_read_reference`` makes: a file's id is its snapshot's file name."""
    records = list(getattr(controller, "turn_attachments", None) or ()) + [
        record for message in controller.state.get("messages", ()) for record in message.get("references", ()) or ()]
    return next((record for record in records if isinstance(record, dict)
                 and Path(str(record.get("path", ""))).stem == reference), None)


def _state_directory():
    from .ui import state_directory
    return state_directory()


def _chat_id(controller):
    """The chat's own id: its session file's name, which must agree with the chat's state."""
    chat = str(uuid.UUID(str(getattr(getattr(controller, "store", None), "session_id", "") or "")))
    if chat != controller.state.get("id"):
        raise ValueError("The chat's id and its session file disagree")
    return chat


def chat_of(controller):
    """The chat's id for ``own_copy``, or "" (no chat's copies) when its id and session file disagree."""
    try:
        return _chat_id(controller)
    except (ValueError, TypeError, AttributeError):
        return ""


def own_references(controller):
    """This chat's snapshot store, rebuilt for each call from the state folder and the chat's own id, never
    ``controller.references``: a script can change that object's ``directory``, and a record then named a file of
    another folder, such as another chat's transcript (round-1 review, item 3). The record still comes from the chat's
    lists, so only a file in this folder is ever read: a snapshot of this chat. Its row in the saved session file is
    not required, since a turn's first tool runs before the turn's own row is saved (``tool_finalization``); naming
    another chat's id to both values is what the planned helper process closes."""
    from . import references
    return references.ReferenceStore(_state_directory(), _chat_id(controller))


def copies_folder(controller):
    """``<state>/attachment-copies/<chat id>``, made if missing, inside the private state folder (no open root: a script
    can neither read nor write it); refused when it or its parent is a link or it resolves anywhere else."""
    return _copies_folder(_state_directory(), _chat_id(controller))


def _copies_folder(state_directory, chat):
    from . import owned_paths
    state = Path(state_directory)
    parent, folder = state / FOLDER, state / FOLDER / chat
    for part in (parent, folder):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError("The attachment copies folder is a link to another place")
    os.makedirs(owned_paths.require_writable(folder), mode=0o700, exist_ok=True)
    real = folder.resolve(strict=True)
    if real != state.resolve(strict=True) / FOLDER / folder.name or not real.is_dir():
        raise ValueError("The attachment copies folder leads to another place")
    return real


def forget(state_directory, chat_id):
    """The chat's copies folder removed with the chat (``conversations.delete``); a copy is never kept past its import,
    so only one an interrupted call left behind is here."""
    try:
        folder = Path(state_directory) / FOLDER / str(uuid.UUID(str(chat_id)))
    except ValueError:
        return
    from . import owned_paths
    try:   # C first: only a folder Angelo may remove (its private state folder's), never what a link names.
        if folder.is_symlink():
            owned_paths.require_writable(folder).unlink(missing_ok=True)
        else:
            shutil.rmtree(owned_paths.require_writable(folder), ignore_errors=True)
    except OSError:
        pass


@dataclass(frozen=True)
class PrivateCopy:
    path: Path
    identity: tuple


def _copy_path(path, chat, state_directory):
    """Check that the copy is in a private directory owned by this chat."""
    root = Path(state_directory or _state_directory()).resolve(strict=True) / FOLDER
    owner = path.parent.resolve(strict=True)
    folder = owner.parent
    if (folder.parent != root or folder.name != chat or str(uuid.UUID(chat)) != chat
            or owner != path.parent or not owner.name.startswith(TEMPORARY)
            or path.stem != "source" or not owned_paths.owned(owner)):
        raise ValueError("Not an attachment copy")
    return path


def _check_copy_identity(path, owned):
    from .document_file_identity import identity_of

    info = path.lstat()
    identity = identity_of(info)
    if not stat.S_ISREG(info.st_mode) or identity is None or tuple(identity) != owned.identity:
        raise ValueError("Not an attachment copy")


def own_copy(owned, chat, *, state_directory=None):
    """Return this chat's copy only while its name still identifies the created file."""
    if not isinstance(owned, PrivateCopy) or not chat:
        raise ValueError("Not an attachment copy")
    path = owned_paths.require_writable(_copy_path(owned.path, chat, state_directory))
    _check_copy_identity(path, owned)
    return path


def remove_copy(owned, *, state_directory=None):
    """Remove only the file identified by the caller's copy record."""
    if not isinstance(owned, PrivateCopy):
        return
    if not _remove_copy(owned, state_directory):
        from .one_file_cleanup import retain_copy
        retain_copy(owned, state_directory)


def _remove_copy(owned, state_directory):
    try:
        path = _copy_path(owned.path, owned.path.parent.parent.name, state_directory)
        path = owned_paths.require_writable(path)
    except (ValueError, FileNotFoundError):
        return True
    except OSError:
        return False
    try:
        _check_copy_identity(path, owned)
        path.unlink()
    except FileNotFoundError:
        pass  # A previous cleanup can have unlinked the copy before rmdir failed.
    except ValueError:
        return True   # A different file took this name. The receipt grants no cleanup.
    except OSError:
        return False
    return owned_paths.remove_empty_directory(path.parent)


def write_copy(data, suffix, folder, still=None):
    """Create a private copy exclusively, with its identity from the open descriptor."""
    from .document_file_identity import identity_of

    if still is not None and not still():
        raise Lost()
    folder = Path(folder)
    suffix = suffix.lower()[:8]
    name = owned_paths.entry_name("source" + suffix)
    owner = owned_paths.make_dir(folder, TEMPORARY)
    if owner is None:
        owner = owned_paths.require_writable(folder / (TEMPORARY + secrets.token_hex(12) + suffix))
        owner.mkdir(mode=0o700)  # Exclusive. If the name is already occupied, nothing is ours.
        owned_paths.own(owner)
    owner = Path(owner)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    owned = None
    descriptor = None
    try:
        target = _copy_path(owner / name, folder.name, folder.parent.parent)
        descriptor = os.open(owned_paths.require_writable(target), flags, 0o600)
        try:
            identity = identity_of(os.fstat(descriptor))
            if identity is None:
                raise OSError(errno.EIO, "could not identify the attachment copy")
            owned = PrivateCopy(target, tuple(identity))
            with os.fdopen(descriptor, "wb", closefd=False) as handle:
                handle.write(data)
        finally:
            os.close(descriptor)
        own_copy(owned, folder.name, state_directory=folder.parent.parent)
        if still is not None and not still():
            raise Lost()
    except BaseException:
        if descriptor is None:
            owned_paths.remove_empty_directory(owner)  # An occupied entry survives a failed exclusive file open.
        elif owned is None:
            owned_paths.remove_tree(owner)  # The exclusive directory is the creation receipt.
        else:
            remove_copy(owned, state_directory=folder.parent.parent)
        raise
    return owned


def card_target(controller, arguments):
    """The Ask card's label for a direct attachment, with no folder ID."""
    record = attached(controller, arguments.get("reference"))
    return (str(record.get("name") or "")[:200] if record else ""), None


def turn_note(references):
    """The route sentence for a turn that carries attached files, else ''."""
    return "\n\n" + ROUTE if references else ""


def auto_reason(controller, call):
    """None: Auto runs it without a card (the person's own file into the scene, one Undo step)."""
    return None


def _title(name, suffix):
    from . import download_checks
    stem = Path(str(name or "")).stem
    return download_checks._clean(stem + suffix).rsplit(".", 1)[0] or "attachment"


def refused_up_front(controller, call):
    """Whether ``run`` refuses this call from its arguments and this chat's records alone (not attached, gone, a text
    file), so the controller takes no checkpoint for it (review r2 N1). A folder file is read first: never. The verdict
    is kept on the call and ``run`` returns that refusal, so a file restored between this check and the run is never
    brought in without its checkpoint (Codex review of -v18, S)."""
    if getattr(call, "name", None) != TOOL or "reference" not in (call.arguments or {}):
        return False
    call.up_front_refusal = _up_front(controller, call.arguments["reference"])
    return call.up_front_refusal is not None


def _up_front(controller, reference):
    """The refusal of an attachment call its records alone decide, else None (no file is opened)."""
    if getattr(controller, "external_client", ""):
        return {"error": EXTERNAL_REFERENCE_REFUSED, "error_code": "UNSUPPORTED", "scene_changed": False}
    record = attached(controller, reference)
    if record is None:
        return {"error": NOT_ATTACHED, "error_code": "VALIDATION", "scene_changed": False}
    try:
        source = own_references(controller).checked_path(record)
    except (ValueError, OSError):
        return {"error": GONE, "error_code": "UNSUPPORTED", "scene_changed": False}
    if source.suffix.lower() in TEXT_SUFFIXES:
        return {"error": TEXT % reference, "error_code": "UNSUPPORTED", "scene_changed": False}
    return None


def run(controller, call):
    """The call, at its run (``Controller._execute_tool``, main thread). An attachment is brought in here; a folder
    file is read on its own thread (``attachment_folder.start``: None, its result arrives as ``delegate_finished`` and
    the controller brings it in, ``bring_in``). Refusals are results with ``error_code`` and ``scene_changed: false``,
    never raised."""
    if "path" in call.arguments:
        from . import attachment_folder
        return attachment_folder.start(controller, call)
    reference = call.arguments["reference"]
    if getattr(controller, "remote_executor", None) is not None:   # A worker Blender's chat: its scripts run there.
        from . import worker_refusals
        worker_refusals.admit(TOOL, call.arguments)
    refusal = getattr(call, "up_front_refusal", None) or _up_front(controller, reference)   # The checked verdict first.
    if refusal is not None:
        return refusal
    record = attached(controller, reference)
    try:
        source = own_references(controller).checked_path(record)
    except (ValueError, OSError):
        return {"error": GONE, "error_code": "UNSUPPORTED", "scene_changed": False}
    try:
        # Never a wait on what sits at the name (a FIFO swapped in): opened without blocking, read only as a file.
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(nofollow.open(source, flags), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise OSError(errno.EINVAL, "not a file")
            data = handle.read()
        placed = write_copy(data, source.suffix, copies_folder(controller))
    except OSError as error:   # Never the error's file name: it is a private path.
        return {"error": UNAVAILABLE % (error.strerror or "error"), "error_code": "UNSUPPORTED", "scene_changed": False}
    except ValueError as error:   # A link on the way, a folder elsewhere.
        return {"error": UNAVAILABLE % str(error)[:200], "error_code": "UNSUPPORTED", "scene_changed": False}
    return bring_in({"reference": reference, "kind": record.get("kind"), "name": record.get("name"),
                     "_copy": placed, "_sha256": hashlib.sha256(data).hexdigest()}, chat_of(controller),
                    target=getattr(call, "attachment_target", None))


def discard(result):
    """A pending result's private copy removed without bringing it in (its call is gone)."""
    if isinstance(result, dict) and result.get("_copy"):
        remove_copy(result["_copy"])


def bring_in(result, chat=None, *, target=None):
    """A copy's pending result (``_copy``, ``_sha256``) brought into the scene (main thread; ``attachment_import``): the
    tool's result, the copy removed whatever happened. Anything else (an error) comes back as it is. Text an importer
    or Blender wrote (an FBX error names the file it read) never carries the copy's path, its folders or the home
    folder: each is said by name (``attachment_refusal.without_paths``)."""
    if not isinstance(result, dict) or "_copy" not in result:
        return result
    from .attachment_refusal import without_paths
    owned = result["_copy"]
    if not isinstance(owned, PrivateCopy):
        shown = {key: value for key, value in result.items() if not key.startswith("_") and value is not None}
        return dict(shown, error=GONE, error_code="UNSUPPORTED", scene_changed=False)
    copy = owned.path
    named = [(copy, result.get("name") or "the attached file")]
    named += [(parent, "Angelo's private copies") for parent in copy.parents[:3]]
    named.append((copy.parents[3], "Angelo's private folder"))

    def said(value, depth=0):
        if isinstance(value, str):
            return without_paths(value, named)
        if isinstance(value, dict) and depth < 3:
            return {key: said(item, depth + 1) for key, item in value.items()}
        if isinstance(value, list) and depth < 3:
            return [said(item, depth + 1) for item in value]
        return value
    try:
        return said(_brought_in(result, chat, lambda value, limit: without_paths(str(value), named)[:limit], target))
    finally:
        remove_copy(owned)


def _brought_in(result, chat, text, target):
    """``bring_in``'s work; ``text(error, limit)`` is an error's words without a local path, then cut."""
    from . import attachment_import
    from .refusal_codes import refusal_code, refusal_details
    from .team_library_files import ImportFailed, NotImported, Refused
    shown = {key: value for key, value in result.items() if not key.startswith("_") and value is not None}
    try:
        copy, digest = own_copy(result["_copy"], chat), result["_sha256"]
    except (ValueError, OSError):   # Never a file that is not this module's own copy.
        return dict(shown, error=GONE, error_code="UNSUPPORTED", scene_changed=False)
    title = _title(shown.get("name") or "", copy.suffix)
    entered = False
    try:
        facts = attachment_import.inspect(copy)
        if target is None:
            from . import one_file_feedback
            raise one_file_feedback.refuse(NotImported, one_file_feedback.TARGET, code="STALE_CONTEXT")
        entered = True
        if facts["kind"] == "image":
            picture = attachment_import.picture(copy, title, digest, target=target)
            return dict(shown, **picture, note=IMAGE_NOTE + IMAGE_STATUS[picture["image_status"]])
        imported = attachment_import.model(copy, facts, title, target=target)
        if not imported.get("success"):
            return dict(shown, **imported)
        return dict(shown, objects=[row.get("name") for row in imported["objects"]], collection=imported["collection"],
                    object_count=imported["object_count"], types=imported["types"], scene_changed=True,
                    note=MODEL_NOTE, **{key: imported[key] for key in ("removed_for_safety", "scene_settings_kept",
                                                                      "objects_truncated", "changes") if key in imported})
    except (Refused, NotImported) as refusal:
        code, details = refusal_code(refusal), refusal_details(refusal)
        return dict(shown, error=text(refusal, 500), error_code="UNSUPPORTED" if code == "UNKNOWN" else code,
                    scene_changed=False, **({"refusal_details": details} if details else {}))
    except ImportFailed as failure:
        facts = {"scene_changed": False} if failure.scene_unchanged else {"partial_changes_possible": True}
        if failure.native_import:
            facts["native_import"] = failure.native_import
        return dict(shown, error=text(failure, 500), error_code="UNSUPPORTED", **facts)
    except (ValueError, RuntimeError, OSError) as error:
        name = shown.get("name") or "this file"
        return dict(shown, error="Blender couldn't bring %s in (%s)" % (name, text(error, 200)),
                    error_code="UNSUPPORTED",
                    **({"partial_changes_possible": True} if entered else {"scene_changed": False}))


write_copy = grant_guard.entry(write_copy)
