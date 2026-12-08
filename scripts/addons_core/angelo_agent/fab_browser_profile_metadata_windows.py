# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Private held-relative Windows metadata I/O; no browser engine or registration."""
import ctypes
import json
from pathlib import Path
import re
from .fab_browser_download_file_windows import CHUNK, _WindowsDownloadAPI

_LIMIT = 8192


class ProfileUnavailable(RuntimeError):
    def __init__(self, code, *, owner=None):
        self.code, self.owner = code, owner
        super().__init__(code)


def _retain(error, owner):
    try:
        error.owner = owner
    except BaseException:
        raise ProfileUnavailable('PROFILE_OWNER_RETAINED', owner=owner) from error


def read_registry_copy(api, handle, limit):
    """Read a bounded registry copy from its already held native file."""
    before = api.file_information(handle)
    if before[1] > limit:
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
    raw = bytearray()
    while len(raw) < before[1]:
        requested = min(CHUNK, before[1] - len(raw))
        chunk = api.read(handle, requested)
        if not chunk or len(chunk) > requested:
            raise ProfileUnavailable('PROFILE_METADATA_CHANGED')
        raw.extend(chunk)
    if api.file_information(handle) != before:
        raise ProfileUnavailable('PROFILE_METADATA_CHANGED')
    return bytes(raw)


def _unique_keys(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError('Duplicate binding field')
    return row


def encode_record(row, *, canonical=True):
    return json.dumps(row, separators=(',', ':'), ensure_ascii=True, sort_keys=canonical).encode('ascii')


def read_record(api, handle):
    before = api.file_information(handle)
    if not 0 < before[1] <= _LIMIT:
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
    api.rewind(handle)
    raw = api.read(handle, _LIMIT + 1)
    if len(raw) != before[1] or api.file_information(handle) != before:
        raise ProfileUnavailable('PROFILE_METADATA_CHANGED')
    return raw


def check_binding_shape(row):
    keys = {'version', 'sid', 'path', 'volume', 'file_id', 'token', 'state'}
    if (type(row) is not dict or any(type(key) is not str for key in row) or
            type(row.get('version')) is not int):
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
    if row['version'] == 2:
        keys.add('finish_attempt')
    if (set(row) != keys or
            type(row['volume']) is not int or not 0 <= row['volume'] < 2**64 or
            any(type(row[key]) is not str for key in keys - {'version', 'volume'}) or
            not re.fullmatch('[0-9a-f]{32}', row['file_id']) or
            not re.fullmatch('[0-9a-f]{32}', row['token']) or
            row['state'] not in ('pending', 'retained', 'cleanup_required') or
            (row['version'] != 1 and (row['version'] != 2 or row['state'] != 'retained' or
                                     not re.fullmatch('[0-9a-f]{32}', row['finish_attempt'])))):
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE')


def read_binding(root, scratch, handle, prefix):
    raw = read_record(root._api, handle)
    try:
        row = json.loads(raw, object_pairs_hook=_unique_keys)
    except (ValueError, UnicodeError, RecursionError):
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE') from None
    check_binding_shape(row)
    if row['sid'] != root._sid or (row['version'] == 2 and raw != encode_record(row)):
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
    path = Path(row['path'])
    if path.parent != scratch or path.name != prefix + row['token']:
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
    return row


class _ProfileBinding:
    """A published binding's write/delete handle, held even when the transaction unwinds."""
    def __init__(self, store, name):
        self.store, self.name = store, name
        self.handle = ctypes.c_void_p()
        self.identity = self._handoff = None
        self._invalid = False

    def publish(self, row):
        self.store._current()
        root = self.store._metadata
        api = root._api
        # FILE_CREATE reserves the canonical name itself. A competing entry is
        # never replaced, and a crash before flush leaves a recovery hold.
        if not api.file_into(root._handles[-1], self.name, root._sid, self.handle, create=True, write=True):
            raise ProfileUnavailable('PROFILE_METADATA_COLLISION')
        self.identity = api.file_identity(self.handle, root._sid)
        api.write(self.handle, encode_record(row, canonical=row['version'] == 2))
        self.check(row)

    def acquire(self, row):
        self.store._current()
        root = self.store._metadata
        api = root._api
        if not api.file_into(root._handles[-1], self.name, root._sid, self.handle, write=True):
            raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
        self.identity = api.file_identity(self.handle, root._sid)
        self.check(row)

    def check(self, row):
        self.store._current()
        root = self.store._metadata
        if self.handle.value is None or self.identity is None:
            raise ProfileUnavailable('PROFILE_METADATA_OWNER_REQUIRED')
        if self._invalid:
            raise ProfileUnavailable('PROFILE_METADATA_CHANGED')
        try:
            if root._api.file_identity(self.handle, root._sid) != self.identity:
                raise ProfileUnavailable('PROFILE_METADATA_CHANGED')
            # Compare IDs while BOTH objects are held. The observer requests read
            # only and shares the owner's existing read/write/delete access.
            with self.store._file(root, self.name, observe=True) as observed:
                if (observed is None or root._api.file_identity(observed, root._sid) != self.identity or
                        self.store._binding(self.handle) != row):
                    raise ProfileUnavailable('PROFILE_METADATA_CHANGED')
        except ProfileUnavailable as error:
            if error.code in ('PROFILE_METADATA_CHANGED', 'PROFILE_METADATA_SHAPE'):
                self._invalid = True
            raise

    def transition(self, old, new):
        self.check(old)
        self.store._metadata._api.write(self.handle, encode_record(new, canonical=new['version'] == 2), rewrite=True)

    def retain(self):
        # A duplicate keeps the same file object and share reservation across
        # the checked transition-writer close and same-Store handoff.
        api = self.store._metadata._api
        self._handoff = ctypes.c_void_p()
        api.duplicate_into(self.handle, self._handoff)
        self.close()
        self.handle, self._handoff = self._handoff, None

    def close(self):
        api = self.store._metadata._api
        try:
            api.known()
            api.close(self.handle)
        except BaseException:
            self.store._uncertain = True
            raise


class _SessionAPI(_WindowsDownloadAPI):
    """Only the missing held-relative metadata/byte-lock operations; no browser/process engine."""
    def __init__(self):
        self._session_pending = None
        super().__init__()
        w = self.w
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.FindWindowExW.argtypes = (w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR)
        self.user.FindWindowExW.restype = w.HWND
        for name, args in (
            ('WriteFile', (w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p)),
            ('SetEndOfFile', (w.HANDLE,)),
            ('FlushFileBuffers', (w.HANDLE,)),
            ('DuplicateHandle', (w.HANDLE, w.HANDLE, w.HANDLE, ctypes.POINTER(w.HANDLE),
                                 w.DWORD, w.BOOL, w.DWORD)),
            ('LockFileEx', (w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.DWORD, ctypes.c_void_p)),
        ):
            function = getattr(self.k, name)
            function.argtypes, function.restype = args, w.BOOL
        self.k.GetFinalPathNameByHandleW.argtypes = (w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD)
        self.k.GetFinalPathNameByHandleW.restype = w.DWORD
        self.k.GetDriveTypeW.argtypes = (w.LPCWSTR,)
        self.k.GetDriveTypeW.restype = w.UINT
        self.k.GetVolumeInformationByHandleW.argtypes = (
            w.HANDLE, w.LPWSTR, w.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, w.LPWSTR, w.DWORD)
        self.k.GetVolumeInformationByHandleW.restype = w.BOOL
        self.n.NtSetInformationFile.argtypes = (w.HANDLE, ctypes.POINTER(self.IOStatus), ctypes.c_void_p,
                                               w.DWORD, ctypes.c_int)
        self.n.NtSetInformationFile.restype = ctypes.c_int32

    def known(self):
        if (self._session_pending is not None or getattr(self, '_pending_open', None) is not None or
                getattr(self, '_pending_query', None) is not None):
            raise ProfileUnavailable('PROFILE_NATIVE_OPERATION_UNPROVED', owner=self)
        super().known()

    def ensure_persistent_directory_into(self, parent, name, sid, output):
        """Atomic existing/new app container, READ pin only; never ACL-edit or delete an existing root.

        FILE_OPEN_IF applies the supplied SD only to a newly created object. The caller must
        verify the SAME returned directory and strict private ACL where its fixed role requires
        that. This is not the removable profile/Landing creator, whose behavior is unchanged.
        """
        self.known()
        if (type(name) is not str or not name or name in ('.', '..') or
                any(c in name for c in ('\\', '/', ':', '\0')) or output.value is not None):
            raise ProfileUnavailable('PROFILE_STORE_DIRECTORY_NAME', owner=self)
        raw = name.encode('utf-16-le', 'strict')
        if not raw or len(raw) > 65532:
            raise ProfileUnavailable('PROFILE_STORE_DIRECTORY_NAME', owner=self)
        descriptor = self._temporary_slot(2, ctypes.c_void_p())
        self._check(self.a.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            'O:' + sid + 'D:P(A;OICI;FA;;;' + sid + ')', 1, ctypes.byref(descriptor), None),
            'PROFILE_STORE_DIRECTORY_ACL')
        try:
            buffer = ctypes.create_string_buffer(raw + b'\0\0')
            text = self.Unicode(len(raw), len(raw) + 2, ctypes.cast(buffer, ctypes.c_void_p))
            attributes = self.Attributes(ctypes.sizeof(self.Attributes), parent.value,
                                         ctypes.pointer(text), 0x40 | 0x1000, descriptor, None)
            ios = self.IOStatus()
            ios.value.status = 0x103
            arena = (output, ios, parent, buffer, text, attributes, descriptor)
            self._pending_create = arena  # Before HANDLE acquisition or any possible lost return.
            access = 0x00020000 | 0x80 | 0x00100000 | 0x1  # NO DELETE; SHARE_READ still denies rename.
            status = self.n.NtCreateFile(ctypes.byref(output), access, ctypes.byref(attributes),
                ctypes.byref(ios), None, 0x10, 1, 3, 0x1 | 0x20 | 0x00200000, None, 0)
            if status == 0 and output.value and ios.value.status == 0 and ios.information in (1, 2):
                if ios.information == 2:
                    self._created_root = arena
                self._pending_create = None
                return 'created' if ios.information == 2 else 'opened'
            if (status & 0xffffffff) == 0xc0000043 and not output.value:
                self._pending_create = None  # Definite sharing violation acquired no object.
                raise ProfileUnavailable('PROFILE_STORE_BUSY', owner=self)
            raise ProfileUnavailable('PROFILE_STORE_DIRECTORY_OPEN_UNPROVED', owner=self)
        finally:
            if self._pending_create is None:
                self._release_temporary(2)

    def file_into(self, parent, name, sid, output, *, create=False, write=False, shared=False, delete=True,
                  share_delete=False):
        self.known()
        if (type(name) is not str or not name or name in ('.', '..') or
                any(c in name for c in ('\\', '/', ':', '\0'))):
            raise ProfileUnavailable('PROFILE_METADATA_NAME')
        raw = name.encode('utf-16-le', 'strict')
        if len(raw) > 65532:
            raise ProfileUnavailable('PROFILE_METADATA_NAME')
        descriptor = None
        if create:
            descriptor = self._temporary_slot(2, ctypes.c_void_p())
            self._check(self.a.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                'O:' + sid + 'D:P(A;OICI;FA;;;' + sid + ')', 1, ctypes.byref(descriptor), None),
                'PROFILE_METADATA_ACL')
        buffer = ctypes.create_string_buffer(raw + b'\0\0')
        text = self.Unicode(len(raw), len(raw) + 2, ctypes.cast(buffer, ctypes.c_void_p))
        attributes = self.Attributes(ctypes.sizeof(self.Attributes), parent.value,
                                    ctypes.pointer(text), 0x40 | 0x1000, descriptor, None)
        ios = self.IOStatus()
        ios.value.status = 0x103
        arena = (output, ios, parent, buffer, text, attributes, descriptor)
        self._session_pending = arena  # Publish every output/buffer BEFORE native acquisition.
        access = 0x00020000 | 0x80 | 0x00100000 | 0x1 | (0x00010000 if delete else 0)
        if write:
            # Byte locks keep FILE_WRITE_DATA. Metadata writers use FILE_GENERIC_WRITE for flushing.
            access |= 0x2 if shared else 0x00120116
        status = self.n.NtCreateFile(ctypes.byref(output), access, ctypes.byref(attributes),
            ctypes.byref(ios), None, 0x80, 7 if share_delete else (3 if shared else 1), 2 if create else 1,
            0x40 | 0x20 | 0x00200000, None, 0)  # NON_DIRECTORY/SYNCHRONOUS/OPEN_REPARSE_POINT.
        unsigned = status & 0xffffffff
        if status == 0 and output.value and ios.value.status == 0 and ios.information == (2 if create else 1):
            self._session_pending = None
            if create:
                self._release_temporary(2)
            return True
        absent = unsigned in (0xc0000034, 0xc000003a)
        collision = unsigned == 0xc0000035
        if unsigned == 0xc0000043 and not output.value:  # Definite sharing violation, no acquired HANDLE.
            self._session_pending = None
            if create:
                self._release_temporary(2)
            raise ProfileUnavailable('PROFILE_IN_USE' if name == 'lockfile' else 'PROFILE_BUSY', owner=self)
        if not output.value and (absent and not create or collision and create):
            self._session_pending = None
            if create:
                self._release_temporary(2)
            return False
        raise ProfileUnavailable('PROFILE_METADATA_OPEN_UNPROVED', owner=self)

    def file_identity(self, handle, sid):
        result = self.file_information(handle)
        self.verify_file_acl(handle, sid)
        return result[0]

    def lock_first_byte(self, handle):
        self.known()
        class Overlapped(ctypes.Structure):
            _fields_ = [('internal', ctypes.c_size_t), ('internal_high', ctypes.c_size_t),
                        ('offset', ctypes.c_uint32), ('offset_high', ctypes.c_uint32), ('event', ctypes.c_void_p)]
        overlap = Overlapped()
        self._session_pending = (handle, overlap)
        if self.k.LockFileEx(handle, 3, 0, 1, 0, ctypes.byref(overlap)):
            self._session_pending = None
            return
        code = ctypes.get_last_error()
        if code == 33:  # ERROR_LOCK_VIOLATION, FAIL_IMMEDIATELY acquired nothing.
            self._session_pending = None
            raise ProfileUnavailable('PROFILE_BUSY')
        raise ProfileUnavailable('PROFILE_LOCK_UNPROVED', owner=self)

    def write(self, handle, payload, *, rewrite=False):
        self.known()
        if type(payload) is not bytes or len(payload) > _LIMIT:
            raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
        buffer, count = ctypes.create_string_buffer(payload), self.w.DWORD()
        if rewrite:
            self.rewind(handle)
        self._session_pending = (handle, buffer, count)
        if not self.k.WriteFile(handle, buffer, len(payload), ctypes.byref(count), None) or count.value != len(payload):
            raise ProfileUnavailable('PROFILE_METADATA_WRITE_UNPROVED', owner=self)
        self._session_pending = (handle,)
        if rewrite and not self.k.SetEndOfFile(handle):
            raise ProfileUnavailable('PROFILE_METADATA_TRUNCATE_UNPROVED', owner=self)
        if not self.k.FlushFileBuffers(handle):
            raise ProfileUnavailable('PROFILE_METADATA_FLUSH_UNPROVED', owner=self)
        self._session_pending = None

    def duplicate_into(self, handle, output):
        self.known()
        process = self.k.GetCurrentProcess()
        self._session_pending = (handle, output)
        if not self.k.DuplicateHandle(process, handle, process, ctypes.byref(output), 0, False, 2) or not output.value:
            raise ProfileUnavailable('PROFILE_METADATA_DUPLICATE_UNPROVED', owner=self)
        self._session_pending = None

    def mark_binding_delete(self, handle):
        self.known()
        flag = ctypes.c_ubyte(1)  # FILE_DISPOSITION_INFO.DeleteFile.
        self._session_pending = (handle, flag)
        if not self.k.SetFileInformationByHandle(handle, 4, ctypes.byref(flag), ctypes.sizeof(flag)):
            if ctypes.get_last_error() in (5, 32):  # Definite access/share refusal.
                self._session_pending = None
                raise ProfileUnavailable('PROFILE_METADATA_DELETE_REFUSED', owner=self)
            raise ProfileUnavailable('PROFILE_METADATA_DELETE_UNPROVED', owner=self)
        self._session_pending = None

    def require_finish_volume(self, parent, drive):
        self.known()
        fs = ctypes.create_unicode_buffer(16)
        if (self.k.GetDriveTypeW(drive) != 3 or  # DRIVE_FIXED
                not self.k.GetVolumeInformationByHandleW(parent, None, 0, None, None, None, fs, len(fs)) or
                fs.value != 'NTFS'):
            raise ProfileUnavailable('PROFILE_FINISH_VOLUME_UNPROVED', owner=self)

    def rename_finish(self, handle, parent, name):
        """Publish a prepared file relative to the held root using FileRenameInformation."""
        self.known()
        if not re.fullmatch(r'[a-z-]+\.json', name):
            raise ProfileUnavailable('PROFILE_METADATA_NAME')
        raw = name.encode('utf-16-le')

        class Rename(ctypes.Structure):
            _fields_ = [('replace', ctypes.c_ubyte), ('root', ctypes.c_void_p),
                        ('length', ctypes.c_uint32), ('name', ctypes.c_ubyte * len(raw))]

        value = Rename(0, parent.value, len(raw))  # ReplaceIfExists is false, including on collision.
        value.name[:] = raw
        ios = self.IOStatus()
        ios.value.status = 0x103
        self._session_pending = (handle, parent, value, ios)
        status = self.n.NtSetInformationFile(handle, ctypes.byref(ios), ctypes.byref(value), ctypes.sizeof(value), 10)
        if status != 0 or ios.value.status != 0:
            raise ProfileUnavailable('PROFILE_FINISH_PUBLICATION_UNPROVED', owner=self)
        self._session_pending = None

    def observed_busy(self, path):
        self.known()
        # Chromium base/win/message_window.cc uses this class and exact profile-path title. This is an
        # observed busy check only; missing windows cannot certify absence on other sessions/desktops.
        return bool(self.user.FindWindowExW(ctypes.c_void_p(-3), None, 'Chrome_MessageWindow', str(path)))

    def final_path(self, handle):
        self.known()
        buffer = ctypes.create_unicode_buffer(32768)
        self._session_pending = (handle, buffer)
        size = self.k.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)  # NORMALIZED + VOLUME_NAME_DOS.
        if not 0 < size < len(buffer):
            raise ProfileUnavailable('PROFILE_CANONICAL_PATH_UNPROVED', owner=self)
        value = buffer.value
        if (not value.startswith('\\\\?\\') or value.startswith('\\\\?\\UNC\\') or
                len(value) < 7 or value[5:7] != ':\\'):
            raise ProfileUnavailable('PROFILE_CANONICAL_PATH_UNPROVED', owner=self)
        value = value[4:]
        drive = value[:3]  # Query the actual canonical DOS drive root, including its required trailing slash.
        self._session_pending = (handle, buffer, drive)
        if self.k.GetDriveTypeW(drive) not in (2, 3, 6):  # REMOVABLE, FIXED, RAMDISK; no remote/unknown fallback.
            raise ProfileUnavailable('PROFILE_LOCAL_VOLUME_UNPROVED', owner=self)
        self._session_pending = None
        return value

    def require_local_drive(self, drive):
        self.known()
        if type(drive) is not str or len(drive) != 3 or drive[1:] != ':\\':
            raise ProfileUnavailable('PROFILE_LOCAL_VOLUME_UNPROVED', owner=self)
        self._session_pending = (drive,)
        if self.k.GetDriveTypeW(drive) not in (2, 3, 6):
            raise ProfileUnavailable('PROFILE_LOCAL_VOLUME_UNPROVED', owner=self)
        self._session_pending = None
