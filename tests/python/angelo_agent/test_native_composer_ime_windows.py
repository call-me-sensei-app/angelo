# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""TSF ABI, tri-state failures and COM lifetime; no Windows GUI or login needed."""
import suite_isolation  # noqa: F401  No real provider state in this test process.

import ctypes as C
import importlib.util
from pathlib import Path
import unittest
from unittest import mock

path = Path(__file__).resolve().parents[3] / 'scripts/addons_core/angelo_agent/composer_ime_windows.py'
spec = importlib.util.spec_from_file_location('tested_composer_ime_windows', path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class TsfQueryTests(unittest.TestCase):
    def test_no_manager_is_unknown(self):
        self.assertIsNone(m._query(lambda output: 0))

    def fixture(self, active, fail_stage=None, inconsistent=False):
        keep, released = [], []

        def interface(name, slots):
            table = (m._PTR * 8)()

            def release(this):
                released.append(name)
                return 1

            callback = m._STDCALL(m._ULONG, m._PTR)(release)
            keep.append(callback)
            table[2] = C.cast(callback, m._PTR)
            for slot, (args, function) in slots.items():
                callback = m._STDCALL(m._HRESULT, m._PTR, *args)(function)
                keep.append(callback)
                table[slot] = C.cast(callback, m._PTR)
            obj = (C.POINTER(m._PTR) * 1)(C.cast(table, C.POINTER(m._PTR)))
            keep.extend((table, obj))
            return C.cast(obj, m._PTR).value

        view = interface('view', {})

        def next_view(this, count, output, fetched):
            if fail_stage == 'next':
                return -2147467259
            fetched[0] = int(active)
            if active and not inconsistent:
                output[0] = view
            return 0 if active else 1

        enum = interface('enum', {4: ((m._ULONG, m._PP, C.POINTER(m._ULONG)), next_view)})

        def getter(name, pointer):
            def get(this, output):
                if fail_stage == name:
                    return -2147467259
                output[0] = pointer
                return 0
            return get

        comp = interface('composition', {4: ((m._PP,), getter('enumerate', enum))})

        def qi(this, iid, output):
            self.assertEqual(C.string_at(iid, 16), bytes(m._IID))
            output[0] = comp
            return 0

        context = interface('context', {0: ((m._PTR, m._PP), qi)})
        doc = interface('document', {6: ((m._PP,), getter('context', context))})
        mgr = interface('manager', {7: ((m._PP,), getter('focus', doc))})

        def get_manager(output):
            output.value = mgr
            return 0

        return get_manager, released, keep

    def run_fixture(self, *args, **kwargs):
        get_manager, released, keep = self.fixture(*args, **kwargs)
        result = m._query(get_manager)
        self.assertTrue(keep)  # Keep native callback and vtable memory alive through Release.
        return result, released

    def test_active_composition_and_release_order(self):
        result, released = self.run_fixture(True)
        self.assertIs(result, True)
        self.assertEqual(released, ['view', 'enum', 'composition', 'context', 'document', 'manager'])

    def test_no_composition_does_not_release_null_view(self):
        result, released = self.run_fixture(False)
        self.assertIs(result, False)
        self.assertEqual(released, ['enum', 'composition', 'context', 'document', 'manager'])

    def test_failed_enumeration_releases_every_acquired_interface(self):
        result, released = self.run_fixture(True, 'enumerate')
        self.assertIsNone(result)
        self.assertEqual(released, ['composition', 'context', 'document', 'manager'])

    def test_failed_next_releases_enumerator(self):
        result, released = self.run_fixture(True, 'next')
        self.assertIsNone(result)
        self.assertEqual(released, ['enum', 'composition', 'context', 'document', 'manager'])

    def test_inconsistent_next_is_not_positive_composition(self):
        result, _ = self.run_fixture(True, inconsistent=True)
        self.assertIsNone(result)

    def test_release_exception_does_not_skip_other_references(self):
        manager, released, keep = self.fixture(True)
        original = m._release
        calls = []

        def release(pointer):
            if pointer.value:
                calls.append(pointer.value)
                if len(calls) == 1:
                    raise OSError('simulated release failure')
            original(pointer)

        with mock.patch.object(m, '_release', release):
            with self.assertRaisesRegex(RuntimeError, 'cleanup failed'):
                m._query(manager)
        self.assertEqual(len(calls), 6)
        self.assertEqual(released, ['enum', 'composition', 'context', 'document', 'manager'])
        self.assertTrue(keep)

    def test_public_api_fails_open_on_errors_and_unknown(self):
        with mock.patch.object(m.sys, 'platform', 'win32'):
            for result in (None, False):
                with mock.patch.object(m, '_query', return_value=result):
                    self.assertFalse(m.composing())
            with mock.patch.object(m, '_query', side_effect=OSError('test')):
                self.assertFalse(m.composing())

    def test_non_windows_does_not_load_dll(self):
        with mock.patch.object(m.sys, 'platform', 'linux'), mock.patch.object(m, '_query') as query:
            self.assertFalse(m.composing())
            query.assert_not_called()


if __name__ == '__main__':
    unittest.main()
