# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""macOS and Linux browser-managed Fab sign-in profile ownership; no cookie/account/credential reads.

The existing private_roots registry remains the sole privacy registry. A private binding in the existing
connection directory identifies this feature's one profile. Binding/Done/retention never prove authentication.
"""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import time
import uuid

from . import owned_paths, private_io, private_roots, storage
from .fab_browser_profile_allocation import (BINDING, LEASE_ENTRIES, PROFILE_LOCK, ProfileAllocation,
                                             ProfileUnavailable, _clear_profile_directory, _replace_at,
                                             checked_cleanup_binding, own_profile, parse_binding, release_profile,
                                             require_lease_entry, unlink_cleanup_binding)
from .fab_browser_ownership import (  # noqa: F401  Read through this module by fab_browser_profile_inactive.
    snapshot, process, arguments_text, names_profile, identity, browser_bundle, OwnershipUnavailable)
from .fab_browser_profile_inactive import inactive, inactive_checked

def _regular(fd,*,private=True,linked=True):
    info=os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or (linked and info.st_nlink!=1)
            or (stat.S_IMODE(info.st_mode)!=0o600 if private else info.st_mode&0o022)):
        raise ProfileUnavailable('PROFILE_METADATA_UNSAFE')
    return info

def _tighten(fd):
    """Make this user's own single-link lock file 0600, as connections.metadata_lock now creates it (an earlier one
    honoured the umask: 002 on Ubuntu desktops made it group-writable); anything else is left to _regular."""
    info=os.fstat(fd)
    if stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_nlink==1 and stat.S_IMODE(info.st_mode)!=0o600:
        os.fchmod(fd,0o600)

def _open(path,flags=os.O_RDONLY,code='PROFILE_METADATA_UNSAFE',*,dir_fd=None):
    # Never through a link and never blocking in open (a FIFO planted here held the Fab worker): private_io.
    try:return private_io.open_regular(path,flags,0o600,dir_fd=dir_fd)
    except private_io.PrivatePathRefused:raise ProfileUnavailable(code) from None

@contextmanager
def _private_dir(path,code,*,create=False,identity=None):
    try:
        with private_io.fab_directory(path,create=create,identity=identity) as fd:
            yield fd
    except private_io.PrivatePathRefused:
        raise ProfileUnavailable(code) from None

def _read_entry(path,limit,*,dir_fd):
    fd=_open(path,dir_fd=dir_fd)
    try:
        info=_regular(fd)
        if info.st_size>limit:raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
        data=os.read(fd,limit+1)
        if len(data)!=info.st_size:raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
        return data, (info.st_dev, info.st_ino)
    finally:os.close(fd)

def _read(path,limit=4096,*,dir_fd=None):
    return _read_entry(path,limit,dir_fd=dir_fd)[0]

class ProfileStore:
    """Private connection metadata plus the existing account-store lock, never a new account/session engine."""
    def __init__(self,directory=None,*,scratch=None):
        if sys.platform!='darwin' and not sys.platform.startswith('linux'):
            raise ProfileUnavailable('PROFILE_PLATFORM_UNVERIFIED')
        self.directory=Path(directory) if directory is not None else storage.connection_directory()
        owned_paths.require_writable(self.directory)
        with _private_dir(self.directory,'PROFILE_METADATA_UNSAFE',create=True) as fd:
            info=os.fstat(fd)
        self._metadata_uncertain=False
        self._metadata_partial_owner=None
        self.directory_identity=info.st_dev,info.st_ino
        self.scratch=Path(scratch) if scratch is not None else private_roots.scratch_root(fab=True)
        owned_paths.require_writable(self.scratch)
        with _private_dir(self.scratch,'PROFILE_ROOT_UNSAFE',create=True) as fd:
            info=os.fstat(fd)
        self.scratch_identity=info.st_dev,info.st_ino

    def _directory(self):
        return _private_dir(self.directory,'PROFILE_METADATA_CHANGED',identity=self.directory_identity)

    def _current(self):
        with self._directory():
            pass

    @contextmanager
    def _transaction(self):
        owned_paths.require_writable(self.directory)
        if self._metadata_uncertain:raise ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED',self._metadata_partial_owner or self)
        # Same lock file/protocol as connections.metadata_lock, but fail immediately instead of blocking a job.
        fd=None
        try:
            with self._directory() as folder:
                fd=_open('connections.lock',os.O_RDWR|os.O_CREAT,dir_fd=folder)
            _tighten(fd)   # An earlier lock file honoured the umask (Ubuntu's 002): make it 0600 as creation does.
            _regular(fd,private=False)
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ProfileUnavailable('PROFILE_BUSY') from None
            self._current()
            yield
        finally:
            if fd is not None:
                try:os.close(fd)
                except OSError:
                    self._metadata_uncertain=True
                    partial=self._metadata_partial_owner
                    owner=partial if partial is not None and not getattr(partial,'_released',False) else self
                    raise ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED',owner) from None
    def close(self):
        if self._metadata_uncertain:raise ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED',self)
    def _binding(self):
        with self._directory() as folder:
            return self._binding_entry(folder)[0]

    @staticmethod
    def _binding_entry(folder):
        try:
            payload, identity = _read_entry(BINDING, 4096, dir_fd=folder)
        except FileNotFoundError:return None, None
        return parse_binding(payload, os.getuid()), identity
    def _write(self,row):
        self._write_metadata(BINDING,json.dumps(row).encode('ascii'))

    def _write_metadata(self,name,payload):
        if name not in (BINDING,private_roots.RETAINED_PROFILES,private_roots.LAST_GOOD):
            raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
        owned_paths.require_writable(self.directory)
        with self._directory() as folder:
            _replace_at(folder,name,payload)

    def _registry_reader(self,name):
        with self._directory() as folder:
            return _read(name,private_roots.RETAINED_LIMIT,dir_fd=folder)

    def _remember(self,path):
        return private_roots.remember_profiles(self.directory,[{'native_profile':str(path)}],locked=True,
                                               reader=self._registry_reader,writer=self._write_metadata)

    def _prepare_registry_prune(self,owner):
        try:return private_roots.prepare_profile_prune(self.directory,owner.path,reader=self._registry_reader,
                                                       writer=self._write_metadata)
        except private_roots.RetainedUnknown:
            raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED',owner) from None

    def create(self):
        with self._transaction():
            pending = self._metadata_partial_owner
            if pending is not None and pending._allocation is not None:
                raise ProfileUnavailable('PROFILE_CREATION_INCOMPLETE', pending)
            if self._binding() is not None:raise ProfileUnavailable('PROFILE_EXISTS')
            token=uuid.uuid4().hex
            lease=ProfileLease(self)
            allocation=lease._allocation=ProfileAllocation()
            self._metadata_partial_owner=lease
            try:
                allocation.create(lease, token)
                device,inode=lease.identity
                row=dict(version=1,uid=os.getuid(),path=str(lease.path),device=device,inode=inode,token=token,state='pending')
                lease._acquire(row)
                allocation.finish_checks(lease)
                lease._require_native_hold()
                allocation.registry_attempted=True
                if not self._remember(lease.path):
                    raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED',lease)
                owned_paths.require_writable(self.directory)
                with self._directory() as folder:
                    _replace_at(folder, BINDING, json.dumps(row).encode('ascii'), allocation=allocation)
                allocation.close_marker()
                allocation.close_binding(lease)
            except BaseException:
                if allocation.opened is None:
                    self._metadata_partial_owner=None
                    raise
                raise ProfileUnavailable('PROFILE_CREATION_INCOMPLETE',lease) from None
        # A failed connections.lock close must still expose this unpublished allocation to cleanup.
        lease._allocation = None
        lease._unpublished = False
        return lease
    def resume(self):
        return self._resume()
    def resume_expected(self,expected):
        """Acquire only this exact retained binding under the existing transaction; never create a substitute."""
        if (type(expected)is not dict or set(expected)!={'version','uid','path','device','inode','token','state'}
                or any(type(expected[k])is not int for k in ('version','uid','device','inode'))
                or any(type(expected[k])is not str for k in ('path','token','state'))):
            raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
        return self._resume(dict(expected))
    def _resume(self,expected=None):
        with self._transaction():
            row=self._binding()
            if expected is not None and row!=expected:raise ProfileUnavailable('PROFILE_METADATA_CHANGED')
            if row is None:raise ProfileUnavailable('PROFILE_MISSING')
            if row['state']!='retained':raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
            lease=ProfileLease.__new__(ProfileLease)
            self._metadata_partial_owner=lease
            try:ProfileLease.__init__(lease,self,row)
            except BaseException:
                # A lease that failed here never kept its lock (__init__ closes the descriptor on any failure), so
                # Angelo holds nothing and no owner is handed out: a cleanup of that owner would have erased the
                # retained profile, the person's kept sign-in (break-it review, part 2, round 2, SHOULD-2).
                self._metadata_partial_owner=None
                raise ProfileUnavailable('PROFILE_REOPEN_INCOMPLETE') from None
            return lease

class ProfileLease:
    """An exclusive profile lifetime. Its fields/opaque token are private, never model/UI data."""
    def __init__(self,store,row=None):
        self.store=store
        self._row=self.path=self.identity=self._allocation=None
        self._fd=None;self._fd_uncertain=False;self._lock_identity=None;self._browser=None;self._released=False
        self._profile_removed=self._profile_retired=False
        self._cleanup_binding_fd=None
        # Only this in-process lease can retry after removing one of its own lease files.
        self._removed_lease_entries=set()
        self._resumed=False;self._unpublished=True
        if row is not None:self._acquire(row)

    def _acquire(self,row):
        self._row=dict(row)
        self.path=Path(row['path']);self.identity=row['device'],row['inode']
        self._resumed=row['state']=='retained';self._unpublished=not self._resumed
        # Before the lock nothing persistent is taken: a busy resume in a second Angelo must leave no hold behind.
        held_before=self._allocation is not None or private_roots.alive(self.identity)
        self.validate(hold=False)
        owned_paths.require_writable(self.path)
        try:
            with self._directory() as folder:
                if self._allocation is None:
                    self._fd=_open(PROFILE_LOCK,os.O_RDWR,'PROFILE_LOCK_CHANGED',dir_fd=folder)
                else:
                    self._fd=self._allocation.create_entry(folder,PROFILE_LOCK)
            info=_regular(self._fd)
            self._lock_identity=info.st_dev,info.st_ino
            try:fcntl.flock(self._fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ProfileUnavailable('PROFILE_BUSY') from None
            self.validate()
            # A kept profile, under its acquired lock: C's exact record (a fresh one was recorded at its allocation).
            if self._allocation is None and not own_profile(self.path,self.identity):
                raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED',self)
        except BaseException:
            if not held_before:
                private_roots.drop_fab_hold(self.identity)   # A failed close stays on record, unproved.
            if self._fd is not None and self._allocation is None:
                fd,self._fd=self._fd,None
                try:os.close(fd)
                except OSError:
                    self._fd_uncertain=True
                    raise ProfileUnavailable('PROFILE_LOCK_CLOSE_UNPROVED',self) from None
            raise

    def _directory(self):
        return _private_dir(self.path,'PROFILE_CHANGED',identity=self.identity)
    def validate(self,*,hold=True):
        try:self._validate(hold)
        except ProfileUnavailable as error:
            if error.owner is not None:raise
            raise ProfileUnavailable(error.code,self) from None
        except (OSError,ValueError,UnicodeError):raise ProfileUnavailable('PROFILE_CHANGED',self) from None
    def _validate(self,hold=True):
        if self._fd_uncertain:raise ProfileUnavailable('PROFILE_LOCK_CLOSE_UNPROVED',self)
        if (self._released or self.path.parent!=self.store.scratch
                or not self.path.name.startswith(private_roots.FAB_BROWSER_PREFIX)):
            raise ProfileUnavailable('PROFILE_CHANGED',self)
        with _private_dir(self.store.scratch,'PROFILE_ROOT_CHANGED',identity=self.store.scratch_identity), \
                self._directory() as folder:
            self._validate_directory(folder)
            if hold and private_roots.hold(self.path,fab_profile=True,directory_fd=folder)!=self.identity:
                raise ProfileUnavailable('PROFILE_CHANGED',self)

    def _validate_directory(self, folder):
        entries = {}
        if self._fd is not None:
            linked = PROFILE_LOCK not in self._removed_lease_entries
            held = _regular(self._fd, linked=linked)
            if not held.st_ino or (held.st_dev, held.st_ino) != self._lock_identity:
                raise ProfileUnavailable('PROFILE_LOCK_CHANGED', self)
            if linked:
                named = os.stat(PROFILE_LOCK, dir_fd=folder, follow_symlinks=False)
                if not stat.S_ISREG(named.st_mode) or (named.st_dev, named.st_ino) != self._lock_identity:
                    raise ProfileUnavailable('PROFILE_LOCK_CHANGED', self)
                entries[PROFILE_LOCK] = self._lock_identity
        if stat.S_IMODE(os.fstat(folder).st_mode) != 0o700:
            raise ProfileUnavailable('PROFILE_CHANGED', self)
        if private_roots.OWNER not in self._removed_lease_entries:
            token, identity = _read_entry(private_roots.OWNER, 64, dir_fd=folder)
            if not identity[1] or token.decode('ascii') != self._row['token']:
                raise ProfileUnavailable('PROFILE_CHANGED', self)
            entries[private_roots.OWNER] = identity
        for name in self._removed_lease_entries:
            try:
                os.stat(name, dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ProfileUnavailable('PROFILE_CHANGED', self)
        return entries

    def _require_native_hold(self, *, retry_allocation=False):
        if owned_paths.fab_directory_owned(self.path,self.identity):
            return
        # Only an unpublished allocation with its original private marker may retry registration.
        if (retry_allocation and self._unpublished
                and private_roots.owner_token(self.identity) == self._row['token']
                and owned_paths.own_fab_directory(self.path,self.identity)
                and owned_paths.fab_directory_owned(self.path,self.identity)):
            self.validate()
            return
        raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', self)

    def _inactive(self,program):
        return inactive(self,program)   # fab_browser_profile_inactive: the starved-pass retry.
    def _inactive_checked(self,program):
        return inactive_checked(self,program)
    def claim(self,browser,program):
        if self._unpublished:raise ProfileUnavailable('PROFILE_BUSY',self)
        if self.store._metadata_uncertain:raise ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED',self)
        self.validate()
        if self._fd is None or self._browser is not None or self._row['state']=='cleanup_required':
            raise ProfileUnavailable('PROFILE_BUSY',self)
        if not self._resumed:
            self._require_native_hold()
        self._inactive(program)
        self._browser=browser
        return self.path
    def close_for(self,browser,retain):
        """BrowserProcess.close's profile step. A failed open of a kept sign-in keeps it when nothing ever opened the
        profile: this lease resumed a retained profile, the browser never even attempted its spawn (only a failed
        constructor is in that state: an open browser always spawned, so Disconnect still erases), Chrome never
        locked the profile (no Singleton entry), and the lease still validates. Then only Angelo's lock is released
        and the binding stays retained, so a flaky network does not cost the sign-in. Anything else: as before,
        drained-then-erased (or retained on a proved normal shutdown), a never-claimed profile erased."""
        if getattr(browser,'_manual_login',False) and retain:
            from .fab_browser_manual_close import retire_singletons
            retire_singletons(browser)
        if not retain and self._unopened_retained(browser):
            self._browser=None
            self._release_lock()
        elif self._browser is browser:self.finish_drained(browser,retain=retain)
        elif self._browser is None and not retain:self.cancel_pending(browser._program)
        else:raise ProfileUnavailable('PROFILE_DRAIN_UNPROVED',self)
    def _unopened_retained(self,browser):
        if (self._row.get('state')!='retained' or getattr(browser,'_spawn_attempted',True) is not False
                or getattr(browser,'_pid',None) is not None or self._browser not in (None,browser)):
            return False
        if any(os.path.lexists(self.path/name) for name in ('SingletonLock','SingletonSocket','SingletonCookie')):
            return False
        self.validate()
        return True
    def finish_drained(self,browser,*,retain=False):
        # Only the same internal BrowserProcess calls this after its positive helper+leader drain proof.
        owned_paths.require_writable(self.store.directory)
        if type(retain) is not bool:raise ProfileUnavailable('PROFILE_RETENTION_POLICY',self)
        if self._browser is not browser or getattr(browser,'_pid',None) is not None or getattr(browser,'_closed',False) is not True:
            raise ProfileUnavailable('PROFILE_DRAIN_UNPROVED',self)
        if not self._profile_removed:
            owned_paths.require_writable(self.path)
            self.validate()
        with self.store._transaction():
            current=self.store._binding()
            if current!=self._row:raise ProfileUnavailable('PROFILE_METADATA_CHANGED',self)
            if retain:
                if self._row['state']=='cleanup_required':raise ProfileUnavailable('PROFILE_RETENTION_POLICY',self)
                updated=dict(self._row,state='retained');self.store._write(updated);self._row=updated
            else:
                self._purge(current)
        self._release_lock()
        self._browser=None

    def cancel_pending(self,program=None):
        """Release an untouched retained lease, or purge an inactive fresh allocation."""
        owned_paths.require_writable(self.store.directory)
        if self._allocation is not None:
            return self._allocation.cancel(self,program)
        if self._browser is not None or self._fd is None:raise ProfileUnavailable('PROFILE_BUSY',self)
        retained=self._resumed and not getattr(self,'_purge_on_close',False)
        if not self._profile_removed:
            self.validate()
            owned_paths.require_writable(self.path)
            if not retained:
                if program is None:
                    from .fab_browser_process import chrome_program
                    program=chrome_program()
                self._inactive(program)
        with self.store._transaction():
            current=self.store._binding()
            binding_required = self._resumed or self._row['state'] == 'cleanup_required'
            if current!=self._row and (binding_required or current is not None):
                raise ProfileUnavailable('PROFILE_METADATA_CHANGED',self)
            if retained:
                self.validate()
            else:
                self._purge(current,fresh=not self._resumed)
        self._release_lock()

    def _purge(self,current,*,fresh=False):
        """Keep the exact binding reserved until both registry copies have been updated."""
        prune_registry=self.store._prepare_registry_prune(self)
        if not self._profile_removed:
            self.validate()
            if fresh:
                self._require_native_hold(retry_allocation=current is None)
            if self._row['state'] != 'cleanup_required':
                updated = dict(self._row, state='cleanup_required')
                with self.store._directory() as folder:
                    self._cleanup_binding_fd = _replace_at(
                        folder, BINDING, json.dumps(updated).encode('ascii'), pin=True)
                    self._row = updated
        with checked_cleanup_binding(self):
            pass
        if not self._profile_removed:self._remove_profile()
        if not self._profile_retired:
            if not private_roots.retire_fab_profile(self.path,self.identity):
                raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED',self)
            self._profile_retired=True
        self._prune_registry(prune_registry)
        unlink_cleanup_binding(self)

    def _remove_profile(self):
        name = self.path.name
        try:
            with _private_dir(self.store.scratch, 'PROFILE_ROOT_CHANGED', identity=self.store.scratch_identity) as parent:
                with private_io.fab_directory_at(parent, name, self.identity) as folder:
                    entries = self._validate_directory(folder)
                    private_io.require_directory_at(parent, name, self.identity)
                    _clear_profile_directory(folder, self.identity[0], lease_entries=entries)
                    private_io.require_directory_at(parent, name, self.identity)
                    if self._validate_directory(folder) != entries:
                        raise ProfileUnavailable('PROFILE_CHANGED', self)
                    for entry in LEASE_ENTRIES:
                        if entry not in self._removed_lease_entries:
                            require_lease_entry(folder, entry, entries.get(entry))
                            os.unlink(entry, dir_fd=folder)
                            self._removed_lease_entries.add(entry)
                    private_io.require_directory_at(parent, name, self.identity)
                    os.rmdir(name, dir_fd=parent)
                    self._profile_removed = True
        except ProfileUnavailable as error:
            if error.owner is not None:
                raise
            raise ProfileUnavailable(error.code, self) from None
        except (private_io.PrivatePathRefused, ValueError):
            raise ProfileUnavailable('PROFILE_CHANGED', self) from None
        except (OSError, RecursionError):
            raise ProfileUnavailable('PROFILE_REMOVE_UNPROVED', self) from None

    def _prune_registry(self,prune_registry):
        try:prune_registry()
        except OSError:
            raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED',self) from None

    def _release_lock(self):
        if self._fd_uncertain:raise ProfileUnavailable('PROFILE_LOCK_CLOSE_UNPROVED',self)
        if self._fd is None:raise ProfileUnavailable('PROFILE_LOCK_CLOSE_UNPROVED',self)
        try:info=os.fstat(self._fd)
        except OSError:
            self._fd_uncertain=True
            self._fd=None
            raise ProfileUnavailable('PROFILE_LOCK_CLOSE_UNPROVED',self) from None
        if (info.st_dev,info.st_ino)!=self._lock_identity or not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid():
            raise ProfileUnavailable('PROFILE_LOCK_CHANGED',self)
        if not self._profile_removed and not release_profile(self.identity):   # Kept: its holds end under the lock.
            raise ProfileUnavailable('PROFILE_HOLD_RELEASE_UNPROVED',self)
        fd,self._fd=self._fd,None
        self._fd_uncertain=True
        try:os.close(fd)
        except OSError:
            # Close may have succeeded. Never inspect or retry this numeric descriptor after uncertainty.
            raise ProfileUnavailable('PROFILE_LOCK_CLOSE_UNPROVED',self) from None
        self._fd_uncertain=False
        self._released=True

    def close(self):
        """Uniform internal cleanup handle; never an account sign-out certificate until this succeeds."""
        if self._released:return
        if self._fd_uncertain:raise ProfileUnavailable('PROFILE_LOCK_CLOSE_UNPROVED',self)
        if self._browser is not None:
            self._browser.close()
            return
        if self._fd is None and self._allocation is None:
            self.__init__(self.store,self._row)
        self.cancel_pending()

    def purge_retained(self):
        """Explicit manual-transition cleanup, using the exact persisted binding under its store lock."""
        self._purge_on_close=True
        self.close()
