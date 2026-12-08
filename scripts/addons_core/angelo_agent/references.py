# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Selected files and native images: private snapshots and provider hand-over."""

import base64
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import owned_paths, pdf_text, thread_start
from .image_proof import digest, url_digest
from .reference_errors import NO_TEXT_NOTE, ImageMissing, ReferencePending  # noqa: F401  (also ``references.``)
from .refusal_codes import coded
from .ui_text import n_

MAX_IMAGES = 4
MAX_TOOL_IMAGES = 6
MAX_BYTES = 5 * 1024 * 1024
MAX_FILE_BYTES = 20 * 1024 * 1024
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
TEXT_TYPES = frozenset({".txt", ".md", ".rst", ".py", ".json", ".csv", ".yaml", ".yml", ".obj", ".mtl", ".svg", ".gltf"})
ASSET_TYPES = frozenset({".blend", ".glb", ".fbx", ".stl"})
FILE_TYPES = frozenset(MIME) | TEXT_TYPES | ASSET_TYPES | {".pdf"}
FILE_FILTER = ";".join("*" + suffix for suffix in sorted(FILE_TYPES))
PDF_SECONDS = pdf_text.SECONDS
# What angelo_read_reference returns while a PDF it reads is extracted off Blender's main thread.
PDF_PENDING_NOTE = ("This PDF's text is being extracted off Blender's main thread (up to 30 s); "
                    "call angelo_read_reference again for it. Nothing else is needed.")


# Files whose text needs a reader this install must carry: suffix -> (whether it is here, the person's reason on
# the file's chip, the model's error). ``content`` refuses with the model's and ``problem`` shows the person's, from
# this one table, so the chip and what the agent reads never disagree (chat-surface audit: a PDF whose text could
# not be read was reported only to the model). PDFs are read by the bundled pypdf (``pdf_text``), so this fails
# only on a damaged install.
UNREAD = n_("This file's text couldn't be read. Attach a text copy or pictures of its pages instead.")
LOCKED = n_("This PDF is locked or protected, so its text can't be read. Attach an unlocked copy or pictures of "
            "its pages instead.")
NO_TEXT = n_("This PDF has no text to read; it may be scanned. Attach pictures of its pages instead.")
MISSING_READER = n_("This PDF's text can't be read because Angelo's PDF reader is missing. Reinstall Angelo, or "
                    "attach pictures of its pages instead.")
NEEDS_READER = {".pdf": (lambda: pdf_text.available(), MISSING_READER, pdf_text.MISSING_ERROR)}
# A file's own failure (``pdf_text.Unreadable.code``) -> the person's reason on its chip; any other is UNREAD.
PERSON = {"encrypted": LOCKED, "empty": NO_TEXT}
_FOUND = {}   # suffix -> (found, when checked): a chip is drawn every frame; the files are looked at every 2 s at most.


def _missing(suffix, cached=False):
    """A read probes availability; drawing uses only the last known answer, never the filesystem."""
    need = NEEDS_READER.get(suffix)
    if need is None:
        return None
    if not cached:
        _FOUND[suffix] = (bool(need[0]()), time.monotonic())
    return need if _FOUND.get(suffix, (None, 0.0))[0] is False else None


def refresh_readers(reset=False):
    """Refresh outside drawing and return changed; reset clears this installation cache on unregister."""
    if reset:
        _FOUND.clear()
        return False
    changed, now = False, time.monotonic()
    for suffix, (found, when) in tuple(_FOUND.items()):
        if found is None or now - when > 2.0:
            _missing(suffix)
            changed |= found != _FOUND[suffix][0]
    return changed


class TextFailure(str):
    """A file's cached extraction failure (``ReferenceStore.content``): the error it raises again, with the person's
    reason for its chip in ``person`` (a message id)."""

    person = UNREAD

    @classmethod
    def of(cls, message, person=None):
        failure = cls(message)
        failure.person = person or UNREAD
        return failure


def image_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("Select a PNG, JPEG or WebP image")


class ReferenceStore:
    def __init__(self, root, session_id, image_limit=MAX_BYTES):
        self.directory = Path(root) / "references" / str(uuid.UUID(session_id))
        self.image_limit = image_limit
        self._texts = {}      # (stem, size, mtime_ns) -> extracted text, or its TextFailure.
        self._extracting = {}  # The same keys -> threading.Event, while another thread extracts that file.
        self._lock = threading.Lock()
        self._observations = {}

    def import_images(self, paths, existing=()):
        if not paths or len(existing) + len(paths) > MAX_IMAGES:
            raise ValueError("Attach up to four files per message")
        # Validate every input before writing any, so a failed picker submission
        # doesn't leave a half-attached selection.
        loaded = []
        for source in paths:
            source = Path(source)
            if not source.is_file() or source.is_symlink():
                raise ValueError("Choose a regular image file, not a link")
            suffix = source.suffix.lower()
            if suffix not in FILE_TYPES:
                raise ValueError("Supported attachments: images, text/code, PDF and Blender/3D assets")
            limit = self.image_limit if suffix in MIME else MAX_FILE_BYTES
            with source.open("rb") as handle:
                data = handle.read(limit + 1)
            if not data or len(data) > limit:
                raise ValueError(f"Images are limited to {self.image_limit // (1024 * 1024)} MiB; other reference files to 20 MiB")
            if suffix in MIME:
                suffix = image_type(data)
            elif suffix in TEXT_TYPES:
                try:
                    data.decode("utf-8-sig")
                except UnicodeError as error:
                    raise ValueError("Text references must be UTF-8") from error
            loaded.append((source.name[:160], data, suffix))
        owned_paths.require_writable(self.directory).mkdir(parents=True, exist_ok=True, mode=0o700)   # C first.
        snapshots = []
        try:
            for name, data, suffix in loaded:
                path = self.directory / (str(uuid.uuid4()) + suffix)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                snapshots.append({"path": str(path), "name": name, "mime": MIME.get(suffix, "application/octet-stream"),
                                  "kind": "image" if suffix in MIME else "text" if suffix in TEXT_TYPES else "pdf" if suffix == ".pdf" else "asset",
                                  "id": path.stem, "bytes": len(data)})
        except Exception:
            for reference in snapshots:
                Path(reference["path"]).unlink(missing_ok=True)
            raise
        for reference in snapshots:   # Off this (often the main) thread, so the chip can warn before sending.
            if reference["kind"] == "pdf":
                try:
                    self.content(reference, block=False)
                except (OSError, ValueError):   # Pending, unreadable or missing: problem() and the turn say so.
                    pass
        return snapshots

    def new_observation(self, name, *, data=None):
        """Reserve a private generated view; write ``data`` via its exclusive fd (Windows: dir ACL, no O_NOFOLLOW)."""
        owned_paths.require_writable(self.directory).mkdir(parents=True, exist_ok=True, mode=0o700)   # C first.
        path = self.directory / (str(uuid.uuid4()) + '.png')
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        from .reference_images import write_reserved
        write_reserved(path, fd, data)
        return {"path": str(path), "id": path.stem, "name": name, "mime": "image/png", "kind": "image", "bytes": len(data or b"")}

    def discard_observation(self, reference):
        self._observations.pop(reference.get('id'), None)
        path = self._own_file(reference)
        if not path.is_symlink():
            uuid.UUID(path.stem)
            owned_paths.require_writable(path).unlink(missing_ok=True)

    def remember_observation(self, reference, camera):
        self.checked_path(reference)
        self._observations[reference['id']] = dict(camera)
        # Each camera may own a 768-square native depth buffer. Bound that
        # memory (~34 MiB for depth and silhouette at maximum resolution), not just the number of PNGs.
        while len(self._observations) > 12:
            self._observations.pop(next(iter(self._observations)))

    def observation_camera(self, identity):
        # Runtime-only camera authority. Restart/old observations require a
        # fresh native view; user attachments and arbitrary JSON are not cameras.
        camera = self._observations.pop(identity, None)
        if camera is None:
            raise ValueError('Take a fresh native sculpt view in this chat before targeting its pixels')
        self._observations[identity] = camera  # Keep an actively reused comparison baseline alive.
        return dict(camera)

    def tool_images(self, result):
        """Only admitted native observation UUIDs, never arbitrary output paths."""
        records = result.get('views', [])
        # Three views, or angelo_view's six reference pairs (view_spec.MAX_PAIRS), each one picture.
        if not isinstance(records, list) or len(records) > MAX_TOOL_IMAGES:
            raise ValueError('A native observation returns at most %d images' % MAX_TOOL_IMAGES)
        for record in records:
            self.checked_path(record)
        return records

    def attached_image(self, reference_id):
        """The file of an image in this conversation's folder by its id (an attachment's reference_id).

        Only a canonical UUID and this folder's own regular PNG, JPEG or WebP file of at most the image
        limit; ValueError otherwise (``ImageMissing`` while no such file is there), never a path of the caller's
        making.
        """
        try:
            stem = str(uuid.UUID(reference_id))
        except (ValueError, AttributeError, TypeError):
            raise ValueError("Not an image reference_id") from None
        for suffix in sorted(MIME):
            path = self.directory / (stem + suffix)
            if path.is_symlink() or not path.is_file():
                continue
            if path.stat().st_size > self.image_limit:
                raise ValueError("That image is larger than the %d MiB an attachment may be"
                                 % (self.image_limit // (1024 * 1024)))
            return path
        raise ImageMissing("No image with that reference_id is attached to this conversation")

    def _own_file(self, reference):
        """The record's file inside THIS conversation's folder, located by its file name.

        A record's stored folder is not trusted: it is the absolute folder at
        attach time, which changes when the state folder moves (as the
        pre-rename state folder did, see state_migration). Only the name is
        used, so no record can point outside this folder.
        """
        name = Path(str(reference.get("path", ""))).name
        if not name or name in {".", ".."}:
            raise coded(ValueError("This image reference is unavailable; attach it again"), "VALIDATION")
        return self.directory / name

    def checked_path(self, reference):
        path = self._own_file(reference)
        if path.is_symlink() or not path.is_file():
            raise coded(ValueError("This image reference is unavailable; attach it again"), "VALIDATION")
        uuid.UUID(path.stem)
        if path.suffix not in FILE_TYPES or path.stat().st_size > (self.image_limit if path.suffix in MIME else MAX_FILE_BYTES):
            raise coded(ValueError("Invalid image reference"), "VALIDATION")
        return path

    def codex_inputs(self, references):
        return [{"type": "localImage", "path": str(self.checked_path(r))} for r in references if r.get("mime") in MIME.values()]

    def claude_inputs(self, references):
        return [{"type": "image", "source": {"type": "base64", "media_type": MIME[path.suffix],
                 "data": base64.b64encode(path.read_bytes()).decode("ascii")}}
                for r in references if r.get("mime") in MIME.values() for path in [self.checked_path(r)]]

    def content(self, reference, *, block=True):
        """The reference's text ('' for images and assets), extracted once per file, failures included.

        Cached by file identity (snapshot name, size, modification time), so a
        PDF whose extraction failed or timed out is not tried again every turn;
        an attachment is a fresh snapshot. A missing PDF reader or an OS
        error is not the file's failure and is not cached. ``block=False``
        (Blender's main thread) never reads a PDF itself: a PDF not extracted
        yet starts its extraction on a background thread and raises
        ``ReferencePending``.
        """
        path = self.checked_path(reference)
        stat = path.stat()
        key, pdf = (path.stem, stat.st_size, stat.st_mtime_ns), path.suffix == ".pdf"
        missing = _missing(path.suffix) if key not in self._texts else None
        if missing is not None:
            raise ValueError(missing[2])
        with self._lock:
            running = None if key in self._texts else self._extracting.get(key)
            start = key not in self._texts and running is None
            if start:
                running = self._extracting[key] = threading.Event()
        if start and pdf and not block:
            try:
                thread_start.start(threading.Thread(target=self._extract, args=(key, path, running),
                                                    name="Angelo PDF text", daemon=True),
                                   lambda: self._unstarted(key, running))
            except RuntimeError:   # No thread to extract on: not extracting, so a later read starts it again.
                raise ReferencePending(PDF_PENDING_NOTE) from None
            _redraw_when_set(running)
        elif start:
            error = self._extract(key, path, running)
            if error is not None:
                raise error
        if running is not None and not running.wait(PDF_SECONDS * 2 if block else 0):
            raise ReferencePending(PDF_PENDING_NOTE)
        value = self._texts.get(key)
        if value is None:   # Another thread's read ended on an OS error, which is not cached.
            raise ReferencePending(PDF_PENDING_NOTE) if not block else ValueError(
                "This reference couldn't be read; try again or attach it again")
        if isinstance(value, TextFailure):
            raise ValueError(str(value))
        return value

    def problem(self, reference):
        """Why ``reference``'s content can't reach the agent, as a message id for the person (its chip), else None:
        the reader its kind needs is missing (``NEEDS_READER``), or its text was already found unreadable (the
        failure's own reason: locked, no text, unreadable). Never extracts or blocks: what is not known yet is no
        problem; ``import_images`` starts a PDF's extraction at once, so its chip learns before the message is sent."""
        try:
            suffix, identity = Path(reference["path"]).suffix, Path(reference["path"]).stem
        except (KeyError, TypeError):
            return None
        missing = _missing(suffix, cached=True)
        if missing is not None:
            return missing[1]
        with self._lock:
            failed = next((value.person for key, value in self._texts.items()
                           if key[0] == identity and isinstance(value, TextFailure)), None)
        return failed

    def _unstarted(self, key, event):
        with self._lock:
            if self._extracting.get(key) is event:
                del self._extracting[key]
        event.set()

    def extracting(self):
        """Whether any file's text is being extracted on another thread."""
        with self._lock:
            return bool(self._extracting)

    def _extract(self, key, path, event):
        """Extract on this thread, caching the text or the file's own failure; an OS error is returned, uncached."""
        value = error = None
        try:
            value = _file_text(path)
        except ValueError as failure:   # pdf_text.Unreadable's code names the person's reason.
            value = TextFailure.of(str(failure), PERSON.get(getattr(failure, "code", None)))
        except subprocess.TimeoutExpired:
            value = TextFailure.of("Extracting this PDF's text timed out after %d s; attach readable text or page "
                                   "images instead" % PDF_SECONDS)
        except OSError as failure:
            error = failure
        finally:
            with self._lock:
                if value is not None:
                    self._texts[key] = value
                self._extracting.pop(key, None)
            event.set()
        return error

    def prime(self, messages):
        """Extract the PDFs these messages attached (provider worker, before a turn connects).

        The tool read then finds them without extracting on Blender's main
        thread. Missing or failing files never block an unrelated message.
        """
        for message in messages:
            for reference in message.get("references", ()):
                if reference.get("kind") == "pdf":
                    try:
                        self.content(reference)
                    except (OSError, ValueError):
                        pass

    def prompt_context(self, references):
        """Each attached file's excerpt for a turn. A file whose text cannot be read (a scanned or locked PDF)
        says why in its own entry: one unreadable file never fails the turn the others go with."""
        parts = []
        for reference in references:
            try:
                path = self.checked_path(reference)
                if path.suffix in MIME:
                    continue
                value = self.content(reference)
            except (OSError, ValueError) as error:   # An OSError's text names the file: its private path. Never.
                why = (error.strerror or "it couldn't be read") if isinstance(error, OSError) else str(error)[:300]
                parts.append({"reference": reference.get("id"), "name": reference["name"], "kind": reference.get("kind"),
                              "error": why})
                continue
            parts.append({"reference": path.stem, "name": reference["name"], "kind": reference.get("kind"),
                          "text_excerpt": value[:12000], "text_length": len(value),
                          "truncated": len(value) > 12000})
        return parts

    def read(self, reference, start=0, length=32000, *, block=True):
        try:
            value = self.content(reference, block=block)
        except ReferencePending as pending:
            return {"reference": reference.get("id"), "name": reference["name"], "kind": reference.get("kind"),
                    "ready": False, "note": str(pending)}
        if not value:   # Never the snapshot's path: it is in the private state folder, which no script may open.
            self.checked_path(reference)
            return {"reference": reference.get("id"), "name": reference["name"], "kind": reference.get("kind"),
                    "bytes": reference["bytes"], "note": NO_TEXT_NOTE}
        return {"reference": reference.get("id"), "text": value[start:start + length], "text_length": len(value),
                "start": start, "truncated": start + length < len(value)}

    def remove(self, reference):
        path = self.checked_path(reference)
        owned_paths.require_writable(path).unlink()
        with self._lock:
            for key in [key for key in self._texts if key[0] == path.stem]:
                del self._texts[key]


def _redraw_when_set(event, interval=0.1):
    """Redraw the chats once a background read settles, so its chip shows the outcome without waiting for input.

    Only Blender's main thread registers the timer (a worker thread's read, ``prime``, redraws nothing), and the
    timer only polls ``event``: the reading thread never touches ``bpy``. Without Blender there is nothing to redraw.
    """
    if threading.current_thread() is not threading.main_thread():
        return
    try:
        import bpy
        register = bpy.app.timers.register
    except (ImportError, AttributeError):
        return

    def poll():
        if not event.is_set():
            return interval
        _redraw_chats()
        return None
    register(poll, first_interval=interval)


def _redraw_chats():
    import bpy
    from . import console, live_windows
    for window in live_windows.windows(bpy.context.window_manager):
        for area in live_windows.areas(window):
            if console.is_chat(area):
                area.tag_redraw()


def _file_text(path):
    """A reference file's text: UTF-8 text, a PDF's through the bundled reader (``pdf_text``: first 64 pages, at most
    30 s, no OCR, never on Blender's main thread), or '' for others."""
    if path.suffix in TEXT_TYPES:
        return path.read_text(encoding="utf-8-sig")[:1000000]
    if path.suffix != ".pdf":
        return ""
    # No PDF scripts, browsing, OCR or automatic scene import are performed.
    return pdf_text.extract(path)


def codex_result_images(context, result):
    """Pack pictures without claiming delivery (``record_codex_result`` records the written ones)."""
    records = context.references.tool_images(result)
    items = [{"type": "inputImage", "imageUrl": "data:" + record.get("mime", "image/png") + ";base64," + base64.b64encode(
        context.references.checked_path(record).read_bytes()).decode("ascii")} for record in records]
    return items


# What the providers call. ``context`` is the request's RuntimeContext (or a test's stand-in without the hooks).

def _record(context, records, staged):
    record = getattr(context, "record_images", None)
    if callable(record):
        record(records, staged)


def claude_inputs(context, references):
    """Image blocks of a Claude round's message, recorded for the provider turn that accepts it."""
    _record(context, references, True)
    return context.references.claude_inputs(references)


def codex_inputs(context, attachments):
    """The local images of a Codex turn's first message, recorded for the provider turn that accepts it.

    On a runtime that reports its model input (``image_proof``) each image is expected by the SHA-256 of its
    file instead: the runtime reads that file, and reports its bytes (or, re-encoded, their source's).
    """
    from .request_path import expected, proving
    items = context.references.codex_inputs(attachments)
    if proving(context) is None:
        _record(context, attachments, True)
    else:
        images = [record for record in attachments if record.get("mime") in MIME.values()]
        expected(context, images, [digest(context.references.checked_path(record).read_bytes()) for record in images])
    return items


def record_codex_result(context, result, content, *, scope, params, delivery_owner=None):
    """Record a successful tool-result write: expected by content where the runtime reports model input, else
    unconfirmed (never claiming model image delivery)."""
    # Code mode can return these URLs without calling image(). Neither tool
    # completion nor later model output proves forwarding; only the runtime's
    # report of the bytes it sent does (image_proof). Without it a successful
    # send remains unconfirmed.
    from .request_path import expected, proving
    with scope.lock:
        if delivery_owner is not None and (scope.delivery_owner is not delivery_owner
                                          or not delivery_owner.current(getattr(context, "host", None))):
            return
        urls = [item.get("imageUrl") for item in content if item.get("type") == "inputImage"]
        if not urls or not scope.matches(context, params, allow_completed=True):
            return
        records = [record for record in context.references.tool_images(result)
                   if isinstance(record, dict) and str(record.get("mime", "")).startswith("image/")]
        digests = [url_digest(url) for url in urls] if proving(context) is not None else []
        if len(digests) == len(records) and all(digests):
            # The SHA-256 of the exact bytes each returned data URL carries, paired in packing order.
            expected(context, records, digests)
            return
        record = getattr(context, "record_unconfirmed_images", None)
        if callable(record):
            record(context.references.tool_images(result))
