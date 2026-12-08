# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The color and MaterialX judges call nothing a script can change (doc/angelo/script_confinement_pipeline.rst).

``judged_config``, ``judge_configs``, ``judge_default_lut`` and the OpenImageIO and MaterialX judges call the
libraries' functions held in C (never looked up by name on an object or a module), on objects of the libraries' own
classes, and construct their classes without the shared metaclass's ``__call__``. Pinned here by source; the app
suite test_blender_confinement_pipeline proves it.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

INTERN = Path(__file__).resolve().parents[3] / "source/blender/python/intern"


def read(name):
    return (INTERN / name).read_text(encoding="utf-8")


def body(text, signature):
    start = text.index(signature)
    return text[start:text.index("\n}\n", start)]


class JudgeOriginals(unittest.TestCase):
    def test_the_judges_call_no_method_by_name_and_read_no_class_from_the_module(self):
        for name in ("bpy_angelo_guard_confine_pipeline_ocio.cc",
                     "bpy_angelo_guard_confine_pipeline_ocio_originals.cc",
                     "bpy_angelo_guard_confine_pipeline_oiio.cc",
                     "bpy_angelo_guard_confine_pipeline_special.cc",
                     "bpy_angelo_guard_confine_pipeline_text.cc"):
            text = read(name)
            with self.subTest(file=name):
                self.assertNotIn("PyObject_CallMethod(", text)
                # Never isinstance: it asks the metaclass (pybind11's, shared and writable); PyObject_TypeCheck
                # reads the MRO.
                self.assertNotIn("PyObject_IsInstance(", text)
                self.assertNotIn("PyObject_IsSubclass(", text)
                # A held class is constructed with its own tp_new/tp_init (`construct`), never by calling it.
                self.assertEqual(re.findall(r"PyObject_Call\w*\(\w*originals\.(?:config|image_cache|texture_system|"
                                            r"read_options|image_spec|color_config|proxy_base)\b", text), [])
                self.assertEqual(re.findall(r"PyObject_GetAttrString\((?:ocio|module),", text), [])

    def test_the_judging_proxy_is_made_without_the_metaclass_and_is_immutable(self):
        text = read("bpy_angelo_guard_confine_pipeline_ocio.cc")
        made = body(text, "static PyObject *make_proxy_class(")
        self.assertIn("PyType_Type.tp_new(Py_TYPE(base)", made)
        self.assertIn("Py_TPFLAGS_IMMUTABLETYPE", made)
        self.assertIn("construct(proxy_class", body(text, "static PyObject *judging_proxy("))
        self.assertIn("'__slots__': ()", text)

    def test_subclasses_are_listed_by_type_s_own_method(self):
        install = body(read("bpy_angelo_guard_confine_pipeline_install.cc"), "static void install_on_subclasses(")
        self.assertIn("PyType_GetDict(&PyType_Type)", install)   # A static builtin type's tp_dict is null (3.12+).
        self.assertIn('"__subclasses__"', install)
        self.assertNotIn('"__subclasses__", nullptr', install)

    def test_an_object_s_class_is_guarded_and_metaclasses_sealed(self):
        sealed = read("bpy_angelo_guard_confine_pipeline_sealed.cc")
        self.assertIn("object_class_guarded.set = guarded_set_class;", sealed)
        self.assertIn("seal_metaclass(value);", sealed)
        self.assertIn("guard_class_assignment();", body(sealed, "void seal_module_classes("))

    def test_a_configuration_or_baker_of_another_class_is_refused(self):
        text = read("bpy_angelo_guard_confine_pipeline_ocio.cc")
        judged = body(text, "static PyObject *judged_config(")
        self.assertLess(judged.index("Py_TYPE(config) != (PyTypeObject *)ocio_originals.config"),
                        judged.index("ocio_originals.deepcopy"))
        self.assertIn("Py_TYPE(item) != (PyTypeObject *)baker_type", body(text, "int judge_configs("))

    def test_the_lut_is_judged_with_what_c_holds(self):
        text = read("bpy_angelo_guard_confine_pipeline_ocio.cc")
        self.assertIn("ocio_originals.get_processor, judged, transform", body(text, "int judge_default_lut("))
        self.assertNotIn("def audit", text)

    def test_originals_are_taken_before_the_gates_and_classes_sealed_after(self):
        gate = body(read("bpy_angelo_guard_confine_pipeline_install.cc"), "static void gate_module(")
        self.assertLess(gate.index("special_capture(module, module_name);"), gate.index("install_gate(gate, module)"))
        self.assertLess(gate.index("install_gate(gate, module)"),
                        gate.index("seal_module_classes(module, module_name);"))
        setattro = body(read("bpy_angelo_guard_confine_types.cc"), "static int journaling_setattro(")
        first = setattro.split("{", 1)[1].strip().splitlines()[0]
        self.assertEqual(first, "if (sealed_class_refused(type)) {")


if __name__ == "__main__":
    unittest.main()
