# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host contract for the CPython slots used by native program walks.

The same wrapper shapes are registered and read in test_blender_runtime_fingerprints.py.
"""

import suite_isolation  # noqa: F401  First: no real provider login.

import ctypes
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[3]
INTERN = ROOT / "source/blender/python/intern"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import native_fingerprint  # noqa: E402
from angelo_agent.program_job_state import ProgramError  # noqa: E402


# PyType_GetSlot's public stable slot IDs (typeslots.h), independent of PyTypeObject offsets.
INSTANCE_SLOTS = {"tp_alloc": 47, "tp_del": 53, "tp_getattr": 57, "tp_getattro": 58,
                  "tp_init": 60, "tp_new": 65, "tp_finalize": 80}
TYPE_CALL = 50
get_slot = ctypes.pythonapi.PyType_GetSlot
get_slot.argtypes = (ctypes.py_object, ctypes.c_int)
get_slot.restype = ctypes.c_void_p


class NativeMeta(type):
    pass


class BundledMeta(NativeMeta):
    pass


class NativeWrapper(metaclass=NativeMeta):
    __slots__ = ()


class PropertyGroup(NativeWrapper, metaclass=BundledMeta):
    __slots__ = ()


class ClassCreationMeta(BundledMeta):
    def __new__(meta, *args):
        return super().__new__(meta, *args)


class InstanceCallMeta(BundledMeta):
    def __call__(cls, *args):
        return super().__call__(*args)


class WrapperSlotTests(unittest.TestCase):
    def test_native_gate_uses_instance_and_call_slots(self):
        header = (INTERN / "bpy_angelo_fingerprint_wrapper.hh").read_text(encoding="utf-8")
        walk = (INTERN / "bpy_angelo_fingerprint.cc").read_text(encoding="utf-8")
        self.assertIn("return program_wrapper_slots_readable(wrapper, angelo_exact_compiled_base(type));", walk)
        rna = (INTERN / "bpy_rna.cc").read_text(encoding="utf-8")  # The shared compiled-base lookup (cbec42f31d8).
        self.assertIn("PyDict_GetItemString(bpy_types_dict, RNA_struct_identifier(type))", rna)  # Cleared base cache.
        self.assertIn("Py_TYPE(wrapper)->tp_call == PyType_Type.tp_call", header)
        self.assertIn("vectorcall == PyType_Type.tp_vectorcall", header)
        self.assertNotRegex(header, r"Py_TYPE\(wrapper\)\s*(?:==|!=|,)|__module__|PyObject_GetAttr")
        for slot in INSTANCE_SLOTS:
            with self.subTest(slot=slot):
                self.assertIn(f"wrapper->{slot}", header)
        for hook in ("__getattribute__", "__getattr__", "__del__"):
            self.assertIn(f'same_hook("{hook}")', header)

    def test_plain_registered_shapes_keep_native_slots_with_an_uncached_base(self):
        node = BundledMeta("Node", (NativeWrapper,), {"__slots__": ()})
        socket = BundledMeta("NodeSocket", (NativeWrapper,), {"__slots__": ()})
        classes = [BundledMeta(f"AddOn{base.__name__}", (base,), {"__slots__": ()})
                   for base in (PropertyGroup, node, socket)]
        classes.append(ClassCreationMeta("ClassCreationGroup", (PropertyGroup,), {"__slots__": ()}))
        for wrapper in classes:
            with self.subTest(wrapper=wrapper.__name__):
                self.assertIsNot(type(wrapper), type(NativeWrapper))
                self.assertEqual(get_slot(type(wrapper), TYPE_CALL), get_slot(type(NativeWrapper), TYPE_CALL))
                for slot in INSTANCE_SLOTS.values():
                    self.assertEqual(get_slot(wrapper, slot), get_slot(NativeWrapper, slot))

    def test_instance_and_metaclass_callbacks_change_the_guarded_slots(self):
        def callback(*_args):
            self.fail("Slot inspection invoked a Python wrapper hook")

        for hook, slot in (("__getattr__", "tp_getattro"), ("__getattribute__", "tp_getattro"),
                           ("__init__", "tp_init"), ("__new__", "tp_new"), ("__del__", "tp_finalize")):
            with self.subTest(hook=hook):
                wrapper = BundledMeta("CallbackGroup", (PropertyGroup,), {"__slots__": (), hook: callback})
                self.assertNotEqual(get_slot(wrapper, INSTANCE_SLOTS[slot]),
                                    get_slot(NativeWrapper, INSTANCE_SLOTS[slot]))
        wrapper = InstanceCallMeta("MetaclassCallGroup", (PropertyGroup,), {"__slots__": ()})
        self.assertNotEqual(get_slot(type(wrapper), TYPE_CALL), get_slot(type(NativeWrapper), TYPE_CALL))
        for slot in INSTANCE_SLOTS.values():
            self.assertEqual(get_slot(wrapper, slot), get_slot(NativeWrapper, slot))

    def test_native_wrapper_and_storage_refusals_do_not_become_fallback(self):
        target = object()
        for reason, name in (("rna_python_read", None), ("rna_storage", "count")):
            error = ValueError(reason, "CallbackGroup", name)
            native = SimpleNamespace(program_closure_digest=Mock(side_effect=error),
                                     check_custom_links=Mock(side_effect=error),
                                     check_stage_isolation=Mock(side_effect=error))
            with patch.object(native_fingerprint, "bridge", return_value=native):
                for read, args in ((native_fingerprint.program_closure_digest, (target, [100, 100])),
                                   (native_fingerprint.check_custom_links, (target,)),
                                   (native_fingerprint.check_stage_isolation, (target, None))):
                    with self.subTest(reason=reason, reader=read.__name__), self.assertRaises(ProgramError) as caught:
                        read(*args)
                    self.assertEqual(caught.exception.code, "UNSUPPORTED")
                    self.assertEqual(caught.exception.details["rna_type"], "CallbackGroup")
                    self.assertEqual(caught.exception.details["rna_property"], name)
                    self.assertIs(caught.exception.__cause__, error)


if __name__ == "__main__":
    unittest.main()
