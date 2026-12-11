# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Folders an agent script was refused writing, named to the person on a card and never to a model.

Modelled directly on ``share_refusal_notice`` (doc/angelo/write_roots.rst):

* Reads ``_angelo_guard.writes_refused()`` (native C) or falls back to the Python stand-in
  (``script_confinement._hook["writes_refused"]``), never while confined.
* Attributes refusals to the originating chat via ``call_key`` (``<chat id>/<call id>``) and
  ``attributed(call_key)``.
* Appends ``person_only`` notice cards (never visible to models, handoff or external apps):
  - Grantable refusal: offers the button ``"Allow writing in {folder} for this chat"``, which records an
    identity-checked write grant in ``context_folder_grants`` (inside the click's C grant scope) and
    republishes write roots synchronously.
  - Non-grantable refusal: explains why no grant can help (inner rule, hidden entry or config base),
    with no grant button.

No ``bpy``: host-testable.
"""

import contextlib
import os
import sys
import threading
import unicodedata
import uuid
from typing import NamedTuple

from . import ui_text
from .ui_text import notice

REFUSED = ui_text.WRITE_REFUSED
ALLOW_BUTTON = ui_text.WRITE_ALLOW_BUTTON
NON_GRANTABLE = ui_text.WRITE_NON_GRANTABLE
ALLOWED = ui_text.WRITE_ALLOWED
FOLDER_CHANGED = ui_text.WRITE_FOLDER_CHANGED
TEMPLATES = (REFUSED, NON_GRANTABLE)
ALL_TEMPLATES = (REFUSED, NON_GRANTABLE, ALLOWED, FOLDER_CHANGED)
ALLOW_ACTION = "notice_write_root_allow"


def is_write_notice(row):
    """True when ``row`` is a person-only write-refusal notice or its grant-outcome notice."""
    if not isinstance(row, dict) or row.get("role") != "system":
        return False
    if row.get("person_only") is not True or row.get("notice") is not True:
        return False
    recipe = row.get("i18n")
    return isinstance(recipe, (list, tuple)) and bool(recipe) and recipe[0] in ALL_TEMPLATES

SHOWN = 3          # Cards added at most per check (latest last).
NAME = 80          # Characters a shown folder path keeps at most.
BUTTON_NAME = 40   # Characters the button's short folder label keeps at most.
ELLIPSIS = "…"
MAX_OFFERS = 256
MAX_OWED_CHATS = 64
MAX_PER_CHAT = 16
MAX_UNOWNED = 16


class Refusal(NamedTuple):
    serial: int
    call_key: str
    folder: str
    identity: object   # (st_dev, st_ino) or None
    grantable: bool
    recursive: bool


class Offer(NamedTuple):
    offer_id: str
    chat_id: str
    folder: str
    real: str
    identity: object   # (st_dev, st_ino) or None
    recursive: bool


_lock = threading.Lock()
_named = [0]      # Highest serial already consumed in this process.
_owed = {}        # chat_id -> list[Refusal], latest last, not yet named.
_unowned = []     # Refusals without a chat id, not yet named.
_offers = {}      # offer_id -> Offer (in-process binding from button click to refused folder/identity).


def _guard():
    from . import script_confinement
    return script_confinement._guard


def _standin_reader():
    from . import script_confinement
    hook = script_confinement._hook
    return hook.get("writes_refused") if hook else None


def _valid_identity(value):
    return value is None or (isinstance(value, tuple) and len(value) == 2
                             and type(value[0]) is int and type(value[1]) is int)


def _concrete_identity(value):
    """True only for a concrete non-zero ``(st_dev, st_ino)`` directory identity (OP1-20)."""
    return (isinstance(value, tuple) and len(value) == 2
            and type(value[0]) is int and type(value[1]) is int and value[1] != 0)


def _parse_refusal(item):
    if not (isinstance(item, tuple) and len(item) == 6):
        return None
    serial, call_key, folder, ident, grantable, recursive = item
    if (type(serial) is not int or not isinstance(call_key, str)
            or not isinstance(folder, str) or not folder
            or not _valid_identity(ident)
            or type(grantable) is not bool or type(recursive) is not bool):
        return None
    return Refusal(serial, call_key, folder, ident, grantable, recursive)


def refusals():
    """Validated ``[Refusal, ...]`` from native C or Python stand-in, or ``[]`` while confined/unavailable."""
    from . import script_confinement
    guard = _guard()
    read = getattr(guard, "writes_refused", None) if guard is not None else None
    if read is not None:
        try:
            if guard.confined():
                return []
            raw = read()
        except Exception:   # noqa: BLE001 - refused or failed read names nothing.
            return []
    else:
        read = _standin_reader()
        if read is None:
            return []
        try:
            if script_confinement.confined():
                return []
            raw = read()
        except Exception:   # noqa: BLE001 - refused or failed read names nothing.
            return []
    if not isinstance(raw, (list, tuple)):
        return []
    parsed = []
    for item in raw:
        entry = _parse_refusal(item)
        if entry is not None:
            parsed.append(entry)
    return parsed


def shown_name(text, limit=NAME):
    """Sanitize control, format and separator characters as U+FFFD and bound length to ``limit``."""
    cleaned = "".join("\ufffd" if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in str(text))
    return cleaned if len(cleaned) <= limit else cleaned[:limit - 1] + ELLIPSIS


def shown_path(path, limit=NAME):
    """Sanitize a folder path and elide from the left so the leaf folder name always stays visible."""
    cleaned = "".join("\ufffd" if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in str(path))
    return cleaned if len(cleaned) <= limit else ELLIPSIS + cleaned[-(limit - 1):]


def folder_label(folder):
    """Concise folder display name for the grant button pill."""
    stripped = str(folder).rstrip("/\\")
    base = os.path.basename(stripped) if stripped else str(folder)
    return shown_name(base or str(folder), limit=BUTTON_NAME)


def _add(bucket, more, *, limit=None):
    for entry in more:
        bucket[:] = [item for item in bucket if not (item.folder == entry.folder and item.grantable == entry.grantable)]
        bucket.append(entry)
    if limit is not None and len(bucket) > limit:
        del bucket[:-limit]


def _chat_of(call_key):
    return call_key.split("/", 1)[0] if isinstance(call_key, str) and call_key else ""


def _collect(default_chat=""):
    """Consume fresh refusals not read yet, attributing by ``call_key`` or ``default_chat`` under ``_lock``."""
    items = refusals()
    if not items:
        return
    with _lock:
        fresh = [item for item in items if item.serial > _named[0]]
        if not fresh:
            return
        _named[0] = max(item.serial for item in items)
        for item in fresh:
            chat = _chat_of(item.call_key) or default_chat
            if chat:
                if chat not in _owed and len(_owed) >= MAX_OWED_CHATS:
                    _owed.pop(next(iter(_owed)), None)
                target = _owed.setdefault(chat, [])
                _add(target, (item,), limit=MAX_PER_CHAT)
            else:
                _add(_unowned, (item,), limit=MAX_UNOWNED)


@contextlib.contextmanager
def attributed(call_key):
    """Around one agent script's run: refusals made during it are owed to ``call_key``'s chat."""
    _collect()
    try:
        yield
    finally:
        _collect(_chat_of(call_key))


def unnamed(chat_id, *, include_unowned=False):
    """Refusals owed to ``chat_id`` (optionally including unowned refusals), latest last (taken once)."""
    _collect()
    with _lock:
        items = list(_owed.pop(chat_id, ()))
        if include_unowned and _unowned:
            _add(items, _unowned)
            _unowned.clear()
    return items


def _canonical_real(folder):
    try:
        return os.path.realpath(str(folder))
    except (OSError, ValueError):
        return str(folder)


def _register_offer(chat_id, refusal):
    offer_id = uuid.uuid4().hex[:16]
    offer = Offer(offer_id, chat_id, refusal.folder, _canonical_real(refusal.folder),
                  refusal.identity, refusal.recursive)
    with _lock:
        _offers[offer_id] = offer
        while len(_offers) > MAX_OFFERS:
            oldest = next(iter(_offers))
            _offers.pop(oldest, None)
    return offer_id


def row(refusal, *, chat_id=""):
    """Build the person-only notice card row for one ``Refusal``."""
    entry = refusal if isinstance(refusal, Refusal) else _parse_refusal(refusal)
    if entry is None:
        raise TypeError("expected a Refusal 6-tuple")
    # OP1-19 & OP1-20: NEVER register a grant offer for unattributed refusals or missing/zero directory identities.
    if (entry.grantable and chat_id and _chat_of(entry.call_key) == chat_id
            and _concrete_identity(entry.identity)):
        offer_id = _register_offer(chat_id, entry)
        return {"role": "system", "notice": True, "person_only": True, "write_refusal_id": offer_id,
                **notice(REFUSED, folder=shown_path(entry.folder))}
    return {"role": "system", "notice": True, "person_only": True,
            **notice(NON_GRANTABLE, folder=shown_path(entry.folder))}


def _append_person_row(controller, item):
    with controller.lock:
        messages = controller.state["messages"]
        messages.append(item)
        controller._touched(len(messages) - 1)


def note(controller, *, include_unowned=None):
    """Add person-only refusal card(s) to ``controller``'s chat for unshown write refusals."""
    if getattr(controller, "hosted_in_worker", False):
        return False
    chat_id = controller.state["id"]
    if include_unowned is None:
        ui = sys.modules.get(f"{__package__}.ui")
        active = getattr(ui, "_controller", None)
        take_unowned = (active is None or controller is active)
    else:
        take_unowned = bool(include_unowned)
    items = unnamed(chat_id, include_unowned=take_unowned)
    if not items:
        return False
    with controller.lock:
        messages = controller.state["messages"]
        for item in items[-SHOWN:]:
            messages.append(row(item, chat_id=chat_id))
            controller._touched(len(messages) - 1)
    return True


def drain(controllers=None, *, active_controller=None):
    """Deliver pending write refusals to their originating chats (handles deferred writes in idle chats, MUST-6)."""
    _collect()
    with _lock:
        if not _owed and not _unowned:
            return False
        pending_chats = tuple(_owed)
    ui = sys.modules.get(f"{__package__}.ui")
    if controllers is None:
        mapping = getattr(ui, "_controllers", None)
        controllers = tuple(mapping.values()) if isinstance(mapping, dict) else ()
    preferred = active_controller if active_controller is not None else getattr(ui, "_controller", None)
    by_id, first_non_worker, worker_ids = {}, None, set()
    for ctrl in controllers:
        if ctrl is None:
            continue
        state = getattr(ctrl, "state", None)
        cid = state.get("id") if isinstance(state, dict) else None
        if getattr(ctrl, "hosted_in_worker", False):
            if cid:
                worker_ids.add(cid)
            continue
        if cid:
            by_id[cid] = ctrl
            if first_non_worker is None:
                first_non_worker = ctrl
    if worker_ids:
        with _lock:
            for cid in worker_ids:
                _owed.pop(cid, None)
    active = (preferred if preferred is not None and not getattr(preferred, "hosted_in_worker", False)
              and preferred in by_id.values() else first_non_worker)
    delivered = False
    for cid in pending_chats:
        ctrl = by_id.get(cid)
        if ctrl is not None and note(ctrl, include_unowned=False):
            ctrl.version += 1
            delivered = True
    with _lock:
        has_unowned = bool(_unowned)
    if has_unowned and active is not None and note(active, include_unowned=True):
        active.version += 1
        delivered = True
    return delivered


def _already_granted(controller, offer):
    """Check C-ledger grants matching canonical path, identity AND effective recursive scope (MUST-5)."""
    from . import context_folder_host, grant_authority, write_grants_store
    store = context_folder_host._store(controller, load=False)
    if store is None or not _concrete_identity(offer.identity):
        return False
    records = getattr(store, "_write_grants", {}).get(offer.chat_id) or ()
    for rec in records:
        if (rec["real"] == offer.real
                and (rec["device"], rec["inode"]) == offer.identity
                and (rec["recursive"] or not offer.recursive)):
            expected = write_grants_store.write_value(rec["real"], rec["device"], rec["inode"], rec["recursive"])
            if grant_authority.value(grant_authority.CONTEXT_FOLDERS,
                                     write_grants_store.write_key(offer.chat_id, rec["id"])) == expected:
                return True
    return False


def card_offer(controller, message):
    """Return ``(offer_id, button_folder_label)`` if ``message``'s grant button still stands, else ``None``."""
    if controller is None or getattr(controller, "hosted_in_worker", False):
        return None
    offer_id = message.get("write_refusal_id")
    if not isinstance(offer_id, str) or not offer_id:
        return None
    with _lock:
        offer = _offers.get(offer_id)
    if offer is None or offer.chat_id != controller.state.get("id") or not _concrete_identity(offer.identity):
        return None
    if _already_granted(controller, offer):
        return None
    return offer_id, folder_label(offer.folder)


def _drop_matching_offers(chat_id, offer_id, real=None, identity=None, recursive=False):
    with _lock:
        _offers.pop(offer_id, None)
        if real is not None and _concrete_identity(identity):
            stale = [oid for oid, item in _offers.items()
                     if item.chat_id == chat_id and item.real == real and item.identity == identity
                     and (recursive or not item.recursive)]
            for oid in stale:
                _offers.pop(oid, None)


def allow(controller, offer_id):
    """The person's click on ``Allow writing in {folder} for this chat``: grant in C + republish roots."""
    from . import context_folder_host, write_grants_store, write_roots
    if controller is None or getattr(controller, "hosted_in_worker", False) or not isinstance(offer_id, str):
        return False
    chat_id = controller.state.get("id")
    with _lock:
        offer = _offers.get(offer_id)
    if offer is None or not chat_id or offer.chat_id != chat_id:
        return False
    label = folder_label(offer.folder)
    if not _concrete_identity(offer.identity):
        _drop_matching_offers(chat_id, offer_id)
        _append_person_row(controller, {"role": "system", "notice": True, "person_only": True,
                                        **notice(NON_GRANTABLE, folder=shown_path(offer.folder))})
        controller.version += 1
        return False
    store = context_folder_host.grants(controller.store.directory)
    try:
        store.grant_write(chat_id, offer.folder, recursive=offer.recursive, expected_identity=offer.identity)
    except PermissionError as error:
        if not _grant_guard.said_refusal(error):
            print("Angelo: could not save write grant:", error)
        return False
    except write_grants_store.NonGrantableFolderError:
        _drop_matching_offers(chat_id, offer_id)
        _append_person_row(controller, {"role": "system", "notice": True, "person_only": True,
                                        **notice(NON_GRANTABLE, folder=shown_path(offer.folder))})
        controller.version += 1
        return False
    except write_grants_store.WriteGrantLimitError:
        return False
    except (ValueError, OSError):
        _drop_matching_offers(chat_id, offer_id)
        _append_person_row(controller, {"role": "system", "notice": True, "person_only": True,
                                        **notice(FOLDER_CHANGED, folder=label)})
        controller.version += 1
        return False
    _drop_matching_offers(chat_id, offer_id, offer.real, offer.identity, offer.recursive)
    write_roots.on_grant_change(chat_id, controller=controller, grants_store=store)
    _append_person_row(controller, {"role": "system", "notice": True, "person_only": True,
                                    **notice(ALLOWED, folder=label)})
    controller.version += 1
    return True


def forget_chat(chat_id):
    """Drop pending refusal offers and unshown refusals for a deleted chat."""
    if not chat_id:
        return
    with _lock:
        _owed.pop(chat_id, None)
        stale = [oid for oid, item in _offers.items() if item.chat_id == chat_id]
        for oid in stale:
            _offers.pop(oid, None)


def clear_unowned():
    """Drop unattributed refusals across document boundaries so project A's refusals never surface in project B."""
    with _lock:
        _unowned.clear()


def clear_all():
    """Drop all pending refusals and offers on add-on unregister (keeping monotonic ``_named`` cursor)."""
    with _lock:
        _owed.clear()
        _unowned.clear()
        _offers.clear()


def _reset_for_tests():
    with _lock:
        _named[0] = 0
        _owed.clear()
        _unowned.clear()
        _offers.clear()


from . import grant_guard as _grant_guard  # noqa: E402
allow = _grant_guard.entry(allow)
