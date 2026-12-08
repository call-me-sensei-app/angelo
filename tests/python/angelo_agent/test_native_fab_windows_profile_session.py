# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure ownership/state fixtures; no Windows ABI, Chrome or persistence acceptance."""
import suite_isolation  # noqa: F401
import ctypes
from contextlib import contextmanager
import json
from pathlib import Path, PureWindowsPath
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import fab_browser_profile_session_windows as profile
from angelo_agent import fab_browser_profile_finish_windows as finish
from angelo_agent import connections, fab_browser_windows_store_setup as setup, private_profile_registry
from angelo_agent.fab_browser_download_file_windows import CHUNK, DownloadFileUnavailable
from angelo_agent.fab_browser_process_windows import WindowsBrowserCleanupUnavailable, WindowsBrowserProcess
from angelo_agent.fab_browser_profile_metadata_windows import _SessionAPI
from angelo_agent.fab_browser_profile_windows import PrivateWindowsProfile, _native_structures


class Model:
    def __init__(self):
        self.nodes, self.handles, self.locks, self.closed, self.events = {}, {}, {}, set(), []
        self.file_handles = {}
        self.next = self.next_file_id = 1
        self.sid = 'S-1-5-21-100'
        self.fail_write = self.fail_close = self.pending = self.busy = False
        self.fail_close_key = None
        self.fail_retained_commit_close = False
        self.fail_binding_write = False
        self.fail_acl = self.reparse = False
        self.global_locked = False

    def node(self, key):
        if key not in self.nodes:
            self.nodes[key] = dict(identity=(7, self.next_file_id.to_bytes(16, 'little')), data=b'')
            self.next_file_id += 1
        return self.nodes[key]

    def opened(self, key, output):
        output.value = self.next
        self.next += 1
        self.handles[output.value] = key


class FakeAPI:
    def __init__(self, model):
        self.m = model
        self._session_pending = None

    def known(self):
        if self.m.pending or self._session_pending is not None:
            raise profile.ProfileUnavailable('PROFILE_NATIVE_OPERATION_UNPROVED', owner=self)

    def file_into(self, parent, name, sid, output, *, create=False, write=False, shared=False, delete=True,
                  share_delete=False):
        self.known()
        key = self.m.handles[parent.value] + '/' + name
        if create and key in self.m.nodes or not create and key not in self.m.nodes:
            return False
        node = self.m.node(key)
        flags = dict(write=write, shared=shared, delete=delete, share_delete=share_delete)
        if name in (profile.BINDING, finish.FINISH_FILE, finish.FINISH_STAGING_FILE):
            for opened in self.m.file_handles.values():
                if opened.node is not node:
                    continue
                old = opened.flags
                if ((write and not (old['shared'] or old['share_delete'])) or
                        (delete and not old['share_delete']) or
                        (old['write'] and not (shared or share_delete)) or
                        (old['delete'] and not share_delete)):
                    raise profile.ProfileUnavailable('PROFILE_BUSY')
        self.m.opened(key, output)
        self.m.file_handles[output.value] = SimpleNamespace(node=node, position=0, flags=flags, marked=False)
        self.m.events.append(('open', name, create, flags))
        return True

    def file_identity(self, handle, sid):
        self.known()
        if sid != self.m.sid or self.m.fail_acl:
            raise profile.ProfileUnavailable('DACL_NOT_PRIVATE')
        return self.m.file_handles[handle.value].node['identity']

    def file_information(self, handle):
        node = self.m.file_handles[handle.value].node
        return node['identity'], len(node['data'])

    def lock_first_byte(self, handle):
        self.known()
        key = self.m.handles[handle.value]
        if key in self.m.locks:
            raise profile.ProfileUnavailable('PROFILE_BUSY')
        self.m.locks[key] = handle.value
        # Events report native path spellings. Handle and lock tables use the model's internal keys.
        self.m.events.append(('private_lock', str(Path(key)), self.m.global_locked))

    def read(self, handle, maximum):
        self.known()
        if type(maximum) is not int or not 0 < maximum <= CHUNK:
            raise DownloadFileUnavailable('DOWNLOAD_READ_BOUND')
        opened = self.m.file_handles[handle.value]
        start = opened.position
        opened.position += maximum
        return opened.node['data'][start:start + maximum]

    def rewind(self, handle):
        self.known()
        self.m.file_handles[handle.value].position = 0

    def write(self, handle, payload, *, rewrite=False):
        self.known()
        key = self.m.handles[handle.value]
        if self.m.fail_write or (self.m.fail_binding_write and key.endswith('/' + profile.BINDING)):
            raise profile.ProfileUnavailable('PROFILE_METADATA_WRITE_UNPROVED')
        opened = self.m.file_handles[handle.value]
        assert opened.flags['write']
        opened.node['data'] = payload
        self.m.events.append(('write', handle.value, payload, rewrite))

    def duplicate_into(self, handle, output):
        self.known()
        self.m.opened(self.m.handles[handle.value], output)
        self.m.file_handles[output.value] = self.m.file_handles[handle.value]
        self.m.events.append(('duplicate', handle.value, output.value))

    def close(self, handle):
        if handle.value is None:
            return
        self.known()
        key = self.m.handles[handle.value]
        opened = self.m.file_handles.get(handle.value)
        retained_writer = (key.endswith('/' + profile.BINDING) and opened.flags['write'] and
                           b'"state":"retained"' in opened.node['data'])
        if (self.m.fail_close or key == self.m.fail_close_key or
                (self.m.fail_retained_commit_close and retained_writer)):
            self.m.pending = True  # Model a permanently unknown close, never numeric retry.
            raise profile.ProfileUnavailable('PROFILE_HANDLE_CLOSE_UNPROVED')
        assert handle.value not in self.m.closed
        if self.m.locks.get(key) == handle.value:
            self.m.locks.pop(key)
        opened = self.m.file_handles.pop(handle.value, None)
        if (opened is not None and opened.marked and self.m.nodes.get(key) is opened.node and
                all(other is not opened for other in self.m.file_handles.values())):
            del self.m.nodes[key]
        self.m.closed.add(handle.value)
        self.m.events.append(('close', handle.value))
        handle.value = None

    def mark_binding_delete(self, handle):
        self.known()
        opened = self.m.file_handles[handle.value]
        assert opened.flags['delete']
        opened.marked = True
        self.m.events.append(('mark_delete', handle.value, opened.node['identity']))

    def require_finish_volume(self, parent, drive):
        self.known()
        assert parent.value in self.m.handles and drive

    def rename_finish(self, handle, parent, name):
        self.known()
        source = self.m.handles[handle.value]
        target = self.m.handles[parent.value] + '/' + name
        opened = self.m.file_handles[handle.value]
        assert opened.flags['delete'] and not opened.flags['write'] and not self.m.global_locked
        if target in self.m.nodes:
            raise profile.ProfileUnavailable('PROFILE_FINISH_PUBLICATION_UNPROVED')
        assert self.m.nodes[source] is opened.node
        self.m.nodes[target] = self.m.nodes.pop(source)
        self.m.handles[handle.value] = target
        self.m.events.append(('publish_finish', source, target))

    def observed_busy(self, path):
        return self.m.busy

    def entries(self, handle, deadline):
        prefix = self.m.handles[handle.value] + '/'
        return iter(key[len(prefix):] for key in tuple(self.m.nodes)
                    if key.startswith(prefix) and '/' not in key[len(prefix):])


def root_factory(model):
    class Root:
        def __init__(self, path, *, create, persistent=False):
            self.path = Path(path)
            self._persistent, self._released = persistent, False
            self._api, self._sid = FakeAPI(model), model.sid
            self._handles = [ctypes.c_void_p()]
            key = str(path)
            if create and key in model.nodes:
                raise profile.ProfileUnavailable('PROFILE_COLLISION', owner=self)
            if not create and key not in model.nodes:
                raise profile.ProfileUnavailable('PROFILE_ROOT_MISSING', owner=self)
            self.identity = model.node(key)['identity']
            model.opened(key, self._handles[0])

        def verify(self):
            if self._released:
                raise profile.ProfileUnavailable('PROFILE_ROOT_CLOSED')
            self._api.known()
            if self._sid != model.sid or model.fail_acl or model.reparse:
                raise profile.ProfileUnavailable('PROFILE_CHANGED')
            if self.identity != model.nodes[str(self.path)]['identity']:
                raise profile.ProfileUnavailable('PROFILE_CHANGED')
            return True

        def release(self):
            if self._released:
                return
            for handle in self._handles:
                self._api.close(handle)
            self._released = True

        def remove(self, deadline):
            self.verify()
            model.events.append(('remove', str(self.path)))
            for key in list(model.nodes):
                if key == str(self.path) or key.startswith(str(self.path) + '/'):
                    model.nodes.pop(key)
            self.release()
    return Root


class WindowsProfileSessionTests(unittest.TestCase):
    def setUp(self):
        self.model = Model()
        fixture_root = Path(Path(__file__).anchor) / 'private-fixture'
        self.directory, self.scratch = fixture_root / 'connections', fixture_root / 'scratch'
        self.model.node(str(self.directory))
        self.model.node(str(self.scratch))
        self.remembered = {'/other-private-profile'}
        self.real_remember = profile.private_roots.remember_profiles
        def remember(directory, records, *, locked, reader, writer):
            self.assertTrue(locked)
            self.assertEqual(Path(directory), self.directory)
            self.assertTrue(self.model.global_locked)
            self.assertTrue(callable(reader))
            self.assertTrue(callable(writer))
            self.remembered.update(r['native_profile'] for r in records)
            return True
        def write_copy(folder, name, payload, owner):
            self.assertTrue(self.model.global_locked)
            self.model.node(str(folder) + '/' + name)['data'] = payload
        @contextmanager
        def global_lock(directory, name='connections.lock'):
            self.assertEqual(Path(directory), self.directory)
            if self.model.global_locked:
                raise profile.ProfileUnavailable('PROFILE_BUSY')
            self.model.global_locked = True
            self.model.events.append(('global_enter', str(directory)))
            try:
                yield
            finally:
                self.model.global_locked = False
                self.model.events.append(('global_exit', str(directory)))
        def prepare(value, directory, scratch):
            root = root_factory(self.model)
            value.directory = Path(directory)
            value.binding_directory = value.directory / setup.PRIVATE_LEAF
            value.scratch = Path(scratch) / setup.PRIVATE_LEAF
            value._parents = [root(directory, create=False), root(scratch, create=False)]
            value._metadata = root(value.binding_directory,
                                   create=str(value.binding_directory) not in self.model.nodes, persistent=True)
            value._scratch = root(value.scratch, create=str(value.scratch) not in self.model.nodes, persistent=True)
            value._complete, value._released = True, False
            value._store_owner = None
            value._legacy_uncertain = False
            value._legacy_handles = [None]
        self.setup_builder = prepare
        self.patches = [patch.object(profile.private_roots, 'remember_profiles', side_effect=remember),
                        patch.object(private_profile_registry, 'write_windows_copy', side_effect=write_copy),
                        patch.object(profile.private_roots, 'declare'),
                        patch.object(connections, 'metadata_lock', side_effect=global_lock),
                        patch.object(setup._SetupRoots, '__init__', prepare)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.store = self.store_new()

    def store_new(self):
        return profile.WindowsProfileStore(self.directory, self.scratch, _root_factory=root_factory(self.model))

    def test_create_reads_the_registry_with_a_bound_under_the_global_lock(self):
        registry = str(self.directory) + '/' + profile.private_roots.RETAINED_PROFILES
        self.model.node(registry)['data'] = b' ' * (profile.private_roots.RETAINED_LIMIT + 1)
        parent = self.store._setup._parents[0]
        original = parent._api.file_information

        def inspect(handle):
            self.assertTrue(self.model.global_locked)
            return original(handle)

        with patch.object(parent._api, 'file_information', side_effect=inspect), \
                patch.object(parent._api, 'read', wraps=parent._api.read) as read, \
                patch.object(profile.private_roots, 'remember_profiles', self.real_remember):
            with self.assertRaisesRegex(profile.ProfileUnavailable, 'PRIVACY_REGISTRATION_FAILED') as caught:
                self.store.create()
            read.assert_not_called()
        del self.model.nodes[registry]
        caught.exception.owner.cancel_pending()

    def test_bad_backup_refuses_purge_before_changing_the_binding(self):
        lease = self.store.create()
        registry = str(self.directory) + '/' + profile.private_roots.LAST_GOOD
        self.model.node(registry)['data'] = b' ' * (profile.private_roots.RETAINED_LIMIT + 1)
        original = self.store._binding()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PRIVACY_REGISTRATION_FAILED'):
            lease.cancel_pending()
        self.assertEqual(self.store._binding(), original)
        self.assertIn(str(lease.path), self.model.nodes)
        del self.model.nodes[registry]
        lease.cancel_pending()

    def browser(self, lease):
        browser = WindowsBrowserProcess.__new__(WindowsBrowserProcess)
        browser._lock, browser._clock = threading.RLock(), lambda: 0
        browser._profile_lease = lease
        browser._manual_login = browser._retention_revoked = False
        browser._profile_owner, browser._spawn_attempted = None, True
        browser._closed, browser._drained = False, False
        browser._pipes, browser._process = object(), profile.ChildProcess.__new__(profile.ChildProcess)
        browser.profile = lease.claim(browser)
        return browser

    def drain(self, browser):
        browser._closed, browser._drained, browser._pipes = True, True, None

    def test_create_drain_retain_resume_keeps_native_profile_but_new_browser_owner(self):
        from angelo_agent import fab_browser_connection as connection, fab_browser_platform as platform
        from angelo_agent import fab_browser_process_windows as windows

        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        lease.finish_drained(browser, retain=True)
        handoff = lease._binding.handle
        self.assertIs(self.model.file_handles[handoff.value].node, self.model.nodes[
            str(self.store.binding_directory) + '/' + profile.BINDING])
        unrelated = str(self.directory.parent / 'unrelated-profile')
        for name, size in ((private_profile_registry.RETAINED_PROFILES, CHUNK - 1),
                           (private_profile_registry.LAST_GOOD, CHUNK)):
            registry = self.model.node(str(self.directory) + '/' + name)
            payload = json.dumps([str(lease.path), unrelated]).encode()
            registry['data'] = payload.ljust(size)

        with patch.object(platform, '_platform_name', return_value='win32'), \
                patch.object(windows, 'chrome_program', return_value='fixture-chrome.exe'), \
                patch.object(connection, '_open_profile_connection') as open_profile:
            connection.create_owned_connection(store=self.store, login_mode='manual')
        reopened = open_profile.call_args.args[0]
        self.assertFalse(open_profile.call_args.kwargs['manual'])
        self.assertEqual((reopened.path, reopened.identity, reopened.generation),
                         (lease.path, lease.identity, lease.generation))
        self.assertIs(reopened._binding.handle, handoff)
        fresh = self.browser(reopened)
        self.assertIsNot(fresh, browser)
        self.assertFalse(hasattr(reopened, 'account_verified'))
        self.assertEqual(reopened._row['state'], 'pending')
        self.drain(fresh)
        with patch.object(private_profile_registry, '_write_list') as write:
            reopened.finish_drained(fresh)
        self.assertEqual([call.args[1:3] for call in write.call_args_list],
                         [(private_profile_registry.RETAINED_PROFILES, [unrelated]),
                          (private_profile_registry.LAST_GOOD, [unrelated])])
        self.store.close()

    def test_registry_reader_preserves_native_error_and_rejects_short_or_changed_data(self):
        name = private_profile_registry.RETAINED_PROFILES
        node = self.model.node(str(self.directory) + '/' + name)
        node['data'] = b'[]'
        api = self.store._setup._parents[0]._api
        error = DownloadFileUnavailable('DOWNLOAD_READ')
        with patch.object(api, 'read', side_effect=error), self.assertRaises(DownloadFileUnavailable) as caught:
            self.store._registry_reader(name)
        self.assertIs(caught.exception, error)
        with patch.object(api, 'read', side_effect=[b'[', b'']), \
                self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_METADATA_CHANGED'):
            self.store._registry_reader(name)
        with patch.object(api, 'file_information', side_effect=[(node['identity'], 2), (node['identity'], 3)]), \
                self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_METADATA_CHANGED'):
            self.store._registry_reader(name)

    def test_cleanup_retries_registry_after_removal_with_the_same_prelaunch_lease(self):
        from angelo_agent import fab_browser_connection as connection, fab_browser_platform as platform, fab_host
        from angelo_agent import fab_browser_process_windows as windows

        other_primary = str(self.directory.parent / 'other-primary')
        other_backup = str(self.directory.parent / 'other-backup')

        def remember_then_fail(path):
            for name, sibling in ((private_profile_registry.RETAINED_PROFILES, other_primary),
                                  (private_profile_registry.LAST_GOOD, other_backup)):
                self.model.node(str(self.directory) + '/' + name)['data'] = json.dumps([str(path), sibling]).encode()
            raise OSError('Fixture prelaunch metadata failure')

        def write_list(folder, name, entries, **kwargs):
            if name == private_profile_registry.LAST_GOOD and block_backup:
                raise OSError('Fixture replace refused')
            self.model.node(str(folder) + '/' + name)['data'] = json.dumps(entries).encode()

        block_backup = True
        driver = fab_host.Driver(lambda **kw: connection.create_owned_connection(store=self.store, **kw), None)
        with patch.object(platform, '_platform_name', return_value='win32'), \
                patch.object(windows, 'chrome_program', return_value='fixture-chrome.exe'), \
                patch.object(windows.WindowsBrowserProcess, '__init__') as spawn, \
                patch.object(self.store, '_remember', side_effect=remember_then_fail), \
                patch.object(private_profile_registry, '_write_list', side_effect=write_list):
            with self.assertRaises(connection.BrowserUnavailable):
                driver.connect(threading.Event(), False)
            owner = driver.partial
            lease = self.store._partial
            self.assertIs(owner.native, lease)
            with self.assertRaises(connection.BrowserUnavailable):
                driver.close()
            self.assertIs(driver.partial, owner)
            self.assertEqual(self.store._binding()['state'], 'cleanup_required')
            self.assertNotIn(str(lease.path), self.model.nodes)
            self.assertFalse(self.store._closed)
            block_backup = False
            driver.close()
            spawn.assert_not_called()
        self.assertIsNone(driver.partial)
        self.assertTrue(self.store._closed)
        self.assertNotIn(str(self.store.binding_directory) + '/' + profile.BINDING, self.model.nodes)
        self.assertEqual(self.model.events.count(('remove', str(lease.path))), 1)
        backup_key = str(self.directory) + '/' + private_profile_registry.LAST_GOOD
        self.assertEqual(json.loads(self.model.nodes[backup_key]['data']), [other_backup])

    def test_publication_collision_preserves_intervening_canonical_entry(self):
        key = str(self.store.binding_directory) + '/' + profile.BINDING
        api = self.store._metadata._api
        open_file = api.file_into
        foreign = b'intervening entry'
        def collide(parent, name, sid, output, **flags):
            if name == profile.BINDING and flags.get('create'):
                self.model.node(key)['data'] = foreign
            return open_file(parent, name, sid, output, **flags)
        with patch.object(api, 'file_into', side_effect=collide), \
                self.assertRaisesRegex(profile.ProfileUnavailable, 'METADATA_COLLISION') as caught:
            self.store.create()
        lease = caught.exception.owner
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'METADATA_OWNER_REQUIRED'):
            lease.cancel_pending()
        self.assertEqual(self.model.nodes[key]['data'], foreign)
        self.assertIn(str(lease.path), self.model.nodes)

    def test_binding_handle_survives_readback_refusal_and_partial_registry_retry(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        binding = lease._binding.handle
        binding_number = binding.value
        root = self.store._metadata
        api = root._api
        key = str(root.path) + '/' + profile.BINDING
        original = self.model.nodes[key]
        names = (private_profile_registry.RETAINED_PROFILES, private_profile_registry.LAST_GOOD)
        for name in names:
            self.model.node(str(self.directory) + '/' + name)['data'] = json.dumps(
                [str(lease.path), str(self.directory / name)]).encode()

        def write_copy(folder, name, payload, owner):
            self.assertIs(self.model.file_handles[binding.value].node, original)
            self.assertEqual(binding.value, binding_number)
            self.assertTrue(self.model.global_locked)
            for access in ({'write': True, 'delete': False}, {'write': False, 'delete': True}):
                with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_BUSY'):
                    api.file_into(root._handles[-1], profile.BINDING, root._sid, ctypes.c_void_p(),
                                  share_delete=True, **access)
            if name == names[1] and fail_backup:
                raise PermissionError('Fixture registry replacement refused')
            self.model.nodes[str(folder) + '/' + name]['data'] = payload

        open_file = api.file_into
        refuse_observer = fail_backup = True
        def observe(parent, name, sid, output, **flags):
            nonlocal refuse_observer
            if name == profile.BINDING and refuse_observer and lease._row['state'] == 'cleanup_required':
                refuse_observer = False
                raise profile.ProfileUnavailable('PROFILE_BUSY')
            return open_file(parent, name, sid, output, **flags)

        with (patch.object(api, 'file_into', side_effect=observe),
              patch.object(private_profile_registry, 'write_windows_copy', side_effect=write_copy)):
            with self.assertRaises(WindowsBrowserCleanupUnavailable) as first:
                browser.close()
            self.assertEqual(first.exception.cleanup_error.code, 'PROFILE_BUSY')
            self.assertIn(str(lease.path), self.model.nodes)
            self.assertEqual(binding.value, binding_number)
            with self.assertRaises(WindowsBrowserCleanupUnavailable) as second:
                browser.close()
            self.assertEqual(second.exception.cleanup_error.code, 'PROFILE_PRIVACY_REGISTRATION_FAILED')
            self.assertNotIn(str(lease.path), self.model.nodes)
            self.assertIs(lease._browser, browser)
            self.assertEqual(binding.value, binding_number)
            self.assertIs(self.model.nodes[key], original)
            fail_backup = False
            browser.close()
        self.assertEqual(self.model.events.count(('remove', str(lease.path))), 1)
        self.assertIn(('mark_delete', binding_number, original['identity']), self.model.events)
        self.assertIsNone(binding.value)
        self.assertTrue(lease._released)
        for name in names:
            self.assertEqual(json.loads(self.model.nodes[str(self.directory) + '/' + name]['data']),
                             [str(self.directory / name)])

    def test_canonical_observer_rejects_displaced_live_handle_before_destructive_work(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        key = str(self.store.binding_directory) + '/' + profile.BINDING
        original = self.model.nodes.pop(key)
        # Inject a namespace fault beyond the sharing model. Both objects live,
        # so the observer must distinguish identical bytes on distinct file IDs.
        replacement = self.model.node(key)
        replacement['data'] = original['data']
        with self.assertRaises(WindowsBrowserCleanupUnavailable) as caught:
            browser.close()
        self.assertEqual(caught.exception.cleanup_error.code, 'PROFILE_METADATA_CHANGED')
        self.assertIn(str(lease.path), self.model.nodes)
        self.assertIs(self.model.nodes[key], replacement)
        self.assertNotIn(('remove', str(lease.path)), self.model.events)

    def test_registry_rename_with_unknown_close_blocks_second_copy_and_disposition(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        names = (private_profile_registry.RETAINED_PROFILES, private_profile_registry.LAST_GOOD)
        for name in names:
            self.model.node(str(self.directory) + '/' + name)['data'] = json.dumps([str(lease.path)]).encode()
        called = []
        native = SimpleNamespace(create=lambda *_: 91, set_info=lambda *_: True,
                                 close=lambda handle: called.append(handle) or False, invalid=-1)

        def write_copy(folder, name, payload, owner):
            called.append(name)
            self.model.nodes[str(folder) + '/' + name]['data'] = payload  # Rename committed.
            owner.replace('fixture-source', folder / name)

        with (patch.object(profile.win32_replace, '_bind', return_value=native),
              patch.object(private_profile_registry, 'write_windows_copy', side_effect=write_copy)):
            with self.assertRaises(WindowsBrowserCleanupUnavailable) as caught:
                browser.close()
            self.assertEqual(caught.exception.cleanup_error.code, 'PROFILE_PRIVACY_REGISTRATION_FAILED')
            with self.assertRaises(WindowsBrowserCleanupUnavailable) as retry:
                browser.close()
        self.assertEqual(retry.exception.cleanup_error.code, 'PROFILE_METADATA_CLOSE_UNPROVED')
        self.assertIs(lease._browser, browser)
        self.assertTrue(self.store._registry_replace.uncertain)
        self.assertEqual(called, [names[0], 91])
        self.assertIn(lease._binding.handle.value, self.model.file_handles)
        self.assertFalse(any(event[0] == 'mark_delete' for event in self.model.events))

    def test_disposition_refusal_retries_with_same_binding_identity_and_browser_owner(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        api = self.store._metadata._api
        binding_key = str(self.store.binding_directory) + '/' + profile.BINDING
        refusal = OSError('Fixture disposition refused')
        with patch.object(api, 'mark_binding_delete', side_effect=refusal), \
                self.assertRaises(WindowsBrowserCleanupUnavailable) as caught:
            browser.close()
        original = self.model.nodes[binding_key]
        self.assertIs(caught.exception.cleanup_error, refusal)
        self.assertIs(caught.exception.owner, browser)
        self.assertIs(lease._browser, browser)
        self.assertFalse(lease._released)
        self.assertNotIn(str(lease.path), self.model.nodes)

        browser.close()
        marked = [event[2] for event in self.model.events if event[0] == 'mark_delete']
        self.assertEqual(marked, [original['identity']])
        self.assertEqual(self.model.events.count(('remove', str(lease.path))), 1)
        self.assertNotIn(binding_key, self.model.nodes)
        self.assertTrue(lease._released)

    def test_cleanup_refuses_completion_if_binding_reappears_after_disposition(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        api = self.store._metadata._api
        binding_key = str(self.store.binding_directory) + '/' + profile.BINDING
        close = api.close
        replacement = None

        def close_then_replace(handle):
            nonlocal replacement
            opened = self.model.file_handles.get(handle.value)
            close(handle)
            if opened is not None and opened.marked:
                self.assertNotIn(binding_key, self.model.nodes)
                replacement = self.model.node(binding_key)
                replacement['data'] = opened.node['data']
                replacement['identity'] = opened.node['identity']  # ID reused after the final close.

        with patch.object(api, 'close', side_effect=close_then_replace):
            with self.assertRaises(WindowsBrowserCleanupUnavailable) as caught:
                browser.close()
        self.assertEqual(caught.exception.cleanup_error.code, 'PROFILE_METADATA_CHANGED')
        self.assertIs(caught.exception.owner, browser)
        self.assertIs(lease._browser, browser)
        self.assertIs(self.model.nodes[binding_key], replacement)
        with self.assertRaises(WindowsBrowserCleanupUnavailable) as retry:
            browser.close()
        self.assertEqual(retry.exception.cleanup_error.code, 'PROFILE_METADATA_OWNER_REQUIRED')
        self.assertIs(self.model.nodes[binding_key], replacement)

    def test_two_product_claims_refuse_while_lifetime_byte_lock_is_held(self):
        lease = self.store.create()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_EXISTS'):
            self.store_new().create()
        browser = self.browser(lease)
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_BUSY'):
            lease.claim(browser)

    def test_unfinished_or_invalid_persisted_rows_never_resume(self):
        lease = self.store.create()
        node = self.model.nodes[str(self.store.binding_directory) + '/' + profile.BINDING]
        for state in ('pending', 'cleanup_required'):
            node['data'] = json.dumps(dict(lease._row, state=state)).encode()
            with self.subTest(state=state), self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED'):
                self.store_new().resume()
        for data in (b'', b'{"state":', node['data'].replace(b'{', b'{"version": 1, ', 1)):
            node['data'] = data
            with self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED') as refused:
                self.store_new().resume()
            self.assertEqual(refused.exception.__cause__.code, 'PROFILE_METADATA_SHAPE')
            self.assertEqual(node['data'], data)

    def test_sid_acl_reparse_and_full_128bit_identity_changes_refuse(self):
        lease = self.store.create()
        for field in ('sid', 'fail_acl', 'reparse', 'identity'):
            old_sid = self.model.sid
            node = self.model.nodes[str(lease.path)]
            old_identity = node['identity']
            if field == 'sid':
                self.model.sid = 'S-1-5-21-other'
            elif field == 'identity':
                node['identity'] = old_identity[0], b'\x80' + old_identity[1][1:]
            else:
                setattr(self.model, field, True)
            with self.subTest(field=field), self.assertRaises(profile.ProfileUnavailable):
                lease.verify()
            self.model.sid, node['identity'] = old_sid, old_identity
            self.model.fail_acl = self.model.reparse = False

    def test_marker_tamper_and_same_prefix_foreign_binding_refuse(self):
        lease = self.store.create()
        marker = self.model.nodes[str(lease.path) + '/' + profile.OWNER_MARKER]
        marker['data'] = b'0' * 32
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'MARKER_CHANGED'):
            lease.verify()
        binding = self.model.nodes[str(self.store.binding_directory) + '/' + profile.BINDING]
        binding['data'] = json.dumps(dict(lease._row, path=str(lease.path) + '-foreign')).encode()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'METADATA_SHAPE'):
            self.store._binding()

    def test_claim_requires_exact_browser_and_mutual_private_binding(self):
        lease = self.store.create()
        with self.assertRaises(profile.ProfileUnavailable):
            lease.claim(SimpleNamespace(_profile_lease=lease))
        browser = WindowsBrowserProcess.__new__(WindowsBrowserProcess)
        browser._profile_lease = object()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'BROWSER_BINDING_UNPROVED'):
            lease.claim(browser)

    def test_observed_external_busy_refuses_without_signalling_or_reuse(self):
        lease = self.store.create()
        self.model.busy = True
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_IN_USE'):
            self.browser(lease)
        self.assertIsNone(lease._browser)

    def test_finish_requires_same_browser_actual_closed_pipe_and_drain_facts(self):
        lease = self.store.create()
        browser = self.browser(lease)
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'DRAIN_UNPROVED'):
            lease.finish_drained(browser, retain=True)
        self.drain(browser)
        browser._pipes = object()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'DRAIN_UNPROVED'):
            lease.finish_drained(browser, retain=True)
        self.assertFalse(lease._released)
        browser._pipes, browser._process = None, object()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'DRAIN_UNPROVED'):
            lease.finish_drained(browser, retain=True)

    def test_cancel_purges_only_exact_pre_spawn_root_and_preserves_registry_union(self):
        lease = self.store.create()
        lease.cancel_pending()
        self.assertTrue(lease._released)
        self.assertNotIn(str(lease.path), self.model.nodes)
        self.assertIsNone(self.store._binding())
        self.assertIn('/other-private-profile', self.remembered)

    def test_failed_metadata_publish_keeps_exact_profile_and_partial_owner(self):
        self.model.fail_binding_write = True
        with self.assertRaises(profile.ProfileUnavailable) as caught:
            self.store.create()
        lease = self.store._partial
        self.assertIs(caught.exception.owner, lease)
        self.assertIn(str(lease.path), self.model.nodes)
        self.assertFalse(lease._released)

    def test_failed_retention_never_releases_lifetime_lock(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        self.model.fail_write = True
        with self.assertRaises(profile.ProfileUnavailable):
            lease.finish_drained(browser, retain=True)
        self.assertFalse(lease._released)
        self.assertTrue(self.model.locks)

    def test_unknown_close_is_permanent_and_does_not_retry_numeric_handle(self):
        self.model.fail_close = True
        with self.assertRaises(profile.ProfileUnavailable):
            self.store.create()
        self.assertTrue(self.store._uncertain)
        count = len(self.model.closed)
        with self.assertRaises(profile.ProfileUnavailable):
            self.store.close()
        self.assertEqual(len(self.model.closed), count)

    def test_retained_is_not_published_when_root_close_fails_after_lifetime_lock_closed(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        self.model.fail_close_key = str(lease.path)
        with self.assertRaises(profile.ProfileUnavailable):
            lease.finish_drained(browser, retain=True)
        row = json.loads(self.model.nodes[str(self.store.binding_directory) + '/' + profile.BINDING]['data'])
        self.assertEqual(row['state'], 'cleanup_required')
        self.assertNotIn(str(lease.path) + '/' + profile.PROFILE_LOCK, self.model.locks)
        self.assertFalse(lease._released)
        self.assertIs(lease._browser, browser)

    def test_disconnect_holds_after_retention_released_the_profile_root(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        api = self.store._metadata._api
        write = api.write

        def fail_retention(handle, payload, *, rewrite=False):
            if json.loads(payload)['state'] == 'retained':
                raise OSError('Fixture definite refusal before write')
            write(handle, payload, rewrite=rewrite)

        with patch.object(api, 'write', side_effect=fail_retention), self.assertRaises(OSError):
            lease.finish_drained(browser, retain=True)
        self.assertTrue(lease._root_released)
        self.assertEqual(self.store._binding()['state'], 'cleanup_required')
        with patch.object(lease, '_open') as reopen, \
                self.assertRaises(WindowsBrowserCleanupUnavailable) as caught:
            browser.close()
        reopen.assert_not_called()
        self.assertEqual(caught.exception.cleanup_error.code, 'PROFILE_RECOVERY_REQUIRED')
        self.assertIs(lease._browser, browser)
        self.assertIn(str(lease.path), self.model.nodes)
        self.assertIn(lease._binding.handle.value, self.model.file_handles)

    def test_claimed_abort_only_admits_exact_definitely_pre_spawn_private_engine(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        browser._process = None
        for attempted in (None, True):
            browser._spawn_attempted = attempted
            with self.subTest(attempted=attempted), self.assertRaisesRegex(profile.ProfileUnavailable, 'PRE_SPAWN_UNPROVED'):
                lease.abort_claim_before_spawn(browser)
        browser._spawn_attempted = False
        lease.abort_claim_before_spawn(browser)
        self.assertTrue(lease._released)

    def test_final_retained_commit_close_uncertainty_keeps_owner_after_known_profile_closure(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        self.model.fail_retained_commit_close = True
        with self.assertRaises(profile.ProfileUnavailable) as caught:
            lease.finish_drained(browser, retain=True)
        row = json.loads(self.model.nodes[str(self.store.binding_directory) + '/' + profile.BINDING]['data'])
        self.assertEqual(row['state'], 'retained')  # Flush succeeded before the unproved close.
        self.assertIsNotNone(lease._binding._handoff.value)
        self.assertEqual(lease._handles, [])
        self.assertTrue(all(handle.value is None for handle in lease._root._handles))
        self.assertTrue(self.store._uncertain)
        self.assertFalse(lease._released)
        self.assertIs(caught.exception.owner, lease)
        self.assertIs(self.store._partial, lease)
        with patch.object(lease, '_open') as reopen, self.assertRaises(WindowsBrowserCleanupUnavailable):
            browser.close()
        reopen.assert_not_called()
        self.assertIn(str(lease.path), self.model.nodes)

    def test_stop_cancellation_survives_cleanup_failure_with_owner_attached(self):
        original = KeyboardInterrupt('cancel fixture')
        with self.assertRaises(KeyboardInterrupt) as caught:
            with self.store._file(self.store._metadata, 'owned-temporary', create=True):
                self.model.fail_close = True
                raise original
        self.assertIs(caught.exception, original)
        self.assertIs(caught.exception.owner, self.store)
        self.assertTrue(self.store._uncertain)
        self.assertIsNotNone(caught.exception.cleanup_error)

    def test_new_pending_native_operation_keeps_handles_and_pinned_root_owners(self):
        with self.assertRaises(profile.ProfileUnavailable):
            with self.store._file(self.store._metadata, 'owned-temporary', create=True):
                self.model.pending = True
        self.assertTrue(self.store._uncertain)
        self.assertTrue(self.store._handles)
        self.assertIsNotNone(self.store._metadata)

    def test_shared_connections_lock_refuses_without_wait_or_other_profile_loss(self):
        with self.store._transaction():
            with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_BUSY'):
                with self.store_new()._transaction():
                    self.fail('Concurrent metadata transaction was admitted')
        self.assertEqual(self.remembered, {'/other-private-profile'})

    def test_canonical_native_query_uses_original_held_handle_and_normalized_dos_path(self):
        api = _SessionAPI.__new__(_SessionAPI)
        api.known = lambda: None
        handle = ctypes.c_void_p(123)
        calls = []
        def query(actual, buffer, size, flags):
            calls.append((actual, size, flags))
            buffer.value = '\\\\?\\C:\\Users\\Person\\actual-profile'
            return len(buffer.value)
        api.k = SimpleNamespace(GetFinalPathNameByHandleW=query, GetDriveTypeW=lambda root: 3)
        result = api.final_path(handle)
        self.assertEqual(result, 'C:\\Users\\Person\\actual-profile')
        self.assertEqual(calls, [(handle, 32768, 0)])
        self.assertIsNone(api._session_pending)

    def test_failed_or_nonlocal_canonical_query_keeps_exact_native_buffer_owner(self):
        for result, value in [(0, ''), (32768, ''), (15, '\\\\?\\UNC\\host\\share')]:
            api = _SessionAPI.__new__(_SessionAPI)
            api.known = lambda: None
            handle = ctypes.c_void_p(123)
            def query(actual, buffer, size, flags):
                buffer.value = value
                return result
            api.k = SimpleNamespace(GetFinalPathNameByHandleW=query)
            with self.subTest(result=result), self.assertRaisesRegex(profile.ProfileUnavailable, 'CANONICAL_PATH_UNPROVED'):
                api.final_path(handle)
            self.assertIs(api._session_pending[0], handle)
            self.assertEqual(len(api._session_pending[1]), 32768)

    def test_verify_rechecks_held_native_canonical_path_before_reusing_browser_path(self):
        owner = profile._PinnedRoot.__new__(profile._PinnedRoot)
        owner._released = False
        owner.path, owner._sid = Path('/canonical-original'), 'S-1-5-21-100'
        handle, observed = ctypes.c_void_p(123), [str(owner.path)]   # As the API returns it: this platform's separators.
        owner._handles = [handle]
        calls = []
        def final_path(actual):
            calls.append(actual)
            return observed[0]
        owner._api = SimpleNamespace(current_sid=lambda: owner._sid, known=lambda: None, final_path=final_path)
        with patch.object(PrivateWindowsProfile, 'verify', return_value=True) as native_verify:
            self.assertTrue(owner.verify())
            observed[0] = str(Path('/drive-alias-now-points-elsewhere'))
            with self.assertRaisesRegex(profile.ProfileUnavailable, 'CANONICAL_PATH_CHANGED'):
                owner.verify()
            native_verify.assert_called_once_with()
        self.assertEqual(calls, [handle, handle])

    def test_canonical_drive_type_requires_a_known_local_media_class(self):
        for drive_type in (2, 3, 6):
            api = _SessionAPI.__new__(_SessionAPI)
            api.known = lambda: None
            handle, roots = ctypes.c_void_p(123), []
            def query(actual, buffer, size, flags):
                buffer.value = '\\\\?\\D:\\actual-profile'
                return len(buffer.value)
            def get_type(root):
                roots.append(root)
                return drive_type
            api.k = SimpleNamespace(GetFinalPathNameByHandleW=query, GetDriveTypeW=get_type)
            with self.subTest(drive_type=drive_type):
                self.assertEqual(api.final_path(handle), 'D:\\actual-profile')
                self.assertEqual(roots, ['D:\\'])
                self.assertIsNone(api._session_pending)

    def test_mapped_remote_unknown_invalid_and_unsupported_media_refuse_with_owner_retained(self):
        for drive_type in (0, 1, 4, 5, 7):
            api = _SessionAPI.__new__(_SessionAPI)
            api.known = lambda: None
            handle, roots = ctypes.c_void_p(123), []
            def query(actual, buffer, size, flags):
                buffer.value = '\\\\?\\Z:\\looks-local-but-unproved'
                return len(buffer.value)
            def get_type(root):
                roots.append(root)
                return drive_type
            api.k = SimpleNamespace(GetFinalPathNameByHandleW=query, GetDriveTypeW=get_type)
            with self.subTest(drive_type=drive_type), self.assertRaisesRegex(profile.ProfileUnavailable, 'LOCAL_VOLUME_UNPROVED'):
                api.final_path(handle)
            self.assertEqual(roots, ['Z:\\'])
            self.assertIs(api._session_pending[0], handle)
            self.assertEqual(api._session_pending[2], 'Z:\\')

    def test_unproved_input_drive_refuses_before_any_ancestor_or_profile_native_open(self):
        calls = []
        class Native:
            def require_local_drive(self, drive):
                calls.append(('drive', drive))
                raise profile.ProfileUnavailable('PROFILE_LOCAL_VOLUME_UNPROVED')
            def current_sid(self):
                calls.append(('sid',))
                return 'S-1-5-21-100'
            def open_directory_into(self, path, output):
                calls.append(('open', path))
                raise AssertionError('A known remote drive reached native file opening')
        with patch.object(setup, 'Path', PureWindowsPath):
            with self.assertRaisesRegex(profile.ProfileUnavailable, 'LOCAL_VOLUME_UNPROVED') as caught:
                profile._PinnedRoot('Z:/network-mapped/profile', create=False, api=Native())
        self.assertEqual(calls, [('drive', 'Z:\\')])
        self.assertTrue(all(handle is None for handle in caught.exception.owner._handles))

    def test_definite_native_sharing_violation_is_busy_without_unknown_handle_adoption(self):
        for name, expected in [('lockfile', 'PROFILE_IN_USE'), ('connections.lock', 'PROFILE_BUSY')]:
            api = _SessionAPI.__new__(_SessionAPI)
            api.known = lambda: None
            api.IOStatus, api.Unicode, api.Attributes = _native_structures()
            api.n = SimpleNamespace(NtCreateFile=lambda *args: 0xc0000043)
            parent, output = ctypes.c_void_p(123), ctypes.c_void_p()
            with self.subTest(name=name), self.assertRaisesRegex(profile.ProfileUnavailable, expected):
                api.file_into(parent, name, 'S-1-5-21-100', output)
            self.assertIsNone(api._session_pending)
            self.assertIsNone(output.value)
            self.assertEqual(parent.value, 123)
        for status, acquired in [(0x103, None), (0xc0000001, None), (0xc0000043, 456)]:
            api = _SessionAPI.__new__(_SessionAPI)
            api.known = lambda: None
            api.IOStatus, api.Unicode, api.Attributes = _native_structures()
            def open_result(*args):
                args[0]._obj.value = acquired
                return status
            api.n = SimpleNamespace(NtCreateFile=open_result)
            parent, output = ctypes.c_void_p(123), ctypes.c_void_p()
            with self.subTest(status=status, acquired=acquired), self.assertRaisesRegex(profile.ProfileUnavailable, 'OPEN_UNPROVED'):
                api.file_into(parent, 'lockfile', 'S-1-5-21-100', output)
            self.assertIs(api._session_pending[0], output)
            self.assertIs(api._session_pending[2], parent)

    def test_native_binding_observer_shares_owner_access_without_requesting_write_or_delete(self):
        api = _SessionAPI.__new__(_SessionAPI)
        api.known = lambda: None
        api.IOStatus, api.Unicode, api.Attributes = _native_structures()
        opened = []

        def nt_open(output, access, attributes, status, allocation, flags, share, disposition, *rest):
            opened.append((access, share, disposition))
            output._obj.value = 456
            status._obj.value.status, status._obj.information = 0, 1
            return 0

        api.n = SimpleNamespace(NtCreateFile=nt_open)
        parent = ctypes.c_void_p(123)
        sid = 'S-1-5-21-100'
        self.assertTrue(api.file_into(parent, profile.BINDING, sid, ctypes.c_void_p(), write=True))
        self.assertTrue(api.file_into(parent, profile.BINDING, sid, ctypes.c_void_p(),
                                      delete=False, share_delete=True))
        self.assertEqual(opened, [(0x00130197, 1, 1), (0x00120081, 7, 1)])

    def test_native_metadata_rewrite_truncates_and_flushes_the_same_handle(self):
        api = _SessionAPI.__new__(_SessionAPI)
        api.known = lambda: None
        api.w = SimpleNamespace(DWORD=ctypes.c_uint32)
        handle = ctypes.c_void_p(123)
        called = []
        api.rewind = lambda actual: called.append(('rewind', actual))

        def write(actual, buffer, length, count, _overlapped):
            called.append(('write', actual))
            count._obj.value = length
            return True

        api.k = SimpleNamespace(WriteFile=write,
                                SetEndOfFile=lambda actual: called.append(('truncate', actual)) or True,
                                FlushFileBuffers=lambda actual: called.append(('flush', actual)) or True)
        api.write(handle, b'shorter row', rewrite=True)
        self.assertEqual(called, [(step, handle) for step in ('rewind', 'write', 'truncate', 'flush')])
        self.assertIsNone(api._session_pending)

    def test_native_finish_rename_is_held_relative_and_never_replaces(self):
        api = _SessionAPI.__new__(_SessionAPI)
        api.known = lambda: None
        api.IOStatus, _, _ = _native_structures()
        source, parent = ctypes.c_void_p(111), ctypes.c_void_p(222)
        result = 0

        def rename(handle, ios, request, size, info_class):
            value = request._obj
            self.assertIs(handle, source)
            self.assertEqual((value.root, value.replace, info_class), (parent.value, 0, 10))
            self.assertEqual(value.length, len(value.name))
            self.assertEqual(bytes(value.name).decode('utf-16-le'), finish.FINISH_FILE)
            self.assertEqual(size, ctypes.sizeof(value))
            self.assertIs(api._session_pending[1], parent)
            if result == 0:
                ios._obj.value.status = 0
            return result

        api.n = SimpleNamespace(NtSetInformationFile=rename)
        api.rename_finish(source, parent, finish.FINISH_FILE)
        self.assertIsNone(api._session_pending)
        result = 0xc0000035
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PUBLICATION_UNPROVED'):
            api.rename_finish(source, parent, finish.FINISH_FILE)
        self.assertIs(api._session_pending[0], source)


if __name__ == '__main__':
    unittest.main()
