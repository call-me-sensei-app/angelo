# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the team sign-in's refresh token is kept: the OS credential store, never a file.

The same backends as saved API keys (``key_store``: macOS login Keychain,
Windows Credential Manager, Linux Secret Service), with a separate item kind:
service ``ACCOUNT_SERVICE`` and account ``<console id>@<profile>``, where the
console id is derived from the console origin (a development console never
reads the production sign-in) and the profile is the connections profile
(``saved_keys.profile_id``). Two more item kinds hold what every Angelo
process on the computer shares: the coding agents' grant key
(``GRANT_SERVICE``, ``team_grants``) and the latest access token
(``ACCESS_SERVICE``, ``team_access_share``).

``TokenVault`` calls the backend synchronously from the account's worker
threads, never from Blender's main thread, without prompts, each call bounded
by ``TIMEOUT``. Every store call in the process, including the saved-key
worker's, holds ``key_store.STORE_CALLS``, because the macOS Keychain's
interaction switch is process-wide. When the store can't be used, the sign-in
lasts for this session only and ``reason`` says why.

Standard library only; no bpy.
"""

import hashlib
import threading
import uuid

from . import key_store
from .display_text import Text
from .key_store import MUTATION_CONFIRMED, MUTATION_MAYBE, MUTATION_NONE, KeyStoreError
from .managed_policy import DOMAIN
from .ui_text import n_

# Item kinds, named from the bundle identifier (doc/angelo/app_identity.rst).
ACCOUNT_SERVICE = DOMAIN + ".team-sign-in"  # i18n: OS item service name, a stable identifier
ACCOUNT_COMMENT = ("Saved by Angelo to keep you signed in to your Angelo team. "  # i18n: comment stored in the OS item
                   "Signing out deletes this item.")
GRANT_SERVICE = DOMAIN + ".team-grant-key"  # i18n: OS item service name, a stable identifier
GRANT_COMMENT = ("Saved by Angelo: the key its coding agents use with your Angelo team, "  # i18n: OS item comment
                 "shared by its windows. Signing out deletes this item.")
ACCESS_SERVICE = DOMAIN + ".team-access-token"  # i18n: OS item service name, a stable identifier
ACCESS_COMMENT = ("Saved by Angelo: your Angelo team sign-in's current 10-minute access, "  # i18n: OS item comment
                  "shared by its windows. Signing out deletes this item.")
SIGN_IN_LABEL = "Angelo team sign-in"  # i18n: label of the OS item, a stable identifier
TIMEOUT = 10.0
STORE_UNREAD = n_("Angelo couldn't check for a saved team sign-in ({problem}). If you signed in to your Angelo team on "
                  "this computer before, sign in again.")   # At startup: a store that can't be read tells nothing more.
SAVE_FAILED = n_("Angelo couldn't save your team sign-in in {store} ({problem}). You're still signed in in this "
                 "window and Angelo tries again every minute; until then your other Angelo windows wait for it. If "
                 "{store} is locked, unlock it; if your disk is full, free some space. Keep this window open until "
                 "it's saved.")
PROBLEMS = {"approval": n_("the key store needs your approval"), "denied": n_("access was denied"),
            "timeout": n_("the key store didn't respond"),
            # A store that isn't there (Linux without a Secret Service or default keyring): the backend's own words are
            # English, so the person's language says it (a store's other failures keep their own message).
            "unavailable": n_("the key store is unavailable")}
# Fixed fallbacks of a failed call: ``Text``, so the account's problem line translates them where it is shown.
STORE_BUSY = n_("The key store is busy")
STORE_SILENT = n_("The key store didn't respond")
STORE_UNAVAILABLE = n_("The key store is unavailable")
STORE_ERROR = n_("Key store error")
STORE_ERROR_SHORT = n_("key store error")
# A store call of this process that started and outlived its caller's wait still holds ``key_store.STORE_CALLS``:
# every later call would queue behind it for its whole timeout and fail "busy". So from that moment no call is made
# while it runs (``hung``: its done events; ``mutations``: mutations still running, visible across add-on reloads); one
# that outlived the fence (``team_store_fence``) stops calls for the session (``reason``).
STALLED = {"reason": "", "hung": [], "mutations": []}


def stall(reason):
    STALLED["reason"] = STALLED["reason"] or reason


def mutations_running():
    STALLED["mutations"][:] = [event for event in STALLED["mutations"] if not event.is_set()]
    return bool(STALLED["mutations"])


def _stalled():
    STALLED["hung"][:] = [event for event in STALLED["hung"] if not event.is_set()]
    STALLED["mutations"][:] = [event for event in STALLED["mutations"] if not event.is_set()]
    return STALLED["reason"] or (Text(STORE_BUSY) if STALLED["hung"] else "")


def _error_mutation(error, calling, kind):
    """Mutation certainty of a failed backend call: proven not mutated before dispatch, else the backend's own
    certainty (``error.mutated``), defaulting to ``MAYBE`` for timeouts and unexpected errors."""
    if not calling:
        return MUTATION_NONE
    mutated = getattr(error, "mutated", None)
    if mutated in key_store.MUTATIONS:
        return mutated
    if not isinstance(error, KeyStoreError):
        return MUTATION_MAYBE
    return MUTATION_MAYBE if kind == "timeout" else MUTATION_NONE


_NAMESPACE = uuid.UUID("5b4f8a52-1f7e-4c0b-9e3a-6a1d2c7f0b11")  # Angelo team sign-in items.


def account_name(console_url, profile):
    return "%s@%s" % (uuid.uuid5(_NAMESPACE, console_url), profile)


def open_backend(environ, platform, background, service=ACCOUNT_SERVICE, comment=ACCOUNT_COMMENT):
    """``(backend, "")`` for this platform's store with one item kind, or ``(None, reason)``."""
    backend, reason = key_store.open_store(environ, platform, background)
    if backend is None:
        return None, key_store.for_team(reason)
    # Each open_store call returns a new backend; these name this item kind.
    backend.service, backend.comment = service, comment
    return backend, ""


class TokenVault:
    """One refresh-token item. ``read`` / ``write`` / ``delete`` raise ``KeyStoreError``.

    ``write`` returns False when the token was saved but this build can't read
    it back (macOS: another build owns the item); the next launch then asks the
    person to sign in again instead of presenting a stale token.
    """

    def __init__(self, backend, console_url, profile, *, timeout=TIMEOUT, label=SIGN_IN_LABEL):
        self.backend, self.timeout = backend, timeout
        self.account = account_name(console_url, profile)
        self.label = "%s · %s" % (label, console_url.split("://", 1)[-1])
        self.reason = ""  # Set once the store proved unusable for this session.
        self._probed = False
        # Mutations whose wait timed out after their call started (``STORE_CALLS`` acquired): they may still land.
        # ``team_account_owned._fence_stores`` waits for them before the team lock is released. Each is
        # ``(done event, operation, context)``; ``context`` is what the caller said the call is for (``sid``), with
        # the fingerprint of the value a write stores, taken when the call starts.
        self.unsettled, self._unsettled_lock = [], threading.Lock()
        self.context = {}

    def named(self, suffix):
        """The same kind of item under ``<account>#<suffix>`` (a sign-in's own grant key, ``team_grants``)."""
        other = object.__new__(type(self))
        other.__dict__.update(self.__dict__)
        other.account = "%s#%s" % (self.account, suffix)
        other.unsettled, other._unsettled_lock = self.unsettled, self._unsettled_lock   # One fence per process store.
        return other

    def settle(self):
        """The mutations still running (``unsettled``), each ``(done event, operation, context)``; finished ones are
        dropped."""
        with self._unsettled_lock:
            self.unsettled[:] = [item for item in self.unsettled if not item[0].is_set()]
            return list(self.unsettled)

    def _call(self, name, *args):
        reason = self.reason or _stalled()
        if reason:
            raise KeyStoreError("unavailable", reason, mutated=MUTATION_NONE)
        context = dict(self.context)
        if name == "write" and args:
            context["fp"] = hashlib.sha256(args[0].encode("utf-8")).hexdigest()[:32]
        outcome, done, gate = {}, threading.Event(), threading.Lock()
        state = {"started": False, "calling": False, "gone": False}

        def run():
            if not key_store.STORE_CALLS.acquire(timeout=self.timeout):
                outcome["error"] = KeyStoreError("timeout", Text(STORE_BUSY), mutated=MUTATION_NONE)
                done.set()
                return
            with gate:   # A caller that gave up before this point is never followed by the call.
                if state["gone"]:
                    key_store.STORE_CALLS.release()
                    done.set()
                    return
                state["started"] = True   # From here this thread holds STORE_CALLS.
            try:
                if not self._probed:
                    self._probed = True
                    probe = getattr(self.backend, "probe", None)
                    if probe is not None:
                        probe()
                with gate:
                    if state["gone"]:
                        return
                    state["calling"] = True   # From here the backend call runs: a timeout after this may still land.
                outcome["value"] = getattr(self.backend, name)(self.account, *args, interactive=False)
            except Exception as error:  # noqa: BLE001 - every failure becomes a KeyStoreError kind.
                outcome["error"] = error
            finally:
                key_store.STORE_CALLS.release()
                done.set()

        try:
            threading.Thread(target=run, daemon=True, name="AngeloAccountStore").start()
        except RuntimeError:  # No thread to call it on (interpreter shutting down, thread limit): not called.
            raise KeyStoreError("failed", Text(STORE_ERROR), mutated=MUTATION_NONE) from None
        if not done.wait(self.timeout):
            with gate:
                state["gone"], started, calling = True, state["started"], state["calling"]
            if started:   # Still running and holding the store: later calls fail at once until it returns.
                STALLED["hung"].append(done)
            if calling and name != "read":   # In doubt: it may land after this call returned.
                STALLED["mutations"].append(done)
                with self._unsettled_lock:
                    self.unsettled.append((done, name, context))
            mutated = MUTATION_MAYBE if calling else MUTATION_NONE
            raise KeyStoreError("timeout", Text(STORE_SILENT if started else STORE_BUSY), mutated=mutated)
        error = outcome.get("error")
        if error is None:
            return outcome.get("value")
        kind = getattr(error, "kind", "failed")
        if kind == "unavailable":
            self.reason = getattr(error, "message", "") or Text(STORE_UNAVAILABLE)
        mutated = _error_mutation(error, state["calling"], kind)
        raise KeyStoreError(kind if kind in key_store.KINDS else "failed",
                            getattr(error, "message", "") or Text(STORE_ERROR), mutated=mutated)

    def read(self):
        return self._call("read") or None

    def write(self, token):
        return bool(self._call("write", token, self.label))

    def delete(self):
        try:
            return bool(self._call("delete"))
        except KeyStoreError as error:
            # macOS: another build owns the item; overwrite the token instead
            # (an empty item reads as absent), as a removed API key is.
            if error.kind != "approval" or not hasattr(self.backend, "erase"):
                raise
            return bool(self._call("erase"))


class StoredSignIn:
    """The refresh token in the store. Store failures never raise.

    ``write`` returns where the sign-in is kept ("saved", "unreadable",
    "session" or "failed", ``AccountView.stored``) and, when it wasn't saved,
    the problem in the person's words. A failed write deletes nothing: the
    team account decides what may be presented (``team_refresh_marks``).
    """

    def __init__(self, vault):
        self.vault = vault
        self.failure_kind = ""  # The ``KeyStoreError`` kind of the last failed write.
        self.last_mutation = MUTATION_NONE  # Certainty of the last write: "none", "maybe", or "confirmed".

    @property
    def shares(self):
        """Whether other Angelo processes can read what this one stores."""
        return self.vault is not None and not self.vault.reason

    def read(self):
        """``(token or None, problem)``: ``problem`` is the read failure as a short phrase in the person's words
        (``problem_text``), else "". Callers put it in their own sentence once (``STORE_UNREAD``, ``READ_LATER``)."""
        if self.vault is None:
            return None, ""
        try:
            return self.vault.read(), ""
        except KeyStoreError as error:
            return None, problem_text(error)

    def write(self, token):
        if self.vault is None:
            self.failure_kind, self.last_mutation = "", MUTATION_NONE
            return "session", ""
        try:
            readable = self.vault.write(token)
        except KeyStoreError as error:
            mutated = error.mutated if error.mutated in key_store.MUTATIONS else (
                MUTATION_MAYBE if error.kind == "timeout" else MUTATION_NONE)
            self.last_mutation = mutated
            if mutated == MUTATION_CONFIRMED:
                # The OS write succeeded; only read-back verification failed. Carry the confirmed write through.
                self.failure_kind = ""
                return ("session" if self.vault.reason else "unreadable"), (
                    problem_text(error) if self.vault.reason else "")
            self.failure_kind = error.kind
            return ("session" if self.vault.reason else "failed"), problem_text(error)
        self.failure_kind, self.last_mutation = "", MUTATION_CONFIRMED
        return ("saved" if readable else "unreadable"), ""

    def delete(self):
        """True when the store holds no token afterwards."""
        if self.vault is None:
            return True
        try:
            self.vault.delete()
        except KeyStoreError:
            return False  # Signing in again replaces it; the console refuses a used token anyway.
        return True


def problem_text(error):
    """A ``KeyStoreError`` in the person's words: the store's fixed message, never a secret."""
    problem = PROBLEMS.get(error.kind)
    return Text(problem) if problem else error.message or Text(STORE_ERROR_SHORT)
