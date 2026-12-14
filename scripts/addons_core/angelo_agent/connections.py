# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Named connection metadata. Credentials are never serialized here.

Only connections a person added are stored. Team connections (method TEAM) are
derived from the signed-in Angelo account at run time (``team_connections``)
and never written here: an older build that saves this file keeps only the
records whose mode it knows, so a stored team record would silently vanish,
and a team record outlives neither sign-out nor a change of organization.
"""

import errno
import json
import os
import threading
import uuid
import copy
import tempfile
from contextlib import contextmanager
from pathlib import Path
from . import kept_state, managed_policy, owned_paths, shared_replace
from .model_profiles import migrate_model
from .provider_registry import CODING, MODE_BY_CONNECTION, TEAM, spec_for
from .storage import valid_profile_directory
from . import grant_guard as _grant_guard  # noqa: E402  (the entry behind a grant: grant_guard.entry)

MODES = {("OPENAI", "SUBSCRIPTION"): "codex_subscription", ("OPENAI", "API_KEY"): "codex_api",
         ("ANTHROPIC", "SUBSCRIPTION"): "claude_subscription", ("ANTHROPIC", "API_KEY"): "claude_api"}
DISMISSIBLE_MODES = frozenset(MODES.values()) | {"gemini_subscription"}
FIELDS = ("id", "name", "provider", "method", "mode", "model", "reuse_native")
FIELDS += ("group", "native_profile")
FIELDS += ("key_from",)   # The connection whose API key this one uses (shared_keys), or None for its own key.
FIELDS += ("extended_context_1m",)  # Opt-in 1M context window (default False: 400K efficiency cap for Claude & Codex).
FIELDS += ("workspace_id", "region")  # Workspace-scoped provider metadata (e.g. Alibaba Model Studio; never a secret).
READ_ATTEMPTS = 3          # Reads of the file while its signature keeps moving under them (``reload``).
_UNSTABLE = ("unstable",)  # The signature of a read the file kept changing under: no stat's signature equals it.
_added = threading.local()   # Active list collecting exact committed IDs inside ``capture_added()``.


@contextmanager
def capture_added():
    """Collect the exact IDs committed by ``ConnectionStore.add`` inside this block (ignoring concurrent writes)."""
    bucket = []
    previous = getattr(_added, "bucket", None)
    _added.bucket = bucket
    try:
        yield bucket
    finally:
        _added.bucket = previous


@contextmanager
def metadata_lock(directory, name="connections.lock"):
    # Account edits are tiny, infrequent transactions. Serialize independent
    # app instances so stale stores cannot erase each other's connections.
    # ``team-account.lock`` serializes team sign-in renewals the same way.
    owned_paths.require_writable(directory)
    # Private whatever the umask: a lock others can open is a lock others can hold (an Ubuntu desktop's per-user
    # umask 002 made it group-writable, which Fab's profile store refuses).
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(Path(directory) / name, flags, 0o600), "a+b") as handle:
        if os.name == "nt":
            import msvcrt
            # Byte 0 is locked, never read or written: a locked byte cannot be read through another handle, so a
            # read there failed the second writer at once instead of letting it wait. Locking past the end is allowed.
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _key_from(value, identity):
    """A stored ``key_from`` as a connection id, or None (absent, malformed or the record itself). Whether the
    link still holds (its source exists, owns a key, is of the same key family) is ``shared_keys.source_of``'s."""
    try:
        source = str(uuid.UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None
    return source if source != identity else None


def _parsed(raw):
    """``(records, active, ignored native modes)`` of a ``connections.json`` value; raises for a value of the wrong
    shape. A broken entry is left out, never every later account."""
    ignored = set(raw.get("ignored_native_modes", [])) & DISMISSIBLE_MODES
    records = {}
    for record in raw.get("connections", []):
        try:
            identity = str(uuid.UUID(record["id"]))
            group = record.get("group", CODING)
            if record["method"] == TEAM:
                continue  # Derived from the account, never stored; ignore a hand-written one.
            if record["mode"] != MODE_BY_CONNECTION[(group, record["provider"], record["method"])]:
                continue
            entry = {field: record.get(field) for field in FIELDS}
            entry.update(group=group, id=identity, model=migrate_model(entry.get("model"), record["mode"]),
                         reuse_native=bool(record.get("reuse_native")) and record["mode"] in MODES.values())
            entry["native_profile"] = valid_profile_directory(record.get("native_profile"), identity, record["mode"])
            entry["key_from"] = _key_from(record.get("key_from"), identity)
            entry["extended_context_1m"] = (record.get("extended_context_1m") is True) and group == CODING
            if spec_for(record["mode"]).get("workspace_host"):
                from . import alibaba_models
                entry["workspace_id"] = alibaba_models.clean_workspace_id(record.get("workspace_id"))
                entry["region"] = alibaba_models.valid_region(record.get("region"))
            else:
                entry["workspace_id"], entry["region"] = None, None
            records[identity] = entry
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return records, (raw.get("active") if raw.get("active") in records else None), ignored


class ConnectionStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        owned_paths.require_writable(self.directory).mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / "connections.json"
        self.records = {}
        self.active = None
        # Modes whose detected default native sign-in is not offered: the person
        # dismissed its suggestion or removed the connection that reused it.
        # Isolated test/eval stores list every mode. The saved key keeps its
        # original name; it never meant "create" and needs no migration.
        self.ignored_native_modes = set()
        self._baseline = {}
        self._baseline_ignored = set()
        self._baseline_active = None
        # This instance's own saves, counted: what shows the connections follows them (ui.pump), as it follows
        # another instance's through reload_if_changed, which a save of its own never reports.
        self.revision = 0
        self.reload()

    def reload(self):
        """The saved connections, and those of copies an earlier save kept beside the file because it couldn't read
        it (kept_state): they come back here and the copy goes once a save holds them.

        The file's signature is taken before it is read and again after: one taken only after the read could be the
        signature of a version another window saved during the read, held over the older content, and
        ``reload_if_changed`` would then see no change until the next save. A read during which the signature moved
        is read again, at most ``READ_ATTEMPTS`` times in all. If the file keeps changing, the store takes its last
        read, first load or not, under a signature no stat equals (``_UNSTABLE``), so the next ``reload_if_changed``
        reads again. Never the state it held before: every writer replaces the file whole, so the last read is a
        version some window saved, while an older state (its baseline from before this store's own save) would let
        the next save bring back an account another window removed since. Nothing waits or loops beyond these reads."""
        for _attempt in range(READ_ATTEMPTS):
            before = self.signature()
            raw, state = kept_state.read(self.path)  # Never written over as if empty (save).
            if self.signature() == before:
                break
        else:
            before = _UNSTABLE   # The last read stands; the next check reads again.
        self.state = state
        self.records, self.active, self.ignored_native_modes = {}, None, set()
        if self.state == kept_state.OK:
            try:
                self.records, self.active, self.ignored_native_modes = _parsed(raw)
            except (ValueError, TypeError, KeyError, AttributeError):
                self.state = kept_state.DAMAGED
        self._kept = []
        for kept, value in kept_state.kept_values(self.path):
            try:
                records, active, ignored = _parsed(value)
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
            for identity, entry in records.items():
                self.records.setdefault(identity, entry)
            self.ignored_native_modes |= ignored
            if self.state != kept_state.OK:   # A readable file's choice of no active connection stands.
                self.active = self.active or active
            self._kept.append(kept)
        self._baseline = copy.deepcopy(self.records)
        self._baseline_ignored = set(self.ignored_native_modes)
        self._baseline_active = self.active
        self._signature = before

    def signature(self):
        try:
            stat = self.path.stat()
            return stat.st_ino, stat.st_mtime_ns, stat.st_size
        except OSError:
            return None

    def reload_if_changed(self):
        if self.signature() == self._signature:
            return False
        self.reload()
        return True

    def add(self, provider, method, name="", model="", reuse_native=False, group=CODING, extended_context_1m=False,
            workspace_id="", region=""):
        if method == TEAM:
            raise ValueError("Team connections come from signing in to an Angelo team; they are never stored")
        refusal = managed_policy.personal_refusal(managed_policy.current(), True, group=group)
        if refusal:  # AllowPersonalConnections / AllowPersonalMediaConnections off: no personal key can be added.
            raise ValueError(refusal)
        try:
            mode = MODE_BY_CONNECTION[(group, provider, method)]
        except KeyError:
            raise ValueError("This provider/connection group doesn't support that authentication method") from None
        default = spec_for(mode)["name"]
        record = {"id": str(uuid.uuid4()), "provider": provider, "method": method, "mode": mode,
                  "name": name.strip()[:64] or default, "model": migrate_model(model.strip(), mode), "group": group,
                  "reuse_native": bool(reuse_native) and mode in MODES.values()}
        record["native_profile"], record["key_from"] = None, None
        record["extended_context_1m"] = (extended_context_1m is True) and group == CODING
        if spec_for(mode).get("workspace_host"):
            from . import alibaba_models
            record["workspace_id"] = alibaba_models.clean_workspace_id(workspace_id)
            record["region"] = alibaba_models.valid_region(region)
        else:
            record["workspace_id"], record["region"] = None, None
        self.records[record["id"]] = record
        if reuse_native:
            self.ignored_native_modes.discard(mode)
        if self.active is None and group == CODING:
            self.active = record["id"]
        self.save(_added_id=record["id"])
        return self.records[record["id"]]

    def native_connection(self, mode):
        """The connection the person added to reuse ``mode``'s default native sign-in, if any."""
        return next((r for r in self.records.values() if r["mode"] == mode and r["reuse_native"]), None)

    def suggests_native(self, mode):
        """Whether a detected default sign-in for ``mode`` may be offered as a suggestion.

        Discovery never creates a connection;
        the person adds one through the Add-connection form. Nothing is offered
        for a dismissed mode or one that a connection already reuses.
        """
        return (mode in MODES.values() and mode not in self.ignored_native_modes
                and self.native_connection(mode) is None)

    def dismiss_native(self, mode):
        """Stop offering ``mode``'s detected sign-in. Persisted; removal never undoes it."""
        if mode not in DISMISSIBLE_MODES:
            raise ValueError("Only a native sign-in can be dismissed")
        self.ignored_native_modes.add(mode)
        self.save()

    def activate(self, identity):
        if identity not in self.records:
            raise ValueError("Connection is not available")
        if self.records[identity]["group"] != CODING:
            raise ValueError("Media generation cannot become a coding-agent default")
        self.active = identity
        self.save()

    def remove(self, identity):
        removed = self.records.pop(identity, None)
        if removed and removed["reuse_native"]:
            # A removed reuse is not offered back; a dismissal is never undone here.
            self.ignored_native_modes.add(removed["mode"])
        if self.active == identity:
            self.active = next((r["id"] for r in self.records.values() if r["group"] == CODING), None)
        self.save()

    def _rollback(self):
        self.records = copy.deepcopy(self._baseline)
        self.ignored_native_modes, self.active = set(self._baseline_ignored), self._baseline_active

    def save(self, _added_id=None):
        committed = False
        try:
            with metadata_lock(self.directory):
                # Each native profile folder a connection named stays private after its connection goes (private_roots):
                # a removal whose profile could not be recorded is not saved (fail closed, break-it r2m4c round 6 M-2).
                from .private_roots import remember_profiles
                if not remember_profiles(self.directory, [*self._baseline.values(), *self.records.values()], locked=True):
                    removed = [self._baseline[identity] for identity in self._baseline.keys() - self.records.keys()]
                    if any(record.get("native_profile") for record in removed):
                        self.reload()
                        raise OSError(errno.EIO, "The retained native-profile list can't be updated; nothing was changed")
                latest = ConnectionStore(self.directory)
                # One that can't be read now (it may hold every account) or a damaged one is kept beside it first; its
                # accounts come back at the next reload. If it can't be kept, nothing is written or changed.
                if latest.state in (kept_state.UNKNOWN, kept_state.DAMAGED):
                    if not kept_state.keep_before_write(self.path):
                        self.reload()
                        raise OSError(errno.EIO, "The saved connections can't be read now; nothing was changed")
                    for identity, record in self._baseline.items():   # What this window read stays in the file too.
                        latest.records.setdefault(identity, dict(record))
                for identity in self._baseline.keys() - self.records.keys():
                    latest.records.pop(identity, None)
                for identity, record in self.records.items():
                    if record != self._baseline.get(identity):
                        # A stale account rename must not resurrect an account
                        # explicitly removed by another window.
                        if identity in self._baseline and identity not in latest.records:
                            continue
                        latest.records[identity] = {field: record.get(field) for field in FIELDS}
                latest.ignored_native_modes -= self._baseline_ignored - self.ignored_native_modes
                latest.ignored_native_modes |= self.ignored_native_modes - self._baseline_ignored
                active = self.active if self.active != self._baseline_active else latest.active
                if active not in latest.records:
                    active = next((r["id"] for r in latest.records.values() if r["group"] == CODING), None)
                fd, temporary = tempfile.mkstemp(prefix=".connections-", suffix=".tmp", dir=self.directory)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as handle:
                        json.dump({"version": 3, "active": active, "connections": list(latest.records.values()),
                                   "ignored_native_modes": sorted(latest.ignored_native_modes)}, handle, allow_nan=False)
                        handle.flush()
                        os.fsync(handle.fileno())
                    shared_replace.replace(temporary, self.path)
                    committed = True
                    if _added_id and (bucket := getattr(_added, "bucket", None)) is not None:
                        bucket.append(_added_id)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
                kept_state.remove_copies(latest._kept)   # Their accounts are in the file now.
                self.revision += 1
                self.reload()
        except Exception as error:
            if not committed:
                if isinstance(error, OSError):
                    print("Angelo: the connections could not be saved; nothing was changed:", error)
                self._rollback()
            else:
                print("Angelo: the connections were saved, but post-save cleanup failed:", error)
            raise

    def import_metadata(self, source_directory):
        """Recover named accounts only. Native credentials stay with their CLI."""
        source = ConnectionStore(source_directory)
        imported = []
        for identity, value in source.records.items():
            if identity in self.records or (value["reuse_native"] and any(
                    r["reuse_native"] and r["mode"] == value["mode"] for r in self.records.values())):
                continue
            record = dict(value)
            # Claude Code and Codex profiles move with their accounts; an Antigravity home never does (its sign-in is
            # made again in this store: antigravity_signin).
            if not record["reuse_native"] and spec_for(record["mode"])["runtime"] in ("claude", "codex"):
                family = "claude" if record["mode"].startswith("claude_") else "codex"
                profile = record.get("native_profile") or str(Path(source_directory).absolute() / (family + "-profile") / identity)
                record["native_profile"] = valid_profile_directory(profile, identity, record["mode"])
            self.records[identity] = record
            imported.append(identity)
        self.ignored_native_modes |= source.ignored_native_modes
        self.save()
        return imported


_grant_guard.entry_methods(ConnectionStore, "add")
_grant_guard.entry_methods(ConnectionStore, "remove")   # Never a script's: ACCOUNT_OPERATORS.
